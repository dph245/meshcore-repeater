#!/usr/bin/env bash
# Run only on the production host after explicit release approval.
set -Eeuo pipefail
cd -- "$(dirname -- "$(readlink -f -- "$0")")"
fail() { echo "Deployment: $*" >&2; exit 1; }
[[ $# == 1 && $1 =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[a-zA-Z0-9.-]+)?$ ]] || fail 'Usage: ./deploy.sh vMAJOR.MINOR.PATCH[-suffix]'
tag=$1
[[ -z $(git status --porcelain --untracked-files=normal) ]] || fail 'Working tree must be clean (commit reviewed changes first)'
mkdir -p .deploy/releases
exec 9>.deploy/lock
flock -n 9 || fail 'Another deployment is running'
# Host files are validated by offline container preflight: the deployment user
# need not be able to traverse the UID-10001-owned private directory.
# Explicit tag fetch only; changed existing tags are refused by Git.
git fetch --no-tags production "refs/tags/$tag:refs/tags/$tag"
[[ $(git cat-file -t "refs/tags/$tag") == tag ]] || fail 'An annotated release tag is required'
commit=$(git rev-parse "refs/tags/$tag^{commit}")
# Build for Docker daemon architecture; never silently assume ARM64.
arch=$(docker info --format '{{.Architecture}}')
case "$arch" in aarch64|arm64) platform=linux/arm64;; x86_64|amd64) platform=linux/amd64;; *) fail "Unsupported daemon architecture: $arch";; esac
release="$PWD/.deploy/releases/$commit"
if [[ ! -d $release ]]; then
    temporary=$(mktemp -d "$PWD/.deploy/releases/.stage.XXXXXX")
    git archive "$commit" | tar -x -C "$temporary"
    mv "$temporary" "$release"
fi
image="meshcore-repeater:$commit"
printf 'REPEATER_IMAGE=%s\n' "$image" > "$release/deploy.env"
compose() { docker compose --project-name meshcore-repeater --env-file "$1/deploy.env" -f "$1/compose.yaml" "${@:2}"; }
# An existing successful image is reused for rollback, not rebuilt with newer base layers.
if ! docker image inspect "$image" >/dev/null 2>&1; then
    docker build --platform "$platform" --build-arg "BUILD_COMMIT=$commit" --build-arg "RELEASE_TAG=$tag" -t "$image" "$release"
fi
compose "$release" config --quiet
# Offline validation, including actual mounts and container UID; no radio connection.
compose "$release" run --rm --no-deps repeater preflight
previous=''
if [[ -f .deploy/current ]]; then
    read -r previous < .deploy/current
    [[ $previous =~ ^[0-9a-f]{40}$ && -f .deploy/releases/$previous/deploy.env ]] || fail 'Invalid deployment state'
else
    # Do not take over an unmanaged container or a second Compose project.
    [[ -z $(docker ps -aq --filter name='^/meshcore-repeater$') ]] || fail 'Unmanaged repeater container exists; stop and remove it explicitly first'
fi
if [[ -n $previous ]]; then
    compose "$PWD/.deploy/releases/$previous" down --timeout 45
fi
if compose "$release" up -d --wait --wait-timeout 120; then
    printf '%s\n' "$commit" > .deploy/current.new
    mv .deploy/current.new .deploy/current
    printf 'Active release: %s (%s)\n' "$tag" "$commit"
else
    echo 'New release failed; removing it before rollback' >&2
    compose "$release" down --timeout 45 || fail 'Could not stop candidate; rollback NOT started. Manual intervention required.'
    if [[ -n $previous ]]; then
        compose "$PWD/.deploy/releases/$previous" up -d --wait --wait-timeout 120 || fail 'Rollback unhealthy; inspect logs. No second instance started.'
        echo "Restored previous commit: $previous" >&2
    fi
    exit 1
fi
