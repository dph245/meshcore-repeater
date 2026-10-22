# Sprint 3e: Flood-Loops und Dedup-Härtung

Stand 2026-10-22. Implementierung nur im Anwendungsprojekt; Core, Modem, Firmware,
Scheduler-Timing und `config.local.toml` bleiben unverändert. Keine Hardwarekontakte
oder RF-TX. Jeder logische Dispatcher besitzt einen eigenen `FloodGuard`.

## Ursache und Belege

Geprüftes `openhop_core` 1.1.3, Commit
`e07722ea96093752ac8b3c6772d653f8b68224bf`:

- [PacketFilter](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_filter.py):
  `window_seconds=30`; Duplikat nur solange `time.time()-timestamp < 30`.
  Treffer verlängern den Eintrag nicht. Cleanup entfernt alte Einträge separat;
  die Prüfung verwirft abgelaufene Einträge bereits ohne Cleanup.
- [Dispatcher](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py):
  `_process_received_packet` prüft Seen und trackt angenommene RX. Der Key ist
  `calculate_packet_hash().hex()[:16]`, also acht Hashbytes. Der gesamte Core-Hash
  (32 Byte) wird in der Anwendung als `meshcore_id` protokolliert.
- [PacketHashingUtils](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_utils.py):
  Hash über Pakettyp + Payload. Flood-Pfad und Transportcodes sind nicht Teil dieses
  Hashes. TRACE bezieht zusätzlich die Pfadlänge ein. Unterschiedliche Raw-SHA256
  bei gleicher Flood-Paketkennung sind deshalb erwartbar.
- `_transmit_locked` trackt den Hash unmittelbar **vor dem Backend-TX-Aufruf** neu,
  nicht bei Modembestätigung. Ein fehlgeschlagener Sendeversuch wird ebenfalls seen.
  TX-Bestätigung beendet/verlängert den bisherigen Seen-Eintrag nicht separat.
- `_build_flood_forward` prüft Hop-/Bytekapazität und hängt
  `local_identity.get_public_key()[:hash_size]` an. Keine Self-in-Path-Prüfung.
- RX baut den Forward, wartet auf `_dispatch`, erstellt dann mit `create_task`
  den Jitter-/TX-Task. Bereits geplante Pakete werden später nicht erneut auf Seen
  geprüft. Dauert Warten länger als 30 s, kann ein erneuter RX einen zweiten Task
  erzeugen, selbst während der erste noch auf Jitter, Budget oder TX-Lock wartet.

Damit ist die Ursache der beschriebenen Sequenzen durch den Code erklärbar:
Rückläufer nach 35 bzw. ungefähr 43 Sekunden treffen auf einen abgelaufenen Seen-Key;
ihr eigener Hop wird nicht geprüft und ein zweites Mal angehängt. Frühere Rückläufer
werden korrekt als Duplikate erkannt. Bereits vorhandene Projekttests reproduzierten
sowohl erneuten TX nach Ablauf als auch zwei aktive Tasks und wurden zu Fix-Regressionen.

**Beleggrenze:** Im beim Sprintbeginn vorhandenen `repeater.log` liegen JSON-Zeitstempel
zwischen 18:53:32 und 19:27:28 UTC (20:53–21:27 MESZ). Die vom Nutzer beschriebenen
Fälle 19:37:37→19:38:12 und 19:40:19→19:41:02 MESZ mit Präfixen `e0c2c13a` und
`aa464625` sind dort nicht enthalten. Es liegen keine vollständigen Originalframes
für ein bytegenaues Replay vor. Die beiden Tests rekonstruieren Zeitabstand, Hopzahl
8/9 und öffentlichen eigenen Pfadprefix `9eae67` mit synthetischen Payloads; sie
behaupten weder dieselben vollständigen Paket-IDs noch archivierte Funkmitschnitte.

## Vergleich mit MeshCore-Firmware

Referenzcommit `81dbae592ffad40b4212bc0b37e82b38da08f4bc`:
[SimpleMeshTables.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/SimpleMeshTables.h)
verwendet einen Ring mit 160 achtbytegroßen Paketkennungen, ohne zeitbasierten Ablauf.
Neue Einträge verdrängen alte. Das ist keine Garantie für lange Umlaufzeiten unter
Last, entspricht aber nicht dem Python-30-Sekunden-TTL.

