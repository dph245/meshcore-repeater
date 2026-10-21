"""Core forwarding with application-owned task lifetime and backend selection."""
import asyncio
from contextvars import ContextVar
from datetime import datetime, timezone

from openhop_core.node.dispatcher import Dispatcher
from openhop_core.protocol.packet_utils import calculate_lora_airtime_ms

from .observer import record
from .radio import Reception, TxBlockedError

_ingress_generation = ContextVar("ingress_generation", default=None)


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

    def receive(self, reception):
        token = _ingress_generation.set(reception.generation)
        try:
            if not self.closed and self.callback is not None:
                self.callback(reception.data, reception.rssi, reception.snr)
        finally:
            _ingress_generation.reset(token)

    async def send(self, data):
        if self.closed or self.mode == "observe":
            raise TxBlockedError("Backend is closed or observe-only")
        generation = _ingress_generation.get()
        if not self.radio._receive_ready or generation != self.radio.generation:
            return None  # never replay queued traffic across a reconnect
        item = record(Reception(datetime.now(timezone.utc).isoformat(),
                                self.radio.radio_id, data, 0, 0))
        item.update(event="tx_simulated" if self.mode == "simulate" else "tx_result",
                    mode=self.mode)
        if self.mode == "simulate":
            airtime = calculate_lora_airtime_ms(len(data), self.spreading_factor,
                                              self.bandwidth, self.coding_rate,
                                              self.preamble_length)
            # Occupy the upstream TX lock for the simulated on-air duration.
            await asyncio.sleep(airtime / 1000)
            result = {"airtime_ms": airtime}
        else:
            result = await self.radio.send(data)
        item["success"] = result is not None
        self.emit(item)
        return result


class ManagedDispatcher(Dispatcher):
    """Lifecycle-only overrides; packet routing/timing/dedup stay upstream."""

    def __init__(self, backend, identity, config):
        self.closed = False
        self.tasks = set()
        super().__init__(backend, log_fn=lambda message: None)
        self.local_identity = identity
        self.rx_delay_base = config.rx_delay_base
        self.airtime_budget_factor = config.airtime_budget_factor
        self.set_client_repeat_enabled(True)

    async def _managed(self, method, *args, **kwargs):
        if self.closed:
            return
        task = asyncio.current_task()
        self.tasks.add(task)
        try:
            return await method(*args, **kwargs)
        finally:
            self.tasks.discard(task)

    async def _process_received_packet(self, *args, **kwargs):
        generation = _ingress_generation.get()
        if generation is not None and generation != self.radio.radio.generation:
            return
        token = _ingress_generation.set(
            self.radio.radio.generation if _ingress_generation.get() is None
            else _ingress_generation.get())
        try:
            return await self._managed(super()._process_received_packet, *args, **kwargs)
        finally:
            _ingress_generation.reset(token)

    async def _client_repeat_transmit(self, *args, **kwargs):
        return await self._managed(super()._client_repeat_transmit, *args, **kwargs)

    async def close(self):
        self.closed = True
        self.radio.closed = True
        await self.stop()
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
