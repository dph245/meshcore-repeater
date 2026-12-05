# MeshCore-Repeater mit Docker Compose

Ein Checkout, zum Beispiel unter `~/src/meshcore-repeater`, baut ein gemeinsames
Image für `rodeland` und `ost`. Für den lokalen Linux-Docker-Daemon ohne
User-Namespace-Remapping ist kein `sudo chown` an den Instanzdateien nötig.
`tools/compose` setzt die Container-UID/GID auf die IDs des angemeldeten Benutzers.
Benötigt werden Docker-Zugriff für diesen Benutzer und Docker Compose ab 2.24.

## Konfiguration im Home-Verzeichnis

```text
~/.config/meshcore-repeater/
  rodeland/
    config.local.toml   # Modem, Funk, Routing, Scopes, MQTT und Companion
    identity.key        # vorhandene binäre Repeater-Identität
    companion.key       # nur bei aktiviertem Companion
    .env                # optional: Zugangsdaten und bestehende MCR_-Overrides
  ost/                  # dieselben Dateinamen mit eigenen Werten und Schlüsseln
  compose.env           # optional: veröffentlichte Companion-Hostports
```

Mit gesetztem `XDG_CONFIG_HOME` liegt die Konfiguration unter
`$XDG_CONFIG_HOME/meshcore-repeater`. `REPEATER_CONFIG_DIR` kann den
gesamten Basispfad durch einen absoluten Pfad ersetzen. Compose
bindet pro Dienst nur das jeweilige Instanzverzeichnis schreibgeschützt als
`/etc/meshcore-repeater` ein. Konfiguration und Schlüssel bleiben beim
Image-Build auf dem Host.

### Bestehende Instanzen übernehmen

Pro Instanz das Zielverzeichnis als angemeldeter Benutzer mit `mkdir -m 0700`
anlegen. Für den Standardpfad zuerst mit
`mkdir -p -m 0700 "$HOME/.config/meshcore-repeater"` das Elternverzeichnis
anlegen. Aus dem bisherigen `instances/<name>/` die `scopes.toml` als
`config.local.toml`, die vorhandene `.env` und die verwendeten Schlüssel in
das neue, leere Instanzverzeichnis kopieren. Für Dateien `install -m 0600`
verwenden. Gehören die alten Dateien UID 10001, für diese einmalige Kopie
`sudo install -o "$(id -u)" -g "$(id -g)" -m 0600 QUELLE ZIEL` verwenden.

