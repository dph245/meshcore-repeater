"""Render independent services with existing identities, without a daemon or radio access."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from meshcore_repeater.identity import create_identity, load_identity

ROOT = Path(__file__).resolve().parents[1]


def render(directory):
    if not shutil.which('docker'):
        pytest.skip('Docker Compose CLI is not installed')
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('COMPOSE_', 'REPEATER_'))}
    return subprocess.run(['docker', 'compose', 'config', '--format', 'json'],
                          cwd=directory, env=env, capture_output=True, text=True)


def test_isolated_service_identities_survive_render(tmp_path):
    shutil.copy(ROOT / 'compose.yaml', tmp_path)
    originals = {}
    for name in ('rodeland', 'ost'):
        directory = tmp_path / 'instances' / name
        directory.mkdir(parents=True, mode=0o700)
        for filename in ('identity.key', 'companion.key'):
            path = directory / filename
            create_identity(path)
            originals[path] = path.read_bytes()
        (directory / 'scopes.toml').write_text('')
        shutil.copy(ROOT / 'instances' / name / '.env.example', directory / '.env')
    for _ in range(2):
        result = render(tmp_path)
        assert result.returncode == 0, result.stderr
        project = json.loads(result.stdout)
        assert project['name'] == 'meshcore-repeater'
        for name, service in project['services'].items():
            for mount in service['volumes']:
                assert Path(mount['source']).parent == tmp_path / 'instances' / name
                assert mount['read_only']
    assert all(path.read_bytes() == original for path, original in originals.items())
    assert len({load_identity(path).get_public_key() for path in originals}) == 4


def test_missing_env_fails(tmp_path):
    shutil.copy(ROOT / 'compose.yaml', tmp_path)
    assert render(tmp_path).returncode != 0
