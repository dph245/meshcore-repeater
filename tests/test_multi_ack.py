"""Offline reference wire vectors and real scheduler admission, no endpoints."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from openhop_core.protocol import Packet
from meshcore_repeater.ack import AckConfig
from meshcore_repeater.validation import ValidationError, validate_raw
from test_direct_regression import ACK, raw_packet
from test_repeater import setup_dispatcher, settle


def setup(extra=1, spacing=100):
    events = []
    d, radio, tx, identity = setup_dispatcher(diagnostics=events, ack=AckConfig(extra, spacing))
    d._client_repeat_delay_ms = lambda p: 0
    # In-memory modem mock, exercising backend + TX lock + airtime budget.
    d.radio.mode = 'repeater'
    radio.send = AsyncMock(return_value={'airtime_ms': 1})
    return d, radio, tx, identity, events


@pytest.mark.parametrize('extra', [0, 1, 2, 3])
@pytest.mark.parametrize('width', [1, 2, 3])
@pytest.mark.parametrize('route', [2, 3])
async def test_reference_wire_sequence(extra, width, route):
    d, radio, tx, identity, events = setup(extra)
    path = identity.get_public_key()[:width] + b'\x22' * width
    raw = raw_packet(3, width, path, ACK, route)
    try:
        await d._process_received_packet(raw, -70, 5)
        await settle(d)
        expected = [raw_packet(10, width, b'\x22' * width, bytes([(n << 4) | 3]) + ACK)
                    for n in range(extra, 0, -1)] + [raw_packet(3, width, b'\x22' * width, ACK)]
        assert [call.args[0] for call in radio.send.await_args_list] == expected
        assert [e['ack_kind'] for e in tx] == ['extra'] * extra + ['normal']
        assert not d.pending_acks
        # Echoes and repeated ingress do not generate another train.
        for frame in [raw] + expected:
            await d._process_received_packet(frame, -70, 5)
        await settle(d)
        assert radio.send.await_count == extra + 1
    finally:
        await d.close()


@pytest.mark.parametrize('width', [1, 2, 3])
@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('lost_first', [False, True])
async def test_multipart_loss_and_final_dedup(width, route, lost_first):
    d, radio, tx, identity, events = setup()
    path = identity.get_public_key()[:width]
    try:
        # First available part suffices even when the initial part was lost.
        for n in ([1] if lost_first else [2, 1]):
            await d._process_received_packet(raw_packet(10, width, path, bytes([(n << 4) | 3]) + ACK, route), -70, 5)
        await d._process_received_packet(raw_packet(3, width, path, ACK, route), -70, 5)
        await settle(d)
        assert [c.args[0] for c in radio.send.await_args_list] == [
            raw_packet(10, width, b'', b'\x13' + ACK), raw_packet(3, width, b'', ACK)]
        assert any(e.get('decision') == 'duplicate' for e in events)
    finally:
        await d.close()


@pytest.mark.parametrize('spacing', [100, 300, 550])
async def test_spacing(spacing):
    d, radio, tx, identity, _ = setup(2, spacing)
    times = []
    async def send(raw):
        times.append(asyncio.get_running_loop().time())
        return {'airtime_ms': 1}
    radio.send.side_effect = send
    try:
        await d._process_received_packet(raw_packet(3, 1, identity.get_public_key()[:1], ACK), -70, 5)
        await settle(d)
        assert all(b-a >= spacing / 1000 - .005 for a,b in zip(times, times[1:]))
    finally:
        await d.close()


@pytest.mark.parametrize('path_case', ['zero', 'foreign'])
@pytest.mark.parametrize('kind', [3, 10])
async def test_no_relay_for_zero_or_foreign(path_case, kind):
    d, radio, _, identity, _ = setup(3)
    path = b'' if path_case == 'zero' else bytes([identity.get_public_key()[0] ^ 255])
    try:
        await d._process_received_packet(raw_packet(kind, 1, path, (b'\x13' if kind == 10 else b'') + ACK), -70, 5)
        await settle(d)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_busy_queue_budget_and_loss():
    d, radio, _, identity, _ = setup(3)
    raw = raw_packet(3, 1, identity.get_public_key()[:1], ACK)
    await d._tx_lock.acquire()
    try:
        await d._process_received_packet(raw, -70, 5)
        for _ in range(10):
            await asyncio.sleep(0)
        radio.send.assert_not_awaited()
        # Pending reservation remains authoritative beyond seen-table expiry.
        d.packet_filter.clear()
        await d._process_received_packet(raw, -70, 5)
        assert len(d.pending_acks) == 1
        d._tx_budget_ms = 0
        d._tx_lock.release()
        await asyncio.sleep(.01)
        radio.send.assert_not_awaited()
        await d.close()  # Cancels budget wait and releases reservations.
        assert not d.pending_acks
    finally:
        if d._tx_lock.locked():
            d._tx_lock.release()
        await d.close()


async def test_failed_extra_still_sends_final_without_retry():
    d, radio, _, identity, _ = setup(2)
    radio.send.side_effect = [None, {'airtime_ms': 1}, {'airtime_ms': 1}]
    try:
        await d._process_received_packet(raw_packet(3, 1, identity.get_public_key()[:1], ACK), -70, 5)
        await settle(d)
        assert radio.send.await_count == 3
        assert radio.send.await_args.args[0] == raw_packet(3, 1, b'', ACK)
    finally:
        await d.close()


async def test_maximum_ack_falls_back_to_normal():
    d, radio, _, identity, events = setup(3)
    payload = bytes(184)
    try:
        await d._process_received_packet(raw_packet(3, 1, identity.get_public_key()[:1], payload), -70, 5)
        await settle(d)
        assert [c.args[0] for c in radio.send.await_args_list] == [raw_packet(3, 1, b'', payload)]
        assert sum(e['event'] == 'ack_extra_skipped' for e in events) == 3
    finally:
        await d.close()


@pytest.mark.parametrize('payload', [b'', b'\x13abc', b'\x12abcdef'])
def test_invalid_multipart(payload):
    with pytest.raises((ValidationError, ValueError)):
        validate_raw(raw_packet(10, 1, b'\x22', payload))


@pytest.mark.parametrize('kwargs', [dict(extra_transmissions=-1), dict(extra_transmissions=4),
    dict(extra_transmissions=True), dict(spacing_ms=99), dict(spacing_ms=5001), dict(spacing_ms=1.5)])
def test_config_bounds(kwargs):
    with pytest.raises(ValueError):
        AckConfig(**kwargs)


async def test_every_frame_debits_budget_and_serializes_after_stall():
    d, radio, tx, identity, _ = setup(3)
    entered, release = asyncio.Event(), asyncio.Event()
    debits, started, ended = [], [], []
    original = d._debit_tx_budget
    def debit(packet):
        debits.append(packet.write_to())
        return original(packet)
    d._debit_tx_budget = debit
    async def send(raw):
        assert d._tx_lock.locked()
        started.append(asyncio.get_running_loop().time())
        if len(started) == 1:
            entered.set()
            await release.wait()
        ended.append(asyncio.get_running_loop().time())
        return {'airtime_ms': 1}
    radio.send.side_effect = send
    try:
        await d._process_received_packet(raw_packet(3, 1, identity.get_public_key()[:1], ACK), -70, 5)
        await asyncio.wait_for(entered.wait(), 1)
        await asyncio.sleep(.2)
        assert len(started) == 1
        release.set()
        await settle(d)
        assert len(debits) == 4
        assert all(b-a >= .095 for a,b in zip(started, started[1:]))
    finally:
        release.set()
        await d.close()


async def test_queue_capacity_and_reconnect():
    d, radio, _, identity, events = setup(3)
    raw = raw_packet(3, 1, identity.get_public_key()[:1], ACK)
    try:
        d.pending_acks.update(str(i) for i in range(256))
        await d._process_received_packet(raw, -70, 5)
        await settle(d)
        radio.send.assert_not_awaited()
        assert any(e.get('reason') == 'ack_queue_capacity' for e in events)
        d.pending_acks.clear()
        d.packet_filter.clear()
        async def send(raw):
            radio.generation += 1
            return {'airtime_ms': 1}
        radio.send.side_effect = send
        await d._process_received_packet(raw, -70, 5)
        await settle(d)
        assert radio.send.await_count == 1
        assert not d.pending_acks
    finally:
        await d.close()


async def test_exception_in_extra_does_not_cancel_final(caplog):
    caplog.set_level('DEBUG')
    d, radio, _, identity, _ = setup(1)
    radio.send.side_effect = [ConnectionError('sensitive'), {'airtime_ms': 1}]
    try:
        await d._process_received_packet(raw_packet(3, 1, identity.get_public_key()[:1], ACK), -70, 5)
        await settle(d)
        assert radio.send.await_count == 2
        assert 'sensitive' not in caplog.text
        assert radio.send.await_args.args[0] == raw_packet(3, 1, b'', ACK)
    finally:
        await d.close()


@pytest.mark.parametrize('queue_wait', [0, 5])
@pytest.mark.parametrize('remaining', [None, 0, 1, 15])
async def test_reference_timing_with_airtime_and_queue(monkeypatch, queue_wait, remaining):
    """Virtual time isolates planned spacing from airtime and admission stalls."""
    from types import SimpleNamespace
    import meshcore_repeater.repeater as adapter
    d, radio, tx, identity, _ = setup(2, 300)
    clock, starts = [1000.0], []
    async def sleep(delay):
        clock[0] += delay
        await asyncio.sleep(0)
    monkeypatch.setattr(adapter, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    monkeypatch.setattr(adapter, 'asyncio', SimpleNamespace(**(vars(asyncio) | {'sleep': sleep})))
    d._client_repeat_delay_ms = lambda p: getattr(p, '_ack_receive_delay', 0)
    original_budget = d._await_tx_budget
    first = True
    async def budget(packet):
        nonlocal first
        if first:
            clock[0] += queue_wait
            first = False
        await original_budget(packet)
    d._await_tx_budget = budget
    async def send(raw):
        starts.append(clock[0])
        clock[0] += .05  # 50ms RF occupancy must not add 50ms to spacing.
        return {'airtime_ms': 50}
    radio.send.side_effect = send
    payload = ACK if remaining is None else bytes([(remaining << 4) | 3]) + ACK
    try:
        await d._process_received_packet(raw_packet(3 if remaining is None else 10, 1,
                                        identity.get_public_key()[:1], payload), -70, 5)
        await settle(d)
        initial = 1000 + queue_wait + (0 if remaining is None else (remaining + 1) * .3)
        assert starts == pytest.approx([initial, initial + .3, initial + .6])
        for item, call in zip(tx, radio.send.await_args_list):
            import hashlib
            assert item['planned_raw_sha256'] == hashlib.sha256(call.args[0]).hexdigest()
    finally:
        await d.close()