Aus einer älteren Installation mit vollständiger TOML kann diese direkt als
`config.local.toml` übernommen werden. Der Repeater-Keypfad im Container
bleibt `/etc/meshcore-repeater/identity.key`. Für einen aktivierten Companion
`/etc/meshcore-repeater/companion.key` verwenden. Die jeweiligen Schlüsselkopien
mit `cmp` gegen die Originale prüfen und die alten Dateien als Sicherung
behalten. Modem-, RF-, Scope- und MQTT-Einstellungen unverändert übernehmen.
Eine bestehende `.env` hat weiterhin Vorrang vor den TOML-Werten.
Die [Environment-Referenz](sprint-3k-d.md#environment-referenz) beschreibt die
vorhandenen Overrides.

### Neue Instanz einrichten

[config.example.toml](../config.example.toml) als `config.local.toml` mit
Modus `0600` ins jeweilige Instanzverzeichnis kopieren. Für den
Produktions-Preflight `mode = "repeater"` und den internen Repeater-Keypfad
setzen. Die Modemadresse und alle RF-Werte für die konkrete Hardware
eintragen. Die Beispiele enthalten keine Freigabe für Live-TX. Der
[RF-Vertrag](radio-configuration.md) beschreibt die Startbedingungen.
Den vorhandenen Schlüssel kopieren oder eine vorhandene Hex-Identität mit
dem [Identity-Werkzeug](identity.md) importieren. Repeater-Key und ggf.
Companion-Key brauchen Modus `0600`, ihr Instanzverzeichnis `0700`. Bei
deaktiviertem Companion kann `companion.key` fehlen.

Für einen über Compose erreichbaren Companion `bind_host = "0.0.0.0"` und
`tcp_port = 5000` in `[companion]` setzen. Die Hostbindung legt Compose separat fest.

`.env` ist nur nötig, wenn die Konfiguration Zugangsdaten aus der Umgebung
liest oder bestehende Overrides verwendet. Zugangsdaten mit `$` oder `#`
in Compose-Env-Dateien in einfache Anführungszeichen setzen.

## Bauen, prüfen und starten

Im Checkout ausführen:

```bash
./tools/compose build
./tools/compose run --rm --no-deps rodeland preflight
./tools/compose up -d --no-build rodeland
./tools/compose ps
./tools/compose logs -f --tail=100 rodeland
```

`docker compose build` funktioniert auch direkt. Für den Betrieb
`./tools/compose` verwenden, damit die Container mit den IDs des
Dateieigentümers laufen und die optionale `compose.env` gelesen wird.
`rodeland` baut das gemeinsame Image. Für `ost` reichen nach dem Build der
eigene Preflight und `./tools/compose up -d --no-build ost`. Pro Modem
höchstens eine Instanz starten. Bei Migration den jeweils alten Repeater
vor dem Start der neuen Instanz stoppen.

Der Preflight prüft Konfiguration, RF-Startbedingungen, Repeater-Key und
benötigte Modem-Zugangsdaten ohne Radio- oder MQTT-Verbindung. Für einen
aktivierten Companion dessen Key zusätzlich mit den Originaldaten und
Dateirechten abgleichen. Der Companion lädt seinen Schlüssel beim Start.

```bash
./tools/compose exec ost python -m meshcore_repeater.runtime health
./tools/compose exec ost python -m meshcore_repeater.runtime version
./tools/compose stop ost
```

Für reine TOML- oder Key-Änderungen den Preflight erneut ausführen und
den betroffenen Dienst mit `./tools/compose restart ost` neu starten. Bei
Änderungen an `.env`, `compose.env` oder dem Image
`./tools/compose up -d --no-build ost` ausführen, damit Compose den
Container bei Bedarf neu erstellt. `down` entfernt die Container und
das Compose-Netzwerk. Die Dateien im Home-Verzeichnis bleiben erhalten.

Die beiden Companion-Ports liegen standardmäßig auf Loopback. Optional die
[Vorlage](../.env.example) als `compose.env` kopieren und
`REPEATER_RODELAND_COMPANION_PUBLISH=127.0.0.1:5000` und
`REPEATER_OST_COMPANION_PUBLISH=127.0.0.1:5001` in `compose.env` anpassen.
Für LAN-Zugriff gelten die [Zugriffsbeschränkungen für den Companion](sprint-3k-d.md#lan-zugriff-und-betrieb).

## Diagnose und Rückkehr

- `configuration` oder fehlende Mount-Quelle: Instanzverzeichnis und
  `config.local.toml` prüfen. `./tools/compose config --quiet` prüft das
  Compose-Modell ohne Ausgabe von Zugangsdaten.
- `identity_path`: interner Pfad `/etc/meshcore-repeater/identity.key`.
- `key_permissions` / `key_directory_permissions`: Schlüssel und
  Instanzverzeichnis müssen dem Benutzer gehören, der `tools/compose` aufruft.
  Modus `0600` bzw. `0700` setzen. Bei Docker mit Rootless-/User-Namespace-
  Betrieb muss die UID-Zuordnung separat berücksichtigt werden.
- `key_length` / `key_invalid`: vorhandene binäre Identität mit der
  Originaldatei vergleichen.
- `rf_configuration` / `radio_token`: RF-Freigaben oder benötigte
  Modem-Zugangsdaten prüfen. Folgt auf `production_preflight_ok` ein
  Laufzeitfehler, die vorherigen `rf_state`-Meldungen lesen.

Zur Rückkehr auf den bisherigen Stand den neuen Dienst stoppen, das vorige
Image aus dem bisherigen Git-Stand bauen und die bisherige Compose-Struktur
mit den gesicherten Instanzdateien starten. Beim einfachen Compose-Build
bleiben die Commit-/Release-Metadaten `unknown`. Der ausgecheckte Stand
lässt sich mit `git rev-parse HEAD` prüfen.

## Lokale Offline-Tests

```bash
.venv/bin/python -m pytest -q
./tools/compose config --quiet
python3 tests/container_smoke.py meshcore-repeater:local
```

Der Container-Smoke-Test verwendet Testschlüssel und `--network none`.
Der Compose-Modelltest verwendet temporäre Verzeichnisse und braucht
keinen Docker-Daemon.
