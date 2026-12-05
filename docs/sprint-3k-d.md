# Sprint 3k-D: ein Checkout, zwei unabhängige Repeater

Dieses Dokument hält den damaligen Sprintstand und die weiterhin gültige
Environment-Referenz fest. Die aktuelle Einrichtung mit Instanzverzeichnissen
im Home-Verzeichnis steht in der [Deployment-Anleitung](deployment.md).

Ein gemeinsames Image, zwei Prozesse und getrennte Modems, Konfigurationen und
Identitäten. Paketverarbeitung, Routing, ACK, Airtime, MQTT-Payloads und
Companion-Protokoll wurden nicht geändert. Kein Deployment oder Zugriff auf
produktive Geräte erfolgt durch diesen Sprint.

## Struktur und Konfigurationsprinzip

```text
compose.yaml                    # rodeland baut, ost nutzt dasselbe Image
instances/
  rodeland/
    .env                        # private skalare Einstellungen und Zugangsdaten
    scopes.toml                 # vorhandene strukturierte Konfiguration
    identity.key                # vorhandener Repeater-Key
    companion.key               # vorhandener separater Companion-Key
    .env.example
    scopes.example.toml
  ost/                          # gleiche Dateien, eigene Inhalte und Identitäten
```

Nur Templates werden versioniert. Alle sonstigen Instanzdateien sind ignoriert;
der Docker-Buildkontext enthält ausschließlich die bestehende Allowlist für Code
und Builddateien. Keine lokalen Schlüssel oder Einstellungen ins Image kopieren.

`load_config` liest die tatsächliche Prozessumgebung. Python lädt keine `.env`-
Dateien selbst. Compose übergibt sie über `env_file`. Präzedenz für jeden Wert:
**Environment > TOML > bisheriger Modell-Default**. Fehlende Werte überschreiben
nichts. Leere Strings sind explizite Strings (z.B. leere Zugangsdaten); leere Zahlen
oder Booleans sind ungültig. Bool: `true/false` (Großschreibung egal) oder `1/0`;
Integer dezimal oder `0x…`; Fließkommazahlen müssen endlich sein. Die bestehenden
Modellvalidierungen gelten weiter. Fehlermeldungen enthalten keine Eingabewerte.
Unbekannte `MCR_`-Variablen werden abgelehnt, andere Umgebungsvariablen ignoriert.
Optionalwerte werden durch Weglassen beibehalten; kein spezieller Null-String.

Ein vollständiges altes TOML funktioniert unverändert ohne `MCR_`-Variablen.
`private_key_file` bleibt Alias für `identity_path`; beide gleichzeitig bleiben ein
Fehler. Danach kann `MCR_IDENTITY_PATH` den Alias überschreiben. Die Produktion
behält den festen internen Repeater-Keypfad `/etc/meshcore-repeater/identity.key`;
CLI-Konfigurationen können andere Pfade verwenden. Der Hostpfad ist pro Service
getrennt. Die TOML-Datei muss existieren, darf aber leer sein.

`MCR_RADIO_*` bezeichnet RF-Parameter, `MCR_MODEM_*` den einzigen TCP-Modemanschluss
(`radios[0]`). Vollständige explizite RF-Werte bleiben für Livebetrieb erforderlich.
Alte Top-Level-Airtimewerte dürfen wie bisher nicht mit `[radio]`/`MCR_RADIO_*`
gemischt werden. Beim Umstieg diese Legacy-Werte entfernen und die entsprechenden
RF-Felder übernehmen. RF-Defaults werden nicht neu erfunden.

## Verbleibendes TOML und MQTT

`[regions]`, `[[regions.entries]]`, Elternbeziehungen, `allow_flood`, Schlüsseltyp
und beliebig lange Brokerlisten bleiben TOML. `[routing_policy]` kann unverändert
bleiben; seine skalaren Grenzwerte sind optional auch per Environment erreichbar.
Keine neuen Scope-Namen und keine neuen Routingregeln. Insbesondere unterscheiden
sich **fehlende Regionen** und **leere `[regions]`**: die leere Tabelle kann Floods
sperren. Vorhandene Tabellen deshalb exakt übernehmen.

`MCR_MQTT_1_*` überschreibt den ersten Broker, `MCR_MQTT_2_*` den zweiten.
Weitere `[[mqtt]]`-Einträge bleiben unverändert. Ein einzelner `[mqtt]`-Block bleibt
bei alleiniger Verwendung von Slot 1 ein Einzelbroker. Sobald Slot 2 verwendet
wird, entsteht eine Liste. Listen erhalten im bestehenden Publisher die Suffixe
`-1`, `-2`, … an der Client-ID; Einzelbroker nicht. Deshalb bei Migration einer
bestehenden Liste auch nach Auslagerung aller Werte die leeren `[[mqtt]]`-Tabellen
in ihrer ursprünglichen Anzahl/Reihenfolge behalten. Eine alte Einzelbroker-
Konfiguration nicht versehentlich durch aktivierte Slot-2-Beispiele umwandeln.

