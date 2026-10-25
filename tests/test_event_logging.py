import json
import logging
from types import SimpleNamespace

import pytest
from meshcore_repeater.config import load_config
from meshcore_repeater.event_logging import EventLogger, LoggingConfig, WarningLimiter
from meshcore_repeater.observer import record, format_record
from meshcore_repeater.radio import Reception
from test_direct_regression import raw_packet, ACK


def test_volume_and_aggregates():
    lines = []
    output = EventLogger(LoggingConfig(), 'jsonl', lines.append)
    rx = record(Reception('2026-10-24', 'synthetic', raw_packet(3, 1, b'\x22', ACK), -70, 5))
    before = 0
    for _ in range(10000):
        events = [rx, dict(rx, event='routing_decision', decision='forwarded'),
                  dict(rx, event='tx_result', success=True, ack_kind='normal', airtime_ms=10)]
        for event in events:
            before += len((format_record(event, 'jsonl') + '\n').encode())
            output(event)
    assert not lines
    output.statistics()
    after = len((lines[0] + '\n').encode())
    assert after < before / 1000
    stats = json.loads(lines[0])['counters']
    assert stats['rx'] == stats['tx_success'] == stats['ack_normal'] == 10000
    assert stats['airtime_ms'] == 100000
    print(f'Log volume: before={before} after={after} bytes / 10000 packets')


@pytest.mark.parametrize('level', ['INFO', 'DEBUG', 'WARNING', 'ERROR'])
def test_levels_and_secret_free_error(level):
    lines = []
    output = EventLogger(LoggingConfig(level=level), 'jsonl', lines.append)
    output(dict(event='rx', raw='test-data'))
    output(dict(event='tx_failed', reason='ConnectionError', raw='secret-payload'))
    parsed = [json.loads(line) for line in lines]
    assert any(e['event'] == 'rx' for e in parsed) == (level == 'DEBUG')
    assert any(e['event'] == 'tx_failed' for e in parsed)
    if level != 'DEBUG':
        assert 'secret-payload' not in ''.join(lines)


def test_warning_aggregation_and_recovery():
    clock = [0]
    limiter = WarningLimiter(60, lambda: clock[0])
    def warning():
        return logging.LogRecord('mqtt', logging.WARNING, '', 0, 'failure count=%d', (1,), None)
    assert limiter.filter(warning())
    for _ in range(100):
        assert not limiter.filter(warning())
    # A distinct condition remains immediately visible.
    assert limiter.filter(logging.LogRecord('mqtt', logging.WARNING, '', 0, 'disconnected', (), None))
    clock[0] = 61
    item = warning()
    assert limiter.filter(item)
    assert 'suppressed=100' in item.getMessage()
    assert limiter.suppressed == 100


def test_unchanged_state_and_mqtt_statistics():
    lines = []
    output = EventLogger(LoggingConfig(), 'jsonl', lines.append)
    output(dict(event='rf_state', radio_id='a', rf_ready=True))
    output(dict(event='rf_state', radio_id='a', rf_ready=True))
    output(dict(event='rf_state', radio_id='a', rf_ready=False))
    assert len(lines) == 2
    publisher = SimpleNamespace(published=123, dropped=4, expired=2, failures=1,
                                connections=2, queue=SimpleNamespace(qsize=lambda: 3))
    output.statistics(publisher=publisher)
    assert json.loads(lines[-1])['mqtt'] == dict(published=123, dropped=4, expired=2,
                                               failures=1, connections=2, queue_depth=3)


def test_two_independent_configurations(tmp_path):
    configs = []
    for name, extra, level in [('west', 0, 'INFO'), ('east', 3, 'DEBUG')]:
        path = tmp_path / (name + '.toml')
        path.write_text(f'''name = "{name}"
[ack]
extra_transmissions = {extra}
spacing_ms = 400
[logging]
level = "{level}"
[[radios]]
id = "{name}"
host = "unused.invalid"
''')
        configs.append(load_config(path))
    assert [c.ack.extra_transmissions for c in configs] == [0, 3]
    assert [c.logging.level for c in configs] == ['INFO', 'DEBUG']


@pytest.mark.parametrize('kwargs', [dict(level='SECRET'), dict(statistics_interval=True),
                                   dict(statistics_interval=0), dict(warning_interval=0)])
def test_logging_validation(kwargs):
    with pytest.raises(ValueError) as error:
        LoggingConfig(**kwargs)
    assert 'SECRET' not in str(error.value)


async def test_periodic_statistics_in_runtime(monkeypatch):
    import asyncio
    from meshcore_repeater.cli import run
    import meshcore_repeater.cli as cli
    from meshcore_repeater.config import Config, RadioConfig
    class Radio:
        _receive_ready = True
        generation = 0
        def __init__(self, radio_id, **kwargs):
            self.radio_id = radio_id
        def set_event_loop(self, loop):
            pass
        def begin(self):
            return True
        async def heartbeat(self):
            pass
        def cleanup(self):
            pass
    lines, stop = [], asyncio.Event()
    waiting, tick = asyncio.Event(), asyncio.Event()
    async def sleep(delay):
        if delay == 10:
            waiting.set()
            await tick.wait()
            tick.clear()
        else:
            await asyncio.Event().wait()  # passive status timer, cancelled on exit
    async def to_thread(function, *args):
        # The radio is a synchronous no-I/O stub. Thread/executor lifecycle is
        # covered by the existing loopback tests, not this timer test.
        return function(*args)
    monkeypatch.setattr(cli, 'asyncio', SimpleNamespace(**(vars(asyncio) | {
        'sleep': sleep, 'to_thread': to_thread})))
    cfg = Config((RadioConfig('mock', 'unused.invalid'),),
                 logging=LoggingConfig(statistics_interval=10), format='jsonl')
    def emit(line):
        item = json.loads(line)
        lines.append(item)
        if item['event'] == 'statistics':
            stop.set()
    task = asyncio.create_task(run(cfg, stop, factory=Radio, emit=emit))
    try:
        await asyncio.wait_for(waiting.wait(), 1)
        assert not any(e['event'] == 'statistics' for e in lines)
        tick.set()
        await asyncio.wait_for(task, 1)
    finally:
        stop.set()
        if not task.done():
            task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    assert len([e for e in lines if e['event'] == 'statistics']) == 2  # periodic + shutdown
    assert lines[-1]['event'] == 'shutdown'
