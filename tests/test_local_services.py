"""Offline DISCOVER/ADVERT vectors through the existing serialized TX path."""
import asyncio
from unittest.mock import AsyncMock

import pytest
from openhop_core.protocol import PacketBuilder, parse_advert_payload
from openhop_core.protocol.packet_utils import calculate_lora_airtime_ms
from meshcore_repeater.config import load_config
from meshcore_repeater.local_services import RepeaterConfig
from meshcore_repeater.routing_policy import RoutingPolicyConfig
from meshcore_repeater.regions import RegionsConfig
from meshcore_repeater.identity import create_identity, load_identity
from meshcore_repeater.validation import validate_packet, validate_forward_input, ValidationError
from test_repeater import setup_dispatcher, key_path


def setup(**kwargs):
    events = []
    d, radio, tx, identity = setup_dispatcher(diagnostics=events,
        repeater=RepeaterConfig(**kwargs), regions=RegionsConfig(),
        routing_policy=RoutingPolicyConfig('enforce', 0, 0, 0))
    d.radio.spreading_factor, d.radio.bandwidth = 5, 500000
    d.local_services.discovery_delay_ms = lambda packet: 0
    return d, radio, tx, identity, events


async def complete(d):
    async with asyncio.timeout(3):
        if d.local_services.tasks:
            await asyncio.gather(*tuple(d.local_services.tasks))


@pytest.mark.parametrize('prefix', [False, True])
@pytest.mark.parametrize('snr,encoded', [(-10.25, 215), (0, 0), (5.75, 23), (-50, 128), (40, 127)])
async def test_discover_wire_response_and_scope_bypass(prefix, snr, encoded):
    d, radio, tx, identity, events = setup(discoverable=True, name='TestPeater')
    captured = []
    original = d.radio.send
    async def capture(raw):
        captured.append(raw)
        return await original(raw)
    d.radio.send = capture
    pkt = PacketBuilder.create_discovery_request(0x12345678, 4, prefix_only=prefix)
    try:
        await d._process_received_packet(pkt.write_to(), -70, snr)
        await complete(d)
        expected = bytes([0x2e, 0, 0x92, encoded]) + bytes.fromhex('78563412')
        expected += identity.get_public_key()[:8 if prefix else 32]
        assert captured == [expected]
        assert len(tx) == 1 and not d.forward_tasks
        assert tx[0]['routing_mode'] == 2 and tx[0]['path_hops'] == 0
        result = next(e for e in events if e['event'] == 'discover_response_result')
        assert result['success'] and result['request_tag'] == 0x12345678
        assert result['prefix_only'] is prefix and result['reason'] == 'simulated'
        assert not any(e['event'] == 'routing_policy' for e in events)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize('length,valid', [(1, False), (5, False), (6, True), (7, True), (9, True), (10, True), (11, True)])
async def test_request_length_matches_firmware(length, valid):
    d, radio, tx, _, events = setup(discoverable=True)
    pkt = PacketBuilder.create_discovery_request(7, 4)
    pkt.payload = (pkt.payload + b'\x00' * 10)[:length]
    pkt.payload_len = length
    try:
        await d._process_received_packet(pkt.write_to())
        await complete(d)
        assert bool(tx) is valid
        assert next(e for e in events if e['event'] == 'discover_request')['reason'] == ('accepted' if valid else 'invalid_request')
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize('route,hops', [(0, 0), (1, 0), (2, 1), (3, 1)])
async def test_discover_must_be_direct_zero_hop(route, hops):
    d, _, tx, _, events = setup(discoverable=True)
    pkt = PacketBuilder.create_discovery_request(7, 4)
    pkt.header = (11 << 2) | route
    pkt.path_len, pkt.path = hops, bytearray(b'\x11' * hops)
    try:
        await d._process_received_packet(pkt.write_to())
        await complete(d)
        assert not tx and not d.forward_tasks
        assert next(e for e in events if e['event'] == 'discover_request')['reason'] == 'invalid_request'
    finally:
        await d.close()


@pytest.mark.parametrize('since,allowed', [(0, True), (99, True), (100, True), (101, False), (0xffffffff, False)])
async def test_since_inclusive_boundary(since, allowed):
    d, _, tx, _, events = setup(discoverable=True, discovery_modified_at=100)
    try:
        await d._process_received_packet(PacketBuilder.create_discovery_request(1, 4, since).write_to())
        await complete(d)
        assert bool(tx) is allowed
        assert next(e for e in events if e['event'] == 'discover_request')['reason'] == ('accepted' if allowed else 'since_not_modified')
    finally:
        await d.close()


