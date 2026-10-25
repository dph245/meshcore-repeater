"""Filter local output only; observation and routing never depend on log level."""
from collections import Counter, OrderedDict
from dataclasses import dataclass
import logging
import re
import threading
import time

from .config_errors import ConfigurationError
from .observer import format_record


@dataclass(frozen=True)
class LoggingConfig:
    level: str = 'INFO'
    statistics_interval: int = 300
    warning_interval: int = 60

    def __post_init__(self):
        if self.level not in ('ERROR', 'WARNING', 'INFO', 'DEBUG'):
            raise ConfigurationError('logging.level: expected ERROR, WARNING, INFO or DEBUG')
        for name, low, high in (('statistics_interval', 10, 3600), ('warning_interval', 1, 3600)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ConfigurationError(f'logging.{name}: expected integer {low}..{high}')


class WarningLimiter(logging.Filter):
    """Bounded, thread-safe aggregation keyed by message template, not secrets."""
    def __init__(self, interval, clock=time.monotonic):
        super().__init__()
        self.interval, self.clock = interval, clock
        self.entries = OrderedDict()
        self.lock = threading.Lock()
        self.suppressed = 0
        self.warnings = 0
        self.errors = 0

    def filter(self, record):
        if record.levelno < logging.WARNING:
            return True
        cached = getattr(record, '_repeater_limit_result', None)
        if cached is not None:
            return cached
        with self.lock:
            self.warnings += record.levelno == logging.WARNING
            self.errors += record.levelno >= logging.ERROR
            template = str(record.msg)
            if record.name == 'TCPLoRaRadio':
                # The pinned driver uses f-strings (CRC, lengths, retry delays).
                template = re.sub(r'0x[0-9a-fA-F]+|\d+(?:\.\d+)?', '#', template)
            key = (record.name, record.levelno, template)
            now = self.clock()
            last, count = self.entries.get(key, (-float('inf'), 0))
            if now - last < self.interval:
                self.entries[key] = (last, count + 1)
                self.suppressed += 1
                record._repeater_limit_result = False
                return False
            self.entries[key] = (now, 0)
            self.entries.move_to_end(key)
            if len(self.entries) > 256:
                self.entries.popitem(last=False)
            if count:
                record.msg = str(record.msg) + ' [suppressed=%d]'
                record.args = tuple(record.args) + (count,)
            record._repeater_limit_result = True
            return True


class EventLogger:
    def __init__(self, config, output_format, emit):
        self.config, self.output_format, self.emit = config, output_format, emit
        self.counts = Counter()
        self.states = {}
        self.last_warning = {}
        self.level = getattr(logging, config.level)
        self.limiter = WarningLimiter(config.warning_interval)

    def __call__(self, item):
        event = item.get('event', 'unknown')
        self.counts[event] += 1
        if event == 'routing_decision':
            self.counts['decision:' + item.get('decision', 'unknown')] += 1
            if item.get('decision') != 'forwarded':
                self.counts['drop:' + item.get('reason', 'unknown')] += 1
        if event in ('tx_result', 'tx_simulated') and item.get('success'):
            self.counts['tx_success'] += 1
            self.counts['airtime_ms'] += item.get('airtime_ms', 0)
            if item.get('ack_kind'):
                self.counts['ack_' + item['ack_kind']] += 1
        severity = logging.DEBUG
        if event in ('startup', 'shutdown', 'statistics', 'rf_state', 'connection_state'):
            severity = logging.INFO
        if event == 'tx_failed' or (event == 'routing_decision' and item.get('decision') == 'internal_error'):
            severity = logging.ERROR
        if event == 'rf_state' and item.get('reason') not in (None, 'rx_only_no_configuration_sent') and not item.get('rf_ready'):
            severity = logging.WARNING
        if event in ('rf_state', 'connection_state'):
            key = (event, item.get('radio_id'))
            state = {k: v for k, v in item.items() if k != 'timestamp'}
            if self.states.get(key) == state and self.level != logging.DEBUG:
                return
            self.states[key] = state
        if severity < self.level:
            return
        if severity >= logging.WARNING and event not in ('rf_state', 'connection_state'):
            key = (event, item.get('reason'))
            current = time.monotonic()
            if current - self.last_warning.get(key, -float('inf')) < self.config.warning_interval:
                self.counts['warnings_suppressed'] += 1
                return
            self.last_warning[key] = current
            # Normal-operation errors contain no packet details.
            if self.level != logging.DEBUG:
                item = {k: item[k] for k in ('event', 'reason', 'decision') if k in item}
        self.emit(format_record(item, self.output_format))

    def statistics(self, dispatcher=None, publisher=None):
        item = dict(event='statistics', counters=dict(self.counts),
                    warnings=self.limiter.warnings, errors=self.limiter.errors,
                    python_logs_suppressed=self.limiter.suppressed)
        if dispatcher is not None:
            item.update(tx_queue_depth=len(dispatcher.forward_tasks),
                        ack_pending=len(dispatcher.pending_acks),
                        airtime_budget_ms=dispatcher._tx_budget_ms)
        if publisher is not None and not isinstance(publisher, list):
            item['mqtt'] = {k: getattr(publisher, k, 0) for k in
                            ('published', 'dropped', 'expired', 'failures', 'connections')}
            item['mqtt']['queue_depth'] = publisher.queue.qsize()
            self(item)
            return
        publishers = publisher or []
        if publishers:
            counters = ('published', 'dropped', 'expired', 'failures', 'connections',
                        'inflight_lost', 'renewals')
            details = [{**{k: getattr(p, k, 0) for k in counters},
                        'queue_depth': p.queue.qsize()} for p in publishers]
            item['mqtt'] = {k: sum(d[k] for d in details) for k in (*counters, 'queue_depth')}
            item['mqtt']['brokers'] = [dict(client_id=p.client_id, connected=p.connected, **d)
                                        for p, d in zip(publishers, details)]
        self(item)
