"""Sprint 3i: local peers only; JWT signing never contacts an auth service."""
import asyncio
import base64
import json
import time
from unittest.mock import Mock

import pytest
from openhop_core.protocol import LocalIdentity

from meshcore_repeater.cli import run
from meshcore_repeater.config import Config, RadioConfig, load_config
from meshcore_repeater.identity import create_identity
from meshcore_repeater.mqtt import MQTTConfig, Publisher, rx_message, observer_metadata
from meshcore_repeater.observer import record
from test_mqtt_observing import Broker, until, reception
from test_observer import Modem, rx_frame, mesh_packet


def jwt_config(**kwargs):
    return MQTTConfig(auth='jwt', tls=True, jwt_audience='mqtt.bsmesh.de',
                      transport='websockets', websocket_path='/', **kwargs)


def test_jwt_reference_format_signature_and_transport(monkeypatch):
    identity = LocalIdentity()
    key = identity.get_public_key().hex().upper()
    publisher = Publisher(jwt_config(port=8885, keepalive=55), 'West', key, identity=identity)
    monkeypatch.setenv('MQTT_PASSWORD', 'must-not-be-used')
    client = Mock()
    constructor = Mock(return_value=client)
    monkeypatch.setattr('paho.mqtt.client.Client', constructor)
    monkeypatch.setattr('meshcore_repeater.mqtt.time.time', lambda: 1800000000)
    publisher._client()
    username, token = client.username_pw_set.call_args.args
    assert username == 'v1_' + key
    header, claims, signature = token.split('.')
    decode = lambda part: json.loads(base64.urlsafe_b64decode(part + '=' * (-len(part) % 4)))
    assert decode(header) == dict(alg='Ed25519', typ='JWT')
    assert decode(claims) == dict(publicKey=key, aud='mqtt.bsmesh.de',
                                 iat=1800000000, exp=1800086400, owner=key)
    assert len(signature) == 128 and signature == signature.upper()
    assert identity.verify((header + '.' + claims).encode(), bytes.fromhex(signature))
    assert not publisher._renewal_due()
    monkeypatch.setattr('meshcore_repeater.mqtt.time.time', lambda: 1800086100)
    assert publisher._renewal_due()
    client.ws_set_options.assert_called_once_with(path='/')
    client.tls_set.assert_called_once_with()
    assert constructor.call_args.kwargs['transport'] == 'websockets'
    assert constructor.call_args.kwargs['reconnect_on_failure'] is False


@pytest.mark.parametrize('bad', [dict(auth='bogus'), dict(auth='jwt'),
    dict(websocket_path='mqtt'), dict(jwt_lifetime=0), dict(keepalive=True)])
def test_auth_validation(bad):
    with pytest.raises(ValueError):
        MQTTConfig(**bad)


def test_list_config_and_legacy(tmp_path):
    path = tmp_path / 'config.toml'
    radio = '[[radios]]\nid="west"\nhost="unused.invalid"\n'
    path.write_text(radio + '[mqtt]\nenabled=true\nhost="onair.invalid"\n')
    old = load_config(path)
    assert old.mqtt_brokers == (old.mqtt,)
    path.write_text(radio + '[[mqtt]]\nenabled=true\nhost="onair.invalid"\n'
                    '[[mqtt]]\nenabled=false\nhost="mqtt.bsmesh.de"\nport=8885\n'
                    'transport="websockets"\nwebsocket_path="/"\ntls=true\n'
                    'auth="jwt"\njwt_audience="mqtt.bsmesh.de"\nkeepalive=55\n')
    config = load_config(path)
    assert config.mqtt_brokers[0] == old.mqtt
    assert not config.mqtt_brokers[1].enabled
    assert config.mqtt_brokers[1].auth == 'jwt'
    path.write_text(radio + '[[mqtt]]\npassword="secret"\n')
    with pytest.raises(ValueError, match='unknown configuration option') as error:
        load_config(path)
    assert 'secret' not in str(error.value)


