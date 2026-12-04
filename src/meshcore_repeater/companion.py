"""Optional connection-only companion; deliberately has no radio or RX access."""
import asyncio
import logging

from openhop_core.companion import CompanionBridge, CompanionFrameServer
from openhop_core.companion.constants import (
    CMD_APP_START, CMD_DEVICE_QUERY, CMD_GET_DEVICE_TIME, CMD_EXPORT_PRIVATE_KEY,
    ERR_CODE_ILLEGAL_ARG, ERR_CODE_UNSUPPORTED_CMD, RESP_CODE_DEVICE_INFO, RESP_CODE_DISABLED,
)

from .identity import load_identity

logger = logging.getLogger(__name__)
CONNECTION_PROTOCOL_VERSION = 13


async def reject_tx(*args, **kwargs):
    """Deny every bridge TX source, including internal/automatic replies."""
    return False


class ConnectionFrameServer(CompanionFrameServer):
    """Core framing/encoders with a closed command allowlist and one client."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._cmd_handlers = {
            CMD_APP_START: self._cmd_app_start,
            CMD_DEVICE_QUERY: self._cmd_device_query,
            CMD_GET_DEVICE_TIME: self._cmd_get_device_time,
            CMD_EXPORT_PRIVATE_KEY: self._disabled_export,
        }
        self._occupied = False
        self._closing = False
        self._clients = set()

    async def _disabled_export(self, data):
        self._write_frame(bytes([RESP_CODE_DISABLED]))

    def _write_frame(self, data: bytes) -> None:
        # Core v14 advertises local CLI support. This endpoint keeps its v13
        # handshake and existing command allowlist while reusing Core's encoder.
        if len(data) >= 2 and data[0] == RESP_CODE_DEVICE_INFO:
            data = data[:1] + bytes([CONNECTION_PROTOCOL_VERSION]) + data[2:]
        super()._write_frame(data)

    async def _handle_cmd(self, payload):
        if payload and payload[0] not in self._cmd_handlers:
            self._write_err(ERR_CODE_UNSUPPORTED_CMD)
        elif payload and payload[0] == CMD_DEVICE_QUERY and len(payload) < 2:
            self._write_err(ERR_CODE_ILLEGAL_ARG)
        else:
            await super()._handle_cmd(payload)

    async def _handle_client(self, reader, writer):
        # No await between checking and reserving the slot. Never evict an
        # active session, and never let stale cleanup touch a replacement.
        if self._closing or self._occupied:
            writer.close()
            return
        self._occupied = True
        task = asyncio.current_task()
        self._clients.add(task)
        self._app_target_ver = 0
        try:
            await super()._handle_client(reader, writer)
        finally:
            # Core normally closes from its writer task. A malformed first
            # frame can finish before that task ever starts, so its finally
            # block is not guaranteed to run.
            writer.close()
            self._clients.discard(task)
            self._occupied = False

    async def stop(self):
        self._closing = True
        if self._server is not None:
            self._server.close()
        # Python 3.13 Server.wait_closed() also waits for active connections:
        # close those before delegating to Core's server teardown.
        if self._client_writer is not None:
            self._client_writer.close()
        tasks = tuple(self._clients)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await super().stop()


class CompanionService:
    def __init__(self, bridge, server):
        self.bridge = bridge
        self.server = server

    async def stop(self):
        # A companion teardown error must not skip repeater/modem cleanup.
        for component in (self.server, self.bridge):
            try:
                await component.stop()
            except Exception as error:
                logger.error("Companion cleanup failed (%s)", type(error).__name__)


async def start_companion(config, repeater_identity):
    """Load an existing identity and start independently of repeater health."""
    options = config.companion
    if not options.enabled:
        return None
    service = None
    try:
        if config.radio is None:
            logger.error("Companion disabled: explicit [radio] settings required for SELF_INFO")
            return None
        identity = load_identity(options.identity_path)
        # Observe mode may not otherwise load the repeater identity. Do this
        # only inside the optional lifecycle, so errors remain isolated.
        if repeater_identity is None:
            repeater_identity = load_identity(config.identity_path)
        if identity.get_public_key() == repeater_identity.get_public_key():
            logger.error("Companion disabled: companion and repeater identities must differ")
            return None
        bridge = CompanionBridge(
            identity=identity, packet_injector=reject_tx, node_name=options.name,
            radio_config=config.radio.driver_options(),
            # RFConfig accepts only the audited Heltec V3 / SX1262 profile
            # with a maximum command power of 22 dBm; not a measured value.
            max_tx_power_getter=lambda: 22,
        )
        server = ConnectionFrameServer(
            bridge, identity.get_public_key()[:1].hex(),
            port=options.tcp_port, bind_address=options.bind_host,
            device_model="Virtual Companion (connection-only)",
            device_version="13.0 / 3k-A",
        )
        service = CompanionService(bridge, server)
        await bridge.start()
        await server.start()
        return service
    except asyncio.CancelledError:
        if service is not None:
            await service.stop()
        raise
    except Exception as error:
        # Never log arbitrary exception text: it may contain private paths/data.
        logger.error("Companion disabled: startup failed (%s); check identity files, "
                     "permissions and TCP bind address/port", type(error).__name__)
        if service is not None:
            await service.stop()
        return None