Bestehende `username_env`/`password_env` funktionieren weiter, etwa mit
`MQTT_USERNAME` und `MQTT_PASSWORD` in der jeweiligen `.env`. Alternativ direkte
Werte in `MCR_MQTT_1_USERNAME`/`MCR_MQTT_1_PASSWORD` bzw. Slot 2 setzen: der Lader
setzt dann nur die Referenz im Modell auf diese Variable; Secrets landen nicht
im Konfigurationsmodell. Direkte Variablen haben Vorrang vor `*_USERNAME_ENV` und
`*_PASSWORD_ENV`. Nicht beide Varianten parallel pflegen. JWT/BSMesh nutzt weiter
die bestehende Repeater-Identität; Topic/IATA, Audience, Transport, Websocketpfad,
TLS, Port, Keepalive und Client-ID exakt übernehmen. Das kommentierte Beispiel
in jeder `.env.example` zeigt Slot 2, ohne ihn automatisch hinzuzufügen.

## Environment-Referenz

Die folgenden Bindings werden aus den existierenden Dataclass-Feldern abgeleitet;
Defaults und Wertebereiche stehen weiterhin in den Modellen und in
[config.example.toml](../config.example.toml). In den Tabellen bedeutet `mqtt[0]`
den ersten Broker (Environment-Slot 1). Keine Listen oder JSON in Variablen.

