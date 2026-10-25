"""Periodic noise diagnostics; only timestamped, explicitly valid hardware samples."""
from .config_errors import ConfigurationError
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
import math


@dataclass(frozen=True)
class NoiseConfig:
    enabled: bool = False
    interval: float = 300.0

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ConfigurationError("noise_floor.enabled must be boolean")
        if type(self.interval) not in (float, int) or not math.isfinite(self.interval) or not 1 <= self.interval <= 86400:
            raise ConfigurationError("Invalid noise_floor.interval (1..86400 seconds)")


@dataclass(frozen=True)
class NoiseReading:
    value: float | None = None
    measured_at: str | None = None
    source: str = "openhop_tcp"
    valid: bool = False
    reason: str = "unsupported_measurement_metadata"


class NoiseMonitor:
    def __init__(self, config, radio, name, public_key, emit, publisher=None):
        self.config, self.radio = config, radio
        self.name, self.public_key = name, public_key
        self.emit, self.publisher = emit, publisher
        self.last_valid = None

    async def sample(self):
        now = datetime.now(timezone.utc)
        try:
            # Provider must be a nonblocking cache read; never wait on modem command locks.
            reading = self.radio.noise_reading()
            value = reading.value
            measured = datetime.fromisoformat(reading.measured_at) if reading.measured_at else None
            valid = (reading.valid is True and type(value) in (float, int)
                     and math.isfinite(value) and -150 <= value < 0
                     and measured is not None and measured.tzinfo is not None
                     and 0 <= (now - measured).total_seconds() <= self.config.interval)
            reason = "ok" if valid else reading.reason if not reading.valid else "invalid_or_stale_measurement"
        except AttributeError:
            reading, valid, reason = NoiseReading(), False, "unsupported_measurement"
        except Exception:
            reading, valid, reason = NoiseReading(), False, "measurement_failed"
        if valid:
            self.last_valid = dict(value_dbm=value, measured_at=reading.measured_at, source=reading.source)
        event = dict(event="noise_floor", timestamp=now.isoformat(), radio_id=self.radio.radio_id,
                     origin=self.name, origin_id=self.public_key, valid=valid,
                     value_dbm=reading.value if valid else None,
                     measured_at=reading.measured_at if valid else None,
                     source=reading.source, reason=reason, last_valid=self.last_valid)
        self.emit(event)
        publishers = self.publisher if isinstance(self.publisher, list) else [self.publisher]
        for publisher in publishers:
            if publisher is None:
                continue
            # OnAir accepts integer dBm only. Preserve native precision in diagnostics.
            publisher.offer("status", dict(status="online", timestamp=reading.measured_at if valid else now.isoformat(),
                origin=self.name, origin_id=self.public_key,
                stats={"noise_floor": round(reading.value) if valid else None}), retain=True)
        return event

    async def run(self):
        while True:
            await asyncio.sleep(self.config.interval)
            await self.sample()
