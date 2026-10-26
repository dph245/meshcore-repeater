# Sprint 3j – Virtueller MeshCore-Companion

Stand: 26.10.2026. Ausschließlich Quellcodeanalyse und Architektur; keine Implementierung, Installation, Dienständerung oder Verbindung zu Funkmodems/Brokern. Die Aussagen beziehen sich auf die folgenden Revisionen, nicht auf eine verifizierte Installation auf dem zweiten Raspberry Pi.

## Entscheidung

**Machbar.** Der bereits gepinnte OpenHop-Core enthält `CompanionBridge` und `CompanionFrameServer`. Die Bridge besitzt kein Radio und übergibt TX an einen Callback. Damit ist eine zweite MeshCore-Identität innerhalb desselben Repeater-Prozesses möglich. RemoteTerm erwartet über TCP das binäre MeshCore-Companion-Protokoll, nicht das OpenHop-Modemprotokoll.

**Sprint 3k sollte ausschließlich einen funkfreien Verbindungs-MVP liefern.** Ein erfolgreicher Handshake und abgeschlossenes RemoteTerm-Setup beweisen noch keine DM-, Channel-, ACK- oder TRACE-Funktion. Für diese fehlen insbesondere die Integration lokaler Zustellung, TX-Zulassung und Ende-zu-Ende-Tests. Die vorhandene Bridge ist ein geeigneter Baustein, aber kein Beleg für unveränderte Gesamtkompatibilität.

## 1. Quellen und Versionsgrenzen

Relative Pfade beziehen sich auf dieses Repository; bei externen Quellen stehen Repository und Pfad ausdrücklich dabei. Funktionsnamen dienen als stabile Suchanker.

