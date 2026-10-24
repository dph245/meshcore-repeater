# Sprint 3g: MQTT-Observing und Noise-Floor-Grenze

MQTT ist optional und standardmäßig aus. West und Ost bleiben zwei unabhängige
Compose-Projekte mit je einem Modem und ihrer bisherigen Identität. Routing,
Deduplication und Funksendeverhalten werden nicht geändert.

## Protokollprüfung

Geprüft wurden die vorhandenen lokalen Quellen (23.10.2026):

- `Meshcore-wifi-observer-companion/meshcore-firmware/src/helpers/wifi_observer/`:
  `MqttPayload.cpp` (`formatTopic`, `buildPacketJsonFromRecord`, `buildStatusJson`),
  `MqttBrokerPool.cpp` und `MqttBroker.cpp` (`publish`). Dieser lokale Quellbaum
  hat kein Git-Metadatum auf der obersten Ebene.
- `meshcore-onair/onair_mqtt.py`, Commit
  `9cdd838827b63200e65b0bf063983de63750fab5`:
  `on_message`, `build_packet`, `noise_sample`.
- OpenHop Core, gepinnter Commit
  `e07722ea96093752ac8b3c6772d653f8b68224bf`:
  `hardware/tcp_radio.py`, `hardware/protocol_constants.py`,
  `hardware/sx1262_wrapper.py`.
- OpenHop Modem, lokaler Forschungsstand
  `9409c3b5f714ea8d74cf93b88cef27bdec0eb83c`:
  `firmware/src/main.cpp` und `ota_manager.cpp`.
  Das ist eine Quellcodeprüfung, keine Bestätigung der auf West/Ost installierten Firmware.

Topic: `meshcore/<IATA>/<vollständiger Public Key>/packets`; Status entsprechend
`/status`. Der Topic-Stamm ist konfigurierbar. Beide benutzen QoS 1; RX ohne
Retain, Status mit Retain, wie die vorhandenen WiFi-Observer.

Beispiel einer RX-Nachricht (Public Key hier verkürzt dargestellt):

```json
{"origin":"West","origin_id":"777300…64 Hexzeichen insgesamt…","timestamp":"2026-10-23T12:34:56.123456+00:00","type":"PACKET","direction":"rx","raw":"150000FF","SNR":"-3.5","RSSI":"-98"}
```

`raw` enthält unverändert sämtliche Paketbytes aus dem Modem-RX-Envelope, als
Großbuchstaben-Hex. RSSI/SNR stammen aus demselben Empfangsereignis. Signal-RSSI, Radio-ID und Verbindungsgeneration bleiben zusätzlich im lokalen
RX-Diagnoseereignis erhalten; das bestehende MQTT-Format hat dafür keine Felder.
Keine erneute
Paketinterpretation für MQTT, keine erfundenen Score-/Airtime-Werte. Auch ungültige
MeshCore-Pakete, Duplikate und durch Routing oder RF-Konfiguration verworfene Pakete
werden angeboten. Ein beschädigtes Modem-Envelope ohne RX-Metadaten ist kein
vollständiges Empfangsereignis und wird weiterhin im Radioadapter verworfen.

Die aktuelle schlanke WiFi-Payload lässt `origin_id` weg. OnAir wertet jedoch
explizit das schon vorhandene `origin_id`-Feld aus und leitet es **nicht** aus dem
Topic ab. Deshalb senden wir den vollständigen Public Key zusätzlich im Body.
Der gemeinsame Präfix `777300` ist weder Client-ID noch Observer-ID.
Der Timestamp ist der Empfangszeitpunkt, mit explizitem UTC-Offset statt der
zeitzonenlosen Observer-Schreibweise. OnAir akzeptiert ISO-Zeitstempel;
seine RX-Ansicht verwendet intern weiterhin die lokale Eingangszeit. Es gibt
keine Änderung an OnAir oder dessen RX-Decoder.

