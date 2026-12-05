# Projektstand MeshCore-Repeater

Stand 5. Dezember 2026. Grundlage ist der lokale Branch `main` auf
`71f5215` mit der lokalen Umstellung auf Instanzverzeichnisse im
Home-Verzeichnis. Der lokal gespeicherte Tracking-Ref `origin/main` zeigt
auf `71f5215`. Der Remote-Server und der laufende Produktionsstand wurden
nicht abgefragt.
Die Paketversion in [pyproject.toml](pyproject.toml) ist `0.2.0`.

## Implementierter Funktionsstand

| Bereich | Aktueller Stand |
| --- | --- |
| Laufzeit | Python ab 3.11 mit fest gepinntem OpenHop Core. Pro Prozess genau ein OpenHop-TCP-Modem. `observe` empfängt, `simulate` prüft und plant Forwarding ohne Funk-TX, `repeater` erlaubt Live-TX nach expliziter Freigabe und RF-Startprüfung. [CLI](src/meshcore_repeater/cli.py), [Funkadapter](src/meshcore_repeater/radio.py), [RF-Konfiguration](docs/radio-configuration.md) |
| Forwarding | Flood, Direct und TRACE über Core mit zusätzlicher TX-Validierung. Instanzgebundene Hop-Limits und öffentliche Region-Scopes greifen vor der Forwardplanung. Flood-Schleifen werden durch Self-in-Path sowie begrenzte Reservierungen und einen Cache nach erfolgreichem TX unterdrückt. Optionale Direct-Multi-ACKs nutzen den vorhandenen TX-Pfad. [RoutingPolicy](docs/routing-policy.md), [Flood-Loop-Schutz](docs/flood-loop-prevention.md), [Multi-ACK](docs/sprint-3h.md) |
| Lokale Repeater-Dienste | Optional DISCOVER-Antworten, signierte Zero-Hop-Repeater-Adverts und öffentliche ANON_REQ-Auskunft. Login und Admin-Funktionen sind offen. [Discovery](docs/discovery.md), [ANON_REQ](docs/anonymous-requests.md) |
| MQTT-Observer | Standardmäßig aus. Publiziert empfangene Rohpakete vor Deduplication und Routing. OnAir und BSMesh können über getrennte Brokerkonfigurationen gleichzeitig laufen. BSMesh unterstützt JWT über TLS/WebSocket. Die Observer-Statusdaten enthalten konfigurierte RF-Metadaten. Für den OpenHop-TCP-Noise-Cache fehlen belastbare Altersdaten. [MQTT-Status und Broker](docs/sprint-3i.md), [Noise-Floor](docs/sprint-3g.md) |
| Virtueller Companion | Optionaler TCP-Basisanschluss mit eigener Identität, einem aktiven Client und funkfreiem Handshake. Unterstützt APP_START, DEVICE_QUERY und GET_DEVICE_TIME. Schlüsselexport, Nachrichtenversand und Funkkopplung sind gesperrt. [Umfang und Offline-Abnahme 3k-A](docs/sprint-3k-a.md) |
| Deployment | Ein Checkout und ein Image für `rodeland` und `ost`. Beide haben eigene Modems, Laufzeitdaten und schreibgeschützt eingebundene Instanzverzeichnisse unter `~/.config/meshcore-repeater`. Die Companion-Hostports sind standardmäßig an Loopback gebunden. Produktionsdiagnose umfasst einen Offline-Preflight und einen passiven Status. [Compose](compose.yaml), [Deployment](docs/deployment.md) |

