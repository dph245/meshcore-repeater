# Multi-Repeater-BTS: unabhängige Funkprofile und optionale RF-Bridges

Stand: 2026-10-22. **Architekturentwurf, keine Implementierung und keine neue
Konfigurationssyntax.** Die vorhandene Single-Radio-Anwendung, ihre TX-Sperren,
Identität und lokale TOML bleiben unverändert. Kein Modem wurde angesprochen,
kein Dienst geändert. Multi-Radio und Bridging werden erst in späteren Sprints
implementiert; Sprint 3 bereitet die Routing-Policies dafür vor.

## Architekturentscheidung

Physisches Modem, logischer Repeater und Funknetz sind getrennte Objekte:

| Objekt | Verantwortlichkeit |
|---|---|
| RadioEndpoint | Ein exklusiv besessenes TCP-Modem, eigenes RF-Profil, Firmwareprüfung, Modus/Freigabe, Verbindungsgeneration, CAD/LBT und RX/TX-Metriken |
| RepeaterInstance | Eine persistente MeshCore-Identität, eigener Routing-/Dedupkontext, zugeordnete Radios; keine implizite Verbindung zu anderen Instanzen |
| RFDomain | Administrativ benanntes Funknetz; RF-Kompatibilität und Region-/Scope-Zulassung getrennt definieren |
| BridgePolicy | Explizite gerichtete Erlaubnis von Ingress-Domain/-Radio zu Egress-Domain/-Radio, Paket-/Scope-/Identitätsregeln und Alters-/Lastgrenzen |
| TxCoordinator | Begrenzte Auftragsverwaltung, eindeutiger Egress, Budgetreservierung und Koordination benachbarter Funkköpfe |
| AirtimeGroup / InterferenceGroup | Gemeinsames Sendezeitkonto bzw. physikalischer Koordinationsbereich; unterschiedliche, gegebenenfalls überlappende Zuordnungen |

Das sind Entwurfsnamen, keine bereits verfügbaren Pythonklassen oder TOML-Felder.
Ein Modem besitzt genau einen Transport- und TX-Verantwortlichen. Mehrere Instanzen
dürfen es nicht gleichzeitig öffnen. Identität gehört zur Repeaterinstanz, nicht
zum RF-Profil. Verschiedene Frequenzen allein definieren weder Identität noch Scope;
auch gleiche Frequenz/Modulation bedeutet nicht automatisch dasselbe freigegebene Netz.

| Langfristige Variante | Identitäten / Verarbeitung | Trennung und Weiterleitung |
|---|---|---|
| Mehrere unabhängige Repeater, je ein Radio | Je Instanz eigene Schlüsseldatei, Dispatcher, Seen-/Pending-Zustände | Standard: vollständig getrennte Routingdomänen; keine interne Paketübergabe |
| Ein Repeater mit mehreren Radios | Eine Identität und ein logischer Routing-/Seen-Kontext; mehrere Endpoints | Egress explizit festlegen. Diversity innerhalb derselben Domain möglich; unterschiedliche Domains bleiben ohne BridgePolicy getrennt |
| Optionale RF-Bridge | Zunächst bevorzugt innerhalb einer gemeinsamen Repeateridentität | Explizite gerichtete Bridgekanten; bidirektional bedeutet zwei unabhängig geprüfte Richtungen, keine automatische Vollvermaschung |

Gleiche Identität ist **keine** Bridgefreigabe. Gleiches RF-Profil ist ebenfalls
keine Bridgefreigabe. Ohne aktive Kante dürfen Pakete nicht auf ein anderes Netz
wechseln. Ein ausgefallenes Egress wird nicht heimlich durch ein anderes Radio
oder einen anderen Scope ersetzt. Bei mehreren Radios ist ein impliziter
„erstes/default Radio“-Fallback für Forwarding verboten.

## Tatsächliche Upstream-Bausteine und ihre Grenzen

Geprüft: `openhop_core` Commit `e07722ea96093752ac8b3c6772d653f8b68224bf` im lokalen
Quellencheckout; keine Behauptung über neuere oder andere Branches.

