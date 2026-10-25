"""Core forwarding with application-owned task lifetime and backend selection."""
import asyncio
import hashlib
import time
from datetime import datetime, timezone, timedelta
from contextvars import ContextVar

from openhop_core.node.dispatcher import Dispatcher
from openhop_core.protocol.packet_utils import calculate_lora_airtime_ms, PathUtils
from openhop_core.protocol.constants import (
    PATH_HASH_COUNT_MASK, PAYLOAD_TYPE_TRACE, PAYLOAD_TYPE_ACK, ROUTE_TYPE_DIRECT,
    PAYLOAD_TYPE_MULTIPART,
)
from .diagnostics import RoutingTrace, routing_trace, DiagnosticPacketFilter, now

from .observer import record
from .radio import Reception, TxBlockedError
from .routing_policy import RoutingPolicy, PolicyInput
from .regions import RegionResolver
from .flood_guard import FloodGuard
from .local_services import LocalServices
from openhop_core.protocol.packet import Packet
from .validation import ValidationError, validate_raw, validate_packet, validate_forward_input

_ingress_generation = ContextVar("ingress_generation", default=None)
_ack_admission = ContextVar("ack_admission", default=None)


class AckForward(Packet):
    __slots__ = ("_ack_key", "_ack_receive_delay")

    @classmethod
    def wrap(cls, packet):
        result = cls()
        for slot in Packet.__slots__:
            if hasattr(packet, slot):
                setattr(result, slot, getattr(packet, slot))
        return result


class Backend:
    """Simulation has no reference to a TCP send callable."""

    def __init__(self, config, radio, emit):
        self.mode = config.mode
        self.radio = radio
        self.emit = emit
        self.closed = False
        self.callback = None
        for name in ("spreading_factor", "bandwidth", "coding_rate", "preamble_length"):
            setattr(self, name, getattr(config, name))

    def set_rx_callback(self, callback):
        self.callback = callback

    def receive(self, reception, item=None):
        trace_token = routing_trace.set(RoutingTrace(item or record(reception), self.mode))
        token = _ingress_generation.set(reception.generation)
        try:
            if not self.closed and self.callback is not None:
                self.callback(reception.data, reception.rssi, reception.snr)
        finally:
            _ingress_generation.reset(token)
            routing_trace.reset(trace_token)

    async def send(self, data):
        if self.closed or self.mode == "observe":
            raise TxBlockedError("Backend is closed or observe-only")
        generation = _ingress_generation.get()
        trace = routing_trace.get()
        try:
            validate_raw(data)
        except ValidationError as error:
            if trace is None:
                trace = RoutingTrace(record(Reception(now(), self.radio.radio_id, data, 0, 0)), self.mode)
            trace.tx_terminal = True
            self.emit(trace.event("tx_blocked", decision="tx_validation_failed", reason=error.reason))
            return None
        if not self.radio._receive_ready or generation != self.radio.generation:
            if trace is not None:
                trace.tx_terminal = True
                self.emit(trace.event("tx_cancelled", decision="policy_blocked",
                                      reason="connection_changed_or_unavailable"))
            return None  # never replay queued traffic across a reconnect
        item = record(Reception(now(),
                                self.radio.radio_id, data, 0, 0))
        started = now()
        item.update(event="tx_simulated" if self.mode == "simulate" else "tx_result",
                    mode=self.mode, tx_started_at=started)
        if trace is not None:
            item.update(rx_id=trace.received["rx_id"],
                        original_meshcore_id=trace.received["meshcore_id"],
                        rx_raw_sha256=trace.received["raw_sha256"],
                        rx_timestamp=trace.received["timestamp"],
                        received_hops=trace.received["path_hops"],
                        received_length=trace.received["length"],
                        planned_delay_ms=trace.planned.get("planned_delay_ms"),
                        appended_repeater_hash=trace.planned.get("appended_repeater_hash"))
        if trace is not None:
            item.update(trace.planned)
            self.emit(trace.event("tx_backend_called", tx_started_at=started,
                                  backend_called_at=started))
        backend_started = time.monotonic()
        if self.mode == "simulate":
            airtime = calculate_lora_airtime_ms(len(data), self.spreading_factor,
                                              self.bandwidth, self.coding_rate,
                                              self.preamble_length)
            # Occupy the upstream TX lock for the simulated on-air duration.
            await asyncio.sleep(airtime / 1000)
            result = {"airtime_ms": airtime}
        else:
            try:
                result = await self.radio.send(data)
            except Exception as error:
                # Core logs exception text even in DEBUG. Preserve the class,
                # never untrusted driver text (credentials or packet contents).
                raise RuntimeError(type(error).__name__) from None
        item.update(success=result is not None, timestamp=now(),
                    decision="simulated" if self.mode == "simulate" else "tx_confirmed" if result is not None else "unknown",
                    reason="simulated_airtime_completed" if self.mode == "simulate" else "modem_confirmed" if result is not None else "backend_no_confirmation")
        item["tx_completed_at"] = item["timestamp"]
        item["backend_elapsed_ms"] = (time.monotonic() - backend_started) * 1000
        item["modem_response"] = ("not_applicable_simulation" if self.mode == "simulate"
                                  else "driver_returned_metadata" if result is not None
                                  else "driver_returned_no_metadata")
        if isinstance(result, dict):
            # Only known scalar/list metadata; never include arbitrary driver data.
            for key in ("airtime_ms", "lbt_attempts", "lbt_backoff_delays_ms", "lbt_channel_busy"):
                if key in result:
                    item[key] = result[key]
        if trace is not None:
            trace.tx_terminal = True
        self.emit(item)
        return result


