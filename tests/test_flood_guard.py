"""Synthetic reconstructions of reported loop timings; no captured payload claims."""
import asyncio
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
import meshcore_repeater.flood_guard as guard_module
from meshcore_repeater.flood_guard import FloodGuard
from test_repeater import packet, setup_dispatcher, settle


def clock(monkeypatch):
    import openhop_core.protocol.packet_filter as filters
    current = [1000.]
    monkeypatch.setattr(guard_module, 'time', SimpleNamespace(monotonic=lambda: current[0]))
    # Only the filter's module binding, never the event loop's monotonic clock.
    monkeypatch.setattr(filters, 'time', SimpleNamespace(time=lambda: current[0], monotonic=lambda: current[0]))
    return current


def setup(events=None):
    d, radio, tx, _ = setup_dispatcher(diagnostics=events)
    # Public prefix from the incident; no private key needed for opaque forwarding.
    d.local_identity = SimpleNamespace(get_public_key=lambda: bytes.fromhex('9eae67') + bytes(29))
    d._client_repeat_delay_ms = lambda pkt: 0
    d.radio.spreading_factor, d.radio.bandwidth = 5, 500000
    return d, radio, tx


@pytest.mark.parametrize('case,hops,elapsed', [('e0c2c13a', 8, 35), ('aa464625', 9, 43)])
async def test_reported_sequences_independent_of_all_ttl_caches(case, hops, elapsed, monkeypatch):
    now = clock(monkeypatch)
    events=[]
    d, radio, tx = setup(events)
    initial=packet(payload=('synthetic-'+case).encode(), width=3)
    returned=packet(payload=initial.get_payload(), width=3,
                    path=b'\x11\x12\x13'*3 + bytes.fromhex('9eae67') + b'\x21\x22\x23'*(hops-4))
    try:
        await d._process_received_packet(initial.write_to(), -70, 5)
        await settle(d)
        assert len(tx)==1
        now[0]+=elapsed
        assert not d.packet_filter.is_duplicate(initial.calculate_packet_hash().hex()[:16])
        d.flood_guard.confirmed.clear()  # prove loop protection without either cache
        await d._process_received_packet(returned.write_to(), -70, 5)
        await settle(d)
        assert len(tx)==1
        verdict=[e for e in events if e['event']=='routing_decision'][-1]
        assert verdict['reason']=='self_in_path' and verdict['loop_match_hops']==[3]
        assert verdict['loop_self_hash']=='9eae67'
        assert initial.calculate_packet_hash()==returned.calculate_packet_hash()
        assert not d.forward_tasks and not d.flood_guard.pending
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize('elapsed', [35,45,60,120])
@pytest.mark.parametrize('width', [1,2,3])
@pytest.mark.parametrize('position', [0,2,4])
async def test_loop_matrix_no_jitter_even_when_seen_expired(elapsed,width,position,monkeypatch):
    now=clock(monkeypatch)
    d,_,tx=setup()
    hops=[b'\x11'*width for _ in range(5)]
    hops[position]=d.local_identity.get_public_key()[:width]
    pkt=packet(width=width,path=b''.join(hops))
    d.packet_filter.track_packet(pkt.calculate_packet_hash().hex()[:16])
    now[0]+=elapsed
    d._client_repeat_delay_ms=lambda pkt: pytest.fail('Loop must not create a jitter task')
    try:
        await d._process_received_packet(pkt.write_to(),-70,5)
        await settle(d)
        assert not tx and not d.flood_guard.pending
    finally:
        await d.close()


@pytest.mark.parametrize('width,path', [(2,bytes.fromhex('119eae22')), (3,bytes.fromhex('119eae672233'))])
def test_unaligned_substrings_are_not_hops(width,path):
    pkt=packet(width=width,path=path)
    result=FloodGuard.inspect_path(pkt,bytes.fromhex('9eae67'))
    assert result['loop_match_count']==0


@pytest.mark.parametrize('encoded,path', [(0xc0,b''),(65,b'\x11'),(0,b'\x11'),(255,b''),(256,b'')])
def test_invalid_path_encoding_rejected(encoded,path):
    pkt=packet();pkt.path_len=encoded;pkt.path=bytearray(path)
    with pytest.raises(ValueError):
        FloodGuard.inspect_path(pkt,bytes.fromhex('9eae67'))


async def test_pending_survives_seen_expiry_and_prevents_second_task(monkeypatch):
    now=clock(monkeypatch)
    events=[]
    d,_,tx=setup(events)
    await d._tx_lock.acquire()
    try:
        await d._process_received_packet(packet().write_to(),-70,5)
        for _ in range(3):await asyncio.sleep(0)
        assert len(d.flood_guard.pending)==1 and len(d.forward_tasks)==1
        for seconds in (35,45,60,120):
            now[0]=1000+seconds
            d.packet_filter.clear()
            await d._process_received_packet(packet(path=bytes([seconds])).write_to(),-70,5)
        assert len(d.forward_tasks)==1 and len(d.flood_guard.pending)==1
        assert [e['reason'] for e in events if e['event']=='routing_decision'][1:]==['flood_forward_pending']*4
        d._tx_lock.release()
        await settle(d)
        assert len(tx)==1 and not d.flood_guard.pending
    finally:
        if d._tx_lock.locked():d._tx_lock.release()
        await d.close()


