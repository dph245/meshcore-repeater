"""Small, commit-pinned safety/metadata adapter around the upstream TCP driver."""
from .validation import validate_raw, ValidationError

from dataclasses import dataclass, field
from uuid import uuid4
from datetime import datetime, timezone
import logging
import socket
import struct
import time
import threading

from .rf import RFConfig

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
    forwarding_block_reason: str | None = None
    signal_rssi: int | None = None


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
                                bytes(payload[6:]), rssi, snr_x10 / 10.0, self.generation,
                                forwarding_block_reason="rf_configuration_in_progress"
                                if getattr(self, "_rf_configuring", False) else None,
                                signal_rssi=signal_rssi)
        if self._event_loop and not self._stop_event.is_set():
            self._event_loop.call_soon_threadsafe(self.on_receive, observation)

    def _close_sock(self):
        self.generation += 1
        self._receive_ready = False
        super()._close_sock()

    def noise_reading(self):
        from .noise import NoiseReading
        # Existing CMD_NOISE_RESP is only a cached int16: no validity or age.
        # Do not query it: _command_lock would also delay CAD/TX on timeout.
        reason = "unsupported_measurement_metadata"
        if not self._receive_ready or getattr(self, "_rf_configuring", False):
            reason = "radio_not_ready"
        elif self._tx_lock.locked():
            reason = "radio_busy"
        return NoiseReading(reason=reason)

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
    """Explicitly armed TX after a connection-specific RF startup handshake."""

    def __init__(self, *, allow_rf_tx=False, rf_config=None, on_rf_state=None, on_tx_state=None, **kwargs):
        if allow_rf_tx is not True:
            raise TxBlockedError("Repeater radio requires explicit RF TX authorization")
        if not isinstance(rf_config, RFConfig):
            raise ValueError("Repeater radio requires explicit RFConfig")
        rf_config.require_live()
        self.rf_config = rf_config
        self.on_rf_state = on_rf_state
        self.on_tx_state = on_tx_state
        self.rf_ready = False
        self._rf_command = None
        self._rf_configuring = False
        self._rf_lock = threading.RLock()
        self._rf_applied = None
        self._firmware = None
        for key, value in rf_config.driver_options().items():
            if key in kwargs and kwargs[key] != value:
                raise ValueError("Conflicting RF driver option: " + key)
            kwargs[key] = value
        self._tx_armed = True
        self._cad_clear = False
        self._sending_generation = None
        super().__init__(**kwargs)

    def _rf_state(self, reason):
        event = dict(event="rf_state", timestamp=datetime.now(timezone.utc).isoformat(),
                     radio_id=self.radio_id, generation=self.generation,
                     configured=self.rf_config.parameters(), applied=self._rf_applied,
                     verified=None, hardware_state="unknown", firmware=self._firmware,
                     rf_ready=self.rf_ready, reason=reason)
        if self.on_rf_state is not None:
            self.on_rf_state(event)
        else:
            LOG.info("RF state: %s", event)

    def _rf_exchange(self, command, payload, expected):
        from openhop_core.hardware.protocol_constants import CMD_ERROR
        frame = build_frame(command, payload)
        self._rf_command = frame
        try:
            self._sock_write(frame)
        finally:
            self._rf_command = None
        deadline = time.monotonic() + 3.0
        while not self._stop_event.is_set() and time.monotonic() < deadline:
            response = self._read_frame_sync(timeout=max(0.05, deadline - time.monotonic()))
            if response:
                if response[0] == expected:
                    return response[1]
                if response[0] == CMD_ERROR:
                    raise ValueError("modem_rejected_rf_command")
                # Preserve RX diagnostics but snapshot a block reason before
                # queuing the callback: it may run after the handshake finishes.
                if response[0] == CMD_RX_PACKET:
                    self._dispatch_frame(*response)
        raise ValueError("rf_response_timeout")

    def _apply_config_sync(self):
        from openhop_core.hardware.protocol_constants import (
            CMD_GET_VERSION, CMD_VERSION_RESP, CMD_SET_CONFIG, CMD_GET_CONFIG, CMD_CONFIG_RESP,
        )
        generation = self.generation
        self.rf_ready = self._receive_ready = self._cad_clear = False
        self._rf_applied = self._firmware = None
        self._rf_state("checking")
        self._rf_configuring = True
        try:
            version = self._rf_exchange(CMD_GET_VERSION, b"", CMD_VERSION_RESP)
            if version != self.rf_config.expected_firmware.encode("ascii"):
                raise ValueError("unexpected_modem_firmware")
            self._firmware = self.rf_config.expected_firmware
            desired = self.rf_config.wire_bytes()
            if self._rf_exchange(CMD_SET_CONFIG, desired, CMD_CONFIG_RESP) != desired:
                raise ValueError("set_config_ack_mismatch")
            self._rf_applied = self.rf_config.parameters()
            self._rf_state("firmware_apply_acknowledged")
            if self._rf_exchange(CMD_GET_CONFIG, b"", CMD_CONFIG_RESP) != desired:
                raise ValueError("get_config_echo_mismatch")
            if self._rf_exchange(CMD_RX_START, b"", CMD_RX_STARTED) != b"":
                raise ValueError("invalid_rx_start_ack")
            with self._rf_lock:
                if not self._tx_armed or self._stop_event.is_set():
                    raise ValueError("radio_stopping")
                if generation != self.generation or self._sock is None:
                    raise ValueError("rf_connection_changed")
                self.rf_ready = self._receive_ready = True
            self._rf_state("firmware_confirmed_hardware_unverified")
            return True
        except (ValueError, OSError) as error:
            self.rf_ready = self._receive_ready = False
            # Never log arbitrary modem response bytes or credentials.
            reason = str(error) if isinstance(error, ValueError) else "rf_transport_error"
            self._rf_state(reason)
            return False
        finally:
            self._rf_configuring = False

    def _close_sock(self):
        with self._rf_lock:
            self.rf_ready = self._cad_clear = False
            self._rf_applied = self._firmware = None
            super()._close_sock()
            self._rf_state("connection_closed")

    def disarm(self):
        with self._rf_lock:
            self._tx_armed = False
            self.rf_ready = False

    async def send(self, data):
        if not self._tx_armed or not self._receive_ready or not self.rf_ready:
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

    def _tx_state(self, event, **fields):
        from .diagnostics import routing_trace
        trace = routing_trace.get()
        if trace is not None and self.on_tx_state is not None:
            self.on_tx_state(trace.event(event, **fields))

    async def _send_command(self, cmd, payload=b"", expect_cmd=None, timeout=5.0):
        from openhop_core.hardware.protocol_constants import CMD_TX_REQUEST, CMD_CAD_REQUEST
        started = time.monotonic()
        response = None
        error_type = None
        try:
            response = await super()._send_command(cmd, payload, expect_cmd, timeout)
            return response
        except BaseException as error:
            error_type = type(error).__name__
            raise
        finally:
            if cmd in (CMD_TX_REQUEST, CMD_CAD_REQUEST, CMD_RX_START):
                self._tx_state("tx_modem_response", command=cmd, expected_response=expect_cmd,
                    response_received=response is not None,
                    response_length=len(response) if response is not None else None,
                    command_elapsed_ms=(time.monotonic() - started) * 1000,
                    modem_error_code=self._last_modem_error if cmd == CMD_TX_REQUEST else None,
                    command_exception=error_type,
                    modem_response_at=datetime.now(timezone.utc).isoformat())

    async def _perform_cad(self, timeout=1.0):
        from openhop_core.hardware.protocol_constants import CMD_CAD_REQUEST, CMD_CAD_RESP
        self._cad_clear = False
        response = await self._send_command(CMD_CAD_REQUEST, b"", CMD_CAD_RESP, timeout=timeout)
        self._cad_clear = response == b"\x00"
        return not self._cad_clear

    def _sock_write(self, data):
        with self._rf_lock:
            return self._guarded_write(data)

    def _guarded_write(self, data):
        if self._rf_configuring and self._rf_command is not None and data == self._rf_command:
            from openhop_core.hardware.protocol_constants import CMD_GET_VERSION, CMD_SET_CONFIG, CMD_GET_CONFIG
            allowed = {CMD_GET_VERSION: b"", CMD_SET_CONFIG: self.rf_config.wire_bytes(),
                       CMD_GET_CONFIG: b"", CMD_RX_START: b""}
            if len(data) < 6 or data[1] not in allowed or data != build_frame(data[1], allowed[data[1]]):
                raise TxBlockedError("Invalid RF handshake command")
            if self._stop_event.is_set() or not self._tx_armed:
                raise TxBlockedError("RF configuration while stopping")
            return TCPLoRaRadio._sock_write(self, data)
        from openhop_core.hardware.protocol_constants import CMD_TX_REQUEST, CMD_CAD_REQUEST
        if len(data) >= 6 and data[1] in (CMD_TX_REQUEST, CMD_CAD_REQUEST):
            cmd, payload = data[1], data[4:-2]
            if (not self._tx_armed or not self._receive_ready or not self.rf_ready or self._stop_event.is_set()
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
            result = TCPLoRaRadio._sock_write(self, data)
            if cmd == CMD_TX_REQUEST:
                self._tx_state("tx_request_written", tx_request_written_at=datetime.now(timezone.utc).isoformat(),
                               generation=self.generation)
            return result
        return super()._sock_write(data)

    def cleanup(self):
        self.disarm()
        super().cleanup()