Der Python-Code lädt typisierte Prozessvariablen mit der Priorität Environment
vor TOML vor Modell-Defaults. Compose übergibt die optionale Instanz-`.env`
über `env_file`. Strukturierte Regionen und Brokerlisten bleiben in TOML.
Bei einer Migration die vorhandenen Repeater- und Companion-Schlüssel eindeutig
zuordnen. Auch Brokerreihenfolge und vorhandene Regionstabellen sind
verhaltensrelevant. [Konfigurationsmodell](src/meshcore_repeater/config.py),
[Migrationsanleitung](docs/deployment.md#bestehende-instanzen-übernehmen)

## Aktuelle lokale Prüfung

- Beispielkonfiguration mit
  `.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config`
  erfolgreich im Modus `observe` geprüft. Es wurde keine Verbindung geöffnet.
- Vollständige lokale Regression mit `.venv/bin/python -m pytest -q` unter
  Python 3.13.5: **1049 bestanden in 53,97 s**. Enthalten sind RF-/Routing-,
  MQTT- und Companion-Tests mit lokalen Testpeers sowie die Prüfung des
  Compose-Modells mit temporären Instanzdateien und Docker Compose 5.8.1.
  Letztere benötigt keinen Docker-Daemon.
- Für die Umstellung des Deployments wurde das Compose-Image unter einem
  separaten Test-Tag gebaut. Im netzlosen Preflight liefen eine vollständige
  TOML und eine bestehende `.env`-Konfiguration mit Testidentitäten. Geprüft
  wurden außerdem die schreibgeschützten Instanzverzeichnisse, der mit der
  Benutzer-UID beschreibbare Statuspfad und der Container-Smoke-Test. Die
  Produktionsinstanzen, Modems und Broker blieben unberührt.

## Offene Prüfungen und Arbeiten

- **Produktionsbetrieb.** Ob beide Pi-Instanzen bereits auf die gemeinsame
  Compose-Struktur migriert sind und mit welchen Firmwareständen sie laufen,
  bleibt offen. Für die Abnahme sind die tatsächlichen Instanzzuordnungen,
  Wiederanlauf nach Modem-Reconnect und Verhalten unter Last zu prüfen. Das
  RF-SET/GET-Echo bestätigt die Firmwarewerte. Die Rücklesung aus dem Funkchip
  fehlt, daher bleibt `rf_state.verified` leer (`null`).
  [Deployment](docs/deployment.md), [Hardware-Checkliste](docs/hardware-test.md)
- **Funk- und Brokerabnahme.** Die Suite nutzt lokale Modem- und Broker-Peers.
  Sie belegt weder reales Funkverhalten noch aktuelle Annahme der Daten durch
  OnAir oder BSMesh. Die Ursache der historisch abweichenden Direct-/ACK-Anzeige
  in OnAir ist laut Untersuchung weiterhin ungeklärt.
  [MQTT-Prüfgrenzen](docs/sprint-3i.md), [Direct-/ACK-Untersuchung](docs/direct-ack-investigation.md)
- **RemoteTerm.** Das vollständige Post-Connect-/Skip-Sync-Setup und dessen
  praktische Abnahme sind offen. Für 3k-B sind außerdem Gesamtfristen für
  Frames und Drain, definiertes Verhalten bei Queue-Überlauf und Rate-Limits
  dokumentiert. [Offener Umfang 3k-B](docs/sprint-3k-a.md)
- **Betriebsfestigkeit und RF-Ausbau.** Last-/Dauerbetrieb, allgemeine
  Queue-, Alters- und Überlastregeln sowie Schutz gegen zwei Prozesse am selben
  Modem bleiben offen. Mehrere Radios in einem Prozess, gemeinsame Identität
  über mehrere Radios und RF-Bridging sind Entwurfsstand.
  [Scheduleranalyse](docs/tx-scheduler-analysis.md),
  [Multi-Repeater-Entwurf](docs/multi-repeater-architecture.md)

## Einordnung älterer Dokumentation

Die README-Überschrift „Sprint 2.2“ und die [Roadmap](docs/roadmap.md) bilden
den aktuellen Umfang nur teilweise ab. MQTT-Observing ist implementiert.
Zwei getrennte Repeater werden bereits durch Compose unterstützt. Die
Single-Radio-Grenze gilt jeweils pro Prozess. Der unvollständige
RemoteTerm-Anschluss und ein RF-Verbund über mehrere Modems bleiben offen.
