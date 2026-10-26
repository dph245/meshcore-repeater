"""Observer-compatible MQTT, isolated from the radio event loop by a bounded queue."""
from .config_errors import ConfigurationError
from dataclasses import dataclass
from datetime import datetime, timezone
from importlib.metadata import version
import base64
import json
import logging
import math
import os
import queue
import threading
import time

LOG = logging.getLogger(__name__)


@dataclass(frozen=True)
class MQTTConfig:
    enabled: bool = False
    host: str = ""
    port: int = 1883
    transport: str = "tcp"
    tls: bool = False
    username_env: str = "MQTT_USERNAME"
    password_env: str = "MQTT_PASSWORD"
    topic: str = "meshcore/XXX/{public_key}"
    client_id: str = "repeater-{public_key}"
    queue_size: int = 256
    max_age: float = 60.0
    websocket_path: str = "/mqtt"
    auth: str = "environment"
    jwt_audience: str = ""
    jwt_lifetime: int = 86400
    keepalive: int = 30

    def __post_init__(self):
        for name in ("enabled", "tls"):
            value = getattr(self, name)
            if type(value) is not bool:
                raise ConfigurationError(f"mqtt.{name}: expected boolean")
        for name in ("host", "username_env", "password_env", "topic", "client_id", "websocket_path", "jwt_audience"):
            value = getattr(self, name)
            if not isinstance(value, str) or any(ord(c) < 32 for c in value):
                raise ConfigurationError(f"mqtt.{name}: expected text without control characters")
        if self.enabled and not self.host.strip():
            raise ConfigurationError("mqtt.host: required when MQTT is enabled")
        if self.auth not in ("environment", "jwt"):
            raise ConfigurationError("mqtt.auth: expected environment or jwt")
        if self.auth == "jwt" and (not self.jwt_audience.strip() or not self.tls):
            raise ConfigurationError("mqtt: JWT requires jwt_audience and TLS")
        if not self.websocket_path.startswith("/"):
            raise ConfigurationError("mqtt.websocket_path: expected absolute path")
        for name, low, high in (("jwt_lifetime", 600, 86400), ("keepalive", 10, 120)):
            value = getattr(self, name)
            if type(value) is not int or not low <= value <= high:
                raise ConfigurationError(f"mqtt.{name}: expected integer {low}..{high}")
        if self.transport not in ("tcp", "websockets"):
            raise ConfigurationError("mqtt.transport: expected tcp or websockets")
        if type(self.port) is not int or not 1 <= self.port <= 65535:
            raise ConfigurationError("mqtt.port: expected integer 1..65535")
        if type(self.queue_size) is not int or not 1 <= self.queue_size <= 65536:
            raise ConfigurationError("mqtt.queue_size: expected integer 1..65536")
        if type(self.max_age) not in (float, int) or not math.isfinite(self.max_age) or not 1 <= self.max_age <= 300:
            raise ConfigurationError("mqtt.max_age: expected number 1..300")
        for value in (self.topic, self.client_id):
            if "{public_key}" not in value or any(c in value.replace("{public_key}", "") for c in "{}+#"):
                raise ConfigurationError("MQTT topic and client_id must contain {public_key}, without other placeholders or wildcards")
        if self.topic.endswith("/") or len(self.topic.encode()) > 512 or len(self.client_id.encode()) > 128:
            raise ConfigurationError("Invalid MQTT topic or client_id length")


def observer_metadata(radio_config):
    software_version = version("meshcore-repeater")
    metadata = dict(model="meshcore-repeater", firmware_version=software_version,
                    client_version="meshcore-repeater/" + software_version)
    if radio_config is not None:
        # Observer wire format: MHz, kHz, SF, CR. Configured values, no readback.
        metadata["radio"] = (f"{radio_config.frequency_hz / 1e6:.6f},"
                             f"{radio_config.bandwidth_hz / 1e3:.1f},"
                             f"{radio_config.spreading_factor},{radio_config.coding_rate}")
    return metadata


