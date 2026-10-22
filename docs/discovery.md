# Sprint 3c: lokale DISCOVER-Antworten und Repeater-Advertisements

Stand 2026-10-22. Single Radio; keine Änderungen an Scheduler, produktiver TOML,
Modems oder Diensten. Beide Dienste sind standardmäßig aus. Der Anzeigename wird
über ein signiertes ADVERT bekanntgegeben, **nicht über DISCOVER_RESP**. Beide
Nachrichten gehören über den bestehenden Public Key zur selben Identität.

## Konfiguration

Optional, zusätzlich zur bisherigen Konfiguration:

```toml
[repeater]
name = "TestPeater"
discoverable = true
advert_interval = 120 # Sekunden; 0 = aus, erlaubt 120..86400
# discovery_modified_at = 0 # uint32 Epoch-Sekunden; persistenter since-Vergleich
# latitude = 52.0           # nur als explizites Paar
# longitude = 10.0
```

Defaults: `name` nicht gesetzt (verwendet bisherigen Top-Level-Namen),
`discoverable=false`, `advert_interval=0`, `discovery_modified_at=0`, keine Position.
Der Top-Level-`name` bleibt lokale logische Repeater-ID; `[repeater].name` ist der
On-Air-Anzeigename. Beide sind von Radio-ID und Betriebssystemhostname unabhängig.
Konfiguration und Dienste gehören jeweils einer logischen Repeaterinstanz.

Namensänderungen ändern **weder Identitätsdatei noch Public Key**. Es gibt keine
automatische Schlüsselneuerzeugung. Konfigurationsänderungen benötigen einen bewusst
veranlassten Neustart. Alte Dateien ohne `[repeater]` bleiben unverändert nutzbar.
Die Displaynamenprüfung greift bei explizitem Displaynamen oder aktivierten Diensten;
rein historische lokale Betriebsnamen bei ausgeschalteten Diensten bleiben gültig.

