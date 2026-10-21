# Forwarding-Analyse und Diagnose – Ergänzung zu Sprint 2

Historischer Diagnose-Stand. Die hier beschriebenen offenen Fehler sind inzwischen
durch lokale Validierung abgesichert; aktueller Status und Restgrenzen:
[Sprint 2.1 / Live-TX-Readiness](live-tx-readiness.md).

Stand: 2026-10-21. Untersucht wurde der tatsächlich installierte und unveränderte
`openhop_core`-Commit **e07722ea96093752ac8b3c6772d653f8b68224bf**. Zusätzlich wurden
der lokale OpenHop-Modem-Quellstand **9409c3b5f714ea8d74cf93b88cef27bdec0eb83c** und
MeshCore-C++-Quellen auf `main` gelesen. Letztere sind ein am Untersuchungstag
abgerufener Vergleich, keine Aussage über die Firmwareversion der vorhandenen Geräte.
Keine Hardwareverbindung, keine Änderung an Modems, Firmware, OnAir oder anderen
Projekten; keine echte Funkübertragung. `config.local.toml` bleibt unverändert.

## 1. Sind 19–22 Hops zulässig?

**Ja, für gewöhnliche Flood-Pfade mit 1- oder 2-Byte-Hashes. Bei 3-Byte-Hashes sind
höchstens 21 Hops möglich; ein Flood von 21 auf 22 muss unterbleiben.** Eine hohe
Hopzahl ist allein kein Parserfehler, sagt aber nichts über Qualität, Schleifenfreiheit
oder Zweckmäßigkeit des beobachteten Weges aus.

Der kodierte Pfadlängenwert enthält 6 Bits Hopzahl und 2 Bits Hashbreite minus eins.
Die Obergrenzen des fixierten Core ergeben sich gemeinsam aus Kodierung und
`MAX_PATH_SIZE = 64`, nicht aus einem neuen lokalen Hop-Limit:

| Bytes je Pfadhash | Höchste Hopzahl | Pfadbytes am Maximum | Flood: letzter erlaubter Übergang | Blockade am Maximum |
|---|---:|---:|---|---|
| 1 | 63 | 63 | 62 → 63 | `hop_limit` (6-Bit-Zähler) |
| 2 | 32 | 64 | 31 → 32 | `path_limit` (Bytekapazität) |
| 3 | 21 | 63 | 20 → 21 | `path_limit` (nächster Pfad hätte 66 Bytes) |

`PathUtils.is_valid_path_len` prüft Hashbreite und Bytezahl; Hashbreite 4 ist
reserviert/ungültig. `PathUtils.is_path_at_max_hops` beschreibt die kombinierte
Grenze. Der Dispatcher hat zusätzlich explizit `hop_count >= 63` und prüft beim
Flood `(hop_count + 1) * hash_size > MAX_PATH_SIZE`. Voll ausgeschöpfte gültige
Pfade werden empfangen und geloggt, aber nicht weiter verlängert.
[Core-PathUtils](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_utils.py),
[Core-Dispatcher](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py).

**REQ 21 → 22:** Die Tests speisen strukturelle REQ/FLOOD-Vektoren mit jeweils
21 Hops und identischem Payloadaufbau ein. Für Breite 1/2 entsteht das echte
Core-Forward-Paket mit 22 Hops und 1/2 zusätzlichen Bytes; für Breite 3 kommt
`None` vom Builder und `path_limit` im Log. REQ hat in diesem generischen
Core-Forwardingzweig kein zusätzliches Hoplimit. Die MAC/Ciphertext-Testdaten sind
synthetisch, nicht entschlüsselt oder authentifiziert. Die historischen Livebytes
und ihre genaue Hashbreite liegen im Repository nicht vor: Der konkrete Livefall
ist damit plausibel erklärt, aber nicht anhand seines Originalpakets abschließend
verifiziert. Ein **3-Byte-Flood-REQ mit 22 geplanten Hops wäre eine Abweichung**, die
mit `rx_id`, `path_hash_size` und `planned_path_bytes` untersucht werden muss.

