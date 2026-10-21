"""RF startup contract; all sockets are mocks or loopback peers."""
import asyncio
from dataclasses import asdict, replace
import json
from unittest.mock import Mock, AsyncMock

import pytest
from openhop_core.hardware import protocol_constants as p

from meshcore_repeater.cli import run
from meshcore_repeater.config import load_config
from meshcore_repeater.identity import create_identity
from meshcore_repeater.radio import RepeaterRadio, RxOnlyRadio, TxBlockedError
from meshcore_repeater.rf import RFConfig
from test_repeater import config, key_path, live_rf, packet


def toml_rf(rf=None):
    values = asdict(rf or live_rf())
    return '[radio]\n' + '\n'.join(f'{k} = {json.dumps(v)}' for k, v in values.items())


def test_explicit_config_and_airtime_single_source(tmp_path):
    path = tmp_path / 'test.toml'
    path.write_text('[[radios]]\nid="lab"\nhost="127.0.0.1"\n' + toml_rf())
    cfg = load_config(path)
    assert cfg.radio == live_rf()
    assert cfg.preamble_length == 32 and cfg.bandwidth == cfg.radio.bandwidth_hz
    cfg.require_live_rf()
    path.write_text('bandwidth=62500\n' + path.read_text())
    with pytest.raises(ValueError, match='mix'):
        load_config(path)


@pytest.mark.parametrize('missing', [k for k in asdict(live_rf()) if k != 'allow_unverified_hardware'])
def test_required_fields(tmp_path, missing):
    content = '\n'.join(line for line in toml_rf().splitlines() if not line.startswith(missing + ' ='))
    path = tmp_path / 'test.toml'
    path.write_text('[[radios]]\nid="lab"\nhost="127.0.0.1"\n' + content)
    with pytest.raises(ValueError, match='Incomplete'):
        load_config(path)


@pytest.mark.parametrize('name,value', [
    ('frequency_hz', 149999999), ('frequency_hz', 960000001), ('frequency_hz', True),
    ('bandwidth_hz', 63000), ('bandwidth_hz', 62500.0), ('bandwidth_hz', True),
    ('spreading_factor', 4), ('spreading_factor', 13), ('spreading_factor', True),
    ('coding_rate', 4), ('coding_rate', 9), ('coding_rate', '4/8'),
    ('tx_power_dbm', -10), ('tx_power_dbm', 23), ('tx_power_dbm', False),
    ('sync_word', 0x1424), ('sync_word', -1), ('sync_word', 256),
    ('preamble_length', 7), ('preamble_length', 256), ('preamble_length', 32.0),
    ('modem_profile', 'unknown'), ('expected_firmware', 'v1.4.1-heltec'),
    ('allow_unverified_hardware', 'true'),
])
def test_invalid_rf(name, value):
    with pytest.raises(ValueError, match=name):
        replace(live_rf(), **{name: value})


@pytest.mark.parametrize('sf', range(5, 13))
@pytest.mark.parametrize('bw', [7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000])
def test_supported_modulation(sf, bw):
    rf = replace(live_rf(), spreading_factor=sf, bandwidth_hz=bw)
    assert len(rf.wire_bytes()) == 14
    if sf < 7:
        with pytest.raises(ValueError, match='SF5/SF6'):
            replace(rf, preamble_length=8)


def make_radio(rf=None):
    events = []
    radio = RepeaterRadio(allow_rf_tx=True, rf_config=rf or live_rf(),
                          radio_id='test', host='unused', on_receive=lambda rx: None,
                          on_rf_state=events.append)
    radio._sock = Mock()
    return radio, events


def responses(rf):
    return [(p.CMD_VERSION_RESP, rf.expected_firmware.encode()),
            (p.CMD_CONFIG_RESP, rf.wire_bytes()), (p.CMD_CONFIG_RESP, rf.wire_bytes()),
            (p.CMD_RX_STARTED, b'')]


