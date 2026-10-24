"""Offline MQTT wire peer and modem regressions: never contact real radios/brokers."""
import asyncio
from dataclasses import replace
from datetime import datetime, timezone, timedelta
import json
import struct
import time
from unittest.mock import Mock

import pytest

from meshcore_repeater.cli import run
from meshcore_repeater.event_logging import LoggingConfig
from meshcore_repeater.config import Config, RadioConfig, load_config
from meshcore_repeater.identity import create_identity
from meshcore_repeater.mqtt import MQTTConfig, Publisher, rx_message
from meshcore_repeater.observer import record
from meshcore_repeater.noise import NoiseConfig, NoiseMonitor, NoiseReading
from meshcore_repeater.radio import Reception, RxOnlyRadio
from test_observer import Modem, rx_frame, mesh_packet

KEYS = ['777300' + c * 58 for c in ('A', 'B')]


def reception(data=b'\x15\x00\x00\xff'):
    return Reception('2026-10-23T12:34:56.123456+00:00', 'west', data, -98, -3.5)


def test_exact_message_and_full_identity():
    rx = reception()
    expected = dict(origin='West', origin_id=KEYS[0], timestamp=rx.timestamp,
                    type='PACKET', direction='rx', raw='150000FF', SNR='-3.5', RSSI='-98',
                    hash=record(rx)['dedup_key'].upper())
    assert rx_message(rx, 'West', KEYS[0], record(rx)['meshcore_id']) == expected
    publishers = [Publisher(MQTTConfig(), 'Same name', key) for key in KEYS]
    assert publishers[0].topic != publishers[1].topic
    assert publishers[0].client_id != publishers[1].client_id
    assert rx_message(rx, 'West', KEYS[1], record(rx)['meshcore_id'])['origin_id'] != expected['origin_id']


def test_queue_bounded_and_no_client_in_callback():
    factory = Mock(side_effect=AssertionError('client created in callback'))
    publisher = Publisher(MQTTConfig(queue_size=2), 'West', KEYS[0], client_factory=factory)
    for _ in range(10):
        publisher.observe(reception(), record(reception())["meshcore_id"])
    assert publisher.queue.qsize() == 2
    assert publisher.dropped == 8
    factory.assert_not_called()
    publisher.close()
    publisher.observe(reception(), record(reception())["meshcore_id"])
    assert publisher.queue.qsize() == 2


async def until(predicate, timeout=5):
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(.01)


class Broker:
    """Minimal MQTT 3.1.1 peer, checking real Paho packets and PUBACK handling."""
    def __init__(self):
        self.messages = []
        self.connections = 0
        self.reject = True
        self.writers = []
        self.tasks = set()

    async def handle(self, reader, writer):
        self.tasks.add(asyncio.current_task())
        self.writers.append(writer)
        self.connections += 1
        try:
            while True:
                header = (await reader.readexactly(1))[0]
                size, multiplier = 0, 1
                while True:
                    b = (await reader.readexactly(1))[0]
                    size += (b & 127) * multiplier
                    multiplier *= 128
                    if not b & 128:
                        break
                payload = await reader.readexactly(size)
                if header == 0x10:
                    if self.reject:
                        writer.write(b'\x20\x02\x00\x05')
                        await writer.drain()
                        return
                    writer.write(b'\x20\x02\x00\x00')
                elif header >> 4 == 3:
                    length = int.from_bytes(payload[:2], 'big')
                    topic = payload[2:2+length].decode()
                    mid = payload[2+length:4+length]
                    self.messages.append((topic, json.loads(payload[4+length:]), header))
                    writer.write(b'\x40\x02' + mid)
                elif header == 0xc0:
                    writer.write(b'\xd0\x00')
                elif header == 0xe0:
                    return
                else:
                    raise AssertionError(header)
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()
            self.tasks.discard(asyncio.current_task())


