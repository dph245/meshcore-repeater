# openhop_core: Quellenbefunde für Sprint 1

Untersucht am 2026-10-21. Ausgangsrepository `meshcore-repeater`: leer, Git-Branch
`main` ohne Commit und ohne vorhandene Projektdateien. Es wurden neue Dateien
angelegt; keine vorhandene Anwendung wurde überschrieben.

## Versionsbezug und Quellen

- **Core:** Paketversion 1.1.3, Commit
  [`e07722ea96093752ac8b3c6772d653f8b68224bf`](https://github.com/openhop-dev/openhop_core/tree/e07722ea96093752ac8b3c6772d653f8b68224bf).
  Exakte externe Git-Dependency in `pyproject.toml`, keine vendorte Bibliothek.
- **Modem:** Quellstand
  [`9409c3b5f714ea8d74cf93b88cef27bdec0eb83c`](https://github.com/openhop-dev/openhop_modem/tree/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c).
  Dieser Stand wurde gelesen, nicht gebaut oder geflasht.
- Offizielle Orientierung: [Übersicht](https://docs.openhop.dev/projects/openhop-core/),
  [API-Index](https://docs.openhop.dev/projects/openhop-core/api-reference/),
  [Node/Dispatcher](https://docs.openhop.dev/projects/openhop-core/node-and-dispatcher-api/).
  Der API-Index nennt selbst einen anderen Dokumentationscommit (`54f6adb…`).
  Für die Implementierung waren deshalb die oben fixierten Quellen und Tests maßgeblich.

Die ignorierten `.research/`-Checkouts dienen nur der Quellenprüfung und sind
für Installation oder Betrieb nicht erforderlich. Core blieb unverändert.

## Vorhandene Funktionen und Eigenanteil

| Bereich | Tatsächlicher API-/Quellenbefund | Verwendung / Eigenanteil |
|---|---|---|
| MeshNode | `MeshNode(radio, local_identity, config=...)` erzeugt Dispatcher und Standardhandler. `start()` blockiert bis Stop; `stop()` schließt das Radio nicht und cancelt laufende Pakettasks nicht. | Später gemeinsame Host-Identität; Sprint 1 braucht keine Handler. |
| Dispatcher | `send_packet(..., radio_id=...)`, serialisierter TX, ACK-Verwaltung, Standardhandler, PacketFilter; Empfang auch ohne gestartetes `run_forever()` durch registrierten Callback möglich. | Deshalb reicht es nicht, nur `node.start()` oder eigene Send-Aufrufe wegzulassen. |
| TCP | `TCPLoRaRadio(host, port=5055, token=..., connect_timeout=...)`; synchrones `begin()`, RX-Thread, async `send()`, `cleanup()`. | Originaltreiber für Verbindung, Framing, CRC und Reconnect. Start/Cleanup im Thread. |
| Paketparser | `Packet.read_from`, `get_payload_type`, `get_route_type`, `calculate_packet_hash`. | Direkt wiederverwendet; kein eigener MeshCore-Decoder. |
| Deduplizierung | `PacketFilter` standardmäßig 30 Sekunden; Dispatcher verwendet den Mesh-Pakethash, nicht den Raw-Frame-Hash. Raw-Hash für Malformed-Blacklist. | Beobachter unterdrückt nichts; zentraler Filter erst für Repeater-Verarbeitung. |
| Weiterleitung | `set_client_repeat_enabled`, `_build_client_repeat_forward`: Flood-Pfaderweiterung, Direct-Nexthop entfernen, TRACE-SNR ergänzen, Jitter und Airtime-Budget. Default aus. | Bausteine wiederverwendbar; Repeater-Policy, Konfiguration und Betriebsmodus sind Applikationsaufgabe. |
| Multi-Radio | RFFabric registriert N Radios; FabricRadio bietet kompatible Radiooberfläche. Standardradio, explizites `radio_id`, `set_tx_selector`. | Gemeinsamer Dispatcher möglich. Kein automatischer TX-Fanout; Sticky-Policy fehlt. |
| Metadaten | Fabric unterstützt `(data, rssi, snr)` und RadioReception/RFIngress. Dispatcher stempelt `_rx_radio_id` und hält ihn über awaits fest. | TCP liefert ursprünglich nur Daten und mutable `last_*`; Adapter-Snapshot erforderlich. |
| Identität | LocalIdentity akzeptiert 32-Byte Seed oder 64-Byte MeshCore-Expanded-Key; Ed25519/X25519, Signatur/ECDH vorhanden. | Host muss Laden, atomisches Speichern und Rechte regeln. RX-only erzeugt keine Identität. |
| Persistenz | CompanionBase `_save_prefs`/`_load_prefs` sind standardmäßig No-op-Hooks; Kontakte/Kanäle haben Store-Bausteine. | Keine fertige persistente Repeater-Konfiguration. Sprint 1 liest TOML mit stdlib `tomllib`. |

Quellanker: [MeshNode](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/node.py),
[Dispatcher](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py),
[TCP-Treiber](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/hardware/tcp_radio.py),
[Fabric](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/rf_fabric/fabric.py),
[PacketFilter](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_filter.py),
[Identität](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/identity.py),
[Persistenz-Hooks](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/companion/companion_base.py).

## Zwei Modems, ein Schlüssel

Die Schlüsselverwaltung liegt auf dem Host, die Modems transportieren LoRa-Bytes.
Die gewünschte Topologie ist eine LocalIdentity, ein MeshNode/Dispatcher und ein
FabricRadio mit zwei physischen Radios. Ein gemeinsamer PacketFilter kann
Duplikate unabhängig vom Empfangsmodem erkennen. Zwei getrennte Nodes mit
identischem Schlüssel teilen dagegen ihren Filter nicht automatisch.

`add_raw_rx_subscriber` wird vor Parse/Blacklist/Deduplizierung benachrichtigt;
der Callback erhält Bytes/RSSI/SNR, aber keine explizite Radio-ID.
`add_raw_packet_subscriber` und der Analysecallback laufen nach erfolgreichem
Parse, vor Deduplizierung; das Packet trägt `_rx_radio_id`. Fabric-Ingress liefert
bereits pro physischem Empfang eine RadioReception mit ID. Async-Ingress-
Callbacks werden von RFFabric nicht selbst awaited; dort synchron arbeiten oder
bewusst Tasks verwalten.

Der Mesh-Hash ignoriert gewöhnliche Pfadänderungen; bei TRACE geht die kodierte
Pfadlänge ein. Dispatcher prüft und markiert nach optionaler Flood-RX-Verzögerung
zusammenhängend im Eventloop. Geroutete Direct-Pakete werden nur dann als gesehen
markiert, wenn der Host tatsächlich nächster Hop ist. Daher ist »genau einmal«
keine unbegrenzte globale Garantie: TTL, TRACE und Direct-Nexthop-Regeln gelten.

`test_shared_dispatcher_dedups_but_preserves_raw_observations` überprüft zwei
zeitnah eingespeiste Kopien mit zwei Rohbeobachtungen und genau einem Handler-
Aufruf. Der Upstream-Test `test_cross_radio_dedup_one_mesh_handler` enthält eine
schwache Zwischenprüfung (`... or True`); unser gezielter Test prüft deshalb die
tatsächliche Handleranzahl zusätzlich.

## Vollständiger relevanter TX-Pfad

```text
expliziter Send / automatische Handler-Antwort / client-repeat
 → Dispatcher.send_packet (TX-Lock, Serialisierung, Budget, Seen-Tracking)
 → FabricRadio.send → RFFabric.send → ausgewähltes radio.send
 → TCPLoRaRadio.send (CAD/LBT)
 → _send_command(CMD_TX_REQUEST=0x01)
 → build_frame → _sock_write → socket.sendall
 → Modem handleCommand / CMD_TX_REQUEST → radio.startTransmit
```

Standardhandler können Antworten erzeugen (beispielsweise Text-ACK und anonyme
Requests/Login). Die Abschaltung von client-repeat allein ist daher keine
RX-only-Sperre. Auch TX-Leistung null ist keine Sendesperre. Der TCP-Treiber hat
keinen vollständigen RX-only-Modus und lässt nach erschöpftem hostseitigem
LBT-Zeitbudget unter Umständen trotzdem einen TX-Versuch zu.

Alle tatsächlichen `sendall`-Aufrufe im untersuchten TCP-Treiber liegen in
`_sock_write`. Synchrone AUTH/PING/SET_CONFIG/CAD-Pfade benutzen dieselbe Methode.
Unsere Allowlist dort blockiert TX und sämtliche Konfigurations-, Reset- und
unbekannten Befehle, auch wenn eine obere Schicht sie versehentlich anfordert.
Zusätzliche Sperre auf `send()` für eine eindeutige Fehlermeldung. Byte-genaue
Validierung eines einzelnen Frames verhindert Umgehung durch Verkettung.

In der geprüften [Modemimplementierung](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/src/main.cpp)
führt CMD_TX_REQUEST zu `radio.startTransmit`; CMD_RX_START ruft `startReceive`
auf und quittiert mit RX_STARTED. AUTH und PING senden Kontrollantworten über
TCP. Es wurden keine Geräte angesprochen. Die Host-Sperre ist keine Sperre gegen
andere Modemclients, andere Firmware oder absichtliches Umgehen der Python-Klasse.

## Lifecycle, Probleme und Adapterentscheidungen

- `begin()` liefert auch bei nicht erreichbarem Modem True und startet dann einen
  Deferred-Reconnect-Worker. `_initialized` / `hardware_ready` sind daher kein
  Nachweis einer funktionierenden Funkverbindung.
- Reconnect ist vorhanden: 1/2/5/10/30 Sekunden, danach 30 Sekunden, über ein
  Stop-Event unterbrechbar. Er wiederholt AUTH/PING/Konfiguration. Unser Hook
  ersetzt Konfiguration jedes Mal durch RX_START.
- Der Originaltreiber hat kurze RX-Socket-Timeouts, aber keinen fortlaufenden
  Heartbeat im RX-Worker. Der Beobachter ergänzt PING mit 3 Sekunden Timeout.
  Funkstille allein wird nicht als Verbindungsfehler gewertet.
- **Metadaten-Race:** `_dispatch_frame` aktualisiert `last_rssi/last_snr` und
  plant nur Bytes für später. Bei Bursts kann ein Callback Werte des nächsten
  Pakets lesen. Adapter extrahiert die sechs Envelope-Bytes synchron und reicht
  einen unveränderlichen Snapshot weiter. Regressionstest mit unterschiedlichen
  Pegeln bei gleichen Paketbytes vorhanden.
- **Cleanup-Risiko:** Upstream joint zwei Sekunden vor Socket-Close, während ein
  Reconnect/Handshake länger dauern kann. Adapter setzt Stop, macht shutdown/close,
  wartet anschließend auf den Thread und prüft dessen Ende. DNS bleibt durch
  Betriebssystem-Resolver begrenzt, nicht zuverlässig durch connect_timeout.
- **Parser-Randfall:** Leere Mesh-Daten erzeugen IndexError statt des dokumentierten
  ValueError. Beide werden als ungültige Beobachtung behandelt. Parser validiert
  Struktur, nicht automatisch die Semantik/Authentizität jeder Payload.
- **Verluste:** AUTH/PING-Handshake verwirft ggf. RX; ungültige Modem-CRC wird
  verworfen; während Reconnect gibt es keine Empfangsgarantie. Keine verlustfreie
  Langzeitaufzeichnung oder Backpressure-Lösung behauptet.
- Der Adapter benutzt private Hooks. Bibliotheksupdates benötigen erneute
  Prüfung des einzigen Schreibpfads und aller Tests; kein automatisches Update.
- Hardware-/Firmware-Kompatibilität auf dem konkreten Heltec V3, reale
  Netzwerkausfälle und Dauerbetrieb auf ARM sind noch ungeprüft.

## Durchgeführte Validierung

Projekt: **11 erfolgreiche Tests** unter Python 3.13.5. Geprüft wurden strikte
Konfiguration, gültige/ungültige Pakete, Human/JSONL, alle verbotenen Command-Bytes,
Frame-Verkettung, direkter/inherited TX-Pfad, echte lokale TCP-Handshakes,
CRC-/Envelope-Fehler, Burst-Metadaten, Reconnect nach EOF und initialem Offline,
Heartbeat-Timeout-Behandlung (gemocktes Timeout), Stop im Backoff, zwei Radios,
fehlende Credentials, SIGINT/SIGTERM im Subprozess und zentrale Deduplizierung.
Der TCP-Simulator akzeptiert ausschließlich AUTH/PING/RX_START und protokolliert
jeden erhaltenen Befehl. Keine Hardware und keine echten Funkübertragungen.

Zusätzlich **153 erfolgreiche, unveränderte Upstream-Tests** ausgeführt:

```sh
.venv/bin/python -m pytest -o addopts= -q \
  .research/openhop_core/tests/test_rf_fabric_phase1.py \
  .research/openhop_core/tests/test_rf_fabric_phase2.py \
  .research/openhop_core/tests/test_dispatcher_ingress.py \
  .research/openhop_core/tests/test_client_repeat.py \
  .research/openhop_core/tests/test_packet_path_and_hash.py \
  .research/openhop_core/tests/test_modem_lbt.py \
  .research/openhop_core/tests/test_transport_compat.py \
  .research/openhop_core/tests/test_identity.py
```

Quellen-/Testcheckouts sind absichtlich nicht Teil des installierten Pakets.
Installation via `pip install -e '.[test]'`, `pip check` und
`--check-config` wurden ebenfalls erfolgreich geprüft.