def test_driver_options_wire_encoding_and_unknown_hardware():
    r, events = make_radio(replace(live_rf(), tx_power_dbm=-9))
    for key, value in r.rf_config.driver_options().items():
        assert getattr(r, key) == value
    assert r.rf_config.wire_bytes()[10:14] == b'\xf7\x12\x00\x20'
    r._read_frame_sync = Mock(side_effect=responses(r.rf_config))
    assert r._apply_config_sync() and r.rf_ready
    assert [call.args[0][1] for call in r._sock.sendall.call_args_list] == [
        p.CMD_GET_VERSION, p.CMD_SET_CONFIG, p.CMD_GET_CONFIG, p.CMD_RX_START]
    assert events[0]['applied'] is None
    assert events[-1]['configured'] == events[-1]['applied'] == r.rf_config.parameters()
    assert all(e['verified'] is None and e['hardware_state'] == 'unknown' for e in events)
    old_generation = r.generation
    r._close_sock()
    assert not r.rf_ready and not r._receive_ready
    assert events[-1]['applied'] is None and r.generation > old_generation
    r._sock = Mock()
    r._read_frame_sync = Mock(side_effect=responses(r.rf_config))
    assert r._apply_config_sync()
    assert r._sock.sendall.call_count == 4
    r.cleanup()


@pytest.mark.parametrize('index,bad,reason', [
    (0, b'other-firmware', 'unexpected_modem_firmware'),
    (0, b'v1.4.0-heltec\x00', 'unexpected_modem_firmware'),
    (1, b'', 'set_config_ack_mismatch'),
    (1, b'x' * 14, 'set_config_ack_mismatch'),
    (2, b'x' * 14, 'get_config_echo_mismatch'),
    (3, b'\x00', 'invalid_rx_start_ack'),
])
async def test_bad_handshake_blocks_send_and_socket(index, bad, reason):
    r, events = make_radio()
    replies = responses(r.rf_config)
    replies[index] = (replies[index][0], bad)
    r._read_frame_sync = Mock(side_effect=replies)
    assert not r._apply_config_sync()
    assert events[-1]['reason'] == reason
    await assert_blocked(r)
    # Failure during reconnect must also invalidate a previously usable connection.
    r._read_frame_sync = Mock(side_effect=responses(r.rf_config))
    assert r._apply_config_sync()
    r._read_frame_sync = Mock(side_effect=replies)
    assert not r._apply_config_sync()
    await assert_blocked(r)
    r.cleanup()


async def assert_blocked(r):
    r._cad_clear = True
    r._sending_generation = r.generation
    with pytest.raises(TxBlockedError):
        await r.send(packet().write_to())
    with pytest.raises(TxBlockedError):
        r._sock_write(p.build_frame(p.CMD_TX_REQUEST, packet().write_to()))
    assert not any(call.args[0][1] == p.CMD_TX_REQUEST for call in r._sock.sendall.call_args_list)


@pytest.mark.parametrize('failure', ['error', 'transport', 'timeout'])
def test_command_failure(failure, monkeypatch):
    r, events = make_radio()
    if failure == 'error':
        r._read_frame_sync = Mock(return_value=(p.CMD_ERROR, b'\x03'))
    elif failure == 'transport':
        r._sock.sendall.side_effect = OSError('do not log transport details')
    else:
        clock = iter([0, 1, 2, 4])
        monkeypatch.setattr('meshcore_repeater.radio.time.monotonic', lambda: next(clock))
        r._read_frame_sync = Mock(return_value=None)
    assert not r._apply_config_sync()
    assert not r.rf_ready and not r._receive_ready
    assert events[-1]['reason'] in ('modem_rejected_rf_command', 'rf_transport_error', 'rf_response_timeout')
    r.cleanup()


def test_no_rf_command_outside_handshake():
    r, _ = make_radio()
    for cmd in (p.CMD_SET_CONFIG, p.CMD_GET_CONFIG, p.CMD_GET_VERSION):
        with pytest.raises(TxBlockedError):
            r._sock_write(p.build_frame(cmd, r.rf_config.wire_bytes() if cmd == p.CMD_SET_CONFIG else b''))
    r._sock.sendall.assert_not_called()
    r.cleanup()