| Environment | TOML-Feld | Typ |
| --- | --- | --- |
| `MCR_FORMAT` | `format` | str |
| `MCR_HEARTBEAT_INTERVAL` | `heartbeat_interval` | float |
| `MCR_MODE` | `mode` | str |
| `MCR_NAME` | `name` | str |
| `MCR_IDENTITY_PATH` | `identity_path` | str |
| `MCR_SPREADING_FACTOR` | `spreading_factor` | int |
| `MCR_BANDWIDTH` | `bandwidth` | int |
| `MCR_CODING_RATE` | `coding_rate` | int |
| `MCR_PREAMBLE_LENGTH` | `preamble_length` | int |
| `MCR_RX_DELAY_BASE` | `rx_delay_base` | float |
| `MCR_AIRTIME_BUDGET_FACTOR` | `airtime_budget_factor` | float |
| `MCR_MODEM_ID` | `radios[0].id` | str |
| `MCR_MODEM_HOST` | `radios[0].host` | str |
| `MCR_MODEM_PORT` | `radios[0].port` | int |
| `MCR_MODEM_CONNECT_TIMEOUT` | `radios[0].connect_timeout` | float |
| `MCR_MODEM_TOKEN_ENV` | `radios[0].token_env` | str |
| `MCR_RADIO_FREQUENCY_HZ` | `radio.frequency_hz` | int |
| `MCR_RADIO_BANDWIDTH_HZ` | `radio.bandwidth_hz` | int |
| `MCR_RADIO_SPREADING_FACTOR` | `radio.spreading_factor` | int |
| `MCR_RADIO_CODING_RATE` | `radio.coding_rate` | int |
| `MCR_RADIO_TX_POWER_DBM` | `radio.tx_power_dbm` | int |
| `MCR_RADIO_SYNC_WORD` | `radio.sync_word` | int |
| `MCR_RADIO_PREAMBLE_LENGTH` | `radio.preamble_length` | int |
| `MCR_RADIO_MODEM_PROFILE` | `radio.modem_profile` | str |
| `MCR_RADIO_EXPECTED_FIRMWARE` | `radio.expected_firmware` | str |
| `MCR_RADIO_ALLOW_UNVERIFIED_HARDWARE` | `radio.allow_unverified_hardware` | bool |
| `MCR_COMPANION_ENABLED` | `companion.enabled` | bool |
| `MCR_COMPANION_NAME` | `companion.name` | str |
| `MCR_COMPANION_IDENTITY_PATH` | `companion.identity_path` | str |
| `MCR_COMPANION_BIND_HOST` | `companion.bind_host` | str |
| `MCR_COMPANION_TCP_PORT` | `companion.tcp_port` | int |
| `MCR_ACK_EXTRA_TRANSMISSIONS` | `ack.extra_transmissions` | int |
| `MCR_ACK_SPACING_MS` | `ack.spacing_ms` | int |
| `MCR_LOGGING_LEVEL` | `logging.level` | str |
| `MCR_LOGGING_STATISTICS_INTERVAL` | `logging.statistics_interval` | int |
| `MCR_LOGGING_WARNING_INTERVAL` | `logging.warning_interval` | int |
| `MCR_NOISE_FLOOR_ENABLED` | `noise_floor.enabled` | bool |
| `MCR_NOISE_FLOOR_INTERVAL` | `noise_floor.interval` | float |
| `MCR_REPEATER_NAME` | `repeater.name` | str |
| `MCR_REPEATER_PUBLIC_INFO` | `repeater.public_info` | bool |
| `MCR_REPEATER_OWNER_INFO` | `repeater.owner_info` | str |
| `MCR_REPEATER_DISCOVERABLE` | `repeater.discoverable` | bool |
| `MCR_REPEATER_DISCOVERY_MODIFIED_AT` | `repeater.discovery_modified_at` | int |
| `MCR_REPEATER_ADVERT_INTERVAL` | `repeater.advert_interval` | float |
| `MCR_REPEATER_LATITUDE` | `repeater.latitude` | float |
| `MCR_REPEATER_LONGITUDE` | `repeater.longitude` | float |
| `MCR_ROUTING_POLICY_MODE` | `routing_policy.mode` | str |
| `MCR_ROUTING_POLICY_FLOOD_MAX` | `routing_policy.flood_max` | int |
| `MCR_ROUTING_POLICY_FLOOD_MAX_UNSCOPED` | `routing_policy.flood_max_unscoped` | int |
| `MCR_ROUTING_POLICY_FLOOD_MAX_ADVERT` | `routing_policy.flood_max_advert` | int |
| `MCR_REGIONS_HOME` | `regions.home` | str |
| `MCR_REGIONS_DEFAULT` | `regions.default` | str |
| `MCR_MQTT_1_ENABLED` | `mqtt[0].enabled` | bool |
| `MCR_MQTT_1_HOST` | `mqtt[0].host` | str |
| `MCR_MQTT_1_PORT` | `mqtt[0].port` | int |
| `MCR_MQTT_1_TRANSPORT` | `mqtt[0].transport` | str |
| `MCR_MQTT_1_TLS` | `mqtt[0].tls` | bool |
| `MCR_MQTT_1_USERNAME_ENV` | `mqtt[0].username_env` | str |
| `MCR_MQTT_1_PASSWORD_ENV` | `mqtt[0].password_env` | str |
| `MCR_MQTT_1_TOPIC` | `mqtt[0].topic` | str |
| `MCR_MQTT_1_CLIENT_ID` | `mqtt[0].client_id` | str |
| `MCR_MQTT_1_QUEUE_SIZE` | `mqtt[0].queue_size` | int |
| `MCR_MQTT_1_MAX_AGE` | `mqtt[0].max_age` | float |
| `MCR_MQTT_1_WEBSOCKET_PATH` | `mqtt[0].websocket_path` | str |
| `MCR_MQTT_1_AUTH` | `mqtt[0].auth` | str |
| `MCR_MQTT_1_JWT_AUDIENCE` | `mqtt[0].jwt_audience` | str |
| `MCR_MQTT_1_JWT_LIFETIME` | `mqtt[0].jwt_lifetime` | int |
| `MCR_MQTT_1_KEEPALIVE` | `mqtt[0].keepalive` | int |
| `MCR_MQTT_2_ENABLED` | `mqtt[1].enabled` | bool |
| `MCR_MQTT_2_HOST` | `mqtt[1].host` | str |
| `MCR_MQTT_2_PORT` | `mqtt[1].port` | int |
| `MCR_MQTT_2_TRANSPORT` | `mqtt[1].transport` | str |
| `MCR_MQTT_2_TLS` | `mqtt[1].tls` | bool |
| `MCR_MQTT_2_USERNAME_ENV` | `mqtt[1].username_env` | str |
| `MCR_MQTT_2_PASSWORD_ENV` | `mqtt[1].password_env` | str |
| `MCR_MQTT_2_TOPIC` | `mqtt[1].topic` | str |
| `MCR_MQTT_2_CLIENT_ID` | `mqtt[1].client_id` | str |
| `MCR_MQTT_2_QUEUE_SIZE` | `mqtt[1].queue_size` | int |
| `MCR_MQTT_2_MAX_AGE` | `mqtt[1].max_age` | float |
| `MCR_MQTT_2_WEBSOCKET_PATH` | `mqtt[1].websocket_path` | str |
| `MCR_MQTT_2_AUTH` | `mqtt[1].auth` | str |
| `MCR_MQTT_2_JWT_AUDIENCE` | `mqtt[1].jwt_audience` | str |
| `MCR_MQTT_2_JWT_LIFETIME` | `mqtt[1].jwt_lifetime` | int |
| `MCR_MQTT_2_KEEPALIVE` | `mqtt[1].keepalive` | int |
| `MCR_MQTT_1_USERNAME` | direkte Broker-Zugangsdaten, setzt `username_env` | str |
| `MCR_MQTT_1_PASSWORD` | direkte Broker-Zugangsdaten, setzt `password_env` | str |
| `MCR_MQTT_2_USERNAME` | direkte Broker-Zugangsdaten, setzt `username_env` | str |
| `MCR_MQTT_2_PASSWORD` | direkte Broker-Zugangsdaten, setzt `password_env` | str |