| Quelle / konkrete API | Vorhanden | Nicht dadurch gelöst |
|---|---|---|
| [RFFabric](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/rf_fabric/fabric.py): `register_radio`, `resolve_tx_radio_id`, `send` | N Endpoints, eindeutige IDs, explizites `radio_id`, optionaler bytesbasierter Selector; TX-Ergebnis mit Radio-ID | Kein Routing, Fanout, Bridgegraph, Schleifenschutz, Budget- oder Interferenzkoordinator. Selector kennt nur Bytes, keinen vollständigen Ingress-/Policykontext. Rückgabe `None` fällt auf Default zurück |
| [RFIngress / RadioReception](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/rf_fabric/models.py) | Eigene Radio-ID und Metadaten pro physischem RX | Kein Pending-/Sent-Cache oder Alters-/Identitätsmodell. Der normale Fabricpfad erzeugt ein Ereignis je RX |
| [FabricRadio](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/rf_fabric/fabric_radio.py) | Adapter für das bisherige Radiointerface, Legacy-RX und strukturierter Ingress, expliziter TX | Keine fertige sicherheitsgeprüfte Einbindung unserer Radioadapter; kein nachgewiesenes RF-Readiness durch `begin()` allein |
| [Dispatcher](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/node/dispatcher.py): `_on_packet_received`, `_build_client_repeat_forward`, `send_packet` | Ingress-ID wird vor Taskanlage erfasst; ein Seen-Filter; explizites TX-`radio_id`; Original-Forwardbuilder | Eine `local_identity`, ein Budget und ein TX-Lock. Automatischer Repeat ruft `send_packet` ohne Egress-ID auf. Keine automatische Multi-Radio-Verteilung |
| [CompanionBridge](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/companion/companion_bridge.py): Konstruktor, `process_received_packet`, `_send_packet` | Repeaterintegrierter Companion mit übergebener `LocalIdentity` und `packet_injector`; Host verwaltet Radio/Dispatcher | **Keine RF-zu-RF-Bridge.** Die Klasse verbindet Companion-Dienste mit einem Host, keine zwei Funknetze |
| [RegionMap](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/region_map.py): `find_match`, `capture_recv_region` | Transportcode-Abgleich und Reply-Scope-Helfer; `REGION_DENY_FLOOD` | Keine vollständige Egress-Bridge-ACL. `REGION_DENY_DIRECT` ist ausdrücklich reserviert. Reply-Scope-Capture ist kein Forwardingfreigabenachweis |

`RFFabric.arm()` bindet RX-Callbacks. **Es ist keine RF-TX-Freigabe.**
`RFIngress`-Subscriber werden synchron aufgerufen; ein zurückgegebenes Awaitable
wird nicht automatisch ausgeführt. Strukturierte und Legacy-Abonnements dürfen
nicht dieselbe Routingverarbeitung doppelt auslösen.

Ein besonders relevanter Konflikt für unabhängige Funkprofile:
`FabricRadio.__getattr__` → `RFFabric.__getattr__` reicht Attribute vom Default-Radio
durch. Der Dispatcher benutzt diese SF/BW/CR/Preamble-Attribute in
`_tx_est_airtime_ms`, Jitter und Budgetprüfung. Für TX auf einem abweichenden Radio
wäre diese Schätzung falsch. **Fabric nur unter den bestehenden Dispatcher zu
schieben reicht deshalb nicht aus.** Egress muss vor egressabhängiger
Airtimeberechnung feststehen. Empfängerabhängige RX-Qualitätsverzögerung muss dagegen
das Ingress-Profil verwenden. Kein mehrfach angewendetes Budget durch gleichzeitige
alte globale und neue per-Radio-Zulassung ohne klaren Zuständigkeitsvertrag.

