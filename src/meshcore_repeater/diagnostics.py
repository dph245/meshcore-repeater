"""Per-ingress diagnostic context; never makes forwarding decisions."""
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone

from openhop_core.protocol.packet_filter import PacketFilter


def now():
    return datetime.now(timezone.utc).isoformat()


@dataclass
class RoutingTrace:
    received: dict
    mode: str
    decision: str = "unknown"
    reason: str = "core_returned_without_reason"
    planned: dict = field(default_factory=dict)
    stage: str = "rx"
    decision_emitted: bool = False
    tx_terminal: bool = False
    policy_evaluated: bool = False
    flood_reservation: tuple | None = None
    scheduled_monotonic: float | None = None
    admission_monotonic: float | None = None
    budget_wait_ms: float = 0.0

    def event(self, event, **fields):
        rx = self.received
        result = dict(event=event, timestamp=now(), rx_timestamp=rx["timestamp"],
                      rx_id=rx["rx_id"], radio_id=rx["radio_id"], mode=self.mode,
                      meshcore_id=rx["meshcore_id"], dedup_key=rx["dedup_key"],
                      original_meshcore_id=rx["meshcore_id"], rx_raw_sha256=rx["raw_sha256"],
                      raw_sha256=rx["raw_sha256"], packet_type=rx["packet_type"],
                      packet_type_name=rx["packet_type_name"], routing_mode=rx["routing_mode"],
                      routing_name=rx["routing_name"], received_hops=rx["path_hops"],
                      received_length=rx["length"], received_path_hex=rx["path_hex"],
                      received_path_bytes=rx["path_bytes"], path_hash_size=rx["path_hash_size"],
                      planned_hops=None, planned_length=None, planned_path_bytes=None,
                      appended_repeater_hash=None, planned_delay_ms=None,
                      decision=self.decision, reason=self.reason)
        result.update(self.planned)
        result.update(fields)
        return result

    def emit_decision(self, emit):
        if not self.decision_emitted:
            self.decision_emitted = True
            emit(self.event("routing_decision"))


routing_trace = ContextVar("routing_trace", default=None)


class DiagnosticPacketFilter(PacketFilter):
    """Observe the real Core dedup verdict, without prechecking or mutating it."""

    def is_duplicate(self, packet_hash):
        duplicate = super().is_duplicate(packet_hash)
        trace = routing_trace.get()
        if duplicate and trace is not None and trace.stage == "rx":
            trace.decision, trace.reason = "duplicate", "core_seen_cache_hit"
        return duplicate
