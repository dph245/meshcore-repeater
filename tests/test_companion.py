"""Offline companion tests: real loopback TCP, synthetic identities, no RF."""
import asyncio
from dataclasses import replace
from pathlib import Path
import socket
import struct
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from meshcore.events import EventType
from meshcore.reader import MessageReader
from openhop_core.hardware.tcp_radio import TCPLoRaRadio
from openhop_core.protocol import Packet
from openhop_core.companion.constants import ERR_CODE_ILLEGAL_ARG, ERR_CODE_UNSUPPORTED_CMD

from meshcore_repeater import companion
from meshcore_repeater.cli import run
from meshcore_repeater.config import CompanionConfig, load_config
from meshcore_repeater.config_errors import ConfigurationError
from meshcore_repeater.identity import create_identity
from meshcore_repeater.radio import RepeaterRadio, RxOnlyRadio
from meshcore_repeater.repeater import ManagedDispatcher
from test_repeater import config, live_rf


@pytest.fixture(autouse=True)
def spy_tx(monkeypatch):
    spies = []
    for cls, name in ((TCPLoRaRadio, 'send'), (RxOnlyRadio, 'send'),
                      (RepeaterRadio, 'send'), (ManagedDispatcher, 'send_packet')):
        spy = AsyncMock(side_effect=AssertionError('Companion reached RF/TX scheduler'))
        monkeypatch.setattr(cls, name, spy)
        spies.append(spy)
    yield spies
    for spy in spies:
        assert spy.call_count == 0


def free_port():
    with socket.socket() as sock:
        sock.bind(('127.0.0.1', 0))
        return sock.getsockname()[1]


@pytest.fixture
def cfg():
    # Do not leave generated keys in retained pytest artifacts.
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        repeater = create_identity(root / 'repeater.key')
        create_identity(root / 'companion.key')
        yield config(mode='simulate', identity_path=str(root / 'repeater.key'), radio=live_rf(),
                     companion=CompanionConfig(enabled=True, identity_path=str(root / 'companion.key'),
                                               tcp_port=free_port())), repeater


@pytest.fixture
async def service(cfg):
    settings, identity = cfg
    instance = await companion.start_companion(settings, identity)
    assert instance is not None
    try:
        yield instance
    finally:
        await instance.stop()
    assert not instance.server._clients
    assert instance.server._writer_task is None


def frame(body):
    return b'<' + struct.pack('<H', len(body)) + body


async def read_frame(reader):
    header = await asyncio.wait_for(reader.readexactly(3), 2)
    assert header[0] == 0x3e
    body = await asyncio.wait_for(reader.readexactly(struct.unpack('<H', header[1:])[0]), 2)
    return header + body


async def connect(service):
    return await asyncio.open_connection('127.0.0.1', service.server.port)


async def disconnect(service, writer):
    writer.close()
    await writer.wait_closed()
    async with asyncio.timeout(2):
        while service.server._occupied:
            await asyncio.sleep(0.001)


@pytest.mark.parametrize('enabled', [True, False])
def test_config_load(tmp_path, enabled):
    path = tmp_path / 'test.toml'
    path.write_text('[[radios]]\nid="lab"\nhost="localhost"\n[companion]\n'
                    f'enabled={str(enabled).lower()}\n')
    options = load_config(path).companion
    assert options == CompanionConfig(enabled=enabled)
    assert not CompanionConfig().enabled


@pytest.mark.parametrize('field,value', [('enabled', 'true'), ('name', ''), ('name', 'ä' * 16),
    ('identity_path', ''), ('bind_host', '\n'), ('tcp_port', True), ('tcp_port', 0), ('tcp_port', 65536)])
def test_config_errors(field, value):
    with pytest.raises(ConfigurationError, match='companion.' + field):
        CompanionConfig(**{field: value})


async def test_disabled_has_no_identity_or_socket(cfg, monkeypatch):
    settings, _ = cfg
    load = Mock(side_effect=AssertionError('identity loaded'))
    start = AsyncMock(side_effect=AssertionError('port opened'))
    monkeypatch.setattr(companion, 'load_identity', load)
    monkeypatch.setattr(companion.ConnectionFrameServer, 'start', start)
    assert await companion.start_companion(replace(settings, companion=CompanionConfig()), None) is None
    load.assert_not_called()
    start.assert_not_called()


async def test_identity_persists_and_never_overwritten(cfg):
    settings, repeater = cfg
    path = Path(settings.companion.identity_path)
    before = path.read_bytes()
    keys = []
    for _ in range(2):
        service = await companion.start_companion(settings, repeater)
        assert service is not None
        keys.append(service.bridge.get_public_key())
        await service.stop()
    assert keys[0] == keys[1] != repeater.get_public_key()
    assert path.read_bytes() == before
    path.write_bytes(b'bad-key')
    assert await companion.start_companion(settings, repeater) is None
    assert path.read_bytes() == b'bad-key'
    path.unlink()
    assert await companion.start_companion(settings, repeater) is None
    assert not path.exists()


