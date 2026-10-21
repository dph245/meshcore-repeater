# Sprint 2 – Quellenbefunde, Implementierung und Validierung

Stand: 2026-10-21. Lokaler Upstream-Checkout und installierte Python-Quellen geprüft:
`openhop_core` 1.1.3, Commit `e07722ea96093752ac8b3c6772d653f8b68224bf`.
Der Checkout blieb unverändert; die Python-Quelldateien stimmen mit der installierten
Dependency überein. Keine neue Protokollimplementierung, kein Vendor-Fork.
Die [Sprint-1-Analyse](openhop-core-analysis.md) bleibt historischer Kontext;
Dual-Radio-Ziele dort sind durch die aktuelle Single-Radio-Planung ersetzt.

## Geprüfte Upstream-Bausteine

Die folgenden Links beziehen sich auf genau den lokal gelesenen Quellstand:

| Bereich | Befund und Nutzung |
|---|---|
| [Packet / PacketUtils](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet.py) | Originalparser, Typ/Route, Pfadbreite/Hops/Transportcodes, Serialisierung und Hashberechnung. Log-`valid` ist keine semantische oder kryptographische Gültigkeit. |
| [LocalIdentity](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/identity.py) | Generiert Seed mit gültigem Routingpräfix; unterstützt 32-Byte-Seed und 64-Byte-Expanded-Key; Originalsignatur/ECDH bleiben Core. Routing verwendet Public-Key-Präfix, nicht `get_address_bytes()`. |
| [Dispatcher](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py) | `set_client_repeat_enabled(True)` aktiviert die vorhandenen Forwardingzweige und Airtime-Budget. Flood hängt eigenen Hash an (1/2/3 Byte), Direct entfernt eigenen Nexthop, TRACE ergänzt SNR. Hop-/Pfadlimits bleiben upstream. |
| [PacketFilter](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_filter.py) | Default 30 s; Dispatcher nutzt MeshCore-Kennung. Keine eigene Dedup-Implementierung. Malformed-Blacklist nutzt Raw-Hash. Nicht-Nexthop-Direct-Pakete werden nicht vorzeitig als gesehen markiert. |
| Dispatcher-Timing | Flood-Jitter 0..2,5×Airtime, Direct 0..1×Airtime. Optionaler qualitätsabhängiger RX-Hold über `rx_delay_base`; Default 0. Budgetkontrolle vor und unter dem TX-Lock; Simulation nutzt dasselbe Budget und blockiert den Lock für geschätzte Airtime. |
| Dispatcher-Lifecycle | `stop()` disarmiert RX, cancelt aber laufende RX-/Forward-Coroutinen nicht. Lokale Unterklasse ergänzt Taskbesitz, Closed-Guard und Cancellation. `run_forever()` übernimmt Cache-Maintenance. |
| [MeshNode](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/node.py) | Würde Companion-Standardhandler installieren. Für den transparenten Repeater wird direkt Dispatcher mit LocalIdentity verwendet, ohne zusätzliche Anwendungsantworten. |
| [TCP-Treiber](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/hardware/tcp_radio.py) | Framing/CRC, Command-Korrelation, TX-Done/RX-Start, Backoff und TCP-Thread bleiben Core. Sicherheitsadapter ersetzt Konfigurationshook und begrenzt ausschließlich die Socket-Schreibbefehle. |

## Sicherheits- und Protokollentscheidungen

- `observe` bleibt Default und verwendet ausschließlich den bisherigen RX-only-Treiber.
  `simulate` verbindet ebenfalls nur diesen Treiber; der Dispatcher sendet ausschließlich
  in das simulierte Backend. `repeater` erfordert zusätzlich pro Aufruf das Live-Flag.
- Keine spontane Identität beim normalen Start. Separate Offline-Erzeugung,
  atomische Veröffentlichung ohne Überschreiben, 0700/0600 und fail-closed Laden.
  Keine produktiven Schlüssel wurden während dieses Sprints erzeugt.
- Keine SET_CONFIG-/Reset-/CAD-Konfigurationsbefehle. Modemadresse und Name sind
  lokale Konfiguration; Modemtoken kommt nur aus der Umgebung. Name ist momentan
  ausschließlich lokaler Betriebsname, kein automatisch ausgesendeter Advertname.
- Core-CAD meldet bei Timeout ursprünglich „frei“, und der LBT-Zeitablauf kann TX
  erzwingen. Lokaler Adapter akzeptiert nur die eindeutige CAD-Antwort `00` und
  blockiert andernfalls TX_REQUEST an der letzten Socket-Grenze. Das führt ggf.
  zum Verwerfen einer Weiterleitung; kein automatischer Replay-Spool.
- Connection-Generation wird im RX-Thread aufgenommen und über asyncio-Kontext
  bis zum TX mitgeführt. Alte RX nach Reconnect werden nicht als neu dedupliziert;
  wartende Forwards dürfen nicht über die neue Verbindung gesendet werden.
