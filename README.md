# meshcore-repeater – Sprint 2.2

Single-Radio-Software-Repeater für Linux/Raspberry Pi mit unverändertem
`openhop_core` (Commit `e07722ea96093752ac8b3c6772d653f8b68224bf`).
Flood-, Direct- und TRACE-Weiterleitung, MeshCore-Parser, Identität, Duplikatfilter
und TX-Timing stammen aus dem Core. Der Standardmodus bleibt **observe**.
Genau ein TCP-Modem ist zulässig; das zweite Modem bleibt unabhängig im bisherigen
OpenHop-Repeaterbetrieb. Die vorhandene `config.local.toml` wurde nicht geändert.

| Modus | Verarbeitung | TCP-Modem |
|---|---|---|
| `observe` | Alle Empfänge protokollieren, kein Dispatcher/Schlüssel nötig | Nur AUTH, PING, RX_START |
| `simulate` | Vollständiger hier implementierter Forwardingpfad mit Identität, Routing, Dedup und Timing; TX als Logereignis mit simulierter Airtime | Derselbe technisch gesperrte RX-only-Adapter |
| `repeater` | Derselbe Forwardingpfad mit echtem TCP-TX-Backend | RF-Startprüfung mit GET_VERSION/SET_CONFIG/GET_CONFIG; CAD/TX nur nach Freigabe und bei eindeutig freiem Kanal |

`mode = "repeater"` allein aktiviert **keinen** Sendebetrieb. Jeder Start benötigt
zusätzlich `--enable-rf-tx`, eine vorher separat initialisierte Schlüsseldatei und
eine vollständige `[radio]`-Konfiguration mit bewusst akzeptierter fehlender
Hardware-Rücklesung (`allow_unverified_hardware=true`).
Es gibt keinen Hot-Reload: Moduswechsel = Ctrl-C, vollständiges Prozessende,
Konfiguration ändern, neu starten. Wartende TX werden verworfen. Niemand muss
bestehende Dienste stoppen oder Firmware ändern, um die lokale Testsuite auszuführen.

## Installation und lokale Tests

