"""Boundary vectors use the same Packet/PathUtils builders as upstream tests.

No captures or private payloads are checked in. ACK vector follows upstream
 test_packet_path_and_hash::test_ack_hash_matches_reference (CRC DEADBEEF).
"""
import asyncio
from datetime import datetime
import hashlib
import json
import struct

import pytest
from openhop_core.node.dispatcher import Dispatcher
from openhop_core.protocol.constants import MAX_PACKET_PAYLOAD, MAX_PATH_SIZE

from meshcore_repeater.observer import record
from meshcore_repeater.radio import Reception
from test_repeater import packet, setup_dispatcher, settle


def decisions(events):
    return [e for e in events if e["event"] == "routing_decision"]


@pytest.mark.parametrize("width,maximum,reason", [(1, 63, "hop_limit"), (2, 32, "path_limit"), (3, 21, "path_limit")])
@pytest.mark.parametrize("route", [0, 1, 2, 3])
async def test_exact_path_boundaries(width, maximum, reason, route):
    events = []
    d, radio, tx, identity = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    # Avoid real-time waits for large boundary packets; retain the actual backend.
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    try:
        own = identity.get_public_key()[:width]
        for count in (maximum - 1, maximum):
            hop = bytes([own[0] ^ 0xff]) + own[1:] if route in (0, 1) else own
            pkt = packet(route, hop * count, width, payload=b"x" * MAX_PACKET_PAYLOAD)
            pkt.payload[-1] = count  # distinct IDs for independent capacity checks
            await d._process_received_packet(pkt.write_to(), -70, 5)
            await settle(d)
            decision = decisions(events)[-1]
            assert decision["received_hops"] == count
            if route in (0, 1) and count == maximum:
                assert decision["decision"] == reason
                assert decision["planned_hops"] is None
            else:
                assert decision["decision"] == "forwarded"
                expected = count + 1 if route in (0, 1) else count - 1
                assert decision["planned_hops"] == expected
                assert decision["planned_path_bytes"] == expected * width <= MAX_PATH_SIZE
                assert decision["planned_length"] == 2 + (4 if route in (0, 3) else 0) + expected * width + MAX_PACKET_PAYLOAD
                assert decision["planned_length"] <= 254
                assert tx[-1]["length"] == decision["planned_length"]
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize("width", [1, 2, 3])
async def test_req_21_to_22(width):
    events = []
    d, radio, tx, identity = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        pkt = packet(1, b"\x12" * (21 * width), width, b"\x77\x99\xaa\xaa" + b"\xbb" * 16)
        pkt.header = 1  # REQ/FLOOD, opaque MAC+ciphertext (not a captured secret)
        rx = Reception("2026-10-21T12:00:00+00:00", "lab", pkt.write_to(), -81, 2.5, 0)
        d.radio.receive(rx)
        await settle(d)
        decision = decisions(events)[0]
        assert decision["packet_type_name"] == "req"
        assert decision["received_hops"] == 21
        if width == 3:
            assert decision["decision"] == "path_limit" and not tx
        else:
            assert decision["planned_hops"] == 22
            assert decision["planned_length"] == len(rx.data) + width
            assert tx[0]["rx_id"] == rx.rx_id == decision["rx_id"]
            assert tx[0]["original_meshcore_id"] == decision["meshcore_id"]
            assert tx[0]["raw_sha256"] == decision["planned_raw_sha256"]
            assert tx[0]["appended_repeater_hash"] == identity.get_public_key()[:width].hex()
            assert tx[0]["timestamp"] == tx[0]["tx_completed_at"]
            assert datetime.fromisoformat(tx[0]["tx_started_at"]) < datetime.fromisoformat(tx[0]["tx_completed_at"])
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_rx_variants_correlation_concurrent_and_jitter(monkeypatch):
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events)
    # Retain the real timing hook, make its ONE random selection deterministic.
    import openhop_core.node.dispatcher as upstream
    monkeypatch.setattr(upstream.random, "randint", lambda lo, hi: min(5, hi))
    receptions = [Reception("now", "lab", packet(path=path).write_to(), rssi, 5, 0)
                  for path, rssi in ((b"\x12", -70), (b"\x13\x14", -90), (b"\x12", -80))]
    raw = [record(rx) for rx in receptions]
    try:
        for rx in receptions:
            d.radio.receive(rx)
        await settle(d)
        assert len({r["meshcore_id"] for r in raw}) == 1
        assert len({r["raw_sha256"] for r in raw}) == 2
        assert len({r["rx_id"] for r in raw}) == 3
        assert [r["rssi"] for r in raw] == [-70, -90, -80]
        assert [e["decision"] for e in decisions(events)] == ["forwarded", "duplicate", "duplicate"]
        assert {e["rx_id"] for e in decisions(events)} == {r.rx_id for r in receptions}
        assert len(tx) == 1 and tx[0]["rx_id"] == receptions[0].rx_id
        planned = [e for e in events if e["event"] == "tx_scheduled"]
        assert len(planned) == 1 and planned[0]["planned_delay_ms"] == 5
        assert events.index(planned[0]) < events.index(tx[0])
        assert planned[0]["planned_raw_sha256"] == tx[0]["raw_sha256"]
        assert planned[0]["planned_length"] == tx[0]["length"]
        assert decisions(events)[0]["planned_delay_ms"] is None
    finally:
        await d.close()