- Keine Hot-Moduswechsel. Stop/Neustart verhindert alte Tasks in einem anderen
  Backend. Upstream-Dedup bleibt bei TCP-Reconnect erhalten, nicht bei Prozessneustart.
- RX-Logs enthalten keine Payloads. Dispatcher-Textlogs mit Payloadvorschau werden
  nicht in den Ereignisstrom übernommen; der CLI-Loglevel bleibt INFO.

## Gleiche Kennung, verschiedene Länge

Reproduzierter Test: gleiches Group-Text-Payload, einmal ohne Pfad und einmal mit
zwei Pfadbytes → gleiche Core-Kennung, Längendifferenz 2, verschiedene SHA-256-Rohhashes.
Routing- und Transportinformationen zählen gewöhnlich nicht zum MeshCore-Hash.
TRACE ist eine Ausnahme: mit SNR-/Pfadlängenerweiterung verändert sich die Kennung.
Das ist nicht automatisch eine Hashkollision und wird nicht durch Umstellung des
Dedup auf Raw-Hash „behoben“; dadurch würden gewöhnliche Relay-Kopien erneut gesendet.
Für eine abschließende Diagnose der historischen Beobachtung fehlen deren konkrete
Rohbytes. Das neue Logschema erlaubt die Unterscheidung beim nächsten Auftreten.

## Lokale Testergebnisse

Projekt: **29 Tests bestanden** unter Python 3.13.5/Linux. Getestet wurden:

- alle verbotenen Command-Bytes, direkte/inherited TX-Umgehungen, Frame-Verkettung;
- Seed-Persistenz/Signaturkontinuität, Rechte, Symlink/Hardlink, beschädigte Datei,
  kein Überschreiben und keine automatische Erststart-Identität;
- Flood mit 1/2/3-Byte-Pfaden, Direct-Nexthop inklusive nicht vergiftetem Dedup,
  TRACE-SNR/Hashänderung, Hoplimit, Schleifen und Dedupfenster-Ablauf;
- Jittergrenzen, gesperrtes Airtime-Budget, serialisierte simulierte Airtime und Debit;
- Modusvalidierung, explizite Livefreigabe, simulate→observe-Neustart;
- reale Loopback-TCP-Verbindungen für RX, CAD/TX_DONE/RX_START, Reconnect,
  initial offline, Heartbeat, EOF, SIGINT/SIGTERM und Shutdown während wartendem TX;
- alte Verbindungsgeneration im RX-Snapshot und wartenden Forward-TX;
- Fail-closed CAD, fehlende Tokens, Metadaten-Bursts und fehlerhafte RX-Rahmen.

Die Socket-Sandbox verbietet selbst Loopback; die vollständige Suite wurde deshalb
mit freigegebenem lokalem Socketzugriff ausgeführt. Alle Testendpunkte sind explizit
`127.0.0.1`, keine Konfiguration einer vorhandenen Hardware wird in Tests geladen.
Testschlüssel liegen in automatisch entfernten TemporaryDirectories.

Zusätzlich **192 unveränderte Upstream-Tests bestanden**:

```sh
.venv/bin/python -m pytest -o addopts= -q \
  .research/openhop_core/tests/test_client_repeat.py \
  .research/openhop_core/tests/test_packet_path_and_hash.py \
  .research/openhop_core/tests/test_identity.py \
  .research/openhop_core/tests/test_tx_budget.py \
  .research/openhop_core/tests/test_flood_rx_delay.py \
  .research/openhop_core/tests/test_tx_lock_ack_scope.py \
  .research/openhop_core/tests/test_transit_direct_delivery.py \
  .research/openhop_core/tests/test_modem_lbt.py
```

`pip check`, `--check-config` für die Beispielkonfiguration und `git diff --check`
erfolgreich. Die Upstream-Tests benötigen den ignorierten Recherchecheckout;
die 29 Projekttests funktionieren mit der regulär installierten Dependency allein.

## Noch nicht nachgewiesen / bewusst nicht implementiert

Keine reale RF-Interoperabilität, Reichweite, Raspberry-Pi-Dauerlauf oder reale
Modem-Ausfalltests. Die [Hardwaretest-Checkliste](hardware-test.md) ist der nächste
bewusst auszuführende Schritt. Kein Firmwareflash, keine Umkonfiguration bestehender
Geräte, kein Dienststopp und kein echter RF-TX wurden durchgeführt.

Kein vollständiger Firmwaredienst: keine automatische Repeater-Advertisement/
Discovery, keine lokalen Login-/Admin-/Telemetry-Antworten, keine entschlüsselte
lokale Zustellung, keine Region-ACLs. Scoped-Pakete werden nach Core-Regeln mit
Transportcodes weitergetragen; eine administrierte Region-Policy ist nicht vorhanden.
Seen-Cache arbeitet zeitbasiert statt Firmware-Ringbuffer. Grenzen für Tasks/Logqueues,
parallele Prozessinstanzen, RF-Simulation und Hardware-Pacing bleiben Folgearbeiten.