async def test_rate_limit_includes_filter_misses_and_window_boundary(monkeypatch):
    d, _, tx, _, events = setup(discoverable=True)
    monkeypatch.setattr('meshcore_repeater.local_services.time.time', lambda: 1000)
    try:
        for tag in range(5):
            await d._process_received_packet(PacketBuilder.create_discovery_request(tag, 2).write_to())
        reasons = [e['reason'] for e in events if e['event'] == 'discover_request']
        assert reasons == ['type_filter_mismatch'] * 4 + ['rate_limited']
        assert not d.local_services._allow_request(1119)
        assert d.local_services._allow_request(1120)
        assert not tx
    finally:
        await d.close()


@pytest.mark.parametrize('state,reason', [('disabled', 'discoverability_disabled'), ('repeat_off', 'repeater_disabled'), ('observe', 'observe_tx_blocked')])
async def test_discover_disabled_modes(state, reason):
    d, radio, tx, _, events = setup(discoverable=state != 'disabled')
    if state == 'repeat_off':
        d.set_client_repeat_enabled(False)
    if state == 'observe':
        d.radio.mode = 'observe'
    try:
        await d._process_received_packet(PacketBuilder.create_discovery_request(7, 4).write_to())
        assert not tx and not d.local_services.tasks
        assert next(e for e in events if e['event'] == 'discover_request')['reason'] == reason
        radio.send.assert_not_awaited()
    finally:
        await d.close()


def test_delay_uses_flood_factor_and_widening(monkeypatch):
    from meshcore_repeater.local_services import LocalServices
    d, _, _, identity, _ = setup()
    pkt = PacketBuilder.create_discovery_response(1, 2, 0, identity.get_public_key())
    bounds = []
    monkeypatch.setattr('meshcore_repeater.local_services.random.randint', lambda low, high: bounds.append((low, high)) or high)
    airtime = calculate_lora_airtime_ms(pkt.payload_len + 2, 5, 500000, 8, 8)
    assert LocalServices.discovery_delay_ms(d.local_services, pkt) == 4 * 5 * int(airtime * .5)
    assert bounds == [(0, 5 * int(airtime * .5))]


@pytest.mark.parametrize('position', [None, (0., 0.), (52., 10.)])
def test_advert_signature_type_name_and_position(position):
    options = dict(name='TestPeater')
    if position is not None:
        options.update(latitude=position[0], longitude=position[1])
    d, _, _, identity, _ = setup(**options)
    pkt = d.local_services.build_advert()
    validate_packet(pkt)
    raw = pkt.get_payload()
    assert pkt.get_route_type() == 2 and pkt.get_path_hash_count() == 0
    assert raw[:32] == identity.get_public_key()
    assert identity.verify(raw[:36] + raw[100:], raw[36:100])
    assert raw[100] & 15 == 2 and raw[100] & 0x80
    assert bool(raw[100] & 0x10) is (position is not None)
    assert raw[101 + (8 if position is not None else 0):] == b'TestPeater'
    parsed = parse_advert_payload(raw)
    assert parsed['pubkey'] == identity.get_public_key().hex()


@pytest.mark.parametrize('name', ['', ' ', 'x'*32, 'ä'*16, 'bad[name', 'bad]name', 'bad:name', 'bad,name', 'bad?name', 'bad*name', 'bad\\name', 'bad\nname', 'bad\x00name'])
def test_invalid_name(name):
    with pytest.raises(ValueError):
        RepeaterConfig(name=name)


@pytest.mark.parametrize('kwargs', [dict(latitude=1), dict(longitude=1), dict(latitude=91, longitude=0),
    dict(latitude=0, longitude=float('nan')), dict(discoverable=1), dict(discovery_modified_at=-1),
    dict(discovery_modified_at=True), dict(advert_interval=1), dict(advert_interval=float('inf')),
    dict(name='x'*24, latitude=0, longitude=0)])
def test_invalid_settings(kwargs):
    with pytest.raises(ValueError):
        RepeaterConfig(**kwargs)


