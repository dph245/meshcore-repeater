# MeshCore-Repeater

## Projektwissen nach jedem Sprint pflegen

- Zum Sprintabschluss prüfen, welche belegten Erkenntnisse zu Architektur,
  Konventionen, Tests oder Stolperfallen künftige Arbeiten verbessern. Nur
  diese kurz und technisch nachvollziehbar ergänzen.
- Bestehende Einträge mit Code, Tests oder aktueller Projektdokumentation
  abgleichen. Widersprüche und nachweislich überholte Angaben korrigieren,
  weiterhin gültige Anweisungen bewahren.
- Doppelte Hinweise zusammenführen und für Details auf die zuständigen Dateien
  verweisen. Temporäre Fehler und Sprint-Protokolle gehören in die
  Sprint-Dokumentation. Änderungen an dieser Datei kurz im Sprint-Fazit nennen.

## Architektur und Betrieb

- `src/meshcore_repeater/cli.py` verbindet TCP-Funkadapter, MQTT und Routing.
  MQTT erfasst RX vor Deduplication und Routing. `radio.py` kapselt den
  Radiozugriff, `repeater.py` das Backend und den Dispatcher.
- `observe` und `simulate` ändern keine Funkparameter. Live-TX über die CLI
  erfordert den Modus `repeater` und `--enable-rf-tx`. Der Produktionsstart
  schaltet Live-TX nach dem Preflight frei. Der Funkadapter prüft Firmware und
  RF-Parameter bei jeder Verbindung erneut. Das SET/GET-Echo bestätigt die
  Firmwareparameter. Siehe [RF-Konfiguration](docs/radio-configuration.md).
- `compose.yaml` nutzt ein gemeinsames Image für `rodeland` und `ost` mit
  getrennten Instanzverzeichnissen unter `~/.config/meshcore-repeater`
  (alternativ `XDG_CONFIG_HOME` oder `REPEATER_CONFIG_DIR`). Compose bindet
  sie schreibgeschützt ein. `tools/compose` setzt UID/GID für den Zugriff
  auf die privaten Dateien und den Status-tmpfs. Pro Instanz ist
  `config.local.toml` erforderlich, auch wenn sie bei bestehender `.env`
  leer bleibt. Bestehende Schlüssel bei Updates übernehmen und Zugangsdaten
  aus Logs und Git heraushalten. Siehe
  [Deployment](docs/deployment.md) und [Identitäten](docs/identity.md).
- Build und Laufzeit teilen im `Dockerfile` das per Multiarch-Digest fixierte
  Python-Image und den pip-Pin. Nach Updates das gebaute Image mit
  `python3 tests/container_smoke.py IMAGE` offline prüfen. Compose-, Git- und
  System-Python-Tests separat mit den jeweiligen Werkzeugen ausführen.
- OpenHop Core in `pyproject.toml` und `requirements.lock` auf denselben Commit
  pinnen. Bei Updates TCP-Schreibpfade, Dispatcher-Hooks und den Companion-Wire-
  Handshake prüfen. Der Basisanschluss meldet bewusst Protokollversion 13, da
  seine Allowlist die ab Version 14 beworbenen CLI-Kommandos sperrt.

## Lokale Prüfung

- Python ab 3.11. Testabhängigkeiten mit `python -m pip install -e '.[test]'`
  installieren und mit `.venv/bin/python -m pytest -q` prüfen. Die Tests
  verwenden lokale Simulatoren und Testdaten. Hardwareprüfungen separat ausweisen.
- `meshcore-repeater --config config.example.toml --check-config` validiert die
  Konfiguration offline. Der Produktions-Preflight prüft zusätzlich die
  vorhandene Repeater-Identität und die benötigten Modem-Zugangsdaten.
  Beide Prüfungen öffnen weder Radio- noch MQTT-Verbindungen.
