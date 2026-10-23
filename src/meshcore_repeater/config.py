"""Strict TOML configuration; credentials come only from the environment."""
from dataclasses import dataclass, field
import math
from pathlib import Path
import tomllib

from .mqtt import MQTTConfig
from .noise import NoiseConfig
from .local_services import RepeaterConfig
from .regions import RegionsConfig, RegionConfig
from .rf import RFConfig
from .routing_policy import RoutingPolicyConfig


@dataclass(frozen=True)
class RadioConfig:
    id: str
    host: str
    port: int = 5055
    connect_timeout: float = 3.0
    token_env: str | None = None


@dataclass(frozen=True)
class Config:
    radios: tuple[RadioConfig, ...]
    mqtt: MQTTConfig = field(default_factory=MQTTConfig)
    noise_floor: NoiseConfig = field(default_factory=NoiseConfig)
    format: str = "human"
    heartbeat_interval: float = 15.0
    mode: str = "observe"
    name: str = "meshcore-repeater"
    identity_path: str = "~/.local/share/meshcore-repeater/identity.key"
    spreading_factor: int = 8
    bandwidth: int = 62500
    coding_rate: int = 8
    preamble_length: int = 8
    radio: RFConfig | None = None
    routing_policy: RoutingPolicyConfig = field(default_factory=RoutingPolicyConfig)
    repeater: RepeaterConfig = field(default_factory=RepeaterConfig)
    regions: RegionsConfig | None = None
    rx_delay_base: float = 0.0
    airtime_budget_factor: float = 99.0

    def __post_init__(self):
        if not isinstance(self.mqtt, MQTTConfig) or not isinstance(self.noise_floor, NoiseConfig):
            raise ValueError("Invalid observer configuration")
        if not isinstance(self.repeater, RepeaterConfig):
            raise ValueError("repeater must be a RepeaterConfig")
        if self.repeater.public_info or self.repeater.discoverable or self.repeater.advert_interval or self.repeater.name is not None:
            self.repeater.validate_name(self.repeater.name if self.repeater.name is not None else self.name)
        if self.regions is not None and not isinstance(self.regions, RegionsConfig):
            raise ValueError("regions must be a RegionsConfig")
        if not isinstance(self.routing_policy, RoutingPolicyConfig):
            raise ValueError("routing_policy must be a RoutingPolicyConfig")
        if self.radio is not None:
            if not isinstance(self.radio, RFConfig):
                raise ValueError("radio must be an RFConfig")
            # One RF source for both the modem and upstream airtime accounting.
            for name in ("spreading_factor", "coding_rate", "preamble_length"):
                object.__setattr__(self, name, getattr(self.radio, name))
            object.__setattr__(self, "bandwidth", self.radio.bandwidth_hz)
        if self.mode not in ("observe", "simulate", "repeater"):
            raise ValueError("Invalid operating mode")
        if len(self.radios) != 1:
            raise ValueError("Sprint 2 requires exactly one radio")
        if not _text(self.name) or len(self.name.encode()) > 32 or not _text(self.identity_path):
            raise ValueError("Invalid repeater name or identity path")
        for value, low, high in ((self.spreading_factor, 5, 12),
                                 (self.bandwidth, 7800, 500000),
                                 (self.coding_rate, 5, 8), (self.preamble_length, 4, 65535)):
            if type(value) is not int or not low <= value <= high:
                raise ValueError("Invalid airtime profile")
        if (type(self.rx_delay_base) not in (int, float)
                or not math.isfinite(self.rx_delay_base) or not 0 <= self.rx_delay_base <= 20):
            raise ValueError("Invalid rx_delay_base")
        if (type(self.airtime_budget_factor) not in (int, float)
                or not math.isfinite(self.airtime_budget_factor)
                or not 1 <= self.airtime_budget_factor <= 9999):
            raise ValueError("Invalid airtime_budget_factor")

    def require_live_rf(self):
        if self.radio is None:
            raise ValueError("repeater requires a complete explicit [radio] configuration")
        self.radio.require_live()


def _keys(data, allowed):
    if not isinstance(data, dict) or set(data) - set(allowed):
        raise ValueError("Invalid table or unknown configuration option")


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not any(
        ord(c) < 32 or ord(c) == 127 for c in value
    )


def _seconds(value):
    return type(value) in (int, float) and math.isfinite(value) and 0.05 <= value <= 300


def load_config(path: str | Path) -> Config:
    with open(path, "rb") as stream:
        data = tomllib.load(stream)
    if "private_key_file" in data:
        if "identity_path" in data:
            raise ValueError("Use only one of private_key_file and identity_path")
        data["identity_path"] = data.pop("private_key_file")
    _keys(data, Config.__dataclass_fields__)
    for section, cls in (("mqtt", MQTTConfig), ("noise_floor", NoiseConfig)):
        if section in data:
            _keys(data[section], cls.__dataclass_fields__)
            data[section] = cls(**data[section])
    if "radio" in data:
        if set(data) & {"spreading_factor", "bandwidth", "coding_rate", "preamble_length"}:
            raise ValueError("Do not mix [radio] with legacy airtime options")
        _keys(data["radio"], RFConfig.__dataclass_fields__)
        try:
            data["radio"] = RFConfig(**data["radio"])
        except TypeError as error:
            raise ValueError("Incomplete [radio] configuration: " + str(error)) from None
    if "routing_policy" in data:
        _keys(data["routing_policy"], RoutingPolicyConfig.__dataclass_fields__)
        data["routing_policy"] = RoutingPolicyConfig(**data["routing_policy"])
    if "repeater" in data:
        _keys(data["repeater"], RepeaterConfig.__dataclass_fields__)
        data["repeater"] = RepeaterConfig(**data["repeater"])
    if "regions" in data:
        table = data["regions"]
        _keys(table, RegionsConfig.__dataclass_fields__)
        entries = table.get("entries", [])
        if not isinstance(entries, list):
            raise ValueError("regions.entries must be an array of tables")
        parsed = []
        for entry in entries:
            _keys(entry, RegionConfig.__dataclass_fields__)
            if "name" not in entry:
                raise ValueError("Region entry requires a name")
            parsed.append(RegionConfig(**entry))
        data["regions"] = RegionsConfig(tuple(parsed), table.get("home"), table.get("default"))
    fmt = data.get("format", "human")
    heartbeat = data.get("heartbeat_interval", 15.0)
    if fmt not in ("human", "jsonl") or not _seconds(heartbeat):
        raise ValueError("Invalid format or heartbeat_interval (0.05..300 seconds)")
    entries = data.get("radios")
    if not isinstance(entries, list) or not entries:
        raise ValueError("At least one [[radios]] table is required")
    radios = []
    for entry in entries:
        _keys(entry, ("id", "host", "port", "connect_timeout", "token_env"))
        if not _text(entry.get("id")) or not _text(entry.get("host")):
            raise ValueError("Each radio needs a non-empty id and host without control characters")
        port = entry.get("port", 5055)
        timeout = entry.get("connect_timeout", 3.0)
        if type(port) is not int or not 1 <= port <= 65535 or not _seconds(timeout):
            raise ValueError("Invalid port or connect_timeout (0.05..300 seconds)")
        if "token_env" in entry and not _text(entry["token_env"]):
            raise ValueError("token_env must name an environment variable")
        radio = RadioConfig(**entry)
        if any(r.id == radio.id or (r.host, r.port) == (radio.host, radio.port) for r in radios):
            raise ValueError("Radio ids and TCP endpoints must be unique")
        radios.append(radio)
    return Config(radios=tuple(radios), **{k: v for k, v in data.items() if k != "radios"})
