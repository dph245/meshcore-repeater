# MeshCore-Repeater mit Docker Compose

Auf dem eingerichteten Raspberry Pi im Git-Checkout:

```bash
cd /opt/meshcore-repeater
docker compose up -d --build
docker compose ps
docker compose logs -f --tail=100
```

Compose baut das Image aus dem aktuellen Checkout für die Architektur des lokalen
Docker-Daemons und ersetzt den bestehenden Container. Es gibt keine Release-Archive,
kein Deployment-Skript und keine eigene systemd-Unit. Git-Commits oder Pushes starten
kein Deployment. Den gewünschten Git-Stand bewusst auswählen.

## Unabhängige Instanzen

Jede Instanz erhält einen eigenen Checkout, eine eigene Konfiguration, eine eigene
Identität und einen eigenen TCP-Modem-Endpunkt. Im jeweiligen Checkout eine `.env`
anlegen (Vorlage: `.env.example`). Beispiel `/opt/meshcore-repeater-west/.env`:

```dotenv
REPEATER_SUFFIX=west
REPEATER_CONFIG_PATH=/etc/meshcore-repeater-west/config.local.toml
REPEATER_IDENTITY_PATH=/etc/meshcore-repeater-west/identity.key
```

Beispiel `/opt/meshcore-repeater-ost/.env`:

```dotenv
REPEATER_SUFFIX=ost
REPEATER_CONFIG_PATH=/etc/meshcore-repeater-ost/config.local.toml
REPEATER_IDENTITY_PATH=/etc/meshcore-repeater-ost/identity.key
```

Absolute Hostpfade verwenden. Suffixe auf demselben Docker-Daemon eindeutig vergeben,
mit Kleinbuchstaben, Ziffern und Bindestrichen. Keine `COMPOSE_PROJECT_NAME`- oder
`-p`-Overrides setzen. Der Suffix bestimmt Projekt, Container, Image-Tag und das
projektspezifische Netzwerk. Den Suffix einer laufenden Instanz nicht ändern;
sonst bezeichnet Compose ein anderes Projekt.

In **beiden** Containern bleiben die Pfade `/etc/meshcore-repeater/config.local.toml`
und `/etc/meshcore-repeater/identity.key` gleich. Daher in jeder Konfiguration den
internen Identity-Pfad verwenden, aber einen jeweils eigenen `[[radios]]`-TCP-Endpunkt
konfigurieren. Identitäten und Modems nicht zwischen Instanzen teilen. Compose kann
versehentlich doppelt konfigurierte Identitäten oder Modem-Endpunkte nicht erkennen.

Jeweils im gewünschten Checkout:

```bash
docker compose up -d --build
docker compose logs -f
docker compose down
```

Damit werden nur Ressourcen dieses Projekts verwaltet. Routingzustände,
Deduplication, TX-Queue, TCP-Verbindung, tmpfs und rotierende Containerlogs bleiben
in getrennten Prozessen/Containern. Es gibt kein Bridging oder Multiradio-Core.

## Einmalige Einrichtung auf dem Pi

Voraussetzungen: Git, Docker Engine und Docker Compose v2 mit Unterstützung für
`bind.create_host_path: false`. Benutzer und Repository-URL vor Ort prüfen.
Docker muss lokal laufen; für dieses UID-Mapping wird ein normaler Docker-Daemon
ohne User-Namespace-Remapping vorausgesetzt.

```bash
uname -m
getconf LONG_BIT
docker context inspect
docker info --format '{{.OSType}}/{{.Architecture}}'
docker compose version
```

Das Image wurde für AMD64 und ARM64 geprüft. Die Architektur des Pis nicht anhand
des Modellnamens annehmen; bei 32-Bit-OS zuerst ein geeignetes 64-Bit-System einrichten.
Ein bereits vorhandener Checkout kann weiterverwendet werden. Für eine neue Installation:

```bash
read -rp 'Git-Repository-URL (SSH-Benutzer und Pfad prüfen): ' REPO_URL
sudo install -d -m 0755 -o "$(id -u)" -g "$(id -g)" /opt/meshcore-repeater
git clone "$REPO_URL" /opt/meshcore-repeater
cd /opt/meshcore-repeater
```

Git-Server und SSH-Zugang sind unabhängig vom Containerbetrieb. Es werden keine
Deploy-Hooks benötigt. Keine Git-Zugangsdaten ins Image kopieren.

## Externe Konfiguration und bestehende Identity

```text
/opt/meshcore-repeater/                Git-Checkout mit compose.yaml und Dockerfile
/etc/meshcore-repeater/config.local.toml
/etc/meshcore-repeater/identity.key
```