| Quelle | Geprüfter Stand und relevante Dateien |
|---|---|
| Dieses Projekt | `16cde62ced425977b1eb80ad093a3a96f88a5211`; `src/meshcore_repeater/{cli,repeater,radio,identity,local_services,validation}.py`, `docs/tx-scheduler-analysis.md` |
| OpenHop-Core, lokal | `.research/openhop_core`, `e07722ea96093752ac8b3c6772d653f8b68224bf`; exakt die Referenz in `pyproject.toml`. Nachfolgend **Core** = dessen `src/openhop_core/` |
| Offizielle MeshCore-Firmware, lokal | `.research/meshcore-reference`, Origin `meshcore-dev/MeshCore`, `81dbae592ffad40b4212bc0b37e82b38da08f4bc`; `examples/companion_radio/MyMesh.{cpp,h}`, `src/helpers/wifi/SerialWifiInterface.cpp` |
| OpenHop-Modem, lokal | `.research/openhop_modem`, `9409c3b5f714ea8d74cf93b88cef27bdec0eb83c`; ergänzend Core `hardware/tcp_radio.py` und `hardware/protocol_constants.py` |
| OpenHop-Repeater, lokal | `/home/oliver/src/openhop_repeater`, `13eb8b2ea8b1cdb4a07ed6e282dc99e3aa8a5a8b`; `repeater/main.py`, `repeater/companion/{bridge,frame_server}.py` |
| RemoteTerm-Upstream, lokal | `/home/oliver/src/Remote-Terminal-for-MeshCore`, `33b3b8d0236f2aebe045d2fc00b256a06f672e1e`, Origin `jkingsman/Remote-Terminal-for-MeshCore`. Nicht mit dem angefragten Fork gleichgesetzt. |
| Angefragter RemoteTerm-Fork | [statico, Revision 71cd077](https://github.com/statico/remoteterm-meshcore/tree/71cd077807a2b02f59577ff0216e93a61e4ba4ad); gezielt `app/radio.py`, `app/services/radio_lifecycle.py`, `app/radio_sync.py`, `app/keystore.py`, `app/services/flood_scope.py`, `app/event_handlers.py`, `pyproject.toml`, `uv.lock` gelesen |
| Tatsächliche Clientbibliothek | RemoteTerm pinnt `meshcore==2.3.7`. Das kleine [Quellpaket](https://files.pythonhosted.org/packages/50/d1/e45d8fa3cac24d58c3bc2523fe67b8cd00c05ea68e1704fbbaf56cb19753/meshcore-2.3.7.tar.gz) wurde ohne Installation gelesen, SHA-256 gegen `uv.lock` geprüft: `267107e09a96f7d0d63f4bdb1402d033a724baadd9c9becf9b71a458170f60bb`. Nachfolgend **Client** = `src/meshcore/` dieses Pakets. |

Nur fehlende, gezielt benötigte Referenzen wurden nach `/tmp/companion-research` geladen; kein weiterer Repository-Klon. Diese temporären Dateien sind keine dauerhafte Projektabhängigkeit.

Versionsgrenze: Core meldet Companion-Protokollversion **13** (`companion/constants.py`), die lokale offizielle Firmware bereits **14** (`MyMesh.h`). Deshalb keine Behauptung vollständiger aktueller Firmware-Parität; insbesondere neue CLI-Funktionen sind außerhalb dieses Auftrags.

## 2. Tatsächlicher Transport und Verbindungsablauf

RemoteTerm `app/radio.py::_connect_tcp` ruft `MeshCore.create_tcp(host, port, ...)` auf. Es ist eine ausgehende TCP-Verbindung vom RemoteTerm-Backend zum virtuellen Companion. Browser-WebSocket/HTTP sind eine andere Schnittstelle. Die Konfiguration verwendet `MESHCORE_TCP_HOST` und `MESHCORE_TCP_PORT` (Standard 5000).

Belege: Client `tcp_cx.py::{send,handle_rx}`, Firmware `SerialWifiInterface.cpp::checkRecvFrame`, Core `companion/frame_server/transport.py`:

```text
Client → Companion:  0x3c ('<') | Länge uint16 LE | Kommando + Nutzdaten
Companion → Client:  0x3e ('>') | Länge uint16 LE | Response/Push + Nutzdaten
```

Die Länge umfasst den Body einschließlich Opcode, nicht den Drei-Byte-Header. Core/Firmware begrenzen den Body auf 176 Bytes; der Clientparser akzeptiert bis 300. TCP kann Header/Bodies teilen und mehrere Frames zusammenfassen. Keine JSON-, MQTT- oder WebSocket-Kapselung, keine Authentifizierung/TLS im geprüften TCP-Client. OpenHop dagegen verwendet eigene Modembefehle (`CMD_AUTH`, `CMD_SET_CONFIG`, `CMD_RX_PACKET`, `CMD_TX_REQUEST`, `CMD_TX_DONE` in Core `hardware/tcp_radio.py`); RemoteTerm darf nicht an dessen Port angeschlossen werden.

### Initialisierung: mehr als zwei Antworten

1. Client `meshcore.py::connect` sendet `commands/device.py::send_appstart`: Body `01 03 20 20 20 20 20 20 6d 63 63 6c 69` (sieben reservierte Bytes, dann `mccli`). Erwartet `SELF_INFO` oder Fehler. Auch Reconnect sendet APP_START.
2. RemoteTerm `app/services/radio_lifecycle.py::run_post_connect_setup` registriert Events, versucht Schlüssel-Export, synchronisiert Zeit, fragt Geräteinformationen und erneut Zeit ab und setzt den Companion-Flood-Scope.
3. Im Normalbetrieb folgen Kontakt-/Channel-Sync einschließlich Offload, gegebenenfalls ein eigenes Advert, Nachrichten-Drain und Hintergrundschleifen. `app/radio_sync.py::{sync_and_offload_all,send_advertisement,drain_pending_messages}` belegen diese zusätzlichen Tätigkeiten.
4. `MESHCORE_SKIP_POST_CONNECT_SYNC=true` überspringt Sync/Offload/Advert/Drain und periodische Schleifen. Schlüssel-Export, Zeit, Geräteabfrage, Scope und Auto-Fetch bleiben aktiv.
5. Client `meshcore.py::start_auto_message_fetching` sendet auch ohne Push sofort `get_msg()`. Eine leere Queue muss daher `NO_MORE_MESSAGES` beantworten. Erst nach abgeschlossenem Setup setzt RemoteTerm `_setup_complete=True`.

Das Skip-Flag ist ein vorhandener Diagnosemodus, kein allgemeiner Produktionsmodus. Für Sprint 3k ist ein isoliertes RemoteTerm-Testprofil damit sinnvoll; keine produktive RemoteTerm-Instanz umstellen.

### Kleiner, konkret erforderlicher Protokollumfang

Zahlen sind dezimal, sofern nicht mit `0x` angegeben. Layouts sind Body-Layouts ohne TCP-Header. Belege: Firmware `MyMesh.cpp::handleCmdFrame` ab Zeile 1056; Core `companion/{constants.py,frame_server/commands_device.py,frame_server/commands_messaging.py}`; Client `commands/device.py` und `reader.py`.

| Befehl | Antwort / MVP-Verhalten |
|---|---|
| APP_START `1` + mindestens sieben reservierte Bytes | SELF_INFO `5`: Typ Chat `1`, TX-Power, maximale TX-Power, Public Key 32 Bytes, Lat/Lon je int32 LE in Millionstelgrad, Multi-ACK, Standortpolicy, Telemetriemodi, Manual-Add, Frequenz uint32 LE in kHz, Bandbreite uint32 LE in Hz, SF, CR, UTF-8-Name |
| DEVICE_QUERY `22`, Client sendet `16 03` hex | DEVICE_INFO `13`: Protokollversion, Kontaktkapazität/2, Channelkapazität, BLE-PIN uint32 LE, Build 12 Bytes, Modell 40, Version 20, Client-Repeat, Path-Hash-Modus. Mit letzteren Feldern 82 Bytes. Core-Layout übernehmen, virtuelle Modell-/Versionsbezeichnung verwenden. |
| GET_DEVICE_TIME `5` | CURR_TIME `9` + uint32 LE Epochensekunden |
| SET_DEVICE_TIME `6` + uint32 LE | OK `0`; nur Companion-Zeitmodell, keine Änderung der Host-Systemzeit |
| EXPORT_PRIVATE_KEY `23` | Im MVP DISABLED `15`. RemoteTerm `app/keystore.py::export_and_store_private_key` behandelt dies ausdrücklich; Schweigen/Timeout kann dagegen Setup abbrechen. |
| SET_FLOOD_SCOPE `54` + Modus und ggf. 16-Byte-Key | Nur Companion-Zustand setzen, OK; keine Repeater-Regionen ändern. Der geprüfte Fork verwendet für Version ≥12 auch Modus 1 „unscoped“. |
| SYNC_NEXT_MESSAGE `10` | NO_MORE_MESSAGES `10` bei leerer Queue, auch nach Reconnect |
| GET_BATT_AND_STORAGE `20` | Antwort `12` + uint16 mV + uint32 used_kB + uint32 total_kB; unbekannte Werte als solche dokumentieren, keine erfundene Heltec-Telemetrie |
| GET_STATS `56` + Subtyp | Antwort `24` + Subtyp + Core-Layout für Core/Radio/Pakete; vorhandene Werte lesend verwenden, virtuellen und physischen Zählerumfang kenntlich machen |
| Unbekannt, nicht freigegeben, RF-auslösend | Zeitnah definiertes ERR `1` mit Fehlercode; niemals falsches SENT/OK für nicht ausgeführte Sendungen |

DEVICE_INFO/SELF_INFO sind Antworten, keine erforderlichen spontanen Pushes. **Für die Erkennung braucht es keinen künstlichen ADVERT-, ACK- oder TRACE-Push.** Die minimale Eventfolge entsteht aus den Antworten; die Clientbibliothek wandelt sie in Events um. Core bietet zusätzlich alle 15 Sekunden CURR_TIME als Heartbeat. Das ist eine OpenHop-Eigenschaft, keine nachgewiesene Pflicht für RemoteTerm; zeitliche Überlagerung mit Antworten testen.

Leere Kontakte optional ergänzen: GET_CONTACTS `4` → CONTACTS_START `2` + uint32 Anzahl 0, END_OF_CONTACTS `4` + uint32 Wasserstand 0 (`commands_contacts.py`). Channels dürfen nicht bloß als Kapazität 0 kaschiert werden: RemoteTerm klemmt die gemeldete Kapazität auf mindestens 1. Für spätere normale Initialisierung müssen GET_CHANNEL `31` und SET_CHANNEL `32` wirklich funktionieren. GET liefert `18 | Index | Name[32] | Secret[16]` (`commands_channels.py`).

## 3. Was vorhanden ist – und was integriert werden muss

| Bereich | Befund und Entscheidung |
|---|---|
| Separate Identität | `identity.py::{create_identity,load_identity}` unterstützt sichere Schlüsseldateien (Verzeichnis 0700, Datei 0600). Unverändert mit eigenem Pfad verwenden; gleiche Public Keys ausdrücklich ablehnen. Niemals Repeater-Schlüssel exportieren. |
| Bridge ohne Radio | Core `companion/companion_bridge.py::__init__` nimmt `identity` und `packet_injector`; `_send_packet` delegiert einschließlich `wait_for_ack`/`expected_crc`. Kein eigener Dispatcher/Modemtreiber nötig. `CompanionRadio` wäre hier die falsche Klasse. |
| Vorhandenes Integrationsbeispiel | OpenHop-Repeater `repeater/main.py` erzeugt `RepeaterCompanionBridge` mit `router.inject_packet` und `origin_hash`; die lokale Unterklasse persistiert Preferences in SQLite. Beispiel belegt die Architektur, ist aber wegen fremdem Router, Storage und Lifecycle nicht direkt kopierbar. |
| Wire-Protokoll | Core `companion/frame_server/` enthält Encoder, Commands, TCP-Transport und Pushes. Wiederverwenden mit kleiner lokaler Policy-Schicht; kein zweiter vollständiger Protokollstack. |
| RX/Observer | `cli.py::receive` erstellt eine Beobachtung, informiert Observer und übergibt an `Backend.receive`. Die Daten lassen sich später zusätzlich per begrenzter Queue verteilen. Kein Netzwerk-`drain()` im RX-Pfad. |
| Gemeinsamer TX-Pfad | `ManagedDispatcher.send_local_packet(packet, generation)` löscht Forwarding-Diagnosekontext, setzt Modemgeneration und ruft `send_packet(wait_for_ack=False)` auf. Weiter über Core-Budget/TX-Lock, `Backend.send` und `RepeaterRadio.send` mit bestehenden RF-/CAD-/Modem-Gates. Unverändert wiederverwendbar für spätere lokale Sendungen, nicht direkt signaturkompatibel mit allen Bridge-Callbacks. |
| Kontakte/Channels | Core `contact_store.py`, `channel_store.py`, `frame_server/frames.py` und Commands bereits vorhanden. Kontakte tragen vollen Public Key, Typ, Pfad, Namen, Zeit und Position; kurzer Routinghash ersetzt nicht den Schlüssel. Speicher-/Persistenzpolicy im Host fehlt. RemoteTerm verwaltet Slots aktiv. |
| DMs/Channels | Core `base_send.py`, `node/handlers/`, `message_queue.py` liefern Paketbau, Crypto und Queues. Client sendet DM über CMD 2, Channeltext über CMD 3. Empfang wird via MSG_WAITING `0x83` angekündigt und per CMD 10 abgeholt (DM-Responses 7/16, Channel 8/17, versionsabhängig). Nicht Bestandteil von 3k. |
| ACK | SENT `6 | flood:u8 | tag:u32 LE | timeout_ms:u32 LE` bestätigt Sendestatus, nicht Empfängerzustellung. SEND_CONFIRMED `0x82` trägt ACK-CRC und Laufzeit. Bridge `_BridgeAckHandler` korreliert die ersten vier ACK-Bytes und PATH-getragene ACKs. Bestehende Repeater-ACK-Weiterleitung und Companion-Zustellbestätigung sind unterschiedliche Aufgaben. |
| TRACE | Core `base_send.py::send_trace_path_raw`, `frame_server/commands_messaging.py`, `push.py::push_trace_data` und `tests/test_trace_completion_push.py` sind vorhanden. CMD 36 startet; Abschluss-Push `0x89 | reserved | path_len | flags | tag:u32 | auth:u32 | hashes | SNRs | final_SNR`. Hashbreite aus Flags, nicht pauschal ein Byte pro Hop. Hostseitige Rücklaufzustellung/Korrelation fehlt. Repeater-TRACE-Forwarding allein erzeugt keinen Companion-Abschluss. |

Bridge `supports_radio_params_mutation`, `supports_tx_power_mutation` und `supports_client_repeat` sind false. Achtung: der vorhandene FrameServer bestätigt valide RF-Änderungen dennoch mit OK als No-op für App-Kompatibilität (`commands_device.py`). Für unseren MVP diese Befehle schon vor Delegation explizit ablehnen; gemeinsame Funkparameter bleiben ausschließlich Repeater-Konfiguration.

## 4. Zielarchitektur und Modulgrenzen

```mermaid
flowchart LR
    RT[RemoteTerm Backend] <-->|Companion TCP| S[CompanionFrameServer + Policy]
    S <--> C[CompanionBridge / Identität C]
    M[Ein OpenHop-Modem] --> R[Ein RepeaterRadio / RX]
    R --> O[Bestehender Observer]
    R --> D[ManagedDispatcher / Identität R]
    R -. begrenzte RX-Kopie, später .-> C
    C -. TX-Adapter, später .-> D
    D --> B[Bestehendes Budget + TX-Lock]
    B --> R
    R -->|OpenHop TX| M
```

Ein Prozess, ein Modem-Owner, ein Airtimekonto und ein TX-Funnel pro Instanz. Keine zusätzlichen Container, Broker, Microservices oder Multiradio-Abstraktion. Die zweite Compose-Instanz bekommt eigene Identität, Datei/Volume, Socket und Queues; kein globaler Companion-State. Bei demselben Host müssen veröffentlichte TCP-Ports verschieden sein.

Vorgeschlagene lokale Grenzen, noch nicht anzulegen:

- `companion.py`: optionaler Lifecycle, vorhandene Bridge, getrennte Identität, Start/Stop und Fail-Isolation. In 3k keinerlei RX-Anmeldung und ein stets ablehnender TX-Callback als zweite Sperre.
- `companion_protocol.py`: schmale FrameServer-Anpassung für Allowlist, Exportpolicy, virtuelle Informationen, einen Client und begrenzte Transportzeiten. Bestehende Encoder weiterverwenden.
- Später `companion_ingress.py` und `companion_tx.py`: erst bei wirklichen RX-/TX-Funktionen anlegen; keine Vorratsimplementierung in 3k.
- Kleine spätere Einhängepunkte in `config.py` und `cli.py`; bestehende Repeater-, MQTT-, ACK- und Schedulerlogik bleibt für 3k unangetastet. Dieser Sprint 3j ändert ausschließlich dieses Dokument.

### Spätere RX-/TX-Integration: notwendige Regeln

Raw-Logging und lokale Zustellung sind getrennt: ein Rohpaket darf Observer und Companion-Log erreichen, ohne erneut als lokaler Nachrichteneingang verarbeitet zu werden. Pakete für die Bridge unabhängig rekonstruieren, damit Pfadmutation nicht das Repeater-Original verändert. Gemeinsame Validierung, lokale Deduplication und eigener Origin-Kontext sind nötig.

Nur anhand eines Zielhashs darf kein Forward unterdrückt werden. `CompanionBridge.process_received_packet` liefert ausdrücklich ein authentifiziertes `HandlerResult` erst nach erfolgreicher Entschlüsselung/MAC-Prüfung; Broadcasts/ACKs sind keine autoritative Entscheidung gegen Weiterleitung. Voller Public Key und Crypto trennen die Identitäten auch bei gleichen Kurzpräfixen. Gleiche erste Hashbytes lokal zunächst vermeiden/ablehnen, aber fremde Hashkollisionen trotzdem testen.

Asynchrones Fan-out allein löst die Routingfrage nicht: Wenn ein Paket endgültig lokal an C zugestellt wird, muss die Entscheidung **vor** einem konkurrierenden Forward verbindlich sein. Dafür ist im späteren RX-Sprint ein gezielter Integrationspunkt erforderlich; nicht einfach zwei unabhängig routende Dispatcher auf denselben Empfang setzen. Entschlüsselung/Authentifizierung von TCP-Schreibgeschwindigkeit entkoppeln. Welche Direct-Pfade lokal terminiert werden und welche weiterlaufen, ist mit Paketfixtures festzulegen.

TX-Adapter muss alle Quellen erfassen: explizite Sends, automatische Advertisements, Empfangs-ACKs, PATH-Replies, Login und TRACE. Keine direkten `radio.send()`-Aufrufe. Generation und Lifecycle beim Eintritt prüfen, begrenzte Companion-Zulassung vor dem bestehenden Scheduler, keine erneute Einspeisung eigener TX als RX. `send_local_packet` wartet absichtlich nicht auf Empfänger-ACK: Bridge-ACK-Tracking und Dispatcher-ACK-Tracking nicht versehentlich doppelt aktivieren. Rückgabesemantik und Registrierung vor schnellem ACK müssen vor DM-Freigabe getestet werden.

## 5. Minimaler Konfigurationsvorschlag

Noch nicht unterstützt; beispielhafte neue TOML-Sektion:

```toml
[companion]
enabled = false
name = "Repeater-A Companion"
identity_path = "identity/companion.key"
bind_host = "127.0.0.1"
tcp_port = 5000
```

3k hat festes Profil „connection-only“: RF-Sends und Key-Export gesperrt; kein optionales TX-Flag, das versehentlich einen Vollbetrieb verspricht. Identität vorab über die bestehende Identitätsfunktion/CLI mit separatem Pfad erzeugen; kein implizites Ersetzen. Schlüsselfehler oder belegter Port deaktivieren nur den Companion und erzeugen eine klare Diagnose, während der Repeater weiterläuft.

Für LAN-Zugriff später bewusst an die passende Host-/Container-Schnittstelle binden und den Port nur für den RemoteTerm-Pi freigeben. Container-Loopback ist vom anderen Pi nicht erreichbar; Portpublikation/Firewall separat planen, hier nicht ändern. Ein SSH-Tunnel ist eine Alternative für den Test. Keine neue Auth-Bytes vor dem Companion-Handshake erfinden, die der unveränderte Client nicht kennt.

Das isolierte RemoteTerm-Testprofil setzt `MESHCORE_TCP_HOST`, `MESHCORE_TCP_PORT` und `MESHCORE_SKIP_POST_CONNECT_SYNC=true`. Dieses Profil nutzt eine leere Testdatenbank, keine produktiven Schlüssel/Kontakte. Der vorhandene HTTP-Basic-Auth-Schutz von RemoteTerm schützt **nicht** den Companion-Port.

## 6. Risiken und konkrete Gegenmaßnahmen

| Risiko | Konsequenz / Vorgabe |
|---|---|
| Scheduler-Prioritäten angenommen | Core `node/dispatcher.py::send_packet` koordiniert Budget und Lock, besitzt aber keine explizite Prioritätsqueue oder garantierte maximale Wartezeit. Siehe bestehende `docs/tx-scheduler-analysis.md`. Keine TRACE-/ACK-Priorität versprechen. 3k erzeugt null zusätzliche RF-Last. Später Admission begrenzen; harte Vorranggarantien wären ein eigener Scheduler-Auftrag. |
| Langsamer/defekter TCP-Client | Core verwendet eine begrenzte Writequeue (2048 Frames), verwirft bei Überlauf jedoch auch Antworten. `drain()` sowie `readexactly()` für Restheader/Body sind nicht durchgehend zeitbegrenzt. Lokale Anpassung: Frist für kompletten Frame und Drain, Command-/Verbindungsrate begrenzen, bei voller Antwortqueue Client schließen statt stiller Protokolldesynchronisation. |
| Mehrere Clients/Reconnect | Core verdrängt den bisherigen Client. Vorschlag 3k: genau ein aktiver Client, weitere ablehnen. Verbindungsannahme atomar; Reconnect nach geschlossenem/altem, fristüberschrittenem Socket. Keine Übernahme fremder Pending-Responses; Session-Zustand zurücksetzen, Identität erhalten. |
| Doppelte Sendungen/Zustellung | Keine zweite Routinginstanz. ACK-/PATH-Verarbeitung nur einmal; Origin, Packet-ID und Session/Generation auseinanderhalten. Stale TX nach Modem-Reconnect ablehnen. |
| Fehlerisolation | Eigene überwachte Tasks; Exceptions/Bindfehler dürfen Repeater nicht stoppen. Bounded Queues plus Rate-Limits begrenzen auch CPU/Tasks, nicht nur Bytes. Socket-Cleanup mit Fristen; kein unendliches Warten beim Shutdown. |
| Privater Schlüssel | Core exportiert standardmäßig 64-Byte-Schlüsselmaterial. Policy muss dies vor Delegation sperren. Spätere Freigabe wäre eine eigene Entscheidung; RemoteTerm-DM-Entschlüsselung im Backend benötigt diesen Export, Verbindungserkennung nicht. Kein Payload-/Key-Debuglogging. |
| Falsche Fähigkeiten | Versionsnummer ist kein Featurebitmap. Core-Version nicht auf Firmware-14 hochsetzen. „connection-only“ in Modell/Dokumentation sichtbar machen, nicht implementierte Funktionen eindeutig ablehnen; UI-Schaltflächen können trotzdem erscheinen. |
| Paketformate | Bestehende `Packet`-/Crypto-/PathUtils-Funktionen verwenden; 1/2/3-Byte-Path-Hashes, PATH-ACKs, Transport-Flood/Regionen und Framegrößen mit Fixtures prüfen. Kein proprietäres Funkformat. |
| Verlust bei Neustart | 3k persistiert nur Identität. Kontakte, Channels, Messagequeue und Pending-ACKs benötigen später eine explizite Haltbarkeits-/Ablaufpolicy; SQLite des großen OpenHop-Repeaters nicht ungeprüft übernehmen. |

## 7. Testplan ohne reale Funkübertragung

Alle Tests verwenden Fake-/simulierte Modems und Loopback-Clients; keine produktive Konfiguration laden. Für RF-Tests später ausschließlich aufgezeichnete/synthetische Bytes und Spy-Sender verwenden.

1. **Identität/Konfiguration:** disabled öffnet keinen Port und lädt keine zweite Identität; enabled erhält C über Neustarts, R ≠ C; gleicher Schlüssel/Pfad und ungültige Dateirechte werden erkannt. Zwei isolierte Instanzen teilen keinen State.
2. **Golden Frames:** Client-2.3.7-Parser liest SELF_INFO/DEVICE_INFO/Status bytegenau; Einheiten und feste Stringlängen gegen Firmware/Core prüfen. APP_START, DEVICE_QUERY, Zeit, Export-DISABLED, Scope und leeres GET_MSG vollständig testen. Fehler statt Timeout für nicht freigegebene Befehle.
3. **TCP:** jedes Byte einzeln, mehrere Frames pro Write, EOF mitten im Body, 0/176/177-Byte-Body, ungültiger Prefix, langsamer Header/Body und nicht lesender Client. Speicher/Tasks bleiben begrenzt; Overflow schließt nur den Client.
4. **Echter Client, simuliertes Gerät:** gepinntes `meshcore==2.3.7` in der Testumgebung gegen den Loopback-Server; APP_START/Reconnect und Auto-Fetch. Kein Hardwaretransport. Keine zusätzliche Paketinstallation in diesem Analysesprint.
5. **RemoteTerm-Abnahme:** isoliertes Testprofil, Skip-Sync aktiv, leere DB. Nicht nur TCP-connect zählen: `self_info` mit C, Geräteinfos geladen, `_setup_complete=True`, leere Auto-Fetch-Queue, Reconnect erfolgreich. Dann zwei Heartbeatintervalle und wiederholte Statusabfragen ohne Reconnect-Schleife. Diese Integration wurde in 3j noch nicht ausgeführt.
6. **Negativ-/Regressionsfall 3k:** sämtliche RF-auslösenden Commands einschließlich Advert/Raw/TRACE ablehnen; Spy-TX zählt 0. Parallel simulierte bestehende Repeater-RX/Forward-Sequenz ohne und mit verbundenem, langsamem, getrenntem oder defektem Client: identische Forward-Pakete/Anzahl, keine zusätzliche Modemverbindung, keine Companion-Locks im Routingpfad. Bestehende Offline-Tests ausführen.
7. **Späterer Funk-MVP:** an R/C/fremde Identität gerichtete DM/PATH/ANON-Pakete, Hashkollisionen mit falschem MAC, Flood-Duplikate, Direct-Transit und lokale Endzustellung prüfen. Kein doppelter ACK/Forward. Gemeinsamer Budgetverbrauch, maximal ein Modem-TX gleichzeitig, Generation-Wechsel, frühe/späte/falsche ACKs, TRACE-Tag/Auth/Hashbreiten/Timeout prüfen. Erfolg einer TCP-Antwort nie als RF-Zustellung werten.

## 8. Konkreter Auftrag für Sprint 3k

**Lieferziel:** Ein optionaler, klar als „connection-only“ bezeichneter virtueller Companion, den der geprüfte RemoteTerm-Fork im isolierten Skip-Sync-Profil vollständig initialisieren und wiederverbinden kann – ohne einen einzigen zusätzlichen RF-Send.

1. Kleine Konfigurationssektion und eigene persistente Identität über bestehende Identitätsfunktionen; Default aus, ungleiche Schlüssel erzwingen.
2. Vorhandene `CompanionBridge` mit ablehnendem Injector und keine RX-Zustellung instanziieren. Vorhandenen FrameServer mit enger Command-Allowlist und Export-DISABLED verwenden. Kein Dependency-Upgrade.
3. Nur die oben definierten Handshake-/Zeit-/Status-/Scope-/Queueantworten freigeben. Gerätewerte konsistent aus vorhandenem Hostzustand lesen. Keine Kontakt-/Channel-Persistenz, Nachrichten, spontanen Funk-Events oder Scheduleranpassungen.
4. Einen Client, komplette Frame-/Drain-Fristen, begrenzte Queues und isolierten Lifecycle implementieren. Kleine Einbindung in Config/CLI; keine Änderungen an MQTT, Repeater-Routing oder ACK-Mechanik.
5. Golden-Frame-, Isolation- und RemoteTerm-Verbindungstests als Abnahme; dokumentiertes Testprofil. Weder Installation auf den Pis noch Deployment oder echte Funktests Teil dieses Auftrags.

**Abnahmeschranke:** Ein nackter TCP-Accept oder SELF_INFO allein genügt nicht. Alle tatsächlich ausgeführten Setup-Kommandos müssen antworten; RemoteTerm muss Setup abschließen. Falls die auf dem Pi verwendete Version vom geprüften Commit abweicht, zuerst deren Initialisierungsfolge abgleichen und den Umfang begründet ergänzen, nicht pauschal alle Core-Commands freischalten.

Spätere Sprints nach Abhängigkeit: **3l** lokale RX-Zustellung, Kontakte/Channel-State und normale Initialisierung (Advert weiterhin kontrolliert); **3m** gemeinsamer TX-Adapter und Channel-Nachrichten, dann DMs mit ACK-/PATH-Korrelation; **3n** TRACE, weitere Requests und längere Reconnect-/Lasttests. Reihenfolge an Testergebnissen ausrichten. Ein voll funktionsfähiger Companion ist erst nach diesen RX-/TX- und Zustellnachweisen erreicht.
