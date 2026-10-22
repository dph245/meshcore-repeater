# TX-Scheduler: lange Wartezeit und fehlender TRACE-Abschluss

> Aktualisierung Sprint 3e: Die nachfolgend dokumentierte Pending-Dedup-Lücke ist
> für Flood-Forwarding inzwischen durch instanzgebundene Reservierungen behoben.
> Dazu kommen Self-in-Path und ein begrenzter Cache erfolgreicher Flood-TX.
> [Details und aktuelle Tests](flood-loop-prevention.md). Andere Queue-/Altersbefunde
> bleiben bestehen; die folgenden Reproduktionen beschreiben den damaligen Stand.


Untersuchung begonnen am 2026-10-21, abschließend geprüft am 2026-10-22,
ausschließlich anhand von Code und lokalen Tests.
Keine laufenden Dienste geändert, keine Hardware kontaktiert, keine Funkübertragung.
Der vollständige Live-Log liegt nicht vor; ausgewertet wurden die drei PATH-Zeiten
und der TRACE-Empfang aus dem Auftrag. Die lokale Konfiguration wurde nur gelesen:
`repeater`, SF8, BW62500, CR8, Preamble32, Budgetfaktor99, RX-Delaybasis0.
Sie wurde nicht geändert und kein Prozess neu gestartet.

## Wahrscheinlichste Ursache und belastbare Grenzen

**Budgetstau mit unbegrenzt wartenden Forwarding-Tasks ist die wahrscheinlichste
Ursache.** Der Jitter von 64 ms ist nur die erste Wartephase. Danach können
Airtimebudget und TX-Lock den Aufruf wesentlich länger verzögern. Eine Altersgrenze,
eine begrenzte Forwardingqueue oder TRACE-Priorität existieren in diesem Pfad nicht.

| Beobachtung | Bedeutung |
|---|---|
| PATH RX 21:40:30.307777 UTC | Empfangszeit im Host-RX-Thread |
| PATH `tx_started_at` 21:46:36.206993 | Eintritt in den Backend-Sendabschnitt, **365,899216 s nach RX** |
| PATH `tx_completed_at` 21:46:37.983658 | Rückkehr des Treiber-Sendaufrufs, **1,776665 s nach Backendstart** |
| TRACE RX 21:46:37.209353 | Innerhalb dieses PATH-Backendintervalls, 0,774305 s vor dessen Ende |

Damit liegt die lange PATH-Verzögerung **vor** dessen eigenem CAD-/Modem-Sendaufruf.
Ein einzelner langsamer PATH-TX_DONE erklärt sie nicht. Ältere andere Sendungen,
Budgetwartezeiten und Eventloop-/Logausgabeverzögerungen sind mögliche Anteile.
Die alten Logs trennen diese nicht. Auch UTC-Uhrkorrekturen lassen sich mit dem
Ausschnitt nicht ausschließen; die neuen Dauern verwenden deshalb monotone Zeit.
Die konkrete Zusammensetzung der 365,899216 s ist noch **nicht bewiesen**.

Der TRACE kann hinter dem aktiven PATH warten und anschließend erneut am Budget
scheitern. Das fehlende Abschlussereignis im Ausschnitt beweist weder einen
Deadlock noch einen verlorenen TRACE. Ohne spätere Ereignisse derselben `rx_id`
ist sein endgültiges Ergebnis unbekannt.

## Geprüfte Quellen

Installierter Dispatcher und TCP-Treiber wurden byteweise mit dem lokalen Checkout
verglichen: identisch. Fixierter Core-Commit:
`e07722ea96093752ac8b3c6772d653f8b68224bf`.

