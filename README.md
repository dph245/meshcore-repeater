# meshcore-repeater – Sprint 1

Lokal testbarer RX-only-Beobachter für OpenHop-TCP-Modems unter Linux/Raspberry Pi.
Python ≥ 3.11, asyncio, TOML und die unveränderte externe Bibliothek `openhop_core`.
Der MeshCore-Paketparser und die Hashberechnung stammen vollständig aus der Bibliothek.

## Installation und Tests

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[test]'
python -m pytest -q
meshcore-repeater --config config.example.toml --check-config
```

Die Installation benötigt Git und Internet. `pyproject.toml` fixiert openhop_core
1.1.3 auf Commit `e07722ea96093752ac8b3c6772d653f8b68224bf`.
Tests benutzen ausschließlich simulierte Modems auf `127.0.0.1` mit dynamischen
Ports. Es werden keine Geräte gesucht oder angesprochen. Eine Test-Sandbox muss
Loopback-Sockets erlauben. Geprüfte Umgebung: Linux, Python 3.13.5.

## Beobachten

```sh
cp config.example.toml config.local.toml
# In config.local.toml Host und Port des eigenen Labormodems eintragen.
meshcore-repeater --config config.local.toml
```

Das Modem muss bereits mit passenden MeshCore-Funkparametern eingerichtet sein.
Dieses Programm übernimmt dessen vorhandene Einstellungen und sendet kein
`SET_CONFIG`. Es aktiviert nur den Empfang (`RX_START`). Die vom Basistreiber
beim Konstruktor geloggten Frequenz-/Leistungswerte sind dessen Defaults,
keine ausgelesenen oder angewandten Modemeinstellungen.

Optional `format = "jsonl"` wählen. Beobachtungen gehen nach stdout,
Betriebs-/Reconnect-Meldungen nach stderr. Jede Beobachtung enthält UTC-Zeit
am Host, Radio-ID, RSSI in dBm, SNR in dB, Länge in Bytes, numerischen Pakettyp,
Routingmodus und den Bibliotheks-Pakethash. Routing: 0 Transport-Flood,
1 Flood, 2 Direct, 3 Transport-Direct. `valid` bezeichnet erfolgreiches
strukturelles Parsen, keine Signaturprüfung oder Entschlüsselung.
Ungültige Mesh-Pakete werden mit Fehlergrund ausgegeben; defekte Modemrahmen
werden vom Treiber verworfen. Duplikate bleiben als einzelne Beobachtungen erhalten.

Für Authentifizierung `token_env = "OPENHOP_MODEM_TOKEN"` setzen und die Variable
außerhalb des Repositorys bereitstellen. Eine ausdrücklich konfigurierte, fehlende
oder leere Variable führt vor dem Verbindungsaufbau zum Fehler. Keine Schlüssel
werden benötigt oder erzeugt. Weitere `[[radios]]`-Tabellen erlauben getrennte
RX-Beobachtung mehrerer Modems; IDs und Endpunkte müssen eindeutig sein.

`connect_timeout` und `heartbeat_interval` sind Sekunden (0.05–300).
Reconnect erfolgt nach 1, 2, 5, 10 und 30 Sekunden, danach alle 30 Sekunden.
Ein Ping prüft auch TCP-Verbindungen ohne RF-Verkehr; nach drei Sekunden ohne
Antwort wird die Verbindung für Reconnect geschlossen. SIGINT/Ctrl-C und SIGTERM
beenden den Beobachter, schließen Sockets und warten auf die RX-Threads.
Ein laufender Initialisierungsversuch wird vor Cleanup abgeschlossen; DNS-Auflösung
unterliegt den Resolver-Zeitgrenzen des Betriebssystems.

## RX-only-Zusage und Grenzen

`RxOnlyRadio.send()` lehnt TX ab. Zusätzlich prüft `_sock_write()` jeden
vollständigen ausgehenden Rahmen: Erlaubt sind ausschließlich AUTH mit dem
konfigurierten Token, PING und RX_START ohne Payload. Alle anderen Befehle,
fehlerhaften Rahmen und angehängten Zweitrahmen werden abgewiesen. Diese Sperre
wirkt auch bei Initialisierung, Wiederverbindung und direktem `_send_command()`.
Es gibt keinen Konfigurationsschalter zum Aktivieren von TX.

Die Zusage gilt für diesen Prozess mit der fixierten Bibliothek und dem geprüften
Modemprotokoll. Sie kann weder andere Clients noch eigenständige/veränderte
Modemfirmware am Senden hindern. Ein Hardwaretest wurde nicht durchgeführt.
Der Beobachter enthält absichtlich keine MeshNode-Handler mit automatischen Antworten.
Er ist noch kein sendender Repeater.

[Architektur](docs/architecture.md) · [API-Analyse und offene Punkte](docs/openhop-core-analysis.md)
· [Roadmap](docs/roadmap.md)
