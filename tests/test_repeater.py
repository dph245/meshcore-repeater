import asyncio
from dataclasses import replace
import json
import os
from pathlib import Path
import tempfile
from types import SimpleNamespace
from unittest.mock import Mock, AsyncMock

import pytest
from openhop_core.protocol import LocalIdentity, Packet
from openhop_core.protocol.packet_utils import PathUtils, calculate_lora_airtime_ms
from openhop_core.hardware import protocol_constants as p

from meshcore_repeater.rf import RFConfig
from meshcore_repeater.event_logging import LoggingConfig
from meshcore_repeater.cli import run
from meshcore_repeater.config import Config, RadioConfig, load_config
from meshcore_repeater.identity import create_identity, load_identity
from meshcore_repeater.observer import record
from meshcore_repeater.radio import Reception, RepeaterRadio, RxOnlyRadio, TxBlockedError
from meshcore_repeater.repeater import Backend, ManagedDispatcher
from test_observer import Modem, rx_frame


@pytest.fixture
def key_path():
    # Ephemeral test keys must not survive in pytest's retained artifact dirs.
    with tempfile.TemporaryDirectory() as directory:
        yield Path(directory) / "identity.key"


def live_rf():
    return RFConfig(869618000, 62500, 8, 8, 22, 0x12, 32,
                    "heltec_v3_sx1262", "v1.4.0-heltec", True)


def config(**kwargs):
    kwargs.setdefault("logging", LoggingConfig(level="DEBUG"))
    return Config((RadioConfig("lab", "127.0.0.1"),), **kwargs)