def rx_message(rx, name, public_key, meshcore_id):
    # No parsing, reconstruction, filtering or deduplication of the packet.
    message = dict(origin=name, origin_id=public_key, timestamp=rx.timestamp,
                type="PACKET", direction="rx", raw=rx.data.hex().upper(),
                SNR=f"{rx.snr:.1f}", RSSI=str(rx.rssi))
    if meshcore_id is not None:
        # MeshCore firmware MAX_HASH_SIZE=8; OpenHop exposes the full SHA-256.
        # OnAir groups by this exact field, not by raw bytes or observer identity.
        message["hash"] = meshcore_id[:16].upper()
    return message


class Publisher:
    def __init__(self, config, name, public_key, *, client_factory=None, identity=None):
        self.config, self.name, self.public_key = config, name, public_key
        self.identity = identity
        self.status_metadata = None
        self.status_interval = 300.0
        self.token_expires_at = 0
        self.token_refresh_at = 0
        self.renewals = 0
        self.inflight_lost = 0
        self.topic = config.topic.replace("{public_key}", public_key)
        self.client_id = config.client_id.replace("{public_key}", public_key)
        self.queue = queue.Queue(maxsize=config.queue_size)
        self.stopping = threading.Event()
        self.thread = None
        self.dropped = 0
        self.expired = 0
        self.failures = 0
        self.published = 0
        self.connected = False
        self.connections = 0
        self.client_factory = client_factory or self._client

    def _client(self):
        import paho.mqtt.client as mqtt
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=self.client_id,
                             transport=self.config.transport, reconnect_on_failure=False)
        client.connect_timeout = 3.0
        client.max_queued_messages_set(1)
        client.max_inflight_messages_set(1)
        if self.config.transport == "websockets":
            client.ws_set_options(path=self.config.websocket_path)
        username = os.environ.get(self.config.username_env)
        password = os.environ.get(self.config.password_env)
        if self.config.auth == "jwt":
            username, password = self._credentials()
        if password and not username:
            raise ValueError("MQTT username missing")
        if username:
            client.username_pw_set(username, password)
        if self.config.tls:
            client.tls_set()  # system CA verification, including hostname
        return client

    def _credentials(self):
        if self.identity is None or self.identity.get_public_key().hex().upper() != self.public_key:
            raise ValueError("MQTT JWT identity mismatch")
        issued = int(time.time())
        if issued < 1735689600:
            raise ValueError("MQTT JWT requires a valid system clock")
        self.token_expires_at = issued + self.config.jwt_lifetime
        lifetime = self.config.jwt_lifetime - min(300, max(60, self.config.jwt_lifetime // 10))
        self.token_refresh_at = time.monotonic() + lifetime
        def encoded(value):
            raw = json.dumps(value, separators=(",", ":")).encode()
            return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
        # MeshCore JWT uses an uppercase HEX signature, not standard JWT base64.
        header = encoded(dict(alg="Ed25519", typ="JWT"))
        claims = encoded(dict(publicKey=self.public_key, aud=self.config.jwt_audience,
                              iat=issued, exp=self.token_expires_at, owner=self.public_key))
        signed = header + "." + claims
        token = signed + "." + self.identity.sign(signed.encode()).hex().upper()
        return "v1_" + self.public_key, token

    def _renewal_due(self):
        return self.config.auth == "jwt" and (
            time.monotonic() >= self.token_refresh_at or
            time.time() >= self.token_expires_at - min(300, max(60, self.config.jwt_lifetime // 10)))

    def start(self):
        LOG.info("MQTT client=%s starting", self.client_id)
        self.thread = threading.Thread(target=self._run, name="mqtt-observer", daemon=True)
        self.thread.start()

    def offer(self, leaf, payload, *, retain=False):
        if self.stopping.is_set():
            return
        try:
            self.queue.put_nowait((time.monotonic(), leaf, payload, retain))
        except queue.Full:
            self.dropped += 1  # logged by the worker, never by the RX callback

    def observe(self, rx, meshcore_id):
        # Store the immutable Reception; even hex/JSON serialization runs off-loop.
        self.offer("packets", (rx, meshcore_id))

    def _pump_until(self, client, condition):
        deadline = time.monotonic() + 5.0
        while not condition():
            if self.stopping.is_set() or time.monotonic() >= deadline:
                raise TimeoutError()
            if client.loop(timeout=0.1) != 0:
                raise ConnectionError()

    def _run(self):
        backoff = 1.0
        logged_drops = 0
        last_drop_log = 0.0
        while not self.stopping.is_set():
            client = None
            inflight = False
            renewing = False
            try:
                client = self.client_factory()
                client.connect(self.config.host, self.config.port, keepalive=self.config.keepalive)
                self._pump_until(client, client.is_connected)
                self.connected = True
                self.connections += 1
                LOG.info("MQTT client=%s connected", self.client_id)
                stable_since = time.monotonic()
                next_status = stable_since
                while not self.stopping.is_set():
                    if self._renewal_due():
                        self.renewals += 1
                        renewing = True
                        break
                    if self.dropped != logged_drops and time.monotonic() - last_drop_log >= 10:
                        logged_drops, last_drop_log = self.dropped, time.monotonic()
                        LOG.warning("MQTT queue losses=%d client=%s", logged_drops, self.client_id)
                    if time.monotonic() - stable_since >= 30:
                        backoff = 1.0
                    if client.loop(timeout=0.05) != 0:
                        raise ConnectionError()
                    if self.status_metadata is not None and time.monotonic() >= next_status:
                        leaf, retain = "status", True
                        payload = dict(status="online", timestamp=datetime.now(timezone.utc).isoformat(),
                                       origin=self.name, origin_id=self.public_key)
                        next_status = time.monotonic() + self.status_interval
                    else:
                        try:
                            created, leaf, payload, retain = self.queue.get_nowait()
                        except queue.Empty:
                            continue
                        if time.monotonic() - created > self.config.max_age:
                            self.expired += 1
                            continue
                    inflight = True
                    if leaf == "packets":
                        rx, meshcore_id = payload
                        payload = rx_message(rx, self.name, self.public_key, meshcore_id)
                    if leaf == "status" and self.status_metadata is not None:
                        # Also enrich noise updates: a retained update replaces the entire message.
                        payload = dict(payload, **self.status_metadata)
                    info = client.publish(self.topic + "/" + leaf,
                                          json.dumps(payload, allow_nan=False, separators=(",", ":")),
                                          qos=1, retain=retain)
                    if info.rc != 0:
                        raise ConnectionError()
                    self._pump_until(client, info.is_published)
                    self.published += 1
                    inflight = False
            except Exception:
                # Never print broker exception text: it may contain credentials.
                if not self.stopping.is_set():
                    self.failures += 1
                    LOG.warning("MQTT failure client=%s failures=%d queue_losses=%d expired=%d reconnect_in=%.0fs",
                                self.client_id, self.failures, self.dropped, self.expired, backoff)
            finally:
                if inflight:
                    self.inflight_lost += 1
                self.connected = False
                if client is not None:
                    try:
                        client.disconnect()
                        client.loop(timeout=0.01)
                    except Exception:
                        pass
            # Fresh client on reconnect discards unacknowledged internal messages.
            # At most queue_size entries plus one in-flight message exist.
            if renewing:
                backoff = 1.0
                continue
            self.stopping.wait(backoff)
            backoff = min(60.0, backoff * 2)
        LOG.info("MQTT stopped client=%s published=%d failures=%d queue_losses=%d expired=%d",
                 self.client_id, self.published, self.failures, self.dropped, self.expired)

    def close(self):
        self.stopping.set()
        if self.thread is not None:
            self.thread.join(timeout=6.0)
            if self.thread.is_alive():
                LOG.warning("MQTT worker still resolving/connecting; daemon will exit with process")
