# DIRECT-/ACK-Untersuchung vom 23.10.2026

## Ergebnis

Die vermutete Terminal-Hop-/Off-by-one-Ursache ist im untersuchten Python-Pfad
**nicht reproduzierbar**. Ein an den eigenen Hash adressierter letzter DIRECT-Hop
wird entfernt und das dadurch entstehende Zero-Hop-Paket wird ausgesendet. Ein
bereits mit null Hops empfangenes DIRECT wird korrekt nicht wiederholt.

**Bestätigter Fehler:** Die anwendungseigene TX-Validierung blockierte sämtliche
DIRECT-ACKs mit mehr als vier Payload-Bytes. Sechs Bytes sind für normale MeshCore-
DM-ACKs vorgesehen. Die Sperre wurde entfernt; Mindestgröße und alle Struktur- und
Maximalgrößenprüfungen bleiben bestehen. Zusätzlich wird beim Weiterleiten eines
TRANSPORT_DIRECT-ACKs entsprechend der Referenz ein normales DIRECT-ACK erzeugt.

Die Erklärung für die abweichende OnAir-Anzeige bleibt offen. Es gibt keinen Beleg,
dass die Python-Verarbeitung vor ihrem RX-Log einen Hop entfernt hat. Historische
Funksendungen sind mit einem aktuellen Quellcode-Test nicht vollständig rekonstruierbar.

## Tatsächlich verfügbare Empfangsdaten

Eine Datei `repeater(6).log` war im Projekt/Attachment-Verzeichnis nicht vorhanden.
Die vorhandene, nicht getrackte `repeater.log` enthält jedoch exakt die vier genannten
Ereignisse. Dort wurde für jede der vier Paket-IDs genau ein RX gefunden; für die DMs
keine TX-Ereignisse, für die ACKs jeweils `tx_blocked` und die entsprechende Entscheidung.
Alle folgenden Uhrzeiten sind MESZ (UTC+2):

| Zeit | Logzeile | MeshCore-ID (Präfix) | Länge | RX-Pfad | Payload |
|---|---:|---|---:|---|---:|
| 08:48:36,797599 | 11487 | `257c984c9be56cc4` | 22 | `0x80`, 3-Byte-Modus, 0 Hops | 20 |
| 08:48:38,346271 | 11492 | `1ab177d524901632` | 11 | `0x81`, `9eae67`, 1 Hop | 6 |
| 08:49:11,076424 | 11527 | `d52fec338b796bdc` | 22 | `0x80`, 3-Byte-Modus, 0 Hops | 20 |
| 08:49:11,833194 | 11532 | `2facc7d8dddbd1d8` | 11 | `0x81`, `9eae67`, 1 Hop | 6 |

Aus den dekodierten Feldern ableitbare Wire-Präfixe (keine vollständigen Captures):

```text
DM 1:  0a 80                [20 unbekannte Payload-Bytes]
DM 2:  0a 80                [20 unbekannte Payload-Bytes]
ACK 1: 0e 81 9e ae 67       [ 6 unbekannte Payload-Bytes]
ACK 2: 0e 81 9e ae 67       [ 6 unbekannte Payload-Bytes]
```

Die Logdatei enthält **keine vollständigen Rohbytes/Payload-Hexwerte**. SHA-256-Werte
lassen sich nicht zurückrechnen. Deshalb werden weder vermeintlich echte DM-Inhalte
noch ACK-CRC/Erweiterungswerte erfunden. Die zugehörigen `raw_sha256` sind:

```text
DM 1:  63083779a8c03fe483a55ad02d5af50ec5f2447b66c6a53b64e2216e3d2a46e1
DM 2:  5eb3c5eedf47b29aeb713818dcd816f2fa63374e358db4a536b24d447b81d5ce
ACK 1: 1a62d67c1e6f29d0ee4be4a2897fba75323b555b774364189374de6a3aa8ac65
ACK 2: d5e4d737c0df8ae6f9bc8c4d23d953f878da33eab6616d10ea25fa643d0a388c
```

Die zeitliche Nähe alleine beweist auch nicht, dass diese ACKs genau diese DMs
bestätigen: Die dafür nötigen ACK-Payloads und Nachrichten-Hash-Eingaben fehlen.

## Empfangsweg und Besitz der Buffer

Untersuchte Ausgangsversion des Projekts: `c0c7d55` (`containerized`).
Gepinntes OpenHop Core: `e07722ea96093752ac8b3c6772d653f8b68224bf`.

1. Die lokal vorhandene Modem-Referenz
   `9409c3b5f714ea8d74cf93b88cef27bdec0eb83c`, `firmware/src/main.cpp`, kopiert
   `rxBuf` unverändert hinter sechs Bytes RSSI/SNR/Signal-RSSI und sendet
   `CMD_RX_PACKET`. Dort findet keine Mesh-Routenverarbeitung statt. Ob exakt
   dieses Binary beim Versuch lief, ist damit nicht bewiesen.