def packet(route=1, path=b"", width=1, payload=b"opaque-message"):
    pkt = Packet()
    pkt.header = (5 << 2) | route  # group text; no application decryption required
    pkt.path = bytearray(path)
    pkt.path_len = PathUtils.encode_path_len(width, len(path) // width)
    pkt.payload = bytearray(payload)
    pkt.payload_len = len(payload)
    return pkt


def setup_dispatcher(diagnostics=None, **kwargs):
    cfg = config(mode="simulate", **kwargs)
    identity = LocalIdentity()
    # These fixtures use fixed foreign hop bytes. Avoid accidental one-byte
    # self-hash collisions; dedicated loop tests exercise those explicitly.
    while identity.get_public_key()[0] in (0x11, 0x12, 0x13, 0x22, 0x33):
        identity = LocalIdentity()
    radio = SimpleNamespace(_receive_ready=True, generation=0, radio_id="lab", send=AsyncMock())
    events = []
    def emit(item):
        if item["event"] in ("tx_simulated", "tx_result"):
            events.append(item)
        if diagnostics is not None:
            diagnostics.append(item)

    backend = Backend(cfg, radio, emit)
    dispatcher = ManagedDispatcher(backend, identity, cfg)
    return dispatcher, radio, events, identity


async def settle(dispatcher):
    # RX callback schedules processing, which schedules a separate forward task.
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    async with asyncio.timeout(3):
        while dispatcher.tasks:
            await asyncio.gather(*tuple(dispatcher.tasks))
            await asyncio.sleep(0)


def test_identity_persistence_and_permissions(key_path):
    identity = create_identity(key_path)
    assert key_path.stat().st_mode & 0o777 == 0o600
    assert load_identity(key_path).get_public_key() == identity.get_public_key()
    message = b"identity continuity"
    assert load_identity(key_path).verify(message, identity.sign(message))
    with pytest.raises(FileExistsError):
        create_identity(key_path)
    key_path.chmod(0o644)
    with pytest.raises(ValueError, match="0600"):
        load_identity(key_path)
    key_path.chmod(0o600)
    key_path.write_bytes(b"invalid")
    with pytest.raises(ValueError, match="length"):
        load_identity(key_path)


def test_identity_symlinks_and_directory_permissions(key_path):
    target = key_path.with_name("target.key")
    create_identity(target)
    key_path.symlink_to(target)
    with pytest.raises(OSError):
        load_identity(key_path)
    key_path.unlink()
    os.link(target, key_path)
    with pytest.raises(ValueError):
        load_identity(key_path)
    key_path.unlink()
    key_path.parent.chmod(0o755)
    with pytest.raises(ValueError, match="0700"):
        load_identity(target)
    key_path.parent.chmod(0o700)


def test_hash_path_length_regression():
    a, b = packet(), packet(path=b"\x12\x34")
    records = [record(Reception("now", "lab", pkt.write_to(), -70, 5)) for pkt in (a, b)]
    assert records[0]["meshcore_id"] == records[1]["meshcore_id"]
    assert records[0]["raw_sha256"] != records[1]["raw_sha256"]
    assert records[1]["length"] - records[0]["length"] == 2
    assert records[1]["path_hops"] == 2
    assert records[1]["packet_type_name"] == "grp_txt"


@pytest.mark.parametrize("width", [1, 2, 3])
async def test_routing_dedup_loopback(width):
    d, radio, events, identity = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        first = packet(path=b"\x12" * width, width=width)
        await d._process_received_packet(first.write_to(), -70, 5)
        await d._process_received_packet(packet(path=b"\x13" * width, width=width).write_to(), -70, 5)
        await settle(d)
        assert len(events) == 1
        assert events[0]["path_hex"] == (bytes(first.path) + identity.get_public_key()[:width]).hex()
        # Feed the actual forwarded bytes back, same MeshCore ID.
        forwarded = d._build_client_repeat_forward(first)
        await d._process_received_packet(forwarded.write_to(), -70, 5)
        await settle(d)
        assert len(events) == 1
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_direct_overheard_does_not_poison_dedup():
    d, radio, events, identity = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    own = identity.get_public_key()[:2]
    foreign = bytes([own[0] ^ 255, own[1]])
    try:
        await d._process_received_packet(packet(2, foreign + own, 2).write_to(), -70, 5)
        await settle(d)
        assert not events
        await d._process_received_packet(packet(2, own + foreign, 2).write_to(), -70, 5)
        await settle(d)
        assert len(events) == 1 and events[0]["path_hex"] == foreign.hex()
    finally:
        await d.close()


async def test_trace_and_hop_limit():
    d, _, events, identity = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        assert d._build_client_repeat_forward(packet(path=b"\x12" * 63)) is None
        pkt = packet(2, payload=b"\x01" * 8 + b"\x00" + identity.get_public_key()[:1])
        pkt.header = (9 << 2) | 2
        before = pkt.calculate_packet_hash().hex()
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert events[0]["path_hex"] == "14"
        assert events[0]["meshcore_id"] != before
    finally:
        await d.close()


async def test_timing_jitter_budget_serialization(monkeypatch):
    d, _, events, _ = setup_dispatcher()
    try:
        import openhop_core.node.dispatcher as upstream
        monkeypatch.setattr(upstream.random, "randint", lambda low, high: high)
        pkt = packet()
        airtime = calculate_lora_airtime_ms(len(pkt.write_to()), 8, 62500, 8, 8)
        assert d._client_repeat_delay_ms(pkt) == int(2.5 * airtime)
        direct = packet(2)
        assert d._client_repeat_delay_ms(direct) == int(airtime)
        d._tx_budget_ms = 0
        d._tx_budget_last_update = __import__("time").monotonic()
        assert d._tx_budget_wait_s() > 0
        # A forward cannot reach the backend while the budget is exhausted.
        d._client_repeat_delay_ms = lambda pkt: 0
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await asyncio.sleep(.03)
        assert not events and d.tasks
    finally:
        await d.close()
    assert not d.tasks


async def test_shutdown_and_reconnect_discard_queued_forward():
    for close in (False, True):
        d, radio, events, _ = setup_dispatcher()
        d._client_repeat_delay_ms = lambda pkt: 80
        await d._process_received_packet(packet().write_to(), -70, 5)
        await asyncio.sleep(0)
        if close:
            await d.close()
        else:
            radio.generation += 1
            await settle(d)
            await d.close()
        assert not events
        assert not d.tasks
        # Even a coroutine queued just before close cannot transmit afterward.
        await d._client_repeat_transmit(packet())
        assert not events


async def test_modes_require_explicit_arm_and_existing_identity(key_path):
    factory = Mock()
    cfg = config(mode="repeater", identity_path=str(key_path))
    with pytest.raises(ValueError, match="enable-rf-tx"):
        await run(cfg, asyncio.Event(), factory=factory)
    with pytest.raises(FileNotFoundError):
        await run(cfg, asyncio.Event(), factory=factory, enable_rf_tx=True)
    with pytest.raises(ValueError, match="requires mode"):
        await run(config(), asyncio.Event(), factory=factory, enable_rf_tx=True)
    factory.assert_not_called()
    assert not key_path.exists()


async def test_live_socket_gate_and_cad_fail_closed():
    with pytest.raises(TxBlockedError):
        RepeaterRadio(radio_id="a", host="unused", on_receive=lambda rx: None)
    r = RepeaterRadio(allow_rf_tx=True, rf_config=live_rf(), radio_id="a", host="unused", on_receive=lambda rx: None)
    r._sock = Mock()
    r._receive_ready = r.rf_ready = True
    try:
        for cmd in range(256):
            if cmd not in (p.CMD_AUTH, p.CMD_PING, p.CMD_RX_START, p.CMD_CAD_REQUEST):
                with pytest.raises(TxBlockedError):
                    r._sock_write(p.build_frame(cmd))
        for response in (None, b"", b"\x01", b"\x00\x01"):
            r._send_command = AsyncMock(return_value=response)
            assert await r._perform_cad()
            with pytest.raises(TxBlockedError):
                r._sock_write(p.build_frame(p.CMD_TX_REQUEST, packet().write_to()))
        r._send_command = AsyncMock(return_value=b"\x00")
        assert not await r._perform_cad()
        r._sending_generation = r.generation
        r._sock_write(p.build_frame(p.CMD_TX_REQUEST, packet().write_to()))
        assert r._sock.sendall.call_count == 1
        r.disarm()
        with pytest.raises(TxBlockedError):
            await r.send(packet().write_to())
    finally:
        r.cleanup()


async def test_simulate_then_observe_over_real_loopback(key_path):
    create_identity(key_path)
    peer = await Modem().start()
    try:
        for mode in ("simulate", "observe"):
            cfg = replace(config(mode=mode, identity_path=str(key_path)),
                          radios=(RadioConfig("lab", "127.0.0.1", peer.port),), format="jsonl")
            stop, lines = asyncio.Event(), []
            task = asyncio.create_task(run(cfg, stop, emit=lines.append))
            try:
                writer = await asyncio.wait_for(peer.ready.get(), 2)
                writer.write(rx_frame(packet().write_to()))
                await writer.drain()
                async with asyncio.timeout(4):
                    while not any(json.loads(line)["event"] == ("tx_simulated" if mode == "simulate" else "rx") for line in lines):
                        await asyncio.sleep(.01)
            finally:
                stop.set()
                await asyncio.wait_for(task, 3)
            assert set(peer.commands) <= {p.CMD_AUTH, p.CMD_PING, p.CMD_RX_START}
            records = [json.loads(line) for line in lines]
            rx = next(e for e in records if e["event"] == "rx")
            verdict = [e for e in records if e["event"] == "routing_decision"]
            assert len(verdict) == 1 and verdict[0]["rx_id"] == rx["rx_id"]
            if mode == "observe":
                assert all(e["event"] in ("rx", "routing_decision", "rf_state", "statistics", "shutdown", "connection_state") for e in records)
                assert verdict[0]["decision"] == "policy_blocked"
                assert verdict[0]["reason"] == "observe_mode"
            else:
                assert verdict[0]["decision"] == "forwarded"
    finally:
        await peer.close()


async def test_repeater_tcp_tx_reconnect_and_shutdown(key_path):
    identity = create_identity(key_path)
    peer = await Modem(allow_tx=True).start()
    cfg = replace(config(mode="repeater", identity_path=str(key_path), radio=live_rf()),
                  radios=(RadioConfig("lab", "127.0.0.1", peer.port),), format="jsonl")
    stop, lines = asyncio.Event(), []
    task = asyncio.create_task(run(cfg, stop, emit=lines.append, enable_rf_tx=True))
    try:
        for i in range(2):
            writer = await asyncio.wait_for(peer.ready.get(), 5)
            pkt = packet(payload=b"test" + bytes([i]))
            writer.write(rx_frame(pkt.write_to()))
            await writer.drain()
            async with asyncio.timeout(4):
                while sum(json.loads(line)["event"] == "tx_result" for line in lines) < i + 1:
                    await asyncio.sleep(.01)
            raw = [data for cmd, data in peer.frames if cmd == p.CMD_TX_REQUEST][-1]
            forwarded = Packet()
            forwarded.read_from(raw)
            assert bytes(forwarded.path) == identity.get_public_key()[:1]
            assert forwarded.calculate_packet_hash() == pkt.calculate_packet_hash()
            assert json.loads(lines[-1])["success"]
            # TX completion resumes RX and queues RX_STARTED separately.
            await asyncio.wait_for(peer.ready.get(), 2)
            writer.close()
            await writer.wait_closed()
    finally:
        stop.set()
        await asyncio.wait_for(task, 4)
        await peer.close()
    assert peer.commands.count(p.CMD_TX_REQUEST) == 2
    assert peer.commands.count(p.CMD_CAD_REQUEST) == 2
    assert set(peer.commands) <= {p.CMD_PING, p.CMD_RX_START, p.CMD_CAD_REQUEST, p.CMD_TX_REQUEST,
                                  p.CMD_GET_VERSION, p.CMD_SET_CONFIG, p.CMD_GET_CONFIG}


async def test_simulated_tx_serialized_and_budget_debited():
    d, radio, events, _ = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    initial = d._tx_budget_ms
    try:
        start = asyncio.get_running_loop().time()
        for i in range(2):
            await d._process_received_packet(packet(payload=bytes([i]) * 8).write_to(), -70, 5)
        await settle(d)
        elapsed = asyncio.get_running_loop().time() - start
        airtime = calculate_lora_airtime_ms(11, 8, 62500, 8, 8) / 1000
        assert len(events) == 2 and elapsed >= 2 * airtime
        assert d._tx_budget_ms < initial
        radio.send.assert_not_awaited()
    finally:
        await d.close()


def test_mode_and_profile_config_validation(tmp_path):
    path = tmp_path / "config.toml"
    base = '\n[[radios]]\nid="lab"\nhost="127.0.0.1"\n'
    for options in ('mode="bad"', 'spreading_factor=true', 'airtime_budget_factor=nan',
                    'rx_delay_base=-1', 'name=""', 'identity_path=""'):
        path.write_text(options + base)
        with pytest.raises(ValueError):
            load_config(path)
    path.write_text(base)
    assert load_config(path).mode == "observe"


async def test_flood_confirmed_window_extends_upstream_seen_window(monkeypatch):
    d, _, events, _ = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        import openhop_core.protocol.packet_filter as filters
        clock = [100.0]
        from types import SimpleNamespace
        import meshcore_repeater.flood_guard as guards
        monkeypatch.setattr(guards, "time", SimpleNamespace(monotonic=lambda: clock[0]))
        monkeypatch.setattr(filters.time, "time", lambda: clock[0])
        data = packet().write_to()
        await d._process_received_packet(data, -70, 5)
        await settle(d)
        clock[0] += 29
        await d._process_received_packet(data, -70, 5)
        await settle(d)
        assert len(events) == 1
        clock[0] += 2
        await d._process_received_packet(data, -70, 5)
        await settle(d)
        # The second RX re-tracks Seen even though the confirmed-flood guard drops it.
        assert len(events) == 1
        clock[0] = 281.0
        await d._process_received_packet(data, -70, 5)
        await settle(d)
        assert len(events) == 2
    finally:
        await d.close()


async def test_rx_snapshot_before_reconnect_cannot_replay():
    d, radio, events, _ = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        old = Reception("now", "lab", packet().write_to(), -70, 5, generation=0)
        radio.generation = 1
        d.radio.receive(old)
        await settle(d)
        assert not events
        d.radio.receive(replace(old, generation=1))
        await settle(d)
        assert len(events) == 1
    finally:
        await d.close()


async def test_simulate_loopback_reconnect_retains_seen_cache(key_path):
    create_identity(key_path)
    peer = await Modem().start()
    cfg = replace(config(mode="simulate", identity_path=str(key_path)),
                  radios=(RadioConfig("lab", "127.0.0.1", peer.port),), format="jsonl")
    stop, lines = asyncio.Event(), []
    radios = []
    def factory(**kwargs):
        radio = RxOnlyRadio(**kwargs)
        radios.append(radio)
        return radio
    task = asyncio.create_task(run(cfg, stop, factory=factory, emit=lines.append))
    try:
        for i in range(2):
            writer = await asyncio.wait_for(peer.ready.get(), 5)
            # The peer sees RX_START before the driver's reconnect hook returns.
            # Wait for receive readiness, otherwise this tests the reconnect gate.
            async with asyncio.timeout(4):
                while not radios[0]._receive_ready:
                    await asyncio.sleep(.01)
            writer.write(rx_frame(packet(path=b"\x12" * i).write_to(), -70 - i * 10))
            await writer.drain()
            async with asyncio.timeout(4):
                while sum(json.loads(line)["event"] == "routing_decision" for line in lines) < i + 1:
                    await asyncio.sleep(.01)
                if i == 0:
                    while not any(json.loads(line)["event"] == "tx_simulated" for line in lines):
                        await asyncio.sleep(.01)
            writer.close()
            await writer.wait_closed()
        records = [json.loads(line) for line in lines]
        assert [e["decision"] for e in records if e["event"] == "routing_decision"] == ["forwarded", "duplicate"]
        assert len([e for e in records if e["event"] == "tx_simulated"]) == 1
        receptions = [e for e in records if e["event"] == "rx"]
        assert len(receptions) == 2
        assert receptions[0]["generation"] != receptions[1]["generation"]
        assert receptions[0]["dedup_key"] == receptions[1]["dedup_key"]
        assert receptions[0]["raw_sha256"] != receptions[1]["raw_sha256"]
        assert [e["rssi"] for e in receptions] == [-70, -80]
        assert set(peer.commands) <= {p.CMD_AUTH, p.CMD_PING, p.CMD_RX_START}
    finally:
        stop.set()
        await asyncio.wait_for(task, 4)
        await peer.close()
