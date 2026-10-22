# Sprint 3d: öffentliche ANON_REQ-Informationsabfragen

Stand: 2026-10-22. Implementiert sind Regionsliste (0x01), Name/Owner (0x02) und
Basic Clock (0x03). Standardmäßig ausgeschaltet; keine Login-/Admin-Funktion,
keine Änderungen an Identität, Regionskonfiguration, Scheduler oder Funkprofil.

## Konfiguration

Im vorhandenen Abschnitt ergänzen, keinen zweiten `[repeater]`-Abschnitt anlegen:

```toml
[repeater]
name = "TestPeater"
public_info = true
owner_info = "" # freiwillige öffentliche UTF-8-Information
# discoverable und advert_interval bleiben unabhängig davon
```

`public_info=false` ist der kompatible Default. `owner_info` ist standardmäßig leer,
maximal 119 UTF-8-Bytes (Firmware `char owner_info[120]`). Newlines sind erlaubt,
andere Steuerzeichen/NUL nicht. Keine automatische Ableitung von Benutzernamen,
Hostname, IP, E-Mail oder sonstigen Kontaktdaten. Die bestehenden Namensgrenzen aus
[Sprint 3c](discovery.md) gelten auch bei aktiver Informationsauskunft. Konfiguration
ist TOML-persistent, Identitätsdatei und Public Key bleiben unverändert.

## Referenzen und vorhandene Core-Funktionen

MeshCore-main am 2026-10-22 abgefragt, Commit
`81dbae592ffad40b4212bc0b37e82b38da08f4bc`. Installiertes `openhop_core` **1.1.3**,
Commit `e07722ea96093752ac8b3c6772d653f8b68224bf`, unverändert.

- [MyMesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp):
  `onAnonDataRecv`, `handleAnonRegionsReq`, `handleAnonOwnerReq`, `handleAnonClockReq`,
  `anon_limiter(4,180)`, `SERVER_RESPONSE_DELAY=300`.
- [RoutingPolicy.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RoutingPolicy.h):
  `chooseReplyRoute`: Flood → PATH return; expliziter Rückweg → Direct; gespeicherter
  Rückweg → Direct; sonst Flood. Die Informationshandler akzeptieren nur Direct.
- [RegionMap.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RegionMap.cpp):
  `exportNamesTo`, Wildcard zuerst, führendes `#` entfernen, ganze Namen, Kommas.
- [payloads.md](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/docs/payloads.md),
  [Mesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/Mesh.cpp):
  ANON_REQ-Layout, RESPONSE und `createDatagram`-Längengrenze.
- [Core AnonRequestHandler](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/handlers/anon_request.py):
  vorhandener vollständiger Responder mit Login-Delegation, Callbacks und Limiter.
- [Core PacketBuilder](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_builder.py):
  `create_anon_req`, `create_anon_request`, `create_datagram`.

Die Anwendung verwendet Core `Identity.calc_shared_secret`,
`CryptoUtils.mac_then_decrypt`, `PacketBuilder.create_datagram`, `PathUtils`,
`Packet.set_path` und `AnonRateLimiter`. Kein eigener Kryptografiealgorithmus.
Der vollständige Core-ANON-Handler wird bewusst nicht als Login-Server registriert:
er delegiert Passwörter, behandelt fehlende Descriptoren als Zero-Hop und hat
abweichende Regions-Trunkierung sowie unzureichende Prüfung abgeschnittener Pfade.
Die Anwendung ergänzt die begrenzte lokale Dispatch-/Daten-/Validierungsschicht und
vergleicht gültige verschlüsselte Antworten bytegenau mit diesem Core-Handler.
Python-Core hat kein `RegionMap.exportNamesTo`; dessen kleines Ausgabeformat wird
hier anhand des geprüften C++-Codes umgesetzt.

## Lokaler Empfang und Abgrenzung zum Forwarding

Wire: Zielhash (1 Byte), vollständiger Absender-Public-Key (32 Byte), MAC (2 Byte),
Ciphertext. Nur das erste Public-Key-Byte ist Zielhash – **kein Identitätsbeweis**.
Für lokale Verarbeitung müssen Schlüsselverarbeitung, Shared Secret und Core-MAC-
Prüfung erfolgreich sein. Erst danach wird der Klartext als Little-Endian-Timestamp,
Untertyp und Rückwegdescriptor interpretiert. Fehler- oder Passworttexte werden
nicht geloggt. Keine Entschlüsselungsergebnisse werden in Diagnostik übernommen.

