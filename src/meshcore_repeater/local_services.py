"""Local zero-hop services; Core owns parsing, building, signing and TX admission."""
from .config_errors import ConfigurationError
import asyncio
from dataclasses import dataclass
import math
import random
import time

from openhop_core.node.handlers.control import ControlHandler
from openhop_core.protocol import PacketBuilder
from openhop_core.protocol.constants import ADVERT_FLAG_IS_REPEATER, ADVERT_FLAG_HAS_LOCATION
from openhop_core.protocol.packet_utils import calculate_lora_airtime_ms
from .diagnostics import now
from .anonymous import AnonymousRequests


@dataclass(frozen=True)
class RepeaterConfig:
    name: str | None = None
    public_info: bool = False
    owner_info: str = ""
    discoverable: bool = False
    discovery_modified_at: int = 0
    advert_interval: float = 0.0
    latitude: float | None = None
    longitude: float | None = None

    def __post_init__(self):
        if type(self.public_info) is not bool:
            raise ConfigurationError("repeater.public_info must be boolean")
        if (not isinstance(self.owner_info, str) or len(self.owner_info.encode('utf-8')) > 119
                or any((ord(c) < 32 and c != '\n') or ord(c) == 127 for c in self.owner_info)):
            raise ConfigurationError("Invalid public owner_info (maximum 119 UTF-8 bytes)")
        if type(self.discoverable) is not bool:
            raise ConfigurationError("repeater.discoverable must be boolean")
        if type(self.discovery_modified_at) is not int or not 0 <= self.discovery_modified_at <= 0xffffffff:
            raise ConfigurationError("repeater.discovery_modified_at must be uint32")
        if (type(self.advert_interval) not in (int, float) or not math.isfinite(self.advert_interval)
                or not (self.advert_interval == 0 or 120 <= self.advert_interval <= 86400)):
            raise ConfigurationError("repeater.advert_interval must be 0 or 120..86400 seconds")
        if (self.latitude is None) != (self.longitude is None):
            raise ConfigurationError("Both repeater coordinates are required")
        for value, limit in ((self.latitude, 90), (self.longitude, 180)):
            if value is not None and (type(value) not in (int, float) or not math.isfinite(value) or abs(value) > limit):
                raise ConfigurationError("Invalid repeater position")
        if self.name is not None:
            self.validate_name(self.name)

    def validate_name(self, name):
        limit = 23 if self.latitude is not None else 31
        if (not isinstance(name, str) or not name.strip() or len(name.encode('utf-8')) > limit
                or any(c in '[]\\:,?*' or ord(c) < 32 or ord(c) == 127 for c in name)):
            raise ConfigurationError(f"Invalid repeater display name (maximum {limit} UTF-8 bytes)")


