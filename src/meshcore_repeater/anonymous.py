"""Bounded public information requests; all cryptography and packets from Core."""
import struct
import time

from openhop_core.protocol import CryptoUtils, Identity, PacketBuilder
from openhop_core.protocol.packet_utils import PathUtils
from openhop_core.protocol.region_map import REGION_DENY_FLOOD
from openhop_core.node.handlers.anon_request import AnonRateLimiter, SERVER_RESPONSE_DELAY_MS
from .validation import validate_packet, ValidationError


class AnonymousRequests:
    def __init__(self, services):
        self.services = services
        self.limiter = AnonRateLimiter()  # own instance, separate from DISCOVER

    def feature_flags(self):
        return 0 if self.services.dispatcher._client_repeat_enabled else 0x80

    def region_names(self):
        d = self.services.dispatcher
        policy = d.routing_policy.config
        # Without enforced scope policy the actual legacy behaviour permits
        # unscoped flooding. Do not advertise inactive named ACL entries.
        active = policy.mode == 'enforce'
        if active and policy.flood_max == 0:
            return ''
        resolver = d.region_resolver if active else None
        wildcard = (not active or policy.flood_max_unscoped > 0) and (
            resolver is None or not resolver.region_map.wildcard.flags & REGION_DENY_FLOOD)
        output = '*,' if wildcard else ''
        if resolver is not None:
            # Literal RegionMap::exportNamesTo(reply_data+8, sizeof(reply_data)-12).
            for entry in resolver.region_map.regions:
                name = entry.name.removeprefix('#')
                if not entry.flags & REGION_DENY_FLOOD and len(output.encode()) + len(name.encode()) + 2 < 172:
                    output += name + ','
        return output[:-1] if output else ''

    async def receive(self, packet, rx_id):
        """True only after MAC verified local ownership; foreign packets still forward."""
        s = self.services
        d = s.dispatcher
        fields = dict(rx_id=rx_id, request_type=None, valid=False, local=False,
                      reply_path_encoded=None, reply_path_hops=None, reply_path_bytes=None,
                      selected_route=None, response_length=None, rate_limit='not_checked')
        def log(reason):
            s.emit('anon_request', reason=reason, **fields)
        if packet.is_route_direct() and packet.get_path_hash_count():
            log('transit_path_remaining')
            return False
        payload = packet.get_payload()
        if len(payload) < 35 or len(payload) > 184:
            log('invalid_packet_length')
            return False
        if payload[0] != d.local_identity.get_public_key()[0]:
            log('not_for_us')
            return False
        cipher = payload[33:]
        if len(cipher) <= 2 or (len(cipher) - 2) % 16:
            log('invalid_cipher_length')
            return False
        try:
            sender = Identity(bytes(payload[1:33]))
            secret = sender.calc_shared_secret(d.local_identity.get_private_key())
            plain = CryptoUtils.mac_then_decrypt(secret[:16], secret, cipher)
        except Exception:
            log('not_authenticated_for_us')  # includes one-byte destination collisions
            return False
        fields['local'] = True
        if len(plain) < 6:
            log('invalid_plaintext_length')
            return True
        subtype = plain[4]
        # Never log a login/password byte as a request type.
        if subtype not in (1, 2, 3):
            log('unsupported_request')
            return True
        fields['request_type'] = subtype
        if not packet.is_route_direct():
            log('direct_route_required')
            return True
        encoded = plain[5]
        fields['reply_path_encoded'] = encoded
        if not PathUtils.is_valid_path_len(encoded):
            log('invalid_reply_path')
            return True
        count = PathUtils.get_path_hash_count(encoded)
        size = PathUtils.get_path_byte_len(encoded)
        fields.update(reply_path_hops=count, reply_path_bytes=size)
        if len(plain) < 6 + size:
            log('truncated_reply_path')
            return True
        fields.update(valid=True, selected_route='direct_supplied' if count else 'zero_hop_explicit')
        if not s.config.public_info:
            log('public_info_disabled')
            return True
        if s.closed or d.closed or d.radio.mode == 'observe' or not d._client_repeat_enabled:
            log('tx_unavailable')
            return True
        if not self.limiter.allow():
            fields['rate_limit'] = 'denied'
            log('rate_limited')
            return True
        fields['rate_limit'] = 'allowed'
        reply = plain[:4] + struct.pack('<I', int(time.time()) & 0xffffffff)
        if subtype == 1:
            reply += self.region_names().encode('utf-8')
        elif subtype == 2:
            reply += (s.name + '\n' + s.config.owner_info).encode('utf-8')
        else:
            reply += bytes([self.feature_flags()])
        # Firmware createDatagram rejects data_len + MAC(2) + block_size-1 >184.
        # Keep this stricter reference bound, even where Core can pack more.
        if len(reply) > 167:
            log('response_size_limit')
            return True
        try:
            response = PacketBuilder.create_datagram(1, sender, d.local_identity, secret, reply, route_type='direct')
            response.set_path(bytes(plain[6:6 + size]), encoded)
            validate_packet(response)
        except (ValueError, ValidationError):
            log('response_invalid')
            return True
        fields.update(response_length=len(response.write_to()), response_plaintext_length=len(reply))
        log('accepted')
        s.queue_response(response, 'anon_response', SERVER_RESPONSE_DELAY_MS, fields)
        return True