Python ≥ 3.11; geprüft mit Python 3.13.5 auf Linux:

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
meshcore-repeater --config config.example.toml --check-config
```

Installation benötigt Git/Internet. Die Tests verwenden nur In-Memory-Backends
und dynamische Loopback-TCP-Ports. Auch der Test für `repeater` sendet ausschließlich
Bytes an einen lokalen Protokollsimulator. Temporäre Testschlüssel werden entfernt.
Testresultate und Quellenbefunde: [Sprint-2-Analyse](docs/sprint-2.md).

## Sichere Inbetriebnahme

Eine neue lokale Konfiguration aus `config.example.toml` anlegen, sofern noch keine
existiert. Eine vorhandene Konfiguration nicht überschreiben. Adresse/Port genau
des freigegebenen Labormodems eintragen, `mode = "observe"` belassen und offline prüfen:

```sh
meshcore-repeater --config config.local.toml --check-config
```

Der Check funktioniert nach der Installation vollständig offline (alternativ:
`python -m meshcore_repeater.cli --config config.local.toml --check-config`).
Er prüft TOML, Konfigurationsfelder und im Repeater-Modus die RF-Voraussetzungen,
öffnet weder Funk- noch MQTT-Verbindungen und liest oder erzeugt keine Identität.
Exit-Code 0 bedeutet gültig, 1 bedeutet Fehler. Er prüft keine Erreichbarkeit,
Hardware, Schlüsseldatei oder Verfügbarkeit von Zugangsdaten; diese Prüfungen
ersetzt er nicht.

Fehler nennen ein bekanntes Feld oder den TOML-Abschnitt und eine sichere Ursache,
z. B. `mqtt.port: expected integer 1..65535`. Werte, unbekannte Schlüsselnamen,
Dateipfade und rohe Parsermeldungen werden nicht ausgegeben. `private_key_file`
(bzw. `identity_path`) gehört vor die erste `[section]`/`[[radios]]` auf die oberste
TOML-Ebene. Dieselben sicheren Konfigurationsdiagnosen erscheinen im
Produktions-Preflight.

Erst nach bewusster Auswahl des freien Labormodems verbindet dieser Aufruf:

```sh
meshcore-repeater --config config.local.toml
```

In **observe und simulate** schreibt das Programm weiterhin keine Funkkonfiguration.
Die neue `[radio]`-Tabelle enthält explizite Sollwerte und ist zugleich die Quelle
für Airtime/Jitter. Alte Top-Level-Airtimefelder bleiben in diesen beiden Modi
kompatibel; sie dürfen nicht mit `[radio]` kombiniert werden. Die vorhandene lokale
Datei wurde nicht migriert. Treiber-Konstruktorlogs sind keine ausgelesenen Werte.

Im **repeater**-Modus prüft der Start die erwartete Firmware und wendet die
expliziten RF-Werte an; dasselbe geschieht bei jedem Reconnect. Bytegenaue
SET-Bestätigung und GET-Echo sind Pflicht. `rf_state` trennt `configured`, `applied`
und `verified`: Letzteres bleibt `null`, denn die geprüfte Firmware liest die
Parameter nicht aus dem Funkchip zurück. Ungeprüfte/fehlerhafte Verbindungen
bleiben TX-gesperrt. Details und Grenzen: [RF-Konfiguration](docs/radio-configuration.md).
`airtime_budget_factor = 99` ergibt einen Core-Budgetanteil von 1%; dies ist keine
automatische Prüfung der örtlichen Funkvorschriften oder der realen Duty-Cycle.

Für Simulation oder späteren Livebetrieb einmal **offline** initialisieren:

```sh
meshcore-repeater --config config.local.toml --init-identity
```

Diese Aktion öffnet kein Modem und beendet sich anschließend. Standardpfad:
`~/.local/share/meshcore-repeater/identity.key`, außerhalb des Repositorys.
Das Verzeichnis muss dem Benutzer gehören und Modus 0700 haben, die Datei 0600.
Vorhandene Schlüssel werden nie überschrieben oder bei Lesefehlern neu erzeugt.
Symlinks, Hardlinks, falsche Eigentümer/Rechte und ungültige Schlüssel werden
abgewiesen. Neue Schlüssel sind 32-Byte-Seeds; lesbar sind auch explizit lokal
bereitgestellte 64-Byte-MeshCore-Expanded-Keys. Kein Hex-Text/JSON-Import.
Schlüssel privat außerhalb von Git sichern; ohne Backup ändert Verlust die
Routingidentität. Es gibt keine Passphrase-Verschlüsselung oder Hardware-Keybox.

Danach `mode = "simulate"` setzen und regulär starten. `tx_simulated` zeigt
Weiterleitungen ohne RF-TX. `name` ist der lokale Betriebsname im Startup-Log;
Sprint 2 sendet keine automatischen Advertisements. Der öffentliche Schlüssel
erscheint im Startup-Log, private Schlüssel und Modemtoken niemals.
`token_env` benennt optional eine externe Umgebungsvariable; fehlt sie oder ist
sie leer, bricht der Start vor jeder Verbindung ab.

## Logs und Paketkennungen

`format = "jsonl"` liefert strukturierte Ereignisse auf stdout, Betriebslogs gehen
nach stderr. RX enthält Zeit, Radio-ID, Verbindungsgeneration, RSSI/SNR, Rohgröße,
numerischen und benannten Pakettyp/Routingmodus, Pfadhex, kodierte Pfadlänge,
Hashbreite, Hopzahl, Payloadlänge, Transportcodes und:

- `raw_sha256`: vollständiger SHA-256 über alle empfangenen Mesh-Paketbytes.
- `meshcore_id`: originaler `Packet.calculate_packet_hash()`; `packet_hash` bleibt
  als kompatibles Alias erhalten. Diese Kennung ist keine Signaturprüfung.

Bei gewöhnlichen Paketen ignoriert MeshCore Routingpfad und Transportcodes.
Identische Payloads mit unterschiedlich langem Pfad können daher dieselbe
MeshCore-ID, aber unterschiedliche Rohgrößen und Rohhashes besitzen. TRACE
bezieht dagegen die kodierte Pfadlänge ein. Ein Regressionstest reproduziert
beide Fälle. Die früher beobachteten konkreten Bytes liegen diesem Sprint nicht
als Fixture vor; ihre individuelle Ursache ist deshalb nicht nachgewiesen.
`valid` bedeutet ausschließlich erfolgreiches strukturelles Parsen.
Rohpayloads/entschlüsselte Nachrichten werden nicht geloggt. Jeder Empfang bleibt
sichtbar, auch wenn der Dispatcher seine Weiterleitung als Duplikat unterdrückt.

## Grenzen und Hardwarefreigabe

Dies ist ein transparenter Forwarding-Repeater, kein vollständiger Ersatz für
sämtliche MeshCore-Repeater-Firmwaredienste: keine Login-/Admin-/Telemetry-Server
oder lokale Nachrichtenentschlüsselung. Lokale DISCOVER-Antworten und Zero-Hop-Adverts
sind seit Sprint 3c ausdrücklich aktivierbar, standardmäßig aus.
Transportcodes werden gemäß Core weitergetragen; öffentliche Flood-Regionen sind
optional über die lokale TOML-Policy administrierbar (Sprint 3b).
Core-Duplikatfenster: 30 Sekunden. Floods haben zusätzlich Self-in-Path-Sperre,
Pending-Dedup und 180 Sekunden Cache ab erfolgreichem TX (begrenzt, nur RAM).
Prozessneustart leert die Caches; Self-in-Path bleibt wirksam. Paketfluten und
langsame Logsenken sind noch nicht durch begrenzte Queues abgesichert.
Simulation bildet keine RF-Kollisionen, CAD, Empfang während eigenem TX oder
Modemfirmware ab. Single-Radio-Betrieb hat zwangsläufig Empfangslücken während TX.

Die RX-only-Sperre gilt für diesen Prozess und den fixierten Treiber; fremde Clients
oder autonome Modemfirmware liegen außerhalb dieser Sperre. Ein bereits ans Modem
übergebenes TX kann beim Shutdown nicht zurückgerufen werden. Neue/ausstehende
Sendungen werden gesperrt, Tasks beendet und der RX-Thread gejoint.

**Noch kein Hardwaretest und keine reale Funkübertragung durchgeführt.** Die konkrete
Checkliste samt bewusstem Live-TX-Aufruf steht in
[Erster Hardwaretest](docs/hardware-test.md).

[Architektur](docs/architecture.md) · [Sprint-2-Befunde und Tests](docs/sprint-2.md)
· [historische Sprint-1-Analyse](docs/openhop-core-analysis.md) · [Roadmap](docs/roadmap.md)

## Routingdiagnose und Forwarding-Grenzen

Jedes RX hat nun eine eindeutige `rx_id` und eine `routing_decision` mit belegtem
Grund oder `unknown`. `dedup_key` zeigt die tatsächlich verwendeten ersten acht
Bytes der Core-Kennung. `tx_scheduled` protokolliert den ausgewählten Jitter;
`tx_simulated` erscheint erst nach abgeschlossener simulierter Airtime, mit
Ursprungskennung, neuem Rohhash und Start-/Endzeit. Planung ist kein TX-Nachweis.

19–22 Hops sind bei 1-/2-Byte-Pfadhashes zulässig; bei 3 Bytes endet ein gewöhnlicher
Flood-Pfad bei 21. Die Untersuchung enthält außerdem konkrete TRACE- und
Payloadpolicy-Grenzen des fixierten Core, die vor einer allgemeinen Livefreigabe
zu beachten sind. Ergebnisse, Logschema, Tests und Einordnung des kontrollierten
Live-TX: [Forwarding-Analyse](docs/forwarding-analysis.md).

## Sprint 2.1: TX-Validierung

Die bekannten Forwarding-Lücken werden jetzt lokal abgefangen: TRACE 63→64,
zu kurze Payloads, unzulässige Flood-Typen, zero-hop-only CONTROL und ungültige
ADVERT-Signaturen. Der Original-Core bleibt unverändert. Objekt- und Wireprüfung
laufen vor beiden TX-Backends und zusätzlich unmittelbar vor echten TX-Kommandos;
Fehler erzeugen `tx_blocked` mit eindeutigem Grund. Es wird nichts abgeschnitten.
Multipart bleibt ausdrücklich gesperrt, da der Core den Referenz-Sonderpfad nicht
implementiert. Weitere Unterschiede und die gesperrten Sicherheitsfälle stehen in
der versionsgebundenen Vergleichsmatrix.

Aktueller Stand, Tests und Bedingungen für den ersten manuellen RF-Test:
[Live-TX-Readiness](docs/live-tx-readiness.md). Ohne bestätigte reale Modemwerte,
Antenne und Einsatzland besteht noch keine konkrete Funkfreigabe. Die bisherigen
Diagnoseberichte beschreiben den damaligen Stand vor diesen Korrekturen.


## Sprint 2.2: RF-Startprüfung

Die unterstützte Kombination ist zunächst `heltec_v3_sx1262` mit erwarteter
Firmwarekennung `v1.4.0-heltec`. Die Versionskennung allein beweist keinen Build
oder Hardwarezustand. Andere Profile müssen vor einer Freigabe geprüft werden.
Die Beispielkonfiguration enthält sämtliche RF-Werte, startet aber weiterhin in
`observe` und akzeptiert fehlende Hardwareverifikation standardmäßig **nicht**.
Ein bewusster Live-Start konfiguriert ausschließlich das dafür freigegebene
Labormodem; Observe/Simulate und die zweite Installation bleiben unverändert.

Quellen, Parameterbereiche, Bestätigungsgrenzen, Fehler- und Reconnectverhalten,
Tests sowie manuelle Freigabeschritte: [radio-configuration.md](docs/radio-configuration.md).

Lokaler Prüfstand Sprint 2.2: **364 Projekttests + 192 Upstream-Tests bestanden**,
keine Hardwareverbindung und kein RF-TX.

## TX-Schedulerdiagnose

Jitter ist keine garantierte Sendezeit: Airtimebudget und TX-Lock können Forwards
wesentlich länger verzögern. Neue Ereignisse trennen Planung, Budgetwartezeit,
Zulassung, Backendaufruf, Socketwrite und Modemantwort. Der derzeitige Core hat
keine begrenzte Forwardingqueue oder Altersgrenze. Befunde zum PATH mit sechs
Minuten Verzögerung, TRACE, Pending-Duplikaten und Tests:
[TX-Scheduler-Analyse](docs/tx-scheduler-analysis.md).

Prüfstand Schedulerdiagnose (2026-10-22): **373 Projekttests einschließlich neun
neuer Schedulerfälle sowie 192 Upstream-Tests bestanden**. Timingwerte unverändert.


## Sprint 3a/3b: RoutingPolicy und Regionen

Optionaler Abschnitt `[routing_policy]` mit `mode = "disabled" | "observe" | "enforce"`
und `flood_max`, `flood_max_unscoped`, `flood_max_advert` (Integer 0..64).
Defaults: disabled und 64/64/8. Ein Flood wird bei **empfangenen Hops >= Limit**
gesperrt; alle zutreffenden Limits wirken gemeinsam. Direct/TRACE behalten ihre
bestehenden Regeln. Policy-observe protokolliert nur, Policy-enforce verhindert
TX-Planung; der separate Betriebsmodus und sämtliche RF-Gates bleiben maßgeblich.
Keine Änderung vorhandener lokaler Konfigurationen. Sprint 3b ergänzt optional
`[regions]` mit `[[regions.entries]]`: öffentliche Regionsnamen, Parent und
`allow_flood` (Default false). Die Prüfung verwendet paketabhängige Core-Transportcodes,
kennt Wildcard, unbekannte/gesperrte Regionen und mehrdeutige Matches. Ohne diesen
Abschnitt bleibt die Hop-only-Policy erhalten. Private Regionen sind noch nicht
unterstützt; Home/Default sind ausschließlich vorbereitete Metadaten.
Konfiguration, Referenzabweichungen und Tests: [RoutingPolicy](docs/routing-policy.md).


## Sprint 3c: DISCOVER und Anzeigename

```toml
[repeater]
name = "TestPeater"
discoverable = false
advert_interval = 0
```

`discoverable=true` aktiviert lokale DISCOVER-Antworten. `advert_interval=120`
aktiviert signierte Zero-Hop-Adverts alle 120 Sekunden (erster Lauf nach dem
Intervall). Der Anzeigename wird durch ADVERT bekannt, nicht durch DISCOVER_RESP.
Public Key und Identitätsdatei bleiben unverändert. Beide Funktionen verwenden
bestehende TX-/Airtime-/RF-Gates; in simulate ausschließlich Simulation, in observe
kein TX. Keine Flood-Adverts. Optionale Position und since-Semantik, Referenzabweichungen,
Tests und [manueller MeshCore-App-Test](docs/discovery.md) sind dokumentiert.


## Sprint 3d: öffentliche Informationsabfragen

Im bestehenden `[repeater]`-Abschnitt stehen zusätzlich `public_info = false` und
`owner_info = ""` zur Verfügung. Mit bewusst gesetztem `public_info = true` beantwortet
der Repeater ANON_REQ für Regionsliste (0x01), Name/Owner (0x02) und Basic Clock (0x03).
Die Option ist unabhängig von `discoverable`; Identität und Public Key bleiben gleich.

Core übernimmt ECDH, MAC-Prüfung und verschlüsselte RESPONSE-Pakete. Antworten nutzen
nur gültige angegebene Direct-Rückwege, einschließlich Zero-Hop, und die bestehende
TX-Strecke. Keine Flood-Antworten, keine Login-/Admin-Rechte. Eigenes Limit: vier
Informationsanfragen je 180-Sekunden-Fenster. Bei deaktiviertem Repeating gibt es
keine Antwort, damit die bestehende Airtime-Prüfung nicht umgangen wird.

Formate, Referenzgrenzen, Testergebnisse und Anleitung für **Get Owner Info / Request
Name / Discover Scopes**: [ANON_REQ-Informationsabfragen](docs/anonymous-requests.md).


## Sprint 3e: Flood-Loop-Prävention

Floods mit eigenem Hash in einem vollständigen Hop-Eintrag werden unabhängig von
Cacheablauf mit `self_in_path` gesperrt. Unterstützung für 1-/2-/3-Byte-Pfadhashes;
keine Substring-Suche. Pro Paketkennung und Verbindungsgeneration bleibt höchstens
eine Flood-Weiterleitung aktiv. Erfolgreiche Flood-TX erhalten zusätzlich ein
180-Sekunden-Fenster (maximal 4096 Einträge); aktive Reservierungen maximal 1024.
Direct/TRACE und Core-Timing bleiben unverändert. Kurze Pfadhashes können kollidieren:
die Sperre entspricht der strikten Firmware-Loopstrategie.

Ursache, Logfelder, rekonstruierte Loopsequenzen und Regressionen:
[Flood-Loop-Prävention und Dedup](docs/flood-loop-prevention.md).

## Docker-Produktionsbetrieb

Ein gemeinsamer Checkout und ein Image versorgen `rodeland` und `ost`. Jede Instanz
hat eine eigene `.env`, TOML-Regeln und bestehende Schlüssel unter `instances/`.
Die [Sprint-3k-D-Anleitung](docs/sprint-3k-d.md) enthält Templates, Environment-Referenz
und die manuelle Migration vom bisherigen Zwei-Checkout-Betrieb.
[Identity-Import/Export](docs/identity.md) funktioniert direkt mit
`python3 tools/identity.py import` bzw. `export`, ohne Installation auf dem Host.
Die optionale Public-Key-Prüfung läuft separat im vorhandenen Docker-Image.

Auf dem eingerichteten Raspberry Pi im Projektverzeichnis:

```bash
docker compose build rodeland
docker compose up -d --no-deps rodeland
docker compose up -d --no-deps ost
docker compose logs -f --tail=100
```

Konfiguration und bestehende Identity liegen außerhalb des Images an den
pro Service in `compose.yaml` angegebenen Hostpfaden und werden schreibgeschützt eingebunden.
Einrichtung, Startprüfungen, Updates und Rückkehr zu einem früheren Git-Stand:
[Docker-Compose-Anleitung](docs/deployment.md).

## Optionales MQTT-Observing (Sprint 3g / 3i)

[Konfiguration für West/Ost, Protokollprüfung und Noise-Floor-Grenze](docs/sprint-3g.md).
MQTT ist standardmäßig aus. RX wird vor Deduplication/Routing mit vollständigem
Public Key als Observer-ID publiziert. Der aktuelle OpenHop-TCP-Noise-Cache hat
keine Gültigkeits-/Altersmetadaten; deshalb wird er als nicht verfügbar gemeldet.

Multi-ACKs und SD-schonende Protokollierung sind pro Instanz konfigurierbar:
[Anleitung, Referenzabgleich und Grenzen](docs/sprint-3h.md). Standard ist weiterhin
keine zusätzliche ACK-Aussendung; lokale Paketdiagnose erfordert jetzt
`[logging] level = "DEBUG"`. MQTT-Observing bleibt unabhängig davon vollständig.

OnAir und BSMesh können gleichzeitig über unabhängige `[[mqtt]]`-Einträge
arbeiten. Bestehendes `[mqtt]` bleibt gültig. [Konfiguration, JWT-Referenzabgleich
und Tests für Sprint 3i](docs/sprint-3i.md).

## Virtueller Companion: Basisanschluss (Sprint 3k-A)

Ein optionaler, standardmäßig deaktivierter TCP-Companion besitzt eine eigene
Identität und beantwortet den Basis-Handshake ohne Funkzugriff.
[Umfang, Konfiguration, Offline-Tests und offene 3k-B-Abnahme](docs/sprint-3k-a.md).
Das vollständige RemoteTerm-Setup ist in diesem Zwischenstand noch nicht verfügbar.
