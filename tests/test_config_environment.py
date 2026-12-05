"""Offline environment migration and deployment contract checks."""
from dataclasses import asdict
import json
from pathlib import Path
import shutil
import subprocess

import pytest

from meshcore_repeater.config import load_config, environment_options
from meshcore_repeater.config_errors import ConfigurationError

ROOT = Path(__file__).resolve().parents[1]


def load(tmp_path, env, toml=''):
    path = tmp_path / 'config.toml'
    path.write_text(toml)
    return load_config(path, environ=env)


BASE = {'MCR_MODEM_ID': 'one', 'MCR_MODEM_HOST': 'localhost'}


def test_defaults_and_process_environment(tmp_path, monkeypatch):
    for key, value in BASE.items():
        monkeypatch.setenv(key, value)
    path = tmp_path / 'empty.toml'
    path.write_text('')
    cfg = load_config(path)
    assert cfg.radios[0].port == 5055
    assert cfg.mode == 'observe'
    assert cfg.airtime_budget_factor == 99
    assert not cfg.companion.enabled
    assert not cfg.mqtt_brokers[0].enabled


def test_scalar_types_and_precedence(tmp_path):
    cfg = load(tmp_path, dict(BASE, MCR_NAME='new', MCR_MODEM_PORT='5056',
               MCR_REPEATER_LATITUDE='52.0', MCR_REPEATER_LONGITUDE='10',
               MCR_ACK_EXTRA_TRANSMISSIONS='1', MCR_COMPANION_ENABLED='TRUE',
               MCR_HEARTBEAT_INTERVAL='2.5'), 'name="old"\n[ack]\nspacing_ms=400\n')
    assert cfg.name == 'new'
    assert cfg.radios[0].port == 5056
    assert cfg.repeater.latitude == 52.0
    assert cfg.ack.extra_transmissions == 1 and cfg.ack.spacing_ms == 400
    assert cfg.companion.enabled and cfg.heartbeat_interval == 2.5


@pytest.mark.parametrize('variable,value,diagnostic', [
    ('MCR_MODEM_PORT', 'secret', 'MCR_MODEM_PORT'),
    ('MCR_MODEM_PORT', '70000', 'radios[0].port'),
    ('MCR_COMPANION_ENABLED', 'yes-secret', 'MCR_COMPANION_ENABLED'),
    ('MCR_HEARTBEAT_INTERVAL', 'nan', 'MCR_HEARTBEAT_INTERVAL'),
    ('MCR_REPEATER_LATITUDE', 'inf', 'MCR_REPEATER_LATITUDE'),
    ('MCR_LOGGING_LEVEL', 'secret', 'logging'),
    ('MCR_UNKNOWN', 'secret', 'unknown MCR_ option'),
])
def test_invalid_values_are_redacted(tmp_path, variable, value, diagnostic):
    with pytest.raises(ConfigurationError) as error:
        load(tmp_path, dict(BASE, **{variable: value}))
    assert diagnostic in str(error.value)
    assert 'secret' not in str(error.value)


def test_complete_legacy_migration_preserves_models_and_rules(tmp_path):
    source = (ROOT / 'config.example.toml').read_text()
    source += '\n[regions]\nhome="local"\n[[regions.entries]]\nname="local"\nallow_flood=true\n'
    original = load(tmp_path, {}, source)
    env = {}
    data = asdict(original)
    for variable, (path, kind) in environment_options().items():
        if path[:1] == ('mqtt',) and path[1] == 1:
            continue
        value = data
        for part in path:
            if part == 0 and isinstance(value, dict):
                continue  # legacy single MQTT table
            value = value[part]
        if value is None:
            continue
        # Explicit radio is the single airtime source, as in the legacy input.
        if len(path) == 1 and path[0] in ('spreading_factor', 'bandwidth', 'coding_rate', 'preamble_length'):
            continue
        env[variable] = str(value).lower() if kind is bool else str(value)
    structure = '[regions]\n[[regions.entries]]\nname="local"\nallow_flood=true\n'
    migrated = load(tmp_path, env, structure)
    assert migrated == original
    # Environment overrides also work on a full legacy configuration.
    assert load(tmp_path, env, source) == original


def test_alias_environment_override(tmp_path):
    cfg = load(tmp_path, dict(BASE, MCR_IDENTITY_PATH='/new.key'), 'private_key_file="/old.key"')
    assert cfg.identity_path == '/new.key'


def test_mqtt_list_shape_and_independent_credentials(tmp_path):
    cfg = load(tmp_path, dict(BASE, MCR_MQTT_1_HOST='first', MCR_MQTT_1_ENABLED='1'))
    assert not isinstance(cfg.mqtt, tuple)
    env = dict(BASE, MCR_MQTT_1_HOST='first', MCR_MQTT_1_USERNAME='secret-one',
               MCR_MQTT_1_PASSWORD='secret-two', MCR_MQTT_1_USERNAME_ENV='OLD_USER',
               MCR_MQTT_1_PASSWORD_ENV='OLD_PASSWORD', MCR_MQTT_2_ENABLED='true',
               MCR_MQTT_2_HOST='mqtt.bsmesh.de', MCR_MQTT_2_AUTH='jwt',
               MCR_MQTT_2_JWT_AUDIENCE='mqtt.bsmesh.de',
               MCR_MQTT_2_TLS='1', MCR_MQTT_2_TRANSPORT='websockets',
               MCR_MQTT_2_WEBSOCKET_PATH='/', MCR_MQTT_2_PORT='8885')
    cfg = load(tmp_path, env, '[[mqtt]]\nclient_id="existing-{public_key}"\n[[mqtt]]\n[[mqtt]]\nhost="third"\n')
    assert len(cfg.mqtt_brokers) == 3
    assert cfg.mqtt_brokers[0].client_id == 'existing-{public_key}'
    assert cfg.mqtt_brokers[0].username_env == 'MCR_MQTT_1_USERNAME'
    assert cfg.mqtt_brokers[0].password_env == 'MCR_MQTT_1_PASSWORD'
    assert cfg.mqtt_brokers[1].auth == 'jwt'
    assert cfg.mqtt_brokers[1].websocket_path == '/'
    assert cfg.mqtt_brokers[2].host == 'third'
    assert 'secret' not in repr(cfg)
    assert isinstance(load(tmp_path, BASE, '[[mqtt]]\n').mqtt, tuple)