@pytest.mark.parametrize('mode', ['observe', 'simulate'])
async def test_rx_modes_explicit_profile_without_modem_configuration(key_path, mode):
    create_identity(key_path)
    stop, lines = asyncio.Event(), []
    radio = Mock()
    radio.heartbeat = AsyncMock()
    # Stop from the worker thread safely.
    loop = asyncio.get_running_loop()
    radio.begin.side_effect = lambda: loop.call_soon_threadsafe(stop.set)
    factory = Mock(return_value=radio)
    await run(config(mode=mode, identity_path=str(key_path), radio=live_rf()), stop,
              factory=factory, emit=lines.append)
    kwargs = factory.call_args.kwargs
    assert {key: kwargs[key] for key in live_rf().driver_options()} == live_rf().driver_options()
    assert 'allow_rf_tx' not in kwargs and 'rf_config' not in kwargs
    state = next(json.loads(line) for line in lines if json.loads(line)['event'] == 'rf_state')
    assert state['configured'] == live_rf().parameters() and state['applied'] is None
    real = RxOnlyRadio(radio_id='test', host='unused', on_receive=lambda rx: None, **live_rf().driver_options())
    real._sock = Mock()
    for cmd in (p.CMD_SET_CONFIG, p.CMD_GET_CONFIG, p.CMD_GET_VERSION, p.CMD_TX_REQUEST):
        with pytest.raises(TxBlockedError):
            real._sock_write(p.build_frame(cmd))
    real.cleanup()


async def test_live_requires_rf_and_explicit_unknown_acceptance(key_path):
    create_identity(key_path)
    factory = Mock()
    for rf, match in ((None, 'complete explicit'), (replace(live_rf(), allow_unverified_hardware=False), 'readback')):
        with pytest.raises(ValueError, match=match):
            await run(config(mode='repeater', identity_path=str(key_path), radio=rf),
                      asyncio.Event(), factory=factory, enable_rf_tx=True)
    factory.assert_not_called()


async def test_failed_startup_cleans_up(key_path):
    create_identity(key_path)
    r = Mock(rf_ready=False)
    factory = Mock(return_value=r)
    with pytest.raises(RuntimeError, match='startup check failed'):
        await run(config(mode='repeater', identity_path=str(key_path), radio=live_rf()),
                  asyncio.Event(), factory=factory, enable_rf_tx=True, emit=lambda line: None)
    r.cleanup.assert_called_once()


@pytest.mark.parametrize('attribute,value,reason', [
    ('version', b'wrong', 'unexpected_modem_firmware'),
    ('set_ack', b'', 'set_config_ack_mismatch'),
    ('get_echo', b'wrong', 'get_config_echo_mismatch'),
    ('reject_config', True, 'modem_rejected_rf_command'),
])
async def test_loopback_startup_rejection(key_path, attribute, value, reason):
    from test_observer import Modem
    from meshcore_repeater.config import RadioConfig
    create_identity(key_path)
    peer = await Modem(allow_tx=True).start()
    setattr(peer, attribute, value)
    cfg = replace(config(mode='repeater', identity_path=str(key_path), radio=live_rf()),
                  radios=(RadioConfig('lab', '127.0.0.1', peer.port),))
    lines = []
    try:
        with pytest.raises(RuntimeError, match='startup check failed'):
            await asyncio.wait_for(run(cfg, asyncio.Event(), enable_rf_tx=True, emit=lines.append), 5)
        assert any(json.loads(line).get('reason') == reason for line in lines)
        assert p.CMD_TX_REQUEST not in peer.commands and p.CMD_CAD_REQUEST not in peer.commands
        if attribute == 'version':
            assert p.CMD_SET_CONFIG not in peer.commands
    finally:
        await peer.close()


async def test_loopback_reconnect_wrong_firmware_then_recovery(key_path):
    from test_observer import Modem
    from meshcore_repeater.config import RadioConfig
    create_identity(key_path)
    peer = await Modem(allow_tx=True).start()
    cfg = replace(config(mode='repeater', identity_path=str(key_path), radio=live_rf()),
                  radios=(RadioConfig('lab', '127.0.0.1', peer.port),), heartbeat_interval=.05)
    stop, lines = asyncio.Event(), []
    task = asyncio.create_task(run(cfg, stop, enable_rf_tx=True, emit=lines.append))
    try:
        writer = await asyncio.wait_for(peer.ready.get(), 3)
        # Wait for the CLI's first maintenance heartbeat: begin() has returned
        # and the startup check has completed before we disconnect.
        async with asyncio.timeout(3):
            while peer.commands.count(p.CMD_PING) < 2:
                await asyncio.sleep(.01)
        peer.version = b'wrong'
        writer.close()
        await writer.wait_closed()
        async with asyncio.timeout(5):
            while not any(json.loads(line).get('reason') == 'unexpected_modem_firmware' for line in lines):
                await asyncio.sleep(.01)
        assert peer.commands.count(p.CMD_SET_CONFIG) == 1
        assert p.CMD_TX_REQUEST not in peer.commands
        failed = [json.loads(line) for line in lines if json.loads(line).get('reason') == 'unexpected_modem_firmware']
        assert failed and all(not e['rf_ready'] for e in failed)
        peer.version = b'v1.4.0-heltec'
        await asyncio.wait_for(peer.ready.get(), 6)
        assert peer.commands.count(p.CMD_SET_CONFIG) == 2
        assert peer.commands.count(p.CMD_GET_CONFIG) == 2
    finally:
        stop.set()
        await asyncio.wait_for(task, 5)
        await peer.close()


