"""Per-reception logging. Deliberately no mesh handler or dedup suppression."""
from dataclasses import asdict
import json
import hashlib
from openhop_core.protocol import constants
from openhop_core.protocol import Packet


def _name(prefix, value):
    return next((k.removeprefix(prefix).lower() for k, v in vars(constants).items()
                 if k.startswith(prefix) and v == value), "unknown")


def record(reception):
    result = asdict(reception)
    data = result.pop("data")
    result.update(length=len(data), valid=False, packet_type=None, routing_mode=None,
                  packet_hash=None, error=None, event="rx", raw_sha256=hashlib.sha256(data).hexdigest(),
                  meshcore_id=None, dedup_key=None, path_bytes=None, packet_type_name=None, routing_name=None,
                  path_hex=None, path_length_encoded=None, path_hash_size=None,
                  path_hops=None, payload_length=None, transport_codes=None)
    packet = Packet()
    try:
        packet.read_from(data)
        result.update(valid=True, packet_type=packet.get_payload_type(),
                      routing_mode=packet.get_route_type(),
                      packet_hash=packet.calculate_packet_hash().hex(),
                      meshcore_id=packet.calculate_packet_hash().hex(),
                      dedup_key=packet.calculate_packet_hash().hex()[:16],
                      path_bytes=packet.get_path_byte_len(),
                      packet_type_name=_name("PAYLOAD_TYPE_", packet.get_payload_type()),
                      routing_name=_name("ROUTE_TYPE_", packet.get_route_type()),
                      path_hex=bytes(packet.path).hex(), path_length_encoded=packet.path_len,
                      path_hash_size=packet.get_path_hash_size(),
                      path_hops=packet.get_path_hash_count(), payload_length=packet.payload_len,
                      transport_codes=list(packet.transport_codes))
    except (ValueError, IndexError) as error:
        result["error"] = str(error)
    return result


def format_record(item, output_format):
    if output_format == "jsonl" or item.get("event") != "rx":
        return json.dumps(item, ensure_ascii=True, allow_nan=False)
    return (f"{item['timestamp']} radio={item['radio_id']} rx_id={item['rx_id']} RSSI={item['rssi']}dBm "
            f"SNR={item['snr']:.1f}dB length={item['length']} "
            f"type={item['packet_type']} route={item['routing_mode']} "
            f"meshcore_id={item['meshcore_id']} raw_sha256={item['raw_sha256']} "
            f"path={item['path_hex']} hops={item['path_hops']} valid={item['valid']}"
            + (f" error={item['error']}" if item['error'] else ""))