async def test_same_identity_and_missing_radio_isolated(cfg, caplog):
    settings, repeater = cfg
    # Different paths containing the same key must also be rejected.
    Path(settings.companion.identity_path).write_bytes(Path(settings.identity_path).read_bytes())
    assert await companion.start_companion(settings, repeater) is None
    assert 'identities must differ' in caplog.text
    assert await companion.start_companion(replace(settings, radio=None), repeater) is None
    assert 'explicit [radio]' in caplog.text


async def test_golden_handshake_and_client_parser(service, cfg):
    reader, writer = await connect(service)
    try:
        # Coalesced commands, independent of TCP segment boundaries.
        writer.write(frame(b'\x01\x03      mccli') + frame(b'\x16\x03'))
        await writer.drain()
        self_wire = await read_frame(reader)
        device_wire = await read_frame(reader)
        settings, _ = cfg
        expected_self = (bytes([5, 1, 22, 22]) + service.bridge.get_public_key()
                         + bytes(12) + struct.pack('<II', 869618, 62500)
                         + bytes([8, 8]) + settings.companion.name.encode())
        assert self_wire == b'>' + struct.pack('<H', len(expected_self)) + expected_self
        expected_device = (bytes([13, 13, 255, 40]) + bytes(4 + 12)
                           + b'Virtual Companion (connection-only)'.ljust(40, b'\0')
                           + b'13.0 / 3k-A'.ljust(20, b'\0') + bytes(2))
        assert device_wire == b'>\x52\x00' + expected_device
        dispatcher = SimpleNamespace(dispatch=AsyncMock())
        parser = MessageReader(dispatcher)
        await parser.handle_rx(bytearray(self_wire[3:]))
        await parser.handle_rx(bytearray(device_wire[3:]))
        own, device = [call.args[0] for call in dispatcher.dispatch.await_args_list]
        assert own.type == EventType.SELF_INFO
        assert own.payload['public_key'] == service.bridge.get_public_key().hex()
        assert own.payload['radio_freq'] == 869.618
        assert own.payload['radio_bw'] == 62.5
        assert own.payload['name'] == settings.companion.name
        assert device.type == EventType.DEVICE_INFO
        assert device.payload['fw ver'] == 13
        assert device.payload['path_hash_mode'] == 0
        assert device.payload['repeat'] is False
        # Fragment both header and body down to individual writes.
        for byte in frame(b'\x05'):
            writer.write(bytes([byte]))
            await writer.drain()
            await asyncio.sleep(0)
        wire = await read_frame(reader)
        assert wire[:4] == b'>\x05\x00\x09'
        assert abs(struct.unpack('<I', wire[4:])[0] - int(time.time())) <= 2
        writer.write(frame(b'\x17'))
        assert await read_frame(reader) == b'>\x01\x00\x0f'
    finally:
        await disconnect(service, writer)


async def test_every_other_opcode_rejected_and_bridge_tx_blocked(service):
    reader, writer = await connect(service)
    try:
        for opcode in range(256):
            if opcode in (1, 5, 22, 23):
                continue
            # Full-sized bodies also prevent accidental pass-through of a
            # valid RF command hidden behind a too-short test request.
            writer.write(frame(bytes([opcode]) + bytes(175)))
            assert await read_frame(reader) == bytes([62, 2, 0, 1, ERR_CODE_UNSUPPORTED_CMD])
        assert not await service.bridge._send_packet(Packet(), wait_for_ack=True, expected_crc=123)
        assert not await service.bridge.advertise(flood=True)
        assert not await companion.reject_tx(Packet(), arbitrary='automatic reply')
    finally:
        await disconnect(service, writer)


@pytest.mark.parametrize('body', [b'', b'\x01', b'\x16'])
async def test_malformed_commands(service, body):
    reader, writer = await connect(service)
    writer.write(frame(body))
    assert await read_frame(reader) == bytes([62, 2, 0, 1, ERR_CODE_ILLEGAL_ARG])
    await disconnect(service, writer)


@pytest.mark.parametrize('partial', [b'<', b'<\x04', b'<\x04\x00\x01', b'<\xb1\x00', b'<\xff\xff'])
async def test_bad_length_disconnect_and_reconnect(service, partial):
    reader, writer = await connect(service)
    writer.write(partial)
    await writer.drain()
    if partial in (b'<\xb1\x00', b'<\xff\xff'):
        assert await asyncio.wait_for(reader.read(), 2) == b''
    await disconnect(service, writer)
    reader, writer = await connect(service)
    writer.write(frame(b'\x17'))
    assert await read_frame(reader) == b'>\x01\x00\x0f'
    await disconnect(service, writer)


async def test_one_client_rejected_then_reconnect(service):
    reader, writer = await connect(service)
    writer.write(frame(b'\x16\x03'))
    await read_frame(reader)
    other_reader, other_writer = await connect(service)
    assert await asyncio.wait_for(other_reader.read(), 2) == b''
    other_writer.close()
    await other_writer.wait_closed()
    writer.write(frame(b'\x17'))
    assert await read_frame(reader) == b'>\x01\x00\x0f'
    await disconnect(service, writer)
    reader, writer = await connect(service)
    writer.write(frame(b'\x16\x03'))
    assert (await read_frame(reader))[3:5] == bytes([13, 13])
    await disconnect(service, writer)