[MyMesh::isLooped / allowPacketForward](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp)
zählt ausgerichtete Treffer der eigenen Identität. Firmware `minimal` erlaubt bei
1-/2-/3-Byte-Hashes bis vor den Schwellen 4/2/1, `moderate` 2/1/1, `strict` 1/1/1.
Die angeforderte Anwendungssperre entspricht **strict**: bereits ein Treffer genügt.
Das reduziert Schleifen auch nach Cacheverlust, kann aber bei kurzen Hashes fremde
Identitäten mit gleichem Prefix treffen. Einbyte-Hashes haben entsprechend höhere
Kollisionswahrscheinlichkeit. Das ist eine Protokollgrenze, kein Vollschlüsselbeweis.

## Implementierte Schutzschichten

1. **Self-in-Path:** gültige Flood-Routen 0/1 prüfen die eigene logische Identität
   bereits vor Seen-Dedup. `PathUtils` validiert die kodierte Pfadlänge, 1/2/3-Byte-
   Breite und die tatsächliche Bytezahl. Nur vollständige Einträge an Hopgrenzen
   werden mit dem passenden Public-Key-Prefix verglichen. Keine Hex-Substring-Suche.
   Im Forwardbuilder erfolgt dieselbe Prüfung nochmals als eigenständiges Gate.
   Bei Treffer `policy_blocked/self_in_path`, ohne Forwardbau, Jitter oder TX.
2. **Pending-Reservierung:** vollständiger Core-Hash + Verbindungsgeneration als Key.
   Reservierung synchron im Builder vor dem ersten folgenden Await, nicht erst beim
   Start des TX-Tasks. Doppelte RX erzeugen `duplicate/flood_forward_pending`.
   Reservierung bleibt durch Jitter, Queue, Airtime-Warten und laufenden TX erhalten.
   Handler-Verbrauch, Dispatchfehler, TX-Fehler, Erfolg und Abbruch geben sie frei;
   Shutdown räumt auch noch nicht angelaufene Reservierungen auf. Besitzerprüfung
   verhindert, dass eine andere RX-Beobachtung eine fremde Reservierung löscht.
3. **Erfolgreiche Flood-TX:** zusätzlicher monotoner TTL-Cache, **180 s ab erfolgreichem
   Backend-Abschluss**, maximal **4096** vollständige Core-Hashes. Simulation zählt
   nach abgeschlossener simulierter Airtime ebenso. Treffer werden nicht aufgefrischt,
   damit RX-Duplikate die Sperre nicht unbegrenzt verlängern. Grund:
   `duplicate/flood_recent_tx`. Fehlgeschlagene oder nur geplante TX werden hier
   nicht eingetragen. Der Cache bleibt bei TCP-Reconnect erhalten, Neustart leert ihn.

180 s ist eine explizite konservative Anwendungspolicy, kein erfundenes MeshCore-
Protokolllimit: sie deckt die beobachteten Umläufe und die getesteten 120 s mit Reserve
ab. Neue Payloads erhalten neue Paketkennungen und bleiben zulässig. Byteidentische
Nachrichten ohne neuen Timestamp können nicht von Wiederholungen unterschieden werden;
sie werden innerhalb des Fensters unterdrückt. Nach 180 s kann ein unveränderter Frame
mit fremdem Pfad wieder angenommen werden, sofern die übrigen Regeln es erlauben.
Ein Frame mit eigenem Hop bleibt dagegen **auch nach 180 s, nach Eviction oder Neustart**
gesperrt. Die zwei beschriebenen Loopfälle hängen somit nicht vom Zusatz-TTL ab.

Pending ist auf **1024** Einträge pro Instanz begrenzt. Bei voller Tabelle wird ein
neuer Flood mit `policy_blocked/flood_pending_capacity` abgewiesen, statt eine aktive
Reservierung zu verdrängen. Kein neuer Task. Confirmed verdrängt bei Kapazität den
ältesten Eintrag; Self-in-Path bleibt wirksam. Diese Grenzen betreffen die neuen
Schutzstrukturen; bestehende RX-/Logqueues und Core-Seen-Verwaltung werden nicht
in eine allgemeine Überlastarchitektur umgebaut.

