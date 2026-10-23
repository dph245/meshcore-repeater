"""Synthetic wire vectors, not recovered private captures. No routing decisions mocked."""
import asyncio
from dataclasses import replace
from datetime import datetime
import hashlib
import io
import json
import tempfile
from pathlib import Path

import pytest
from openhop_core.protocol import Identity
from openhop_core.hardware import protocol_constants as wire

from meshcore_repeater.cli import run
from meshcore_repeater.config import RadioConfig
from meshcore_repeater.identity import create_identity
from meshcore_repeater.observer import record
from meshcore_repeater.radio import RxOnlyRadio
from meshcore_repeater.validation import validate_raw, ValidationError
from test_observer import Modem, rx_frame
from test_repeater import setup_dispatcher, settle, config

PUBLIC = bytes.fromhex('9eae67ee98010bd9270f9b100b6214a21754fd33bdc8d41b2bc9f9dd16ff54d3')  # synthetic public identity, no private key
DM = bytes.fromhex('11223344') + bytes(range(16))
ACK = bytes.fromhex('efbeadde025a')  # CRC + attempt + random, synthetic


def raw_packet(kind, width, path, payload, route=2):
    transport = bytes.fromhex('12345678') if route == 3 else b''
    return bytes([(kind << 2) | route]) + transport + bytes([
        ((width - 1) << 6) | (len(path) // width)]) + path + payload


class FragmentedSocket:
    """Feed the real TCP frame reader one byte per recv, without any socket."""
    def __init__(self, data):
        self.stream = io.BytesIO(data)
    def settimeout(self, timeout):
        pass
    def recv(self, count):
        return self.stream.read(min(1, count))


async def exercise(raw):
    events, snapshots, outputs = [], [], []
    dispatcher, radio, tx, _ = setup_dispatcher(diagnostics=events)
    dispatcher.local_identity = Identity(PUBLIC)
    dispatcher.radio.bandwidth, dispatcher.radio.spreading_factor = 500000, 5
    original_builder = dispatcher._build_client_repeat_forward
    def inspect_build(pkt):
        before = pkt.write_to()
        forward = original_builder(pkt)
        snapshots.append((before, pkt.write_to(), forward.write_to() if forward else None))
        if forward:
            assert forward.path is not pkt.path and forward.payload is not pkt.payload
        return forward
    dispatcher._build_client_repeat_forward = inspect_build
    original_send = dispatcher.radio.send
    async def inspect_send(data):
        outputs.append(bytes(data))
        return await original_send(data)
    dispatcher.radio.send = inspect_send
    receptions = []
    def receive(rx):
        receptions.append(rx)
        events.append(record(rx))
        dispatcher.radio.receive(rx)
    adapter = RxOnlyRadio(radio_id='lab', host='unused', on_receive=receive)
    adapter.set_event_loop(asyncio.get_running_loop())
    framed = rx_frame(raw, rssi=-33, snr=122)
    adapter._sock = FragmentedSocket(framed)
    try:
        command, payload = adapter._read_frame_sync()
        assert command == wire.CMD_RX_PACKET
        assert payload[6:] == raw
        # Exercise snapshot ownership even when the incoming buffer is mutable.
        mutable = bytearray(payload)
        adapter._dispatch_frame(command, mutable)
        mutable[:] = bytes(len(mutable))
        await asyncio.sleep(0)  # Deliver adapter callback before waiting for Core tasks.
        await settle(dispatcher)
        assert receptions[0].data == raw
        assert snapshots[0][:2] == (raw, raw)
        assert record(receptions[0]) == events[0]
        radio.send.assert_not_awaited()
        return events, outputs, snapshots
    finally:
        adapter._sock = None
        adapter.cleanup()
        await dispatcher.close()


@pytest.mark.parametrize('width', [1, 2, 3])
@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('case', ['last', 'multiple', 'empty', 'wrong'])
async def test_direct_wire_path_and_immutable_rx(width, route, case):
    own = PUBLIC[:width]
    path = {'last': own, 'multiple': own + b'\x22' * width,
            'empty': b'', 'wrong': b'\x33' * width}[case]
    raw = raw_packet(2, width, path, DM, route)
    events, outputs, snapshots = await exercise(raw)
    verdict = next(e for e in events if e['event'] == 'routing_decision')
    if case in ('empty', 'wrong'):
        assert not outputs
        assert verdict['reason'] == ('core_direct_path_exhausted' if case == 'empty' else 'core_direct_not_next_hop')
        return
    expected = raw_packet(2, width, path[width:], DM, route)
    assert outputs == [expected]
    assert snapshots[0][2] == expected
    rx = events[0]
    sent = next(e for e in events if e['event'] == 'tx_simulated')
    assert rx['rx_id'] == verdict['rx_id'] == sent['rx_id']
    assert rx['meshcore_id'] == verdict['meshcore_id'] == sent['original_meshcore_id'] == sent['meshcore_id']
    assert rx['raw_sha256'] == sent['rx_raw_sha256'] == hashlib.sha256(raw).hexdigest()
    assert verdict['planned_raw_sha256'] == sent['raw_sha256'] == hashlib.sha256(expected).hexdigest()
    assert rx['path_hops'] - 1 == sent['path_hops']
    assert datetime.fromisoformat(rx['timestamp']) <= datetime.fromisoformat(verdict['timestamp']) <= datetime.fromisoformat(sent['tx_started_at']) <= datetime.fromisoformat(sent['tx_completed_at'])


@pytest.mark.parametrize('width', [1, 2, 3])
@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('size', [4, 5, 6, 184])
@pytest.mark.parametrize('hops', [1, 2])
async def test_ack_payload_preserved_and_reference_direct_conversion(width, route, size, hops):
    payload = (ACK + bytes(184))[:size]
    path = PUBLIC[:width] + b'\x22' * width * (hops - 1)
    raw = raw_packet(3, width, path, payload, route)
    events, outputs, snapshots = await exercise(raw)
    # Mesh::routeDirectRecvAcks creates an ordinary DIRECT ACK with full payload.
    expected = raw_packet(3, width, path[width:], payload)
    assert outputs == [expected]
    assert snapshots[0][2] == expected
    assert events[0]['payload_length'] == size


@pytest.mark.parametrize('path', [b'', b'\x11\x22\x33'])
async def test_extended_ack_empty_or_wrong_path_never_forwarded(path):
    _, outputs, _ = await exercise(raw_packet(3, 3, path, ACK))
    assert outputs == []


@pytest.mark.parametrize('size', [0, 1, 2, 3, 185])
def test_invalid_ack_lengths(size):
    with pytest.raises(ValidationError):
        validate_raw(raw_packet(3, 3, PUBLIC[:3], bytes(size)))


@pytest.mark.parametrize('raw', [b'\x0e\x81\x9e\xae', b'\x0e\xc1' + bytes(10), b'\x0f\x12'])
def test_truncated_or_invalid_ack_path(raw):
    with pytest.raises(ValidationError):
        validate_raw(raw)


@pytest.mark.parametrize('kind,payload', [(2, DM), (3, ACK)])
async def test_actual_loopback_tcp_cli_terminal_hop(kind, payload):
    with tempfile.TemporaryDirectory() as directory:
        key = Path(directory) / 'identity.key'
        identity = create_identity(key)
        peer = await Modem().start()
        cfg = replace(config(mode='simulate', identity_path=str(key)),
                      radios=(RadioConfig('lab', '127.0.0.1', peer.port),), format='jsonl')
        stop, lines = asyncio.Event(), []
        task = asyncio.create_task(run(cfg, stop, emit=lines.append))
        raw = raw_packet(kind, 3, identity.get_public_key()[:3], payload)
        try:
            writer = await asyncio.wait_for(peer.ready.get(), 3)
            writer.write(rx_frame(raw, -33, 122))
            await writer.drain()
            async with asyncio.timeout(4):
                while not any(json.loads(line)['event'] == 'tx_simulated' for line in lines):
                    await asyncio.sleep(.01)
            records = [json.loads(line) for line in lines]
            rx = next(e for e in records if e['event'] == 'rx')
            tx = next(e for e in records if e['event'] == 'tx_simulated')
            assert rx['path_hex'] == identity.get_public_key()[:3].hex()
            assert rx['raw_sha256'] == hashlib.sha256(raw).hexdigest()
            assert tx['path_hops'] == 0 and tx['payload_length'] == len(payload)
            assert rx['rx_id'] == tx['rx_id']
            assert wire.CMD_TX_REQUEST not in peer.commands
        finally:
            stop.set()
            await asyncio.wait_for(task, 4)
            await peer.close()