- [Dispatcher: Taskanlage, Zeile 681](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py#L681)
- [Budgetkonstanten, Zeile 47](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py#L47)
- [Budgetberechnung und Wartepfad, Zeilen 774–870](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py#L774)
- [Jitter und Sendefunnel, Zeilen 1020–1100](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py#L1020)
- [Send unter Lock und Budgetabbuchung, Zeilen 1170–1220](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py#L1170)
- [TCP-Send/CAD/Antwort/RX-Wiederaufnahme, Zeilen 273–407](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/hardware/tcp_radio.py#L273)
- [TCP-Kommando-Lock und Antworttimeout, Zeilen 986–1028](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/hardware/tcp_radio.py#L986)
- [Duplikatfilter und 30-s-Fenster](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/packet_filter.py#L26)
- Lokaler Adapter: [repeater.py](../src/meshcore_repeater/repeater.py),
  [radio.py](../src/meshcore_repeater/radio.py),
  [Diagnosekontext](../src/meshcore_repeater/diagnostics.py).

## 1. Was die „Queue“ tatsächlich ist

Pro Forward erstellt der Core einen eigenen `asyncio.Task` für
`_client_repeat_transmit`. Es gibt hier keine explizite begrenzte FIFO mit
Prioritäten oder Ablaufzeiten. Der Task schläft zunächst den Jitter und ruft dann
`send_packet(wait_for_ack=False)` auf. Dort gilt:

1. `_await_tx_budget` wartet außerhalb des TX-Locks auf Budget.
2. Der Task wartet auf `_tx_lock`.
3. Unter dem Lock wird die Budgetzulassung **erneut** geprüft.
4. Hat zwischenzeitlich ein anderer Sender Budget verbraucht, gibt der Task den
   Lock frei und beginnt wieder mit der Budgetwartephase.
5. Bei Zulassung hält `_transmit_locked` den Lock über den gesamten Backendaufruf.
   Erst nach erfolgreicher Rückgabe wird geschätzte Airtime abgebucht.

Ein Lock ist für seine wartenden Acquire-Aufrufe geordnet; daraus folgt aber keine
RX-FIFO für diesen mehrstufigen Ablauf. Jitter, unabhängige Budgetsleeps und erneute
Zulassungsversuche verändern die Reihenfolge. Es gibt weder TRACE-Vorrang noch
nachgewiesene maximale Wartezeit pro Auftrag. Ein alter **Budgetwartender** hält
kein Lock; alte **aktive Sender/Lockwartende** können neue Aufträge verzögern und
Budget verbrauchen. Unter anhaltender Überlast ist sehr lange Wartezeit möglich.

## 2. Warum Minutenwartezeiten plausibel sind

Für Faktor99 ist die Nachfüllrate `1 / (1 + 99) = 0,01`, also **10 ms Airtime pro
Sekunde**. Das Startguthaben beträgt 36.000 ms geschätzte Airtime. Der Budgetcheck
fordert nicht die Airtime des konkreten kurzen TRACE, sondern die Hälfte der
Schätzung eines **255-Byte-Pakets**:

```
SF8 / BW62500 / CR8 / Preamble32:
est_airtime(255) = 2311,168 ms
Zulassungsreserve = 1155,584 ms
Wartezeit aus leerem Bucket = 1155,584 / 10 = 115,5584 s
```

Ein kurzes Paket darf also trotz geringer eigener Airtime erst oberhalb dieser
Reserve starten. Nach einer anderen Sendung kann dieselbe Reserve erneut fehlen.
Mehrere solche Wartephasen plus Lockwartezeit erklären Größenordnungen von sechs
Minuten, ohne dass der Jitter falsch berechnet wird. Ein Regressionsfall bestätigt
115,5584 s mit virtueller Zeit im **Original-Budgetpfad**. Ein separater Test
bestätigt, dass ein 366 s alter wartender Auftrag tatsächlich noch ausgeführt wird.
Letzterer belegt fehlende Ablaufpolitik, nicht die genaue Ursache des Livefalls.

Die Abbuchung nutzt geschätzte Paketairtime, nicht die in TX_DONE gemessene Airtime.
Ohne Bestätigung erfolgt keine Abbuchung, auch wenn eine RF-Aussendung tatsächlich
stattgefunden haben könnte. Diese vorhandene Einschränkung wurde nicht verändert.

## 3. Serialisierung, Busy und Reconnect

Die regulären Dispatcher-Sendaufrufe sind durch `_tx_lock` serialisiert. Der
TCP-Treiber besitzt zusätzlich einen Sendelock und einen Kommandolock. Der
Dispatcher-Lock umfasst CAD/Backoff, TX_REQUEST/TX_DONE und den anschließenden
RX_START/RX_STARTED-Austausch. Es können also mehrere Tasks existieren, aber nur
einer gleichzeitig diesen Sendepfad ausführen. Für Forwards ist Mesh-ACK-Warten
ausgeschaltet; der allgemeine Core wartet auf ACKs außerdem außerhalb des TX-Locks.

Host-LBT hat im fixierten Treiber standardmäßig vier Sekunden Budget. Die
Antworttimeouts sind bis zu zehn Sekunden für TX_DONE und zwei für RX_STARTED.
Der Kommandotimeout beginnt erst **nach** Erwerb des Kommandolocks; Lockwartezeit
ist damit nicht in dieser Grenze enthalten. Auch Schedulerlatenz, Socketwrites
und bereits laufende Kommandos verhindern eine pauschale harte Gesamtdauergrenze.
Heartbeatkommandos teilen denselben Kommandolock.

Der Core versucht nach erschöpftem CAD-Budget teilweise „forced TX“. Unser
bestehender Adapter blockiert das ohne gültige CAD-Freigabe an der Socketgrenze.
Nach einem Modem-Busy darf auch der Core-Retry ohne neue CAD-Freigabe nicht senden.
Die getesteten Busy-/Timeoutpfade geben Locks frei; es gibt keinen belegten
permanenten Busy-Deadlock. Viele solche Versuche können trotzdem alle folgenden
Aufträge seriell verzögern. Ein beliebig hängendes Backend hat außerhalb seiner
eigenen Timeouts keinen zusätzlichen Dispatcher-Watchdog.

**Reconnect:** Eine neue Verbindungsgeneration sperrt alte Aufträge spätestens
im Backend vor RF-TX. Ein bereits schlafender Budgettask wird aber nicht sofort
gecancelt. Er kann bis zur Budgetzulassung weiter Speicher und später kurz
Zulassungs-/Lockarbeit beanspruchen, bevor `tx_cancelled` erscheint. Die neue
Diagnose ändert dieses Verhalten nicht. **Shutdown:** Die verwalteten Tasks werden
gecancelt und eingesammelt; dafür muss der Budgettimeout nicht ablaufen.

## 4. Noch ein Rückstauverstärker: Dedup ist keine Pending-Queue-Sperre

Der RX-Filter behält eine Kennung 30 Sekunden. Läuft dieses Fenster ab, während
sein Forward noch wartet, kann ein neuer RX mit derselben Kennung und anderem
Pfad einen weiteren Task erzeugen. Es gibt keinen separaten Pending-Index.
`_transmit_locked` markiert die Kennung vor dem Senden erneut als gesehen, prüft
aber nicht, ob ein anderer **schon eingeplanter** Forward sie inzwischen gesendet
hat. Zwei wartende Exemplare können deshalb später beide ausgeführt werden.
Dieser Fall ist jetzt explizit reproduziert und als bestehende Grenze dokumentiert.
Das RX-Dedupfenster darf daraus nicht ohne Protokoll-/Policyentscheidung geändert
werden; ein Pending-Index wäre eine separate Schedulermaßnahme.

## 5. Zeitstempel und neue Diagnosen

Die bisherigen Felder bleiben kompatibel:

- `tx_started_at`: Zeitpunkt im Backend kurz vor `await radio.send(...)`; **kein
  physikalischer Funkstart**. Bei Simulation vor der simulierten Airtime.
- `tx_completed_at`: Rückkehr dieses Await, erst nach TX_DONE **und** anschließendem
  RX_START-Versuch. **Kein exakter TX_DONE-Empfangszeitpunkt**, kein Empfangsnachweis
  des entfernten MeshCore-Geräts. Die bisherige umgangssprachliche „TX-Bestätigung“
  muss entsprechend eingeordnet werden.

Neue Ereignisse werden über `rx_id`, ursprüngliche MeshCore-ID und RX-Rohhash
zugeordnet; keine Nutzdaten, Schlüssel oder Tokens werden geloggt:

| Ereignis/Feld | Definition |
|---|---|
| `tx_scheduled.scheduled_at` | Zeitpunkt der Jitterwahl |
| `planned_tx_at` | Jitterwahl + Jitter; früheste geplante Bereitschaft, **keine reservierte RF-Sendezeit** |
| `tx_admission_wait` | Eintritt in den Core-Sendefunnel nach Jitter |
| `tx_budget_wait` | Tatsächlich positiver Rückgabewert des originalen Budgetchecks, einschließlich eventueller erneuter Prüfung unter Lock |
| `budget_delay_ms`, `budget_available_ms`, `tx_lock_locked` | Budgetprognose, Budgetstand und Lockzustand an diesem Check; Prognose kann durch konkurrierende Sender überholt werden |
| `tx_admitted` | Eintritt in `_transmit_locked`, nach erfolgreicher Zulassung und Lockerwerb |
| `queue_wait_ms` | Monotone Dauer von Jitterwahl bis Zulassung, **einschließlich Jitter** |
| `admission_wait_ms` | Dauer vom Eintritt in `send_packet` bis Zulassung, ohne vorausgehenden Jitter |
| `budget_wait_ms` | Summe der tatsächlich durchlaufenen `_await_tx_budget`-Aufrufe einschließlich deren kleinem Ausführungsaufwand |
| `lock_and_admission_overhead_ms` | Rest von admission minus budget; Lockwartezeit **plus** übriger Ausführungs-/Schedulingaufwand, keine behauptete reine Lockmessung |
| `forward_queue_depth` | Gestartete, noch nicht beendete Forwarding-Tasks **einschließlich aktuellem Auftrag und aktivem TX**; keine privaten asyncio-Lockinternals |
| `tx_backend_called.backend_called_at` | Sofortiges Log vor Backend-Send/Sleep; sichtbar auch wenn später noch kein Abschluss vorhanden ist |
| `tx_request_written.tx_request_written_at` | Hostzeit direkt nach erfolgreichem Socketwrite des TX_REQUEST; noch kein Nachweis für Aussendung oder Modemannahme |
| `tx_modem_response` | Rückkehr/Abbruch des Await für CAD, TX oder RX_START im Sendekontext |
| `command`, `expected_response`, `response_received`, `response_length` | Kommando und erwartete Antwortcodes sowie Vorliegen/Länge einer Antwort, keine Rohantwortbytes |
| `modem_error_code` | Für TX der vom Core gespeicherte Fehlercode, sonst null; keine erfundene Ursache bei fehlender Antwort |
| `command_exception` | Nur Exceptionklasse, z.B. `TxBlockedError` oder `CancelledError`, sonst null |
| `modem_response_at`, `command_elapsed_ms` | Hostzeit bei Await-Ende und monotone Dauer **einschließlich Kommandolockwartezeit**, nicht exakte RX-Thread-Empfangszeit |
| `tx_result.backend_elapsed_ms` | Gesamter Backendaufruf, einschließlich CAD und RX-Wiederaufnahme |
| `tx_result.modem_response` | `driver_returned_metadata`, `driver_returned_no_metadata` oder `not_applicable_simulation` |
| `airtime_ms`, `lbt_attempts`, `lbt_backoff_delays_ms`, `lbt_channel_busy` | Nur die vom Treiber tatsächlich gelieferten bekannten Metadaten |

Bei `response_received=false` ohne Fehlercode bleiben Timeout, Verbindungsfehler
und andere fehlende Antwortursachen auf dieser API-Ebene ununterschieden. Ein
RX_STARTED-Timeout kann trotz vorherigem TX_DONE einen erfolgreichen TX-Rückgabewert
haben; die neuen getrennten Antwortereignisse machen das sichtbar.

Die Queuewerte im abschließenden TX-Record sind der **Zulassungssnapshot**, keine
Tiefenmessung nach dem TX-Ende. Noch nicht gestartete `create_task`-Callbacks und
RX-Verarbeitungstasks zählen nicht dazu. UTC-Zeitpunkte dienen zur Korrelation;
Wartedauern beruhen auf monotoner Zeit und sind robust gegen UTC-Korrekturen.

Die Hooks delegieren die ursprüngliche Jitterwahl, Budgetrechnung, Sleep-Schleife,
Lockverwaltung und Modemkommunikation. Kein zusätzlicher budgetverändernder Check,
keine Änderung an Timingwerten, Prioritäten oder Paketdaten. Mehr Logereignisse
verursachen allerdings zusätzlichen Ausgabeaufwand; blockierendes stdout bleibt
wie bisher ein mögliches Eventloop-Problem.

## 6. Umgang mit veralteten Aufträgen

Für längerfristigen Betrieb unter Last sollte die Menge und Lebensdauer wartender
Forwards begrenzt werden. Besonders TRACE und mehrfach eingeplante Kennungen
verlieren bei Minutenverzögerungen ihren diagnostischen Nutzen. Eine allgemeine
MeshCore-TTL für diesen Hostpfad ist im geprüften Code aber nicht vorhanden.
Daher wurde **keine willkürliche Altersgrenze oder Priorisierung eingebaut**.

Ein separater, gezielter Folgeschritt sollte festlegen:

1. Begrenzte Pending-Kapazität und ausdrücklich dokumentierte Überlastentscheidung.
2. Konfigurierbare maximale Forwardingdauer mit eigener Logentscheidung, unabhängig
   vom Protokoll-Hoplimit; optional pakettypspezifisch erst nach fachlicher Klärung.
3. Sofortige Entfernung veralteter Verbindungsgenerationen statt Budgetwartezeit.
4. Pending-Dedup nach stabiler Kennung, ohne RX-Beobachtungen zu unterdrücken.

Ein TRACE-Vorrang allein beseitigt keine Kapazitätsüberlast und kann andere Typen
verhungern lassen. Budgetfaktor, Reserve oder Jitter blind zu reduzieren wäre
keine begründete Reparatur und könnte Airtimevorgaben verletzen.

## Regressionen und nächster Nachweis

[test_tx_scheduler.py](../tests/test_tx_scheduler.py) reproduziert mit Original-Core
und kontrollierter Zeit: 115,5584-s-Budgetreserve ohne gehaltenen TX-Lock,
366-s-Auftrag ohne Verfall, aktiver älterer Forward vor neuem TRACE bei maximal
einem gleichzeitigen Backendaufruf, Reconnect-/Shutdownverhalten wartender Tasks,
Dedupablauf mit zwei Pending-Exemplaren, Freigabe der Locks nach Busy, fehlende
Modemantwort und Zuordnung von Socketwrite/Antwort zur ursprünglichen RX-ID.
Tests benutzen ausschließlich Speicher-Mocks; der übrige Gesamtlauf zusätzlich
Loopback-Protokollsimulatoren. Kein Upstream-Code geändert.

Abschließendes Ergebnis am 2026-10-22: **373 Projekttests bestanden** (20,13 s),
darunter **neun neue Schedulerregressionen**. Zusätzlich **192 unveränderte
Upstream-Tests bestanden** (3,98 s): client_repeat, packet_path_and_hash, identity,
tx_budget, flood_rx_delay, tx_lock_ack_scope, transit_direct_delivery und modem_lbt.
`git diff --check` ohne Befund.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -q tests/test_tx_scheduler.py
```

Weder Queuepolitik noch Upstream-Timingwerte wurden geändert. Begrenzung,
Verfallsentscheidung und Pending-Dedup bleiben ausdrücklich offene Folgeschritte;
diese Untersuchung liefert Diagnose und Regressionen, keine Überlastreparatur.

Für den konkreten PATH/TRACE-Fall sind im nächsten **bewusst gestarteten** Betrieb
alle Ereignisse einer `rx_id` zusammenzuführen. Wiederholte `tx_budget_wait`-Events
belegen Budgetstau; hohe Differenz `admission_wait_ms - budget_wait_ms` zeigt
Lock-/Schedulinganteile. `tx_backend_called` ohne TX_REQUEST deutet auf Wartezeit
vor dem Socketwrite, etwa CAD. TX_REQUEST ohne positive Antwort bleibt unbestätigt.
Ein `tx_cancelled`/`tx_failed` ist ein Abschluss ohne erfolgreiche Weiterleitung.
Diese Änderungen wurden nicht in den laufenden Prozess geladen.