Vorhandene Upstream-Testbelege: `tests/test_rf_fabric_phase1.py` und
`tests/test_rf_fabric_phase2.py` prüfen Registrierung, RX-IDs, TX-Auswahl und
Dispatcherintegration; `tests/test_companion_bridge.py` prüft Companionfunktionen.
Diese sind keine Nachweise für eine sichere RF-Netzbridge oder unterschiedliche
RF-Budgets. Die aktuelle Scheduleranalyse bleibt zusätzlich maßgeblich:
[tx-scheduler-analysis.md](tx-scheduler-analysis.md).

## Setzen die vorhandenen Funktionen eine gemeinsame Identität voraus?

**Fabric selbst kennt keine MeshCore-Identität und erzwingt keine gemeinsame.**
Der übliche Aufbau aus einem Dispatcher über Fabric hat aber genau eine
`local_identity`. Sein Forwardbuilder hängt bei Flood deren Hash an, entfernt bei
Direct den passenden nächsten Hop oder verarbeitet TRACE mit dieser Identität.
Dieser Aufbau modelliert einen logischen Repeater mit mehreren RF-Anschlüssen.

`CompanionBridge` nimmt eine Identität als Argument entgegen. Die API vergleicht sie
nicht mit einer Host-Dispatcheridentität; der Konstruktor enthält dafür kein
Dispatcherobjekt. „Shared dispatcher“ heißt deshalb nicht „die API erzwingt gleiche
Identität“. Der Host müsste Zustellung, lokale Kryptografie, Antworten und Routing
selbst konsistent verdrahten. Daraus folgt keine fertige Mehridentitäts-RF-Bridge.

Für **unabhängige Identitäten** bleiben Dispatcher, Schlüssel und Seen-/Pending-
Zustände zunächst getrennt. Eine interne Weitergabe von Instanz A an B wäre ein
zusätzlicher logischer Routingübergang und darf nicht als fingierter RF-RX mit
erfundenem RSSI/SNR behandelt werden. Zwei naive Dispatcherläufe können zwei Hops
anhängen, Direct an der falschen Identität ablehnen oder TRACE inkonsistent machen.

Vor einer späteren Freigabe sind daher zusätzlich erforderlich:

- Festgelegte Hopsemantik: ein physischer Vermittlungsknoten mit gemeinsamer
  Bridgeidentität **oder** zwei ausdrücklich modellierte logische Knoten mit
  nachgewiesener Route. Keine Ersetzung von Public-Key-Präfixen oder versteckten Hops.
- Eindeutiger Routingverantwortlicher pro Übergang und unabhängige Schlüsselrechte.
  Weder private Schlüssel teilen noch Identitäten aus Bequemlichkeit überschreiben.
- Koordinierter Übergangs-/Pending-/Sent-Zustand über beide Instanzen ohne pauschale
  globale RX-Deduplizierung, die legitime Verarbeitung der anderen Identität verschluckt.
- Nachweis für Direct-Rückwege, PATH-Antworten, ACK und TRACE in beiden Richtungen;
  ein gültiges Flood allein beweist keine funktionsfähige bidirektionale Bridge.
- Bei getrennten Prozessen authentisierte lokale Übergabe, genau ein Modembesitzer
  und ein gemeinsamer Standortkoordinator. Kein Durchreichen unkontrollierter TX-Bytes.

Mehridentitäts-Bridging bleibt bis zu diesen Nachweisen gesperrt. Gemeinsame Identität
ist die zunächst einfachere Bridgevariante, aber keine MeshCore-Protokollpflicht.

## Vollständige RF-Konfiguration pro Modem

Jeder Endpoint erhält ein eigenes, unveränderliches, vollständig aufgelöstes Profil:

