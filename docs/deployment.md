# MeshCore-Repeater mit Docker Compose

Seit Sprint 3k-D: ein Checkout, ein Image, zwei unabhängige Services `rodeland`
und `ost`. Die vollständige [Einrichtung, Environment-Referenz und manuelle
Migration](sprint-3k-d.md) ersetzt das bisherige Zwei-Checkout-Deployment.
Vorhandene Schlüssel und Funk-/Routingparameter unverändert übernehmen.

## Normaler Betrieb

```bash
cd /opt/meshcore-repeater
git pull
docker compose build rodeland
docker compose up -d --no-deps rodeland
docker compose up -d --no-deps ost
docker compose ps
docker compose logs -f --tail=100 rodeland
```

Nur `rodeland` baut das gemeinsame Image `meshcore-repeater:local`. Ost nutzt es
beim eigenen Update. Git-Commits oder Pushes starten kein Deployment.

```bash
docker compose restart ost
docker compose stop ost
docker compose run --rm --no-deps ost preflight
docker compose exec ost python -m meshcore_repeater.runtime health
docker compose exec ost python -m meshcore_repeater.runtime version
```

`preflight` liest Konfiguration und Repeater-Key, ohne Radio-/Brokerverbindung.
Companion-Key separat auf unveränderte Kopie und korrekte Rechte prüfen.
`health` liest nur den passiven Status; es gibt keinen Docker-Healthcheck.
`stop` lässt den Service bewusst gestoppt. `down` betrifft beide Services und
entfernt Container/Netzwerk, nicht die externen Konfigurations-/Key-Dateien.

Geänderte `.env` mit `docker compose up -d --no-deps ost` übernehmen. Nach Austausch
von Bind-Mount-Dateien gegebenenfalls `--force-recreate` ergänzen. Einzelnes
`restart` liest keine neue Containerumgebung ein.

## Diagnose

- `configuration`: TOML, Environment und Bind-Mounts prüfen; Fehlerwerte bleiben unterdrückt.
- `identity_path`: interner Produktionspfad `/etc/meshcore-repeater/identity.key`.
- `key_permissions` / `key_directory_permissions`: UID 10001, Schlüsselmodus 0600
  bzw. interner Elternpfad 0700; keine Rechteprüfungen abschalten.
- `key_length` / `key_invalid`: bestehende binäre Identity prüfen, nicht neu erzeugen.
- `rf_configuration` / `radio_token`: RF-Freigaben bzw. benötigte Zugangsdaten fehlen.
- Nach `production_preflight_ok` gefolgt von `runtime failed`: vorangehende
  `rf_state`-Meldungen auf Verbindungs-/Firmware-/RF-Startfehler prüfen.

Für eine Rückkehr einen kompatiblen früheren Git-Stand bewusst auswählen, Image
neu bauen und Services einzeln neu erstellen. Vor Sprint 3k-D benötigt der alte
Stand die alte TOML-/Compose-Struktur; dafür die gesicherten alten Checkouts nutzen.
Nie zwei Prozesse gleichzeitig mit demselben Modem betreiben.

Commit/Release bleiben beim einfachen Compose-Build `unknown`; den ausgecheckten
Stand mit `git rev-parse HEAD` prüfen. Basisimage-Digest und Python-Abhängigkeiten
sind fixiert; Debian-Buildpakete können sich ändern, bitidentische Neubauten sind
nicht garantiert.

## Lokale Offline-Tests

```bash
.venv/bin/python -m pytest -q
# Mit eingerichteten lokalen Instanzdateien (kann Secrets enthalten: --quiet verwenden):
docker compose config --quiet
# Optional nach lokalem Image-Build:
python3 tests/container_smoke.py meshcore-repeater:local
```

Der Container-Smoke-Test verwendet temporäre Dummy-Dateien und `--network none`.
Nicht den Produktivdienst auf dem MainPC starten. Tests für Compose erzeugen ihre
Instanzdateien ausschließlich temporär und benötigen keinen laufenden Daemon.
