"""Small, commit-pinned safety/metadata adapter around the upstream TCP driver."""
from .validation import validate_raw, ValidationError

from dataclasses import dataclass, field
from uuid import uuid4
from datetime import datetime, timezone
import logging
import socket
import struct
import time

from openhop_core.hardware.tcp_radio import TCPLoRaRadio
from openhop_core.hardware.protocol_constants import (
    CMD_AUTH, CMD_PING, CMD_PONG, CMD_RX_START, CMD_RX_STARTED, CMD_RX_PACKET,
    build_frame,
)

LOG = logging.getLogger(__name__)


class TxBlockedError(RuntimeError):
    """A command outside the receive-only allowlist was attempted."""


@dataclass(frozen=True)
class Reception:
    timestamp: str
    radio_id: str
    data: bytes
    rssi: int
    snr: float
    generation: int | None = None
    rx_id: str = field(default_factory=lambda: uuid4().hex)


class RxOnlyRadio(TCPLoRaRadio):
    def __init__(self, *, radio_id, on_receive, **kwargs):
        super().__init__(**kwargs)
        self._receive_ready = False
        self.generation = 0
        self.radio_id = radio_id
        self.on_receive = on_receive

    async def send(self, data):
        raise TxBlockedError("RF transmission is disabled")

    def _sock_write(self, data):
        # Validate ONE complete canonical frame, not merely the command byte.
        # This also prevents an allowed prefix hiding a second TX frame.
        if len(data) < 6:
            raise TxBlockedError("Malformed outbound modem frame")
        cmd = data[1]
        payload = data[4:-2]
        if (cmd not in (CMD_AUTH, CMD_PING, CMD_RX_START)
                or data != build_frame(cmd, payload)
                or (cmd != CMD_AUTH and payload)
                or (cmd == CMD_AUTH and payload != self.token.encode("utf-8"))):
            raise TxBlockedError("Outbound modem command is forbidden in RX-only mode")
        if self._stop_event.is_set():
            raise ConnectionError("Radio is stopping")
        super()._sock_write(data)

    def _apply_config_sync(self):
        # begin() and every reconnect call this hook. Keep existing RF settings.
        self._sock_write(build_frame(CMD_RX_START))
        deadline = time.monotonic() + 3.0
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            response = self._read_frame_sync(timeout=max(0.05, deadline - time.monotonic()))
            if response:
                if response[0] == CMD_RX_STARTED:
                    self._receive_ready = True
                    return True
                self._dispatch_frame(*response)
        return False

    def _dispatch_frame(self, cmd, payload):
        if cmd != CMD_RX_PACKET:
            return super()._dispatch_frame(cmd, payload)
        if len(payload) < 6:
            LOG.warning("radio=%s malformed RX envelope length=%d", self.radio_id, len(payload))
            return
        # The upstream driver schedules data alone, then exposes mutable last_*
        # values. Snapshot the modem envelope before scheduling onto asyncio.
        rssi, snr_x10, signal_rssi = struct.unpack("<hhh", payload[:6])
        self.last_rssi, self.last_snr = rssi, snr_x10 / 10.0
        self.last_signal_rssi = signal_rssi
        self._rx_count += 1
        observation = Reception(datetime.now(timezone.utc).isoformat(), self.radio_id,
                                bytes(payload[6:]), rssi, snr_x10 / 10.0, self.generation)
        if self._event_loop and not self._stop_event.is_set():
            self._event_loop.call_soon_threadsafe(self.on_receive, observation)

    def _close_sock(self):
        self.generation += 1
        self._receive_ready = False
        super()._close_sock()

    async def heartbeat(self):
        if not self._receive_ready:
            return
        response = await self._send_command(CMD_PING, b"", CMD_PONG, timeout=3.0)
        if response is None and not self._stop_event.is_set():
            LOG.warning("radio=%s heartbeat failed; reconnecting", self.radio_id)
            self._close_sock()

    def cleanup(self):
        self._stop_event.set()
        sock = self._sock
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._close_sock()
        worker = self._rx_thread
        if worker and worker.is_alive():
            # A connect already underway may complete after close; the write
            # guard refuses any subsequent handshake once stop is set.
            worker.join(timeout=self.connect_timeout + 7.0)
            if worker.is_alive():
                raise RuntimeError("TCP RX worker did not stop")
        self._close_sock()
        self._initialized = False


class RepeaterRadio(RxOnlyRadio):
    """Explicitly armed TCP TX; configuration/reset commands remain forbidden."""

    def __init__(self, *, allow_rf_tx=False, **kwargs):
        if allow_rf_tx is not True:
            raise TxBlockedError("Repeater radio requires explicit RF TX authorization")
        self._tx_armed = True
        self._cad_clear = False
        self._sending_generation = None
        super().__init__(**kwargs)

    def disarm(self):
        self._tx_armed = False

    async def send(self, data):
        if not self._tx_armed or not self._receive_ready:
            raise TxBlockedError("RF TX is disarmed or disconnected")
        try:
            validate_raw(data)
        except ValidationError as error:
            raise TxBlockedError("TX validation failed: " + error.reason) from None
        self._sending_generation = self.generation
        try:
            return await TCPLoRaRadio.send(self, data)
        finally:
            self._sending_generation = None
            self._cad_clear = False

    async def _perform_cad(self, timeout=1.0):
        from openhop_core.hardware.protocol_constants import CMD_CAD_REQUEST, CMD_CAD_RESP
        self._cad_clear = False
        response = await self._send_command(CMD_CAD_REQUEST, b"", CMD_CAD_RESP, timeout=timeout)
        self._cad_clear = response == b"\x00"
        return not self._cad_clear

    def _sock_write(self, data):
        from openhop_core.hardware.protocol_constants import CMD_TX_REQUEST, CMD_CAD_REQUEST
        if len(data) >= 6 and data[1] in (CMD_TX_REQUEST, CMD_CAD_REQUEST):
            cmd, payload = data[1], data[4:-2]
            if (not self._tx_armed or not self._receive_ready or self._stop_event.is_set()
                    or data != build_frame(cmd, payload)
                    or (cmd == CMD_CAD_REQUEST and payload)
                    or (cmd == CMD_TX_REQUEST and not 1 <= len(payload) <= 255)):
                raise TxBlockedError("Invalid or disarmed RF command")
            if cmd == CMD_TX_REQUEST:
                try:
                    validate_raw(payload)
                except ValidationError as error:
                    raise TxBlockedError("TX validation failed: " + error.reason) from None
                if not self._cad_clear or self._sending_generation != self.generation:
                    raise TxBlockedError("TX requires clear CAD on the current connection")
                self._cad_clear = False
            return TCPLoRaRadio._sock_write(self, data)
        return super()._sock_write(data)

    def cleanup(self):
        self.disarm()
        super().cleanup()