@pytest.mark.parametrize('failed', [None, 0, 1])
async def test_two_repeaters_two_brokers_independent(tmp_path, monkeypatch, failed):
    brokers = [Broker(), Broker()]
    servers = [await asyncio.start_server(b.handle, '127.0.0.1', 0) for b in brokers]
    for i, broker in enumerate(brokers):
        broker.reject = i == failed
    configs = tuple(MQTTConfig(enabled=True, host='127.0.0.1',
                              port=s.sockets[0].getsockname()[1], queue_size=4) for s in servers)
    publishers, tasks, peers, stops, keys = [], [], [], [], []
    def factory(*args):
        p = Publisher(*args)
        publishers.append(p)
        return p
    monkeypatch.setattr('meshcore_repeater.cli.Publisher', factory)
    try:
        for i in range(2):
            directory = tmp_path / str(i)
            directory.mkdir(mode=0o700)
            path = directory / 'identity.key'
            keys.append(create_identity(path).get_public_key().hex().upper())
            peer = await Modem().start()
            peers.append(peer)
            stop = asyncio.Event()
            stops.append(stop)
            config = Config(radios=(RadioConfig('radio', '127.0.0.1', peer.port),),
                            identity_path=str(path), mode='simulate', mqtt=configs)
            tasks.append(asyncio.create_task(run(config, stop, emit=lambda line: None)))
            writer = await asyncio.wait_for(peer.ready.get(), 3)
            # Invalid packets and duplicates must reach BOTH brokers before filters.
            for raw in [b'\xff', mesh_packet(), mesh_packet()]:
                writer.write(rx_frame(raw))
            await writer.drain()
        await until(lambda: len(publishers) == 4)
        assert len({p.client_id for p in publishers}) == 4
        healthy = [p for i, p in enumerate(publishers) if i % 2 != failed]
        await until(lambda: all(p.published == 4 for p in healthy))
        if failed is not None:
            broken = publishers[failed::2]
            await until(lambda: all(p.failures for p in broken))
            for p in broken:
                for _ in range(10):
                    p.observe(reception(), record(reception())['meshcore_id'])
            assert all(p.dropped == 9 and p.queue.qsize() == 4 for p in broken)
            for p in healthy:
                p.observe(reception(), record(reception())['meshcore_id'])
            await until(lambda: all(p.published == 5 for p in healthy))
            assert all(p.failures == p.dropped == 0 for p in healthy)
            brokers[failed].reject = False
            await until(lambda: all(p.published == 5 for p in broken), timeout=8)
        else:
            # Same serialized receptions, hashes, identities, RSSI and SNR.
            ordered = lambda b: sorted((topic, json.dumps(payload, sort_keys=True), flags)
                                       for topic, payload, flags in b.messages if topic.endswith("/packets"))
            assert ordered(brokers[0]) == ordered(brokers[1])
            assert {m[1]['origin_id'] for m in brokers[0].messages} == set(keys)
            assert len(brokers[0].messages) == 8
            assert all(len([m for m in b.messages if m[0].endswith("/status")]) == 2
                       for b in brokers)
    finally:
        for stop in stops:
            stop.set()
        await asyncio.gather(*tasks)
        for peer in peers:
            await peer.close()
        for server, broker in zip(servers, brokers):
            server.close()
            await server.wait_closed()
            for writer in broker.writers:
                writer.close()
            if broker.tasks:
                await asyncio.gather(*broker.tasks)
    assert all(not p.thread.is_alive() for p in publishers)


async def test_jwt_refresh_reconnect_and_failure_isolation(caplog):
    identity = LocalIdentity()
    key = identity.get_public_key().hex().upper()
    tokens, clients = [], []
    publisher = Publisher(jwt_config(), 'West', key, identity=identity)
    def factory():
        tokens.append(publisher._credentials())
        client = Mock()
        client.loop.side_effect = lambda **kw: (time.sleep(.002) or 0)
        client.is_connected.return_value = True
        client.publish.return_value.rc = 0
        client.publish.return_value.is_published.return_value = True
        clients.append(client)
        if len(tokens) == 1:
            raise ConnectionError('SECRET TOKEN MUST NOT BE LOGGED')
        return client
    publisher.client_factory = factory
    publisher.observe(reception(), record(reception())['meshcore_id'])
    publisher.start()
    try:
        await until(lambda: publisher.published == 1)
        assert publisher.failures == 1 and len(tokens) == 2
        publisher.token_refresh_at = 0
        await until(lambda: publisher.renewals == 1 and publisher.connections == 2)
        publisher.observe(reception(), record(reception())['meshcore_id'])
        await until(lambda: publisher.published == 2)
        assert len(tokens) == 3 and publisher.failures == 1
        assert tokens[0][1] != tokens[1][1]
        clients[1].disconnect.assert_called_once()
    finally:
        await asyncio.to_thread(publisher.close)
    assert 'SECRET' not in caplog.text
    assert all(token not in caplog.text for _, token in tokens)


