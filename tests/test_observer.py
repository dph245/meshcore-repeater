import asyncio
import json
import signal
import struct
import sys
from unittest.mock import Mock

import pytest
from openhop_core.hardware import protocol_constants as p
from openhop_core.hardware.tcp_radio import TCPLoRaRadio
from openhop_core.protocol import Packet

from meshcore_repeater.config import Config, RadioConfig, load_config
from meshcore_repeater.cli import run
from meshcore_repeater.observer import record, format_record
from meshcore_repeater.radio import Reception, RxOnlyRadio, TxBlockedError


def mesh_packet():
    packet = Packet()
    packet.header = (2 << 2) | 1  # flood ACK, structurally valid
    packet.payload = bytearray(b"abcd")
    packet.payload_len = 4
    return packet.write_to()


def rx_frame(data, rssi=-80, snr=25):
    return p.build_frame(p.CMD_RX_PACKET, struct.pack("<hhh", rssi, snr, rssi) + data)


class Modem:
    """Loopback-only binary protocol peer. Records every outbound command."""
    def __init__(self, allow_tx=False):
        self.allow_tx = allow_tx
        self.version = b"v1.4.0-heltec"
        self.set_ack = None
        self.get_echo = None
        self.reject_config = False
        self.frames = []
        self.commands = []
        self.writers = []
        self.tasks = set()
        self.ready = asyncio.Queue()

    async def start(self):
        self.server = await asyncio.start_server(self.handle, "127.0.0.1", 0)
        self.port = self.server.sockets[0].getsockname()[1]
        return self

    async def handle(self, reader, writer):
        task = asyncio.current_task()
        self.tasks.add(task)
        self.writers.append(writer)
        try:
            while True:
                header = await reader.readexactly(4)
                size = int.from_bytes(header[2:4], "little")
                tail = await reader.readexactly(size + 2)
                cmd = header[1]
                assert header + tail == p.build_frame(cmd, tail[:-2])
                self.commands.append(cmd)
                self.frames.append((cmd, tail[:-2]))
                replies = {p.CMD_PING: p.CMD_PONG, p.CMD_AUTH: p.CMD_AUTH_OK,
                           p.CMD_RX_START: p.CMD_RX_STARTED}
                if self.allow_tx:
                    replies.update({p.CMD_GET_VERSION: p.CMD_VERSION_RESP,
                                    p.CMD_SET_CONFIG: p.CMD_CONFIG_RESP,
                                    p.CMD_GET_CONFIG: p.CMD_CONFIG_RESP})
                    replies.update({p.CMD_CAD_REQUEST: p.CMD_CAD_RESP, p.CMD_TX_REQUEST: p.CMD_TX_DONE})
                assert cmd in replies, f"Forbidden command reached modem: {cmd}"
                payload = b"\x00" if cmd == p.CMD_CAD_REQUEST else b""
                if cmd == p.CMD_GET_VERSION:
                    payload = self.version
                elif cmd == p.CMD_SET_CONFIG:
                    self.rf_config = tail[:-2]
                    payload = self.rf_config if self.set_ack is None else self.set_ack
                    if self.reject_config:
                        replies[cmd], payload = p.CMD_ERROR, b"\x03"
                elif cmd == p.CMD_GET_CONFIG:
                    payload = self.rf_config if self.get_echo is None else self.get_echo
                if cmd == p.CMD_TX_REQUEST:
                    payload = struct.pack("<I", 100000)
                writer.write(p.build_frame(replies[cmd], payload))
                await writer.drain()
                if cmd == p.CMD_RX_START:
                    await self.ready.put(writer)
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()
            self.tasks.discard(task)

    async def close(self):
        self.server.close()
        await self.server.wait_closed()
        for writer in self.writers:
            writer.close()
        if self.tasks:
            await asyncio.gather(*self.tasks)


@pytest.fixture
async def modem():
    peer = await Modem().start()
    yield peer
    await peer.close()


