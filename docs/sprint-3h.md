# Multi-ACK und SD-schonender Betrieb

Pro Instanz in der bereits eingebundenen TOML-Datei:

```toml
[ack]
extra_transmissions = 1
spacing_ms = 300

[logging]
level = "INFO"
statistics_interval = 300
warning_interval = 60
```

Ohne diese Tabellen gelten `0`, `300`, `INFO`, `300`, `60`. `0` sendet nur den
normalen ACK. `1` sendet einen Multipart-ACK und danach den normalen ACK.
`2` und `3` sind **experimentell** und senden entsprechend zwei/drei Multipart-
Frames vor dem normalen Abschluss. Die ursprüngliche Bestätigung einschließlich
aller Erweiterungsbytes bleibt erhalten; der Repeater bestätigt keine Nachricht
selbst. MQTT-Observer, Hashes, IDs und vollständige Empfangsdaten bleiben gleich.

`spacing_ms` gilt lokal, nicht netzweit. Zulässig sind 100..5000 ms. Das Wire-Feld
hat vier Bits (bis 15); der Betriebsgrenzwert ist bewusst 3 zusätzliche Frames,
um Queue und Airtime auf höchstens vier Aussendungen pro angenommener Folge zu
begrenzen. Die Abstände beziehen sich wie in MeshCore auf geplante Sendestarts,
nicht auf eine zusätzliche Pause nach Ende der Funkübertragung. Airtime und
belegte TX-Queue können sie verlängern. Nach verspäteter TX-Zulassung wird der
nächste Termin von dieser Zulassung aus berechnet; es gibt keinen Aufholburst.
Die exakte HF-Startzeit bleibt wegen CAD/LBT unter Kontrolle des Modems. Vor dem ersten Frame bleibt der bisherige Core-Jitter wirksam.

Eingehende Multipart-ACKs verwenden für die Wartezeit `(remaining + 1) * 300 ms`
wie MeshCore. Ihr Wire-Format enthält keinen konfigurierbaren Abstand. Unterschiedliche
Abstände im Netz sind deshalb experimentell; insbesondere längere Abstände können
zu Überlappungen mit der Weiterleitung des nächsten Repeaters führen.

Für Dauerbetrieb `INFO` verwenden: Start/Stop, Verbindungswechsel, RF-Zustand und
alle fünf Minuten kumulative Statistik seit Prozessstart. Die Statistik enthält
RX, Routingentscheidungen/Verwerfungsgründe, erfolgreiche TX, normale/zusätzliche
ACKs, Airtime, offene Queue/Folgen sowie MQTT-Publikationen, Queue-Verluste,
Ablauf, Fehler und Verbindungen. Eine Routingentscheidung „forwarded“ bedeutet
geplant; `tx_success` zählt abgeschlossene Sendungen. MQTT `published` umfasst
alle Observer-Themen und zählt bestätigte Veröffentlichungen, keinen Empfang
auf OnAir. Bei Abbruch einer MQTT-Verbindung ist eine einzelne In-flight-
Veröffentlichung möglicherweise zugestellt; `failures` ist kein exakter Verlustzähler.

Für eine zeitlich begrenzte Diagnose `level = "DEBUG"` einstellen und mit dem
bestehenden Befehl `docker compose up -d --build` übernehmen. Danach wieder auf
`INFO` zurückstellen und denselben Befehl verwenden. DEBUG enthält Einzelpaket-
Metadaten, Routing und TX-Diagnose und erzeugt deutlich mehr Schreibvolumen.
`WARNING`/`ERROR` unterdrücken auch periodische INFO-Statistiken. Wiederkehrende
Python-Warnungen/Fehler werden pro Meldungsvorlage gedrosselt; die nächste sichtbare
Meldung enthält die Zahl unterdrückter Wiederholungen. Ereignisfehler werden
zusätzlich in den Statistiken gezählt. Zustandswechsel bleiben sichtbar.

