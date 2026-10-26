# Sprint 3k-A – funkfreier Companion-Basisanschluss

Stand: 26.10.2026. Fortsetzung des vorhandenen Arbeitsbaums auf Basis von
`16cde62`; die abgeschlossene [3j-Analyse](virtual-companion-feasibility.md)
wurde übernommen, nicht erneut durchgeführt.

## Umfang und Abgrenzung

Im übernommenen Arbeitsbaum waren Konfiguration, CLI-Einhängung, Companion-Modul
und erste Tests bereits vorhanden. Eine schriftliche A/B-Aufteilung fehlte.
Für diese Fortsetzung wurde nach Rückfrage und überlassener Detailentscheidung
der vorhandene Implementierungsumfang als Grenze für 3k-A verwendet:

- Optionaler TCP-Endpunkt, standardmäßig deaktiviert und an Loopback gebunden.
- Eigene, vorab angelegte persistente Identität; gleicher Public Key wie beim
  Repeater wird auch bei unterschiedlichen Dateipfaden abgelehnt.
- Vorhandene Core-Bridge und Core-Framing/Encoder; genau ein aktiver Client,
  zusätzliche Clients werden abgewiesen, Reconnect bleibt möglich.
- APP_START → SELF_INFO, DEVICE_QUERY → DEVICE_INFO,
  GET_DEVICE_TIME → CURR_TIME, EXPORT_PRIVATE_KEY → DISABLED.
- Alle übrigen Opcodes → ERR/UNSUPPORTED_CMD; leere Frames und zu kurze
  Handshake-Kommandos → ERR/ILLEGAL_ARG. Keine erfolgreiche Sendebestätigung
  für abgewiesene Befehle.
- Stets ablehnender TX-Injector, keinerlei RX-Anmeldung und keine Verbindung
  zum Repeater-Scheduler oder zum Funkmodem aus dem Companion.
- Isolierter Start/Stop: Identitäts-/Bindfehler deaktivieren den Companion;
  dessen Cleanup-Fehler verhindern nicht die weitere Repeater-Bereinigung.

**3k-A erfüllt noch nicht die Gesamtabnahme aus 3j für Sprint 3k.**
Insbesondere wird kein erfolgreiches RemoteTerm-Post-Connect-Setup behauptet.
SET_DEVICE_TIME, SET_FLOOD_SCOPE, SYNC_NEXT_MESSAGE, Batterie/Storage und Stats
bleiben gesperrt. Vollständiges isoliertes RemoteTerm-Skip-Sync-Setup und dessen
Abnahme sowie Transport-Härtung (komplette Frame-/Drain-Fristen,
Overflow-Abbruch und Rate-Limits) bleiben für 3k-B offen. Die Core-Queue ist
bereits begrenzt, verwirft bei Überlauf aber Antworten. Unvollständige Frames
haben noch keine Gesamtfrist. Dieser Stand ist daher ein lokaler Testbaustein.
Kontakte, Channels, Nachrichten, ACK-/TRACE-Zustellung und RF-Integration bleiben
außerhalb von 3k-A. Keine Deployment-, Compose- oder Firewall-Änderungen.

## Konfiguration und Identität

```toml
[companion]
enabled = false
name = "Virtual Companion"
identity_path = "identity/companion.key"
bind_host = "127.0.0.1"
tcp_port = 5000
```

Die Sektion ist optional. Name: 1–31 UTF-8-Bytes ohne Steuerzeichen;
Port: 1–65535. Für SELF_INFO ist eine explizite gültige `[radio]`-Sektion
nötig. Frequenz, Bandbreite, SF, CR und TX-Power beschreiben ausschließlich die
Konfiguration, keinen Hardware-Readback. Maximale TX-Power ist die Grenze
22 dBm des unterstützten Heltec-V3/SX1262-Profils, kein Messwert. Gerätebezeichnung:
`Virtual Companion (connection-only)`, Version `13.0 / 3k-A`, Protokollversion 13.
Der Core-Zeit-Heartbeat bleibt erhalten; er erzeugt keinerlei RF-Aktivität.

