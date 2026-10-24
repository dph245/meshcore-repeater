"""Commit-audited forwarding policy and final TX validation, not a router.

Reference rules and explicitly stricter safety choices: docs/live-tx-readiness.md.
All parsing, path coding, serialization and cryptography remain in openhop_core.
"""
import struct

from openhop_core.protocol import Packet, parse_advert_payload, is_self_advert
from openhop_core.protocol.constants import (
    MAX_ADVERT_DATA_SIZE, PATH_HASH_COUNT_MASK, PAYLOAD_TYPE_REQ,
    PAYLOAD_TYPE_RESPONSE, PAYLOAD_TYPE_TXT_MSG, PAYLOAD_TYPE_ACK,
    PAYLOAD_TYPE_ADVERT, PAYLOAD_TYPE_GRP_TXT, PAYLOAD_TYPE_GRP_DATA,
    PAYLOAD_TYPE_ANON_REQ, PAYLOAD_TYPE_PATH, PAYLOAD_TYPE_TRACE,
    PAYLOAD_TYPE_MULTIPART, PAYLOAD_TYPE_CONTROL,
)
from openhop_core.protocol.packet_utils import PathUtils
from openhop_core.hardware.protocol_constants import MAX_LORA_PAYLOAD
from openhop_core.node.handlers.advert import AdvertHandler


class ValidationError(ValueError):
    def __init__(self, reason):
        self.reason = reason
        super().__init__(reason)  # constant reason only, never packet/secret contents


_FLOOD_TYPES = {PAYLOAD_TYPE_REQ, PAYLOAD_TYPE_RESPONSE, PAYLOAD_TYPE_TXT_MSG,
                PAYLOAD_TYPE_ACK, PAYLOAD_TYPE_ADVERT, PAYLOAD_TYPE_GRP_TXT,
                PAYLOAD_TYPE_GRP_DATA, PAYLOAD_TYPE_ANON_REQ, PAYLOAD_TYPE_PATH}
_MINIMUM = {PAYLOAD_TYPE_REQ: 5, PAYLOAD_TYPE_RESPONSE: 5, PAYLOAD_TYPE_TXT_MSG: 5,
            PAYLOAD_TYPE_PATH: 5, PAYLOAD_TYPE_ACK: 4, PAYLOAD_TYPE_ADVERT: 100,
            PAYLOAD_TYPE_GRP_TXT: 4, PAYLOAD_TYPE_GRP_DATA: 4,
            PAYLOAD_TYPE_ANON_REQ: 36, PAYLOAD_TYPE_TRACE: 9, PAYLOAD_TYPE_CONTROL: 1}
_advert_verifier = AdvertHandler(log_fn=lambda message: None)


def validate_policy(packet, *, self_public_key=None):
    """Validate supported forwarding semantics, never modify a packet."""
    kind = packet.get_payload_type()
    payload = packet.get_payload()
    if packet.is_route_flood() and kind not in _FLOOD_TYPES:
        raise ValidationError("flood_type_not_forwardable")
    if kind == PAYLOAD_TYPE_MULTIPART:
        if len(payload) < 5 or payload[0] & 15 != PAYLOAD_TYPE_ACK:
            raise ValidationError("multipart_ack_invalid")
    if len(payload) < _MINIMUM.get(kind, 0):
        raise ValidationError("payload_too_short")
    if packet.is_route_direct() and kind == PAYLOAD_TYPE_CONTROL and payload[0] & 0x80:
        # Only locally generated, canonical repeater discovery responses may
        # reach TX. Forwarding of *all* high-bit controls remains barred below.
        if not (packet.get_route_type() == 2 and packet.get_path_hash_count() == 0
                and payload[0] == 0x92 and len(payload) in (14, 38)):
            raise ValidationError("control_zero_hop_only")
    # ACKs require at least the four-byte CRC (checked above). MeshCore also
    # emits six-byte DM ACKs and preserves the complete payload on relay.
    # Do not truncate extension bytes or impose an exact-four-byte TX gate.
    if kind == PAYLOAD_TYPE_TRACE:
        # TRACE path holds one-byte SNR entries, NOT multi-byte node hashes.
        if packet.get_path_hash_size() != 1:
            raise ValidationError("trace_path_encoding_unsupported")
        width = PathUtils.trace_payload_hash_width(payload[8])
        route_bytes = len(payload) - 9
        if route_bytes % width or packet.path_len > route_bytes // width:
            raise ValidationError("trace_route_bounds")
    if kind == PAYLOAD_TYPE_ADVERT:
        try:
            parsed = parse_advert_payload(payload)
            appdata = parsed["appdata"]
            if len(appdata) > MAX_ADVERT_DATA_SIZE:
                raise ValidationError("advert_appdata_too_long")
            if packet.is_route_flood() and self_public_key and is_self_advert(payload, self_public_key):
                raise ValidationError("self_advert")
            valid = _advert_verifier._verify_advert_signature(
                bytes.fromhex(parsed["pubkey"]), struct.pack("<I", parsed["timestamp"]),
                appdata, bytes.fromhex(parsed["signature"]))
        except ValidationError:
            raise
        except Exception:
            raise ValidationError("advert_invalid") from None
        if not valid:
            raise ValidationError("advert_signature_invalid")


def validate_raw(data, *, self_public_key=None):
    if not 1 <= len(data) <= MAX_LORA_PAYLOAD:
        raise ValidationError("packet_size_limit")
    packet = Packet()
    try:
        packet.read_from(data)
        if packet.write_to() != data:
            raise ValidationError("noncanonical_packet")
    except ValidationError:
        raise
    except (ValueError, IndexError, OverflowError):
        raise ValidationError("invalid_packet") from None
    validate_policy(packet, self_public_key=self_public_key)
    return packet


def validate_packet(packet, *, self_public_key=None):
    """Check object AND wire representation; serializer alone misses bad headers."""
    if not 0 <= packet.path_len <= 255 or not PathUtils.is_valid_path_len(packet.path_len):
        raise ValidationError("path_limit")
    try:
        data = packet.write_to()
    except (ValueError, IndexError, OverflowError, TypeError):
        raise ValidationError("serialization_error") from None
    validate_raw(data, self_public_key=self_public_key)
    return data


def validate_forward_input(packet, *, self_public_key=None):
    validate_packet(packet, self_public_key=self_public_key)
    if packet.get_payload_type() == PAYLOAD_TYPE_CONTROL and packet.get_payload()[0] & 0x80:
        raise ValidationError("control_zero_hop_only")
    if (packet.is_route_direct() and packet.get_payload_type() == PAYLOAD_TYPE_TRACE
            and packet.path_len >= PATH_HASH_COUNT_MASK):
        # At 63 there is no encodable additional SNR entry. Do not call the
        # buggy Core builder, which increments into the hash-size bits.
        raise ValidationError("path_limit")
