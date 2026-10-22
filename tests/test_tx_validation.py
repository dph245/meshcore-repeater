"""Pinned Core regression + unmodified Core-built valid protocol vectors."""
from unittest.mock import Mock

import pytest
from openhop_core.node.dispatcher import Dispatcher
from openhop_core.protocol import Packet, PacketBuilder, LocalIdentity
from openhop_core.protocol.packet_utils import PathUtils
from openhop_core.hardware import protocol_constants as p

from meshcore_repeater.validation import (
    validate_packet, validate_raw, ValidationError,
)
from meshcore_repeater.radio import RepeaterRadio, TxBlockedError
from test_repeater import packet, setup_dispatcher, settle


@pytest.mark.parametrize("width", [1, 2, 3])
@pytest.mark.parametrize("hops", [20, 21, 22, 31, 32, 33, 62, 63, 64])
@pytest.mark.parametrize("route", [1, 2])
async def test_hop_matrix(width, hops, route):
    events = []
    d, radio, tx, identity = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    d.radio.spreading_factor, d.radio.bandwidth = 5, 500000
    try:
        # Explicit unmasked value for 64: never silently wrap through encode().
        pkt = packet(route, payload=b"valid payload")
        hop = identity.get_public_key()[:width]
        if route == 1:
            hop = bytes([hop[0] ^ 0xff]) + hop[1:]  # foreign flood path; Direct needs self
        pkt.path = bytearray(hop * hops)
        pkt.path_len = ((width - 1) << 6) | hops
        maximum = min(63, 64 // width)
        if hops > maximum:
            with pytest.raises(ValidationError):
                validate_packet(pkt)
            assert await d.send_packet(pkt, wait_for_ack=False) is False
            assert not tx
        else:
            await d._process_received_packet(validate_packet(pkt), -70, 5)
            await settle(d)
            if route == 1 and hops == maximum:
                assert not tx
            else:
                assert len(tx) == 1
                assert tx[0]["path_hops"] == hops + (1 if route == 1 else -1)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize("kind,minimum", [(0, 5), (1, 5), (2, 5), (3, 4), (5, 4), (6, 4), (7, 36), (8, 5)])
@pytest.mark.parametrize("boundary", ["below", "minimum", "maximum", "over"])
@pytest.mark.parametrize("route", [1, 2])
def test_payload_size_matrix(kind, minimum, boundary, route):
    size = {"below": minimum - 1, "minimum": minimum, "maximum": 184, "over": 185}[boundary]
    pkt = packet(route, payload=b"x" * size)
    pkt.header = (kind << 2) | route
    permitted = minimum <= size <= 184 and not (kind == 3 and route == 2 and size != 4)
    if permitted:
        assert validate_packet(pkt) == pkt.write_to()
    else:
        with pytest.raises(ValidationError):
            validate_packet(pkt)


@pytest.mark.parametrize("hop", [62, 63, 64])
@pytest.mark.parametrize("width", [1, 2, 3])
async def test_trace_boundary_and_original_core_bug(hop, width):
    events = []
    d, radio, tx, identity = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    d.radio.spreading_factor, d.radio.bandwidth = 5, 500000
    try:
        pkt = packet(2, payload=b"\x01" * 8 + b"\x00" + b"\x12" * hop + identity.get_public_key()[:1])
        pkt.header = (9 << 2) | 2
        pkt.path = bytearray(b"\x10" * hop * width)
        pkt.path_len = ((width - 1) << 6) | hop
        pkt._snr = 5
        if width == 1 and hop == 63:
            # Call the ORIGINAL builder to retain an explicit upstream repro.
            broken = Dispatcher._build_client_repeat_forward(d, pkt)
            assert broken.path_len == 64 and len(broken.path) == 64
            with pytest.raises(ValueError, match="path_len mismatch"):
                broken.write_to()
            assert not await d.send_packet(broken, wait_for_ack=False)
        if width == 1 and hop in (62, 63):
            await d._process_received_packet(pkt.write_to(), -70, 5)
            await settle(d)
            assert len(tx) == (1 if hop == 62 else 0)
            if tx:
                assert tx[0]["path_hops"] == 63 and tx[0]["path_hex"].endswith("14")
        else:
            assert not await d.send_packet(pkt, wait_for_ack=False)
            assert not tx
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize("flags", [0, 1, 2, 3])
async def test_trace_route_hash_width_is_independent_of_snr_path(flags):
    d, _, tx, identity = setup_dispatcher()
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        width = PathUtils.trace_payload_hash_width(flags)
        pkt = packet(2, payload=b"\x01" * 8 + bytes([flags]) + identity.get_public_key()[:width])
        pkt.header = (9 << 2) | 2
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert len(tx) == 1 and tx[0]["path_hex"] == "14"
    finally:
        await d.close()


@pytest.mark.parametrize("width", [2, 3])
def test_trace_multibyte_snr_encoding_is_blocked(width):
    pkt = packet(2, path=b"\x10" * width, width=width, payload=b"\x00" * 80)
    pkt.header = (9 << 2) | 2
    with pytest.raises(ValidationError, match="trace_path_encoding_unsupported"):
        validate_packet(pkt)


@pytest.mark.parametrize("route", [1, 2])
async def test_advert_core_signature_valid_bad_and_self(route):
    events = []
    d, _, tx, own = setup_dispatcher(diagnostics=events)
    d._client_repeat_delay_ms = lambda pkt: 0
    try:
        peer = LocalIdentity()
        pkt = PacketBuilder.create_advert(peer, "test", route_type="flood" if route == 1 else "direct")
        if route == 2:
            pkt.path = bytearray(own.get_public_key()[:1])
            pkt.path_len = 1
        original = pkt.write_to()
        assert validate_packet(pkt) == original
        await d._process_received_packet(original, -70, 5)
        await settle(d)
        assert len(tx) == 1
        pkt.payload[36] ^= 1  # signature tamper, no changed plaintext or key
        with pytest.raises(ValidationError, match="advert_signature_invalid"):
            validate_packet(pkt)
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert len(tx) == 1
        self_pkt = PacketBuilder.create_advert(own, "self")
        await d._process_received_packet(self_pkt.write_to(), -70, 5)
        await settle(d)
        assert events[-1]["reason"] == "self_advert" and len(tx) == 1
    finally:
        await d.close()


@pytest.mark.parametrize("size", [99, 100, 132, 133, 184, 185])
def test_advert_size_bounds(size):
    identity = LocalIdentity()
    # Same exact signed layout as Core's create_advert; sign() is upstream.
    key = identity.get_public_key()
    stamp = b"\x00" * 4
    appdata = b"a" * max(0, size - 100)
    payload = key + stamp + identity.sign(key + stamp + appdata) + appdata
    pkt = packet(payload=payload[:size])
    pkt.header = (4 << 2) | 1
    if 100 <= size <= 132:
        validate_packet(pkt)
    else:
        with pytest.raises(ValidationError):
            validate_packet(pkt)


@pytest.mark.parametrize("kind,route,payload,allowed", [
    (14, 1, b"opaque", False), (14, 2, b"opaque", True),
    (15, 1, b"opaque", False), (15, 2, b"opaque", True),
    (11, 2, b"\x80", False), (11, 2, b"\x00", True),
    (11, 1, b"\x00", False), (10, 2, b"\x03abcd", False),
    (10, 1, b"\x03abcd", False), (9, 1, b"\x00" * 9, False),
])
def test_reference_and_explicit_safety_type_policy(kind, route, payload, allowed):
    pkt = packet(route, payload=payload)
    pkt.header = (kind << 2) | route
    if allowed:
        validate_packet(pkt)
    else:
        with pytest.raises(ValidationError):
            validate_packet(pkt)


@pytest.mark.parametrize("data", [b"", b"\x01", b"\x01\x96" + b"x" * 66,
    b"\x01\x00" + b"x" * 185, b"\x39\x00test", b"\x2e\x00\x80"])
@pytest.mark.parametrize("mode", ["simulate", "repeater"])
async def test_final_backend_and_socket_reject_invalid_tx(data, mode):
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events)
    d.radio.mode = mode  # exercise both backend branches, no real transport
    from test_repeater import live_rf
    live = RepeaterRadio(allow_rf_tx=True, rf_config=live_rf(), radio_id="test", host="unused", on_receive=lambda rx: None)
    live._sock = Mock()
    live._receive_ready = live.rf_ready = True
    live._cad_clear = True
    live._sending_generation = live.generation
    try:
        assert await d.radio.send(data) is None
        assert events[-1]["event"] == "tx_blocked"
        radio.send.assert_not_awaited()
        with pytest.raises(TxBlockedError):
            await live.send(data)
        with pytest.raises(TxBlockedError):
            live._sock_write(p.build_frame(p.CMD_TX_REQUEST, data))
        live._sock.sendall.assert_not_called()
    finally:
        live.cleanup()
        await d.close()


async def test_serialization_never_truncates_or_sends():
    d, radio, tx, _ = setup_dispatcher()
    try:
        pkt = packet()
        pkt.payload_len -= 1
        before = bytes(pkt.payload)
        assert not await d.send_packet(pkt, wait_for_ack=False)
        assert bytes(pkt.payload) == before
        assert not tx
        radio.send.assert_not_awaited()
    finally:
        await d.close()