Der Dienst lädt ausschließlich vorhandene Schlüssel über `load_identity`.
Er erzeugt und ersetzt keine Schlüssel. Das bestehende Offline-Kommando
`meshcore-repeater --config <separate-identity-config.toml> --init-identity`
kann einen neuen Schlüssel erstellen; dafür in einer separaten Konfigurationsdatei
**den obersten `identity_path`** auf den gewünschten Companion-Pfad setzen.
`--init-identity` verwendet nicht `[companion].identity_path`. Vorhandene
Repeater-Konfigurationen/-Schlüssel nicht überschreiben. Verzeichnis 0700,
Datei 0600; Symlinks und unsichere Rechte werden über die bestehende Funktion
abgelehnt. Auch im Observe-Modus muss die Repeater-Identität zum Vergleich
lesbar sein. Identitäts- und Socketfehler werden ohne beliebigen Exceptiontext
oder Schlüsselmaterial protokolliert.

Die unveränderte Repeater-CLI öffnet bei normalem Start weiterhin ihre
konfigurierten Modemverbindungen, auch in `simulate`. Für eine **vollständig
hardwarefreie** Prüfung deshalb die unten genannten Tests verwenden; sie starten
den Companion separat oder injizieren Fake-Modems. Kein normaler CLI-Start mit
produktiver Konfiguration war Teil dieser Abnahme.

## Fertiggestellte Restarbeiten

Die vorhandenen Tests deckten einen hängenden Stop unter Python 3.13 auf:
`Server.wait_closed()` wartet dort auch auf aktive Verbindungen. Der Dienst
schließt jetzt Listener und Client und beendet dessen Task, bevor Core auf das
Serverende wartet. Zusätzlich schließt der Client-Handler seinen Socket auch
dann, wenn ein sofort ungültiger Frame den Writer-Task vor dessen erstem Lauf
beendet. Ein Shutdown mit ungelesenen TCP-Bytes darf beim Testclient sowohl EOF
als auch TCP-Reset liefern.

Ergänzte Nachweise:

- Echter gepinnter `meshcore==2.3.7`-Client: APP_START, Geräteabfrage, definierte
  Advert-Ablehnung, Disconnect und erneuter Handshake.
- Zwei gleichzeitige Dienste mit getrennten Schlüsseln/Ports und unabhängigem
  Stop; Identitätsrechte und Nachladen der Repeater-Identität im Observe-Pfad.
- Cleanup-Ausnahme im Server verhindert nicht den Bridge-Stop.
- Vergleich über den echten CLI-RX-/Dispatcher-/Simulationspfad: Companion aus,
  verbunden, mit unvollständigem Frame, getrennt und mit ungültiger Länge.
  Identischer Forward-Hash, Paketlänge und Pfad; jeweils genau ein Forward,
  Duplikatunterdrückung erhalten, genau ein Fake-Modem, null Radio-Sends.

Bestehende Companion-Tests prüfen außerdem Golden Frames einschließlich
Clientparser, alle 252 nicht freigegebenen Opcodes mit maximalem Body,
TX-Sperre auch bei direktem Bridge-Aufruf, fragmentierte/zusammengefasste Frames,
Identitätserhalt, fehlende/defekte/gleiche Schlüssel, Bindfehler, Command-Fehler,
Ein-Client-Policy, Reconnect und Stop mit unvollständigem Body.

## Validierung

Keine Hardware, kein Funk, keine produktiven Broker und keine Installation
oder Änderung der Laufzeitabhängigkeiten. `meshcore==2.3.7` ist ausschließlich
in den Test-Extras ergänzt; der OpenHop-Core-Pin bleibt unverändert. Tests nutzen
temporäre Identitäten, Fake-Modems und lokale TCP-/MQTT-Testpeers. Die Socket-
Sandbox erforderte eine Ausführung der Loopback-Tests außerhalb dieser Sperre.

- `.venv/bin/python -m pytest tests/test_companion.py tests/test_companion_forwarding.py -q`:
  **34 passed in 2.54s**.
- Vollständige Offline-Regression: `.venv/bin/python -m pytest -q`:
  **1027 passed in 54.19s** (993 bestehende und 34 Companion-Tests).
- `.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config`:
  erfolgreich, keine Verbindung geöffnet.
- `git diff --check`: ohne Beanstandung.

Damit ist der oben abgegrenzte Umfang von 3k-A abgeschlossen. Die vorhandene
3j-Analysedatei wird unverändert mit versioniert; sie bleibt der Gesamtplan,
nicht der Nachweis einer bereits abgeschlossenen 3k-B-Abnahme.