def example_env(instance):
    return dict(line.split('=', 1) for line in
                (ROOT / 'instances' / instance / '.env.example').read_text().splitlines()
                if line and not line.startswith('#'))


def test_instances_have_independent_models(tmp_path):
    configs = [load(tmp_path, example_env(name)) for name in ('rodeland', 'ost')]
    assert configs[0].name != configs[1].name
    assert configs[0].radios[0].host != configs[1].radios[0].host
    assert configs[0].radio.sync_word == 0x12
    assert not configs[0].companion.enabled
    enabled = load(tmp_path, dict(example_env('ost'), MCR_COMPANION_ENABLED='true'))
    assert enabled.companion.enabled
    assert not configs[1].companion.enabled


def test_compose_offline_validation_and_identity_isolation(tmp_path, monkeypatch):
    if not shutil.which('docker'):
        pytest.skip('Docker Compose CLI unavailable')
    shutil.copy(ROOT / 'compose.yaml', tmp_path / 'compose.yaml')
    config_dir = tmp_path / 'config'
    monkeypatch.setenv('REPEATER_CONFIG_DIR', str(config_dir))
    for variable in ('REPEATER_UID', 'REPEATER_GID',
                     'REPEATER_RODELAND_COMPANION_PUBLISH', 'REPEATER_OST_COMPANION_PUBLISH'):
        monkeypatch.delenv(variable, raising=False)
    for name in ('rodeland', 'ost'):
        directory = config_dir / name
        directory.mkdir(parents=True)
        shutil.copy(ROOT / 'instances' / name / '.env.example', directory / '.env')
    # config parses locally: no daemon, modem, keys or broker is contacted.
    result = subprocess.run(['docker', 'compose', '--project-directory', str(tmp_path),
                             'config', '--format', 'json'], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    services = json.loads(result.stdout)['services']
    assert set(services) == {'rodeland', 'ost'}
    assert sum('build' in svc for svc in services.values()) == 1
    for name, svc in services.items():
        assert svc['image'] == 'meshcore-repeater:local'
        assert svc['user'] == '10001:10001' and svc['read_only']
        assert svc['cap_drop'] == ['ALL']
        assert svc['security_opt'] == ['no-new-privileges:true']
        assert svc['restart'] == 'unless-stopped'
        assert svc['healthcheck'] == {'disable': True}
        assert len(svc['tmpfs']) == 2
        assert svc['logging']['options']['max-file'] == '3'
        assert svc['environment']['MCR_NAME'] == name
        assert svc['ports'][0]['host_ip'] == '127.0.0.1'
        mount, = svc['volumes']
        assert mount['source'] == str(config_dir / name)
        assert mount['target'] == '/etc/meshcore-repeater'
        assert mount['read_only'] and not mount['bind']['create_host_path']
    assert services['rodeland']['ports'][0]['published'] != services['ost']['ports'][0]['published']


def test_local_instance_material_ignored():
    for name in ('rodeland', 'ost'):
        for file in ('.env', 'scopes.toml', 'identity.key', 'companion.key', 'backup.toml'):
            assert subprocess.run(['git', 'check-ignore', '-q', f'instances/{name}/{file}']).returncode == 0
        for file in ('.env.example', 'scopes.example.toml'):
            assert subprocess.run(['git', 'check-ignore', '-q', f'instances/{name}/{file}']).returncode == 1


@pytest.mark.parametrize('toml,env', [
    ('mqtt="bad"', {'MCR_MQTT_1_HOST': 'localhost'}),
    ('companion=[]', {'MCR_COMPANION_ENABLED': 'false'}),
    ('radios="bad"', BASE),
    ('', dict(BASE, MCR_ACK_SPACING_MS='')),
    ('', dict(BASE, MCR_COMPANION_ENABLED='')),
])
def test_invalid_structures_and_empty_typed_values(tmp_path, toml, env):
    with pytest.raises(ConfigurationError):
        load(tmp_path, env, toml)


def test_empty_strings_and_existing_credential_names(tmp_path):
    cfg = load(tmp_path, dict(BASE, MCR_REPEATER_OWNER_INFO='', MQTT_USERNAME='old-secret'),
               '[repeater]\nowner_info="old"\n[mqtt]\nusername_env="MQTT_USERNAME"\n')
    assert cfg.repeater.owner_info == ''
    assert cfg.mqtt.username_env == 'MQTT_USERNAME'
    assert 'old-secret' not in repr(cfg)