class LocalServices:
    def __init__(self, dispatcher, config):
        self.dispatcher = dispatcher
        self.config = config.repeater
        self.name = self.config.name if self.config.name is not None else config.name
        self.tasks = set()
        self.timer = None
        self.closed = False
        self.window_start = 0
        self.request_count = 0
        self.control = ControlHandler(lambda message: None)
        self.anonymous = AnonymousRequests(self)

    def emit(self, event, **fields):
        d = self.dispatcher
        d.radio.emit(dict(event=event, timestamp=now(), radio_id=d.radio.radio.radio_id,
                         repeater_id=d.repeater_id, mode=d.radio.mode, **fields))

    def start(self):
        # Explicit interval; no startup advert, no timer in observe.
        if (not self.closed and not self.dispatcher.closed and self.config.advert_interval
                and self.dispatcher.radio.mode != 'observe' and self.timer is None):
            self.timer = self._task(self._advert_loop())

    def _task(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)
        return task

    def build_advert(self):
        flags = ADVERT_FLAG_IS_REPEATER
        if self.config.latitude is not None:
            flags |= ADVERT_FLAG_HAS_LOCATION  # explicit (0,0) is also a location
        return PacketBuilder.create_direct_advert(
            self.dispatcher.local_identity, self.name,
            lat=self.config.latitude or 0.0, lon=self.config.longitude or 0.0, flags=flags)

    def _allow_request(self, timestamp):
        # Firmware RateLimiter(4,120), including consumption before type/since checks.
        if timestamp >= self.window_start + 120:
            self.window_start, self.request_count = timestamp, 1
        else:
            self.request_count += 1
        return self.request_count <= 4

    def discovery_delay_ms(self, packet):
        radio = self.dispatcher.radio
        airtime = calculate_lora_airtime_ms(packet.get_path_byte_len() + packet.payload_len + 2,
            radio.spreading_factor, radio.bandwidth, radio.coding_rate, radio.preamble_length)
        # MyMesh getRetransmitDelay(response)*4 uses FLOOD factor 0.5 even
        # though the response itself is direct. Do not use Core's direct jitter.
        t = int(airtime * 0.5)
        return random.randint(0, 5 * t) * 4

    async def discover(self, packet, snr, rssi, rx_id):
        packet._snr, packet._rssi = snr or 0.0, rssi or 0.0
        request = await self.control(packet)
        fields = dict(rx_id=rx_id, request_tag=request['tag'] if request else None,
                      prefix_only=request['prefix_only'] if request else None)
        d = self.dispatcher
        if request is None:
            reason = 'invalid_request'
        elif not self.config.discoverable:
            reason = 'discoverability_disabled'
        elif self.closed or d.closed or not d._client_repeat_enabled:
            reason = 'repeater_disabled'
        elif d.radio.mode == 'observe':
            reason = 'observe_tx_blocked'
        elif not self._allow_request(int(time.time())):
            reason = 'rate_limited'
        elif not request['filter'] & (1 << ADVERT_FLAG_IS_REPEATER):
            reason = 'type_filter_mismatch'
        elif self.config.discovery_modified_at < request['since']:
            reason = 'since_not_modified'
        elif not math.isfinite(packet._snr):
            reason = 'invalid_snr'
        else:
            reason = 'accepted'
        self.emit('discover_request', reason=reason, **fields)
        if reason != 'accepted':
            return reason
        response = PacketBuilder.create_discovery_response(request['tag'], ADVERT_FLAG_IS_REPEATER,
            packet._snr, d.local_identity.get_public_key(), request['prefix_only'])
        delay = self.discovery_delay_ms(response)
        self.queue_response(response, 'discover_response', delay, fields)
        return reason

    def queue_response(self, response, kind, delay, fields):
        generation = self.dispatcher.radio.radio.generation
        self.emit(kind + '_scheduled', planned_delay_ms=delay, **fields)
        completion = {"reported": False}
        task = self._task(self._send(response, kind, generation, delay, fields, completion))
        def cancelled_before_start(task):
            if task.cancelled() and not completion["reported"]:
                self.emit(kind + '_result', success=False, reason='cancelled', **fields)
        task.add_done_callback(cancelled_before_start)

    async def _send(self, packet, kind, generation, delay, fields, completion=None):
        success, reason = False, 'not_sent'
        try:
            if delay:
                await asyncio.sleep(delay / 1000)
            d = self.dispatcher
            if self.closed or d.closed or not d._client_repeat_enabled:
                reason = 'repeater_disabled'
            elif generation != d.radio.radio.generation or not d.radio.radio._receive_ready:
                reason = 'connection_changed_or_unavailable'
            elif d.radio.mode == 'observe':
                reason = 'observe_tx_blocked'
            else:
                success = await d.send_local_packet(packet, generation)
                reason = ('simulated' if d.radio.mode == 'simulate' else 'tx_confirmed') if success else 'tx_failed'
        except asyncio.CancelledError:
            reason = 'cancelled'
            raise
        except Exception as error:
            reason = type(error).__name__
        finally:
            if completion is not None:
                completion['reported'] = True
            self.emit(kind + '_result', success=bool(success), reason=reason, **fields)
        return success

    async def _advert_loop(self):
        while not self.closed:
            await asyncio.sleep(self.config.advert_interval)
            try:
                pkt = self.build_advert()
                self.emit('advert_scheduled', name=self.name, planned_delay_ms=0)
                await self._send(pkt, 'advert', self.dispatcher.radio.radio.generation, 0, dict(name=self.name))
            except asyncio.CancelledError:
                raise
            except Exception as error:
                self.emit('advert_result', success=False, reason=type(error).__name__)

    async def close(self):
        self.closed = True
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
