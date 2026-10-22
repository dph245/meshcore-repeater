"""Core-generated encrypted vectors; no secret fixtures, hardware or RF."""
import asyncio
import json
import struct
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from openhop_core.protocol import CryptoUtils, Identity, LocalIdentity, PacketBuilder
from openhop_core.protocol.packet_utils import PathUtils
from openhop_core.node.handlers.anon_request import AnonRequestHandler, AnonRateLimiter
from meshcore_repeater.local_services import RepeaterConfig
from meshcore_repeater.regions import RegionConfig, RegionsConfig
from meshcore_repeater.routing_policy import RoutingPolicyConfig
from test_repeater import setup_dispatcher, settle


def setup(*, regions=None, mode='enforce', public_info=True, owner='', discoverable=False):
    events = []
    d, radio, tx, own = setup_dispatcher(diagnostics=events,
        repeater=RepeaterConfig(name='TestPeater', public_info=public_info, owner_info=owner, discoverable=discoverable),
        regions=regions, routing_policy=RoutingPolicyConfig(mode))
    d.radio.bandwidth, d.radio.spreading_factor = 500000, 5
    sent = []
    async def capture(pkt, generation):
        sent.append(pkt)
        return True
    d.send_local_packet = capture
    return d, radio, tx, own, events, sent


def request(own, sender, kind=1, *, encoded=0, path=b'', route='direct', plain=None):
    secret = Identity(own.get_public_key()).calc_shared_secret(sender.get_private_key())
    if plain is None:
        plain = struct.pack('<I', 0x12345678) + bytes([kind, encoded]) + path
    return PacketBuilder.create_anon_req(own, sender, secret, plain, route)


def decrypt(pkt, own, sender):
    secret = Identity(own.get_public_key()).calc_shared_secret(sender.get_private_key())
    assert pkt.payload[0] == sender.get_public_key()[0]
    assert pkt.payload[1] == own.get_public_key()[0]
    return CryptoUtils.mac_then_decrypt(secret[:16], secret, bytes(pkt.payload[2:]))


async def complete(d):
    async with asyncio.timeout(3):
        if d.local_services.tasks:
            await asyncio.gather(*tuple(d.local_services.tasks))


@pytest.mark.parametrize('kind', [1, 2, 3])
@pytest.mark.parametrize('width,hops', [(1, 0), (1, 3), (1, 63), (2, 3), (2, 32), (3, 3), (3, 21)])
async def test_response_matches_upstream_reference_handler(kind, width, hops, monkeypatch):
    monkeypatch.setattr('meshcore_repeater.anonymous.time.time', lambda: 1700000000)
    cfg = RegionsConfig((RegionConfig('*', allow_flood=True), RegionConfig('#de-ni', allow_flood=True)))
    d, radio, _, own, events, sent = setup(regions=cfg, owner='Public owner')
    sender = LocalIdentity()
    encoded = PathUtils.encode_path_len(width, hops)
    pkt = request(own, sender, kind, encoded=encoded, path=b'\x11' * width * hops)
    reference = AnonRequestHandler(own, lambda text: None, SimpleNamespace(set_send_packet_callback=lambda cb: None),
        AnonRateLimiter(), region_names_fn=lambda: '*,de-ni', owner_info_fn=lambda: ('TestPeater', 'Public owner'),
        features_fn=lambda: 0, clock_fn=lambda: 1700000000)
    expected = []
    reference.set_send_packet_callback(lambda reply, delay: expected.append((reply, delay)))
    try:
        assert (await reference(pkt)).authenticated
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await complete(d)
        assert len(sent) == 1 and sent[0].write_to() == expected[0][0].write_to()
        assert expected[0][1] == 300
        clear = decrypt(sent[0], own, sender)
        assert clear[:8] == bytes.fromhex('78563412') + struct.pack('<I', 1700000000)
        assert sent[0].get_route_type() == 2 and sent[0].path_len == encoded
        assert bytes(sent[0].path) == b'\x11' * width * hops
        assert next(e for e in events if e['event'] == 'anon_response_scheduled')['planned_delay_ms'] == 300
        assert next(e for e in events if e['event'] == 'anon_request')['local']
        assert not any(e['event'] == 'routing_policy' for e in events)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


@pytest.mark.parametrize('owner', ['', 'Öffentlich\nKontakt', 'ä'*59+'x', 'x'*119])
async def test_owner_utf8_and_maximum(owner):
    d, _, _, own, _, sent = setup(owner=owner)
    sender = LocalIdentity()
    try:
        await d._process_received_packet(request(own, sender, 2).write_to(), -70, 5)
        await complete(d)
        text = ('TestPeater\n'+owner).encode()
        assert decrypt(sent[0], own, sender)[8:8+len(text)] == text
        assert len(sent[0].payload) <= 184
    finally:
        await d.close()


