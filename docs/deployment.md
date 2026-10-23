# Produktionsbetrieb – Sprint 3f

Diese Anleitung wird erst nach ausdrücklicher Freigabe auf den beiden Pis ausgeführt.
Während der lokalen Implementierung werden `.40`, `.245` und `.92` nicht kontaktiert.
MainPC: Entwicklung und simulierte Tests; `.40`: ausschließlich Git; `.245`: einziger
produktiver Repeater; `.92:5055`: vorhandenes Heltec/OpenHop-Modem.

## Voraussetzungen und Freigabe

SSH-Benutzer, Git-Pfad, Distribution und Architektur müssen vor Ort geprüft werden.
Es gibt keine Push-Hooks, CI-Deployments oder automatische Updates. Ein Release ist
per geprüftem, annotiertem Tag freizugeben; Tags niemals verschieben. Ein annotierter
Tag ist keine kryptographische Signatur: SSH-Zugriff und Tag-Freigaben sind Vertrauensgrenzen.
Für signierte Tags zusätzlich vor Freigabe `git verify-tag "$TAG"` verwenden.

Auf dem Pi werden Git, Bash, tar, util-linux (`flock`), Docker Engine und das Compose-v2-
Plugin mit `up --wait` und `bind.create_host_path` benötigt. Docker installiert man
passend zur tatsächlich vorgefundenen Distribution. Rootless Docker/userns-remap ist
mit dem hier gewählten UID-Mapping nicht validiert. Docker-Zugriff ist erforderlich.

Vor **jedem ersten Produktivstart** alle bisherigen Repeater-Prozesse, Container und
Autostart-Dienste auf MainPC und Pi kontrolliert stoppen/deaktivieren. Auch andere
Hosts dürfen dieselbe Identität oder dasselbe Modem nicht bedienen. Ein lokaler
Containername kann keine exklusive Nutzung über mehrere Rechner erzwingen.
Nur `/opt/meshcore-repeater/deploy.sh` als Deployment-Einstieg verwenden; keine
zweite Installation und keine parallelen manuellen Compose-Starts betreiben.

## 1. Git-Server 192.168.88.40

Auf dem MainPC in Bash die tatsächlich freigegebenen Werte eingeben (keine Secrets):

```bash
read -rp 'SSH-Benutzer auf Git-Pi: ' GIT_USER
read -rp 'SSH-Benutzer auf Produktions-Pi: ' PI_USER
read -rp 'Absoluter Bare-Repository-Pfad auf Git-Pi: ' GIT_REPO
export GIT_USER PI_USER GIT_REPO
ssh "$GIT_USER@192.168.88.40"
```

Auf `.40`, nach Installation von Git und Einrichtung des SSH-Zugangs:

```bash
read -rp 'Absoluter Bare-Repository-Pfad: ' GIT_REPO
umask 077
mkdir -p -- "$GIT_REPO"
git init --bare "$GIT_REPO"
git -C "$GIT_REPO" config receive.denyNonFastForwards true
git -C "$GIT_REPO" config receive.denyDeletes true
exit
```

Keine Deployment-Hooks installieren. Bare-Repository sichern. Auf dem MainPC:

```bash
cd /home/oliver/src/meshcore-repeater
git status --short
git remote -v
# Existierendes production-Remote erst nach Prüfung der eingegebenen Werte ändern:
git remote set-url production "$GIT_USER@192.168.88.40:$GIT_REPO"
# Bei einem neuen Checkout ohne Remote stattdessen: git remote add production ...
git push production HEAD
```

Neue Sprint-Dateien zuerst prüfen, gezielt committen und vollständig testen. Weder
`config.local.toml` noch Schlüssel hinzufügen; `git add -f` hierfür niemals verwenden.
Der Docker-Kontext verwendet eine Allowlist und enthält nur Dockerfile, Paketmetadaten,
Lockdatei und Python-Quellen. `.gitignore` schützt zusätzlich Konfiguration, Schlüssel,
Logs und lokale Deployment-Daten. Bereits eingecheckte Secrets werden dadurch nicht
entfernt. Bei einem Fund melden/rotieren; keine automatische Historienumschreibung.

Release auf dem MainPC:

```bash
read -rp 'Freigegebener Release-Tag, z.B. v0.3.1: ' TAG
test -z "$(git status --porcelain)" || exit 1
git tag -a "$TAG" -m "Freigegebenes Release $TAG"
git push production "refs/tags/$TAG"
```

## 2. Produktions-Pi 192.168.88.245

```bash
ssh "$PI_USER@192.168.88.245"
uname -m
getconf LONG_BIT
cat /etc/os-release
docker info --format '{{.OSType}}/{{.Architecture}}'
docker compose version
docker compose up --help
```

`aarch64`/`arm64` wird als `linux/arm64`, `x86_64`/`amd64` als `linux/amd64` gebaut.
Ein 32-Bit-OS wird vom Deployment abgewiesen; dafür zuerst ein geprüftes 64-Bit-OS
bereitstellen. Keine ARM64-Annahme allein aufgrund des Raspberry-Pi-Modells.
Docker-Daemon muss lokal sein (`docker context inspect` prüfen).