Die folgenden Einrichtungspfade sind ein Einzelinstanzbeispiel; für `west`/`ost`
die jeweiligen Hostpfade aus `.env` verwenden. Die bereits verwendete binäre
Identity-Datei sicher auf dem Pi bereitstellen.
Keinen neuen Schlüssel erzeugen. Folgende Einrichtung ist nur beim ersten Mal nötig
und verweigert das Überschreiben vorhandener Zieldateien:

```bash
read -rp 'Pfad der bestehenden Identity-Datei auf dem Pi: ' KEY_SOURCE
read -rp 'Pfad der Konfigurationskopie auf dem Pi: ' CONFIG_SOURCE
sudo install -d -m 0700 -o 10001 -g 10001 /etc/meshcore-repeater
sudo test ! -e /etc/meshcore-repeater/identity.key || exit 1
sudo test ! -e /etc/meshcore-repeater/config.local.toml || exit 1
sudo install -m 0600 -o 10001 -g 10001 -- "$KEY_SOURCE" /etc/meshcore-repeater/identity.key
sudo install -m 0600 -o 10001 -g 10001 -- "$CONFIG_SOURCE" /etc/meshcore-repeater/config.local.toml
sudoedit /etc/meshcore-repeater/config.local.toml
```

In der **externen Konfigurationskopie** auf oberster TOML-Ebene:

```toml
mode = "repeater"
private_key_file = "/etc/meshcore-repeater/identity.key"
```

Die bisherige Zeile `identity_path` dabei ersetzen, nicht zusätzlich stehen lassen.
Alternativ ist `identity_path = "/etc/meshcore-repeater/identity.key"` weiterhin gültig.
RF-, Routing- und übrige Einstellungen aus der geprüften Konfiguration übernehmen.
Der vorhandene Endpunkt ist `192.168.88.92:5055`; kein Host-Network-Modus erforderlich.

Bei der lokalen Prüfung war `config.local.toml` gültig, im Modus `repeater`, mit
vollständiger freigegebener RF-Konfiguration und ohne `token_env`. Ihr Schlüsselpfad
war noch `~/.local/share/meshcore-repeater/identity.key`; diese lokale Datei wurde
nicht verändert. Falls später ein Modem-Token erforderlich wird, muss dessen sichere
Bereitstellung separat eingerichtet werden: Compose reicht derzeit keine Token-
Variablen weiter, ein fehlender konfigurierter Token verhindert den Start.

Der Prozess läuft als UID/GID 10001. Die Schlüsseldatei muss dieser UID gehören,
Modus 0600 haben und eine reguläre Datei ohne Symlink/Hardlink sein. Das Container-
Elternverzeichnis ist bereits passend vorbereitet. Beide Bind-Mounts sind read-only;
fehlende Hostdateien werden nicht automatisch als Verzeichnisse angelegt. Es werden
keine benannten Volumes verwendet. Schlüssel niemals in Git, Image oder Logs aufnehmen.

## Prüfen und starten

Vor dem ersten Start alle bisherigen Repeater-Prozesse, Container und Autostarts
mit derselben Identity oder demselben Radio stoppen. Das gilt auch für den MainPC.
Pro Identity und Modem nur eine Installation betreiben. Andere Instanzen mit
eigenen Identitäten und Modems können unabhängig weiterlaufen.

Optionale Offline-Prüfung vor einem Wechsel (öffnet keine Radioverbindung):

```bash
cd /opt/meshcore-repeater
docker compose config --quiet
docker compose build
docker compose run --rm --no-deps repeater preflight
```

Diese Prüfung läuft auch automatisch bei **jedem** Containerstart: Konfiguration,
Modus, externer Schlüsselpfad, Key-Format/-Rechte, RF-Anforderungen und eventuell
benötigter Token werden geprüft, bevor der Dienst eine Verbindung öffnet. Bei Fehlern
endet er kontrolliert ohne neue Identität zu erzeugen. `unless-stopped` kann ihn dann
wiederholt starten; zuerst die Ursache beheben.

Nach Betriebsfreigabe:

```bash
docker compose up -d --build
```

Dieser Befehl startet den regulären Repeater einschließlich seiner konfigurierten
Funkfunktion. Er ist kein Offline-Test. Der Healthcheck selbst sendet nichts: Er liest
einen frischen Status-Snapshot und unterscheidet Prozess-, TCP- und RF-Bereitschaft.
`up -d` wartet nicht auf einen gesunden Dienst; anschließend `docker compose ps` und
Logs prüfen. Optional auf Bereitschaft warten:

```bash
docker compose up -d --build --wait --wait-timeout 120
```

Das Root-Dateisystem ist read-only. Temporäre Daten liegen auf begrenztem tmpfs.
Capabilities sind entfernt, Privilegienerweiterung ist gesperrt. Docker-Logs sind auf
3 Dateien à 10 MB begrenzt. Die bestehende Reconnect-Logik bleibt unverändert;
`unhealthy` allein löst keinen Docker-Neustart aus.

