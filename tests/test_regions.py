"""Core/firmware capture vectors, instance ACLs and offline forwarding integration."""
import asyncio
from dataclasses import replace
import json

import pytest
from openhop_core.protocol import Packet, PacketBuilder, LocalIdentity
from openhop_core.protocol.transport_keys import get_auto_key_for, calc_transport_code, scope_packet
from openhop_core.protocol.packet_utils import PathUtils
from meshcore_repeater.regions import RegionConfig, RegionsConfig, RegionResolver
from meshcore_repeater.routing_policy import RoutingPolicy, RoutingPolicyConfig, PolicyInput
from meshcore_repeater.config import load_config, RadioConfig
from meshcore_repeater.cli import run
from meshcore_repeater.identity import create_identity
from test_repeater import packet, setup_dispatcher, settle, config, key_path
from test_observer import Modem, rx_frame

# Unmodified public test captures from pinned Core tests/test_transport_compat.py:
# first is firmware companion #nl-li; second is the documented negative Python capture.
VECTORS = [
    ('14E5FB0000000355C90FB10B0890DC0119C39C7FC89B345B37F83EE17CC071D793832C0E65F2AF8B67', 0xFBE5),
    ('140947000000033324E474620D31BFBB3909337DCA3AB51D560F9538D47C846788E7964BFA9305986E', 0x4709),
]


def context(pkt):
    return PolicyInput(pkt.get_route_type(), pkt.get_payload_type(), pkt.get_path_hash_count(),
                       tuple(pkt.transport_codes), packet_bytes=pkt.write_to())


def regions(*entries):
    return RegionsConfig(tuple(entries))


def resolver(*entries):
    return RegionResolver(regions(*entries))


def scoped(name='de-ni', **kwargs):
    pkt = packet(**kwargs)
    scope_packet(pkt, get_auto_key_for(name))
    return pkt


@pytest.mark.parametrize('raw,code', VECTORS)
@pytest.mark.parametrize('width', [1, 2, 3])
def test_firmware_vectors_and_path_invariance(raw, code, width):
    pkt = Packet()
    pkt.read_from(bytes.fromhex(raw))
    resolve = resolver(RegionConfig('nl-li', allow_flood=True))
    expected = code if code == 0xFBE5 else 0x7A65
    assert calc_transport_code(get_auto_key_for('nl-li'), pkt) == expected
    if code != expected:
        assert resolve(context(pkt)).reason == 'region_unknown'
        pkt.transport_codes[0] = expected  # independently documented reference correction
    assert get_auto_key_for('nl-li') == get_auto_key_for('#nl-li')
    original_id = pkt.calculate_packet_hash()
    for hops in (0, 1, 5):
        pkt.path_len = PathUtils.encode_path_len(width, hops)
        pkt.path = bytearray(b'\x11' * width * hops)
        result = resolve(context(pkt))
        assert result.allowed and result.region_name == 'nl-li'
        assert pkt.calculate_packet_hash() == original_id
        assert calc_transport_code(get_auto_key_for('nl-li'), pkt) == expected
    pkt.payload[-1] ^= 1
    assert resolve(context(pkt)).reason == 'region_unknown'


@pytest.mark.parametrize('route', [0, 1])
@pytest.mark.parametrize('allowed', [False, True])
def test_wildcard_and_zero_transport(route, allowed):
    pkt = packet(route=route)
    result = resolver(RegionConfig('*', allow_flood=allowed))(context(pkt))
    assert result.allowed is allowed and result.region_name == '*'
    assert result.reason == ('wildcard_allowed' if allowed else 'wildcard_denied')
    assert result.transport_kind == ('unscoped' if route == 1 else 'transport')
    policy = RoutingPolicy(RoutingPolicyConfig('enforce', 64, 0, 8),
                           scope_resolver=resolver(RegionConfig('*', allow_flood=True)))
    assert policy.evaluate(context(pkt)).allowed is (route == 0)


def test_defaults_hierarchy_and_instance_isolation():
    entries = (RegionConfig('de-ni', allow_flood=True), RegionConfig('de-ni-wf', parent='de-ni'))
    first = RegionResolver(RegionsConfig(entries, home='de-ni', default='de-ni-wf'))
    second = resolver(RegionConfig('de-ni'), RegionConfig('de-ni-wf', allow_flood=True))
    assert first(context(scoped())).allowed
    assert not second(context(scoped())).allowed
    assert first(context(scoped('de-ni-wf'))).reason == 'region_denied'
    assert second(context(scoped('de-ni-wf'))).allowed
    assert first(context(scoped('elsewhere'))).reason == 'region_unknown'
    assert first(context(packet())).reason == 'wildcard_denied'
    assert first.home_id != first.default_id
    assert first.region_map is not second.region_map
    assert [e.parent for e in first.region_map.regions] == [0, first.home_id]


