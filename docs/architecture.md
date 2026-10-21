# Architektur

## Datenfluss in Sprint 1

```text
TOML + Token-Umgebung → CLI / asyncio-Lifecycle
                           │ 1 RxOnlyRadio pro konfiguriertem Endpunkt
OpenHop TCP-Modem → upstream TCP-Framing/CRC/Reconnect (RX-Thread)
                 → Adapter: unveränderlicher Reception-Snapshot
                 → call_soon_threadsafe → upstream Packet.read_from / Hash
                 → eine Ausgabe pro Empfang (human oder JSON Lines)

Jeder Host→Modem-Befehl → Frame-Allowlist → upstream _sock_write → Socket
```

`config.py` validiert Tabellen, Wertebereiche, IDs und doppelte TCP-Endpunkte.
`radio.py` erbt den TCP-Treiber und ergänzt ausschließlich Sicherheits-,
Metadaten- und Lifecycle-Verhalten. `observer.py` benutzt den originalen
MeshCore-Parser. `cli.py` verwaltet Signale, Threadstarts, Heartbeats und Cleanup.
Die Applikation besitzt die Radios; im Fehlerfall werden auch bereits gestartete
Radios geschlossen. Abbruch während `begin()` wartet auf dessen Ende, damit
kein später gestarteter Thread das Cleanup überlebt.

Der Modemrahmen liefert RSSI, SNR×10 und Signal-RSSI als drei little-endian int16.
Der Adapter übernimmt diese kleine Envelope-Auswertung, um unveränderliche
Paketdaten und Metadaten zusammen an asyncio zu übergeben. Er ersetzt weder
TCP-Framing/CRC noch den MeshCore-Protokollstack. Signal-RSSI bleibt im Treiber;
das Ausgabeschema verwendet den regulären RSSI. Die UTC-Zeit ist der Zeitpunkt
der Verarbeitung des Modemrahmens am Host, kein Hardware-Zeitstempel.

Es gibt keine RX-Deduplizierung im Beobachter: identische Pakete von zwei
Funkköpfen müssen zwei Datensätze ergeben. `Packet.calculate_packet_hash()`
erlaubt ihre spätere Zuordnung, ohne einen zweiten Hashalgorithmus einzuführen.
Kein MeshNode, kein Dispatcher und keine private Identität sind dafür nötig.

## Sperre und Wiederverwendung

Beim Originaltreiber laufen alle Socket-Schreibzugriffe über `_sock_write()`.
Die Unterklasse prüft exakt einen mit upstream `build_frame()` rekonstruierbaren
Rahmen sowie Befehl und Payload. Die Prüfung ist unabhängig von `_initialized`.
Auch unbekannte künftige Befehle sind standardmäßig gesperrt.

`_apply_config_sync()` ist der gemeinsame Hook für Start/Reconnect. Statt
Funkparameter zu schreiben, sendet er RX_START und wartet auf RX_STARTED.
Heartbeats laufen erst nach diesem Handshake, damit sie nicht mit dessen
synchronem Leser konkurrieren. Cleanup setzt zuerst das Stop-Event, beendet den
Socket und wartet auf den Worker. Weitere Schreibzugriffe werden nach Stop
abgewiesen. Die Bindung an private Treiber-Hooks erfordert den Commit-Pin und
Regressionstests bei jedem Bibliotheksupdate.

## Zielstruktur für Sprint 2

```text
Radio A ─┐
         ├→ RFFabric / FabricRadio → EIN Dispatcher → Weiterleitungslogik
Radio B ─┘      │                     │
                │                     └→ EINE LocalIdentity + EIN PacketFilter
                └→ rohe Beobachtungen vor Deduplizierung

Dispatcher.send_packet(radio_id=...) → Fabric-TX-Auswahl → ausgewähltes Radio
```

Die Identität gehört dem Linux-Host. Zwei MeshNodes mit gleichem Schlüssel hätten
getrennte Seen-Caches und könnten doppelt weiterleiten. Ein gemeinsamer Dispatcher
vermeidet dies innerhalb seines Deduplizierungsfensters und unter Beachtung der
MeshCore-Ausnahmen für geroutete Direct-/TRACE-Pakete. Kein automatischer TX-Fanout.
Ein eigener Repeater-Modus wird später explizit aufgebaut; die RX-only-Klasse
behält ihre unveränderliche Sperre.

## Betriebsgrenzen

Der TCP-Treiber verwendet IPv4 und blockierende DNS-Auflösung. Reconnect enthält
Empfangslücken; der originale AUTH/PING-Handshake kann bereits eintreffende RX-
Rahmen ignorieren. Es gibt keine Replay- oder Exactly-once-Zusage über TCP-Abbrüche.
Der asyncio-Ausgabepfad ist für LoRa-Raten gedacht; langsame stdout-Senken haben
noch keine begrenzte Warteschlange/Überlastmetrik. Für Dauerbetrieb sind diese
Messungen und ein Raspberry-Pi-/Heltec-Labortest noch nötig.
