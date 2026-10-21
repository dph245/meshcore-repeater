# meshcore-repeater – Sprint 2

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
| `repeater` | Derselbe Forwardingpfad mit echtem TCP-TX-Backend | Zusätzlich CAD und TX, nur mit Freigabe und eindeutig freiem Kanal |

`mode = "repeater"` allein aktiviert **keinen** Sendebetrieb. Jeder Start benötigt
zusätzlich `--enable-rf-tx` und eine vorher separat initialisierte Schlüsseldatei.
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

Erst nach bewusster Auswahl des freien Labormodems verbindet dieser Aufruf:

```sh
meshcore-repeater --config config.local.toml
```

Das Programm schreibt **keine Funkkonfiguration**, weder beim Start noch beim
Reconnect. Die TOML-Angaben `spreading_factor`, `bandwidth`, `coding_rate` und
`preamble_length` beschreiben bestehende Einstellungen nur für Airtime/Jitter.
Die Treiber-Konstruktorlogs zeigen Defaultwerte, keine ausgelesenen Einstellungen.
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
sämtliche MeshCore-Repeater-Firmwaredienste: keine Advert-/Discovery-Automatik,
Login-/Admin-/Telemetry-Server, lokale Nachrichtenentschlüsselung oder Region-ACLs.
Transportcodes werden gemäß Core weitergetragen; keine administrierte Scope-Policy.
Duplikatfenster: 30 Sekunden, nur RAM; Prozessneustart leert es. Paketfluten und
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
