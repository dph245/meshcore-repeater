# Herkunft der Hash-Regressionsdaten

`observer_hash_receptions.json` enthält drei reale, in OnAir archivierte
MQTT-Empfänge vom 29.09.2026 (00:30:13–14 +02:00). Quelle: vorhandene lokale
`meshcore-onair/onair.sqlite3`, Tabelle `packets`, `observer_hash=E03C23FA46EBADC9`;
ausschließlich über SQLite `mode=ro` gelesen.

Die Fixture ist aus den gespeicherten Empfangsfeldern rekonstruiert, kein
bytegetreuer MQTT-Mitschnitt. `raw_hex` wurde zu `raw`, `observer_hash` zu `hash`
zurückbenannt; RSSI/SNR werden wie im Observer-Format als Strings dargestellt.
Raw-Pakete, Hash und Observer-Identitäten sind unverändert. Der ursprüngliche
MQTT-Quellzeitstempel ist im Archivdatensatz nicht erhalten; Tests setzen einen
festen Zeitstempel ein. Keine entschlüsselten Inhalte oder Zugangsdaten enthalten.

Zwei unterschiedliche Routingpfade und zwei Observer liefern denselben
16-stelligen Hash. Die Regressionstests benötigen keinen Zugriff auf das Archiv.
