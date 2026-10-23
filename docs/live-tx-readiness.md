# Sprint 2.1 / 2.2 – TX-Sicherheit und Live-TX-Readiness

Stand: 2026-10-21. **Die lokalen Fehler sind abgesichert; eine konkrete RF-Freigabe
ist noch nicht möglich.** Die tatsächlichen Funkparameter, Antenne und der
Einsatzort sind nicht belegt. Hardware wurde ausdrücklich nicht kontaktiert.
Sprint 2.2 ergänzt die [RF-Startprüfung](radio-configuration.md): explizite RF-Werte,
Firmwarevergleich, SET-ACK und GET-Echo vor jeder Liveverbindung. Die Hardwarewerte
bleiben mangels Rücklese-API unbekannt; ihre bewusste Akzeptanz ist ein weiteres Gate.
Diese Datei ersetzt die offenen Fehlerbewertungen aus Sprint 2, nicht dessen
historische Messergebnisse. Bestehende Konfiguration und Identität bleiben erhalten.

## Versionsgebundene Quellen

| Komponente | Geprüfter Commit | Maßgebliche Dateien |
|---|---|---|
| Installiertes `openhop_core` | `e07722ea96093752ac8b3c6772d653f8b68224bf` | [Dispatcher](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py), [Packet](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet.py), [PathUtils](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_utils.py), [AdvertHandler](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/handlers/advert.py) |
| MeshCore-Referenz, Commit vom 2026-10-15 | `81dbae592ffad40b4212bc0b37e82b38da08f4bc` | [Mesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/Mesh.cpp), [Packet.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/Packet.h), [Packet.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/Packet.cpp), [MeshCore.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/MeshCore.h) |
| MeshCore-Repeater-Anwendung, derselbe Commit | `81dbae592ffad40b4212bc0b37e82b38da08f4bc` | [MyMesh::allowPacketForward](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp#L434), [RoutingPolicy.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RoutingPolicy.h) |
| OpenHop-Modem-Referenz, nicht aus dem Gerät ausgelesen | `9409c3b5f714ea8d74cf93b88cef27bdec0eb83c` | [CMD_TX_REQUEST](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/src/main.cpp#L1036), [MAX_LORA_PAYLOAD](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/include/protocol.h) |

Der zusätzliche MeshCore-Checkout liegt ausschließlich im ignorierten
`.research/meshcore-reference` dieses Projekts. Kein Upstream-Quellcode wurde
verändert, keine andere Anwendung oder produktiver Dienst angefasst.

Im Folgenden bedeutet **P**: Wire-/Größenanforderung des geprüften Formats;
**R**: beobachtetes Verhalten der Referenzimplementierung, nicht pauschal ein
universelles Protokollgebot; **S**: ausdrücklich eigene, konservative
Sicherheitsentscheidung. Unterschiedliche Firmware-/App-Versionen und lokale
Repeater-Präferenzen können andere Policies haben.

## Behobene Fehler

### TRACE: 63 → 64

TRACE benutzt sein Pfadfeld als Liste von Ein-Byte-SNR-Werten. Die Zielroute liegt
im Payload; ihre Hashbreite wird unabhängig mit `1 << (flags & 3)` kodiert
(1/2/4/8 Bytes). Das ist nicht die 1/2/3-Byte-Kodierung gewöhnlicher Pfadhashes.

Der Core-TRACE-Builder akzeptiert `path_len < 64`, hängt SNR an und inkrementiert.
Bei 63 entsteht also ein 64-Byte-Puffer mit `path_len=0x40`. Der gemeinsame
Serializer liest daraus jedoch Hashbreite 2 und Anzahl 0. Seine Pufferprüfung
scheitert mit `path_len mismatch`. Der gezielte Regressionstest ruft weiterhin
**die unveränderte Originalmethode** auf und reproduziert diesen Fehler.

Lokale Korrektur: Vor dem Builder wird bei Direct-TRACE mit Zähler 63 keine weitere
SNR-Erweiterung zugelassen (`path_limit`). Ein 62er-Pfad kann bis 63 wachsen. TRACE
mit gesetzten Hashbreitenbits im SNR-Pfad wird mit
`trace_path_encoding_unsupported` gesperrt (**S**, uneindeutige/inkonsistente
TRACE-Kodierung). Zielhashbreiten 1/2/4/8 bleiben vollständig unterstützt. Der
TRACE-Payload muss mindestens 9 Bytes enthalten, ganze Zielhash-Einträge haben
und mindestens so viele Einträge wie bereits protokollierte SNR-Werte (**S**).

Zusätzliche Ausgangsvalidierung fängt auch einen manuell konstruierten oder von
anderen Core-Pfaden erzeugten defekten Packet-Zustand ab: `serialization_error`,
kein Send-Aufruf. Eine Abbildung von 64 SNR-Werten auf diese Kodierung wurde nicht
erfunden. Es werden keine Pfade gekürzt und keine Bytes entfernt.

Möglicher Upstream-Fix: TRACE-Zähler vor dem Anhängen gegen
`PATH_HASH_COUNT_MASK` statt nur `MAX_PATH_SIZE` prüfen; SNR-Pfad und Hashpfad im
API ausdrücklich unterscheiden, TRACE-Grenzen konsistent in Parser/Builder/
Serializer testen. Zusätzlich sollte `Packet.write_to()` ungültige Pfadkodierungen
und Versionen selbst ablehnen. Der lokale Adapter verwendet bis dahin einen
Parse-/Serialize-Roundtrip durch die Originalbibliothek.

Gewöhnliche Flood-Pakete besitzen im Python-Core bereits den expliziten 63er-Guard.
Hier sind keine gleichartigen 63→64-Forwards möglich. Ihre Grenzen bleiben:

| Hashbreite | Maximale Hops | Max. Pfadbytes | Geprüfte Übergänge |
|---|---:|---:|---|
| 1 | 63 | 63 | 20/21/22, 31/32/33, 62→63 erlaubt; 63→64 blockiert |
| 2 | 32 | 64 | 20/21/22, 31→32 erlaubt; 32→33 blockiert; 62/63/64 ungültig |
| 3 | 21 | 63 | 20→21 erlaubt; 21→22 blockiert; 31/32/33 und 62/63/64 ungültig |

Direct entfernt den eigenen Nexthop und darf deshalb auch einen gültigen vollen
Pfad verkürzen. Ein Byte `0x40` allein ist kein Beleg für 64 Hops: Bei gewöhnlichen
Paketen kodiert es Breite 2 und null Hops. Ein vorliegender 64-Byte-Puffer mit diesem
Zähler wird dagegen als widersprüchlich abgewiesen.

### Payload-Policy und Signaturen

Der generische Core-Forwarder arbeitet weitgehend unabhängig von den
Anwendungshandlern. Er leitete deshalb auch zu kurze Payloads, unbekannte
Flood-Typen, Direct-CONTROL mit `0x80` und ungeprüfte ADVERTs weiter. Nur einen
AdvertHandler zu registrieren würde nicht genügen: Dessen `None` bedeutet nicht
automatisch eine Forward-Sperre. Die neue Policy prüft diese Bedingungen vor dem
Builder und nochmals vor TX. ADVERT-Parsing, Selbstkennung und Signaturprüfung
verwenden die bereits vorhandenen Core-Funktionen, keine eigene Kryptografie.

## Vergleichsmatrix

Für alle Typen gelten **P**: unterstützte Header-Version, gültige Pfadkodierung,
maximal 64 Pfadbytes/184 Payloadbytes und Modem-MTU 255. Größen unten sind
Payloadbytes ohne Header/Pfad. „Direct“ in der Tabelle meint gerouteten Transit;
zero-hop Direct wird vom vorhandenen Core normalerweise nicht weitergeleitet.
Referenzanker: `Mesh::onRecvPacket`, `routeRecvPacket`, `routeDirectRecvAcks` und
`forwardMultipartDirect` in der oben verlinkten `Mesh.cpp`.

| Typ | MeshCore-Referenzverhalten (R) | Core vorher / Abweichung | Lokale Korrektur und Auswirkung |
|---|---|---|---|
| REQ / RESPONSE / TXT / PATH | Flood nur bei Länge > 2 Hashbytes + 2 MAC-Bytes, also ≥5. Gelingt lokale authentifizierte Zustellung, kein Re-Flood. Direct-Transit ohne diese lokale Payloadprüfung. | Generischer Flood-Builder auch für 0–4 Bytes; keine lokalen Endpunkthandler installiert. | ≥5..184 für beide Routen. Flood-Mindestmaß **R**, zusätzliche Direct-Prüfung **S**. Gültige opake Transitpayloads bleiben unverändert. Keine MAC-Gültigkeitsbehauptung ohne Schlüssel. |
| GRP_TXT / GRP_DATA | Flood mindestens Kanalhash+MAC+ein weiteres Byte, also ≥4; Weiterleitung unabhängig von erfolgreicher lokaler Entschlüsselung. Direct allgemeiner Transit. | Ohne Mindestprüfung weiterleitbar. | 4..184 Bytes; Flood **R**, Direct-Mindestmaß **S**. Keine AES-Blocklängenannahme hinzuerfunden. |
| ACK | Flood ≥4, kann unverändert weitergehen. Direct liest die ersten 4 Bytes als CRC und erhält die vollständige ACK-Payload (u.a. 6-Byte-DM-ACK); Ausgabe als normales DIRECT, ggf. Extra-ACKs per Präferenz. | Direct entfernt Pfadhop, behält aber beliebige Payloadlänge; keine Extra-/Multipart-ACK-Semantik. | Flood und Direct 4..184; vollständige Payload bleibt erhalten. Der Adapter normalisiert weitergeleitete Direct-ACKs auf normales DIRECT wie MeshCore; keine Extra-ACKs. Siehe [DIRECT-/ACK-Untersuchung](direct-ack-investigation.md). |
| TRACE | Direct-Sonderzweig liest Tag/Auth/Flags und Zielhash, hängt SNR an; kein regulärer Flood-Forward. | Fehlende Längen-/Konsistenzkontrollen; 63→64-Fehler; Flood kann generisch weiterlaufen. | Direct mit ≥9 Bytes, vollständigen Routeinträgen, konsistentem SNR-Zähler; bis 62→63. Flood gesperrt (**R**), zusätzliche Bounds **S**. |
| ADVERT | Flood ≥100 (32 Public Key + 4 Zeit + 64 Signatur); eigene Identität nicht reflooden. Signatur über Key/Zeit/max.32 Appdatenbytes prüfen. Referenz begrenzt nur den verifizierten Appdaten-Ausschnitt. Direct allgemeiner Transit vor dieser Prüfung. | Builder prüft weder Signatur noch eigene Identität; Handler allein steuert Forward nicht. | 100..132, Core-Signaturprüfung; eigene Flood-Adverts sperren. Signatur Flood **R**; Direct-Prüfung und Ablehnung überlanger Appdaten statt Teilprüfung **S**. Keine Namen-/Standortpflicht. |
| ANON_REQ | Flood mindestens 1 Zielhash + 32 Key + 2 MAC + weiteres Byte =36; bei erfolgreicher eigener Entschlüsselung konsumieren. | Keine Mindestprüfung im Builder; keine Endpunktzustellung. | 36..184; Direct-Mindestmaß ebenfalls **S**. Lokale Decrypt-/Antwortfunktion bleibt ausstehend. |
| CONTROL | Mit `payload[0]&0x80` ausschließlich zero-hop; sonst allgemeiner gerouteter Direct-Pfad. Kein Flood-Forward im Switch. | Generischer Forward ignoriert diese Ausnahme. | Flood und Direct-`0x80` sperren (**R**), mindestens ein Byte (**S**); anderer Direct-Transit bleibt möglich. |
| MULTIPART | Sonderlogik für Multipart-ACK, Canonicalisierung und Verzögerung; keine generische Flood-Wiederholung. | Generic Forward implementiert den Sonderpfad nicht. | Bis korrekter Upstream-Unterstützung für beide Routen ausdrücklich gesperrt (**S**). Das kann gültige Multipart-ACKs verlieren und ist eine dokumentierte Einschränkung. |
| RAW_CUSTOM / unbekannte Typen | Kein Flood-Forward; gerouteter Direct-Transit grundsätzlich vor dem Payloadswitch. | Generischer Flood-Forward zu großzügig. | Flood sperren (**R**). Strukturell gültiger Direct-Transit bleibt möglich; Semantik bleibt opak. |

**Kein neues willkürliches TTL-/Hoplimit.** Die genannten Grenzen stammen aus dem
Wireformat und Core. Davon getrennt hat die MeshCore-Repeater-Anwendung konfigurierbare
`flood_max`, `flood_max_unscoped`, `flood_max_advert`, Regionregeln und Schleifenerkennung.
Im geprüften Referenz-Default stehen diese auf 64/64/8 und minimale Schleifenerkennung.
Unser Repeater übernimmt diese administrativen Präferenzen nicht automatisch.
Das Fehlen solcher Regeln ist eine verbleibende Anwendungsabweichung, keine neue
Behauptung, dass jedes MeshCore-Netz Floods bis 63 akzeptieren müsste.

## Validierungspfade und Diagnose

`validation.py` ist die kleine lokale Policy-/Validierungsschicht. Sie ruft
Core-PathUtils, Packet-Parser/Serializer und Advert-Kryptografie auf.

1. `ManagedDispatcher._build_client_repeat_forward`: Eingangsprüfung, TRACE-Guard,
   Originalbuilder, Prüfung des erzeugten Pakets. Ein fehlerhafter Kandidat wird
   nicht als TX geplant.
2. `ManagedDispatcher.send_packet`: Objekt- und Wireprüfung **vor** dem Core-Sendpfad,
   also auch für direkte Aufrufe außerhalb des Forward-Builders.
3. `Backend.send`: erneute Prüfung der tatsächlichen Bytes, gleicher Code für
   `simulate` und `repeater`; vor simulierter Airtime oder physischem Send.
4. `RepeaterRadio.send` und `_sock_write(CMD_TX_REQUEST)`: letzte Wire-/Policyprüfung,
   auch bei Umgehung höherer Aufrufschichten. Der CAD-/Arm-/Generation-Guard und
   die RX-only-Allowlist bleiben zusätzlich wirksam.

`tx_blocked` benennt `decision=tx_validation_failed` oder `path_limit` und einen
konstanten `reason`, z.B. `serialization_error`, `payload_too_short`,
`advert_signature_invalid`, `flood_type_not_forwardable`, `control_zero_hop_only`,
`multipart_forwarding_unsupported`. RX-ID und ursprüngliche Kennungen bleiben,
soweit ein RX-Kontext existiert, verknüpft. Kein Payload-/Exception-Text wird geloggt.
Die direkte Socket-Sicherheitsgrenze wirft `TxBlockedError` mit konstantem Grund;
keine Logausgabe privater Rohdaten. `rx.valid` bleibt eine **strukturelle** Aussage,
kein Beweis, dass die weitergehende TX-Policy oder eine Signaturprüfung erfolgreich war.

## Restabweichungen und freigegebener Umfang

Die oben zugelassenen Typen sind **softwareseitig validiert**, nicht regulatorisch
oder für jedes MeshCore-Netz pauschal freigegeben. Zulässige normale Forwards werden
nicht umkodiert. Keine Regionverwaltung, Endpunkt-Entschlüsselung/Administration,
automatischen Adverts, Firmware-Extra-ACKs oder Multipart-ACK-Umsetzung ergänzt.
TRACE-Auth wird wie im Referenz-Transitpfad nicht als Berechtigungsprüfung interpretiert.
Verschlüsselte Payloads sind ohne Empfangsschlüssel nur strukturell prüfbar.

Dedup bleibt beim ursprünglichen 64-Bit-Präfix der stabilen Core-Kennung und
30-Sekunden-RAM-Fenster. Reconnect erhält den Cache, Neustart leert ihn; Ablauf kann
erneutes Forwarding zulassen. Keine vollständige Pfadschleifenerkennung entsprechend
`MyMesh::isLooped`. Ein in der Builderphase policyblockiertes Paket kann zuvor vom
Core bereits als gesehen markiert worden sein. Das ist fail-closed; ungültige
Pakete werden nicht durch Wiederholung sendbar.

## Funkparameter und regulatorische Prüfung: noch offen

Aus der vorhandenen lokalen TOML lesbar: **SF8, BW 62.500 Hz, Coding Rate 4/8,
Preamble 8, Budgetfaktor 99**, Modus `simulate`. Das sind ausschließlich
Schätzparameter; Observe/Simulate schreiben keine Modemkonfiguration. Livebetrieb
verlangt seit Sprint 2.2 stattdessen eine vollständige `[radio]`-Tabelle und wendet
deren Werte auf dem ausdrücklich freigegebenen Labormodem an. Die Werte wurden
weder verändert noch auf dem Gerät ausgelesen.

| Erforderlicher Nachweis | Status |
|---|---|
| Tatsächliche Modemfrequenz und Firmwarestand | Nicht belegt; keine Hardwareabfrage durchgeführt |
| Tatsächliche BW/SF/CR/Preamble und Gegenstelle | TOML-Annahmen vorhanden, Übereinstimmung nicht belegt |
| TX-Leistung, Antennentyp/-gewinn, Kabelverluste, ERP/EIRP | Nicht belegt |
| Einsatzland und einschlägige Zuteilung/Regelung | Nicht bestätigt; Zeitzone ist kein Standortnachweis |
| Sendezeit aller beteiligten Sender/Clients und regulatorisches Messfenster | Nicht nachgewiesen |

Der TCP-Treiber nennt als **Defaults**, nicht als Messergebnis, 869,618 MHz und
22 dBm. Daraus darf keine Aussage über das Gerät abgeleitet werden. Rein rechnerisch
läge 869,618 MHz mit 62,5 kHz Nennbandbreite bei 869,58675–869,64925 MHz; nur 750 Hz
Abstand zur 869,65-MHz-Grenze. Das ersetzt keine Prüfung von realer belegter Bandbreite,
Oszillatortoleranz und Nebenaussendungen. 22 dBm sind etwa 158,5 mW leitungsgebunden,
keine bekannte ERP ohne Antennen-/Verlustdaten.

**Nur falls der Test in Deutschland stattfindet:** Die derzeit veröffentlichte
BNetzA-Allgemeinzuteilung Vfg. 91/2025 nennt für nicht näher spezifizierte SRD im Band
869,4–869,65 MHz (Tabellenzeile 54) 500 mW ERP und Anforderungen an den Kanalzugang;
alternativ maximal 10 % Arbeitszyklus. Andere Teilbänder haben andere Bedingungen.
CAD dieses Programms ist kein Nachweis einer normgerechten Kanalzugangstechnik.
Es wird weder die Eignung des realen Aufbaus noch regulatorische Konformität bestätigt.
[Offizielle Übersicht](https://www.bundesnetzagentur.de/DE/Fachthemen/Telekommunikation/Frequenzen/Allgemeinzuteilungen/start.html),
[Vfg. 91/2025, PDF-Seite 17](https://www.bundesnetzagentur.de/DE/Fachthemen/Telekommunikation/Frequenzen/Allgemeinzuteilungen/_DL/vfg91_2025.pdf?__blob=publicationFile&v=3).

## Airtime-Risiken und Begrenzung des Tests

Das Core-Budget ist ein Token-Bucket, **kein rollendes regulatorisches Sendezeitkonto**.
Faktor 99 bedeutet 1 % Nachfüllrate mit initial bis zu 36 s Guthaben aus dem
Ein-Stunden-Fenster. Initialer Burst, anschließendes Nachfüllen und Neustarts können
mehr als 36 s innerhalb einer betrachteten Stunde erlauben. Neustart setzt Budget
und Seen-Cache zurück. Deshalb ist „Faktor 99“ kein eigenständiger Konformitätsnachweis.
Fehlende TX_DONE-Bestätigung kann zudem tatsächliche Aussendungen unbilanziert lassen.

Core-Schätzung für SF8/BW62,5k/CR4/8/Preamble8:

| Gesamte Paketbytes | Geschätzte Airtime |
|---:|---:|
| 24 | 312,32 ms |
| 64 | 640,00 ms |
| 132 | 1.197,06 ms |
| 254 | 2.180,10 ms |

Vor dem Test das Profil mit dokumentierten realen Werten abgleichen; gemessene
Modem-Airtime gegen die Schätzung prüfen. Für den ersten Versuch ein isoliertes,
ruhiges Testnetz, eine kurze eindeutige Nachricht, beaufsichtigten Vordergrundprozess
und ein vorab festgelegtes sehr kleines TX-/Zeitbudget verwenden. Keine
Dauerlast, keine Neustartschleifen zur Budgetumgehung, kein Autostart mit Freigabeflag.
Die Software hat noch keinen harten „genau ein TX“-Schalter: Bei fremdem Netzverkehr
können weitere zulässige Forwards entstehen. Ist Isolation nicht gewährleistet,
ist ein einzelner beaufsichtigter Test allein keine belastbare Airtimebegrenzung.

## Tests

**Aktueller Sprint-2.2-Stand: 364 Projekttests und 192 Upstream-Tests bestanden.**
RF-Fälle, Quellen und Reproduktion: [radio-configuration.md](radio-configuration.md).

**Sprint-2.1-Stand: 224 Projekttests**, davon 164 neue Fälle gegenüber dem Diagnose-Stand mit 60;
außerdem **192 unveränderte relevante Upstream-Tests**. Getestet mit Python 3.13.5
unter Linux. Alle TCP-Verbindungen nur zu dynamischen Loopback-Testmodems.
Die ursprünglichen Regressionsfälle bleiben erhalten; drei Erwartungen wurden
gezielt vom früheren Fehlerverhalten auf die jetzt verlangte Blockade umgestellt.

Abdeckung: 20/21/22, 31/32/33 und 62/63/64 × drei Hashbreiten × Flood/Direct;
Core-Originalfehler plus sicherer TRACE-Pfad; TRACE-Zielhashbreiten 1/2/4/8;
Payload-Mindest-/Maximalwerte, ADVERT-Signatur-/Selbst-/Größenprüfungen;
Referenz-/Sicherheitsregeln, korrupte Objekte ohne Abschneiden;
identische finale Prüfung beider Backends und TX_REQUEST-Socket-Bypassversuche.
Bestehende Dedup-, Observe-/Simulate-Sperr-, Reconnect-, Shutdown- und Identitätstests
laufen weiter. Quellen: [test_tx_validation.py](../tests/test_tx_validation.py),
[validation.py](../src/meshcore_repeater/validation.py).

```sh
.venv/bin/python -m pytest -q
# Relevante unveränderte Upstream-Auswahl: Befehl in docs/sprint-2.md
```

Kein echter RF-TX, kein Hardwaretest, keine Identitätsänderung und keine Änderung
an `config.local.toml` während dieses Auftrags. Nicht beansprucht: RF-Interoperabilität,
Dauerbetriebsfreigabe oder vollständige Gleichheit aller Firmwaredienste.

## Entscheidung und manuelle Checkliste

**Softwareseitig ist ein begrenzter Test mit unterstützten, gültigen Paketen
vertretbar. Der konkrete erste RF-TX bleibt bis zum Nachweis der realen Funk- und
Standortbedingungen offen.** TRACE-Serialisierung und die identifizierten
Payload-Forwarding-Lücken sind für den unterstützten Umfang lokal abgesichert;
Multipart und die dokumentierten Sicherheitsfälle bleiben gesperrt.

1. Einsatzland, Firmwarebuild/Boardprofil, Frequenz/BW/SF/CR/Syncword/Preamble, TX-Leistung und Antenne anhand
   bestehender Dokumentation bestätigen. Keine Konfiguration aus Defaultlogs ableiten.
2. Band-/ERP-/Sendezeitbedingungen und Isolation des Testnetzes nachweisen; tatsächliches
   Modem frei, zweites OpenHop-Modem und fremde Dienste unberührt lassen.
3. Offline Tests und `--check-config`; in `simulate` für ein neues gewöhnliches
   REQ/TXT/GRP_TXT oder einen kanonischen ACK korrekten Plan, Hash, Pfad und TX-Abschluss
   prüfen. Keine `tx_blocked`-Ereignisse für diesen gültigen Testvektor.
4. Vollständige `[radio]`-Tabelle gemäß [RF-Konfiguration](radio-configuration.md)
   setzen; fehlende Hardwareverifikation mit `allow_unverified_hardware=true`
   bewusst akzeptieren. Ausschließlich manuell `mode="repeater"` setzen, offline
   prüfen und mit `--enable-rf-tx` starten. Dies wendet die Sollwerte aktiv an.
   Alle bisherigen Gates einschließlich Identität bleiben zusätzlich erforderlich.
   Erst nach erfolgreicher Firmware-/SET-/GET-/RX-Prüfung darf TX erfolgen. **Dieser Schritt wurde nicht ausgeführt.**
5. Eine kurze Nachricht auslösen, CAD/TX_DONE/RX_START und Airtime beobachten;
   TX_DONE beweist keine Zustellung. Bei unerwarteter Last, Parametern oder Ereignissen
   beenden. Bereits gestartetes Modem-TX lässt sich nicht zurückrufen.
6. Prozess vollständig beenden, Modus auf `observe` zurückstellen, Ergebnisse und
   öffentliche Metadaten protokollieren. Keine Tokens/privaten Schlüssel aufnehmen.

Detaillierter Ablauf: [hardware-test.md](hardware-test.md). Diese Checkliste ist
keine Aufforderung, ungeklärte Parameter durch Kontaktieren oder Umkonfigurieren
produktiver Geräte zu ersetzen.
