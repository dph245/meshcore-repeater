"""MeshCore observer hash contract, including real archived MQTT receptions."""
from dataclasses import replace
import hashlib
import json
from pathlib import Path

import pytest
from openhop_core.protocol import Packet

from meshcore_repeater.mqtt import Publisher, MQTTConfig, rx_message
from meshcore_repeater.observer import record
from meshcore_repeater.radio import Reception
from test_mqtt_observing import Broker, until
from test_repeater import packet

FIXTURE = Path(__file__).parent / 'fixtures' / 'observer_hash_receptions.json'


def message(rx, observer='777300' + 'A' * 58):
    return rx_message(rx, 'Observer', observer, record(rx)['meshcore_id'])


def reception(raw):
    return Reception('2026-09-28T22:30:14+00:00', 'west', raw, -35, 12.0)


def test_real_archived_hashes_across_paths_and_observers():
    samples = json.loads(FIXTURE.read_text())
    assert len({s['raw'] for s in samples}) == 2
    assert len({s['origin_id'] for s in samples}) == 2
    for sample in samples:
        rx = replace(reception(bytes.fromhex(sample['raw'])), rssi=int(sample['RSSI']), snr=float(sample['SNR']))
        result = rx_message(rx, sample['origin'], sample['origin_id'], record(rx)['meshcore_id'])
        assert result == dict(sample, timestamp=rx.timestamp)
        assert result['hash'] == 'E03C23FA46EBADC9'
        assert result['hash'] != hashlib.sha256(rx.data).hexdigest()[:16].upper()


@pytest.mark.parametrize('route', [0, 1, 2, 3])
@pytest.mark.parametrize('width', [1, 2, 3])
def test_forwarded_path_route_and_reception_metadata_do_not_change_identity(route, width):
    original = reception(packet(payload=b'same encrypted payload').write_to())
    forwarded = replace(original,
        data=packet(route=route, path=b'\x42'*width*3, width=width, payload=b'same encrypted payload').write_to(),
        radio_id='east', timestamp='2026-09-28T22:30:15+00:00', rssi=-120, snr=-10)
    first = message(original)
    second = message(forwarded, '777300' + 'B'*58)
    assert first['raw'] != second['raw']
    assert first['origin_id'] != second['origin_id']
    assert first['hash'] == second['hash']
    # Firmware hashes the payload-type byte followed by payload (no route/path).
    assert first['hash'] == hashlib.sha256(b'\x05same encrypted payload').hexdigest()[:16].upper()
    changed = reception(packet(payload=b'other encrypted payload').write_to())
    assert message(changed)['hash'] != first['hash']


def test_trace_preserves_firmware_path_length_exception():
    trace = packet(payload=b'opaque trace')
    trace.header = (9 << 2) | 2
    original = message(reception(trace.write_to()))
    # Firmware hashes TRACE's uint16 path_len too, unlike other packet types.
    assert original['hash'] == hashlib.sha256(b'\x09\x00\x00opaque trace').hexdigest()[:16].upper()
    trace.path_len = 1
    trace.path = bytearray(b'\x42')
    forwarded = message(reception(trace.write_to()))
    assert forwarded['hash'] == hashlib.sha256(b'\x09\x01\x00opaque trace').hexdigest()[:16].upper()
    assert forwarded['hash'] != original['hash']


def test_hash_reused_without_reparsing_or_changing_raw(monkeypatch):
    rx = reception(packet().write_to())
    meshcore_id = record(rx)['meshcore_id']
    def forbidden(*args):
        pytest.fail('MQTT must reuse the existing hash')
    monkeypatch.setattr(Packet, 'calculate_packet_hash', forbidden)
    monkeypatch.setattr(Packet, 'read_from', forbidden)
    result = rx_message(rx, 'West', '777300'+'A'*58, meshcore_id)
    assert result['hash'] == meshcore_id[:16].upper()
    assert bytes.fromhex(result['raw']) == rx.data


@pytest.mark.parametrize('raw', [b'', b'\xff', bytes.fromhex('15426f33')])
def test_unparseable_packets_still_observed_without_fabricated_hash(raw):
    rx = reception(raw)
    assert record(rx)['meshcore_id'] is None
    result = message(rx)
    assert 'hash' not in result
    assert bytes.fromhex(result['raw']) == raw


async def test_real_examples_published_with_compatible_hash():
    import asyncio
    broker = Broker()
    broker.reject = False
    server = await asyncio.start_server(broker.handle, '127.0.0.1', 0)
    publisher = Publisher(MQTTConfig(host='127.0.0.1', port=server.sockets[0].getsockname()[1]),
                          'West', '777300'+'A'*58)
    samples = json.loads(FIXTURE.read_text())
    for sample in samples:
        rx = reception(bytes.fromhex(sample['raw']))
        publisher.observe(rx, record(rx)['meshcore_id'])
    publisher.start()
    try:
        await until(lambda: publisher.published == len(samples))
        for (topic, payload, header), sample in zip(broker.messages, samples):
            assert payload['hash'] == sample['hash']
            assert payload['raw'] == sample['raw']
            assert topic.endswith('/packets') and header == 0x32
    finally:
        await asyncio.to_thread(publisher.close)
        server.close()
        await server.wait_closed()
        for writer in broker.writers:
            writer.close()
        if broker.tasks:
            await asyncio.gather(*broker.tasks)