@pytest.mark.parametrize('interruption', ['disarm', 'disconnect'])
def test_connection_change_or_shutdown_during_handshake(interruption):
    r, events = make_radio()
    replies = iter(responses(r.rf_config))
    def read(**kwargs):
        response = next(replies)
        if response[0] == p.CMD_RX_STARTED:
            r.disarm() if interruption == 'disarm' else r._close_sock()
        return response
    r._read_frame_sync = read
    assert not r._apply_config_sync()
    assert not r.rf_ready and not r._receive_ready
    assert events[-1]['reason'] == ('radio_stopping' if interruption == 'disarm' else 'rf_connection_changed')
    r.cleanup()


def test_driver_rejects_missing_and_conflicting_rf():
    kwargs = dict(allow_rf_tx=True, radio_id='test', host='unused', on_receive=lambda rx: None)
    with pytest.raises(ValueError, match='explicit RFConfig'):
        RepeaterRadio(**kwargs)
    with pytest.raises(ValueError, match='Conflicting'):
        RepeaterRadio(**kwargs, rf_config=live_rf(), preamble_length=8)
    with pytest.raises(ValueError, match='readback'):
        RepeaterRadio(**kwargs, rf_config=replace(live_rf(), allow_unverified_hardware=False))


@pytest.mark.parametrize('configuring', [False, True])
def test_handshake_helper_cannot_bypass_tx_gate(configuring):
    r, _ = make_radio()
    r._rf_configuring = configuring
    with pytest.raises(TxBlockedError):
        r._rf_exchange(p.CMD_TX_REQUEST, packet().write_to(), p.CMD_TX_DONE)
    r._sock.sendall.assert_not_called()
    assert r._rf_command is None
    r.cleanup()


async def test_handshake_rx_preserved_but_never_forwarded(key_path):
    import struct
    from meshcore_repeater.radio import Reception
    from meshcore_repeater.observer import record
    r, events = make_radio()
    r.set_event_loop(Mock())
    replies = responses(r.rf_config)
    replies.insert(1, (p.CMD_RX_PACKET, struct.pack('<hhh', -70, 50, -70) + packet().write_to()))
    r._read_frame_sync = Mock(side_effect=replies)
    assert r._apply_config_sync()
    rx = r._event_loop.call_soon_threadsafe.call_args.args[1]
    assert isinstance(rx, Reception) and record(rx)['meshcore_id']
    assert rx.forwarding_block_reason == 'rf_configuration_in_progress'
    r.cleanup()
    # Deliver that snapshot after the handshake: the CLI logs RX and a blocked
    # decision even though the current connection could now transmit.
    create_identity(key_path)
    stop, lines = asyncio.Event(), []
    loop = asyncio.get_running_loop()
    radio = Mock(rf_ready=True)
    def factory(**kwargs):
        def begin():
            loop.call_soon_threadsafe(kwargs['on_receive'], rx)
            loop.call_soon_threadsafe(stop.set)
        radio.begin.side_effect = begin
        return radio
    await run(config(mode='repeater', identity_path=str(key_path), radio=live_rf(), format='jsonl'),
              stop, factory=factory, enable_rf_tx=True, emit=lines.append)
    records = [json.loads(line) for line in lines]
    assert any(e['event'] == 'rx' and e['rx_id'] == rx.rx_id for e in records)
    decisions = [e for e in records if e['event'] == 'routing_decision']
    assert len(decisions) == 1 and decisions[0]['reason'] == 'rf_configuration_in_progress'
    radio.send.assert_not_called()