Es gelten Paketpayload-Cap 184 Byte, AES-Cipherblock-Ausrichtung und die vorhandenen
Parsergrenzen. Die Anwendung akzeptiert keine nicht blockausgerichteten ANON-Ciphertexte,
obwohl Core eine generische Decrypt-Toleranz für andere Firmwarepayloads besitzt.
Der MeshCore-MAC ist lediglich 16 Bit; Protokoll-MAC-Verifikation ist keine Grundlage
für administrative Rechte. Informationsabfragen gewähren keinerlei Berechtigungen.

Fremde Zielhashes und fehlgeschlagene MAC-Prüfung (auch echte Zielhash-Kollisionen)
bleiben für die gewöhnliche RoutingPolicy/Forwardingstrecke verfügbar. Direct-Pakete
mit verbleibenden äußeren Routinghops werden zunächst normal weitergeleitet und
nicht vorzeitig lokal beantwortet. Für die eigene Identität MAC-verifizierte Pakete
werden lokal konsumiert, auch bei disabled/unsupported/falscher Route. Es gibt nur
für gültige Direct/Transport-Direct-Informationsrequests eine Antwort. Flood erzeugt
keine lokale Antwort; fremde Floods unterliegen weiter den bisherigen Policies.

## Rückweg und Grenzen

Unterstützt ist ausschließlich der im entschlüsselten Request angegebene Direct-
Rückweg: encoded Pfadlänge mit 1-/2-/3-Byte-Hashes, vollständige Pfadbytes und die
unveränderten technischen Grenzen (63/32/21 Hops). Null Hops ist zulässig, auch mit
2-/3-Byte-Modus. Die Antwort hat Route Direct, Typ RESPONSE, Ziel-/Quellhash und eine
für den vollständigen anfragenden Public Key verschlüsselte Payload. Der angegebene
Pfad wird unverändert serialisiert; kein eigener Hop und kein Umkehren des RX-Pfads.

Ungültige Pfadmodi, zu große Pfadbytes oder Pfade außerhalb des entschlüsselten
Puffers werden abgewiesen. **Padding-Grenze:** AES-Nullpadding enthält keine ursprüngliche
Klartextlänge. Timestamp+Untertyp ohne Descriptor und derselbe Request mit explizitem
Null-Descriptor ergeben identischen Ciphertext. Ebenso können Nullbytes am Ende
nicht sicher von Padding unterschieden werden. Der Decoder kann deshalb nur gegen
die tatsächlich entschlüsselten Bytes prüfen. Ein verfügbares Null-Descriptorbyte
wird wie in der Referenz als Zero-Hop behandelt; es wird kein unbekannter Pfad erraten.

Keine gespeicherten Client-/ACL-Rückwege, kein Reverse-Path-Fallback, kein Flood-
RESPONSE oder PATH-return. Die Firmware setzt bei diesen Informationsrequests den
supplied Reply Path ohnehin vor gespeicherte Login-Rückwege. Fehlender belastbarer
Rückweg wird hier nicht durch eine zusätzliche Routingarchitektur ersetzt.

## Antwortinhalte

Gemeinsam: 4 unverändert kopierte Timestampbytes + 4 Byte aktuelle Epochzeit LE.
Danach:

| Untertyp | Daten |
|---|---|
| 0x01 | Kommagetrennte öffentliche Regionsnamen, ohne abschließendes Komma/NUL |
| 0x02 | UTF-8 `Repeater-Name\nOwner-Info`, Owner darf leer sein |
| 0x03 | Featurebyte, keine UART-/ESP-NOW-Bridgebits |

