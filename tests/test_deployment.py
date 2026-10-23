"""Offline deployment, identity and passive health regression tests."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from meshcore_repeater import runtime
from meshcore_repeater.config import load_config
from meshcore_repeater.identity import create_identity, load_identity


def test_readonly_identity_survives_restart(tmp_path):
    key = tmp_path / 'identity.key'
    identity = create_identity(key)
    before = key.read_bytes()
    for _ in range(2):
        output = subprocess.check_output([sys.executable, '-c',
            'from meshcore_repeater.identity import load_identity; import sys; '
            'print(load_identity(sys.argv[1]).get_public_key().hex())', str(key)], text=True)
        assert output.strip() == identity.get_public_key().hex()
    assert key.read_bytes() == before


@pytest.mark.parametrize('kind', ['missing', 'directory', 'symlink', 'permissions', 'invalid'])
def test_bad_keys_rejected(tmp_path, kind):
    key = tmp_path / 'identity.key'
    if kind == 'directory':
        key.mkdir()
    elif kind == 'symlink':
        target = tmp_path / 'other.key'
        create_identity(target)
        key.symlink_to(target)
    elif kind == 'permissions':
        create_identity(key)
        key.chmod(0o644)
    elif kind == 'invalid':
        key.write_bytes(b'invalid-private-material')
        key.chmod(0o600)
    with pytest.raises((OSError, ValueError)):
        load_identity(key)


def test_missing_identity_does_not_create_directory(tmp_path):
    directory = tmp_path / 'missing'
    with pytest.raises(OSError):
        load_identity(directory / 'identity.key')
    assert not directory.exists()


def test_config_alias_and_conflict(tmp_path):
    path = tmp_path / 'config.toml'
    template = 'private_key_file="/external/identity.key"\n[[radios]]\nid="test"\nhost="localhost"\n'
    path.write_text(template)
    assert load_config(path).identity_path == '/external/identity.key'
    path.write_text('identity_path="elsewhere"\n' + template)
    with pytest.raises(ValueError):
        load_config(path)


def test_production_failure_redacts_secrets(tmp_path, monkeypatch, capsys):
    config = tmp_path / 'bad.toml'
    secret = 'never-display-this-secret'
    config.write_text(f'{secret} = [ broken')
    monkeypatch.setattr(runtime, 'CONFIG', str(config))
    monkeypatch.setattr(sys, 'argv', ['runtime', 'preflight'])
    with pytest.raises(SystemExit):
        runtime.main()
    assert secret not in capsys.readouterr().err
    config.unlink()
    with pytest.raises(SystemExit):
        runtime.main()


def test_health_is_passive_and_distinguishes_disconnect(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(runtime, 'STATUS', tmp_path / 'status.json')
    monkeypatch.setenv('MESHCORE_STATUS', '1')
    class Radio:
        _sock = object()
        rf_ready = True
        _receive_ready = True
    radio = Radio()
    runtime.publish_status([radio], 'repeater')
    assert runtime.health() == 0
    radio._sock = None
    radio.rf_ready = False
    runtime.publish_status([radio], 'repeater')
    assert runtime.health() == 1
    state = json.loads(capsys.readouterr().out.splitlines()[-1])
    assert state['process'] == 'running' and not state['ready']
    state['timestamp'] = 0
    runtime.STATUS.write_text(json.dumps(state))
    assert runtime.health() == 1


@pytest.mark.parametrize('failure', ['', 'build', 'preflight', 'up', 'down'])
def test_deploy_order_and_rollback(tmp_path, failure):
    """Exercise the real shell orchestration with a local Git remote and fake Docker."""
    root = Path(__file__).resolve().parents[1]
    repo = tmp_path / 'repo'
    repo.mkdir()
    keydir = tmp_path / 'config'
    keydir.mkdir()
    for name in ('identity.key', 'config.local.toml'):
        (keydir / name).touch()
    script = (root / 'deploy.sh').read_text().replace('/etc/meshcore-repeater', str(keydir))
    (repo / 'deploy.sh').write_text(script)
    (repo / '.gitignore').write_text('.deploy/\n')
    (repo / 'compose.yaml').write_text('services: {}\n')
    def git(*args):
        return subprocess.check_output(['git', '-C', str(repo), *args], text=True).strip()
    git('init', '-q')
    git('config', 'user.email', 'test@example.invalid')
    git('config', 'user.name', 'Test')
    git('add', '.')
    git('commit', '-qm', 'one')
    old = git('rev-parse', 'HEAD')
    git('tag', '-a', 'v1.0.0', '-m', 'one')
    (repo / 'release.txt').write_text('two')
    git('add', '.')
    git('commit', '-qm', 'two')
    git('tag', '-a', 'v1.0.1', '-m', 'two')
    git('remote', 'add', 'production', str(repo))
    binpath = tmp_path / 'bin'
    binpath.mkdir()
    log = tmp_path / 'docker.log'
    docker = binpath / 'docker'
    docker.write_text('''#!/usr/bin/env python3
import os,sys,json
args=sys.argv[1:]
with open(os.environ['DOCKER_LOG'],'a') as f: f.write(json.dumps(args)+'\\n')
fail=os.environ.get('FAIL','')
if args[0]=='info': print('aarch64')
if args[:2]==['image','inspect']: sys.exit(1)
if fail=='build' and args[0]=='build': sys.exit(1)
if fail=='preflight' and args[-1]=='preflight': sys.exit(1)
if args[0]=='compose':
    candidate=os.environ['OLD'] not in ' '.join(args)
    if fail=='up' and 'up' in args and candidate: sys.exit(1)
    if fail=='down' and 'down' in args: sys.exit(1)
''')
    docker.chmod(0o755)
    env = dict(os.environ, PATH=str(binpath)+':'+os.environ['PATH'], DOCKER_LOG=str(log), OLD=old)
    first = subprocess.run(['bash', str(repo / 'deploy.sh'), 'v1.0.0'], env=env, capture_output=True)
    assert first.returncode == 0, first.stderr.decode()
    log.write_text('')
    result = subprocess.run(['bash', str(repo / 'deploy.sh'), 'v1.0.1'], env=dict(env, FAIL=failure), capture_output=True)
    events = [json.loads(line) for line in log.read_text().splitlines()]
    downs = [i for i,e in enumerate(events) if e[0]=='compose' and 'down' in e]
    ups = [i for i,e in enumerate(events) if e[0]=='compose' and 'up' in e]
    assert result.returncode == (0 if not failure else 1)
    if failure in ('build', 'preflight'):
        assert not downs and not ups
    elif failure == 'down':
        assert len(downs) == 1 and not ups
    elif failure == 'up':
        assert downs[0] < ups[0] < downs[1] < ups[1]
        assert old in ' '.join(events[ups[1]])
    else:
        assert downs[0] < ups[0]
    if failure:
        assert (repo / '.deploy/current').read_text().strip() == old
