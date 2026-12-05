"""Render independent services with existing identities, without a daemon or radio access."""
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from meshcore_repeater.identity import create_identity, load_identity

ROOT = Path(__file__).resolve().parents[1]


def render(directory, *, wrapper=False, **variables):
    if not shutil.which('docker'):
        pytest.skip('Docker Compose CLI is not installed')
    if wrapper and os.getuid() == 0:
        pytest.skip('The deployment wrapper requires a non-root user')
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(('COMPOSE_', 'REPEATER_')) and k != 'XDG_CONFIG_HOME'}
    env.update(HOME=str(directory / 'home'), **variables)
    if wrapper:
        (directory / 'tools').mkdir(exist_ok=True)
        shutil.copy(ROOT / 'tools' / 'compose', directory / 'tools')
        command = [str(directory / 'tools' / 'compose')]
    else:
        command = ['docker', 'compose']
    return subprocess.run([*command, 'config', '--format', 'json'],
                          cwd=directory / 'home', env=env, capture_output=True, text=True)


def test_isolated_service_identities_survive_render(tmp_path):
    shutil.copy(ROOT / 'compose.yaml', tmp_path)
    (tmp_path / 'home').mkdir()
    config_dir = tmp_path / 'xdg config' / 'meshcore-repeater'
    originals = {}
    for name in ('rodeland', 'ost'):
        directory = config_dir / name
        directory.mkdir(parents=True, mode=0o700)
        for filename in ('identity.key', 'companion.key'):
            path = directory / filename
            create_identity(path)
            originals[path] = path.read_bytes()
        (directory / 'config.local.toml').write_text('')
        shutil.copy(ROOT / 'instances' / name / '.env.example', directory / '.env')
    (config_dir / 'compose.env').write_text('REPEATER_OST_COMPANION_PUBLISH=127.0.0.1:5101\n')
    (tmp_path / '.env').write_text('REPEATER_RODELAND_COMPANION_PUBLISH=127.0.0.1:9999\n')
    for _ in range(2):
        result = render(tmp_path, wrapper=True, XDG_CONFIG_HOME=str(config_dir.parent))
        assert result.returncode == 0, result.stderr
        project = json.loads(result.stdout)
        assert project['name'] == 'meshcore-repeater'
        for name, service in project['services'].items():
            mount, = service['volumes']
            assert Path(mount['source']) == config_dir / name
            assert mount['target'] == '/etc/meshcore-repeater'
            assert mount['read_only']
            assert not mount['bind']['create_host_path']
            assert service['user'] == f'{os.getuid()}:{os.getgid()}'
            assert f'uid={os.getuid()},gid={os.getgid()},mode=0700' in service['tmpfs'][1]
            assert service['read_only']
            assert service['environment']['MCR_MODEM_ID'] == name
            assert service['ports'][0]['host_ip'] == '127.0.0.1'
        assert project['services']['rodeland']['ports'][0]['published'] == '5000'
        assert project['services']['ost']['ports'][0]['published'] == '5101'
    assert all(path.read_bytes() == original for path, original in originals.items())
    assert len({load_identity(path).get_public_key() for path in originals}) == 4


@pytest.mark.parametrize('config_override', [False, True])
def test_compose_renders_without_private_files(tmp_path, config_override):
    shutil.copy(ROOT / 'compose.yaml', tmp_path)
    (tmp_path / 'home').mkdir()
    config_dir = tmp_path / 'home' / '.config' / 'meshcore-repeater'
    variables = {}
    if config_override:
        config_dir = tmp_path / 'custom'
        variables['REPEATER_CONFIG_DIR'] = str(config_dir)
        variables['XDG_CONFIG_HOME'] = str(tmp_path / 'ignored')
    result = render(tmp_path, **variables)
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)['services']
    assert services['rodeland']['build']['context'] == str(tmp_path)
    assert 'build' not in services['ost']
    assert services['ost']['image'] == services['rodeland']['image']
    for name, service in services.items():
        assert Path(service['volumes'][0]['source']) == config_dir / name
        assert 'environment' not in service
