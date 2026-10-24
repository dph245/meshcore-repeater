"""Explicit RF contract for the audited OpenHop Heltec V3 / SX1262 profile."""
from .config_errors import ConfigurationError
from dataclasses import asdict, dataclass
import struct

from openhop_core.hardware.protocol_constants import RADIO_CONFIG_FMT


@dataclass(frozen=True)
class RFConfig:
    frequency_hz: int
    bandwidth_hz: int
    spreading_factor: int
    coding_rate: int
    tx_power_dbm: int
    sync_word: int
    preamble_length: int
    modem_profile: str
    expected_firmware: str
    allow_unverified_hardware: bool = False

    def __post_init__(self):
        if self.modem_profile != "heltec_v3_sx1262":
            raise ConfigurationError("radio.modem_profile: only audited heltec_v3_sx1262 is supported")
        if self.expected_firmware != "v1.4.0-heltec":
            raise ConfigurationError("radio.expected_firmware: audited profile requires v1.4.0-heltec")
        for name, low, high in (
            ("frequency_hz", 150000000, 960000000), ("spreading_factor", 5, 12),
            ("coding_rate", 5, 8), ("tx_power_dbm", -9, 22), ("sync_word", 0, 255),
            ("preamble_length", 8, 255),
        ):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ConfigurationError(f"radio.{name}: expected integer {low}..{high}")
        if (type(self.bandwidth_hz) is not int or self.bandwidth_hz not in
                (7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000)):
            raise ConfigurationError("radio.bandwidth_hz: unsupported SX1262 bandwidth")
        if self.spreading_factor < 7 and self.preamble_length < 12:
            raise ConfigurationError("radio.preamble_length: SF5/SF6 require at least 12 symbols")
        if type(self.allow_unverified_hardware) is not bool:
            raise ConfigurationError("radio.allow_unverified_hardware: expected boolean")

    def require_live(self):
        if not self.allow_unverified_hardware:
            raise ConfigurationError("RF hardware readback unavailable; repeater requires explicit "
                             "radio.allow_unverified_hardware=true after reviewing the limitation")

    def driver_options(self):
        return dict(frequency=self.frequency_hz, bandwidth=self.bandwidth_hz,
                    spreading_factor=self.spreading_factor, coding_rate=self.coding_rate,
                    tx_power=self.tx_power_dbm, sync_word=self.sync_word,
                    preamble_length=self.preamble_length)

    def parameters(self):
        return {k: v for k, v in asdict(self).items()
                if k not in ("modem_profile", "expected_firmware", "allow_unverified_hardware")}

    def wire_bytes(self):
        return struct.pack(RADIO_CONFIG_FMT, self.frequency_hz, self.bandwidth_hz,
                           self.spreading_factor, self.coding_rate, self.tx_power_dbm,
                           self.sync_word, self.preamble_length)