async def test_real_client_broker_failure_reconnect_qos_retain_and_expiry(caplog):
    broker = Broker()
    server = await asyncio.start_server(broker.handle, '127.0.0.1', 0)
    publisher = Publisher(MQTTConfig(host='127.0.0.1', port=server.sockets[0].getsockname()[1]), 'West', KEYS[0])
    publisher.queue.put_nowait((time.monotonic()-100, 'packets', (reception(), record(reception())['meshcore_id']), False))
    publisher.observe(reception(), record(reception())["meshcore_id"])
    publisher.start()
    try:
        await until(lambda: publisher.failures >= 1)
        broker.reject = False
        await until(lambda: publisher.published == 1)
        assert publisher.expired == 1
        for _ in range(2):
            publisher.observe(reception(), record(reception())["meshcore_id"])
        publisher.offer('status', {'stats': {'noise_floor': None}}, retain=True)
        await until(lambda: publisher.published == 4)
        assert broker.connections >= 2
        assert len(broker.messages) == 4
        assert [m[2] for m in broker.messages] == [0x32, 0x32, 0x32, 0x33]
        assert all(m[1] == rx_message(reception(), 'West', KEYS[0], record(reception())['meshcore_id']) for m in broker.messages[:3])
        for writer in broker.writers:
            writer.close()
        await until(lambda: publisher.failures >= 2)
        publisher.observe(reception(), record(reception())["meshcore_id"])
        await until(lambda: publisher.published == 5, timeout=7)
    finally:
        await asyncio.to_thread(publisher.close)
        server.close()
        await server.wait_closed()
        for writer in broker.writers:
            writer.close()
        if broker.tasks:
            await asyncio.gather(*broker.tasks)
    assert not publisher.thread.is_alive()
    assert 'reconnect_in=' in caplog.text


@pytest.mark.parametrize("level", ["INFO", "DEBUG", "WARNING", "ERROR"])
@pytest.mark.parametrize("blocked", [False, True])
async def test_observing_before_duplicate_invalid_and_routing_filters(tmp_path, monkeypatch, blocked, level, caplog):
    key = tmp_path / 'identity.key'
    create_identity(key)
    publisher = Publisher(MQTTConfig(), 'West', KEYS[0])
    monkeypatch.setattr('meshcore_repeater.cli.Publisher', lambda *args: publisher)
    monkeypatch.setattr(publisher, 'start', lambda: None)
    peer = await Modem().start()
    stop = asyncio.Event()
    lines = []
    config = Config(radios=(RadioConfig('west', '127.0.0.1', peer.port),),
                    mode='simulate', identity_path=str(key), format='jsonl', logging=LoggingConfig(level=level),
                    mqtt=MQTTConfig(enabled=True, host='unused.invalid'))
    def factory(**kwargs):
        radio = RxOnlyRadio(**kwargs)
        radio._rf_configuring = blocked
        return radio
    task = asyncio.create_task(run(config, stop, factory=factory, emit=lambda s: lines.append(json.loads(s))))
    try:
        writer = await asyncio.wait_for(peer.ready.get(), 3)
        # Invalid raw, duplicate ACK, and a configuration-blocked reception.
        packets = [b'\xff', mesh_packet(), mesh_packet()]
        for packet in packets:
            writer.write(rx_frame(packet))
        await writer.drain()
        await until(lambda: publisher.queue.qsize() == 3)
        assert [publisher.queue.get_nowait()[2][0].data for _ in packets] == packets
        assert len([e for e in lines if e['event'] == 'rx']) == (3 if level == 'DEBUG' else 0)
        assert any(e['event'] == 'routing_decision' for e in lines) == (level == 'DEBUG')
        if level != 'DEBUG':
            assert not any('payload=' in r.message or 'Duplicate packet ignored' in r.message
                           for r in caplog.records)
        if blocked:
            assert all(e['forwarding_block_reason'] == 'rf_configuration_in_progress'
                       for e in lines if e['event'] == 'rx')
    finally:
        stop.set()
        await task
        await peer.close()
    from openhop_core.hardware.protocol_constants import CMD_TX_REQUEST, CMD_CAD_REQUEST
    assert CMD_TX_REQUEST not in peer.commands and CMD_CAD_REQUEST not in peer.commands


@pytest.mark.parametrize('value', [None, 0, float('nan'), float('inf'), True, -151, 'oops'])
async def test_invalid_noise(value):
    radio = Mock(radio_id='west')
    radio.noise_reading.return_value = NoiseReading(value, datetime.now(timezone.utc).isoformat(), valid=True)
    events = []
    monitor = NoiseMonitor(NoiseConfig(), radio, 'West', KEYS[0], events.append)
    result = await monitor.sample()
    assert not result['valid'] and result['value_dbm'] is None and monitor.last_valid is None


