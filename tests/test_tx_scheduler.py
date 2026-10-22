"""Scheduler regressions without hardware, wall-clock sleeps or timing retuning."""
import asyncio
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
import openhop_core.node.dispatcher as core
import meshcore_repeater.repeater as adapter
from meshcore_repeater.diagnostics import RoutingTrace, routing_trace
from meshcore_repeater.observer import record
from meshcore_repeater.radio import Reception
from test_repeater import packet, setup_dispatcher, settle, live_rf


def zero_jitter(monkeypatch):
    # Keep the adapter's diagnostic hook; replace only RNG-derived core delay.
    monkeypatch.setattr(core.Dispatcher, '_client_repeat_delay_ms', lambda self, pkt: 0)


def virtual_clock(monkeypatch):
    clock = [1000.0]
    timer = SimpleNamespace(monotonic=lambda: clock[0])
    monkeypatch.setattr(core, 'time', timer)
    monkeypatch.setattr(adapter, 'time', timer)
    return clock


async def test_budget_reserve_can_wait_minutes_without_holding_lock(monkeypatch):
    zero_jitter(monkeypatch)
    clock = virtual_clock(monkeypatch)
    events = []
    d, radio, _, _ = setup_dispatcher(diagnostics=events, preamble_length=32)
    d.radio.mode = 'repeater'  # Memory-only mock, never a TCP radio.
    radio.send = AsyncMock(return_value={'airtime_ms': 1.0})
    d._tx_budget_ms = 0
    sleeps = []
    async def sleep(delay):
        sleeps.append(delay)
        assert not d._tx_lock.locked()
        clock[0] += max(delay, .000001)
        await asyncio.sleep(0)
    monkeypatch.setattr(core, 'asyncio', SimpleNamespace(**(vars(asyncio) | {'sleep': sleep})))
    try:
        await d._process_received_packet(packet().write_to(), -70, 5)
        await settle(d)
        assert sleeps[0] == pytest.approx(115.5584)
        wait = next(e for e in events if e['event'] == 'tx_budget_wait')
        assert wait['budget_delay_ms'] == pytest.approx(115558.4)
        assert not wait['tx_lock_locked']
        result = next(e for e in events if e['event'] == 'tx_result')
        assert result['budget_wait_ms'] >= 115558.4 - .001
        assert result['lock_and_admission_overhead_ms'] < .01
        assert result['forward_queue_depth'] == 1
        assert result['modem_response'] == 'driver_returned_metadata'
        assert not d.forward_tasks
    finally:
        await d.close()


async def test_old_forward_has_no_expiry_and_lock_delay_is_visible(monkeypatch):
    zero_jitter(monkeypatch)
    clock = virtual_clock(monkeypatch)
    events = []
    d, radio, _, _ = setup_dispatcher(diagnostics=events)
    d.radio.mode = 'repeater'
    radio.send = AsyncMock(return_value={'airtime_ms': 1.0})
    await d._tx_lock.acquire()
    try:
        await d._process_received_packet(packet().write_to(), -70, 5)
        for _ in range(4):
            await asyncio.sleep(0)
        assert any(e['event'] == 'tx_admission_wait' for e in events)
        radio.send.assert_not_awaited()
        clock[0] += 366
        d._tx_lock.release()
        await settle(d)
        result = next(e for e in events if e['event'] == 'tx_result')
        assert result['queue_wait_ms'] == pytest.approx(366000)
        assert result['lock_and_admission_overhead_ms'] == pytest.approx(366000)
        assert result['budget_wait_ms'] == 0
        assert result['planned_delay_ms'] == 0
    finally:
        if d._tx_lock.locked():
            d._tx_lock.release()
        await d.close()