@pytest.mark.parametrize("data", [b"", b"\x01", b"\x01\xc0", b"\x01\x03a",
    b"\x01\x00" + b"x" * 185, b"\x01\x96" + b"x" * 66,
    b"\x01\x61" + b"x" * 66, b"\x01\x00" + b"x" * 256])
async def test_invalid_frames_keep_raw_id_and_get_decisions(data):
    events = []
    d, _, tx, _ = setup_dispatcher(diagnostics=events)
    try:
        for _ in range(2):  # includes already-blacklisted malformed frame
            await d._process_received_packet(data, -70, 5)
        await settle(d)
        assert len(decisions(events)) == 2
        assert all(e["decision"] == "invalid_packet" for e in decisions(events))
        assert all(e["raw_sha256"] == hashlib.sha256(data).hexdigest() for e in decisions(events))
        assert not tx
    finally:
        await d.close()


async def test_unknown_not_forwardable_policy_and_internal_error(monkeypatch):
    events = []
    d, _, tx, _ = setup_dispatcher(diagnostics=events)
    try:
        pkt = packet(2, payload=b"\x01" * 8 + b"\x00")
        pkt.header = (9 << 2) | 2  # Terminal TRACE: valid header, no onward route
        await d._process_received_packet(pkt.write_to(), -70, 5)
        assert decisions(events)[-1]["decision"] == "unknown"
        await d._process_received_packet(packet(2).write_to(), -70, 5)
        assert decisions(events)[-1]["decision"] == "not_forwardable"
        d.set_client_repeat_enabled(False)
        await d._process_received_packet(packet(payload=b"disabled").write_to(), -70, 5)
        assert decisions(events)[-1]["decision"] == "policy_blocked"

        async def fail(*args, **kwargs):
            raise RuntimeError("must-not-leak-payload")
        monkeypatch.setattr(Dispatcher, "_process_received_packet", fail)
        await d._process_received_packet(packet().write_to(), -70, 5)
        assert decisions(events)[-1]["decision"] == "internal_error"
        assert "must-not-leak-payload" not in json.dumps(events)
        assert not tx
    finally:
        await d.close()


async def test_reconnect_retains_dedup_restart_resets_it(monkeypatch):
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        pkt = packet(payload=struct.pack("<I", 0xDEADBEEF))
        pkt.header = (3 << 2) | 1  # upstream ACK CRC test vector, flood variant
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        radio.generation += 1
        await d._process_received_packet(pkt.write_to(), -90, 2)
        assert decisions(events)[-1]["decision"] == "duplicate"
        assert len(tx) == 1
        key = pkt.calculate_packet_hash().hex()[:16]
        assert decisions(events)[-1]["dedup_key"] == key
        d.packet_filter._packet_hashes[key] -= 31
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert decisions(events)[-1]["reason"] == "flood_recent_tx" and len(tx) == 1
    finally:
        await d.close()
    # New dispatcher = process restart: a new RAM seen-cache, same packet.
    d, _, tx, _ = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert decisions(events)[-1]["decision"] == "forwarded" and len(tx) == 1
    finally:
        await d.close()


async def test_pending_forward_has_plan_but_no_executed_tx_on_shutdown():
    events = []
    d, _, tx, _ = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 10000
    await d._process_received_packet(packet().write_to(), -70, 5)
    await asyncio.sleep(0)
    await d.close()
    assert decisions(events)[0]["decision"] == "forwarded"
    assert events[-1]["event"] == "tx_cancelled"
    assert not tx


async def test_trace_63_to_64_core_serialization_limit():
    events = []
    d, _, tx, identity = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        # Valid incoming TRACE with 63 SNR bytes; next route entry is self.
        pkt = packet(2, path=b"\x10" * 63,
                     payload=b"\x01" * 8 + b"\x00" + b"\x12" * 63 + identity.get_public_key()[:1])
        pkt.header = (9 << 2) | 2
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert decisions(events)[0]["decision"] == "path_limit"
        assert decisions(events)[0]["reason"] == "path_limit"
        assert not tx
        assert any(e["event"] == "tx_blocked" for e in events)
        assert not any(e["event"] == "tx_scheduled" for e in events)
    finally:
        await d.close()


async def test_core_payload_policy_is_not_claimed_as_full_firmware_validation():
    events = []
    d, _, tx, identity = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        # Known upstream limitation: the generic forward builder has no
        # payload-type allowlist nor the firmware's zero-hop CONTROL rule.
        unknown = packet(payload=b"test")
        unknown.header = (14 << 2) | 1
        control = packet(2, identity.get_public_key()[:1], payload=b"\x80test")
        control.header = (11 << 2) | 2
        for pkt in (unknown, control):
            await d._process_received_packet(pkt.write_to(), -70, 5)
            await settle(d)
        assert [e["decision"] for e in decisions(events)] == ["tx_validation_failed", "tx_validation_failed"]
        assert [e["reason"] for e in decisions(events)] == ["flood_type_not_forwardable", "control_zero_hop_only"]
        assert not tx
    finally:
        await d.close()


async def test_core_swallowed_error_is_unknown_failure_not_cancellation():
    events = []
    d, _, tx, _ = setup_dispatcher(diagnostics=events)

    def fail(pkt):
        raise ValueError("payload-must-not-be-logged")

    d._client_repeat_delay_ms = fail
    try:
        await d._process_received_packet(packet().write_to(), -70, 5)
        await settle(d)
        assert events[-1]["event"] == "tx_failed"
        assert events[-1]["decision"] == "unknown"
        assert "payload-must-not-be-logged" not in json.dumps(events)
        assert not tx
    finally:
        await d.close()
