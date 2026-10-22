"""Pure instance policy plus real Core forwarding integration; no hardware."""
import asyncio
import json
from dataclasses import replace

import pytest
from openhop_core.protocol import PacketBuilder, LocalIdentity
from meshcore_repeater.config import load_config, RadioConfig
from meshcore_repeater.routing_policy import RoutingPolicy, RoutingPolicyConfig, PolicyInput, ScopeInfo
from meshcore_repeater.cli import run
from meshcore_repeater.identity import create_identity
from test_repeater import packet, setup_dispatcher, settle, config, key_path
from test_observer import Modem, rx_frame


@pytest.mark.parametrize('limit', [0, 1, 8, 21, 63, 64])
@pytest.mark.parametrize('route', [0, 1])
@pytest.mark.parametrize('width', [1, 2, 3])
def test_received_hop_boundary(limit, route, width):
    policy = RoutingPolicy(RoutingPolicyConfig('enforce', limit, 64, 64))
    # Policy counts hops, never encoded path bytes; technical capacity is separate.
    for hops, expected in ((max(0, limit - 1), limit > 0), (limit, False), (limit + 1, False)):
        if hops < 64:
            pkt = packet(route, path=b'\x11' * hops * width, width=width)
            result = policy.evaluate(PolicyInput(route, 5, pkt.get_path_hash_count()))
        else:
            # Abstract policy boundary only: Core correctly rejects encoding >=64.
            result = policy.evaluate(PolicyInput(route, 5, hops))
        assert result.allowed is expected
        assert result.reason == ('flood_limits_allow' if expected else 'flood_max_reached')


@pytest.mark.parametrize('limits,route,ptype,hops,exceeded', [
    ((8, 5, 3), 1, 4, 8, ('flood_max', 'flood_max_unscoped', 'flood_max_advert')),
    ((8, 5, 3), 1, 4, 5, ('flood_max_unscoped', 'flood_max_advert')),
    ((8, 5, 3), 0, 4, 5, ('flood_max_advert',)),
    ((8, 5, 3), 0, 5, 5, ()),
    ((8, 5, 3), 1, 5, 5, ('flood_max_unscoped',)),
    ((8, 5, 3), 1, 4, 2, ()),
    ((0, 0, 0), 1, 4, 0, ('flood_max', 'flood_max_unscoped', 'flood_max_advert')),
])
def test_all_applicable_limits(limits, route, ptype, hops, exceeded):
    result = RoutingPolicy(RoutingPolicyConfig('enforce', *limits)).evaluate(PolicyInput(route, ptype, hops))
    assert result.exceeded_limits == exceeded
    assert result.allowed == (not exceeded)


@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('ptype', [4, 5, 9])
def test_direct_and_trace_not_limited(route, ptype):
    result = RoutingPolicy(RoutingPolicyConfig('enforce', 0, 0, 0)).evaluate(PolicyInput(route, ptype, 21))
    assert result.allowed and result.reason == 'not_flood' and not result.applicable_limits


def test_unknown_region_is_not_unscoped():
    policy = RoutingPolicy(RoutingPolicyConfig('enforce', 64, 0, 8))
    result = policy.evaluate(PolicyInput(0, 5, 10, (0, 0)))
    assert result.allowed and result.scope.transport_kind == 'transport'
    assert result.scope.region_status == 'unknown'
    # Extension seam: still not a region authorization in Sprint 3a.
    unknown = RoutingPolicy(policy.config, scope_resolver=lambda pkt: ScopeInfo())
    result = unknown.evaluate(PolicyInput(0, 5, 10))
    assert result.allowed and result.scope.transport_kind == 'unknown'
    assert 'flood_max_unscoped' not in result.applicable_limits
    assert not policy.evaluate(PolicyInput(1, 5, 0)).allowed