async def test_older_active_forward_serializes_new_trace(monkeypatch):
    zero_jitter(monkeypatch)
    events = []
    d, radio, _, identity = setup_dispatcher(diagnostics=events)
    d.radio.mode = 'repeater'
    entered, release = asyncio.Event(), asyncio.Event()
    active, peak = 0, 0
    async def send(data):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        entered.set()
        try:
            await release.wait()
            return {'airtime_ms': 1.0}
        finally:
            active -= 1
    radio.send = AsyncMock(side_effect=send)
    try:
        await d._process_received_packet(packet().write_to(), -70, 5)
        await asyncio.wait_for(entered.wait(), 1)
        trace_packet = packet(2, payload=b'\x01' * 8 + b'\x00' + identity.get_public_key()[:1])
        trace_packet.header = (9 << 2) | 2
        await d._process_received_packet(trace_packet.write_to(), -70, 5)
        for _ in range(4):
            await asyncio.sleep(0)
        assert len(d.forward_tasks) == 2
        assert radio.send.await_count == 1
        assert any(e['event'] == 'tx_admission_wait' and e['packet_type'] == 9
                   and e['tx_lock_locked'] for e in events)
        release.set()
        await settle(d)
        assert peak == 1 and radio.send.await_count == 2
        assert [e['packet_type'] for e in events if e['event'] == 'tx_result'] == [5, 9]
        assert not d.forward_tasks
    finally:
        release.set()
        await d.close()


@pytest.mark.parametrize('action', ['reconnect', 'shutdown'])
async def test_budget_waiters_cancel_or_remain_until_budget_wakes(monkeypatch, action):
    zero_jitter(monkeypatch)
    events = []
    d, radio, _, _ = setup_dispatcher(diagnostics=events)
    d._tx_budget_ms = 0
    try:
        await d._process_received_packet(packet().write_to(), -70, 5)
        for _ in range(4):
            await asyncio.sleep(0)
        assert len(d.forward_tasks) == 1
        if action == 'reconnect':
            radio.generation += 1
            await asyncio.sleep(0)
            # Current behavior: reconnect does not cancel a budget sleeper.
            assert len(d.forward_tasks) == 1
        await asyncio.wait_for(d.close(), 1)
        assert not d.forward_tasks and not d.tasks
        assert any(e['event'] == 'tx_cancelled' for e in events)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_backend_start_is_not_rf_start_and_response_is_correlated(monkeypatch):
    from openhop_core.hardware import protocol_constants as p
    from openhop_core.hardware.tcp_radio import TCPLoRaRadio
    from meshcore_repeater.radio import RepeaterRadio
    events = []
    r = RepeaterRadio(allow_rf_tx=True, rf_config=live_rf(), radio_id='lab', host='unused',
                      on_receive=lambda rx: None, on_tx_state=events.append)
    r._sock = Mock()
    r.rf_ready = r._receive_ready = True
    r._cad_clear = True
    r._sending_generation = r.generation
    trace = RoutingTrace(record(Reception('now', 'lab', packet().write_to(), -70, 5)), 'repeater')
    token = routing_trace.set(trace)
    async def command(self, cmd, payload, expected, timeout):
        self._sock_write(p.build_frame(cmd, payload))
        return b'\xe8\x03\x00\x00'
    monkeypatch.setattr(TCPLoRaRadio, '_send_command', command)
    try:
        response = await r._send_command(p.CMD_TX_REQUEST, packet().write_to(), p.CMD_TX_DONE)
        assert response == b'\xe8\x03\x00\x00'
        assert [e['event'] for e in events] == ['tx_request_written', 'tx_modem_response']
        assert {e['rx_id'] for e in events} == {trace.received['rx_id']}
        assert events[-1]['response_received'] and events[-1]['response_length'] == 4
        assert events[-1]['expected_response'] == p.CMD_TX_DONE
        assert 'payload' not in events[-1]
        assert datetime.fromisoformat(events[0]['tx_request_written_at']) <= datetime.fromisoformat(events[1]['modem_response_at'])
    finally:
        routing_trace.reset(token)
        r.cleanup()