@pytest.mark.parametrize('values', [
    {'name': ''}, {'name': '$secret'}, {'name': 'two words'}, {'name': '#'},
    {'name': 'ä'}, {'name': 'x' * 31}, {'name': 'a/b'}, {'name': '*', 'parent': 'a'},
    {'name': 'a', 'allow_flood': 1}, {'name': 'a', 'key_type': 'private'},
])
def test_invalid_entry(values):
    with pytest.raises(ValueError):
        RegionConfig(**values)


@pytest.mark.parametrize('entries', [
    (RegionConfig('a'), RegionConfig('#a')),
    (RegionConfig('a', parent='missing'),),
    (RegionConfig('a', parent='a'),),
    (RegionConfig('a', parent='b'), RegionConfig('b', parent='a')),
    tuple(RegionConfig(f'r{i}') for i in range(33)),
])
def test_invalid_registry(entries):
    with pytest.raises(ValueError):
        RegionsConfig(entries)


@pytest.mark.parametrize('field', ['home', 'default'])
def test_unknown_home_default(field):
    with pytest.raises(ValueError):
        RegionsConfig(**{field: 'missing'})


@pytest.mark.parametrize('raw', [b'', b'\x14', b'\x14\x01\x00', b'\xd4\x00\x00\x00\x00\x00', b'\x14' * 260])
def test_malformed_transport(raw):
    result = resolver()(PolicyInput(0, 5, 0, (0, 0), packet_bytes=raw))
    assert result.reason == 'scope_unsupported' and not result.allowed


def test_unknown_reserved_code_and_metadata_mismatch():
    pkt = scoped()
    pkt.transport_codes[0] = 0xffff
    assert resolver(RegionConfig('de-ni', allow_flood=True))(context(pkt)).reason == 'region_unknown'
    assert resolver()(replace(context(pkt), transport_codes=(1, 0))).reason == 'scope_unsupported'


@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('ptype', [4, 5, 9])
def test_direct_trace_not_applicable(route, ptype):
    policy = RoutingPolicy(RoutingPolicyConfig('enforce', 0, 0, 0), scope_resolver=resolver())
    result = policy.evaluate(PolicyInput(route, ptype, 21))
    assert result.allowed and result.scope.region_status == 'not_applicable'


@pytest.mark.parametrize('allow', [False, True])
def test_advert_cumulative_limits(allow):
    pkt = PacketBuilder.create_advert(LocalIdentity(), 'test')
    scope_packet(pkt, get_auto_key_for('de-ni'))
    policy = RoutingPolicy(RoutingPolicyConfig('enforce', 0, 0, 0),
                          scope_resolver=resolver(RegionConfig('de-ni', allow_flood=allow)))
    result = policy.evaluate(context(pkt))
    assert not result.allowed
    assert result.exceeded_limits == ('flood_max', 'flood_max_advert')
    assert result.scope.allowed is allow


@pytest.mark.parametrize('mode', ['disabled', 'observe', 'enforce'])
async def test_modes_and_no_tx_planning_on_denial(mode):
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events, regions=regions(RegionConfig('de-ni')),
                                      routing_policy=RoutingPolicyConfig(mode))
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    initial_budget = d._tx_budget_ms
    try:
        await d._process_received_packet(scoped().write_to(), -70, 5)
        await settle(d)
        policies = [e for e in events if e['event'] == 'routing_policy']
        if mode == 'disabled':
            assert not policies
        else:
            assert len(policies) == 1 and policies[0]['scope_reason'] == 'region_denied'
            assert policies[0]['policy_enforced'] is (mode == 'enforce')
            assert policies[0]['repeater_id'] == 'meshcore-repeater'
        assert bool(tx) is (mode != 'enforce')
        if mode == 'enforce':
            assert d._tx_budget_ms == initial_budget
            assert not d.forward_tasks
            assert not any(e['event'] in ('tx_scheduled', 'tx_started', 'tx_simulated') for e in events)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_denied_copy_does_not_poison_dedup_and_path_copies_stay_denied():
    events = []
    d, radio, tx, _ = setup_dispatcher(diagnostics=events,
        regions=regions(RegionConfig('de-ni', allow_flood=True)),
        routing_policy=RoutingPolicyConfig('enforce'))
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    try:
        for name, path in [('other', b''), ('other', b'\x11'), ('de-ni', b''), ('de-ni', b'\x22')]:
            await d._process_received_packet(scoped(name, path=path).write_to(), -70, 5)
            await settle(d)
        decisions = [e for e in events if e['event'] == 'routing_decision']
        assert [e['decision'] for e in decisions] == ['policy_blocked', 'policy_blocked', 'forwarded', 'duplicate']
        assert len({e['meshcore_id'] for e in decisions}) == 1
        assert len(tx) == 1 and tx[0]['rx_id'] == decisions[2]['rx_id']
        assert decisions[-1]['scope_reason'] == 'region_allowed'
        radio.send.assert_not_awaited()
    finally:
        await d.close()