Auf `.245`:

```bash
read -rp 'SSH-Benutzer auf Git-Pi: ' GIT_USER
read -rp 'Absoluter Bare-Repository-Pfad auf Git-Pi: ' GIT_REPO
sudo install -d -m 0755 -o "$(id -u)" -g "$(id -g)" /opt/meshcore-repeater
git clone -o production "$GIT_USER@192.168.88.40:$GIT_REPO" /opt/meshcore-repeater
cd /opt/meshcore-repeater
read -rp 'Freigegebener initialer Release-Tag: ' TAG
git fetch --no-tags production "refs/tags/$TAG:refs/tags/$TAG"
git checkout --detach "$TAG"
sudo systemctl enable --now docker
```

SSH-Schlüssel des Produktionsbenutzers auf `.40` möglichst nur zum Lesen berechtigen.
Keine Git-Schlüssel in Container oder Images kopieren.

## 3. Bestehende Identität und externe Konfiguration

Die bisherige **binäre** Identity-Datei (32 oder 64 Bytes) über einen geschützten
administrativen Transfer bereitstellen. Kein `--init-identity` auf Produktion. Schlüssel
nicht anzeigen, nicht als Argumentinhalt, Environment-Wert oder Log ausgeben. Eine
geschützte Offline-Sicherung behalten. Die folgenden Befehle lesen lediglich Pfade ein:

```bash
read -rp 'Pfad der sicher bereitgestellten bestehenden identity.key auf diesem Pi: ' KEY_SOURCE
read -rp 'Pfad der bereitgestellten Konfigurationskopie auf diesem Pi: ' CONFIG_SOURCE
sudo install -d -m 0700 -o 10001 -g 10001 /etc/meshcore-repeater
sudo test ! -e /etc/meshcore-repeater/identity.key || exit 1
sudo install -m 0600 -o 10001 -g 10001 -- "$KEY_SOURCE" /etc/meshcore-repeater/identity.key
sudo install -m 0600 -o 10001 -g 10001 -- "$CONFIG_SOURCE" /etc/meshcore-repeater/config.local.toml
sudoedit /etc/meshcore-repeater/config.local.toml
```

Nur die Produktionskopie bearbeiten. Auf oberster TOML-Ebene genau eine der beiden
kompatiblen Optionen verwenden:

```toml
private_key_file = "/etc/meshcore-repeater/identity.key"
# Alternativ: identity_path = "/etc/meshcore-repeater/identity.key"
mode = "repeater"
```

Die vorhandenen RF-/Routing-Einstellungen bewusst übernehmen; keine beispielhaften
Frequenzen oder TX-Freigaben blind aktivieren. Die bestehende Live-RF-Validierung bleibt
wirksam. Im vorhandenen `[[radios]]`-Block `host = "192.168.88.92"` und `port = 5055`
prüfen. Falls `token_env` konfiguriert ist, bricht der aktuelle Produktions-Wrapper ohne
entsprechende Variable ab. Die mitgelieferte Compose-Datei reicht keine Tokens weiter;
bei einem authentifizierten Modem ist ein separat geprüfter Secret-Datei-Adapter noch
nötig. Token nicht in Compose, Image oder Git eintragen.

UID/GID 10001 muss im Container lesen können; Schlüsseldatei exakt Modus 0600,
Eigentümer 10001, reguläre Datei, kein Symlink/Hardlink. Das Elternverzeichnis ist 0700.
Mounts sind einzeln read-only und erzeugen keine fehlenden Hostpfade. Keine Volumes.

## 4. Deployment und Update

Nach Freigabe und Abschalten aller anderen Repeater auf `.245`:

```bash
cd /opt/meshcore-repeater
read -rp 'Explizit freigegebener Release-Tag: ' TAG
./deploy.sh "$TAG"
```

Das Skript sperrt konkurrierende Deployments in diesem Checkout, verlangt einen
sauberen Arbeitsbaum, holt ausschließlich den angegebenen Tag und akzeptiert nur
annotierte Tags. Es archiviert dessen Commit unter `.deploy/releases/<commit>` und
baut dort das Image. Der Kontroll-Checkout selbst wird nicht umgeschrieben.
Das Image wird nach Commit benannt; ein vorhandenes Image wird bei Rollback wiederverwendet.
Python-Abhängigkeiten und Upstream-Commit sind fixiert, das Basisimage ist per
Multiarch-Digest fixiert. Debian-Buildpakete stammen aus dem aktuellen Bookworm-Repository;
bitidentische Neubauten sind deshalb nicht garantiert. Freigegebene Images behalten
und bei Bedarf mit `docker image save` extern sichern; kein ungeprüftes Image-Pruning.