Die Firmware verbietet `[` `]` `\` `:` `,` `?` `*`. Zusätzlich weist die Anwendung
leere/Whitespace-Namen und Steuerzeichen zurück. Maximal 31 UTF-8-Bytes ohne Position,
23 mit Position: Appdata hat insgesamt 32 Bytes, davon 1 Flagbyte und gegebenenfalls
8 Positionsbytes. Die Firmware kürzt längere Namen an einer gültigen UTF-8-Grenze;
wir lehnen sie ab, damit der konfigurierte Name vollständig übertragen wird. Core
kürzt sonst nur Bytes und könnte Mehrbytezeichen teilen. Positionen sind nur bei
explizitem Latitude/Longitude-Paar aktiv, auch `(0,0)` ist dann eine echte Position.

## Referenzprüfung und wiederverwendete APIs

MeshCore-main wurde am 2026-10-22 abgefragt: Commit
`81dbae592ffad40b4212bc0b37e82b38da08f4bc`.
Installiertes Core: **1.1.3**, Commit `e07722ea96093752ac8b3c6772d653f8b68224bf`.

- [MyMesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp):
  `onControlDataRecv`, `getRetransmitDelay`, `createSelfAdvert`, lokale Advert-Timer.
- [CommonCLI.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/CommonCLI.cpp):
  `isValidName`, `buildAdvertData`, `region save` und `discovery_mod_timestamp`.
- [payloads.md](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/docs/payloads.md):
  CONTROL-DISCOVER-Layouts.
- [RateLimiter.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/RateLimiter.h),
  [MyMesh.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.h):
  Fensteralgorithmus und `isHiddenNode`.
- [Core ControlHandler](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/handlers/control.py)
  übernimmt Route-/Hopprüfung und Requestdekodierung.
- [Core PacketBuilder](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_builder.py)
  übernimmt DISCOVER_RESP, SNR-Kodierung, Direct-Advert, Zeitstempel, Flags und Signatur.

Kein Core-Patch, keine eigene Paket-, Signatur- oder Kryptografieimplementierung.
Core hat keinen fertigen Repeater-Discovery-Responder mit Firmware-Limiter und
Konfigurationsregeln; diese dünne Anwendungsschicht ergänzt `LocalServices`.

## DISCOVER-Verhalten

Nur CONTROL-Subtype `0x80` (oberes Nibble) auf Direct/Transport Direct mit null Hops
wird lokal angenommen. Core zählt Hops korrekt auch bei 2-/3-Byte-Pfadmodus.
Mindestens 6 Payloadbytes; `since` wird erst ab 10 Bytes gelesen. Wie die Firmware
ignorieren wir zusätzliche Bytes und behandeln Länge 7..9 als `since=0`.
Typfilter muss Bit `1 << 2` enthalten: REPEATER ist **2**, nicht 1 (ein älteres
Core-Docstring-Beispiel nennt hier fälschlich 1).

Antwort nur bei `discovery_modified_at >= since`, inklusive Gleichheit.
`discovery_modified_at` ist bewusst ein explizites persistentes TOML-Feld, kein
zufälliger Bootzeitstempel. In der Referenz aktualisiert `region save` diesen Wert;
eine reine Namensänderung tut es nicht. Die Anwendung hat noch keine entsprechende
Region-Save-CLI: der Betreiber kann bei einer Regionsänderung den Epochwert in der
TOML mitpflegen. Standard 0 beantwortet normale Anfragen mit `since=0`, spätere
`since`-Werte erst nach entsprechender Konfiguration.

Antwort: Route Direct, Pfad leer, Payload `0x92`, ein signed SNR*4-Byte, unveränderter
Little-Endian-Tag und 8 oder 32 Bytes des bestehenden Public Keys. Core multipliziert
SNR in dB mit 4, schneidet Richtung null ab, begrenzt auf int8 und kodiert als Byte.
Kein Name, keine Position, keine Nutzdatenentschlüsselung in DISCOVER_RESP.

Limiter: maximal vier gültig formatierte Anfragen pro 120-Sekunden-Fenster, je Instanz.
Wie in der Firmware verbrauchen auch nicht passende Typfilter und `since`-Werte
Kapazität, weil der Limiter vorher geprüft wird. Kein Sliding Window; der erste
Request nach Ablauf beginnt das neue Fenster. Der Zustand ist RAM und wird beim
Prozessneustart zurückgesetzt, nicht beim TCP-Reconnect. Python vermeidet den
uint16-Zählerüberlauf der Referenz. Ausgeschaltete Dienste verbrauchen keine Kapazität.

Antwortdelay: `4 * uniform_integer(0, 5 * floor(estimated_airtime_ms * 0.5))`,
entsprechend dem Firmwaredefault `tx_delay_factor=0.5` und der DISCOVER-Verbreiterung
um Faktor 4. Die Airtimeberechnung kommt aus Core mit dem vorhandenen RF-Profil.
Der Direct-Forward-Jitter des Core wäre hier falsch; dessen Werte werden nicht geändert.
Die Formel ist nur der geplante Delay: vorhandenes Airtime-Budget und Queue können
den tatsächlichen TX später zulassen.

**Bewusste Hidden-Abweichung:** Firmware ist hidden, wenn beide Advert-Timer 0 sind,
und antwortet außerdem bei `disable_fwd` nicht. Hier ersetzt `discoverable` die
implizite Hidden-Kopplung: Discover kann ohne regelmäßige Adverts aktiviert werden.
Deaktiviertes Repeating unterdrückt weiterhin Antworten. Beide neuen Dienste sind
ab Werk aus, anders als die Advert-Defaults neuer Firmwareinstallationen.

## TX-Sicherheit und Advert-Timer

Lokale Antworten werden vor dem Forwardbuilder behandelt und nie als Flood-Forward
geplant. Flood-Hop-/Regions-ACLs gelten ihnen nicht: die Antwort bleibt Zero-Hop.
Ein empfangenes DISCOVER_RESP wird ebenfalls nicht weitergeleitet.

Die bestehende allgemeine TX-Validierung lässt zusätzlich ausschließlich kanonische
Repeater-DISCOVER_RESP mit Direct-Route, null Hops und Payloadlänge 14/38 zu. Der
separate Forward-Eingangsvalidator sperrt weiterhin alle High-Bit-CONTROL-Pakete.
Damit entfällt keine Forwardingsperre, während lokal erzeugte Antworten alle
folgenden Backend- und Radio-Gates passieren können.

Alle lokalen TX verwenden `ManagedDispatcher.send_packet(wait_for_ack=False)` und
damit den unveränderten Core-TX-Lock, Airtime-Budget, finalen Backendcheck und im
Live-Modus vorhandene CAD/LBT-Strecke. Eine Antwort wartet nicht auf ein Protokoll-ACK.
An den Empfang gebundene Antworten behalten die Verbindungsgeneration: Reconnect
verwirft alte Antworten; Shutdown bricht Aufgaben ab und protokolliert ihr Ergebnis.

Adverts: Core `create_direct_advert`, Typ REPEATER, aktueller Epoch-Zeitstempel und
Ed25519-Signatur über Public Key + Zeitstempel + Appdata. Erster Timerlauf **erst nach
dem konfigurierten Intervall**, kein sofortiges Startup-Advert. Danach Intervall
ab Abschluss des vorherigen Laufs, keine wachsende Ansammlung periodischer Aufträge.
Keine automatische Advert-Antwort auf DISCOVER und keine Flood-Advertisement-Funktion.
`advert_interval=0` schaltet den Timer vollständig aus.

`simulate` führt ausschließlich simulierte TX aus. `observe` initialisiert in der
CLI keinen Sender/keine Dienste und bleibt strikt RX-only; dort erscheinen weiterhin
RX-Logs, keine DISCOVER-Antworten. Auch ein direkt getesteter Service im Observe-Modus
blockiert TX. Repeatermodus benötigt unverändert explizite RF-Freigabe, Firmware-/RF-
Prüfung und `--enable-rf-tx`. Neue Optionen können diese Sperren nicht umgehen.

## Strukturierte Ereignisse

`discover_request`: RX-ID, Request-Tag, Prefix-Modus, Radio-ID, logische Repeater-ID,
Modus und Annahme-/Ablehnungsgrund (`invalid_request`, `discoverability_disabled`,
`repeater_disabled`, `observe_tx_blocked`, `rate_limited`, `type_filter_mismatch`,
`since_not_modified`, `invalid_snr`, `accepted`).

`discover_response_scheduled` ergänzt `planned_delay_ms`; `discover_response_result`
meldet Erfolg, Simulation/Bestätigung, Fehler, Verbindungswechsel oder Abbruch.
`advert_scheduled`/`advert_result` führen zusätzlich den Anzeigenamen. Die gewöhnlichen
TX-Backendereignisse bleiben erhalten. Lokale Pakete bekommen ihre eigene Paketkennung
und werden nicht fälschlich als Forwardkopie der DISCOVER-Anfrage protokolliert.
Keine privaten Schlüssel und keine Payloads in den neuen Ereignissen.

## Tests

`tests/test_local_services.py`: bytegenaue Request/Response-Vektoren (Tag, SNR, Prefix),
Payloadgrenzen einschließlich 7..9, Routing-/Hopgrenzen, since-Gleichheit, Typfilter,
Limiter/Fenster/Instanzisolierung, deaktivierte Dienste, Scope-Bypass ausschließlich
für lokale Zero-Hop-Antworten, Advert-Signatur/-Dekodierung und Position einschließlich
(0,0), Namen, unveränderte persistente Identität, fehlgeschlagener TX, Timer,
Reconnect und Abbruch vor Jobstart. Kein Test benötigt Hardware oder Funk.
Abschlusslauf: **571 Projekttests bestanden** (20,52 s), darunter **65 neue
Diensttests**. Vollständige unveränderte Core-Suite: **1.827 Tests bestanden**
(73,39 s). Beispiel-TOML mit `--check-config` und `git diff --check` erfolgreich.
Die Tests nutzten nur In-Memory-Backends und lokale Loopback-Testmodems, kein RF.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -o addopts= -q .research/openhop_core/tests
.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config
```