Ein durch den Zusatzcache abgewiesener RX kann zuvor im Core erneut als Seen markiert
worden sein; dessen verbleibende 30 s gelten zusätzlich zum Confirmed-Fenster.

Core-Seen bleibt für alle Pakete 30 s; Direct/TRACE erhalten kein neues TTL und keine
Self-in-Path-Sperre. Regionen und Hop-Policy werden weiterhin vor Reservierung und
Confirmed-Prüfung angewandt. Die Loop-Sperre ist ein unabhängiges Sicherheitsgate,
auch bei Policy disabled/observe aktiv. Lokale DISCOVER/ANON-Antworten und Direct-
Adverts benutzen keine Flood-Reservierung. Keine neue globale Identitätsliste:
zukünftige logische Instanzen prüfen jeweils nur ihre eigene Identität.

## Logging

Alle RX bleiben sichtbar. `routing_decision` ergänzt für prüfbare Floods:

- `loop_checked`, `loop_hash_size`, `loop_self_hash` (öffentlicher Prefix);
- `loop_match_hops` (nullbasierte Hoppositionen), `loop_match_count`, `repeater_id`;
- bei Dedup-Guard-Prüfung: `flood_pending_count`, `flood_confirmed_count`,
  `flood_confirmed_ttl_seconds`;
- Gründe `self_in_path`, `invalid_flood_path`, `flood_forward_pending`,
  `flood_recent_tx`, `flood_pending_capacity`.

Strukturell unlesbare Wirepfade behalten die vorhandene Invalid-Packet-Diagnose;
der Loop-Guard erfindet dafür keinen Treffer. Raw-SHA256, vollständige Core-ID,
Core-`dedup_key`, RX-Pfad und Radio-ID bleiben erhalten. Kein privates Schlüsselmaterial.

## Regressionen und Ergebnis

`tests/test_flood_guard.py` deckt die beschriebenen zwei synthetischen Loopsequenzen,
35/45/60/120 s, alle drei Hashbreiten und erste/mittlere/letzte Position ab. Für die
Incident-Tests wird nach dem ersten erfolgreichen TX der Zusatzcache ausdrücklich
gelöscht und der Core-Cache nachweislich abgelaufen: **kein zweiter TX**.

Außerdem: unaligned Teilstrings, ungültige Pfade, wechselnde Rücklaufpfade bei gleicher
ID, unabhängige Identitäten, bestätigte TTL ohne Refresh, neue Payloads, Speichergrenzen,
Pending vor Coroutine-Start und während `_dispatch`, TX-Lock-Warten über Seen-Ablauf,
Handler-Verbrauch, Fehler und Shutdown. Bestehende Kapazitätstests verwenden nun fremde
Flood-Hops; ihre Direct-Fälle behalten eigene Hops. Zufällige Fixture-Schlüssel werden
so gewählt, dass feste als fremd gedachte Einbyte-Pfade nicht zufällig Self-Loops sind.

Abschluss: **683 Projekttests bestanden** (30,66 s), darunter **54 neue Flood-Guard-
Tests**. Die komplette unveränderte **Core-Suite: 1.827 Tests bestanden** (73,58 s).
Bestehende Flood-/Direct-/TRACE-, Regions-, DISCOVER- und ANON_REQ-Tests sind enthalten.
Die Beispielkonfiguration besteht den Offlinecheck; `git diff --check` ohne Befund.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -o addopts= -q .research/openhop_core/tests
.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config
```

Das Akzeptanzkriterium ist für die rekonstruierbaren Sequenzen erfüllt: Nach dem
ersten TX erzeugen die Rückläufer mit eigenem Hop trotz abgelaufenem Core-Seen und
gelöschtem Zusatzcache keinen zweiten TX. Ein bytegenaues Originalframe-Replay bleibt
mangels vorliegender vollständiger Originalframes ausdrücklich unbelegt.