### Paketgröße und MTU

Wire-Länge = `1 Header + [4 Transportcodes] + 1 Pfadkodierung + Hopzahl × Hashbreite + Payload`.
Das gilt für gewöhnliche Pfade; TRACE hat eine gesonderte Bedeutung des Pfadfelds.
Core begrenzt Payloads auf **184 Bytes**, unabhängig davon, wie viel MTU bei kurzem
Pfad noch frei wäre. Die maximale strukturell akzeptierte Paketgröße beträgt damit
**250 Bytes unscoped / 254 Bytes mit Transportcodes** (64 Pfadbytes bei Breite 2).
Bei Breite 1/3 sind es am maximalen kodierbaren Pfad 249/253 Bytes. Ein gültiger
gewöhnlicher Forward kann deshalb die Modemgrenze nicht überschreiten.
[Core-Konstanten](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/constants.py),
[Core-Parser/Serializer](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet.py).

Der geprüfte OpenHop-Modemstand akzeptiert TX-Payloads mit **1–255 Bytes** und weist
0 oder mehr als 255 zurück (`MAX_LORA_PAYLOAD`, `CMD_TX_REQUEST`). Unsere bestehende
Live-Socket-Allowlist erzwingt dieselbe Grenze; daran wurde nichts geändert.
[Modemprotokoll](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/include/protocol.h),
[Modem-Commandhandler](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/src/main.cpp).
Die aktuell gelesenen MeshCore-Konstanten nennen ebenfalls 64 Pfadbytes, 184
Payloadbytes und 255 Bytes maximale Transfereinheit.
[MeshCore.h](https://github.com/meshcore-dev/MeshCore/blob/main/src/MeshCore.h).

Direct-Routing entfernt einen eigenen Nexthop, verkürzt also den Pfad. Es kann
auch bei voll ausgeschöpftem gültigem Eingangspfad weiterleiten. Ist der eigene
Hash nicht der nächste Hop oder der gewöhnliche Direct-Pfad schon leer, gibt es
keinen Forward. Tests prüfen alle drei Hashbreiten und alle vier Routingmodi,
einschließlich Transport-Flood und Transport-Direct.

### Versions- und Pakettypgrenzen

Die aktuelle MeshCore-Paketdokumentation beschreibt die 6+2-Bit-Kodierung; ältere
Firmware (v1.12.0 und älter laut Dokumentation) behandelte Pfade noch als
Legacy-1-Byte-Pfade. Kompatibilität mit tatsächlich installierter Altfirmware darf
nicht allein aus einem erfolgreichen Core-Parse abgeleitet werden.
[MeshCore-Paketformat](https://github.com/meshcore-dev/MeshCore/blob/main/docs/packet_format.md).

TRACE speichert SNR-Werte statt angehängter Repeater-Hashes im Pfad. Seine
Zielhashbreite im Payload ist separat kodiert (1/2/4/8 Bytes), keine gewöhnliche
1/2/3-Byte-Pfadbreite. Für TRACE sind `path_hops`/`planned_hops` daher die vom Core
dekodierten Zähler, nicht die Länge eines normalen Flood-Routingwegs.

**Reproduzierter Core-Randfehler:** Ein gültiger Direct-TRACE mit 63 SNR-Einträgen
und uns als nächstem TRACE-Hop wird vom Builder auf `path_len = 64` erweitert.
Der Serializer interpretiert dieses Byte als Breite 2 mit Anzahl 0, während der
Pfadpuffer 64 Bytes enthält: `ValueError`, kein Backend-TX. Logs zeigen
`internal_error / core_forward_not_serializable`, danach `tx_failed`. Es wurde
kein eigener TRACE-Algorithmus und kein willkürliches Limit hinzugefügt. Dieser
Fall muss im Upstream geklärt werden, bevor genau solche TRACE-Grenzfälle live
getestet werden. Der normale REQ-21→22-Fall ist davon unabhängig.

**Weitere reale Protokollgrenze:** Der generische Core-Builder prüft vor Flood-
Weiterleitung keine vollständige Payloadtyp-/Payloadsemantik. Ein unbekannter Typ
14 im Flood und ein Direct-CONTROL mit gesetztem `0x80` werden im fixierten Core
weitergeleitet; beide Fälle sind nun als Regression des tatsächlichen Verhaltens
testbar. Das gelesene MeshCore-`Mesh.cpp` verwirft unbekannte Flood-Typen und behandelt
diesen CONTROL-Untertyp ausschließlich zero-hop. Es enthält außerdem Sonderpfade
für Multipart/ACK. Der lokale Repeater ist somit weiterhin keine vollständige
Nachbildung aller Firmware-Policies. Auch `valid=true` und `forwarded` bedeuten
nicht „von jeder MeshCore-Firmware semantisch akzeptiert“.
[MeshCore-Mesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/main/src/Mesh.cpp).

## 2. Wann verhindert der Dispatcher die Weiterleitung?

- Malformed-Blacklist oder Core-Parsefehler: fehlende Felder, ungültige Version/
  Pfadkodierung, abgeschnittener Pfad, mehr als 64 Pfadbytes oder 184 Payloadbytes.
- Tatsächlicher Seen-Cache-Treffer im relevanten RX-Zweig.
- Repeating deaktiviert oder keine Identität/kein Forward aus dem Core-Builder.
- Flood erreicht die oben gezeigte Hop-/Pfadgrenze.
- Direct hat keinen passenden Nexthop; gewöhnliches zero-hop Direct wird lokal
  beendet. TRACE hat separate Ziel-/SNR-Bedingungen.
- Ein Handler markiert einen Flood als nicht erneut zu senden. Der aktuelle
  transparente Repeater installiert weiterhin keine Companion-Standardhandler.

Jitter, RX-Hold und Airtime-Budget **verzögern** in der Regel; sie sind nicht selbst
ein `hop_limit` oder `duplicate`. Der RX-Hold findet vor der Dedup-Prüfung statt,
sodass die zuerst verarbeitete Kopie gewinnt. Zusätzlich verhindern die lokalen
Lifecycle-/Sicherheitsadapter TX bei Observe, Shutdown, veralteter Verbindung,
fehlender Freigabe oder fehlendem eindeutigen CAD-Frei-Ergebnis. Eine akzeptierte
Weiterleitung kann deshalb später noch verworfen werden.

Der Schleifenschutz beruht auf Seen-Tracking vor TX, RX-Deduplizierung, Pfadkapazität
und Direct-Nexthop-Verbrauch. Der generische Flood-Builder scannt nicht den gesamten
Pfad auf den eigenen Hash. Es gibt keine unbegrenzte Exactly-once- oder
Schleifenfreiheitsgarantie nach Cacheablauf/Prozessneustart. Ein Pfad mit 21 Hops
beweist weder eine Schleife noch deren Abwesenheit.

## 3. Welche Entscheidungen sind zuverlässig sichtbar?

Die Erweiterung beobachtet Rückgaben und Zustände des fixierten Core. Routing,
Hashberechnung, Zeitwahl, Cachemutationen und Serialisierung bleiben dort. Es wird
kein zweiter Router und keine eigene Dedup-Entscheidung eingeführt. Die Unterklasse
`DiagnosticPacketFilter.is_duplicate()` ruft die unveränderte Implementierung
auf und protokolliert deren tatsächlich verwendetes Ergebnis, keine Vorabprognose.

| `decision` | Nachweis / Einschränkung |
|---|---|
| `forwarded` | Core-Builder hat ein serialisierbares Forward-Paket geliefert und der RX-Pfad endete ohne bekannte Unterdrückung. Annahme/Planung, **kein TX-Nachweis**. |
| `duplicate` | Tatsächliches `True` des Core-Seen-Filters im RX-Zweig. |
| `hop_limit` | Flood-Builder liefert `None`, Original-PathUtils meldet Maximum, kodierter Zähler ist ausgeschöpft. |
| `path_limit` | Flood-Builder liefert `None`, Original-PathUtils meldet Maximum durch Bytekapazität. |
| `policy_blocked` | Beobachtbare lokale/Core-Sperre: observe, disabled, stale/closed/cancelled, do-not-retransmit. Keine erfundene Region-/Typ-Policy. |
| `invalid_packet` | Originalparser lehnt das Rohpaket ab, auch beim erneuten Empfang eines bereits blacklisteten ungültigen Frames. |
| `not_forwardable` | Nachweisbarer Direct-Nexthop-Mismatch über Core-Prädikat oder gewöhnlicher leerer Direct-Pfad. |
| `internal_error` | Verarbeitungs-/Serialisierungsfehler. Geloggt wird höchstens die Exception-Klasse, kein möglicherweise vertraulicher Exception-Text. |
| `unknown` | Sonstiges `None`/fehlender Grund vom Core, insbesondere nicht auflösbare TRACE-Ablehnungen; generische fehlende TX-Bestätigung. |

Der Builder liefert keinen Reason-Enum. Hop-/Pfadklassifikation kombiniert sein
wirkliches `None` mit dem vorhandenen Core-Kapazitätsprädikat; sie ist an diesen
Commit gebunden. Bei künftigen Änderungen müssen die Grenztests neu geprüft werden.
Es werden keine englischen Freitext-Logs des Core geparst. Bereits intern vom Core
verschluckte Fehler sind nicht immer eindeutig diagnostizierbar.

Jede RX-Beobachtung hat eine zufällige `rx_id`. Sie ist weder Paketkennung noch
Dedup-Schlüssel. Selbst gleiche Bytes mit gleichem Timestamp bekommen verschiedene
IDs. Derselbe Kontext wird über asyncio-Tasks an Planung/TX vererbt.

Ereignisfolge (kein Versprechen einer festen Reihenfolge zwischen verschiedenen RX):

1. **`rx`**: jede Beobachtung mit Timestamp, Radio-ID, RSSI/SNR, Verbindungsgeneration,
   `rx_id`, vollständiger `meshcore_id`, `dedup_key`, `raw_sha256`, Pfad und Größen.
2. **`routing_decision`**: pro verarbeitetem RX eine Entscheidung mit `reason`,
   `rx_timestamp`, denselben Kennungen, empfangenen/geplanten Hops und Größen.
   Ohne gebautes Forward-Paket bleiben geplante Felder `null`.
3. **`tx_scheduled`**: erst wenn der Core die tatsächliche Jitterprobe ausgewählt hat.
   `planned_delay_ms` ist exakt diese Probe, nicht eine zweite Zufallsberechnung;
   sie enthält nicht die zusätzliche Wartezeit auf Budget/Lock/CAD. In der früheren
   Routingentscheidung ist das Feld noch `null`.
4. **`tx_simulated`**: erst nach der simulierten Airtime abgeschlossen.
   `decision=simulated`, `success=true`, `tx_started_at`, `tx_completed_at` und
   `timestamp=tx_completed_at`. `original_meshcore_id` verweist auf RX;
   `meshcore_id`, `raw_sha256`, `path_hex`, `path_bytes`, `path_hops` und `length`
   beschreiben das **wirklich an Backend.send übergebene TX-Paket**. Flood enthält
   `appended_repeater_hash`; Direct/TRACE haben dort `null`. RX-ID bleibt erhalten.
5. **Alternativ `tx_cancelled`/`tx_failed`**: Planung führte nicht zum abgeschlossenen
   TX. Im Repeater-Modus heißt das Backendergebnis `tx_result`; nur vorhandene
   Bestätigung erlaubt `tx_confirmed`. Keine Zustellbestätigung des Empfängers.

`planned_raw_sha256`, `planned_meshcore_id` und `planned_path_hex` stammen vom
realen Builder-Ergebnis. Bei TRACE kann die MeshCore-ID des Forwards abweichen.
`raw_sha256` in Routing-/Scheduling-Ereignissen beschreibt weiterhin RX; das
explizite `planned_raw_sha256` beschreibt den Plan. Im TX-Ereignis ist
`rx_raw_sha256` die Quelle und `raw_sha256` das ausgegebene Paket. Das vermeidet
Mehrdeutigkeit zwischen Ursprungs- und Sendepaket.

Observe erzeugt die RX-Beobachtung und eine `policy_blocked / observe_mode`-
Entscheidung, startet aber keinen Dispatcher, keinen Dedup-Filter und keinen TX.
In JSONL sind sämtliche Ereignisse strukturierte Zeilen. Human-Ausgabe bleibt für
RX lesbar (nun mit `rx_id`); Diagnose-/TX-Ereignisse sind auch dort JSON. Keine
Rohpayloads, privaten Schlüssel oder Tokens werden hinzugefügt. Logsenken/Queues
sind wie bisher nicht gegen unbegrenzten Rückstau abgesichert.

## 4. Sind die beobachteten Duplikate korrekt behandelt worden?

**Das beschriebene Muster ist erwartbar und wird vom geprüften Code korrekt
zusammengeführt:** mehrere RX, gleiche Payload/Typkennung, unterschiedliche Pfade
und Rohhashes. Normale Hashberechnung: SHA-256 über Payloadtyp und Payload;
Routingmodus, Transportcodes und gewöhnlicher Pfad zählen nicht dazu. TRACE
bezieht zusätzlich `path_len` als uint16 little-endian ein.

Wichtige Präzisierung: `Packet.calculate_packet_hash()` liefert hier 32 Bytes.
Dispatcher-Deduplizierung verwendet `.hex()[:16]`, also **die ersten 8 Bytes / 64 Bit**.
`meshcore_id`/das bisherige Alias `packet_hash` bleiben unverändert vollständig;
das neue `dedup_key` zeigt den tatsächlich genutzten Schlüssel. Es handelt sich
nicht um den Rohpakethash und nicht um eine kryptographische Authentisierung.
Es bleibt die theoretische Kollisionsgrenze des verkürzten Schlüssels.

- `PacketFilter` hält 30 Sekunden ab dem letzten `track_packet`; Empfangsduplikate
  verlängern den Eintrag nicht. Der Sendepfad trackt erneut vor TX, auch wenn TX
  anschließend scheitert. Ein ausgebliebener TX wird also nicht sofort nachgeholt.
- **Reconnect:** derselbe Dispatcher/Cache bleibt erhalten; neue RX einer bekannten
  Kennung bleiben Duplikate. Alte wartende TX werden nicht wieder abgespielt.
- **Prozessneustart:** neuer RAM-Cache, keine persistierten Seen-Einträge. Ein zuvor
  gesehenes Paket kann erneut weitergeleitet werden, auch bei gleicher Identität.
- **Ablauf:** nach dem Fenster kann dieselbe Kennung erneut akzeptiert werden.
  Core verwendet hierfür Wallclock, keine monotone Zeit; Zeitsprünge sind eine
  verbleibende Einschränkung.
- **Direct-Ausnahme:** eine mitgehörte Route, deren nächster Hop nicht wir ist,
  vergiftet den Seen-Cache nicht. Eine spätere passende Route bleibt weiterleitbar.
- **TRACE:** per verändertem Pfadzähler andere Kennung; keine normale Flood-Dedupannahme.

Alle RX-Metadaten bleiben vor der Entscheidung im Log erhalten. Tests zeigen
verschiedene Pfade mit einer Weiterleitung und mehreren `duplicate`-Entscheidungen,
auch über einen echten lokalen TCP-Reconnect. Die Original-Livelogs wurden nicht
mitgeliefert und liegen hier nicht als Datei vor. Ihre einzelnen Entscheidungen
lassen sich rückwirkend daher nicht beweisen; das neue Schema ermöglicht es künftig.

## 5. Konkreter Blocker für den ersten kontrollierten Live-TX?

**19–22 Hops sind kein eigener Blocker** für einen isolierten Test mit gültigem
gewöhnlichem Flood-REQ und 1-/2-Byte-Pfad. Die untersuchten Pfad-/Payloadgrenzen
halten diesen Fall innerhalb der Modem-MTU. Ein beobachteter 3-Byte-Flood mit
21→22 wäre dagegen ein konkreter Abbruchgrund und muss vor TX aufgeklärt werden.

**Eine pauschale Freigabe für beliebigen Netzverkehr ist durch die genannten
Protokollabweichungen blockiert:** Der generische Core-Forwarder setzt nicht alle
Firmware-Payloadregeln durch; TRACE am 63→64-Rand scheitert außerdem konkret.
Für einen kontrollierten Test muss der Verkehr auf den geprüften gewöhnlichen
Paketfall begrenzt sein. Gibt es im vorhandenen Netz keine solche Isolation,
weiter `simulate` verwenden und zuerst die Upstream-Policy-/TRACE-Fragen lösen.
Hier wurde keine neue lokale Payload-Policy oder automatische Freigabe eingebaut.

Die bisherigen Anforderungen gelten weiter: tatsächliche Firmware-/Funkparameter
prüfen, freies Labormodem, genau ein Modem im Prozess, ausdrückliche manuelle
Livefreigabe; Simulation ersetzt keinen RF-Nachweis. Schritte in
[hardware-test.md](hardware-test.md). Während dieses Auftrags wurde niemals Live-TX
aktiviert und auch kein vorhandener Simulate-Prozess gestartet/gestoppt.

## Tests und Reproduzierbarkeit

**60 Projekttests bestanden**, davon 31 zusätzliche parametrische Fälle/Tests
gegenüber den vorherigen 29. Bestehende TX-Sicherheits-, Routing-, Identitäts-,
Lifecycle- und Loopback-Tests bleiben enthalten. Die bisherigen TX-Zählprüfungen
zählen jetzt ausdrücklich TX-Ereignisse statt sämtlicher neuer Diagnoseereignisse.

Neue Abdeckung: alle vier Routingmodi × alle drei Hashbreiten am Maximum,
REQ-21→22, maximale Payload/Packetlängen, ungültige/überlange/blacklistete Frames,
RX-Pfadvarianten und parallele Kontextzuordnung, Jitterplan vs. abgeschlossener TX,
Unknown/Policy/Internal-Error, Shutdown nach Planung, echter Loopback-Reconnect
mit erhaltener Deduplizierung, Cacheablauf/Dispatcherneustart, TRACE-Serialisierungsrand
und dokumentierte Payloadpolicy-Abweichungen.

Die Vektoren verwenden den originalen Packet-/PathUtils-Aufbau wie die bestehenden
Upstream-Tests; der ACK-CRC `DEADBEEF` entspricht dem dortigen Hash-Testvektor.
Keine fremden Livepayloads, Schlüssel oder vermeintlich echte Capture-Fixtures
wurden erfunden. Die REQ- und Grenzpayloads sind ausdrücklich synthetisch.

```sh
.venv/bin/python -m pytest -q
```

Alle TCP-Testserver binden ausschließlich `127.0.0.1` auf dynamischen Ports. Die
Socket-Sandbox muss dafür lokalen Socketzugriff erlauben. Es werden keine
Hardwarekonfigurationen geladen. Quellen und Testnamen:
[Diagnosetests](../tests/test_forwarding_diagnostics.py),
[Lifecycle-/Reconnecttests](../tests/test_repeater.py),
[Diagnosekontext](../src/meshcore_repeater/diagnostics.py),
[Dispatcheradapter](../src/meshcore_repeater/repeater.py).

Zusätzlich erneut **192 unveränderte Upstream-Tests bestanden** (Client-Repeat,
Packet-Path/Hash, Identity, TX-Budget, Flood-RX-Delay, TX-Lock/ACK, Transit-Direct
und Modem-LBT; Aufruf wie in [sprint-2.md](sprint-2.md)).
`git diff --check`, Python-Kompilierungsprüfung und offline `--check-config`
für die Beispielkonfiguration waren erfolgreich. Beide Recherchecheckouts
blieben unverändert.
