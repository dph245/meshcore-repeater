"""Observer metadata uses the firmware's status schema, without hardware I/O."""
import asyncio
from importlib.metadata import version

from meshcore_repeater.mqtt import MQTTConfig, Publisher, observer_metadata
from test_mqtt_observing import Broker, until
from test_repeater import live_rf


def test_metadata_radio_units_and_observer_version():
    metadata = observer_metadata(live_rf())
    assert metadata == dict(model='meshcore-repeater', firmware_version=version('meshcore-repeater'),
                            client_version='meshcore-repeater/' + version('meshcore-repeater'),
                            radio='869.618000,62.5,8,8')
    # Expected modem firmware is not the Python observer version or measured hardware metadata.
    assert metadata['firmware_version'] != live_rf().expected_firmware
    assert 'radio' not in observer_metadata(None)


async def test_retained_status_without_noise_periodic_and_noise_enriched():
    broker = Broker()
    broker.reject = False
    server = await asyncio.start_server(broker.handle, '127.0.0.1', 0)
    publisher = Publisher(MQTTConfig(host='127.0.0.1', port=server.sockets[0].getsockname()[1]),
                          'West', 'A' * 64)
    publisher.status_metadata = observer_metadata(live_rf())
    publisher.status_interval = .15
    publisher.start()
    try:
        # No RX or NoiseMonitor is needed for retained metadata publication.
        await until(lambda: len(broker.messages) >= 2)
        for topic, status, flags in broker.messages:
            assert topic == publisher.topic + '/status' and flags == 0x33
            assert status['origin'] == 'West' and status['origin_id'] == 'A' * 64
            assert status['radio'] == '869.618000,62.5,8,8'
            assert status['status'] == 'online'
            assert status['firmware_version'] == version('meshcore-repeater')
            assert 'stats' not in status  # No invented or repeated noise measurement.
        assert broker.messages[0][1]['timestamp'] != broker.messages[1][1]['timestamp']
        noise = dict(status='online', origin='West', origin_id='A' * 64,
                     timestamp='2026-10-26T12:00:00+00:00', stats=dict(noise_floor=-112))
        publisher.offer('status', noise, retain=True)
        await until(lambda: any('stats' in m[1] for m in broker.messages))
        update = next(m for m in broker.messages if 'stats' in m[1])
        assert update[1] == dict(noise, **publisher.status_metadata)
        assert update[2] == 0x33
        assert 'radio' not in noise  # Queue payload is not mutated.
    finally:
        await asyncio.to_thread(publisher.close)
        server.close()
        await server.wait_closed()
        for writer in broker.writers:
            writer.close()
        if broker.tasks:
            await asyncio.gather(*broker.tasks)
