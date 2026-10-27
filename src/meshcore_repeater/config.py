"""Typed configuration: environment overrides TOML, then model defaults."""
from dataclasses import MISSING, dataclass, field
import math
import os
from typing import get_args
from pathlib import Path
import tomllib

from .config_errors import ConfigurationError
from .ack import AckConfig
from .event_logging import LoggingConfig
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
class CompanionConfig:
    enabled: bool = False
    name: str = "Virtual Companion"
    identity_path: str = "identity/companion.key"
    bind_host: str = "127.0.0.1"
    tcp_port: int = 5000

    def __post_init__(self):
        if type(self.enabled) is not bool:
            raise ConfigurationError("companion.enabled: expected boolean")
        if not _text(self.name) or len(self.name.encode("utf-8")) > 31:
            raise ConfigurationError("companion.name: expected 1..31 UTF-8 bytes without control characters")
        for name in ("identity_path", "bind_host"):
            if not _text(getattr(self, name)):
                raise ConfigurationError(f"companion.{name}: expected non-empty text without control characters")
        if type(self.tcp_port) is not int or not 1 <= self.tcp_port <= 65535:
            raise ConfigurationError("companion.tcp_port: expected integer 1..65535")


@dataclass(frozen=True)
class Config:
    radios: tuple[RadioConfig, ...]
    companion: CompanionConfig = field(default_factory=CompanionConfig)
    ack: AckConfig = field(default_factory=AckConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)
    mqtt: MQTTConfig | tuple[MQTTConfig, ...] = field(default_factory=MQTTConfig)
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
        if not isinstance(self.companion, CompanionConfig):
            raise ConfigurationError("companion must be a CompanionConfig")
        if not isinstance(self.ack, AckConfig) or not isinstance(self.logging, LoggingConfig):
            raise ConfigurationError("Invalid ack/logging configuration")
        if (not isinstance(self.mqtt, (MQTTConfig, tuple))
                or not all(isinstance(b, MQTTConfig) for b in self.mqtt_brokers)
                or not isinstance(self.noise_floor, NoiseConfig)):
            raise ConfigurationError("Invalid observer configuration")
        if not isinstance(self.repeater, RepeaterConfig):
            raise ConfigurationError("repeater must be a RepeaterConfig")
        if self.repeater.public_info or self.repeater.discoverable or self.repeater.advert_interval or self.repeater.name is not None:
            self.repeater.validate_name(self.repeater.name if self.repeater.name is not None else self.name)
        if self.regions is not None and not isinstance(self.regions, RegionsConfig):
            raise ConfigurationError("regions must be a RegionsConfig")
        if not isinstance(self.routing_policy, RoutingPolicyConfig):
            raise ConfigurationError("routing_policy must be a RoutingPolicyConfig")
        if self.radio is not None:
            if not isinstance(self.radio, RFConfig):
                raise ConfigurationError("radio must be an RFConfig")
            # One RF source for both the modem and upstream airtime accounting.
            for name in ("spreading_factor", "coding_rate", "preamble_length"):
                object.__setattr__(self, name, getattr(self.radio, name))
            object.__setattr__(self, "bandwidth", self.radio.bandwidth_hz)
        if self.mode not in ("observe", "simulate", "repeater"):
            raise ConfigurationError("mode: expected observe, simulate or repeater")
        if len(self.radios) != 1:
            raise ConfigurationError("radios: requires exactly one radio")
        if not _text(self.name) or len(self.name.encode()) > 32:
            raise ConfigurationError("name: required non-empty text, at most 32 UTF-8 bytes, without control characters")
        if not _text(self.identity_path):
            raise ConfigurationError("identity_path/private_key_file: required non-empty text without control characters")
        for name, low, high in (("spreading_factor", 5, 12), ("bandwidth", 7800, 500000),
                                ("coding_rate", 5, 8), ("preamble_length", 4, 65535)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ConfigurationError(f"{name}: expected integer {low}..{high}")
        if (type(self.rx_delay_base) not in (int, float)
                or not math.isfinite(self.rx_delay_base) or not 0 <= self.rx_delay_base <= 20):
            raise ConfigurationError("rx_delay_base: expected number 0..20")
        if (type(self.airtime_budget_factor) not in (int, float)
                or not math.isfinite(self.airtime_budget_factor)
                or not 1 <= self.airtime_budget_factor <= 9999):
            raise ConfigurationError("airtime_budget_factor: expected number 1..9999")

    @property
    def mqtt_brokers(self):
        return (self.mqtt,) if isinstance(self.mqtt, MQTTConfig) else self.mqtt

    def require_live_rf(self):
        if self.radio is None:
            raise ConfigurationError("radio: repeater requires a complete explicit [radio] configuration")
        self.radio.require_live()


def _keys(data, allowed, section="top-level"):
    if not isinstance(data, dict):
        raise ConfigurationError(f"{section}: expected a TOML table")
    if set(data) - set(allowed):
        if "private_key_file" in data and section != "top-level":
            raise ConfigurationError("private_key_file: must be on the top-level TOML; "
                                     "move it before any [section] or [[radios]]")
        if "identity_path" in data and section != "top-level":
            raise ConfigurationError("identity_path: must be on the top-level TOML; "
                                     "move it before any [section] or [[radios]]")
        # Unknown keys can themselves contain credentials. Show only the known section.
        raise ConfigurationError(f"{section}: unknown configuration option")


def _construct(cls, data, section):
    _keys(data, cls.__dataclass_fields__, section)
    for name, option in cls.__dataclass_fields__.items():
        if option.default is MISSING and option.default_factory is MISSING and name not in data:
            raise ConfigurationError(f"{section}.{name}: missing required field (Incomplete configuration)")
    try:
        return cls(**data)
    except ConfigurationError as error:
        raise ConfigurationError(f"{section}: {error}") from None
    except (TypeError, ValueError, OverflowError):
        raise ConfigurationError(f"{section}: invalid value or type") from None


def _text(value):
    return isinstance(value, str) and bool(value.strip()) and not any(
        ord(c) < 32 or ord(c) == 127 for c in value
    )


def _seconds(value):
    return type(value) in (int, float) and 0.05 <= value <= 300 and math.isfinite(value)



def environment_options():
    """Scalar bindings derived from the existing models; no duplicate defaults."""
    models = (("", Config, ()), ("MODEM_", RadioConfig, ("radios", 0)),
              ("RADIO_", RFConfig, ("radio",)),
              ("COMPANION_", CompanionConfig, ("companion",)),
              ("ACK_", AckConfig, ("ack",)), ("LOGGING_", LoggingConfig, ("logging",)),
              ("NOISE_FLOOR_", NoiseConfig, ("noise_floor",)),
              ("REPEATER_", RepeaterConfig, ("repeater",)),
              ("ROUTING_POLICY_", RoutingPolicyConfig, ("routing_policy",)),
              ("REGIONS_", RegionsConfig, ("regions",)),
              ("MQTT_1_", MQTTConfig, ("mqtt", 0)),
              ("MQTT_2_", MQTTConfig, ("mqtt", 1)))
    options = {}
    for prefix, model, path in models:
        for name, option in model.__dataclass_fields__.items():
            types = get_args(option.type) or (option.type,)
            scalar = [t for t in types if t in (str, int, float, bool)]
            if len(scalar) == 1 and all(t in (str, int, float, bool, type(None)) for t in types):
                options["MCR_" + prefix + name.upper()] = (path + (name,), scalar[0])
    return options


def _environment(data, environ):
    options = environment_options()
    credentials = {f"MCR_MQTT_{i}_{kind}": ("mqtt", i - 1, kind.lower() + "_env")
                   for i in (1, 2) for kind in ("USERNAME", "PASSWORD")}
    if any(key.startswith("MCR_") and key not in options and key not in credentials
           for key in environ):
        raise ConfigurationError("Environment: unknown MCR_ option (check variable names)")
    for variable in (*options, *credentials):
        if variable not in environ:
            continue
        if variable in credentials:
            path, value = credentials[variable], variable
        else:
            path, kind = options[variable]
            raw = environ[variable]
            try:
                if kind is bool:
                    if raw.lower() not in ("true", "false", "1", "0"):
                        raise ValueError
                    value = raw.lower() in ("true", "1")
                elif kind is int:
                    value = int(raw, 16) if raw.lower().startswith("0x") else int(raw)
                else:
                    value = kind(raw)
                if kind is float and not math.isfinite(value):
                    raise ValueError
            except (ValueError, TypeError, OverflowError):
                raise ConfigurationError(f"{variable}: expected {kind.__name__}") from None
        target = data
        if path[0] in ("mqtt", "radios"):
            section, index, name = path
            entries = data.setdefault(section, {} if section == "mqtt" else [{}])
            if isinstance(entries, dict) and section == "mqtt":
                if index == 0 and not any(k.startswith("MCR_MQTT_2_") for k in environ):
                    entries[name] = value
                    continue
                entries = data[section] = [entries]
            if not isinstance(entries, list) or not all(isinstance(e, dict) for e in entries):
                raise ConfigurationError(f"{section}: expected configuration tables")
            while len(entries) <= index:
                entries.append({})
            target = entries[index]
        else:
            for section in path[:-1]:
                target = target.setdefault(section, {})
                if not isinstance(target, dict):
                    raise ConfigurationError(f"{section}: expected a TOML table")
        target[path[-1]] = value


def load_config(path: str | Path, *, environ=None) -> Config:
    try:
        with open(path, "rb") as stream:
            data = tomllib.load(stream)
    except tomllib.TOMLDecodeError:
        # Parser text can quote arbitrary keys and values, including credentials.
        raise ConfigurationError("TOML: invalid syntax (check quoting, values and duplicate keys/tables)") from None
    except UnicodeError:
        raise ConfigurationError("TOML: expected UTF-8 text") from None
    if "private_key_file" in data:
        if "identity_path" in data:
            raise ConfigurationError("Use only one of private_key_file and identity_path")
        data["identity_path"] = data.pop("private_key_file")
    _environment(data, os.environ if environ is None else environ)
    _keys(data, Config.__dataclass_fields__)
    for section, cls in (("mqtt", MQTTConfig), ("noise_floor", NoiseConfig),
                         ("ack", AckConfig), ("logging", LoggingConfig),
                         ("companion", CompanionConfig)):
        if section in data:
            if section == "mqtt" and isinstance(data[section], list):
                brokers = tuple(_construct(cls, entry, f"mqtt[{i}]")
                                for i, entry in enumerate(data[section]))
                data[section] = brokers
            else:
                data[section] = _construct(cls, data[section], section)
    if "radio" in data:
        if set(data) & {"spreading_factor", "bandwidth", "coding_rate", "preamble_length"}:
            raise ConfigurationError("Do not mix [radio] with legacy airtime options")
        data["radio"] = _construct(RFConfig, data["radio"], "radio")
    for section, cls in (("routing_policy", RoutingPolicyConfig), ("repeater", RepeaterConfig)):
        if section in data:
            data[section] = _construct(cls, data[section], section)
    if "regions" in data:
        table = data["regions"]
        _keys(table, RegionsConfig.__dataclass_fields__, "regions")
        entries = table.get("entries", [])
        if not isinstance(entries, list):
            raise ConfigurationError("regions.entries must be an array of tables")
        parsed = []
        for index, entry in enumerate(entries):
            parsed.append(_construct(RegionConfig, entry, f"regions.entries[{index}]"))
        data["regions"] = _construct(RegionsConfig, dict(entries=tuple(parsed),
                                     home=table.get("home"), default=table.get("default")), "regions")
    fmt = data.get("format", "human")
    heartbeat = data.get("heartbeat_interval", 15.0)
    if fmt not in ("human", "jsonl"):
        raise ConfigurationError("format: expected human or jsonl")
    if not _seconds(heartbeat):
        raise ConfigurationError("heartbeat_interval: expected 0.05..300 seconds")
    entries = data.get("radios")
    if not isinstance(entries, list) or not entries:
        raise ConfigurationError("At least one [[radios]] table is required")
    radios = []
    for index, entry in enumerate(entries):
        section = f"radios[{index}]"
        _keys(entry, RadioConfig.__dataclass_fields__, section)
        for name in ("id", "host"):
            if not _text(entry.get(name)):
                raise ConfigurationError(f"{section}.{name}: required non-empty text without control characters")
        port = entry.get("port", 5055)
        timeout = entry.get("connect_timeout", 3.0)
        if type(port) is not int or not 1 <= port <= 65535:
            raise ConfigurationError(f"{section}.port: expected integer 1..65535")
        if not _seconds(timeout):
            raise ConfigurationError(f"{section}.connect_timeout: expected 0.05..300 seconds")
        if "token_env" in entry and not _text(entry["token_env"]):
            raise ConfigurationError(f"{section}.token_env: must name an environment variable")
        radio = RadioConfig(**entry)
        if any(r.id == radio.id or (r.host, r.port) == (radio.host, radio.port) for r in radios):
            raise ConfigurationError("Radio ids and TCP endpoints must be unique")
        radios.append(radio)
    return _construct(Config, dict(data, radios=tuple(radios)), "top-level")
