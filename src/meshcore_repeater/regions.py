"""Instance-owned public region configuration and Core-backed scope resolution."""
from .config_errors import ConfigurationError
from dataclasses import dataclass
import re

from openhop_core.protocol.packet import Packet
from openhop_core.hardware.protocol_constants import MAX_LORA_PAYLOAD
from openhop_core.protocol.region_map import RegionEntry, RegionMap, REGION_DENY_FLOOD
from .routing_policy import PolicyInput, ScopeInfo


def canonical_name(value):
    # Deliberately portable ASCII subset of the firmware's permissive name parser.
    if not isinstance(value, str):
        raise ConfigurationError("Region name must be text")
    name = value.removeprefix("#")
    if value == "*":
        return value
    if len(value.encode()) > 30 or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
        raise ConfigurationError("Invalid public region name (private regions unsupported)")
    return name


@dataclass(frozen=True)
class RegionConfig:
    name: str
    parent: str | None = None
    allow_flood: bool = False
    key_type: str = "public_auto"

    def __post_init__(self):
        object.__setattr__(self, "name", canonical_name(self.name))
        if self.parent is not None:
            object.__setattr__(self, "parent", canonical_name(self.parent))
        if type(self.allow_flood) is not bool:
            raise ConfigurationError("allow_flood must be boolean")
        if self.key_type != "public_auto":
            raise ConfigurationError("Only public_auto region keys are supported")
        if self.name == "*" and self.parent is not None:
            raise ConfigurationError("Wildcard cannot have a parent")


@dataclass(frozen=True)
class RegionsConfig:
    entries: tuple[RegionConfig, ...] = ()
    home: str | None = None
    default: str | None = None

    def __post_init__(self):
        if not isinstance(self.entries, tuple) or not all(isinstance(e, RegionConfig) for e in self.entries):
            raise ConfigurationError("regions.entries must contain RegionConfig entries")
        names = {e.name for e in self.entries}
        if len(names) != len(self.entries):
            raise ConfigurationError("Duplicate region names")
        if len(names - {"*"}) > 32:
            raise ConfigurationError("At most 32 public regions supported")
        parents = {e.name: e.parent for e in self.entries}
        for entry in self.entries:
            visited = set()
            current = entry.name
            while current is not None and current != "*":
                if current in visited:
                    raise ConfigurationError("Region parent cycle")
                if current not in parents:
                    raise ConfigurationError("Unknown region parent")
                visited.add(current)
                current = parents[current]
        for field in ("home", "default"):
            value = getattr(self, field)
            if value is not None:
                value = canonical_name(value)
                if value not in names | {"*"}:
                    raise ConfigurationError("Unknown home/default region")
                object.__setattr__(self, field, value)


class RegionResolver:
    """No decryption, no key logging, no automatic inheritance or reply changes."""

    def __init__(self, config: RegionsConfig):
        self.config = config
        # Stable for a given set of names; IDs are local metadata, never wire codes.
        ids = {name: i + 1 for i, name in enumerate(sorted(e.name for e in config.entries if e.name != "*"))}
        ids["*"] = 0
        self.region_map = RegionMap()
        self.region_map.wildcard.flags = REGION_DENY_FLOOD
        for entry in config.entries:
            region = RegionEntry(ids[entry.name], ids[entry.parent or "*"],
                                 0 if entry.allow_flood else REGION_DENY_FLOOD, entry.name)
            if entry.name == "*":
                self.region_map.wildcard = region
            else:
                self.region_map.add_region(region)
        self.home_id = ids[config.home] if config.home is not None else None
        self.default_id = ids[config.default] if config.default is not None else None
        # Core returns only the first match; single-entry views expose collisions
        # including denied entries without duplicating its key/crypto implementation.
        self._matchers = tuple(RegionMap([e]) for e in self.region_map.regions)

    def __call__(self, context: PolicyInput) -> ScopeInfo:
        if context.routing_mode in (2, 3):
            return ScopeInfo("direct", "not_applicable", reason="not_flood")
        kind = "unscoped" if context.routing_mode == 1 else "transport"
        if context.routing_mode not in (0, 1):
            return ScopeInfo(kind, "unsupported", allowed=False, reason="scope_unsupported")
        if context.routing_mode == 1:
            return self._wildcard(kind)
        pkt = Packet()
        try:
            valid = (0 < len(context.packet_bytes) <= MAX_LORA_PAYLOAD
                     and pkt.read_from(context.packet_bytes)
                     and pkt.write_to() == context.packet_bytes
                     and pkt.get_route_type() == context.routing_mode
                     and pkt.get_payload_type() == context.packet_type
                     and tuple(pkt.transport_codes) == context.transport_codes)
        except (ValueError, IndexError, OverflowError):
            valid = False
        if not valid:
            return ScopeInfo(kind, "unsupported", allowed=False, reason="scope_unsupported")
        code = pkt.transport_codes[0]
        if code == 0:
            return self._wildcard(kind)
        matches = sorted((m.find_match(pkt) for m in self._matchers), key=lambda e: e.name if e else "")
        matches = [m for m in matches if m is not None]
        if len(matches) > 1:
            return ScopeInfo(kind, "ambiguous", allowed=False, reason="region_ambiguous",
                             matched_regions=tuple(m.name for m in matches))
        if not matches:
            return ScopeInfo(kind, "unknown", allowed=False, reason="region_unknown")
        region = matches[0]
        allowed = not bool(region.flags & REGION_DENY_FLOOD)
        return ScopeInfo(kind, "allowed" if allowed else "denied", region.id,
                         region.name, allowed, "region_allowed" if allowed else "region_denied",
                         (region.name,))

    def _wildcard(self, kind):
        allowed = not bool(self.region_map.wildcard.flags & REGION_DENY_FLOOD)
        return ScopeInfo(kind, "unscoped" if kind == "unscoped" else "wildcard", 0, "*", allowed,
                         "wildcard_allowed" if allowed else "wildcard_denied", ("*",))
