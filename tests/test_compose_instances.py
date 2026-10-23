"""Render two independent Compose projects without a daemon or radio access."""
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


def test_isolated_projects(tmp_path):
    projects = []
    for suffix in ('ost', 'west'):
        directory = tmp_path / suffix
        directory.mkdir(mode=0o700)
        create_identity(directory / "identity.key")
        (directory / "config.local.toml").write_text(
            f'[[radios]]\nid="{suffix}"\nhost="modem-{suffix}.invalid"\nport=5055\n')
        shutil.copy(ROOT / 'compose.yaml', directory)
        (directory / '.env').write_text(
            f'REPEATER_SUFFIX={suffix}\n'
            f'REPEATER_CONFIG_PATH={directory}/config.local.toml\n'
            f'REPEATER_IDENTITY_PATH={directory}/identity.key\n')
        result = render(directory)
        assert result.returncode == 0, result.stderr
        project = json.loads(result.stdout)
        projects.append(project)
        assert project['name'] == f'meshcore-repeater-{suffix}'
        service = project['services']['repeater']
        assert service['container_name'] == f'meshcore-repeater-{suffix}'
        assert service['image'] == f'meshcore-repeater-{suffix}:local'
        assert service['user'] == '10001:10001'
        assert service['read_only'] and service['restart'] == 'unless-stopped'
        assert service['healthcheck']['test'] == ['CMD', 'python', '-m', 'meshcore_repeater.runtime', 'health']
        assert service['logging']['options'] == {'max-file': '3', 'max-size': '10m'}
        assert not service.get('ports') and not service.get('network_mode')
        for volume, filename in zip(service['volumes'], ('config.local.toml', 'identity.key')):
            assert volume['source'] == str(directory / filename)
            assert volume['target'] == f'/etc/meshcore-repeater/{filename}'
            assert volume['read_only'] and not volume['bind']['create_host_path']
    assert load_identity(tmp_path / 'ost/identity.key').get_public_key() != (
        load_identity(tmp_path / 'west/identity.key').get_public_key())
    assert projects[0]['networks']['default']['name'] != projects[1]['networks']['default']['name']
    assert projects[0]['services']['repeater']['build']['context'] != projects[1]['services']['repeater']['build']['context']


def test_missing_env_fails(tmp_path):
    shutil.copy(ROOT / 'compose.yaml', tmp_path)
    assert render(tmp_path).returncode != 0
