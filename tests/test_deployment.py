"""Offline deployment, identity and passive health regression tests."""
import json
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


@pytest.mark.parametrize('stage,error,expected', [
    ('configuration', FileNotFoundError('secret'), 'configuration: file or parent directory missing'),
    ('configuration', PermissionError('secret'), 'configuration: permission denied'),
    ('configuration', IsADirectoryError('secret'), 'configuration: expected a regular file'),
    ('configuration', ValueError('secret'), 'configuration: invalid configuration'),
    ('rf_configuration', ValueError('secret'), 'rf_configuration: invalid configuration'),
    ('identity', OSError('secret'), 'identity: cannot read file'),
    ('identity', ValueError('Invalid identity key length'), 'key_length:'),
    ('identity', ValueError('Identity must be a private, owned regular file with mode 0600'), 'key_permissions:'),
    ('identity', ValueError('Identity directory must be owned by this user with mode 0700'), 'key_directory_permissions:'),
    ('identity', ValueError('secret'), 'identity: invalid configuration'),
])
def test_production_diagnostic_allowlist(stage, error, expected):
    def fail():
        raise error
    with pytest.raises(runtime.ProductionError) as result:
        runtime._checked(stage, fail)
    assert expected in str(result.value)
    assert 'secret' not in str(result.value)


def test_old_identity_path_diagnosed_before_key_or_radio_access(tmp_path, monkeypatch, capsys):
    config = tmp_path / 'config.toml'
    config.write_text('mode="repeater"\nidentity_path="~/old/identity.key"\n'
                      '[[radios]]\nid="test"\nhost="localhost"\n')
    monkeypatch.setattr(runtime, 'CONFIG', str(config))
    monkeypatch.setattr(sys, 'argv', ['runtime', 'start'])
    def forbidden(*args):
        pytest.fail('Must fail before trying to load the identity')
    monkeypatch.setattr(runtime, 'load_identity', forbidden)
    with pytest.raises(SystemExit) as result:
        runtime.main()
    assert result.value.code == 1
    message = capsys.readouterr().err
    assert 'identity_path:' in message
    assert '/etc/meshcore-repeater/identity.key' in message
    assert '~/old' not in message