@pytest.mark.parametrize('mode', ['disabled', 'observe', 'enforce'])
async def test_mode_and_no_scheduling_on_deny(mode):
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events,
        routing_policy=RoutingPolicyConfig(mode, 1, 64, 64))
    # Speed up simulation only; never change the original scheduling method.
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    initial_budget = d._tx_budget_ms
    try:
        await d._process_received_packet(packet(path=b'\x11').write_to(), -70, 5)
        await settle(d)
        policies = [e for e in events if e['event'] == 'routing_policy']
        if mode == 'disabled':
            assert not policies and len(tx) == 1
        else:
            assert len(policies) == 1 and policies[0]['policy_decision'] == 'deny'
            assert policies[0]['exceeded_limits'] == ['flood_max']
            assert policies[0]['policy_enforced'] == (mode == 'enforce')
        if mode == 'enforce':
            assert not tx and not d.forward_tasks
            assert d._tx_budget_ms == initial_budget
            assert not any(e['event'].startswith('tx_') for e in events)
            decision = next(e for e in events if e['event'] == 'routing_decision')
            assert decision['decision'] == 'policy_blocked' and decision['reason'] == 'flood_max_reached'
        else:
            assert len(tx) == 1
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize('route', [0, 1])
@pytest.mark.parametrize('hops,allowed', [(7, True), (8, False), (9, False)])
async def test_signed_advert_limit(route, hops, allowed):
    events = []
    d, _, tx, _ = setup_dispatcher(diagnostics=events, routing_policy=RoutingPolicyConfig('enforce'))
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    pkt = PacketBuilder.create_advert(LocalIdentity(), 'test')
    pkt.header = (4 << 2) | route
    pkt.path = bytearray(b'\x11' * hops)
    pkt.path_len = hops
    if route == 0:
        pkt.transport_codes = [0x1234, 0x5678]
    try:
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert len(tx) == int(allowed)
        policy = next(e for e in events if e['event'] == 'routing_policy')
        assert policy['policy_decision'] == ('allow' if allowed else 'deny')
        if allowed:
            assert tx[0]['path_hops'] == hops + 1
        else:
            assert policy['policy_reason'] == 'flood_max_advert_reached'
    finally:
        await d.close()


@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('ptype', [5, 9])
async def test_direct_trace_really_forward_with_zero_flood_limits(route, ptype):
    d, _, tx, own = setup_dispatcher(routing_policy=RoutingPolicyConfig('enforce', 0, 0, 0))
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    if ptype == 9:
        pkt = packet(route, payload=b'\x01' * 8 + b'\x00' + own.get_public_key()[:1])
    else:
        pkt = packet(route, path=own.get_public_key()[:1])
    pkt.header = (ptype << 2) | route
    if route == 3:
        pkt.transport_codes = [0x1234, 0x5678]
    try:
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert len(tx) == 1
    finally:
        await d.close()


async def test_instances_are_independent():
    a, _, ta, _ = setup_dispatcher(routing_policy=RoutingPolicyConfig('enforce', 0, 0, 0))
    b, _, tb, _ = setup_dispatcher(routing_policy=RoutingPolicyConfig('observe', 0, 0, 0))
    b.radio.bandwidth, b.radio.spreading_factor = 500000, 5
    try:
        assert a.routing_policy is not b.routing_policy
        for d in (a, b):
            await d._process_received_packet(packet().write_to(), -70, 5)
            await settle(d)
        assert not ta and len(tb) == 1
    finally:
        await a.close()
        await b.close()


@pytest.mark.parametrize('field,value', [('mode', 'bad'), ('flood_max', -1), ('flood_max', 65),
    ('flood_max', True), ('flood_max_unscoped', 1.0), ('flood_max_advert', '8')])
def test_invalid_config(field, value):
    with pytest.raises(ValueError, match=field):
        RoutingPolicyConfig(**{field: value})