async def test_confirmed_flood_window_bounded_no_refresh_and_new_message_passes(monkeypatch):
    now=clock(monkeypatch)
    events=[]
    d,_,tx=setup(events)
    try:
        await d._process_received_packet(packet().write_to(),-70,5);await settle(d)
        now[0]+=120
        await d._process_received_packet(packet(path=b'\x11').write_to(),-70,5);await settle(d)
        assert len(tx)==1
        assert [e for e in events if e['event']=='routing_decision'][-1]['reason']=='flood_recent_tx'
        await d._process_received_packet(packet(payload=b'new message').write_to(),-70,5);await settle(d)
        assert len(tx)==2
        now[0]=1180
        await d._process_received_packet(packet().write_to(),-70,5);await settle(d)
        assert len(tx)==3
    finally:
        await d.close()


def test_capacity_and_owner_safe_release(monkeypatch):
    now=clock(monkeypatch)
    guard=FloodGuard(max_confirmed=2,max_pending=1)
    owner=object();key=(0,'one')
    guard.reserve(key,owner)
    guard.release(key,object())
    assert guard.reason(key)=='flood_forward_pending'
    assert guard.reason((0,'two'))=='flood_pending_capacity'
    guard.release(key,owner)
    assert not guard.pending
    for key in ('one','two','three'):guard.transmitted(key)
    assert list(guard.confirmed)==['two','three']
    now[0]+=180
    assert guard.reason((0,'three')) is None and not guard.confirmed


@pytest.mark.parametrize('fail', [True,False])
async def test_failure_and_cancellation_release_reservations(fail):
    d,_,tx=setup()
    try:
        if fail:
            d.radio.send=AsyncMock(return_value=None)
            await d._process_received_packet(packet().write_to(),-70,5)
            await settle(d)
        else:
            await d._tx_lock.acquire()
            await d._process_received_packet(packet().write_to(),-70,5)
            for _ in range(3):await asyncio.sleep(0)
            await d.close()
            d._tx_lock.release()
        assert not d.flood_guard.pending and not d.flood_guard.confirmed
    finally:
        await d.close()


async def test_consumed_packet_releases_before_task_creation(monkeypatch):
    from openhop_core.node.dispatcher import Dispatcher
    async def consume(self,pkt):pkt.mark_do_not_retransmit()
    monkeypatch.setattr(Dispatcher,'_dispatch',consume)
    d,_,tx=setup()
    try:
        await d._process_received_packet(packet().write_to(),-70,5)
        await settle(d)
        assert not tx and not d.flood_guard.pending
    finally:
        await d.close()


async def test_reservation_exists_before_coroutine_and_dispatch_finish(monkeypatch):
    from openhop_core.node.dispatcher import Dispatcher
    entered, release = asyncio.Event(), asyncio.Event()
    original = Dispatcher._dispatch
    async def slow_dispatch(self,pkt):
        entered.set()
        await release.wait()
        return await original(self,pkt)
    monkeypatch.setattr(Dispatcher,'_dispatch',slow_dispatch)
    d,_,tx=setup()
    first=asyncio.create_task(d._process_received_packet(packet().write_to(),-70,5))
    try:
        await asyncio.wait_for(entered.wait(),1)
        assert len(d.flood_guard.pending)==1 and not d.forward_tasks
        d.packet_filter.clear()
        second=asyncio.create_task(d._process_received_packet(packet(path=b'\x11').write_to(),-70,5))
        await asyncio.sleep(0)
        assert len(d.flood_guard.pending)==1
        release.set()
        await asyncio.gather(first,second)
        await settle(d)
        assert len(tx)==1 and not d.flood_guard.pending
    finally:
        release.set()
        await first
        await d.close()


async def test_dispatch_error_releases_reservation(monkeypatch):
    from openhop_core.node.dispatcher import Dispatcher
    async def fail(self,pkt): raise RuntimeError('test failure')
    monkeypatch.setattr(Dispatcher,'_dispatch',fail)
    d,_,tx=setup()
    try:
        await d._process_received_packet(packet().write_to(),-70,5)
        assert not d.flood_guard.pending and not tx
    finally:
        await d.close()


def test_identity_scope_does_not_use_other_repeaters_prefix():
    pkt=packet(width=3,path=bytes.fromhex('9eae67'))
    assert FloodGuard.inspect_path(pkt,bytes.fromhex('9eae67'))['loop_match_count']==1
    assert FloodGuard.inspect_path(pkt,bytes.fromhex('ffffff'))['loop_match_count']==0