| Gruppe | Je Modem ausdrücklich zu verwalten |
|---|---|
| Modulation | Frequenz Hz, Bandbreite Hz, SF, CR-Nenner, TX-Kommandoleistung dBm, logisches Syncword, Preamble-Symbole |
| Airtime | Budget-/Duty-Cycle-Konfiguration, Fenster-/Burst-/Reservepolicy, Profil für Airtimeschätzung und Gruppenmitgliedschaften |
| Host-CAD/LBT | Empfangs-/CAD-Zulassung, maximale Wartezeit, Backoffintervall/-jitter, Fehler-/Busy-/Timeoutpolicy |
| Firmware-CAD | Unterstützte Schwellen/Symbole/Exit-Modus und Modem-Auto-CAD getrennt vom Host-LBT; erwartete Firmwarefähigkeiten und Bestätigungen |
| Sicherheit | Endpoint, Tokenreferenz, Boardprofil, erwarteter Build/Versionsstring, Betriebsmodus, RF-Freigabe und Akzeptanz fehlender Rücklesung |

Keine stillen Defaults vom ersten Radio übernehmen. Gemeinsame Vorlagen wären nur
als explizit aufgelöste Konfiguration zulässig; das endgültige Profil muss pro Radio
prüfbar sein. Ungültige Kombinationen werden vor Verbindungsaufbau abgewiesen.
Funkprofiländerung erzeugt eine neue Profilrevision, entwertet wartende Aufträge und
verlangt erneute Prüfung; kein stilles Umschalten während eines TX.

Die bestehende [RF-Validierung](radio-configuration.md) bleibt je Modem erhalten:
`configured`, `applied`, `verified`, `unknown`, Firmwarevergleich und TX-Sperre gelten
unabhängig. Erfolgreiche Prüfung von A darf B nie freigeben. Ein Reconnect entwertet
nur die betreffende Verbindung und alle davon abhängigen Aufträge, einschließlich
der Egress-Richtung einer Bridge. Andere unabhängige Instanzen können weiterarbeiten;
fehlendes Zielradio führt zu Ablehnung, nicht Default-Failover.