2. `TCPLoRaRadio._read_frame_sync` liest TCP-Frame-Länge und CRC, validiert CRC16
   und liefert das Frame-Payload. Keine Mesh-Pfadmutation.
3. `RxOnlyRadio._dispatch_frame` (auch von RepeaterRadio verwendet) entfernt nur
   den sechs Byte langen Empfangsmetadaten-Header. `bytes(payload[6:])` erzeugt
   einen unveränderlichen Snapshot im `Reception`-Objekt. Callback per Eventloop.
4. Der Callback in `cli.run` ruft zuerst `observer.record(rx)` auf und schreibt
   das RX-Log. Erst danach wird `Backend.receive` aufgerufen. `record` erzeugt
   einen eigenen `Packet`; `read_from` kopiert Pfad und Payload in neue Bytearrays.
5. Backend setzt `rx_id`, Generation und RoutingTrace; der Core-RX-Callback plant
   `_process_received_packet`. Der Core parst wiederum in ein neues Packet,
   prüft Seen/Dedup und baut den Forward **vor** der lokalen Handler-Verarbeitung.
6. `_build_direct_forward` prüft den nächsten Hash auf dem empfangenen Pfad,
   kopiert das Packet samt unabhängigen Pfad-/Payload-Buffern, entfernt genau
   einen Hop in der Kopie und gibt sie auch bei jetzt null Hops zurück.
7. Die Kopie durchläuft Validierung, Jitter, Queue, Budget, TX-Lock, `send_packet`,
   Backend und im Live-Modus zusätzlich die Radio-TX-Prüfungen. Die Regressionen
   verwenden den echten Core mit Simulations-Backend; es erfolgt keine Funksendung.

Insbesondere entsteht `core_direct_path_exhausted` nur, wenn der Builder keinen
Forward geliefert hat und der **Eingangspfad** schon leer ist. Ein erfolgreich
gebauter Forward mit leerem Restpfad fällt nicht in diesen Zweig.

## Abgleich mit offizieller MeshCore-Implementierung