async def test_noise_valid_stale_failure_and_retained_compatible_status():
    radio = Mock(radio_id='west')
    stamp = datetime.now(timezone.utc).isoformat()
    reading = NoiseReading(-112.4, stamp, valid=True)
    radio.noise_reading.return_value = reading
    publisher = Publisher(MQTTConfig(), 'West', KEYS[0])
    monitor = NoiseMonitor(NoiseConfig(), radio, 'West', KEYS[0], lambda e: None, publisher)
    assert (await monitor.sample())['valid']
    _, leaf, payload, retain = publisher.queue.get_nowait()
    assert leaf == 'status' and retain and payload['stats']['noise_floor'] == -112
    assert payload['timestamp'] == stamp and payload['origin_id'] == KEYS[0]
    radio.noise_reading.return_value = replace(reading, measured_at=(datetime.now(timezone.utc)-timedelta(seconds=301)).isoformat())
    assert not (await monitor.sample())['valid']
    radio.noise_reading.side_effect = RuntimeError('secret')
    result = await monitor.sample()
    assert result['reason'] == 'measurement_failed'
    assert result['last_valid']['value_dbm'] == -112.4
    assert 'secret' not in str(result)


async def test_noise_interval_and_unsupported_busy_without_modem_io(monkeypatch):
    radio = RxOnlyRadio(radio_id='west', on_receive=lambda r: None, host='unused.invalid')
    radio._receive_ready = True
    radio._sock_write = Mock(side_effect=AssertionError('No noise commands allowed'))
    monitor = NoiseMonitor(NoiseConfig(), radio, 'West', KEYS[0], lambda e: None)
    assert (await monitor.sample())['reason'] == 'unsupported_measurement_metadata'
    async with radio._tx_lock:
        assert (await monitor.sample())['reason'] == 'radio_busy'
    radio._receive_ready = False
    assert (await monitor.sample())['reason'] == 'radio_not_ready'
    radio._sock_write.assert_not_called()
    sleeps = []
    async def sleep(seconds):
        sleeps.append(seconds)
        if len(sleeps) == 3:
            raise asyncio.CancelledError()
    monkeypatch.setattr('meshcore_repeater.noise.asyncio.sleep', sleep)
    with pytest.raises(asyncio.CancelledError):
        await monitor.run()
    assert sleeps == [300, 300, 300]


@pytest.mark.parametrize('kwargs', [dict(enabled=1), dict(port=True), dict(transport='udp'),
    dict(queue_size=0), dict(max_age=float('nan')), dict(topic='meshcore/777300'),
    dict(client_id='west'), dict(topic='meshcore/+/{public_key}'), dict(enabled=True)])
def test_bad_mqtt_config(kwargs):
    with pytest.raises(ValueError):
        MQTTConfig(**kwargs)


def test_load_optional_config(tmp_path):
    path = tmp_path / 'config.toml'
    path.write_text('[[radios]]\nid="west"\nhost="unused.invalid"\n[mqtt]\nenabled=true\nhost="broker.invalid"\n[noise_floor]\nenabled=true\n')
    config = load_config(path)
    assert config.mqtt.enabled and config.noise_floor.interval == 300
    assert not Config(radios=config.radios).mqtt.enabled


async def test_broker_failure_and_noise_do_not_block_loopback_tx(tmp_path, monkeypatch, caplog):
    from test_repeater import live_rf, packet
    from openhop_core.hardware.protocol_constants import CMD_TX_REQUEST, CMD_NOISE_REQ
    key = tmp_path / 'identity.key'
    create_identity(key)
    def failing_client():
        raise ConnectionError('credential-like text must never be logged')
    publisher = Publisher(MQTTConfig(queue_size=1), 'West', KEYS[0], client_factory=failing_client)
    monkeypatch.setattr('meshcore_repeater.cli.Publisher', lambda *args: publisher)
    peer = await Modem(allow_tx=True).start()
    stop, events = asyncio.Event(), []
    config = Config(radios=(RadioConfig('west', '127.0.0.1', peer.port),),
                    mode='repeater', radio=live_rf(), identity_path=str(key), format='jsonl',
                    logging=LoggingConfig(level='DEBUG'),
                    mqtt=MQTTConfig(enabled=True, host='unused.invalid'),
                    noise_floor=NoiseConfig(enabled=True, interval=1))
    task = asyncio.create_task(run(config, stop, emit=lambda s: events.append(json.loads(s)), enable_rf_tx=True))
    try:
        writer = await asyncio.wait_for(peer.ready.get(), 3)
        raw = packet().write_to()
        for _ in range(3):
            writer.write(rx_frame(raw))
        await writer.drain()
        await until(lambda: CMD_TX_REQUEST in peer.commands)
        await until(lambda: len([e for e in events if e['event'] == 'noise_floor']) >= 2)
        assert peer.commands.count(CMD_TX_REQUEST) == 1
        assert CMD_NOISE_REQ not in peer.commands
        assert publisher.dropped == 4 and publisher.failures >= 1
        assert "credential-like text" not in caplog.text
    finally:
        stop.set()
        await task
        await peer.close()
    assert not publisher.thread.is_alive()