CAD/LBT ist aktuell **nicht vollständig als Nutzerkonfiguration implementiert**.
Der Core besitzt Host-LBT-Parameter sowie `set_custom_cad_thresholds` und
`set_custom_cad_symbol_num`; die geprüfte Modemfirmware
(`9409c3b5f714ea8d74cf93b88cef27bdec0eb83c`,
[protocol.h](https://github.com/openhop-dev/openhop_modem/blob/9409c3b5f714ea8d74cf93b88cef27bdec0eb83c/firmware/include/protocol.h))
kennt SET_CAD_PARAMS und SET_AUTO_CAD. Das macht diese Kommandos nicht automatisch
in unserem Adapter zulässig: derzeit sind sie gesperrt. Vor einer Erweiterung müssen
Wireformat, Wertebereiche, Persistenz, Boardunterstützung und Bestätigung jeder
Option separat geprüft werden. Unbekannte Fähigkeiten sperren die betroffene Option.
Ein `LBT disabled` darf die vorhandene Pflicht zu eindeutig freiem CAD nicht
unbemerkt umgehen; Unterstützung einer anderen sicheren Betriebsweise wäre eine
separate Entscheidung. Firmware-ACK und Host-CAD bleiben kein regulatorischer
Konformitätsnachweis und keine vollständige Hardware-Rücklesung.

## Routingpipeline für Sprint 3 und spätere Bridge

```text
Physischer RX → unveränderlicher Snapshot und RX-Log
  → Parser/Validierung und Zuordnung Instanz/Domain/Ingressprofil
  → Transit-Eignung + Ingress-/Region-/Scope-Policy
  → logischer Dedupentscheid + erlaubte Egress-Menge
  → Original-Core-Forwardbuilder unter zuständiger Identität, genau ein Hop
  → validierte Kandidaten pro explizitem Egress
  → Pending-/Loop-Policy, Altersgrenze, begrenzte Queue
  → Egress- und Gruppenbudget + Interferenzkoordination
  → erneute Generation/Profil/Policy/Modus-Prüfung + CAD → Egress-TX
```

Der genaue Hookvertrag ist Sprint-3-Arbeit. Vorhandene Core-Parser, Builder,
Transportcode-/Regionhelfer und Kryptografie wiederverwenden; keine parallele
MeshCore-Protokollimplementierung. Fehlende API-Hooks gezielt adaptieren oder
upstream vorschlagen, keine großen kopierten Dispatcherschleifen.

`observe` endet vor Forwarding. `simulate` darf die gesamte Policy- und spätere
Bridgeplanung durchlaufen, aber nur ein simuliertes Egressbackend erhalten.
**Ein simulate-Ingress darf nicht durch eine Bridge zu echtem RF-TX werden.**
Ein echter Bridgeauftrag setzt sowohl zugelassene Routinginstanz/Ingressrichtung
als auch ausdrücklich freigegebenes Egress im Repeatermodus voraus. Mischmodi dürfen
keine Modusgrenze aufheben. Shared-Identity-Fanout erzeugt einen logischen Forward
und getrennte Egressaufträge, nicht N zusätzliche Routinghops.

### Paketformat, Hop- und Pfadgrenzen

Frequenz-/Modulationswechsel ist ein PHY-Wechsel, kein neues MeshCore-Wireformat.
Payload, Signatur und existierender Pfad bleiben bis auf die Original-Forwardoperation
unverändert. Transportcodes erhalten; kein automatisches Entscopen, Rescopen,
Payloadentschlüsseln, Neu-Signieren oder Direct-zu-Flood-Umschreiben.
Flood ergänzt die zuständige Repeaterkennung einmal, Direct entfernt nur einen
passenden nächsten Hop. TRACE behält seine spezielle Pfad-/SNR-Semantik.
Direct-Egress braucht einen belegten nächsten Netzabschnitt; andernfalls ablehnen,
statt an alle Funknetze zu senden. Hin- und Rückroute separat nachweisen.

Die bestehenden Bounds und Sicherheitskorrekturen bleiben auf jedem Egress wirksam:
gewöhnlicher Flood maximal 63/32/21 Hops bei 1/2/3-Byte-Pfadhashes, maximal 64 Pfadbytes,
Core-Payloadgrenzen, Modem-MTU255 und lokaler TRACE-Guard. Multipart bleibt bis zu
korrekter Unterstützung gesperrt. Eine Bridge darf keine Hops entfernen, um Kapazität
zu gewinnen. Administrative Hopgrenzen nur als explizite Policy zusätzlich zu diesen
Protokollgrenzen, nicht als erfundene universelle MeshCore-Regel.

### Scope und Region vor Netzübertritt

Zulassung pro gerichteter Kante und Egress-Domain: erkannter Scope, Paket-/Routingtyp,
Instanz und Zielnetz müssen gemeinsam erlaubt sein. `capture_recv_region` allein
reicht nicht. Vorhandenes `RegionMap.find_match`/Transportcodeprüfung verwenden;
fehlende oder uneindeutige Zuordnung führt bei Bridges standardmäßig zur Sperre.
Unscoped Flood ist eine ausdrückliche eigene Freigabe, kein Wildcard-Bypass.
Ein unbekannter privater Scope wird nicht öffentlich weitergesendet. Direct braucht
eine eigenständige ACL; das reservierte `REGION_DENY_DIRECT` ist keine implementierte
Sicherheitsfunktion. Scope-Erkennung ist keine allgemeine Absenderauthentisierung.

Region-/Scope-Policy gehört vor globaler Unterdrückung und Egressreservierung in den
Entscheidungspfad: ein auf A unzulässiger RX darf nicht einen später auf B zulässigen
Empfang derselben Kennung global „vergiften“. Bei fehlender Bridgefreigabe bleibt
unabhängiges lokales Forwarding entsprechend seiner eigenen Policy möglich.

### Deduplizierung und Schleifenschutz

Drei getrennte Zustände sind nötig:

1. **RX-Beobachtungen:** jedes physische Exemplar mit eigener RX-ID/Metadaten erhalten,
   auch bei unterschiedlichem Pfad und identischer MeshCore-ID.
2. **Logischer Seen-Zustand:** pro Identität/Routingdomäne; Core-Kennung statt Raw-SHA
   als Paketidentität. Raw-SHA dient dem Nachweis der konkreten Bytes. Scope-/Domain-
   Kontext explizit berücksichtigen, weil die gewöhnliche Core-Kennung weder Pfad
   noch Transportcodes identifiziert. Gleiche Bytes in getrennten Instanzen sind
   nicht automatisch ein global zu unterdrückender Empfang.
3. **Pending-/Sent-Übergänge:** pro berechtigtem logischem Paket/Bridgepfad und Egress-
   Domain; atomare Reservierung vor Queueanlage, TX-Ergebnis und unbekannte Ergebnisse
   getrennt führen. Ein Egress-Erfolg darf nicht ungeprüft alle übrigen Ziele sperren;
   Fehler dürfen keine unkontrollierten Retries auslösen.

Reines `(ingress, egress, raw_hash)` verhindert kein Pingpong: der Pfad und damit
Raw-SHA ändern sich. Rückkehrunterdrückung muss auch vorherige Übertritte und das
ursprüngliche logische Paket berücksichtigen. TRACE ändert seine Core-Kennung mit
dem Pfadzähler; gewöhnliche Flood-Dedupannahmen sind nicht auf TRACE übertragbar.
Keine eigene kryptografische „Normalisierung“ erfinden. TRACE-Bridging erst nach
separaten Tests für dessen Routen-/Pfadzustand und Rückkehrverhalten freigeben.

Zusätzlich Split-Horizon, kontrollierte Bridgegraphen (zunächst keine Transitzyklen),
begrenzte Pendingzustände und Ablaufzeiten vorsehen. Die 30-s-Core-Seen-Tabelle reicht
bei minutenlangem Budgetstau nicht: sie ist kein Pending-Index. Lebensdauer und
Kapazität der Übergangscaches müssen zur maximal erlaubten Queue-/Retrydauer passen.
Kurze Pfadhashes können kollidieren; „eigener Hash im Pfad“ ist allein kein beweisender
Identitätscheck. Pfadchecks nur mit dokumentierter Policy und Kollisionsfolgen.

Lokale Provenienz ist Hostmetadatum, kein neu erfundenes MeshCore-Paketfeld. Andere
Bridges im Funknetz teilen diesen Zustand nicht. Lokaler Split-Horizon garantiert
daher keine globale Schleifenfreiheit bei beliebig vermaschten fremden Bridges.
Freigabe setzt kontrollierte Topologie und getestete Rückkehrfälle voraus; verbleibende
Schleifen werden durch zulässige Hop-/Alters-/Lastgrenzen begrenzt.

Paketalter bedeutet zunächst monotone Zeit seit **erstem lokalem Empfang**, keine
behauptete netzweite Entstehungszeit eines opaken Pakets. Es wird durch internen
Netzübergang oder Retry nicht zurückgesetzt. Cacheverlust/Neustart und wiederholte
RF-Empfänge begrenzen die Beweisbarkeit; keine endlose Speicherung über Neustarts.

## Airtime und benachbarte Funkköpfe

Jeder Egress kalkuliert Jitter/Airtime/Budget mit seinem eigenen Profil und den
**tatsächlich erzeugten Paketbytes**. Unterschiedliche SF/BW/Preamble können stark
unterschiedliche Airtime ergeben. Reale Modemmetadaten getrennt von Schätzungen
speichern. Unbestätigtes TX ist nicht sicher „kein TX“; eine spätere Budgetpolicy
muss dafür konservative Reservierung/Abrechnung vorsehen.

Ein Radio benötigt sein eigenes Budget. Radios desselben Standorts können zusätzlich
einem gemeinsamen Frequenzteilband-/Airtimekonto unterliegen, wenn die einschlägigen
Betriebsbedingungen das verlangen. Diese Gruppen ausdrücklich konfigurieren und
prüfen; weder gleiche Frequenz allein noch verschiedene Modulation beweisen getrennte
regulatorische Konten. Ein gemeinsamer Topf ersetzt nicht das Einzelbudget. Ein
Neustart mehrerer Instanzen darf keine unbeachtete Vervielfachung des Startbursts sein.
Das vorhandene Core-Token-Bucket ist kein allgemeines regulatorisches Sendezeitkonto.

Standortnahe Funkköpfe können sich trotz verschiedener Frequenzen durch Übersteuerung
oder Nebenaussendungen stören. Konservative Ausgangspolicy: TX innerhalb einer
Interferenzgruppe serialisieren, Empfangsschutz berücksichtigen; Parallelbetrieb
nur für nachgewiesen ausreichend entkoppelte Gruppen. CAD misst den Egresskanal,
koordiniert aber nicht atomar zwei lokale Sender. Standortreservierung, frisches CAD
und Socket-TX müssen deshalb zusammenpassen. Kein Budget-Sleep unter Interferenzlock;
Reservierungen aller nötigen Gruppen atomar oder in fester Reihenfolge, mit Deadline,
Rollback und erneuter Zulassungsprüfung. Keine gegenseitigen Locks zwischen A→B/B→A.

Ein langsames/defektes Radio darf andere unabhängige Domains nicht unbegrenzt aufhalten.
Begrenzte Egressqueues, faire Zulassung, monotone Altersgrenze, gezieltes Cancel bei
Reconnect/Policywechsel und klarer Umgang mit unbekanntem TX-Ausgang sind erforderlich.
Der heutige globale Dispatcherlock ist sicher konservativ, aber noch kein geeigneter
Mehrprofil-Scheduler. Er darf nicht einfach entfernt werden, um Parallelität zu gewinnen.

## Diagnosen und sicherer Migrationsvertrag

Jeder RX: `rx_id`, Repeaterinstanz, `ingress_radio_id`, Ingress-Domain, Profilrevision,
Verbindungsgeneration, UTC und monotone Erfassungszeit, RSSI/SNR, Paketkennung und
Raw-SHA. Jeder Plan/Drop/TX zusätzlich: `forward_id`, `bridge_policy_id`/Policyrevision,
`egress_radio_id`, Egress-Domain/-Profil/-Generation, Entscheidung/Grund,
Budget-/Interferenzgruppe, Queuealter/-tiefe, geplante und tatsächliche Zeitpunkte,
Modemantwort, geschätzte/gemeldete Airtime. Ein RX mit N Egressaufträgen hat N
korrelierbare Terminalentscheidungen. Interne Übergabe ist kein neuer physischer RX.

Metriken pro Modem: RX gesamt/ungültig/Duplikat, geplante/verworfene/geschriebene/
bestätigte/unbestätigte TX, CAD busy/timeout, Reconnects und RF-Readiness, Queuealter,
Budgetwartezeit und Airtime. Weitere Aggregate pro Instanz, Bridgekante und Standort-
gruppe; keine Verwechslung von Backendaufruf, Socketwrite und tatsächlichem Funkstart.
Keine privaten Identitäts- oder Regionsschlüssel, Tokens oder Payloads in Logs.

Aktuelle Single-Radio-TOML bleibt unverändert gültig. Ein späteres versioniertes
Mehrinstanzschema muss explizite Radios-/Profil-/Instanzreferenzen und Bridgekanten
besitzen; unbekannte Referenzen, doppelter Modembesitz und unvollständige Profile
führen zum Offlinefehler. Bestehende globale RF-Felder nicht kommentarlos für alle
Radios übernehmen. Keine automatische Dateimigration oder Bridgeaktivierung.
Defaultmodus bleibt observe, Bridge standardmäßig aus. Betriebsfreigaben müssen
je Endpoint eindeutig adressiert sein; ein neuer Radioeintrag erbt keine Livefreigabe.
Schlüsselverwaltung und Dateirechte bleiben je Identität erhalten.

## Sprint 3: Routing-Policies und Abnahmekriterien

Sprint 3 arbeitet zunächst mit **einem realen Radio** und Speicher-Testdoubles für
Ingress/Egressreferenzen. Noch kein zweites Modem öffnen und keine RF-Bridge aktivieren.

1. Policy-Kontext und Ergebnisvertrag definieren: Instanz, Ingress, Kandidaten-Egress,
   Scope, Modus, Generation, Profilrevision und Ablehnungsgrund. Entscheidungen vor
   Scheduling und nochmals vor TX prüfen; `unknown` niemals als Bridgefreigabe auslegen.
2. Region-/Scope- und Pakettypregeln mit Core-Helfern umsetzen; Direct/TRACE separat
   behandeln. Explizite Bridgekanten im Entwurf standardmäßig gesperrt halten.
3. Schedulerfolgen des letzten Befunds bearbeiten: begrenzte Queue, festzulegende
   Alters-/Überlastpolicy, Pending-Dedup und sofortiges Cancel veralteter Generationen.
   Noch keine spekulativen Änderungen an Core-Jitter oder Budgetfaktor.
4. Egressabhängige Airtime- und Koordinator-Schnittstelle vorbereiten, einschließlich
   späterer unabhängiger Radio-/Gruppenbudgets. Hooklücken zum Upstream dokumentieren.
5. Freigabetests festlegen, bevor ein späterer Sprint Multi-Radio implementiert.

Erforderliche spätere Testmatrix:

- Bestehende Single-Radio-Tests unverändert grün; alte TOML und sichere Defaultmodi.
- A/B mit verschiedenen vollständigen RF-Profilen; RF-/Firmwarefehler bei B sperrt B,
  ohne A freizugeben/umzukonfigurieren; Reconnect und Profilrevision entwerten Aufträge.
- Getrennte Identitäten: keinerlei impliziter Transfer oder gegenseitige Dedupvergiftung.
- Gemeinsame Identität: ein logischer Forwardhop, korrekte explizite Egresswahl,
  mehrere RX-Beobachtungen bleiben erhalten; kein Default-Fallback bei Zielausfall.
- Beide Bridge-Richtungen explizit aus/an; observe/simulate auch gemischt ohne RF-TX;
  Scope unbekannt/verboten, privat/unscoped, Domainwechsel und Policyänderung.
- Pfadgrenzen und 1/2/3-Byte-Pfadhashes; Direct-/ACK-/PATH-Rückwege, TRACE-Sonderfälle,
  unveränderte Payload/Transportcodes/Signaturen, kein unerlaubtes Rescoping.
- A→B→A, Doppel-RX, Dreieckstopologie, Hashkollisionen, Dedupablauf bei Pendingstau,
  partielle Egresserfolge und unbestätigtes TX ohne Wiederholungssturm.
- Unterschiedliche Airtimeschätzung je Egress, gemeinsame Budgetgruppen, Burstgrenzen,
  CAD-Busy, Interferenzlocks, faire Zulassung, Deadline und Shutdown ohne Deadlock.
- Vollständige Korrelation eines RX mit mehreren Egressentscheidungen; Metriken je
  Modem und getrennte Simulations-/Modembestätigungen.

In diesem Auftrag wurden ausschließlich Dokumente geändert. Keine neue TOML,
keine Implementierung, keine Änderungen an `openhop_core` oder Firmware. Die
Single-Radio-Implementierung wird damit nicht umverdrahtet. Dokumentprüfung und
Diffkontrolle ersetzen hier keinen späteren Multi-Radio-/Bridge-Funktionstest.


## Umsetzungsstand Sprint 3b

Die Single-Radio-Anwendung besitzt jetzt optional einen `RegionResolver` mit eigener
Core-RegionMap pro logischem Repeater. Öffentliche Regionsfreigaben werden bei aktiver
Policy vor Seen-Dedup geprüft. Kollisionsfälle und Wildcard-Code 0 sind ausdrücklich
behandelt; Details und Referenzabweichungen: [RoutingPolicy](routing-policy.md).
Home/Default bleiben Metadaten, Reply-Scope wird nicht verändert. Es entsteht dadurch
weder eine gemeinsame RegionMap mehrerer Instanzen noch eine Egress-/Bridgefreigabe.
Private Keystores, Policyrevisionen und laufende Konfigurationswechsel bleiben offen.
