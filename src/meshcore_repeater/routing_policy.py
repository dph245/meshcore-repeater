"""Instance-owned routing policy; no transport, scheduler or mutable global state."""
from .config_errors import ConfigurationError
from dataclasses import dataclass
from typing import Callable

from openhop_core.protocol.constants import (
    ROUTE_TYPE_FLOOD, ROUTE_TYPE_TRANSPORT_FLOOD, ROUTE_TYPE_TRANSPORT_DIRECT,
    PAYLOAD_TYPE_ADVERT,
)


@dataclass(frozen=True)
class RoutingPolicyConfig:
    mode: str = "disabled"
    flood_max: int = 64
    flood_max_unscoped: int = 64
    flood_max_advert: int = 8

    def __post_init__(self):
        if self.mode not in ("disabled", "observe", "enforce"):
            raise ConfigurationError("routing_policy.mode must be disabled, observe or enforce")
        for name in ("flood_max", "flood_max_unscoped", "flood_max_advert"):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= 64:
                raise ConfigurationError(f"routing_policy.{name} must be an integer 0..64")


@dataclass(frozen=True)
class PolicyInput:
    routing_mode: int
    packet_type: int
    received_hops: int
    transport_codes: tuple[int, ...] = ()
    rx_id: str | None = None
    ingress_radio_id: str | None = None
    # Internal-only snapshot for future Core RegionMap matching; never logged.
    packet_bytes: bytes = b""


@dataclass(frozen=True)
class ScopeInfo:
    # Wire classification and resolved region state are distinct; never authentication.
    transport_kind: str = "unknown"
    region_status: str = "unknown"
    region_id: int | None = None
    region_name: str | None = None
    allowed: bool | None = None  # None: legacy hop-only configuration
    reason: str | None = None
    matched_regions: tuple[str, ...] = ()


def describe_scope(packet: PolicyInput) -> ScopeInfo:
    """Only classify the parsed route field; never infer a region from code bytes."""
    if packet.routing_mode == ROUTE_TYPE_FLOOD:
        return ScopeInfo(transport_kind="unscoped")
    if packet.routing_mode in (ROUTE_TYPE_TRANSPORT_FLOOD, ROUTE_TYPE_TRANSPORT_DIRECT):
        return ScopeInfo(transport_kind="transport")
    return ScopeInfo()


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    reason: str
    applicable_limits: tuple[str, ...] = ()
    exceeded_limits: tuple[str, ...] = ()
    scope: ScopeInfo = ScopeInfo()


class RoutingPolicy:
    """One policy per logical repeater. Region resolution is an extension seam.

    A resolver may additionally gate flood forwarding. Its 16-bit matches are
    never administrative authentication. Hop semantics follow RoutingPolicy.h.
    """

    def __init__(self, config: RoutingPolicyConfig, *,
                 scope_resolver: Callable[[PolicyInput], ScopeInfo] = describe_scope):
        self.config = config
        self.scope_resolver = scope_resolver

    def evaluate(self, packet: PolicyInput) -> PolicyDecision:
        if self.config.mode == "disabled":
            return PolicyDecision(True, "policy_disabled")
        scope = self.scope_resolver(packet)
        if packet.routing_mode not in (ROUTE_TYPE_FLOOD, ROUTE_TYPE_TRANSPORT_FLOOD):
            return PolicyDecision(True, "not_flood", scope=scope)
        limits = ["flood_max"]
        # Exact firmware route test, independent of whether a region was resolved.
        if packet.routing_mode == ROUTE_TYPE_FLOOD:
            limits.append("flood_max_unscoped")
        if packet.packet_type == PAYLOAD_TYPE_ADVERT:
            limits.append("flood_max_advert")
        exceeded = tuple(name for name in limits
                         if packet.received_hops >= getattr(self.config, name))
        return PolicyDecision(not exceeded and scope.allowed is not False,
                              exceeded[0] + "_reached" if exceeded else (scope.reason or "flood_limits_allow"),
                              tuple(limits), exceeded, scope)
