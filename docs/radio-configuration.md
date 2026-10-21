# Sprint 2.2 – Explizite RF-Konfiguration und Startprüfung

Stand: 2026-10-21. Ausschließlich offline und mit lokalen Protokollsimulatoren
getestet. Keine Hardware kontaktiert, keine Firmware/Dienste geändert und kein
RF-TX ausgelöst. Die vorhandene `config.local.toml` bleibt unverändert und läuft
weiter mit ihren bisherigen Schätzparametern in `simulate`.

## Quellen und bisherige Defaults

Geprüft wurde der tatsächliche Quellcode dieser Versionen:

- `openhop_core` `e07722ea96093752ac8b3c6772d653f8b68224bf`:
  [TCPLoRaRadio](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/hardware/tcp_radio.py),
  [Protokollkonstanten](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/hardware/protocol_constants.py).
- `openhop_modem` `9409c3b5f714ea8d74cf93b88cef27bdec0eb83c`:
  [main.cpp](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/src/main.cpp),
  [protocol.h](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/include/protocol.h).
  Maßgeblich: `applyConfig`, `processHostCommand`, `currentConfig`, `radioTxReady`,
  Boardprofil Heltec V3, `FW_VERSION_BASE=v1.4.0`, Suffix `heltec`.
- RadioLib Tag `7.7.0`, Commit `7b2adda3a55e8cc43be162114bcde3ed7adc815a`:
  [SX1262.cpp](https://github.com/jgromes/RadioLib/blob/7b2adda3a55e8cc43be162114bcde3ed7adc815a/src/modules/SX126x/SX1262.cpp),
  [SX126x_config.cpp](https://github.com/jgromes/RadioLib/blob/7b2adda3a55e8cc43be162114bcde3ed7adc815a/src/modules/SX126x/SX126x_config.cpp),
  [SX126x.h](https://github.com/jgromes/RadioLib/blob/7b2adda3a55e8cc43be162114bcde3ed7adc815a/src/modules/SX126x/SX126x.h).
  Die Modem-Builddatei fordert `^7.7.0`, keinen exakt fixierten Librarybuild.

Ein Versionsstring beweist weder diesen Commit noch die installierte RadioLib
oder die physische Boardvariante. Der Betreiber muss die Herkunft des eingesetzten
Firmwarebuilds und das Board unabhängig bestätigen. Andere Profile/Versionsstrings
sind vorerst gesperrt; eine Erweiterung benötigt eine neue Quellenprüfung.

| Parameter | Core-Konstruktor / Modem-Compiledefault | Bisheriges lokales Airtime-Profil |
|---|---:|---:|
| Frequenz | 869618000 Hz | nicht vorhanden |
| Bandbreite | 62500 Hz | 62500 Hz |
| SF | 8 | 8 |
| CR-Nenner | 8 | 8 |
| TX-Leistung | 22 dBm | nicht vorhanden |
| Syncword | 0x12 | nicht vorhanden |
| Preamble | **16 Symbole** | **8 Symbole** |

`TCPLoRaRadio.__init__` loggt seine eigenen Werte. Der originale Treiber sendet in
`begin` und `_reopen_socket` über `_apply_config_sync` tatsächlich SET_CONFIG.
Unser bisheriger `RxOnlyRadio` ersetzt diesen Hook jedoch durch ausschließlich
RX_START; auch `RepeaterRadio` erbte bis Sprint 2.1 diesen Ersatz. Die Defaultlogs
waren deshalb **keine Aussage über das angeschlossene Gerät**. Die lokalen
Airtimefelder wurden nur dem Dispatcher/Backend übergeben, nicht dem Treiber.

Neu erhalten Treiber und Airtimeberechnung dieselben expliziten `[radio]`-Werte.
In `observe`/`simulate` bleiben sie Sollwerte: weiterhin kein SET_CONFIG, GET_CONFIG
oder GET_VERSION. Ohne `[radio]` sind die alten Top-Level-Schätzfelder für diese
beiden Modi weiterhin erlaubt. Logs kennzeichnen dann `legacy_estimates` und
`configured=null`. Diese Kompatibilität ist keine Livefreigabe.

## TOML und zentrale Validierung

Vollständiges Beispiel: [config.example.toml](../config.example.toml).
`RFConfig` in [rf.py](../src/meshcore_repeater/rf.py) validiert unveränderliche
Eingaben. Alle sieben RF-Werte sowie `modem_profile` und `expected_firmware` sind
Pflichtfelder, sobald die Tabelle existiert. Es gibt keine ergänzten RF-Defaults.
Top-Level-SF/BW/CR/Preamble zusammen mit `[radio]` werden abgewiesen, auch bei
gleichen Werten. `[[radios]]` enthält weiterhin ausschließlich TCP-Endpunktdaten.

| Feld | Einheit / erlaubte Werte im geprüften Profil |
|---|---|
| `frequency_hz` | Integer 150000000..960000000; RadioLib-SX1262-Grenze, **keine** Zusicherung für Boardfilter, Antenne oder erlaubtes Band |
| `bandwidth_hz` | Integer aus 7800, 10400, 15600, 20800, 31250, 41700, 62500, 125000, 250000, 500000; diskrete RadioLib-Nennwerte |
| `spreading_factor` | Integer 5..12 |
| `coding_rate` | Integer 5..8, entsprechend 4/5..4/8; kein String/Bruch und kein Registerindex |
| `tx_power_dbm` | Integer −9..22; SX1262-Kommandoleistung, kein ERP/EIRP-Nachweis |
| `sync_word` | Integer 0..255, logisches 8-Bit-Syncword; `0x12` wird in SX1262-Registern `0x1424` |
| `preamble_length` | Integer 8..255 Symbole; bei SF5/6 mindestens 12 |
| `modem_profile` | Exakt `heltec_v3_sx1262`; andere Boards einschließlich externer PA vorerst nicht freigegeben |
| `expected_firmware` | Exakt `v1.4.0-heltec`; wird vor jeder Konfigurationsübertragung mit GET_VERSION verglichen |
| `allow_unverified_hardware` | Boolean, Standard `false`; Livebetrieb verlangt explizit `true` als Akzeptanz der fehlenden Hardware-Rücklesung |

Booleans als Zahlen, Floats, unbekannte Felder, Überläufe und nicht unterstützte
Bandbreiten werden abgewiesen. Keine Klemmung, Rundung oder Ersatzwerte im Host.
Die Firmware wandelt Hz allerdings in Float-MHz/kHz und der Chip quantisiert
Frequenzen; ein bytegleiches Echo beweist keine physikalische Hz-Genauigkeit.
RadioLib akzeptiert durch sein Bandbreiten-Mapping auch Zwischenwerte: Der Host
akzeptiert absichtlich nur die dokumentierten Nennwerte, um stille Umdeutung zu
vermeiden. Preamble-Mindestwerte sind eine konservative Empfangsanforderung aus
`SX126x.h` (8 Symbole bei SF7–12, 12 bei SF5–6), kein zusätzlicher Firmwarecheck.
CR4 wird trotz großzügiger Library-Eingangsprüfung nicht angeboten: unterstützt
werden die üblichen LoRa-Code-Raten 4/5..4/8, wie im bisherigen Airtimeprofil.

SF/BW-Kombinationen benötigen kein eigenes Host-LDRO-Feld: Die geprüfte Firmware
ruft `autoLDRO()` auf. Sie erzwingt außerdem expliziten Header, CRC an, IQ-Inversion
aus. Das sind dokumentierte feste Firmwareeigenschaften dieses Profils. Eine
abweichende Modulation der Gegenstelle bleibt Betreiberverantwortung.

## Wireformat und Aussagekraft der Antworten

Alle RF-Werte werden als 14 Bytes Little Endian `<IIBBbHB` übertragen:
Frequenz u32, Bandbreite u32, SF u8, CR u8, Leistung i8, Syncword u16, Preamble u8.
Die u16-Syncword-Schnittstelle wird von der Firmware an RadioLibs **u8**-Methode
weitergereicht. Deshalb würde `0x1424` still gekürzt; der Host weist es zurück.
Der Leistungsdeckel des Heltec-Profils ist 22 dBm. Höhere Werte würde die Firmware
klemmen und trotzdem den ursprünglichen Wert zurückmelden; der Host verhindert das.

| Kommando | Antwort | Aussage |
|---|---|---|
| AUTH `0x50`, optional; PING `0xff` | AUTH_OK / PONG | Authentifizierung/Erreichbarkeit; kein RF-Nachweis |
| GET_VERSION `0x70` | VERSION_RESP `0x71`, ASCII ohne NUL | Firmware-Selbstauskunft, keine Board-/Commit-Attestation |
| SET_CONFIG `0x10`, 14 Bytes | CONFIG_RESP `0x12`, exakt dieselben 14 Bytes | `applyConfig` hat alle Libraryaufrufe erfolgreich beendet; **applied** |
| GET_CONFIG `0x11` | CONFIG_RESP `0x12`, 14 Bytes | Echo von RAM-`currentConfig`; keine Register-Rücklesung |
| RX_START `0x31` | RX_STARTED `0x33`, leer | Empfang angefordert; ändert keine RF-Parameter |

`currentConfig` wird bereits **vor** `applyConfig` kopiert. Ein GET_CONFIG nach
fehlgeschlagenem SET_CONFIG könnte deshalb gewünschte Werte zeigen, obwohl der
Chip nur teilweise konfiguriert wurde. Deshalb ist ein passendes SET-ACK zwingend;
GET allein genügt niemals. `radioTxReady` wird in der geprüften Firmware vor dem
Anwenden gelöscht und erst nach allen erfolgreichen Libraryaufrufen gesetzt.
Bei Fehlern geht ERROR `0xfe` zurück. Der Host sperrt unabhängig davon ebenfalls TX.

**Keiner der sieben Parameter kann über diese Firmware vollständig aus dem Chip
zurückgelesen werden.** Auch STATUS und PONG schließen diese Lücke nicht. Ein
Hardware-/Messtechniknachweis bleibt extern. Ein Modem kann trotz korrektem Echo
falsche tatsächliche Frequenz, Ausgangsleistung oder andere physikalische Werte haben.

## Start, Diagnose und Reconnect

Voraussetzungen für Live: `mode="repeater"`, existierende sichere Identität,
`--enable-rf-tx`, vollständige gültige RF-Tabelle und ausdrücklich
`allow_unverified_hardware=true`. Fehlende Voraussetzungen scheitern **vor** jeder
Verbindung. `--check-config` prüft offline auch diese RF-Voraussetzungen für den
Repeatermodus, öffnet aber niemals eine Verbindung. Identitätsdatei und Firmware
werden durch diesen Offlinecheck nicht geprüft.

Ablauf nach AUTH/PING: GET_VERSION → exakter Versionsvergleich → SET_CONFIG →
exaktes SET-ACK → GET_CONFIG → exaktes Echo → RX_START → leeres RX_STARTED.
Erst dann `rf_ready=true`. Jeder Schritt hat ein Zeitlimit; ERROR, falsche Werte,
abweichende Antwortlänge, Timeout oder Verbindungsfehler sperren TX. Misslungene
Erstprüfung beendet den CLI-Start mit Cleanup, trotz des upstream-seitigen
„deferred init“-Verhaltens. RX während der RF-Prüfung bleibt als Empfangslog erhalten,
wird aber mit `policy_blocked` / `rf_configuration_in_progress` von der Weiterleitung
ausgeschlossen, weil seine Zuordnung zu alten/neuen Funkparametern nicht sicher ist.
Der Sperrgrund wird beim Empfang eingefroren und gilt auch für erst nach Ende der
Prüfung ausgeführte Callbacks.

`rf_state` auf stdout (auch bei `format="human"` strukturiert) enthält Zeit,
Radio-ID, Verbindungsgeneration, `configured`, `applied`, `verified`,
`hardware_state`, `rf_ready`, `reason` und bei Liveprüfungen die bestätigte
Firmwarekennung. `configured` sind Sollwerte; `applied` wird erst nach passendem
SET-ACK gesetzt; `verified` bleibt **null**, `hardware_state` bleibt **unknown**.
Bei Verbindungsabbruch wird auch `applied` für die neue Generation gelöscht.
Ein vor GET-Mismatch bereits gesetztes `applied` dokumentiert nur das frühere
SET-ACK, keine Freigabe: `rf_ready=false` und der Fehlergrund sind maßgeblich.
Unbekannte Antwortbytes werden nicht ins Log übernommen.

Typische Gründe: `checking`, `firmware_apply_acknowledged`,
`firmware_confirmed_hardware_unverified`, `unexpected_modem_firmware`,
`set_config_ack_mismatch`, `get_config_echo_mismatch`, `invalid_rx_start_ack`,
`modem_rejected_rf_command`, `rf_response_timeout`, `rf_transport_error`,
`rf_connection_changed`, `radio_stopping`, `connection_closed`. RX-only meldet `rx_only_no_configuration_sent`.

Bei Abbruch werden Empfangsbereitschaft, RF-Freigabe und CAD-Freigabe gelöscht;
wartende Forwards der alten Generation werden verworfen. Der Upstream reconnectet
mit Backoff. **Jeder** Reconnect wiederholt Versionsprüfung und vollständiges
Anwenden/Echo; keine ungeprüfte Übernahme von Modemdefaults. Bei Fehlern bleibt
TX gesperrt, weitere Verbindungsversuche sind möglich. Nach erfolgreicher erneuter
Prüfung darf derselbe ausdrücklich gestartete Liveprozess wieder senden. Shutdown
löscht die Bedienerfreigabe; auch ein noch laufender Connect kann danach nicht
mehr konfigurieren oder senden. RX_START nach TX verändert keine RF-Werte.

Die zusätzliche Socket-Allowlist lässt Konfigurationskommandos nur während des
internen Handshakes und nur für dessen exakten Frame durch. Laufende Änderungen
über die Core-Setter, RESET, beliebige SET_CONFIG und verkettete Frames bleiben
verboten. CAD/TX prüfen die RF-Freigabe nochmals unmittelbar vor dem Socketwrite;
CAD muss weiterhin frei sein und zur aktuellen Verbindung gehören.

## Erster kontrollierter Live-TX und verbleibende Grenzen

1. Freies, ausschließlich für diesen Test zugeordnetes Heltec-V3-Labormodem und
   unabhängig betriebenes MeshCore-Gerät bestimmen. Firmwarebuild/Boardvariante,
   Antenne, Einsatzland und Testnetzparameter anhand vorhandener Unterlagen prüfen.
2. Eine eigene Testkonfiguration erstellen; bestehende lokale Datei nicht
   überschreiben. `[radio]` vollständig aus den bestätigten Testwerten füllen.
   Werte aus dem Beispiel sind **keine** allgemeine Funkfreigabe.
3. Observe/Simulate zuerst; dort ist die Soll-/Ist-Übereinstimmung weiterhin extern
   zu bestätigen, weil diese Modi keinerlei RF-Konfiguration abfragen oder schreiben.
4. Fehlende Hardware-Rücklesung bewusst akzeptieren; erst dann in der Testdatei
   `allow_unverified_hardware=true`, `mode="repeater"` setzen und offline prüfen.
5. Nach erfolgreicher Checkliste manuell mit `--enable-rf-tx` starten. **Dieser Start
   wendet die gewünschten RF-Werte auf dem Labormodem aktiv an.** Er ist daher nur
   für das ausdrücklich freigegebene Testmodem vorgesehen. Zweites Modem, produktive
   Geräte, Firmware und Dienste bleiben unberührt.
6. `firmware_confirmed_hardware_unverified` abwarten, eine kurze kontrollierte
   Nachricht auslösen, CAD/TX_DONE/RX- und Gegenstellendiagnose prüfen, beenden.
   Bereits laufendes Modem-TX ist nicht rückrufbar. Keine automatische Rücksetzung
   der Modemparameter beim Shutdown; kein automatischer Live-Neustart.

Der Start selbst erzeugt keine LoRa-Nachricht; empfangener Verkehr kann nach der
Prüfung sofort Forwarding auslösen. Daher gelten Isolation, Airtimebegrenzung und
Abbruchkriterien aus [hardware-test.md](hardware-test.md) und
[live-tx-readiness.md](live-tx-readiness.md) weiterhin.

**Bewertung:** Für den dokumentierten Profilumfang ist ein bewusst freigegebener,
begrenzter Liveversuch softwareseitig vorbereitet. Noch keine Freigabe für den
konkreten Aufbau: installierter Build, Board-RF-Variante, Gegenstelle, Antenne und
örtliche Bedingungen wurden nicht geprüft. Keine Firmwareänderung nötig, aber
eine echte vollständige Hardwareverifikation ist mit dieser Firmware unmöglich.
Wer diese als zwingende Voraussetzung benötigt, muss `allow_unverified_hardware`
auf `false` lassen; dann bleibt Livebetrieb gesperrt.

Die Versionskennung ist nicht authentisiert, TCP bietet hier keine TLS-Absicherung.
Parallele fremde Modemclients können Einstellungen ändern; es gibt weder eine
exklusive Firmwarelease noch kontinuierliche Registerkontrolle. Nur ein exklusives
Labormodem im vertrauenswürdigen Netz ist vom Testumfang erfasst. Weitere Boards,
Firmwarestände, Messgenauigkeit, PA-/Antennenverhalten und Dauerbetrieb sind offen.

## Lokale Tests

Neue Tests: [test_rf.py](../tests/test_rf.py). Geprüft werden Pflichtfelder,
Integer-/Enum-/Wiregrenzen, SF5/6-Preamble, alle 80 unterstützten SF/BW-Paare,
bytegenaue Übergabe, unveränderte RX-only-Sperren, Firmware-/ACK-/Echo-/ERROR-/
Timeoutfehler, fehlende Hardwareverifikation, Offline-Freigabegates, Cleanup und
Reconnect mit zwischenzeitlich falscher Firmwarekennung. Bestehende Routing-,
Identitäts-, Dedup-, Timing- und TX-Validierungstests bleiben erhalten.

Abschließendes Ergebnis: **364 Projekttests bestanden** (140 zusätzliche Fälle
gegenüber Sprint 2.1), **192 unveränderte relevante Upstream-Tests bestanden**.
Python 3.13.5, Linux; Gesamtlauf 20,33 s, Upstream-Auswahl 3,95 s. Keine echten
Modems angesprochen. Zusätzlich sind `--check-config` für die Beispielkonfiguration
(observe) und die unveränderte lokale Konfiguration (simulate) erfolgreich; beide
Aufrufe rein offline. `git diff --check` ohne Befund.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -o addopts= -q \
  .research/openhop_core/tests/test_client_repeat.py \
  .research/openhop_core/tests/test_packet_path_and_hash.py \
  .research/openhop_core/tests/test_identity.py \
  .research/openhop_core/tests/test_tx_budget.py \
  .research/openhop_core/tests/test_flood_rx_delay.py \
  .research/openhop_core/tests/test_tx_lock_ack_scope.py \
  .research/openhop_core/tests/test_transit_direct_delivery.py \
  .research/openhop_core/tests/test_modem_lbt.py
```

Die zusätzlichen Sockettests prüfen auch direkte Handshake-Helfer gegen TX-Bypass,
Verbindungswechsel/Shutdown während der Prüfung und verzögerte RX-Callbacks: Empfang
bleibt sichtbar, Forwarding bleibt für die während der Prüfung empfangenen Pakete
gesperrt. Die Upstream-Auswahl setzt den oben fixierten lokalen Quellencheckout
voraus und ist nicht Teil des normalen Projekt-Testpfads.