def test_config(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text('[[radios]]\nid="a"\nhost="127.0.0.1"\n')
    assert load_config(path).radios[0].port == 5055
    for text in ('', 'format="xml"', '[[radios]]\nid="a"\nhost="x"\nport=true',
                 '[[radios]]\nid="a"\nhost="x"\nconnect_timeout=nan',
                 '[[radios]]\nid="a"\nhost="x"\ntx_enabled=true',
                 '[[radios]]\nid="a"\nhost="x"\n[[radios]]\nid="a"\nhost="y"'):
        path.write_text(text)
        with pytest.raises(ValueError):
            load_config(path)


def test_packet_records():
    data = mesh_packet()
    good = record(Reception("2026-01-01T00:00:00+00:00", "a", data, -70, -1.5))
    assert good["valid"] and good["packet_type"] == 2 and good["routing_mode"] == 1
    packet = Packet()
    packet.read_from(data)
    assert good["packet_hash"] == packet.calculate_packet_hash().hex()
    assert json.loads(format_record(good, "jsonl")) == good
    assert "RSSI=-70dBm SNR=-1.5dB" in format_record(good, "human")
    for bad in (b"", b"\x01", b"\xff\x00", b"\x01\x03a"):
        item = record(Reception("now", "a", bad, -90, 0))
        assert not item["valid"] and item["error"] and item["packet_hash"] is None


async def test_tx_gate_all_commands_and_bypasses():
    radio = RxOnlyRadio(radio_id="a", on_receive=lambda r: None, host="unused")
    sock = Mock()
    radio._sock = sock
    try:
        with pytest.raises(TxBlockedError):
            await radio.send(mesh_packet())
        for cmd in range(256):
            if cmd not in (p.CMD_AUTH, p.CMD_PING, p.CMD_RX_START):
                with pytest.raises(TxBlockedError):
                    radio._sock_write(p.build_frame(cmd))
        with pytest.raises(TxBlockedError):
            await radio._send_command(p.CMD_TX_REQUEST, mesh_packet(), p.CMD_TX_DONE)
        for frame in (b"", p.build_frame(p.CMD_PING) + p.build_frame(p.CMD_TX_REQUEST),
                      p.build_frame(p.CMD_PING, b"hidden"), p.build_frame(p.CMD_PING)[:-1]):
            with pytest.raises(TxBlockedError):
                radio._sock_write(frame)
        # Even a deliberate call to inherited send cannot reach the socket.
        radio._initialized = True
        radio.lbt_enabled = False
        assert await TCPLoRaRadio.send(radio, mesh_packet()) is None
        sock.sendall.assert_not_called()
    finally:
        radio.cleanup()


async def test_tcp_rx_burst_reconnect_and_shutdown(modem):
    received = asyncio.Queue()
    radio = RxOnlyRadio(radio_id="north", on_receive=received.put_nowait,
                        host="127.0.0.1", port=modem.port, token="test-token")
    radio.set_event_loop(asyncio.get_running_loop())
    try:
        assert await asyncio.to_thread(radio.begin)
        writer = await asyncio.wait_for(modem.ready.get(), 2)
        data = mesh_packet()
        # Same bytes twice, distinct metrics, plus invalid mesh and corrupt envelope.
        corrupt = bytearray(rx_frame(data))
        corrupt[-1] ^= 1
        writer.write(bytes(corrupt) + p.build_frame(p.CMD_RX_PACKET, b"short")
                     + rx_frame(data, -60, 75) + rx_frame(data, -95, -20)
                     + rx_frame(b""))
        await writer.drain()
        observations = [await asyncio.wait_for(received.get(), 2) for _ in range(3)]
        assert [(r.radio_id, r.rssi, r.snr) for r in observations[:2]] == [
            ("north", -60, 7.5), ("north", -95, -2.0)]
        assert observations[0].timestamp.endswith("+00:00")
        assert record(observations[0])["packet_hash"] == record(observations[1])["packet_hash"]
        assert not record(observations[2])["valid"]
        writer.close()
        await writer.wait_closed()
        writer = await asyncio.wait_for(modem.ready.get(), 5)
        writer.write(rx_frame(data))
        await writer.drain()
        assert (await asyncio.wait_for(received.get(), 2)).data == data
        await radio.heartbeat()
        assert modem.commands.count(p.CMD_RX_START) == 2
        assert set(modem.commands) == {p.CMD_AUTH, p.CMD_PING, p.CMD_RX_START}
    finally:
        await asyncio.to_thread(radio.cleanup)
    assert not radio._rx_thread.is_alive() and radio._sock is None
    assert received.empty()


def test_single_radio_scope():
    with pytest.raises(ValueError, match="exactly one"):
        Config((RadioConfig("a", "127.0.0.1"), RadioConfig("b", "127.0.0.2")))


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGTERM])
async def test_cli_signals(modem, tmp_path, sig):
    config = tmp_path / "config.toml"
    config.write_text(f'[[radios]]\nid="a"\nhost="127.0.0.1"\nport={modem.port}\n')
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-m", "meshcore_repeater.cli", "--config", str(config),
        stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE)
    try:
        await asyncio.wait_for(modem.ready.get(), 3)
        process.send_signal(sig)
        _, errors = await asyncio.wait_for(process.communicate(), 5)
        assert process.returncode == 0, errors.decode()
    finally:
        if process.returncode is None:
            process.kill()
            await process.wait()


