"""Strict TOML configuration; credentials come only from the environment."""
from dataclasses import dataclass
import math
from pathlib import Path
import tomllib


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
    format: str = "human"
    heartbeat_interval: float = 15.0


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
    _keys(data, ("radios", "format", "heartbeat_interval"))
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
    return Config(tuple(radios), fmt, heartbeat)
