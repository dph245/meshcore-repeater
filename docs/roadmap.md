# Roadmap

1. **RX-only (Sprint 1):** Parser, Metadaten pro Empfang, strikte TX-Sperre,
   TOML, TCP-Reconnect und Simulator sind implementiert. Vor Freigabe für
   Dauerbetrieb: Labormodem mit bestehender Konfiguration, Firmwareversion und
   Empfangs-/Reconnect-Verhalten auf Raspberry Pi prüfen.
2. **MeshCore-Repeaterfunktion (Sprint 2):** Eine persistierte LocalIdentity auf
   dem Host (atomisches Schreiben, Dateirechte 0600, Importformat explizit), ein
   Dispatcher/PacketFilter. Vorhandene Flood-/Direct-/TRACE-Weiterleitung und
   Handler wiederverwenden. `client_repeat` ist ein vorhandener Ausgangspunkt,
   aber kein pauschaler Ersatz für Repeater-Routingpolitik. Eigenen Betriebsmodus
   und klare TX-Freigabe entwerfen. Zuerst Simulatorprüfungen für Pfadänderungen,
   TTL/Seen-Fenster, ACKs, Schleifen, konsumierte Pakete und Airtime-Budget.
3. **Dual-Radio / RF Fabric (Sprint 2):** Beide Modems hinter einer Fabric und
   einem Dispatcher. Zwei Rohbeobachtungen, genau eine Verarbeitung für normale
   Duplikate; Direct-/TRACE-Ausnahmen separat prüfen. Standard-TX-Endpunkt und
   explizite Radio-Auswahl; Ausfall eines Endpunkts darf den anderen nicht stoppen.
   Metadaten-Snapshot des Adapters an Fabric-Callback `(data, rssi, snr)` anbinden.
4. **Sticky und weitere TX-Policies:** Empfangsquelle/Route → TX-Endpunkt mit
   begrenztem Cache, Ablaufzeit und definierter Failover-Regel. Fabric-Selector
   nutzen; er erhält derzeit nur Bytes, daher Policy-Kontext separat halten.
   Keine implizite Mehrfachsendung. Später Prioritäten und Qualitätsbewertung.
5. **MQTT / OnAir:** Beobachtungen von logischen Mesh-Ereignissen trennen;
   stabiles Schema, begrenzte Queue, Backpressure und Reconnect. Zunächst
   isolierter Testbroker, keine Änderungen an vorhandenen Diensten.
6. **WebTerminal und Remote-Management:** Vorhandene Companion-/Frame-Server-APIs
   auf Eignung prüfen; Authentifizierung und lesende Diagnose zuerst. Änderungen
   an Funkparametern/Identität/TX brauchen explizite Betriebsregeln. Kein neues
   Frontend oder Datenbanksystem ohne konkreten Bedarf.

Für Sprint 2 zuerst Identität und zentralen Dispatcher mit zwei simulierten
Radios integrieren. RX-only bleibt ein eigenständiger, getesteter Modus.
Echte Funkübertragungen sind kein Bestandteil von Sprint 1.