def test_old_and_new_toml(tmp_path):
    path = tmp_path / 'test.toml'
    old = '[[radios]]\nid="lab"\nhost="127.0.0.1"\n'
    path.write_text(old)
    assert load_config(path).routing_policy == RoutingPolicyConfig()
    path.write_text(old + '[routing_policy]\nmode="enforce"\nflood_max=12\nflood_max_unscoped=6\nflood_max_advert=3\n')
    assert load_config(path).routing_policy == RoutingPolicyConfig('enforce', 12, 6, 3)
    path.write_text(old + '[routing_policy]\nunknown=true\n')
    with pytest.raises(ValueError):
        load_config(path)


async def test_enforced_drop_preserves_rx_log_over_loopback(key_path):
    create_identity(key_path)
    peer = await Modem().start()
    cfg = replace(config(mode='simulate', identity_path=str(key_path), format='jsonl',
                         routing_policy=RoutingPolicyConfig('enforce', 0, 0, 0)),
                  radios=(RadioConfig('lab', '127.0.0.1', peer.port),))
    stop, lines = asyncio.Event(), []
    task = asyncio.create_task(run(cfg, stop, emit=lines.append))
    try:
        writer = await asyncio.wait_for(peer.ready.get(), 3)
        writer.write(rx_frame(packet().write_to()))
        await writer.drain()
        async with asyncio.timeout(3):
            while not any(json.loads(line)['event'] == 'routing_decision' for line in lines):
                await asyncio.sleep(.01)
        records = [json.loads(line) for line in lines]
        rx = next(e for e in records if e['event'] == 'rx')
        verdict = next(e for e in records if e['event'] == 'routing_decision')
        assert verdict['rx_id'] == rx['rx_id'] and verdict['decision'] == 'policy_blocked'
        assert not any(e['event'].startswith('tx_') for e in records)
    finally:
        stop.set()
        await asyncio.wait_for(task, 4)
        await peer.close()


@pytest.mark.parametrize('width,max_hops', [(1, 63), (2, 32), (3, 21)])
async def test_policy_allow_does_not_bypass_technical_path_capacity(width, max_hops):
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events,
        routing_policy=RoutingPolicyConfig('enforce', 64, 64, 64))
    try:
        await d._process_received_packet(packet(path=b'\x11' * width * max_hops, width=width).write_to(), -70, 5)
        await settle(d)
        assert not tx and not d.forward_tasks
        assert next(e for e in events if e['event'] == 'routing_policy')['policy_decision'] == 'allow'
        assert next(e for e in events if e['event'] == 'routing_decision')['decision'] in ('hop_limit', 'path_limit')
        radio.send.assert_not_awaited()
    finally:
        await d.close()


def test_disabled_does_not_resolve_scopes():
    def resolver(context):
        raise AssertionError('Disabled policy must not resolve scopes')
    policy = RoutingPolicy(RoutingPolicyConfig(), scope_resolver=resolver)
    assert policy.evaluate(PolicyInput(1, 4, 63)).reason == 'policy_disabled'


async def test_scope_extension_receives_packet_snapshot_without_logging_payload():
    events, contexts = [], []
    cfg = RoutingPolicyConfig('enforce', 0, 64, 64)
    d, _, tx, _ = setup_dispatcher(diagnostics=events, routing_policy=cfg)
    def resolver(context):
        contexts.append(context)
        return ScopeInfo(transport_kind='transport')
    d.routing_policy = RoutingPolicy(cfg, scope_resolver=resolver)
    pkt = packet(0)
    pkt.transport_codes = [0x1234, 0x5678]
    raw = pkt.write_to()
    try:
        await d._process_received_packet(raw, -70, 5)
        await settle(d)
        assert len(contexts) == 1 and contexts[0].packet_bytes == raw
        assert contexts[0].transport_codes == (0x1234, 0x5678)
        assert contexts[0].ingress_radio_id == 'lab' and contexts[0].rx_id
        assert not tx
        assert all('packet_bytes' not in e and 'payload' not in e for e in events)
        assert 'opaque-message' not in json.dumps(events)
    finally:
        await d.close()