Referenz ist der konkrete Commit
[`81dbae592ffad40b4212bc0b37e82b38da08f4bc`](https://github.com/meshcore-dev/MeshCore/tree/81dbae592ffad40b4212bc0b37e82b38da08f4bc),
lokal gelesen und anhand der offiziellen Quelldatei gegengeprüft.

- [`Mesh::onRecvPacket`](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/Mesh.cpp#L78):
  bei DIRECT mit Hops und passendem eigenem Hash erst `removeSelfFromPath`,
  anschließend Retransmit. Keine erneute Bedingung „Restpfad muss nichtleer sein“.
- `Mesh::routeDirectRecvAcks` ruft `createAck(packet->payload, packet->payload_len)`
  auf. Diese Funktion kopiert die **gesamte** Payload, nicht nur den CRC. Ein
  TRANSPORT_DIRECT-Eingang wird dabei als gewöhnliches DIRECT neu aufgebaut;
  Transportcodes werden nicht in das neue ACK übernommen.
- [`BaseChatMesh::onPeerDataRecv`](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/BaseChatMesh.cpp#L244)
  erstellt für Plaintext-DMs sechs ACK-Bytes: vier Hash-Bytes, einen erweiterten
  Versuchswert und ein Zufallsbyte. Der Core-ACK-Handler korreliert anhand der ersten
  vier Bytes; der Packet-Hash berücksichtigt dagegen die vollständige Payload.

Daraus folgt: **Keine Kürzung von sechs auf vier Bytes** und kein Umdeuten eines
normalen ACKs als MULTIPART. Das Entfernen der Erweiterung würde unter anderem die
beabsichtigte Unterscheidbarkeit der ACK-Paket-Hashes zerstören. Die frühere Aussage
in `live-tx-readiness.md`, MeshCore baue hier immer einen Vier-Byte-ACK, war falsch.
Sie wurde korrigiert. 4..184 Bytes werden durch die geprüften Parser-/Forwarding-
Regeln akzeptiert; 5 bzw. 184 Bytes sind Grenz-/Transparenztests, keine Behauptung,
dass normale DM-Endgeräte solche ACKs standardmäßig erzeugen.

## Korrekturen und Dateien

- `src/meshcore_repeater/validation.py`: exakt-vier-Byte-Sperre entfernt;
  Mindestgröße vier Bytes und allgemeine Wire-Validierung bleiben wirksam.
- `src/meshcore_repeater/repeater.py`: kleiner ACK-spezifischer Adapter auf der
  vom Core gebauten Kopie: normales DIRECT-Headerformat, leere Transportcodes,
  unveränderte Payload und vom Core korrekt verkürzter Pfad.
- `tests/test_direct_regression.py`: neue Byte-/Pipeline-Regressionen.
- `tests/test_tx_validation.py`: bisherige Vier-Byte-Sondererwartung korrigiert.
- `docs/live-tx-readiness.md`: ACK-Referenzregel korrigiert und Untersuchung verlinkt.
- `docs/direct-ack-investigation.md`: dieser Bericht.

Kein allgemeiner Zero-Hop-Forwarding-Sonderfall, keine Änderungen am FLOOD-Router,
Loop-Schutz, Regionsfilter, ANON_REQ oder TX-Scheduling. Keine Änderung an der
lokalen Konfiguration, keine Hardwareverbindung, kein Deployment.

## Regressionen und Ergebnisse

84 neue Fälle mit synthetischen, ausdrücklich **nicht aus dem Log rekonstruierten**
Wire-Bytes:

- DIRECT-DM, Hashbreite 1/2/3, normales/Transport-DIRECT, letzter eigener Hop,
  mehrere Hops, bereits leerer Pfad und fremder nächster Hop.
- ACK mit 1/2/3-Byte-Hash, einem/zwei verbleibenden Hops, vier/fünf/sechs/184
  Payload-Bytes und beiden DIRECT-Routenvarianten. Der konkrete TestPeater-Präfix
  `9eae67` wird mit einer synthetischen öffentlichen Testidentität verwendet.
- Zero-Hop- und Fremdhop-ACKs werden nicht wiederholt; zu kurze/zu lange Payloads,
  ungültige Pfadcodierung und abgeschnittene Frames werden abgewiesen.
- Echter TCP-Frame-Parser mit CRC und fragmentierter Eingabe; anschließend echter
  Radioadapter, Core-Parser, Dispatcher, Forward-Builder und Simulations-TX.
  Instrumentierung beobachtet die Bytes, ersetzt aber keine Routingentscheidung.
- Bytevergleich vor/nach Builder, unabhängig kopierte Forward-Buffer sowie absichtlich
  nach dem Adapteraufruf überschriebener Eingangsbuffer. RX bleibt unverändert.
- RX/Entscheidung/TX stimmen in `rx_id`, Paket-ID, Rohbyte-Hashes und Zeitreihenfolge
  überein. Pfadänderung verändert den Raw-Hash, nicht die pfadunabhängige MeshCore-ID.
- Zwei zusätzliche vollständige CLI-Läufe über einen echten **lokalen** TCP-
  Modemsimulator: Ein-Hop-DM und Sechs-Byte-ACK. Kein `CMD_TX_REQUEST` an das Modem;
  ausschließlich simulierte TX.

Vor der Korrektur: 21 gezielte ACK-Fälle fehlgeschlagen, 37 Offline-Fälle bestanden
(ursprüngliche Matrix mit je einem ACK-Hop, ohne die beiden Loopback-Fälle).
Damit waren sowohl die Längensperre als auch die fehlende Transport-DIRECT-Konversion
nachgewiesen; die Ein-Hop-DM-Fälle bestanden bereits ohne Produktivcode-Korrektur.

Abschließende vollständige Prüfung:

```text
.venv/bin/python -m pytest -q
782 passed in 34.50s

.venv/bin/python -m pytest -o addopts= -q .research/openhop_core/tests
1827 passed in 73.06s

git diff --check
Exit 0
```

Die bestehenden FLOOD-, Loop-Schutz-, Regions-, ANON_REQ-, Reconnect- und
TX-Scheduling-Tests sind Bestandteil der vollständigen Projektsuite. Tests mit
TCP-Loopback liefen mit erlaubten lokalen Test-Sockets außerhalb der eingeschränkten
Sandbox. Es wurden keine produktiven Endpunkte verwendet.

## Verbleibende Grenzen und nächste Beweisdaten

Die OnAir-Anzeige kann sich auf eine andere RF-Kopie, einen gespeicherten Pfad oder
einen anderen Beobachtungszeitpunkt beziehen. Das sind Möglichkeiten, keine bestätigte
Ursache. MeshCore-IDs enthalten den Pfad nicht und identifizieren deshalb eine
bestimmte Hop-Variante nicht eindeutig. Zur Klärung wären synchronisierte OnAir-
Rohframes und der dazugehörige TCP-RX-Payload beziehungsweise deren vollständige
Raw-Hashes nötig, einschließlich der tatsächlich eingesetzten Firmware-/Buildstände.
Das vorhandene Log reicht dafür nicht aus. Keine zusätzliche Payload-Protokollierung
wurde ungefragt aktiviert.

MULTIPART-ACK-Forwarding und zusätzliche ACK-Wiederholungen bleiben wie bisher nicht
implementiert; sie sind von den hier empfangenen Paketen vom Typ ACK getrennt.
Die Korrektur wurde nicht auf echter Funkhardware erprobt. Eine spätere Hardware-
Abnahme benötigt eine eigene Freigabe.

Nachtrag Sprint 3h: Die oben beschriebene damalige Einschränkung zu Multipart-ACKs
ist durch [konfigurierbare Multi-ACK-Unterstützung](sprint-3h.md) aufgehoben.
Die Sechs-Byte-Regressionen bleiben Bestandteil der Testsuite.