Bestehende Laufzeitvariablen: `MESHCORE_STATUS=1` aktiviert den passiven Status
(im Dockerfile gesetzt); `BUILD_COMMIT` und `RELEASE_TAG` sind Build-Metadaten.
Ein Modemtoken wird über den in `MCR_MODEM_TOKEN_ENV` benannten Variablennamen
bereitgestellt. Credentials in Compose-env-Dateien bei `$` oder `#` in einfache
Anführungszeichen setzen. `docker compose config` kann Secrets ausgeben: nicht
in Tickets, Logs oder Git übernehmen.

## Manuelle Migration ohne neue Schlüssel

1. In beiden alten Checkouts den Stand, Projekt-/Containernamen, vollständige TOML,
   `.env`, Hostports und tatsächliche Keypfade erfassen. Bestehende Repeater- und
   Companion-Keys sowie Konfigurationen separat sicher sichern. Keine Keyinhalte
   ausgeben. Alte Checkouts bis zur erfolgreichen Abnahme behalten.
2. Einen gemeinsamen Checkout vorbereiten. Pro Instanz `.env.example` als `.env`
   kopieren und **alle Werte mit der bisherigen Installation abgleichen**. Die
   Beispiele sind keine produktiven Funkparameter; `allow_unverified_hardware=false`
   verhindert absichtlich einen unbestätigten Live-Start. Die vorhandene bewusste
   Freigabe übernehmen, nicht beiläufig einschalten.
3. Die vollständige alte TOML zunächst als `instances/<name>/scopes.toml` kopieren.
   Dann einfache Werte anhand obiger Zuordnung in `.env` übertragen und aus TOML
   entfernen. Regionen/Scopes/Flood-/Routingregeln unverändert lassen. Bei MQTT
   Reihenfolge und Tabellenform erhalten. Keine Einstellungen aus dem Template
   über vorhandene Regeln schreiben. So sind keine Werte doppelt zu pflegen.
4. Die vorhandenen binären Keys als `identity.key` und `companion.key` in die
   jeweilige Instanz **kopieren**, nicht verlinken oder generieren. Mit `cmp` gegen
   die jeweiligen Originale prüfen. Alle vier Identitäten müssen getrennt bleiben;
   nie Rodeland-Keys nach Ost kopieren. Originale nicht verändern. Falls eine Instanz
   keinen Companion besitzt, ihn deaktiviert lassen und dessen Mount aus dem
   entsprechenden Service entfernen. Keine Dummy-/Ersatzdatei erzeugen.
5. Die kopierten Keys auf Eigentümer `10001:10001`, Modus `0600` setzen. Die Host-
   Instanzverzeichnisse z.B. beim Administrator belassen und mit `0700` schützen;
   Docker liest die Bind-Quellen als Daemon. `.env` ebenfalls `0600`, `scopes.toml`
   für UID 10001 lesbar (z.B. `10001:10001`, `0600`). Der interne Elternpfad
   `/etc/meshcore-repeater` gehört durch das Dockerfile UID 10001 und hat `0700`.
   Symlinks und Hardlinks sind für Keys verboten. Compose erzeugt fehlende
   Mountquellen nicht automatisch. Rootless-/User-Namespace-Docker kann andere
   Host-UID-Zuordnungen brauchen und wurde hier nicht geprüft.
6. Hostports bewusst setzen, dann im neuen Checkout `docker compose config --quiet`
   und `docker compose build rodeland` ausführen. `docker compose run --rm --no-deps rodeland preflight` (analog `ost`) prüft Konfiguration/RF-Vertrag und Repeater-Key
   ohne Modemkontakt. Das bestehende Preflight prüft den Companion-Key noch nicht;
   dessen unveränderte Kopie und Rechte manuell prüfen. Start lädt ihn ohne Erzeugung.