Vor dem Stoppen läuft ein kurzlebiger **Offline-Preflight** mit den tatsächlichen Mounts
und Berechtigungen. Dieser lädt nur Konfiguration/Identität und öffnet kein Modem.
Dann wird die alte Compose-Instanz vollständig entfernt, die neue gestartet und bis
zu 120 Sekunden auf passiven Health-Status gewartet. Der Produktivprozess selbst darf
nach dieser expliziten Freigabe regulär senden; der Healthcheck löst keine Sendung aus.
Ein erfolgreicher Wechsel aktualisiert `.deploy/current` atomar.

Bei einem Startfehler: erst neue Instanz entfernen, dann vorheriges Image starten.
Scheitert das Entfernen, wird **kein** Rollback-Container gestartet. Bei fehlendem
vorherigen Release bleibt der Dienst aus. Fehler vor dem Stoppen lassen den alten
Dienst unangetastet. SIGKILL/Stromausfall können die Zustandsdatei hinter dem tatsächlichen
Containerstand zurücklassen; dann zuerst `docker ps -a` und die Logs prüfen, aktive
Instanz eindeutig stoppen/entfernen und erst danach das gewünschte Tag erneut deployen.

## 5. Betrieb, Logs und Rollback

In einer Shell auf `.245` aktive Compose-Datei auswählen:

```bash
cd /opt/meshcore-repeater
read -r COMMIT < .deploy/current
export COMPOSE_FILE="$PWD/.deploy/releases/$COMMIT/compose.yaml"
export COMPOSE_ENV_FILES="$PWD/.deploy/releases/$COMMIT/deploy.env"
export COMPOSE_PROJECT_NAME=meshcore-repeater
docker compose ps
docker compose logs -f --tail=100
# Stoppen (restart: unless-stopped respektiert bewusstes Stoppen):
docker compose stop
# Wieder starten, explizite Betriebsfreigabe vorausgesetzt:
docker compose up -d --wait --wait-timeout 120
# Neustart derselben Version:
docker compose restart
# Passive Zustandsdiagnose und Versionsdaten:
docker compose exec repeater python -m meshcore_repeater.runtime health
docker compose exec repeater python -m meshcore_repeater.runtime version
```

Für ältere Compose-v2-Versionen ohne `COMPOSE_ENV_FILES` stattdessen bei jedem Aufruf
`docker compose --env-file "$PWD/.deploy/releases/$COMMIT/deploy.env"` verwenden.
Logs werden per `json-file` auf 3 × 10 MB begrenzt. Prozesszustand und TCP-/RF-Bereitschaft
stehen getrennt im Health-Snapshot. Ein Snapshot älter als 15 Sekunden ist ungesund.
Ein abgebrochener Healthcheck selbst öffnet keine Verbindung. `unhealthy` startet
Docker nicht automatisch neu; die vorhandene Radio-Reconnect-Logik läuft weiter.
Bei initial unerreichbarem Modem kann der Prozess beendet werden; Docker startet ihn
mit `unless-stopped` erneut. Dauerhafte Fehler in Konfiguration/Mounts zuerst beheben.

Manueller Rollback, ohne Änderung der Konfiguration oder des Keys:

```bash
cd /opt/meshcore-repeater
read -rp 'Früher freigegebener Release-Tag: ' TAG
./deploy.sh "$TAG"
```

Die alte Version muss die aktuelle Konfiguration verstehen; Preflight prüft dies vor
dem Wechsel. Das Git-Remote muss auch bei Rollback erreichbar sein (expliziter Tag-Fetch).
Bei Git-Ausfall kann die nachweislich alte, lokal gespeicherte Compose-Datei mit ihrem
Image manuell gestartet werden, **erst nachdem jede aktuelle Instanz gestoppt und
entfernt wurde**. Danach Deployment-Zustand kontrolliert abgleichen.

## 6. Lokale Prüfung ohne Hardware

```bash
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q .research/openhop_core/tests
bash -n deploy.sh
REPEATER_IMAGE=meshcore-repeater:test docker compose config --quiet
docker build -t meshcore-repeater:test .
python3 tests/container_smoke.py meshcore-repeater:test
# Nur passive Metadaten; kein Produktionsstart auf dem MainPC:
docker run --rm --network none --read-only meshcore-repeater:test version
# Muss ohne Mounts kontrolliert mit Exit-Code 1 scheitern:
docker run --rm --network none --read-only meshcore-repeater:test preflight
```

ARM64 wird entweder auf dem verifizierten ARM64-Pi nativ gebaut oder lokal mit bereits
eingerichteter Buildx/QEMU-Unterstützung (`docker buildx inspect --bootstrap` prüfen):

```bash
docker buildx build --platform linux/arm64 --load -t meshcore-repeater:arm64-check .
```

Keine Emulation oder Hardware-Unterstützung als gegeben voraussetzen. Container-Tests
mit Dummy-Identitäten dürfen ausschließlich `--network none` verwenden. Echte
Modemunterbrechungen und Wiederanlauf auf dem Ziel-Pi bleiben ein separat freizugebender
Abnahmetest. Reconnect und Funklogik werden lokal mit simulierten TCP-Endpunkten getestet.