async def test_stop_with_incomplete_client(service):
    reader, writer = await connect(service)
    writer.write(b'<\x10\x00\x01')
    await writer.drain()
    await asyncio.sleep(0)
    await asyncio.wait_for(service.stop(), 2)
    try:
        assert await asyncio.wait_for(reader.read(), 2) == b''
    except ConnectionResetError:
        pass  # Closing with unread inbound bytes may produce TCP RST.
    finally:
        writer.close()
        try:
            await writer.wait_closed()
        except ConnectionResetError:
            pass


async def test_command_exception_isolated(service):
    reader, writer = await connect(service)
    service.server._cmd_handlers[5] = AsyncMock(side_effect=RuntimeError('test'))
    writer.write(frame(b'\x05'))
    assert await read_frame(reader) == bytes([62, 2, 0, 1, ERR_CODE_ILLEGAL_ARG])
    writer.write(frame(b'\x17'))
    assert await read_frame(reader) == b'>\x01\x00\x0f'
    await disconnect(service, writer)


@pytest.mark.parametrize('failure', ['bind', 'identity', 'tcp'])
async def test_repeater_lifecycle_survives_companion_errors(cfg, monkeypatch, failure):
    settings, _ = cfg
    blocker = None
    if failure == 'bind':
        blocker = await asyncio.start_server(lambda r, w: w.close(), '127.0.0.1', settings.companion.tcp_port)
    elif failure == 'identity':
        Path(settings.companion.identity_path).unlink()
    stopped = asyncio.Event()
    radio = Mock(radio_id='lab', generation=0, _receive_ready=True, rf_ready=True)
    radio.heartbeat = AsyncMock()
    radio.send = AsyncMock(side_effect=AssertionError('RF send'))
    # Exercise the actual repeater lifecycle with a fake modem, no RX input.
    task = asyncio.create_task(run(replace(settings, mode='repeater', heartbeat_interval=0.05), stopped,
                                   factory=Mock(return_value=radio), emit=lambda _: None, enable_rf_tx=True))
    try:
        async with asyncio.timeout(3):
            while radio.heartbeat.await_count == 0:
                assert not task.done()
                await asyncio.sleep(0.01)
        if failure == 'tcp':
            reader, writer = await asyncio.open_connection('127.0.0.1', settings.companion.tcp_port)
            writer.write(b'<\xff\xff')
            assert await asyncio.wait_for(reader.read(), 2) == b''
            writer.close()
            await writer.wait_closed()
        assert not task.done()
    finally:
        stopped.set()
        await asyncio.wait_for(task, 3)
        if blocker:
            blocker.close()
            await blocker.wait_closed()
    radio.send.assert_not_called()
    radio.cleanup.assert_called_once()


async def test_real_client_handshake_and_reconnect(service):
    from meshcore import MeshCore

    for _ in range(2):
        client = await MeshCore.create_tcp('127.0.0.1', service.server.port, default_timeout=1)
        assert client is not None
        try:
            assert client.self_info['public_key'] == service.bridge.get_public_key().hex()
            assert (await client.commands.send_device_query()).type == EventType.DEVICE_INFO
            assert (await client.commands.send_advert(flood=True)).type == EventType.ERROR
        finally:
            await client.disconnect()
        async with asyncio.timeout(2):
            while service.server._occupied:
                await asyncio.sleep(0.001)


async def test_identity_permissions_and_observe_fallback(cfg):
    settings, repeater = cfg
    instance = await companion.start_companion(settings, None)
    assert instance is not None
    await instance.stop()
    path = Path(settings.companion.identity_path)
    path.chmod(0o644)
    assert await companion.start_companion(settings, repeater) is None
    path.chmod(0o600)
    Path(settings.identity_path).unlink()
    assert await companion.start_companion(settings, None) is None


async def test_two_instances_do_not_share_identity_or_session(service, cfg):
    settings, repeater = cfg
    path = Path(settings.companion.identity_path).with_name('second.key')
    create_identity(path)
    second = await companion.start_companion(replace(settings, companion=replace(
        settings.companion, identity_path=str(path), tcp_port=free_port())), repeater)
    assert second is not None
    try:
        assert second.bridge.get_public_key() != service.bridge.get_public_key()
        for instance in (service, second):
            reader, writer = await connect(instance)
            writer.write(frame(b'\x01\x03      mccli'))
            assert (await read_frame(reader))[7:39] == instance.bridge.get_public_key()
            await disconnect(instance, writer)
        await second.stop()
        reader, writer = await connect(service)
        writer.write(frame(b'\x17'))
        assert await read_frame(reader) == b'>\x01\x00\x0f'
        await disconnect(service, writer)
    finally:
        await second.stop()


async def test_cleanup_error_does_not_skip_bridge_stop():
    server = SimpleNamespace(stop=AsyncMock(side_effect=RuntimeError('private detail')))
    bridge = SimpleNamespace(stop=AsyncMock())
    await companion.CompanionService(bridge, server).stop()
    bridge.stop.assert_awaited_once()