@pytest.mark.parametrize('kwargs', [dict(owner_info='x'*120), dict(owner_info='ä'*60), dict(owner_info='a\x00b'),
    dict(owner_info=1), dict(public_info='true'), dict(public_info=1)])
def test_invalid_public_config(kwargs):
    with pytest.raises(ValueError):
        RepeaterConfig(**kwargs)


@pytest.mark.parametrize('mode,expected', [('enforce','*,yes'), ('disabled','*'), ('observe','*')])
def test_regions_reflect_active_permissions(mode, expected):
    cfg = RegionsConfig((RegionConfig('*', allow_flood=True), RegionConfig('#yes', allow_flood=True), RegionConfig('no')))
    d, *_ = setup(regions=cfg, mode=mode)
    assert d.local_services.anonymous.region_names() == expected


def test_empty_regions_and_no_config():
    d, *_ = setup(regions=RegionsConfig())
    assert d.local_services.anonymous.region_names() == ''
    d, *_ = setup()
    assert d.local_services.anonymous.region_names() == '*'


def test_region_export_preserves_complete_names_and_reference_capacity():
    cfg = RegionsConfig(tuple(RegionConfig(str(i)*30, allow_flood=True) for i in range(8)))
    d, *_ = setup(regions=cfg)
    names = d.local_services.anonymous.region_names().split(',')
    assert names == [str(i)*30 for i in range(5)]
    assert len(','.join(names).encode()) == 154


@pytest.mark.parametrize('fault,reason', [('wrong_hash','not_for_us'), ('mac','not_authenticated_for_us'),
    ('cipher_cut','invalid_cipher_length'), ('flood','direct_route_required'),
    ('bad_path','invalid_reply_path'), ('short_path','truncated_reply_path'), ('login','unsupported_request'),
    ('unknown','unsupported_request')])
async def test_invalid_or_foreign_never_answers(fault, reason):
    d, radio, _, own, events, sent = setup()
    sender = LocalIdentity()
    pkt = request(own, sender)
    if fault == 'wrong_hash':
        pkt.payload[0] ^= 1
    elif fault == 'mac':
        pkt.payload[-1] ^= 1
    elif fault == 'cipher_cut':
        pkt.payload = pkt.payload[:-1]; pkt.payload_len -= 1
    elif fault == 'flood':
        pkt = request(own, sender, route='flood')
    elif fault == 'bad_path':
        pkt = request(own, sender, encoded=0xc0)
    elif fault == 'short_path':
        pkt = request(own, sender, encoded=63)
    elif fault == 'login':
        pkt = request(own, sender, plain=b'\x01'*4 + b'NEVER-LOG-THIS')
    elif fault == 'unknown':
        pkt = request(own, sender, kind=4)
    try:
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert not sent
        event = next(e for e in events if e['event'] == 'anon_request')
        assert event['reason'] == reason
        assert 'NEVER-LOG-THIS' not in json.dumps(events)
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_real_one_byte_key_collision_does_not_claim_ownership():
    d, _, _, own, events, sent = setup()
    other = LocalIdentity()
    while other.get_public_key()[0] != own.get_public_key()[0]:
        other = LocalIdentity()
    sender = LocalIdentity()
    pkt = request(other, sender)
    try:
        await d._process_received_packet(pkt.write_to(), -70, 5)
        assert not sent
        event = next(e for e in events if e['event'] == 'anon_request')
        assert not event['local'] and event['reason'] == 'not_authenticated_for_us'
    finally:
        await d.close()


@pytest.mark.parametrize('width', [1, 2, 3])
async def test_explicit_zero_hop_width_preserved(width):
    d, _, _, own, _, sent = setup()
    sender = LocalIdentity()
    try:
        await d._process_received_packet(request(own, sender, encoded=PathUtils.encode_path_len(width,0)).write_to(), -70, 5)
        await complete(d)
        assert sent[0].get_path_hash_count() == 0 and sent[0].get_path_hash_size() == width
    finally:
        await d.close()