def test_toml_and_backcompat(tmp_path):
    path = tmp_path / 'test.toml'
    base = '[[radios]]\nid="lab"\nhost="127.0.0.1"\n'
    path.write_text(base)
    assert load_config(path).regions is None
    path.write_text(base + '''
[regions]
home = "de-ni"
default = "de-ni-wf"
[[regions.entries]]
name = "*"
allow_flood = true
[[regions.entries]]
name = "de-ni"
allow_flood = true
[[regions.entries]]
name = "de-ni-wf"
parent = "de-ni"
[[regions.entries]]
name = "bsmesh"
allow_flood = true
''')
    cfg = load_config(path)
    assert cfg.regions.entries[2].allow_flood is False
    assert cfg.routing_policy.mode == 'disabled'
    for bad in ('[regions]\nkeys="secret"', '[regions]\nentries="bad"', '[[regions.entries]]\nkey_type="private"'):
        path.write_text(base + bad)
        with pytest.raises(ValueError):
            load_config(path)


async def test_rx_logging_preserved_for_region_denial(key_path):
    create_identity(key_path)
    peer = await Modem().start()
    cfg = replace(config(mode='simulate', identity_path=str(key_path), format='jsonl',
                         regions=RegionsConfig(), routing_policy=RoutingPolicyConfig('enforce')),
                  radios=(RadioConfig('lab', '127.0.0.1', peer.port),))
    stop, lines = asyncio.Event(), []
    task = asyncio.create_task(run(cfg, stop, emit=lines.append))
    try:
        writer = await asyncio.wait_for(peer.ready.get(), 3)
        writer.write(rx_frame(scoped().write_to()))
        await writer.drain()
        async with asyncio.timeout(3):
            while not any(json.loads(line)['event'] == 'routing_decision' for line in lines):
                await asyncio.sleep(.01)
        records = [json.loads(line) for line in lines]
        rx = next(e for e in records if e['event'] == 'rx')
        decision = next(e for e in records if e['event'] == 'routing_decision')
        assert rx['rx_id'] == decision['rx_id']
        assert decision['reason'] == 'region_unknown'
        assert not any(e['event'].startswith('tx_') for e in records)
    finally:
        stop.set()
        await asyncio.wait_for(task, 4)
        await peer.close()


@pytest.mark.parametrize('flags', [(True, True), (False, True), (False, False)])
def test_real_16bit_collision_is_denied_independent_of_order(flags):
    pkt = Packet()
    pkt.read_from(bytes.fromhex(VECTORS[0][0]))
    pkt.transport_codes[0] = 38270
    names = ('region-81', 'region-261')
    for name in names:
        assert calc_transport_code(get_auto_key_for(name), pkt) == 38270
    entries = tuple(RegionConfig(n, allow_flood=a) for n, a in zip(names, flags))
    first = resolver(*entries)(context(pkt))
    second = resolver(*reversed(entries))(context(pkt))
    assert first == second and first.reason == 'region_ambiguous'
    assert not first.allowed and first.region_id is None
    assert first.matched_regions == tuple(sorted(names))


def test_second_transport_code_preserved_but_not_used_for_matching():
    pkt = scoped()
    pkt.transport_codes[1] = 12345
    assert resolver(RegionConfig('de-ni', allow_flood=True))(context(pkt)).allowed


@pytest.mark.parametrize('route', [2, 3])
@pytest.mark.parametrize('ptype', [5, 9])
async def test_direct_trace_forward_with_all_flood_scopes_denied(route, ptype):
    events = []
    d, radio, tx, own = setup_dispatcher(diagnostics=events, regions=RegionsConfig(),
        routing_policy=RoutingPolicyConfig('enforce', 0, 0, 0))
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
        assert next(e for e in events if e['event'] == 'routing_policy')['scope_region_status'] == 'not_applicable'
        radio.send.assert_not_awaited()
    finally:
        await d.close()