## Manueller Praxistest mit der MeshCore-App

Diese Schritte sind für eine spätere **bewusste Livefreigabe**; sie wurden hier nicht
ausgeführt. Kein automatisches Stoppen eines bestehenden Dienstes und kein paralleler
Prozess auf demselben Modem. Die vorhandenen [Hardwaretest-Schritte](hardware-test.md)
und RF-Prüfungen bleiben maßgeblich.

1. Separate Testkonfiguration vorbereiten, bestehende `identity_path` beibehalten.
   Obigen `[repeater]`-Block mit `TestPeater`, `discoverable=true`, `advert_interval=120`
   ergänzen. Zunächst mit `--check-config` prüfen, danach optional `mode="simulate"`
   nutzen: RX-Requests erzeugen nur simulierte Antworten/Adverts.
2. Erst nach bewusster RF-Freigabe mit `mode="repeater"` und `--enable-rf-tx` starten.
   Ein unabhängig betriebenes MeshCore-Companion-Gerät mit bereits kompatiblem
   Funkprofil in Reichweite verwenden; weder Modem noch Firmware umkonfigurieren.
3. MeshCore-App mit diesem Companion verbinden. Die Funktion zur Suche nach nahen
   Nodes/Repeatern (DISCOVER; Bezeichnung abhängig von Appversion) auslösen, Typfilter
   Repeater wählen, falls angeboten. Zunächst ohne `since`-Filter testen.
4. Im JSON-Log `discover_request: accepted`, `discover_response_scheduled` und
   `discover_response_result: tx_confirmed` mit identischem Tag prüfen. Die App soll
   die Repeater-ID bzw. deren Prefix sehen; ein noch fehlender Name ist an dieser
   Stelle erwartbar. TX-Ergebnis zusätzlich mit der App-Beobachtung abgleichen.
5. Mindestens das Advert-Intervall plus etwaige Airtime-Wartezeit abwarten. Nach
   `advert_result: tx_confirmed` sollte ein empfangenes Advert denselben Public Key
   in der App dem Namen `TestPeater` zuordnen. Gegebenenfalls Node-Liste aktualisieren
   bzw. den empfangenen Kontakt übernehmen. Ein Prefix allein ist kein Namensbeweis.
6. Optional fünf Suchanfragen innerhalb eines Fensters auslösen und Logtags prüfen:
   höchstens vier werden zugelassen; erst ab dem neuen 120-Sekunden-Fenster weitere.
   Appseitiges Caching/Throttling kann die tatsächlich gesendete Requestzahl reduzieren.
7. Nach dem Test Timer und Discoverability in der Testkonfiguration deaktivieren
   und den Testprozess bewusst beenden. Kein Flood-Advert aktivieren.

Ein Live-Test wurde nicht durchgeführt. Appdarstellung, reale SNR und CAD/LBT unter
Funklast benötigen diesen kontrollierten Praxistest; lokale Simulation beweist sie nicht.