7. Vor dem Start **die jeweilige alte Instanz stoppen** (im alten Checkout
   `docker compose stop repeater`); niemals zwei Prozesse an dasselbe Modem hängen.
   Dann neue Instanz starten: `docker compose up -d --no-deps rodeland`. Logs und
   vorhandene Status-/Funk-Abnahme prüfen, danach Ost genauso umstellen. Hier wird
   keine solche Aktion automatisch ausgeführt.
8. Erst nach erfolgreicher Abnahme alte Container mit deren altem Compose-Projekt
   entfernen. Bei Rückkehr zuerst den neuen Service stoppen und dann den alten
   starten. Alte Keys und Einstellungen bleiben als Sicherung unverändert.

## LAN-Zugriff und Betrieb

Hostports sind explizit `127.0.0.1:5000:5000` (Rodeland) und
`127.0.0.1:5001:5000` (Ost). Für RemoteTerm die Host-IP links auf die konkrete
LAN-IP des Repeater-Pi ändern. `MCR_COMPANION_BIND_HOST=0.0.0.0` bezeichnet nur
das Containerinterface; der veröffentlichte Hostport wird dadurch nicht festgelegt.
Compose-`env_file` liefert **keine** Interpolationswerte an `compose.yaml`.
Die alte Root-`.env` wird für die neue Konfiguration nicht benötigt; alte
`COMPOSE_*`-Overrides entfernen bzw. vor Verwendung bewusst prüfen.

Das Companion-TCP-Protokoll hat keine eigene Authentifizierung. Vor LAN-Freigabe
Docker-veröffentlichten TCP-Zugriff auf Ports 5000/5001 ausschließlich von der
festen RemoteTerm-Pi-IP erlauben, andere Quellen sperren (Docker-Forwardingpfad,
z.B. passende `DOCKER-USER`-/nftables-Regeln oder Netzwerk-ACL). Eine reine
Host-INPUT-/UFW-Regel kann dafür unzureichend sein. Keine Internetweiterleitung.
Freigabe vom RemoteTerm-Pi und Sperre von einem anderen LAN-Gerät prüfen.
Ohne eingerichtete Beschränkung die Loopback-Bindung beibehalten.

Normaler Ablauf im gemeinsamen Checkout:

```bash
git pull
docker compose build rodeland
docker compose up -d --no-deps rodeland
docker compose up -d --no-deps ost
docker compose ps
docker compose logs --tail=100 rodeland
```

Nur Rodeland hat `build`; Ost nutzt `meshcore-repeater:local`. `pull_policy: never`
verhindert versehentliches Registry-Pullen. Das Image wird einmal gebaut, ein
laufender Ost-Container bleibt bis zu seinem eigenen Update unverändert.
`docker compose restart ost` startet nur Ost neu; geänderte `.env` mit
`docker compose up -d --no-deps ost` übernehmen. Getrennte Read-only-Dateimounts,
Containerdateisysteme, tmpfs und Logs; keine gemeinsamen Laufzeitdaten.
UID/GID 10001, Capabilities entfernt, no-new-privileges, Logrotation und
`restart: unless-stopped` bleiben erhalten. Kein aktiver Docker-Healthcheck.

## Validierung und Grenzen

Offline-Tests prüfen Typkonvertierung, redigierte Fehler, Defaults, Priorität,
Legacy-TOML-Migration einschließlich RF-/Regionenmodellen, MQTT-Listenform und
Credentials, getrennte Instanzen, Companion-Schalter sowie echte lokale
`docker compose config`-Validierung inklusive Mounts, Ports und Sicherheitsoptionen.
Die bestehenden Routing-/Scope-/Companion-Regressionstests bleiben unverändert.
Keine Modems, Broker oder produktiven Container werden kontaktiert. Kein Image-
Build oder Hardwaretest im Rahmen dieses Sprints. Die Anwendung erkennt nicht,
ob ein Administrator versehentlich denselben Schlüsselinhalt in beide getrennten
Hostdateien kopiert hat; deshalb ist die Zuordnung der Originalkeys Teil der Migration.

Testergebnis (27.10.2026): **1048 Tests bestanden** im vollständigen Lauf mit
`.venv/bin/pytest -q`; davon 21 neue Environment-/Deployment-Tests. Zusätzlich
wurde der bisherige Zwei-Projekt-Test auf getrennte Services und vier unveränderte
Identitäten umgestellt. `docker compose config` wurde ohne Daemonzugriff geprüft;
`git diff --check` ist sauber. Der erste Sandbox-Lauf wurde wegen gesperrter lokaler
TCP-Sockets abgebrochen; der erfolgreiche Gesamtlauf erlaubte lokale Testserver.
