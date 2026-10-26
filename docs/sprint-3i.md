# Sprint 3i – unabhängige MQTT-Broker für OnAir und BSMesh

## Umsetzung

Der bestehende `Publisher` in `mqtt.py` wird einmal pro aktiviertem Broker
angelegt. Jeder besitzt seinen eigenen Paho-Client, Worker-Thread, eine begrenzte
Queue, Reconnect mit Backoff (1, 2, 4 … maximal 60 Sekunden), Authentifizierung
und Zähler. Der RX-Callback legt dieselbe unveränderliche Reception samt bereits
berechnetem Hash ohne Netzwerkzugriff in jede Queue. Das geschieht weiterhin
vor Deduplication, RF-Konfigurationssperren und Routingfiltern. JSON-Serialisierung,
TLS, DNS und Signaturen laufen im jeweiligen Worker.

Das bisherige `[mqtt]` bleibt gültig, einschließlich bisheriger Client-ID und
Defaults. Alternativ definiert `[[mqtt]]` eine Liste. Bei dieser Listenform wird
an jede aufgelöste Client-ID `-1`, `-2`, … entsprechend der Position angehängt,
auch wenn einzelne Einträge deaktiviert sind. Jede ID enthält weiterhin den
vollständigen Public Key. Zwei Repeater mit getrennten Identitäten kollidieren
somit auch bei gleichem Anzeigenamen nicht. Die Reihenfolge stabil halten.

Es gibt keinen zusätzlichen Dienst, Container, Proxy oder Deployment-Schritt.
Multi-ACK, Routing, TX-Scheduler, Funkparameter und Healthcheck bleiben unverändert.
INFO protokolliert weiterhin Zustandswechsel und periodische Summen, keine
Empfangspakete. Die Statistik `mqtt.brokers` zeigt je Client-ID Verbindungszustand,
`published`, `dropped`, `expired`, `failures`, `connections`, `queue_depth`,
`renewals` und `inflight_lost`; die bisherigen Summenzähler bleiben vorhanden.
`inflight_lost` zählt Nachrichten, deren Publikation nicht bestätigt werden konnte
(der Broker kann sie trotzdem bereits erhalten haben). Keine unbegrenzte
Wiederholung oder Persistenz: Queue-Überläufe werden verworfen, alte Einträge
nach `max_age` entfernt. Eine ausgefallene Verbindung hält nur ihre eigene Queue.

## Referenzabgleich

Quellcodeprüfung am 25.10.2026, ohne Verbindung zu produktiven Brokern:

- Lokaler `MeshCore-Gessaman`, Commit
  `c2c4cb59e34c9d305a23bfc5d30f16c6fc3e30b2`:
  `src/helpers/MQTTPresets.h`, `JWTHelper.cpp`, `MQTTConnectionPolicy.h`,
  `bridges/MQTTBridge.cpp`, `MQTTTopicRouter.h`, `MQTTPayloadBuilder.cpp`.
  [Fixierter Gessaman-Quellstand](https://github.com/agessaman/MeshCore/tree/c2c4cb59e34c9d305a23bfc5d30f16c6fc3e30b2/src/helpers).
- Lokaler `Meshcore-wifi-observer-companion/meshcore-firmware/`:
  `src/helpers/wifi_observer/JwtHelper.cpp`, `MqttAuth.cpp`, `MqttPayload.cpp`;
  dieser lokale Referenzbaum besitzt auf oberster Ebene keine Git-Metadaten.
- Der offizielle [Observer-Changelog](https://observer.gessaman.com/changelog.html)
  führt das BSMesh-Preset auf. Maßgeblich für die Implementierung sind die oben
  genannten lokalen Quellen, nicht ein angenommener Standard-JWT-Dienst.

| Eigenschaft | Referenz und Umsetzung |
| --- | --- |
| Endpoint | Gessaman-Preset `wss://mqtt.bsmesh.de:8885`; Host `mqtt.bsmesh.de`, Port 8885, WebSocket-Pfad `/` |
| TLS | Preset nennt ISRG Root X1; Python prüft Zertifikatskette und Hostname mit dem System-CA-Store |
| Keepalive | BSMesh-Preset: 55 Sekunden; explizit im Beispiel gesetzt |
| MQTT-Username | `v1_` plus vollständiger Public Key in Großbuchstaben |
| MQTT-Passwort | Lokal mit der Repeater-Identität signiertes Token, kein HTTP-Login und kein separater Schlüssel |
| Header | `{"alg":"Ed25519","typ":"JWT"}` |
| Claims | `publicKey`, `aud`, `iat`, `exp`; `owner` gleich eigenem Public Key wie im WiFi-Observer-Default |
| Kodierung | Header/Payload Base64URL ohne Padding; 64-Byte-Signatur als **128 Hexzeichen in Großbuchstaben**, nicht als Base64URL |
| Laufzeit | 86400 Sekunden; Erneuerung 300 Sekunden vor Ablauf wie Gessamans 24h-Default |
| Topics | `meshcore/<IATA>/<vollständiger Public Key>/packets` und `/status` |
| Identität | JWT-Key, Username, Topic-Key und `origin_id` gehören zur gleichen Repeater-Identität; MQTT-Client-ID bleibt separat und eindeutig |

Die bestehende Payload wird nicht erweitert oder umgebaut: `hash` (8-Byte-Präfix
in 16 Hexzeichen), `origin`, vollständiges `origin_id`, `timestamp`, `type`,
`direction`, `raw`, `RSSI`, `SNR` bleiben exakt gleich. QoS 1, RX ohne Retain,
bisheriger Noise-Status mit Retain. Zusätzliche Firmware-Diagnosefelder werden
nicht erfunden. Ungültige Pakete bleiben wie bisher ohne Hash, sofern der Parser
keinen MeshCore-Hash ermitteln kann.

Bei jeder Neuverbindung wird ein frisches Token erzeugt. Vor Ablauf wird die
betroffene Verbindung sauber geschlossen und sofort mit neuem Token aufgebaut.
Fehler nutzen den normalen Backoff. Sowohl monotone Laufzeit als auch UTC-Ablauf
werden geprüft; eine vorwärts korrigierte Systemuhr führt zur Erneuerung.
Eine plausible Systemzeit ab 2025 ist erforderlich. Die vorhandene Identity-API
unterstützt sowohl 32-Byte-Seeds als auch importierte 64-Byte-Firmware-Schlüssel.
Secrets und Exceptions des Brokers werden nicht ausgegeben.

## Konfiguration und Betrieb

In jeder der beiden bestehenden Instanz-Konfigurationen den bisherigen
`[mqtt]`-Block durch diese Listenform ersetzen. Die konkreten bisherigen
OnAir-Werte und den bisherigen IATA-Code übernehmen; `XXX` ist ein Platzhalter.
Die produktiven Dateien wurden in diesem Sprint nicht verändert.

```toml
[[mqtt]]
enabled = true
host = "onair-broker.example.invalid" # bisherigen Host übernehmen
port = 1883                          # bisherige Transport/TLS-Werte übernehmen
transport = "tcp"
tls = false
username_env = "MQTT_USERNAME"
password_env = "MQTT_PASSWORD"
topic = "meshcore/XXX/{public_key}"
client_id = "repeater-{public_key}"
queue_size = 256
max_age = 60.0

[[mqtt]]
enabled = false                       # erst nach Betriebsfreigabe einschalten
host = "mqtt.bsmesh.de"
port = 8885
transport = "websockets"
websocket_path = "/"
tls = true
auth = "jwt"
jwt_audience = "mqtt.bsmesh.de"
jwt_lifetime = 86400
keepalive = 55
topic = "meshcore/XXX/{public_key}"
client_id = "repeater-{public_key}"
queue_size = 256
max_age = 60.0
```

`[mqtt]` und `[[mqtt]]` sind alternative TOML-Formen, nicht kombinierbar.
Einzelne Einträge lassen sich unabhängig über `enabled` abschalten.
BSMesh ignoriert die OnAir-Umgebungszugangsdaten; seine Credentials entstehen
lokal aus der bereits schreibgeschützt eingebundenen Identität. Für weitere
Basic-Auth-Broker sind separate `username_env`/`password_env` möglich; solche
zusätzlichen Variablen müssen bei Docker explizit in `compose.yaml` weitergereicht
werden. Für OnAir plus BSMesh ist keine Compose-Anpassung nötig.

WF-Ost und WF-Rodeland behalten ihre getrennten Konfigurations- und
Identitätsdateien sowie Compose-Projektnamen. Keine Identität kopieren.
Der spätere Deployment-Befehl bleibt `docker compose up -d --build`.
Der deaktivierte Healthcheck bleibt deaktiviert. `.dockerignore` lässt weiterhin
nur Build-Dateien und Python-Quellcode zu; lokale TOML-Dateien, `.env`,
Identitäten, Testzertifikate und Forschungsquellen gelangen nicht ins Image.

## Tests und Grenzen

`tests/test_mqtt_multi.py` prüft zwei echte lokale MQTT-Testpeers mit zwei
unabhängigen Repeater-Runtimes, vier Client-IDs, beidseitigen Empfang, Ausfall
jeweils eines Brokers, unabhängige Queue-Verluste und Wiederverbindung.
Duplikate und ungültige Rohpakete gehen an beide Broker. Empfangene JSON-Daten
werden vollständig verglichen. Die bisherigen Hash-Fixtures und RX-vor-Filter-
Regressionen bleiben Teil der Gesamtsuite.

JWT-Tests prüfen Claims, Signatur mit beiden Schlüsselformaten, getrennte
Credentials, Token-Erneuerung, Backoff und In-flight-Verlustzähler. Ein lokaler
TLS/WebSocket-Testpeer prüft den echten Paho-Verbindungsaufbau, WebSocket-Pfad,
MQTT-Username, Signatur, Keepalive, PUBACK und erneute Verbindung nach Refresh.
Sein kurzlebiges Testzertifikat wird mit dem lokalen `openssl`-Programm erzeugt;
kein externer Zertifikatsdienst wird kontaktiert. TLS-Verifikation bleibt aktiv.

Die Tests kontaktieren ausschließlich simulierte Broker und lokale Modems.
Es gab kein Deployment, keinen Kontakt mit OnAir/BSMesh und keine Funksendung.
Die Protokollkompatibilität ist durch Referenzabgleich und lokale Wire-Tests
geprüft; eine produktive BSMesh-Annahme oder Verfügbarkeit wurde nicht getestet.

Der bestehende Test `test_simulate_loopback_reconnect_retains_seen_cache` wartet
nun ausdrücklich auf die Empfangsbereitschaft des lokalen Treibers nach
`RX_START`. Zuvor konnte das Testpaket vor Ende des Reconnect-Hooks eintreffen
und korrekt als `policy_blocked` statt als Duplikat erscheinen. Geändert wurde
nur die Test-Synchronisierung, nicht das Funk- oder Routingverhalten.

### Abschließendes Ergebnis (26.10.2026)

- Vollständige Projekttestsuite: `.venv/bin/pytest -q` — **991 passed in 50.90s**.
- Darin enthalten: 16 neue Tests/Parametervarianten in `test_mqtt_multi.py`.
- `meshcore-repeater --config config.example.toml --check-config` erfolgreich;
  das Zwei-Broker-TOML aus dieser Anleitung ebenfalls offline mit `load_config`
  eingelesen und geprüft.
- `git diff --check` ohne Beanstandung.
- Keine neuen Python-Abhängigkeiten, Container oder Deployment-Skripte.

## Nachtrag: Observer-Metadaten im Status (26.10.2026)

Der ursprüngliche Statuspfad lief ausschließlich über den optionalen Noise-Monitor
und enthielt keine Radio- oder Software-Metadaten. Bei deaktiviertem Noise-Monitor
fehlte sogar der gesamte Observer-Status. Das erklärt die fehlenden Angaben bei
BSMesh.

Jeder aktivierte MQTT-Publisher sendet jetzt nach erfolgreicher Verbindung
(einschließlich Reconnect/JWT-Refresh) und alle 300 Sekunden einen retained
QoS-1-Status auf dem bestehenden `/status`-Topic. Das läuft im bestehenden
MQTT-Worker ohne zusätzliche Queue, Task oder Verbindung und unabhängig von RX
und Noise-Floor. Auch Noise-Statusnachrichten erhalten die Metadaten, damit sie
beim Ersetzen der retained Nachricht nicht verschwinden.

Felder nach `MQTTBridge::publishStatus`, `MQTTPayloadBuilder::buildStatusMessage`
und dem WiFi-Observer `MqttPayload.cpp` der oben genannten Referenzstände:

- `model`: `meshcore-repeater` (der Software-Observer).
- `firmware_version`: installierte Paketversion von `meshcore-repeater`.
- `client_version`: `meshcore-repeater/<Paketversion>`.
- `radio`: konfigurierte Frequenz in MHz mit sechs Nachkommastellen, Bandbreite
  in kHz mit einer Nachkommastelle, SF, CR; beispielsweise
  `869.618000,62.5,8,8`.
- Weiterhin `status`, `timestamp`, `origin` und vollständiges `origin_id`.

Die Version wird aus den installierten Python-Paketmetadaten gelesen, nicht aus
`radio.expected_firmware`: Letzteres ist eine Modem-Erwartung, keine ausgelesene
Observer-Version. Das `radio`-Feld wird nur bei expliziter `[radio]`-Konfiguration
angegeben. Ohne diese werden keine Funkparameter aus Airtime-Schätzungen erfunden.
Die Angaben beschreiben die Konfiguration, kein Hardware-Readback; in observe/
simulate werden dadurch keine Funkparameter gesetzt. Periodische Metadaten
enthalten keine erfundenen oder erneut als frisch ausgegebenen Noise-Werte.

RX-Payloads und Hashes bleiben unverändert. Der Zähler `published` umfasst wie
bisher Pakete und Statusmeldungen; hinzu kommen nun die automatischen Statusmeldungen.
Die lokalen Tests prüfen Radio-Einheiten, Paketversion, Status ohne Noise/RX,
periodische retained Nachrichten, angereicherte Noise-Updates sowie Status nach
JWT-Refresh über einen echten lokalen TLS/WebSocket-Testpeer.

Validierung des Nachtrags: gezielte MQTT-Tests **68 passed in 9.72s**;
vollständige Projekttestsuite `.venv/bin/pytest -q`: **993 passed in 51.10s**.
`git diff --check` ohne Beanstandung. Kein Deployment, keine produktiven
Brokerkontakte und keine Funksendungen.
