# Sprint 3f – Implementierung und lokale Abnahme

> Historischer Abnahmebericht. Der hier beschriebene Release-Archiv-Ablauf wurde
> inzwischen durch normalen Docker-Compose-Betrieb ersetzt; `deploy.sh` wurde
> entfernt. Aktuelle Befehle stehen ausschließlich in [deployment.md](deployment.md).

Stand: 2026-10-23. Keine Verbindung zu `192.168.88.40`, `.245` oder `.92` aufgebaut;
keine echten Funkpakete gesendet. `config.local.toml` und produktive Schlüssel wurden
nicht bearbeitet. Keine Änderungen an Routing, Flooding, Regionsfiltern, LBT,
ANON_REQ oder TX-Scheduling. Kein Commit, Release-Tag oder Push automatisch erstellt.

## Dateien

Neu:

- `.dockerignore`: Allowlist für den Build-Kontext.
- `Dockerfile`: Multiarch-Basis per Digest, zweistufiger Build, UID/GID 10001.
- `requirements.lock`: fixierte direkte/transitive Laufzeitabhängigkeiten.
- `compose.yaml`: read-only, Bind-Mounts ohne automatische Pfaderzeugung, tmpfs,
  eingeschränkte Rechte, rotierende Logs, Restart-Policy, passiver Healthcheck.
- `deploy.sh`: expliziter annotierter Tag, sauberer Checkout, Sperre, archivierter
  Release-Build, Offline-Preflight, Stop-vor-Start, automatischer Fehler-Rollback.
- `src/meshcore_repeater/runtime.py`: Produktions-Preflight, redigierte Fehler,
  Versionsdaten und passive Prozess-/Radiozustände.
- `tests/test_deployment.py`: 15 neue Offline-Regressionstests.
- `tests/container_smoke.py`: explizit gestartete, netzwerklose Container-Prüfungen
  mit temporärer Dummy-Identität.
- `docs/deployment.md`: vollständige Einrichtungs- und Betriebsanleitung.
- `docs/sprint-3f.md`: dieser Abnahmebericht.

Geändert:

- `.gitignore`: zusätzliche Secret-/Konfigurations-/Artefaktmuster.
- `README.md`: Verweis auf Deployment.
- `config.example.toml`: dokumentierte externe Schlüsseloption.
- `src/meshcore_repeater/config.py`: `private_key_file` als kompatibler Alias;
  gleichzeitige Angabe mit `identity_path` wird abgewiesen.
- `src/meshcore_repeater/identity.py`: Lesen erzeugt keine Verzeichnisse mehr.
- `src/meshcore_repeater/cli.py`: Status-Task im bestehenden Lifecycle;
  keine zusätzlichen Radio-Kommandos.

## Prüfergebnisse

- Projektsuite: **698 bestanden**, einschließlich 15 neuer Tests.
- Upstream-Suite am gepinnten Commit
  `e07722ea96093752ac8b3c6772d653f8b68224bf`: **1.827 bestanden**, Exit 0.
- Initiale Sandbox-Läufe konnten lokale Test-Sockets nicht öffnen; diese wurden
  beendet und die vollständigen Suites mit erlaubten lokalen Sockets erfolgreich
  wiederholt. Kein Hardware-Test wurde dadurch aktiviert.
- `bash -n deploy.sh`, `docker compose config --quiet`, `git diff --check`: erfolgreich.
- AMD64-Image `meshcore-repeater:sprint3f-local`: erfolgreich gebaut.
- ARM64-Image `meshcore-repeater:sprint3f-arm64`: erfolgreich lokal mit Buildx/QEMU
  gebaut; native Zielhardware damit noch nicht geprüft.
- AMD64- und ARM64-Container-Smoke (ARM64 unter QEMU): erfolgreich, mit
  `--network none`, Dummy-Identität,
  Produktions-UID, read-only Root und tmpfs. Geprüft: offline Preflight, fehlende
  Konfiguration/Schlüssel/Mountquelle, falsche Schlüsselrechte, gleiche öffentliche
  Identität in zwei frischen Containern, Schreibschutz, passiver Healthcheck und
  Import des tatsächlichen Diensteinstiegspunkts.
- Schlüssel/Produktionskonfiguration sind im geprüften Image nicht vorhanden.
  Im getrackten Bestand fanden die geprüften Secret-Muster keine Kandidaten;
  in den Dateinamen der Git-Historie keine lokalen Konfigurationen/Key-Dateien.
  Das ist eine gezielte Prüfung, keine Garantie gegen beliebig versteckte Secrets.
- Deployment-Fehlerfälle werden mit echtem lokalem Git und simuliertem Docker
  ausgeführt: Buildfehler, Preflightfehler, Stopfehler und fehlerhafter Start mit
  Rollback. Kein neuer Start bei Stopfehler; Rollback erst nach Kandidaten-Stopp.
- TCP-Unterbrechungen/Reconnect sind durch die vorhandenen simulierten Projekttests
  abgedeckt. Reale Modem- und Zielhardware-Abnahme steht ausdrücklich noch aus.

## Noch erforderliche Einrichtung nach Freigabe

1. Tatsächliche SSH-Benutzer, Git-Pfad, Pi-OS und Docker-Architektur prüfen.
2. Bare-Repository und SSH-Zugriff auf `.40` nach `deployment.md` einrichten;
   vorhandenes `production`-Remote prüfen, keine Deployment-Hooks installieren.
3. Änderungen prüfen/committen, annotiertes Release freigeben und gezielt pushen.
4. Auf `.245` Docker/Compose installieren, freigegebenes Tag unter
   `/opt/meshcore-repeater` auschecken.
5. Bestehende Identität und Konfigurationskopie unter `/etc/meshcore-repeater`
   mit UID/GID 10001 und den dokumentierten Rechten bereitstellen. Nie neu generieren.
6. Alle bisherigen Instanzen/Autostarts mit derselben Identität oder demselben Radio
   abschalten, dann ausschließlich das freigegebene Tag per `deploy.sh` starten.
7. Passive Diagnose prüfen; Hardware-Reconnect-/Neustart-Abnahme separat freigeben.

Offene Betriebsparameter: tatsächliche Architektur, SSH-Zugänge, RF-Konfiguration und
gegebenenfalls Modem-Authentifizierung. Die Compose-Datei unterstützt keinen Token-
Datei-Adapter; ein gesetztes `token_env` ohne bereitgestellte Variable scheitert im
Preflight. Rollback benötigt den Git-Server und das erhaltene Release-Image; nach
Stromausfall während des Wechsels kann eine manuelle Zustandsprüfung nötig sein.