## Startfehler eingrenzen

Bei einer Neustartschleife zuerst die Offline-Prüfung aufrufen; sie öffnet keine
Radioverbindung und startet keine zweite Repeater-Instanz:

```bash
docker compose run --rm --no-deps repeater preflight
```

Die Diagnose nennt die fehlgeschlagene Stufe ohne Konfigurationswerte oder
Schlüsselmaterial auszugeben:

- `identity_path`: In der externen Konfigurationskopie genau eine Option
  `private_key_file` oder `identity_path` auf `/etc/meshcore-repeater/identity.key`
  setzen. Ein Pfad unter `~/.local/share` verweist im Container nicht auf den Host-Key.
- `configuration`: Bind-Mount, Leserechte, TOML-Syntax und erlaubte Optionen prüfen.
- `key_permissions` / `key_directory_permissions`: UID 10001, Schlüsselmodus 0600
  bzw. Elternverzeichnis 0700 prüfen; keine Rechteprüfungen abschalten.
- `key_length` / `key_invalid`: Bestehende binäre Identity prüfen, nicht neu erzeugen.
- `rf_configuration` / `radio_token`: RF-Freigaben bzw. benötigte Zugangsdaten fehlen.
- Nach `production_preflight_ok` gefolgt von `runtime failed`: vorangehende
  `rf_state`-Meldungen auf Verbindungs-/Firmware-/RF-Startfehler prüfen.

Ältere Images geben nur `Production validation/runtime failure` aus. Nach Übernahme
der Diagnoseänderung mit `docker compose build` neu bauen und die Offline-Prüfung
wiederholen. Den Dienst erst nach Klärung des Fehlers neu erstellen.

## Betrieb, Updates und Rückkehr zu einem früheren Stand

```bash
cd /opt/meshcore-repeater
docker compose logs -f --tail=100
docker compose ps
docker compose stop
docker compose up -d
docker compose restart
docker compose exec repeater python -m meshcore_repeater.runtime health
docker compose exec repeater python -m meshcore_repeater.runtime version
```

`stop` lässt den Container bewusst gestoppt; `unless-stopped` startet einen laufenden
Dienst nach Prozessfehlern bzw. Docker-Neustart wieder. `docker compose down` entfernt
Container und Compose-Netzwerk, aber nicht die externen Konfigurations-/Key-Dateien.
Bei Konfigurationsänderungen an Bind-Mount-Dateien den Container neu erstellen:

```bash
docker compose up -d --force-recreate
```

Für ein Update den gewünschten Git-Stand im Checkout auswählen und erneut
`docker compose up -d --build` ausführen. Für eine Rückkehr genauso den früheren
Git-Stand auswählen und neu bauen. Konfiguration und Identity bleiben erhalten;
der gewählte Stand muss sie weiterhin verstehen. Ein automatischer Rollback findet
nicht statt. Die optionale Offline-Prüfung vor dem Wechsel schützt vor erkennbaren
Konfigurations- und Mountfehlern, solange die alte Instanz noch läuft.

Die Versionsdiagnose zeigt die Paketversion. Commit/Release bleiben beim einfachen
Compose-Build `unknown`; es werden keine Git-Daten oder Secrets in den Build-Kontext
kopiert. Den ausgecheckten Stand mit `git rev-parse HEAD` prüfen. Basisimage-Digest
und Python-Abhängigkeiten sind fixiert; Debian-Buildpakete können sich ändern,
bitidentische Neubauten sind daher nicht garantiert.

## Umstieg vom bisherigen Archiv-Deployment

Die bestehenden externen Dateien unverändert weiterverwenden. Alte Shell-Overrides
entfernen, damit Compose die Datei im Checkout verwendet:

```bash
unset COMPOSE_FILE COMPOSE_ENV_FILES COMPOSE_PROJECT_NAME REPEATER_IMAGE
cd /opt/meshcore-repeater
docker compose config --quiet
```

Vor dem Umstieg die bisherige Instanz mit ihrer bisherigen Compose-Datei und
ihrem bisherigen Projektnamen herunterfahren. Die neue `.env` vergibt einen
instanzspezifischen Namen; ein `down` mit dem neuen Namen entfernt den alten
Container nicht. Danach offline prüfen und mit `docker compose up -d --build` starten.
Alte `.deploy`-Verzeichnisse werden nicht mehr verwendet und nicht automatisch gelöscht.
Keine zweite Instanz mit derselben Identity oder demselben Modem parallel starten.

## Lokale Tests ohne Funkhardware

```bash
.venv/bin/python -m pytest -q
docker compose config --quiet
docker compose build
python3 tests/container_smoke.py meshcore-repeater-west:local
```

Der Container-Smoke-Test verwendet ausschließlich temporäre Dummy-Dateien und
`--network none`. Nicht den Produktivdienst auf dem MainPC starten.