async def test_disabled_broker_never_constructed(tmp_path, monkeypatch):
    path = tmp_path / 'identity.key'
    create_identity(path)
    factory = Mock(side_effect=AssertionError('disabled broker constructed'))
    monkeypatch.setattr('meshcore_repeater.cli.Publisher', factory)
    stop = asyncio.Event()
    stop.set()
    await run(Config(radios=(RadioConfig('r', 'unused.invalid'),), identity_path=str(path),
                     mqtt=(MQTTConfig(), MQTTConfig())), stop, emit=lambda line: None)
    factory.assert_not_called()


async def test_real_paho_wss_jwt_on_local_tls_peer(tmp_path, monkeypatch):
    """Real TLS + WebSocket + MQTT CONNECT/PUBLISH, using an ephemeral test CA."""
    import hashlib
    import ssl
    import struct
    import subprocess

    cert, keyfile = tmp_path / 'cert.pem', tmp_path / 'key.pem'
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes',
                    '-keyout', str(keyfile), '-out', str(cert), '-days', '1',
                    '-subj', '/CN=localhost', '-addext', 'subjectAltName=IP:127.0.0.1'],
                   check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, keyfile)
    monkeypatch.setenv('SSL_CERT_FILE', str(cert))
    identity = LocalIdentity()
    key = identity.get_public_key().hex().upper()
    messages, connects, errors, writers, tasks = [], [], [], [], set()

    def frame(payload):
        return b'\x82' + (bytes([len(payload)]) if len(payload) < 126 else
                          b'\x7e' + struct.pack('!H', len(payload))) + payload

    async def handle(reader, writer):
        tasks.add(asyncio.current_task())
        writers.append(writer)
        try:
            request = (await reader.readuntil(b'\r\n\r\n')).decode()
            assert request.startswith('GET / HTTP/1.1\r\n')
            headers = {name.lower(): value.strip() for name, value in
                       (line.split(':', 1) for line in request.split('\r\n')[1:] if ':' in line)}
            accept = base64.b64encode(hashlib.sha1((headers['sec-websocket-key'] +
                '258EAFA5-E914-47DA-95CA-C5AB0DC85B11').encode()).digest()).decode()
            writer.write(('HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\n'
                          'Connection: Upgrade\r\nSec-WebSocket-Protocol: mqtt\r\n'
                          f'Sec-WebSocket-Accept: {accept}\r\n\r\n').encode())
            await writer.drain()
            while True:
                head = await reader.readexactly(2)
                length = head[1] & 127
                assert head[1] & 128
                if length == 126:
                    length = int.from_bytes(await reader.readexactly(2), 'big')
                mask = await reader.readexactly(4)
                data = await reader.readexactly(length)
                data = bytes(b ^ mask[i % 4] for i, b in enumerate(data))
                offset = 1
                while data[offset] & 128:
                    offset += 1
                payload = data[offset + 1:]
                if data[0] == 0x10:
                    # MQTT 3.1.1 variable header, then client ID, username, password.
                    assert payload[:7] == b'\x00\x04MQTT\x04'
                    assert int.from_bytes(payload[8:10], 'big') == 55
                    parts, pos = [], 10
                    while pos < len(payload):
                        size = int.from_bytes(payload[pos:pos+2], 'big')
                        parts.append(payload[pos+2:pos+2+size].decode())
                        pos += 2 + size
                    client_id, username, token = parts
                    assert username == 'v1_' + key
                    header, claims, signature = token.split('.')
                    assert identity.verify((header + '.' + claims).encode(), bytes.fromhex(signature))
                    connects.append(client_id)
                    writer.write(frame(b'\x20\x02\x00\x00'))
                elif data[0] >> 4 == 3:
                    size = int.from_bytes(payload[:2], 'big')
                    messages.append((payload[2:2+size].decode(), json.loads(payload[4+size:])))
                    writer.write(frame(b'\x40\x02' + payload[2+size:4+size]))
                elif data[0] == 0xe0:
                    return
                else:
                    raise AssertionError(data[0])
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        except Exception as error:
            errors.append(error)
        finally:
            writer.close()
            await writer.wait_closed()
            tasks.discard(asyncio.current_task())

    server = await asyncio.start_server(handle, '127.0.0.1', 0, ssl=context)
    publisher = Publisher(jwt_config(host='127.0.0.1', port=server.sockets[0].getsockname()[1],
                                     keepalive=55), 'West', key, identity=identity)
    publisher.status_metadata = observer_metadata(None)
    publisher.start()
    try:
        publisher.observe(reception(), record(reception())['meshcore_id'])
        await until(lambda: publisher.published == 2 or errors)
        assert not errors
        assert connects == [publisher.client_id]
        assert messages[1:] == [(publisher.topic + '/packets',
                            rx_message(reception(), 'West', key, record(reception())['meshcore_id']))]
        assert messages[0][0] == publisher.topic + '/status'
        assert messages[0][1]['client_version'].startswith('meshcore-repeater/')
        publisher.token_refresh_at = 0
        await until(lambda: publisher.connections == 2 or errors)
        publisher.observe(reception(), record(reception())['meshcore_id'])
        await until(lambda: publisher.published == 4 or errors)
        assert not errors and publisher.failures == 0 and publisher.renewals == 1
        assert messages[1] == messages[3]
        assert messages[2][0] == publisher.topic + "/status"
    finally:
        await asyncio.to_thread(publisher.close)
        server.close()
        await server.wait_closed()
        for writer in writers:
            writer.close()
        if tasks:
            await asyncio.gather(*tasks)