async def test_missing_credentials_open_no_radio(monkeypatch):
    monkeypatch.delenv("TEST_ABSENT_TOKEN", raising=False)
    factory = Mock()
    config = Config((RadioConfig("a", "localhost", token_env="TEST_ABSENT_TOKEN"),))
    with pytest.raises(ValueError, match="Missing token"):
        await run(config, asyncio.Event(), factory=factory)
    factory.assert_not_called()


async def test_initial_offline_reconnect_and_stop_during_backoff():
    import socket
    reserved = socket.socket()
    reserved.bind(("127.0.0.1", 0))
    port = reserved.getsockname()[1]
    radio = RxOnlyRadio(radio_id="offline", on_receive=lambda r: None,
                        host="127.0.0.1", port=port, connect_timeout=.1)
    radio.set_event_loop(asyncio.get_running_loop())
    peer = Modem()
    try:
        assert await asyncio.to_thread(radio.begin)  # refused, deferred mode
        assert not radio._receive_ready
        reserved.close()
        peer.server = await asyncio.start_server(peer.handle, "127.0.0.1", port)
        writer = await asyncio.wait_for(peer.ready.get(), 4)
        writer.close()
        await writer.wait_closed()
        peer.server.close()
        await peer.server.wait_closed()
        async with asyncio.timeout(2):
            while radio._receive_ready:
                await asyncio.sleep(.01)
    finally:
        reserved.close()
        await asyncio.wait_for(asyncio.to_thread(radio.cleanup), 2)
        if hasattr(peer, "server"):
            await peer.close()
    assert not radio._rx_thread.is_alive()


async def test_heartbeat_timeout_closes_silent_connection(modem):
    from unittest.mock import AsyncMock
    radio = RxOnlyRadio(radio_id="a", on_receive=lambda r: None,
                        host="127.0.0.1", port=modem.port)
    radio.set_event_loop(asyncio.get_running_loop())
    try:
        await asyncio.to_thread(radio.begin)
        await asyncio.wait_for(modem.ready.get(), 2)
        # Simulate expiry of the upstream command timeout, not a quiet RF channel.
        radio._send_command = AsyncMock(return_value=None)
        await radio.heartbeat()
        radio._send_command.assert_awaited_once_with(p.CMD_PING, b"", p.CMD_PONG, timeout=3.0)
        assert radio._sock is None
        await asyncio.wait_for(modem.ready.get(), 4)
    finally:
        await asyncio.to_thread(radio.cleanup)


async def test_shared_dispatcher_dedups_but_preserves_raw_observations():
    from openhop_core.node.dispatcher import Dispatcher
    from openhop_core.rf_fabric import FabricRadio

    class Radio:
        def set_rx_callback(self, cb):
            self.callback = cb

    a, b = Radio(), Radio()
    fabric = FabricRadio(radios=[(a, "a"), (b, "b")])
    dispatcher = Dispatcher(fabric)
    raw, handled = [], []
    dispatcher.add_raw_rx_subscriber(lambda *args: raw.append(args))
    dispatcher.register_handler(2, lambda packet: handled.append(packet))
    try:
        a.callback(mesh_packet(), -60, 4.0)
        b.callback(mesh_packet(), -90, 1.0)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        assert len(raw) == 2
        assert len(handled) == 1
        assert handled[0]._rx_radio_id == "a"
    finally:
        await dispatcher.stop()