Regionsausgabe: bei aktiver Enforce-Policy nur erlaubte Einträge der instanzgebundenen
RegionMap, in Konfigurationsreihenfolge, Wildcard zuerst. Gesperrte Einträge und
private Schlüssel/IDs werden nie exportiert. Hoplimit `flood_max=0` ergibt leere
Liste; `flood_max_unscoped=0` entfernt die Wildcard. Parent erzeugt keine Vererbung.
Ohne konfigurierte RegionMap wird nur `*` für erlaubtes Legacy-Unscoped ausgegeben.
Bei Policy disabled/observe ist keine Named-Scope-ACL aktiv: Ausgabe nur `*`,
statt deaktivierte konfigurierte ACL-Namen als aktive Freigaben darzustellen.
Dies beschreibt konfigurierte Möglichkeiten, keine Garantie für jede einzelne
Weiterleitung (Typ-, Hop-, Dedup- und technische Pfadprüfungen bleiben wirksam).

Exportpuffer wie Firmware: `184-12=172`, Eintrag nur falls
`bisherige_bytes + namensbytes + 2 < 172`; vollständige Namen, kein partieller UTF-8-
Text. Ein zu langer Name wird übersprungen, spätere passende Namen können folgen.
Zusätzlich gilt der echte Firmware-Datagramcheck: `plaintext_len + 2 + 15 <= 184`,
also maximal **167 Klartextbytes**. Falls eine Regionsliste zwar exportierbar, als
Datagram aber zu groß ist, wird `response_size_limit` geloggt und nicht gesendet –
entsprechend dem nachgelagerten `createDatagram`-Fehlschlag, ohne erfundene Kürzung.
Ownerdaten passen mit maximal 31 Namensbytes + Newline + 119 Ownerbytes + 8 Prefixbytes
in diese Grenze. Ciphertext wird ausschließlich vom Core-Builder erzeugt.

Das Disabled-Bit (0x80) wird aus dem realen Core-Zustand `_client_repeat_enabled`
abgeleitet. **Bewusste Einschränkung:** Bei deaktiviertem Repeating gibt es aktuell
keine Informationsantwort, auch kein Basic-Reply. Der bestehende Core koppelt sein
Airtime-Budget an diesen Zustand; eine Antwort würde sonst die Budgetprüfung umgehen.
Deshalb bleibt das Featurebyte gesendeter Antworten 0 (aktiv, keine Bridge).
Ein Statusdienst im deaktivierten Zustand benötigt eine spätere explizite Lösung,
keinen Schedulerumbau in diesem Sprint. Im Betriebsmodus observe gibt es keinen TX.

## Rate-Limit, TX und Diagnostik

Eigener Core-`AnonRateLimiter(4,180)` pro logischem Repeater: vier zugelassene Requests
je festem 180-Sekunden-Fenster, gemeinsam für alle drei Typen, unabhängig von DISCOVER.
Rückwegvalidierung findet vor dem Limiter statt; anders als C++ verbrauchen strukturell
ungültige Rückwege keine Antwortslots. Nachgelagert verworfene übergroße Antworten
verbrauchen einen Slot. RAM-Zustand bleibt beim Reconnect erhalten, Neustart leert ihn.

Antwortdelay 300 ms gemäß Referenz; danach bestehende TX-Serialisierung, Airtime-Budget,
CAD/LBT und RF-Freigaben. Kein Warten auf Protokoll-ACK. Schedulerwartezeit kann den
realen TX weiter verschieben. Verbindungsgeneration wird beim Planen festgehalten;
Reconnect verwirft alte Aufträge, Shutdown bricht sie ab. Simulate bleibt simuliert.

Neue JSON-Ereignisse: `anon_request`, `anon_response_scheduled`, `anon_response_result`.
Sie enthalten Instanz-/Radio-/RX-ID, bekannten Requesttyp (nur 1..3), `local`, `valid`,
Ablehnungsgrund, encoded Rückweglänge/Hops/Bytes, gewählten Rückweg,
Antwort-Wire-/Klartextlänge soweit vorhanden, Limitentscheidung, geplanten Delay und
TX-Ergebnis. `local=false` unterscheidet Transit/fremde bzw. nicht zuordenbare Pakete
von verifizierter lokaler Verarbeitung. `routing_decision` bleibt separat erhalten;
lokal konsumierte Requests sind `not_forwardable/local_anon_request`.
Keine Passwörter, Klartextinformationen, Schlüssel, internen Regions-IDs oder Secrets
in diesen Ereignissen. Strukturfehler vor erfolgreichem Core-Parsing behalten die
bisherige RX-/Invalid-Packet-Diagnose, ohne erfundenen ANON-Untertyp.

## Tests

