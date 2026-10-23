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