class ManagedDispatcher(Dispatcher):
    """Core routing/timing/dedup with lifecycle, diagnostics and validation gates."""

    def __init__(self, backend, identity, config):
        self.closed = False
        self.tasks = set()
        self.forward_tasks = set()
        self.flood_guard = FloodGuard()
        self.ack_config = config.ack
        self.pending_acks = set()
        self.repeater_id = config.name
        self.region_resolver = RegionResolver(config.regions) if config.regions is not None else None
        self.routing_policy = RoutingPolicy(config.routing_policy, **(
            {"scope_resolver": self.region_resolver} if self.region_resolver is not None else {}))
        super().__init__(backend, log_fn=lambda message: None, packet_filter=DiagnosticPacketFilter())
        self.local_identity = identity
        self.rx_delay_base = config.rx_delay_base
        self.airtime_budget_factor = config.airtime_budget_factor
        self.set_client_repeat_enabled(True)
        self.local_services = LocalServices(self, config)

    def _log(self, message):
        # Core ignores log_fn for its per-packet messages and logs at INFO.
        # These are diagnostic traces, never production lifecycle output.
        self._logger.debug(message)

    async def _managed(self, method, *args, **kwargs):
        if self.closed:
            return
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            return await method(*args, **kwargs)
        finally:
            self.tasks.discard(task)

    async def _process_received_packet(self, data, rssi=None, snr=None, **kwargs):
        trace = routing_trace.get() or RoutingTrace(record(Reception(
            now(), self.radio.radio.radio_id, data, rssi or 0, snr or 0)), self.radio.mode)
        trace_token = routing_trace.set(trace)
        core_completed = False
        generation = _ingress_generation.get()
        token = _ingress_generation.set(
            self.radio.radio.generation if generation is None else generation)
        try:
            if self.closed or (generation is not None and generation != self.radio.radio.generation):
                trace.decision, trace.reason = "policy_blocked", "closed_or_stale_reception"
                return
            if trace.received["valid"] and trace.received["packet_type"] == 7:
                pkt = Packet()
                pkt.read_from(data)
                if await self.local_services.anonymous.receive(pkt, trace.received["rx_id"]):
                    trace.decision, trace.reason = "not_forwardable", "local_anon_request"
                    return
            if trace.received["valid"] and trace.received["packet_type"] == 11:
                pkt = Packet()
                pkt.read_from(data)
                if pkt.payload and pkt.payload[0] & 0xf0 == 0x80:
                    reason = await self.local_services.discover(pkt, snr, rssi, trace.received["rx_id"])
                    if reason == "invalid_request":
                        self._validation_blocked(ValidationError("control_zero_hop_only"))
                    else:
                        trace.decision, trace.reason = "not_forwardable", "local_discover_request"
                    return
            if trace.received["valid"] and trace.received["routing_mode"] in (0, 1):
                pkt = Packet()
                pkt.read_from(data)
                if self._flood_loop_blocked(pkt, trace):
                    return
            if not trace.received["valid"]:
                trace.decision, trace.reason = "invalid_packet", "core_parser_rejected"
            elif not self._client_repeat_enabled:
                trace.decision, trace.reason = "policy_blocked", "core_repeat_disabled"
            # Region rejection precedes Core Seen insertion: a denied transport
            # variant must not poison dedup for a permitted copy of the same payload.
            if (self.region_resolver is not None and self.routing_policy.config.mode != "disabled"
                    and trace.received["valid"] and self._client_repeat_enabled):
                pkt = Packet()
                if pkt.read_from(data):
                    try:
                        validate_forward_input(pkt, self_public_key=self.local_identity.get_public_key()
                                               if self.local_identity else None)
                    except ValidationError as error:
                        self._validation_blocked(error)
                        return
                    if self._policy_blocked(pkt, trace):
                        return
            await self._managed(super()._process_received_packet, data, rssi, snr, **kwargs)
            core_completed = True
        except asyncio.CancelledError:
            trace.decision, trace.reason = "policy_blocked", "processing_cancelled"
            raise
        except Exception as error:
            # Exception class only: third-party messages may contain payload data.
            trace.decision, trace.reason = "internal_error", type(error).__name__
        finally:
            if not core_completed:
                self._release_flood(trace)
            try:
                trace.emit_decision(self.radio.emit)
            finally:
                _ingress_generation.reset(token)
                routing_trace.reset(trace_token)

    def _validation_blocked(self, error):
        trace = routing_trace.get()
        decision = "path_limit" if error.reason == "path_limit" else "tx_validation_failed"
        if trace is not None:
            trace.decision, trace.reason = decision, error.reason
            trace.tx_terminal = True
            self.radio.emit(trace.event("tx_blocked"))
        else:
            self.radio.emit(dict(event="tx_blocked", timestamp=now(),
                                 radio_id=self.radio.radio.radio_id, mode=self.radio.mode,
                                 decision=decision, reason=error.reason))

    def _policy_blocked(self, pkt, trace):
        if trace is not None and trace.policy_evaluated:
            return trace.planned.get("policy_enforced", False)
        policy = self.routing_policy
        if policy.config.mode != "disabled":
            context = PolicyInput(pkt.get_route_type(), pkt.get_payload_type(),
                pkt.get_path_hash_count(), tuple(pkt.transport_codes),
                trace.received["rx_id"] if trace else None, self.radio.radio.radio_id,
                packet_bytes=pkt.write_to())
            verdict = policy.evaluate(context)
            enforced = policy.config.mode == "enforce" and not verdict.allowed
            fields = dict(policy_mode=policy.config.mode,
                policy_decision="allow" if verdict.allowed else "deny",
                policy_reason=verdict.reason, policy_enforced=enforced,
                applicable_limits=list(verdict.applicable_limits),
                exceeded_limits=list(verdict.exceeded_limits),
                policy_limits={name: getattr(policy.config, name) for name in verdict.applicable_limits},
                scope_transport_kind=verdict.scope.transport_kind,
                scope_region_status=verdict.scope.region_status, scope_region_id=verdict.scope.region_id,
                scope_region_name=verdict.scope.region_name, scope_reason=verdict.scope.reason,
                scope_allowed=verdict.scope.allowed, scope_matches=list(verdict.scope.matched_regions),
                transport_codes=list(pkt.transport_codes) if pkt.has_transport_codes() else [],
                repeater_id=self.repeater_id)
            if trace is not None:
                trace.policy_evaluated = True
                trace.planned.update(fields)
                self.radio.emit(trace.event("routing_policy", **fields))
            if enforced:
                if trace is not None:
                    trace.decision, trace.reason = "policy_blocked", verdict.reason
                return True
        return False

    def _release_flood(self, trace):
        if trace is not None and trace.flood_reservation is not None:
            self.flood_guard.release(trace.flood_reservation, trace)
            trace.flood_reservation = None

    def _flood_loop_blocked(self, pkt, trace):
        if not pkt.is_route_flood() or self.local_identity is None:
            return False
        try:
            fields = self.flood_guard.inspect_path(pkt, self.local_identity.get_public_key())
        except ValueError:
            if trace is not None:
                trace.decision, trace.reason = "path_limit", "invalid_flood_path"
            return True
        if trace is not None:
            trace.planned.update(fields, repeater_id=self.repeater_id)
        if fields["loop_match_count"]:
            if trace is not None:
                trace.decision, trace.reason = "policy_blocked", "self_in_path"
            return True
        return False

    def _build_direct_forward(self, pkt, self_key):
        forward = super()._build_direct_forward(pkt, self_key)
        if forward is None or pkt.get_payload_type() not in (PAYLOAD_TYPE_ACK, PAYLOAD_TYPE_MULTIPART):
            return forward
        forward = AckForward.wrap(forward)
        multipart = pkt.get_payload_type() == PAYLOAD_TYPE_MULTIPART
        # Preserve every embedded ACK byte, including six-byte DM extensions.
        payload = bytes(pkt.payload[1:] if multipart else pkt.payload)
        key = hashlib.sha256(bytes([PAYLOAD_TYPE_ACK]) + payload).hexdigest()[:16]
        trace = routing_trace.get()
        # Reserve across the whole sequence (even if airtime admission takes
        # longer than Core's seen TTL). No second sequence from its final ACK.
        duplicate = key in self.pending_acks
        if multipart:
            duplicate = duplicate or self.packet_filter.is_duplicate(key)
        if duplicate:
            if trace is not None:
                trace.decision, trace.reason = "duplicate", "ack_sequence_seen"
            return None
        if len(self.pending_acks) >= 256:
            if trace is not None:
                trace.decision, trace.reason = "policy_blocked", "ack_queue_capacity"
            return None
        forward.header = (PAYLOAD_TYPE_ACK << 2) | ROUTE_TYPE_DIRECT
        forward.transport_codes = [0, 0]
        forward.payload = bytearray(payload)
        forward.payload_len = len(payload)
        forward._ack_key = key
        # The wire has no spacing field: receive timing stays the firmware's
        # 300ms, regardless of our locally configured transmit spacing.
        forward._ack_receive_delay = ((pkt.payload[0] >> 4) + 1) * 300 if multipart else 0
        self.packet_filter.track_packet(key)
        self.pending_acks.add(key)
        return forward

    def _build_client_repeat_forward(self, pkt):
        try:
            validate_forward_input(pkt, self_public_key=self.local_identity.get_public_key()
                                   if self.local_identity else None)
        except ValidationError as error:
            self._validation_blocked(error)
            return None
        trace = routing_trace.get()
        if self._flood_loop_blocked(pkt, trace) or self._policy_blocked(pkt, trace):
            return None
        flood_key = None
        if pkt.is_route_flood() and trace is not None:
            flood_key = (_ingress_generation.get(), pkt.calculate_packet_hash().hex())
            reason = self.flood_guard.reason(flood_key)
            trace.planned.update(flood_pending_count=len(self.flood_guard.pending),
                                 flood_confirmed_count=len(self.flood_guard.confirmed),
                                 flood_confirmed_ttl_seconds=self.flood_guard.confirmed_ttl)
            if reason:
                trace.decision = "policy_blocked" if reason == "flood_pending_capacity" else "duplicate"
                trace.reason = reason
                return None
        forward = super()._build_client_repeat_forward(pkt)
        if forward is not None:
            try:
                validate_packet(forward)
            except ValidationError as error:
                self._validation_blocked(error)
                return None
        trace = routing_trace.get()
        if trace is None:
            return forward
        if forward is not None:
            if flood_key is not None:
                self.flood_guard.reserve(flood_key, trace)
                trace.flood_reservation = flood_key
            # Inspect the actual Core-built frame, never reconstruct a route.
            raw = forward.write_to()
            trace.decision, trace.reason = "forwarded", "core_forward_built"
            trace.planned.update(planned_hops=forward.get_path_hash_count(),
                                 planned_length=len(raw), planned_path_bytes=forward.get_path_byte_len(),
                                 planned_path_hex=bytes(forward.path).hex(),
                                 planned_raw_sha256=hashlib.sha256(raw).hexdigest(),
                                 planned_meshcore_id=forward.calculate_packet_hash().hex())
            if pkt.is_route_flood():
                trace.planned["appended_repeater_hash"] = bytes(forward.path[len(pkt.path):]).hex()
        elif trace.decision == "duplicate" or trace.reason == "ack_queue_capacity":
            pass
        elif pkt.is_route_flood() and self.local_identity is not None and PathUtils.is_path_at_max_hops(pkt.path_len):
            trace.decision = "hop_limit" if pkt.get_path_hash_count() == PATH_HASH_COUNT_MASK else "path_limit"
            trace.reason = "core_flood_path_capacity"
        elif self._is_transit_direct_not_next_hop(pkt):
            trace.decision, trace.reason = "not_forwardable", "core_direct_not_next_hop"
        elif pkt.is_route_direct() and not pkt.get_path_hash_count() and pkt.get_payload_type() != PAYLOAD_TYPE_TRACE:
            trace.decision, trace.reason = "not_forwardable", "core_direct_path_exhausted"
        else:
            trace.decision, trace.reason = "unknown", "core_builder_returned_none"
        return forward

    async def _dispatch(self, pkt):
        await super()._dispatch(pkt)
        trace = routing_trace.get()
        if trace is not None and pkt.is_route_flood() and pkt.is_marked_do_not_retransmit():
            trace.decision, trace.reason = "policy_blocked", "core_marked_do_not_retransmit"
            self._release_flood(trace)

    def _client_repeat_delay_ms(self, pkt):
        delay = super()._client_repeat_delay_ms(pkt) + getattr(pkt, "_ack_receive_delay", 0)
        trace = routing_trace.get()
        if trace is not None:
            trace.scheduled_monotonic = time.monotonic()
            scheduled = datetime.now(timezone.utc)
            trace.planned.update(planned_delay_ms=delay, scheduled_at=scheduled.isoformat(),
                                 planned_tx_at=(scheduled + timedelta(milliseconds=delay)).isoformat(),
                                 forward_queue_depth=len(self.forward_tasks))
            self.radio.emit(trace.event("tx_scheduled", reason="core_jitter_selected"))
        return delay

    async def _await_tx_budget(self, packet):
        trace = routing_trace.get()
        started = time.monotonic()
        try:
            return await super()._await_tx_budget(packet)
        finally:
            if trace is not None:
                trace.budget_wait_ms += (time.monotonic() - started) * 1000
                trace.planned["budget_wait_ms"] = trace.budget_wait_ms

    def _tx_budget_wait_s(self):
        # Observe the original result exactly once; do not add budget mutations.
        delay = super()._tx_budget_wait_s()
        trace = routing_trace.get()
        if trace is not None and delay > 0:
            self.radio.emit(trace.event("tx_budget_wait", budget_delay_ms=delay * 1000,
                                       budget_available_ms=self._tx_budget_ms,
                                       forward_queue_depth=len(self.forward_tasks),
                                       tx_lock_locked=self._tx_lock.locked()))
        return delay

    async def _transmit_locked(self, *args, **kwargs):
        admission = _ack_admission.get()
        if admission is not None:
            admission[0] = time.monotonic()
        trace = routing_trace.get()
        if trace is not None:
            current = time.monotonic()
            admission_ms = ((current - trace.admission_monotonic) * 1000
                            if trace.admission_monotonic is not None else None)
            queue_ms = ((current - trace.scheduled_monotonic) * 1000
                        if trace.scheduled_monotonic is not None else None)
            trace.planned.update(queue_wait_ms=queue_ms, admission_wait_ms=admission_ms,
                budget_wait_ms=trace.budget_wait_ms,
                lock_and_admission_overhead_ms=max(0, admission_ms - trace.budget_wait_ms)
                    if admission_ms is not None else None,
                forward_queue_depth=len(self.forward_tasks),
                admitted_at=now())
            self.radio.emit(trace.event("tx_admitted"))
        return await super()._transmit_locked(*args, **kwargs)

    async def send_packet(self, packet, **kwargs):
        trace = routing_trace.get()
        try:
            validate_packet(packet)
        except ValidationError as error:
            self._validation_blocked(error)
            return False
        if trace is not None:
            trace.admission_monotonic = time.monotonic()
            self.radio.emit(trace.event("tx_admission_wait", forward_queue_depth=len(self.forward_tasks),
                                       tx_lock_locked=self._tx_lock.locked()))
        try:
            result = await super().send_packet(packet, **kwargs)
            if result and packet.is_route_flood() and trace is not None and trace.flood_reservation is not None:
                self.flood_guard.transmitted(packet.calculate_packet_hash().hex())
        except Exception as error:
            if trace is not None:
                trace.tx_terminal = True
                self.radio.emit(trace.event("tx_failed", decision="internal_error",
                                           reason=type(error).__name__))
            raise
        if trace is not None and not trace.tx_terminal:
            trace.tx_terminal = True
            self.radio.emit(trace.event("tx_failed", decision="unknown",
                                       reason="core_send_returned_without_backend_result"))
        return result

    async def _transmit_ack_sequence(self, packet):
        trace = routing_trace.get()
        delay = self._client_repeat_delay_ms(packet)
        if trace is not None:
            trace.planned["planned_delay_ms"] = delay
        await asyncio.sleep(delay / 1000)
        due = time.monotonic()
        try:
            for remaining in range(self.ack_config.extra_transmissions, -1, -1):
                if self.closed or _ingress_generation.get() != self.radio.radio.generation:
                    break
                frame = self._copy_packet_for_forward(packet)
                if remaining:
                    frame.header = (PAYLOAD_TYPE_MULTIPART << 2) | ROUTE_TYPE_DIRECT
                    frame.payload = bytearray([(remaining << 4) | PAYLOAD_TYPE_ACK]) + frame.payload
                    frame.payload_len += 1
                    try:
                        validate_packet(frame)
                    except ValidationError:
                        # An ACK at maximum payload size still gets its normal
                        # final frame; adding the multipart byte cannot fit.
                        self.radio.emit(dict(event="ack_extra_skipped", reason="packet_size_limit"))
                        continue
                await asyncio.sleep(max(0, due - time.monotonic()))
                if trace is not None:
                    trace.tx_terminal = False
                    trace.planned.update(ack_kind="extra" if remaining else "normal",
                                         ack_remaining=remaining,
                                         planned_length=frame.get_raw_length(),
                                         planned_raw_sha256=hashlib.sha256(frame.write_to()).hexdigest(),
                                         planned_meshcore_id=frame.calculate_packet_hash().hex())
                admission = [time.monotonic()]
                token = _ack_admission.set(admission)
                try:
                    await self.send_packet(frame, wait_for_ack=False)
                except Exception:
                    # send_packet already reports the safe exception class.
                    # A failed redundant frame must not suppress the final ACK.
                    pass
                finally:
                    _ack_admission.reset(token)
                # No catch-up burst after queue/budget stalls; no lock held
                # during spacing. Failed sends do not create retries.
                due = admission[0] + self.ack_config.spacing_ms / 1000
        finally:
            self.packet_filter.track_packet(packet._ack_key)

    async def _client_repeat_transmit(self, *args, **kwargs):
        trace = routing_trace.get()
        if trace is not None:
            trace.stage = "tx"
        task = asyncio.current_task()
        self.forward_tasks.add(task)
        cancelled = False
        try:
            if args and hasattr(args[0], "_ack_key"):
                return await self._managed(self._transmit_ack_sequence, args[0])
            return await self._managed(super()._client_repeat_transmit, *args, **kwargs)
        except asyncio.CancelledError:
            cancelled = True
            raise
        finally:
            self.forward_tasks.discard(task)
            if args and hasattr(args[0], "_ack_key"):
                self.pending_acks.discard(args[0]._ack_key)
            self._release_flood(trace)
            if trace is not None and not trace.tx_terminal:
                trace.tx_terminal = True
                if self.closed or cancelled:
                    self.radio.emit(trace.event("tx_cancelled", decision="policy_blocked",
                                               reason="dispatcher_closed" if self.closed else "task_cancelled"))
                else:
                    # Core may have swallowed an exception; do not invent its cause.
                    self.radio.emit(trace.event("tx_failed", decision="unknown",
                                               reason="core_transmit_ended_without_result"))

    async def send_local_packet(self, packet, generation):
        # A local response has its own packet identity, not a forwarding trace.
        trace_token = routing_trace.set(None)
        generation_token = _ingress_generation.set(generation)
        try:
            return await self.send_packet(packet, wait_for_ack=False)
        finally:
            _ingress_generation.reset(generation_token)
            routing_trace.reset(trace_token)

    async def close(self):
        self.closed = True
        await self.local_services.close()
        self.radio.closed = True
        await self.stop()
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.flood_guard.pending.clear()
        self.pending_acks.clear()