def test_firmware_identity_jwt():
    from test_identity_cli import KEY
    identity = LocalIdentity(KEY)
    publisher = Publisher(jwt_config(), 'West', identity.get_public_key().hex().upper(), identity=identity)
    _, token = publisher._credentials()
    header, claims, signature = token.split('.')
    assert identity.verify((header + '.' + claims).encode(), bytes.fromhex(signature))


def test_broker_environment_credentials_are_independent(monkeypatch):
    monkeypatch.setenv('MQTT_USERNAME', 'onair-user')
    monkeypatch.setenv('MQTT_PASSWORD', 'onair-password')
    monkeypatch.setenv('SECOND_USER', 'second-user')
    monkeypatch.setenv('SECOND_PASSWORD', 'second-password')
    constructor = Mock(side_effect=[Mock(), Mock()])
    monkeypatch.setattr('paho.mqtt.client.Client', constructor)
    first = Publisher(MQTTConfig(), 'West', 'A' * 64)._client()
    second = Publisher(MQTTConfig(username_env='SECOND_USER', password_env='SECOND_PASSWORD'),
                       'West', 'A' * 64)._client()
    first.username_pw_set.assert_called_once_with('onair-user', 'onair-password')
    second.username_pw_set.assert_called_once_with('second-user', 'second-password')


def test_backoff_and_inflight_loss_are_per_publisher():
    waits = []
    publisher = Publisher(MQTTConfig(), 'West', 'A' * 64)
    other = Publisher(MQTTConfig(), 'West', 'A' * 64)
    client = Mock()
    client.loop.return_value = 0
    client.is_connected.return_value = True
    client.publish.side_effect = ConnectionError('secret')
    publisher.client_factory = lambda: client
    publisher.observe(reception(), record(reception())['meshcore_id'])
    def wait(delay):
        waits.append(delay)
        if len(waits) == 3:
            publisher.stopping.set()
        else:
            publisher.observe(reception(), record(reception())['meshcore_id'])
    publisher.stopping.wait = wait
    publisher._run()
    assert waits == [1, 2, 4]
    assert publisher.inflight_lost == publisher.failures == 3
    assert other.failures == other.inflight_lost == other.connections == 0