WF-Rodeland und WF-Ost verwenden weiterhin ihre getrennten Compose-Projekte,
Konfigurationsdateien und Identitäten. Die Tabellen können unabhängig voneinander
abweichen. Keine neue Umgebungsvariable erforderlich. Produktive lokale Dateien
wurden für diesen Sprint nicht geändert und kein Deployment durchgeführt.

## Referenz und Unterschiede

Am 24.10.2026 geprüft und am 25.10.2026 erneut abgeglichen: offizielle
[Mesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/main/src/Mesh.cpp),
[Packet.cpp](https://github.com/meshcore-dev/MeshCore/blob/main/src/Packet.cpp) und
[MyMesh.h](https://github.com/meshcore-dev/MeshCore/blob/main/examples/simple_repeater/MyMesh.h).
Zusätzlich gilt die [Sechs-Byte-ACK-Untersuchung](direct-ack-investigation.md).

`routeDirectRecvAcks` erzeugt absteigend Multipart-ACKs und einen normalen Abschluss.
`createMultiAck` setzt den Payload-Präfix `(remaining << 4) | 3`; danach folgen
sämtliche ACK-Bytes. `forwardMultipartDirect` entfernt diesen Präfix, entfernt
den eigenen Hop und verzögert die neue Folge um `(remaining + 1) * 300`.
`getExtraAckTransmitCount` liefert in der Basis 0 und im Repeater die Preference
`multi_acks`. Die Ausgänge sind gewöhnliches DIRECT, auch bei TRANSPORT_DIRECT-
Eingängen. Hashbreiten 1/2/3 sind unterstützt; 4 ist reserviert.

Die Referenz dedupliziert Multipart mit einem temporären Paket ohne Präfix,
behält dabei aber den Multipart-Typ im Hash. Ein normaler ACK hat einen anderen
Hash. Der Python-Adapter verwendet bewusst eine zusätzliche gemeinsame
ACK-Reservierung aus Typ ACK und vollständiger Payload: Multipart-Varianten und
normaler Abschluss lösen während einer offenen Folge keine zweite Folge aus.
Diese strengere Unterdrückung verhindert Wiederholungsketten und gilt auch über
die Core-Seen-TTL hinaus bei Airtime-Stau. Observer-/Wire-Hashes werden dadurch
nicht verändert. Nach Abschluss gilt wieder das bestehende Seen-Fenster.
Fremdhop-Pakete reservieren nichts. Bereits leere DIRECT-Pfade werden nicht relayed;
ein durch Entfernen des letzten eigenen Hops leer gewordener Pfad wird gesendet.

Maximal 256 ACK-Folgen dürfen offen sein. Weitere werden mit `ack_queue_capacity`
verworfen, ohne zusätzliche Frames zu erzeugen. Jede Aussendung durchläuft den
bestehenden Sendefunnel, TX-Lock und Airtime-Prüfung; die vorhandene Reihenfolge
der Scheduler-Zulassung bleibt erhalten. Der Core hat keine separate numerische
Prioritätsqueue wie die C++-Firmware; dieser Sprint führt keine solche Queue ein.
Reconnect/Shutdown brechen alte Folgen ab. Sendeverluste erzeugen keine Retries;
ein fehlgeschlagener Zusatzframe verhindert den abschließenden ACK-Versuch nicht.
Bei maximaler ACK-Payload (184 Bytes) passt der Multipart-Präfix nicht mehr:
Zusatzframes entfallen mit Zähler `ack_extra_skipped`, der normale ACK bleibt.

## Schreibzugriffe

Vorher gelangten RX sowie Routing-, Policy-, Queue- und TX-Ereignisse direkt über
`print` auf stdout, unabhängig vom Python-Log-Level. Docker `json-file` schreibt
stdout/stderr auf den Host. Rotation begrenzt nur den belegten Platz. Nun filtert
ein gemeinsamer Ereignislogger **vor** JSON-Serialisierung/Ausgabe; MQTT wird
vorher unabhängig davon bedient. Interne Diagnoseobjekte bleiben im RAM.

Der eingebundene Core schreibt Paketdetails ursprünglich ebenfalls auf INFO;
der Adapter stuft diese Meldungen auf DEBUG zurück. Python-Logging geht auf
stderr, ohne FileHandler. Zusätzliche laufende Logdateien
oder eine Datenbank existieren nicht. Identity wird beim normalen Start nur gelesen.
Der optionale passive Status-Snapshot (`MESHCORE_STATUS=1`) schreibt alle zwei
Sekunden nach `/run/meshcore-repeater`; Compose setzt die Variable nicht und mountet
diesen Pfad ohnehin als tmpfs. Kein neuer periodischer Prozess. Noise-Monitoring
bleibt erhalten, lokale Einzelmessungen erscheinen nur bei DEBUG. Docker behält
read-only, Non-root, read-only Bind-Mounts, `unless-stopped`, deaktivierten
Healthcheck und die bisherige begrenzte Logrotation.

Der reproduzierbare synthetische Test `test_volume_and_aggregates` speist 10.000
RX mit je einer Routing- und TX-Meldung ein. Vergleich der UTF-8-Ausgabebytes:
vorher **24.130.000 Bytes**, INFO mit Abschlussstatistik **248 Bytes**. Das ist eine
Messung der Anwendungsausgabe, keine Messung physischer SD-Schreibzugriffe.
Docker-JSON-Hüllen, Dateisystem/Journaling und sonstige Host-Dienste sind nicht
enthalten; DEBUG entspricht für diese Last weiterhin dem ausführlichen Archiv.

## Abschlussprüfung vom 25.10.2026

Der vorhandene Stand aus Commit `52b7672` wurde fortgeführt, nicht neu aufgebaut.
Beim erneuten Referenzabgleich wurde das Timing korrigiert: `spacing_ms` wird
zwischen TX-Zulassungen geplant, statt nach jeder Übertragung zusätzlich zur
Airtime zu warten. Nach Queue-/Budget-Stau verschiebt sich der Folgetermin mit.
Die Diagnose enthält nun außerdem die tatsächlichen geplanten Wire-Hashes jedes
Zusatzframes. Unkontrollierter Exception-Text des Backends wird vor dem Core-
Logging auf die Fehlerklasse begrenzt, auch bei DEBUG.

Ergebnisse:

```text
.venv/bin/python -m pytest -q
975 passed in 57.49s

.venv/bin/python -m pytest tests/test_multi_ack.py tests/test_event_logging.py -q
79 passed in 7.97s

.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config
Configuration valid: one radio, mode=observe; no connection opened

git diff --check
Exit 0
```

Die Timing-Tests verwenden zusätzlich eine virtuelle Uhr: 50 ms Airtime dürfen
nicht aus 300 ms Abstand 350 ms machen; fünf Sekunden Queue-Stau dürfen keine
Aufholfolge erzeugen. Multipart-Empfang wird auch mit `remaining=0` und `15`
(volle Feldbreite) geprüft. Der periodische Statistiktest verwendet einen
kontrollierten Timer und ein Radio ohne I/O; die frühere Echtzeitvariante konnte
im gemeinsamen Sandbox-Lauf in Timeout/Teardown hängen. Reale Threads und TCP
werden weiterhin durch die bestehenden lokalen Loopback-Simulatoren geprüft.
Die Gesamtsuite umfasst MQTT unter INFO/DEBUG/WARNING/ERROR, bisherige
Sechs-Byte-ACK-, Flood-, Reconnect-, Policy-, Deployment- und Preflight-Regressionen.

Kein produktiver Container wurde verändert oder gestartet, kein echtes Modem
oder MQTT-Broker kontaktiert, keine reale Funkübertragung und kein Deployment.
Eine Hardware-Abnahme und die Messung physischer SD-Schreibzugriffe stehen aus.