## Entkopplung und Verluste

Der RX-Callback legt nur die unveränderliche Reception in eine Queue. JSON,
DNS, TLS, MQTT und Reconnect laufen in einem separaten Worker-Thread.
Standard: 256 Queueeinträge plus höchstens eine MQTT-Nachricht in Bearbeitung;
bei voller Queue wird der neue Eintrag verworfen. `queue_losses`, `expired`,
`failures` und `published` erscheinen in den Worker-Diagnosen. Queueverluste
werden zusammengefasst, keine Erfolgsmeldung pro Paket.

Backoff: 1, 2, 4, … bis 60 Sekunden; Rücksetzung nach 30 Sekunden stabiler
Verbindung. Verbindungsaufbau hat 3 Sekunden Socket-Timeout, CONNACK/PUBACK
5 Sekunden. Ein neuer Client bei Reconnect verwirft den unbestätigten Eintrag;
kein unbegrenzter Paho-Outbox-Speicher. Queuedaten über `max_age` (60 Sekunden)
werden verworfen. QoS 1 kann bei Übertragungsabbrüchen Duplikate erzeugen und
ist hier keine Garantie verlustfreier Archivierung. Noise-Status verwendet
dieselbe begrenzte Queue, keine separate Offline-Pufferung.

Shutdown wartet höchstens 6 Sekunden auf den Worker. Eine systemseitig hängende
DNS-Auflösung kann länger dauern; der Daemon-Thread hält den Prozess nicht offen
und greift niemals auf das Radio zu. Ausnahmetexte des Brokers werden nicht geloggt.
Paho-Verhalten: [offizielle Client-Dokumentation](https://eclipse.dev/paho/files/paho.mqtt.python/html/client.html).

## Noise Floor: derzeit nicht belastbar über TCP verfügbar

Core besitzt im direkten SX1262-Treiber eine echte Messung von Instantaneous RSSI:
Sampling in RX-idle-Phasen, TX-/RX-/IRQ-Prüfungen, 500 ms Ruhe nach Paketaktivität,
5-Sekunden-Abstand, gleitender Mittelwert; vor dem ersten Sample `None`.
Das lässt sich nicht unverändert auf ein entferntes TCP-Modem übertragen.

TCP besitzt bereits `CMD_NOISE_REQ=0x22` und `CMD_NOISE_RESP=0x23` sowie
`refresh_noise_floor()`. Die Antwort ist lediglich ein signed little-endian
int16 in Zehntel-dBm. Status und HTTP-Diagnose geben denselben Cache wieder.
Das Modem startet mit **-99 dBm**, ohne `valid`, Samplezähler oder Messalter.
Eine erfolgreiche Antwort beweist daher weder eine Messung noch deren Frische.
Ein realer Messwert von -99 dBm wäre ebenfalls möglich; Filtern dieses Wertes
würde das Problem nicht lösen.

Die untersuchte Firmware sammelt 20 `radio.getRSSI(false)`-Werte, mindestens
10 ms auseinander; kein TX, mindestens 500 ms Abstand zu Paketaktivität und
kein gesetztes DIO1-Flag. Eingangswerte außerhalb -150…-30 dBm werden verworfen,
der Mittelwert wird auf -150…-50 dBm begrenzt. DIO1 allein weist im geprüften
Code nicht dieselbe Preamble/Header-Absicherung wie der direkte Core-Treiber nach.
Die WiFi-Observer-MeshCore-Wrapper begrenzen dagegen bei -120 dBm; der direkte
Core-Treiber akzeptiert -127,5…<0 dBm. Diese Werte sind wegen Filterung,
Clamping, RadioLib-/Treiberstand und Hardwarekalibrierung nicht ungeprüft
vergleichbar. Es wird keine zusätzliche Kalibrierkorrektur erfunden.

**Aktuelles Verhalten:** Bei aktivierter Noise-Diagnose sofort ein Status und
anschließend alle 300 Sekunden (konfigurierbar). Aktuell immer `valid=false`,
`value_dbm=null`, `measured_at=null`, Quelle `openhop_tcp`, mit Grund
`unsupported_measurement_metadata`, `radio_busy` oder `radio_not_ready`.
Kein `0 dBm`, keine Umrechnung aus Paket-RSSI/SNR, keine zusätzliche
Modemabfrage, kein CAD, keine Aussendung, kein Radio-Neustart. Die bestehende
Modem-Kommandosperre kann TX bei einer Diagnose-Zeitüberschreitung verzögern;
daher fragen wir den unzureichenden Cache auch nicht nur zu Diagnosezwecken ab.

OnAir unterstützt bereits `stats.noise_floor`, aber nur **ganzzahlige** dBm.
Es erhält bei fehlender Messung `null` und erzeugt daraus keinen Messpunkt.
Ein künftig nachweislich gültiges, datiertes Sample würde als gerundeter Integer
mit Messzeitpunkt und vollständiger `origin_id` veröffentlicht; die native
Genauigkeit, Quelle, Gültigkeit und der letzte gültige Wert bleiben im lokalen
`noise_floor`-Diagnoseereignis erhalten. Keine zusätzliche proprietäre
Telemetrie nötig. OnAir kann bei `null` alte historische Messpunkte behalten;
es entsteht dadurch keine neue gültige Messung.

### Minimaler Erweiterungsvorschlag, hier nicht implementiert

Firmwareseitig eine versionierte Capability für einen ausschließlich lesenden
Snapshot anbieten: `valid`, Wert in Zehntel-dBm, Sampleanzahl, Messalter bzw.
monotoner Zeitpunkt plus Boot-/Verbindungsgeneration, Busy-/Radiozustand.
Sampling nur nach sicherer RX-idle-Prüfung einschließlich Preamble/Header/IRQ;
keine laufende RX/TX-Aktion unterbrechen. Reset/Umkonfiguration invalidiert den
Cache. Antworten dürfen keine neue Messung oder Initialisierung starten.

Hostseitig erst nach belegter Capability einen Adapter ergänzen, der nur frische
Snapshots der aktuellen Generation akzeptiert und ohne Blockierung des
TX-Kommandopfads aktualisiert wird. `noise_reading()` ist dafür ein interner,
nicht blockierender Cache-Vertrag, **kein neuer Modem-Protokollbefehl**.
Die angeforderte Abnahme „alle fünf Minuten gültiger Messwert“ bleibt für den
geprüften TCP-Firmwarestand offen, bis diese Metadaten verfügbar sind.

## Anleitung für West und Ost

In jeder bereits vorhandenen Instanz deren eigene Konfiguration ergänzen:

```toml
[mqtt]
enabled = true
host = "EUER-BESTEHENDER-BROKER"
port = 1883
transport = "tcp" # alternativ websockets
# tls = true     # bei TLS passenden Broker-Port setzen, meist 8883
topic = "meshcore/EUER-IATA/{public_key}"
client_id = "repeater-{public_key}"
username_env = "MQTT_USERNAME"
password_env = "MQTT_PASSWORD"
queue_size = 256
max_age = 60.0

[noise_floor]
enabled = true
interval = 300.0
```

Public Key und Name werden aus der jeweiligen vorhandenen Identität und `name`
geladen; keine neuen Schlüssel erzeugen. Auch observe-Modus braucht bei
aktivierter MQTT-/Noise-Funktion eine vorhandene Identitätsdatei.
Die `.env` jeder Instanz weiterhin geschützt halten (0600) und dort bei Bedarf
`MQTT_USERNAME` und `MQTT_PASSWORD` setzen. Compose reicht ausschließlich diese
beiden Credential-Variablen zusätzlich weiter. Bei anderen `*_env`-Namen muss
die bestehende Compose-Umgebung entsprechend ergänzt werden. Keine Passwörter
in TOML, Topics, Client-IDs oder Kommandozeilen hinterlegen.

Nach eigener Prüfung in jedem der beiden bestehenden Projektverzeichnisse wie
bisher ausschließlich:

```sh
docker compose up -d --build
```

Das wurde im Sprint **nicht ausgeführt**. Keine produktiven Konfigurationen,
Identitäten oder Modems wurden verändert. Es gibt keine zusätzlichen Dienste.
Read-only-Mounts, Non-root, Logrotation und Restart-Policy bleiben erhalten.
Der in der eingecheckten Vorlage noch aktive Docker-Healthcheck ist jetzt explizit
deaktiviert; die passive manuelle Statusdiagnose bleibt verfügbar.

Offline geprüft werden Originalbytes/Metadaten, voller Public Key bei gleichem
Präfix, Queuegrenze/-alter, echte Paho-QoS-/Retain-Pakete gegen einen lokalen
Testbroker, Ablehnung/Abbruch/Reconnect, Duplikate und Routingverwerfung,
Noise-Intervall, fehlende/ungültige/veraltete Samples, Busy-Zustände und fehlende
Modemunterstützung. Bestehende RX-/TX-Tests bleiben Teil der Gesamtsuite.

Validierung: Gesamtsuite mit 846 bestandenen Tests, anschließend der zusätzliche
Loopback-TX-Test bei Broker-Ausfall und aktiver Noise-Diagnose. Außerdem wurden
RX- und Noise-Payloads direkt mit dem unveränderten lokalen OnAir-Decoder geprüft.

## Nachbesserung: Paketidentifikation für OnAir

MQTT-RX enthält jetzt zusätzlich `hash = meshcore_id[:16].upper()`.
Der bereits für das RX-Diagnoseereignis berechnete Hash wird an die begrenzte
Publisher-Queue weitergereicht; keine zweite Paketprüfung oder Hashberechnung.
Unlesbare Pakete bleiben beobachtbar, ohne erfundenen Hash.

OnAir (`onair_mqtt.py`, `build_packet`) verwendet ausschließlich `hash` als
`group_id`; ohne dieses Feld erhält jeder Empfang eine eigene UUID. Die bisherigen
Observer (`MeshCore-Gessaman/src/helpers/MQTTMessageBuilder.cpp` und
`MQTTPayloadBuilder.cpp`) senden `Packet::calculatePacketHash` als 16 Hexzeichen.
MeshCore `MAX_HASH_SIZE` ist 8 Byte; OpenHop liefert denselben SHA-256 vollständig,
daher ist für MQTT der 8-Byte-Präfix nötig, nicht die volle `meshcore_id`.

Algorithmus: SHA-256 über das Payload-Typ-Byte und die Payload, erste 8 Bytes.
Routingmodus, Transportcodes, Routingpfad und Empfangs-/Observer-Metadaten gehen
nicht ein. Die bestehende Firmware-Ausnahme für TRACE bleibt erhalten: Hier wird
zusätzlich `path_len` als uint16 little-endian vor der Payload gehasht. TRACE mit
veränderter Pfadlänge hat daher absichtlich eine andere Identität.

Verifikation mit drei real archivierten Empfängen: zwei Observer, zwei Raw-Pfade,
ein Hash `E03C23FA46EBADC9`. Der unveränderte OnAir-Empfänger `on_message` gruppiert
die ergänzten Nachrichten gemeinsam mit Wiederholungszählern 1, 2, 3.
[Fixture und Herkunft](../tests/fixtures/observer_hash_receptions.md).
Regressionstests prüfen zusätzlich alle Routingmodi und Pfadbreiten, veränderte
Payload, TRACE, ungültige Pakete, Wiederverwendung der Berechnung und Übertragung
mit dem echten Paho-Client an einen lokalen Testbroker. Routing, Funkbetrieb und
Docker-Deployment wurden für diese Nachbesserung nicht geändert.