`tests/test_anonymous.py`: alle Typen gegen den vorhandenen Core-Referenzhandler mit
identischen temporären Identitäten, fixierter Uhr und bytegenauen verschlüsselten
RESPONSE-Vergleichen; alle Pfadbreiten bis zur technischen Grenze; Entschlüsselung,
MAC, echte Einbyte-Zielhashkollision, fremdes Transitforwarding, LE-Timestamp, leere/
UTF-8-/maximale Ownerinfo, Regionsfreigaben/Wildcard/Exportgrenze, malformed Cipher/
Rückwege, keine Loginantwort, Padding-Ununterscheidbarkeit, Limits und getrennte
DISCOVER-Kapazität, Konfiguration, Isolation, Status, Reconnect/Shutdown/RF-Sperren.

Diese Tests vergleichen mit dem gepinnten Upstream-Handler und dem dokumentierten
Firmwareformat; sie sind keine neu aufgenommenen Funkmitschnitte oder behaupteten
vollständig kompilierten C++-Firmwaretests. Testidentitäten entstehen nur im Speicher.

Abschlusslauf: **629 Projekttests bestanden** (30,88 s), darunter **58 neue ANON_REQ-
Tests**. Vollständige unveränderte Core-Suite: **1.827 Tests bestanden** (73,13 s).
Keine Hardwarekontakte oder Funkübertragungen; Integration ausschließlich mit
In-Memory-Backends und lokalen Loopback-Testmodems. Die Beispielkonfiguration besteht
den Offlinecheck; `git diff --check` ist ohne Befund.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -o addopts= -q .research/openhop_core/tests
.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config
```

## Manueller Test in der MeshCore-App

Erst später bewusst durchführen; hier wurden weder Hardware noch RF verwendet.

1. Separate Testkonfiguration mit unverändertem `identity_path` vorbereiten,
   `[repeater] public_info=true`, `name="TestPeater"`, optional leere Ownerinfo.
   Für eine überprüfbare Regionsliste explizite Enforce-Policy und erlaubte Regionen
   konfigurieren. Mit `--check-config` offline prüfen; optional zunächst simulate.
2. Bestehende [Hardwarefreigabe](hardware-test.md) beachten: nur ein Prozess besitzt
   das Modem, keine Dienste automatisch stoppen. Erst nach bewusster Freigabe
   repeater-Modus mit `--enable-rf-tx` starten. Unabhängiges MeshCore-Companion-Gerät
   mit bereits kompatiblem RF-Profil und App verwenden.
3. Den Repeaterkontakt mit **vollständigem Public Key** über signiertes ADVERT
   aufnehmen. DISCOVER-Prefix allein genügt nicht für ECDH. Für den ersten Test
   direkte Nachbarschaft und einen bekannten Zero-Hop-Out-/Reply-Path verwenden;
   unbekannter App-Pfad darf nicht als Flood-Ausweichroute interpretiert werden.
4. Beim Repeaterkontakt **Get Owner Info / Request Name** auslösen (Bezeichnung je
   Appversion). `anon_request` Typ 2 → `anon_response_scheduled` → erfolgreiches
   `anon_response_result` prüfen. Die App soll `TestPeater` und die ausdrücklich
   konfigurierte Ownerinfo zeigen; leere Ownerinfo darf leer bleiben.
5. **Discover Scopes / Regions** auslösen. Typ 1 und dieselbe RX-ID-Korrelation prüfen;
   App-Liste mit erlaubten, tatsächlich aktiven Regionen vergleichen. Gesperrte Namen
   dürfen nicht erscheinen. Optional Basic/Clock-Abfrage nutzen, falls die App sie
   anbietet: Featurebyte ohne Bridgebits und plausibler Repeaterzeitstempel.
6. Höchstens vier zugelassene Informationsanfragen pro 180 Sekunden erwarten;
   Appinterne Zusatzabfragen können Slots verbrauchen. Bei `rate_limited` das Fenster
   abwarten. DISCOVER hat unabhängig davon sein eigenes Limit.
7. Anschließend öffentliche Auskunft in der Testkonfiguration bei Bedarf deaktivieren
   und den Testprozess bewusst beenden. Kein Login, keine Passwortvergabe und kein
   Flood-Antworttest erforderlich.