def test_persistent_name_and_unchanged_identity(tmp_path, key_path):
    identity = create_identity(key_path)
    path = tmp_path / 'config.toml'
    for name in ('TestPeater', 'Neuer Name'):
        path.write_text(f'''name = "logical-instance"
[repeater]
name = "{name}"
discoverable = true
discovery_modified_at = 100
[[radios]]
id = "independent-radio"
host = "127.0.0.1"
''')
        cfg = load_config(path)
        assert cfg.repeater.name == name and cfg.name == 'logical-instance'
        assert load_identity(key_path).get_public_key() == identity.get_public_key()


async def test_default_no_timer_no_unsolicited_tx():
    d, radio, tx, _, events = setup()
    try:
        d.local_services.start()
        await asyncio.sleep(0)
        assert not d.local_services.tasks and not tx
        assert not any(e['event'].startswith('advert_') for e in events)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_response_is_never_forwarded():
    d, _, tx, identity, _ = setup(discoverable=True)
    pkt = PacketBuilder.create_discovery_response(1, 2, 0, identity.get_public_key())
    validate_packet(pkt)
    with pytest.raises(ValidationError, match='control_zero_hop_only'):
        validate_forward_input(pkt)
    try:
        await d._process_received_packet(pkt.write_to())
        assert not tx and not d.forward_tasks and not d.local_services.tasks
    finally:
        await d.close()


async def test_reconnect_drops_scheduled_response():
    d, _, tx, _, events = setup(discoverable=True)
    try:
        await d._process_received_packet(PacketBuilder.create_discovery_request(1, 4).write_to())
        d.radio.radio.generation += 1
        await complete(d)
        assert not tx
        assert next(e for e in events if e['event'] == 'discover_response_result')['reason'] == 'connection_changed_or_unavailable'
    finally:
        await d.close()


async def test_advert_timer_no_immediate_send_and_result(monkeypatch):
    d, radio, tx, _, events = setup(name='TestPeater', advert_interval=120)
    original_sleep = asyncio.sleep
    async def timer_sleep(delay):
        if delay == 120:
            # Stop after one interval without changing global TX timing.
            if tx:
                await asyncio.Event().wait()
            await original_sleep(0)
        else:
            await original_sleep(delay)
    monkeypatch.setattr('meshcore_repeater.local_services.asyncio.sleep', timer_sleep)
    try:
        d.local_services.start()
        assert not tx
        async with asyncio.timeout(3):
            while not any(e['event'] == 'advert_result' for e in events):
                await original_sleep(.01)
        assert len(tx) == 1 and tx[0]['path_hops'] == 0
        assert next(e for e in events if e['event'] == 'advert_result')['success']
        radio.send.assert_not_awaited()
    finally:
        await d.close()
    assert not d.local_services.tasks


async def test_shutdown_before_job_start_has_terminal_result():
    d, radio, tx, _, events = setup(discoverable=True)
    await d._process_received_packet(PacketBuilder.create_discovery_request(1, 4).write_to())
    await d.close()
    assert not tx
    results = [e for e in events if e['event'] == 'discover_response_result']
    assert len(results) == 1 and results[0]['reason'] == 'cancelled'
    radio.send.assert_not_awaited()


async def test_failed_tx_result_and_no_ack_wait():
    d, _, _, _, events = setup(discoverable=True)
    d.send_packet = AsyncMock(return_value=False)
    try:
        await d._process_received_packet(PacketBuilder.create_discovery_request(1, 4).write_to())
        await complete(d)
        assert d.send_packet.await_args.kwargs == {'wait_for_ack': False}
        result = next(e for e in events if e['event'] == 'discover_response_result')
        assert not result['success'] and result['reason'] == 'tx_failed'
    finally:
        await d.close()


async def test_rate_limit_allows_only_four_replies_and_instances_independent():
    a, _, _, _, ea = setup(discoverable=True)
    b, _, _, _, eb = setup(discoverable=True)
    a.send_local_packet = AsyncMock(return_value=True)
    b.send_local_packet = AsyncMock(return_value=True)
    try:
        for d in (a, b):
            for tag in range(5 if d is a else 1):
                await d._process_received_packet(PacketBuilder.create_discovery_request(tag, 4).write_to())
            await complete(d)
        assert a.send_local_packet.await_count == 4
        assert b.send_local_packet.await_count == 1
        assert [e['reason'] for e in ea if e['event'] == 'discover_request'][-1] == 'rate_limited'
        assert [e['reason'] for e in eb if e['event'] == 'discover_request'] == ['accepted']
    finally:
        await a.close()
        await b.close()
