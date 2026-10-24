"""Offline diagnostics must expose schema context, never configuration contents."""
import socket
import sys

import pytest

from meshcore_repeater import cli, runtime
from meshcore_repeater.config import load_config
from meshcore_repeater.config_errors import ConfigurationError
from test_rf import toml_rf

SECRET = 'SECRET-private-key-password-DO-NOT-PRINT'
RADIOS = '[[radios]]\nid="test"\nhost="localhost"\n'


@pytest.mark.parametrize('content, expected', [
    (RADIOS + f'[mqtt]\nport="{SECRET}"', 'mqtt.port: expected integer'),
    (RADIOS + '[mqtt]\nport=true', 'mqtt.port: expected integer'),
    (RADIOS + f'[mqtt]\npassword_env=["{SECRET}"]', 'mqtt.password_env: expected text'),
    (RADIOS + f'[mqtt]\n"{SECRET}"=1', 'mqtt: unknown configuration option'),
    (f'"{SECRET}"=1\n' + RADIOS, 'top-level: unknown configuration option'),
    (f'mqtt="{SECRET}"\n' + RADIOS, 'mqtt: expected a TOML table'),
    (RADIOS + '[radio]\n', 'radio.frequency_hz: missing required field'),
    (RADIOS + f'private_key_file="{SECRET}"', 'private_key_file: must be on the top-level TOML'),
    (RADIOS + f'[mqtt]\nidentity_path="{SECRET}"', 'identity_path: must be on the top-level TOML'),
    (f'private_key_file="{SECRET}"\nidentity_path="{SECRET}"\n' + RADIOS, 'Use only one'),
    (RADIOS + f'port="{SECRET}"', 'radios[0].port: expected integer'),
    (RADIOS + f'[regions]\nentries=["{SECRET}"]', 'regions.entries[0]: expected a TOML table'),
    (RADIOS + f'[[regions.entries]]\nname="{SECRET}"\nparent="unknown"', 'regions.entries[0]: Invalid public region name'),
    (RADIOS + '[routing_policy]\nflood_max=false', 'routing_policy.flood_max'),
    (RADIOS + '[noise_floor]\ninterval=0', 'noise_floor.interval'),
    (RADIOS + '[repeater]\nlatitude=999\nlongitude=0', 'repeater: Invalid repeater position'),
    (f'name="{SECRET}"\n' + RADIOS, 'name: required non-empty text'),
    (f'"{SECRET}" = [broken', 'TOML: invalid syntax'),
    (f'"{SECRET}"=1\n"{SECRET}"=2', 'TOML: invalid syntax'),
])
def test_diagnostics_on_both_entrypoints(tmp_path, monkeypatch, capsys, content, expected):
    path = tmp_path / (SECRET + '.toml')
    path.write_text(content)
    monkeypatch.setattr(runtime, 'CONFIG', str(path))
    for main, argv in ((runtime.main, ['runtime', 'preflight']),
                       (cli.main, ['cli', '--config', str(path), '--check-config'])):
        monkeypatch.setattr(sys, 'argv', argv)
        with pytest.raises(SystemExit) as error:
            main()
        assert error.value.code == 1
        output = capsys.readouterr()
        assert expected in output.err
        assert SECRET not in output.out + output.err
        assert 'Traceback' not in output.err


@pytest.mark.parametrize('mode', ['observe', 'simulate', 'repeater'])
def test_check_is_offline_and_does_not_read_or_create_identity(tmp_path, monkeypatch, capsys, mode):
    def forbidden(*args, **kwargs):
        pytest.fail('offline check attempted network, identity access or runtime startup')
    path = tmp_path / 'config.toml'
    identity = tmp_path / 'missing' / 'identity.key'
    path.write_text(f'mode="{mode}"\nprivate_key_file="{identity}"\n' + RADIOS +
                    'token_env="ABSENT_TOKEN"\n[mqtt]\nenabled=true\nhost="localhost"\n' + toml_rf())
    monkeypatch.delenv('ABSENT_TOKEN', raising=False)
    for name in ('load_identity', 'create_identity', '_main'):
        monkeypatch.setattr(cli, name, forbidden)
    monkeypatch.setattr(socket, 'socket', forbidden)
    monkeypatch.setattr(socket, 'getaddrinfo', forbidden)
    monkeypatch.setattr(sys, 'argv', ['cli', '--config', str(path), '--check-config'])
    cli.main()
    assert 'Configuration valid' in capsys.readouterr().out
    assert not identity.parent.exists()


def test_invalid_encoding_and_missing_file_are_safe(tmp_path, monkeypatch, capsys):
    path = tmp_path / SECRET
    path.write_bytes(b'\xff' + SECRET.encode())
    with pytest.raises(ConfigurationError, match='TOML: expected UTF-8'):
        load_config(path)
    path.unlink()
    monkeypatch.setattr(sys, 'argv', ['cli', '--config', str(path), '--check-config'])
    with pytest.raises(SystemExit):
        cli.main()
    assert SECRET not in capsys.readouterr().err


def test_live_rf_diagnostic_is_safe(tmp_path, monkeypatch, capsys):
    path = tmp_path / 'config.toml'
    path.write_text('mode="repeater"\n' + RADIOS)
    monkeypatch.setattr(sys, 'argv', ['cli', '--config', str(path), '--check-config'])
    with pytest.raises(SystemExit):
        cli.main()
    assert 'radio: repeater requires' in capsys.readouterr().err
    config = load_config(path)
    with pytest.raises(runtime.ProductionError, match='radio: repeater requires'):
        runtime._checked('rf_configuration', config.require_live_rf)