async def test_disabled_and_limit_isolated_from_discover_and_other_instance():
    a, _, _, own, ea, sa = setup(public_info=False, discoverable=True)
    b, _, _, ownb, eb, sb = setup()
    sender = LocalIdentity()
    before = own.get_public_key()
    try:
        await a._process_received_packet(request(own, sender).write_to(), -70, 5)
        assert not sa and next(e for e in ea if e['event']=='anon_request')['reason']=='public_info_disabled'
        for _ in range(5):
            await b._process_received_packet(request(ownb, sender).write_to(), -70, 5)
        await complete(b)
        assert len(sb) == 4
        assert [e['reason'] for e in eb if e['event']=='anon_request'][-1] == 'rate_limited'
        assert b.local_services.request_count == 0
        assert own.get_public_key() == before
    finally:
        await a.close(); await b.close()


async def test_existing_tx_budget_simulation_and_status_disabled():
    events = []
    d, radio, tx, own = setup_dispatcher(diagnostics=events, repeater=RepeaterConfig(public_info=True))
    d.radio.spreading_factor, d.radio.bandwidth = 5, 500000
    sender = LocalIdentity()
    try:
        await d._process_received_packet(request(own,sender,3).write_to(), -70, 5)
        await complete(d)
        assert len(tx)==1 and tx[0]['packet_type']==1
        assert any(e['event']=='anon_response_result' and e['success'] for e in events)
        assert not d.forward_tasks
        d.set_client_repeat_enabled(False)
        assert d.local_services.anonymous.feature_flags()==0x80
        await d._process_received_packet(request(own,sender,3).write_to(), -70, 5)
        await complete(d)
        assert len(tx)==1
        radio.send.assert_not_awaited()
    finally:
        await d.close()


async def test_foreign_transit_still_forwards_without_local_answer():
    d, radio, tx, own = setup_dispatcher(repeater=RepeaterConfig(public_info=True))
    d._client_repeat_delay_ms=lambda pkt: 0
    d.radio.spreading_factor,d.radio.bandwidth=5,500000
    pkt=request(LocalIdentity(), LocalIdentity())
    pkt.set_path(own.get_public_key()[:1])
    try:
        await d._process_received_packet(pkt.write_to(), -70, 5)
        await settle(d)
        assert len(tx)==1 and tx[0]['packet_type']==7
        assert not d.local_services.tasks
        radio.send.assert_not_awaited()
    finally:
        await d.close()


def test_padding_cannot_distinguish_omitted_descriptor_from_explicit_zero():
    own,sender=LocalIdentity(),LocalIdentity()
    base=bytes.fromhex('7856341201')
    assert request(own,sender,plain=base).write_to()==request(own,sender,plain=base+b'\x00').write_to()


async def test_region_response_over_reference_datagram_limit_is_not_sent():
    entries = tuple(RegionConfig(chr(97+i)*30, allow_flood=True) for i in range(5))
    entries += (RegionConfig('z'*10, allow_flood=True),)
    d, _, _, own, events, sent = setup(regions=RegionsConfig(entries))
    try:
        await d._process_received_packet(request(own,LocalIdentity()).write_to(), -70, 5)
        assert not sent
        assert next(e for e in events if e['event']=='anon_request')['reason']=='response_size_limit'
    finally:
        await d.close()


@pytest.mark.parametrize('action', ['reconnect', 'close', 'observe'])
async def test_local_tx_gates(action):
    d, _, _, own, events, sent = setup()
    try:
        if action=='observe':
            d.radio.mode='observe'
        await d._process_received_packet(request(own,LocalIdentity()).write_to(), -70, 5)
        if action=='reconnect':
            d.radio.radio.generation+=1
        elif action=='close':
            await d.close()
        await complete(d)
        assert not sent
        if action!='observe':
            result=next(e for e in events if e['event']=='anon_response_result')
            assert not result['success']
    finally:
        await d.close()


def test_owner_configuration_persists_and_old_config_is_disabled(tmp_path):
    from meshcore_repeater.config import load_config
    path=tmp_path/'test.toml'
    base='[[radios]]\nid="lab"\nhost="127.0.0.1"\n'
    path.write_text(base)
    assert not load_config(path).repeater.public_info
    path.write_text(base+'[repeater]\npublic_info=true\nowner_info="Public owner"\n')
    assert load_config(path).repeater.owner_info=='Public owner'


async def test_anon_limiter_does_not_limit_discover():
    d, _, _, own, events, sent = setup(discoverable=True)
    d.local_services.discovery_delay_ms=lambda packet:0
    try:
        for _ in range(5):
            await d._process_received_packet(request(own,LocalIdentity()).write_to(), -70, 5)
        await complete(d)
        assert len(sent)==4
        await d._process_received_packet(PacketBuilder.create_discovery_request(1,4).write_to(), -70, 5)
        await complete(d)
        assert len(sent)==5 and sent[-1].get_payload_type()==11
    finally:
        await d.close()