async def test_dedup_expiry_cannot_enqueue_same_id_while_first_is_pending(monkeypatch):
    import openhop_core.protocol.packet_filter as filters
    zero_jitter(monkeypatch)
    clock = [1000.0]
    monkeypatch.setattr(filters, 'time', SimpleNamespace(time=lambda: clock[0]))
    events = []
    d, radio, _, _ = setup_dispatcher(diagnostics=events)
    d.radio.mode = 'repeater'
    radio.send = AsyncMock(return_value={'airtime_ms': 1.0})
    await d._tx_lock.acquire()
    try:
        await d._process_received_packet(packet().write_to(), -70, 5)
        await d._process_received_packet(packet(path=b'\x22').write_to(), -70, 5)
        clock[0] += 31
        await d._process_received_packet(packet(path=b'\x33').write_to(), -70, 5)
        for _ in range(4):
            await asyncio.sleep(0)
        assert len(d.forward_tasks) == 1
        assert [e['decision'] for e in events if e['event'] == 'routing_decision'] == ['forwarded', 'duplicate', 'duplicate']
        d._tx_lock.release()
        await settle(d)
        assert [e for e in events if e['event'] == 'routing_decision'][-1]['reason'] == 'flood_forward_pending'
        assert radio.send.await_count == 1
    finally:
        if d._tx_lock.locked():
            d._tx_lock.release()
        await d.close()


async def test_busy_cad_releases_locks_and_following_send_can_complete(monkeypatch):
    import openhop_core.hardware.tcp_radio as driver
    from openhop_core.hardware import protocol_constants as p
    from meshcore_repeater.radio import RepeaterRadio
    events = []
    r = RepeaterRadio(allow_rf_tx=True, rf_config=live_rf(), radio_id='lab', host='unused',
                      on_receive=lambda rx: None, on_tx_state=events.append)
    r._sock = Mock()
    r._initialized = r.rf_ready = r._receive_ready = True
    clock = [100.0]
    monkeypatch.setattr(driver, 'time', SimpleNamespace(monotonic=lambda: clock[0]))
    async def busy(**kwargs):
        clock[0] += 5
        return True
    r._perform_cad = busy
    trace = RoutingTrace(record(Reception('now', 'lab', packet().write_to(), -70, 5)), 'repeater')
    token = routing_trace.set(trace)
    try:
        assert await r.send(packet().write_to()) is None
        r._sock.sendall.assert_not_called()
        assert not r._tx_lock.locked() and not r._command_lock.locked()
        assert any(e.get('command_exception') == 'TxBlockedError' for e in events)
        async def clear(**kwargs):
            r._cad_clear = True
            return False
        r._perform_cad = clear
        async def command(self, cmd, payload, expected, timeout):
            self._sock_write(p.build_frame(cmd, payload))
            return b'\xe8\x03\x00\x00' if cmd == p.CMD_TX_REQUEST else b''
        monkeypatch.setattr(driver.TCPLoRaRadio, '_send_command', command)
        assert (await r.send(packet().write_to()))['airtime_ms'] == 1
        assert not r._tx_lock.locked() and not r._command_lock.locked()
    finally:
        routing_trace.reset(token)
        r.cleanup()


async def test_missing_modem_response_is_not_labelled_confirmation():
    from openhop_core.hardware import protocol_constants as p
    from meshcore_repeater.radio import RepeaterRadio
    events = []
    r = RepeaterRadio(allow_rf_tx=True, rf_config=live_rf(), radio_id='lab', host='unused',
                      on_receive=lambda rx: None, on_tx_state=events.append)
    r._sock = Mock()
    r.rf_ready = r._receive_ready = True
    r._cad_clear = True
    r._sending_generation = r.generation
    token = routing_trace.set(RoutingTrace(record(Reception('now', 'lab', packet().write_to(), -70, 5)), 'repeater'))
    try:
        assert await r._send_command(p.CMD_TX_REQUEST, packet().write_to(), p.CMD_TX_DONE, timeout=.001) is None
        assert events[-1]['event'] == 'tx_modem_response'
        assert events[-1]['response_received'] is False
        assert events[-1]['modem_error_code'] is None
        assert not r._command_lock.locked()
        assert not r._response_events
    finally:
        routing_trace.reset(token)
        r.cleanup()
