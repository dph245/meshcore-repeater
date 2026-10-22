"""Per-logical-repeater loop guard and bounded flood forwarding reservations."""
from collections import OrderedDict
import time

from openhop_core.protocol.packet_utils import PathUtils


class FloodGuard:
    def __init__(self, *, confirmed_ttl=180.0, max_confirmed=4096, max_pending=1024):
        self.confirmed_ttl = confirmed_ttl
        self.max_confirmed = max_confirmed
        self.max_pending = max_pending
        self.pending = {}
        self.confirmed = OrderedDict()

    @staticmethod
    def inspect_path(packet, public_key):
        """Compare aligned entries for this logical identity only, never other radios."""
        encoded = packet.path_len
        if not 0 <= encoded <= 255 or not PathUtils.is_valid_path_len(encoded):
            raise ValueError('invalid_flood_path')
        width = PathUtils.get_path_hash_size(encoded)
        count = PathUtils.get_path_hash_count(encoded)
        if width not in (1, 2, 3) or len(packet.path) != count * width:
            raise ValueError('invalid_flood_path')
        own = bytes(public_key[:width])
        if len(own) != width:
            raise ValueError('invalid_local_identity')
        matches = [i for i in range(count) if bytes(packet.path[i * width:(i + 1) * width]) == own]
        return dict(loop_checked=True, loop_hash_size=width, loop_self_hash=own.hex(),
                    loop_match_hops=matches, loop_match_count=len(matches))

    def _expire(self):
        now = time.monotonic()
        while self.confirmed and now - next(iter(self.confirmed.values())) >= self.confirmed_ttl:
            self.confirmed.popitem(last=False)

    def reason(self, key):
        self._expire()
        if key in self.pending:
            return 'flood_forward_pending'
        if key[1] in self.confirmed:
            return 'flood_recent_tx'
        if len(self.pending) >= self.max_pending:
            return 'flood_pending_capacity'
        return None

    def reserve(self, key, owner):
        # No await between reason() and reserve() in the receive event loop.
        self.pending[key] = owner

    def release(self, key, owner):
        if self.pending.get(key) is owner:
            del self.pending[key]

    def transmitted(self, meshcore_id):
        self._expire()
        self.confirmed[meshcore_id] = time.monotonic()
        self.confirmed.move_to_end(meshcore_id)
        while len(self.confirmed) > self.max_confirmed:
            self.confirmed.popitem(last=False)
