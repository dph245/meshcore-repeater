"""Per-reception logging. Deliberately no mesh handler or dedup suppression."""
from dataclasses import asdict
import json
from openhop_core.protocol import Packet


def record(reception):
    result = asdict(reception)
    data = result.pop("data")
    result.update(length=len(data), valid=False, packet_type=None, routing_mode=None,
                  packet_hash=None, error=None)
    packet = Packet()
    try:
        packet.read_from(data)
        result.update(valid=True, packet_type=packet.get_payload_type(),
                      routing_mode=packet.get_route_type(),
                      packet_hash=packet.calculate_packet_hash().hex())
    except (ValueError, IndexError) as error:
        result["error"] = str(error)
    return result


def format_record(item, output_format):
    if output_format == "jsonl":
        return json.dumps(item, ensure_ascii=True, allow_nan=False)
    return (f"{item['timestamp']} radio={item['radio_id']} RSSI={item['rssi']}dBm "
            f"SNR={item['snr']:.1f}dB length={item['length']} "
            f"type={item['packet_type']} route={item['routing_mode']} "
            f"hash={item['packet_hash']} valid={item['valid']}"
            + (f" error={item['error']}" if item['error'] else ""))
