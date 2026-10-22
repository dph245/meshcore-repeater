# Architektur – Single Radio

```text
Ein vorhandenes OpenHop-TCP-Modem
  → Core: Framing / CRC / TCP-Reconnect
  → RxOnlyRadio: Reception-Snapshot (Bytes, RSSI/SNR, Zeit, Verbindungsgeneration)
  → RX-Log vor jeder Deduplizierung
  → observe: Ende
  → simulate/repeater: ManagedDispatcher + persistente LocalIdentity
      → Core: Parser / PacketFilter / Flood-Direct-TRACE-Forwarding
      → Core: Jitter / Airtime-Budget / serieller TX-Lock
      → Backend
          simulate → Airtime-Wartezeit + tx_simulated, kein TCP-send
          repeater → RepeaterRadio → Core CAD/TX/RX_START → Socket-Allowlist
```

Kein RF-Fabric und kein zweites Modem. `ManagedDispatcher` ergänzt nur die
Task-Lebensdauer und den Verbindungskontext. Protokollfunktionen bleiben unverändert
im Upstream. Absichtlich keine Companion-Standardhandler: dieser Prozess ist kein
lokaler Messaging-/Login-Endpunkt und gibt keine Companion-Identität als Repeater aus.

`RxOnlyRadio` erlaubt genau einen kanonischen AUTH-, PING- oder RX_START-Rahmen.
`send`, direkte Commands, verkettete Frames und Konfigurationsschreibversuche sind
auch in `simulate` blockiert. `RepeaterRadio` kann nur ausdrücklich autorisiert
konstruiert werden; CLI verlangt zusätzlich Modus und existierende Identität.
Die TX-Allowlist ergänzt CAD_REQUEST ohne Payload und TX_REQUEST mit 1–255 Bytes.
In observe/simulate ersetzt RX_START weiterhin den Upstream-Konfigurationshook.
RepeaterRadio prüft in diesem Hook jetzt bei jeder Verbindung Firmwarekennung,
SET_CONFIG-ACK und GET_CONFIG-Echo anhand einer unveränderlichen RFConfig.
Nur die exakten Handshakeframes sind während dieser Prüfung zusätzlich erlaubt;
TX benötigt danach `rf_ready`. CAD-Konfigurationsänderungen, Reset und beliebige
Konfigurationskommandos außerhalb dieses Handshakes bleiben verboten.
Die Firmware bietet keine echte Register-Rücklesung; `verified` bleibt null.
Details: [RF-Konfiguration](radio-configuration.md).

Core-CAD ist ursprünglich fail-open. Der Adapter wertet ausschließlich `00` als
frei und bindet jedes TX an diese Freigabe und dieselbe Verbindungsgeneration.
Busy/Timeout/fehlerhafte Antwort kann dadurch auch beim anschließenden
Upstream-„forced TX“-Versuch keinen TX-Befehl auslösen. Es gibt keinen persistenten
Spool und keine Wiederholung wartender Pakete über Verbindungsabbrüche hinweg.
Ein Modem-Busy nach TX_REQUEST wird konservativ nicht ohne erneutes CAD wiederholt.

Die unveränderliche `Config` wird einmal geladen. Ein Moduswechsel braucht einen
Prozessneustart. Shutdown sperrt zuerst das Live-Radio, schließt das Backend,
disarmiert den Dispatcher, cancelt RX-/Forward-Tasks und wartet darauf. Auch bereits
geplante, aber noch nicht angelaufene Coroutinen prüfen den Closed-Zustand.
Danach werden TCP-Sockets geschlossen und Worker gejoint. Fehler im Dispatcher-
Cleanup überspringen nicht das Radio-Cleanup. Ein laufendes `begin()` wird bei
Cancellation zuerst abgewartet, damit es keinen neuen Thread nach Cleanup startet.

Die 32-Byte-Seeds werden von Core erzeugt (reservierte Public-Key-Präfixe ausgeschlossen).
Eine private temporäre Datei wird geschrieben und fsynct, dann per Hardlink atomisch
und ohne Überschreiben publiziert; der temporäre Name wird entfernt und das
Verzeichnis fsynct. Beim Laden werden Typ, Eigentümer, Rechte, Linkzahl, Länge und
Routingpräfix geprüft. Es gibt keine automatische Neuerzeugung beim Start.
Schlüsselschutz setzt ein vertrauenswürdiges lokales Benutzerkonto voraus.

Upstream-Deduplizierung verwendet einen zeitbasierten RAM-Cache (30 s), nicht
MeshCores zyklischen Firmware-Seen-Buffer. Geroutete Direct-Pakete, deren nächster
Hop ein anderer Knoten ist, vergiften den Cache nicht. TRACE hat per Hop eine neue
Kennung. Reconnect behält den Cache, Prozessneustart leert ihn. In-flight-RX und
wartende Forward-TX tragen einen Generation-Snapshot und werden nicht nach einem
Reconnect ausgesendet. Bereits ausgelöstes Modem-TX kann nicht zurückgenommen werden.

Bekannte Grenzen: blockierender OS-DNS-Resolver, RX-Verlust in Handshake/Reconnect,
kein verlustfreies Replay, kein begrenzter RX-Task-Pool und kein Log-Backpressure.
Die Kopplung an private Core-Hooks erfordert beim Dependency-Update erneut die
Prüfung sämtlicher Socket-Schreibpfade und Lifecycle-Tests.

## Diagnosekontext

`Reception.rx_id` verbindet jede einzelne RX-Beobachtung über einen ContextVar
mit Routingentscheidung, geplantem Forward und TX-Ergebnis. Eine PacketFilter-
Unterklasse beobachtet den tatsächlichen Upstream-Dedup-Rückgabewert; die
Dispatcherunterklasse beobachtet Builder, PathUtils, Jitterwahl und Sendresultat.
Protokollentscheidungen werden nicht ersetzt. Nicht eindeutige Gründe heißen
`unknown`; Exception-Texte mit möglichen Payloads werden nicht ausgegeben.
Das vollständige Ereignisschema und die neu untersuchten Protokollgrenzen stehen
in [forwarding-analysis.md](forwarding-analysis.md).

## Sprint 2.1: Validierung vor TX

`validation.py` ergänzt eine versionsgebundene Forwarding-Policy um den unveränderten
Core. Vor dem Builder, im Dispatcher-Sendpfad, im gemeinsamen Backend und an der
TCP-TX-Grenze werden Packet-Objekt/Wireformat und unterstützte Payloadregeln geprüft.
Core-Parser/Serializer/PathUtils und AdvertHandler-Signaturprüfung werden wiederverwendet.
TRACE-Wachstum in die Hashbreitenbits wird vor dem Builder gesperrt; fehlerhafte
Objekte werden niemals durch Abschneiden repariert. `tx_blocked` benennt den Grund.
Die RX-only-Befehlssperre bleibt unabhängig davon bestehen. Versionsvergleich und
bewusst strengere Sicherheitsregeln: [live-tx-readiness.md](live-tx-readiness.md).


## Geplante Erweiterung, noch nicht implementiert

Unabhängige RF-Profile je Modem, mehrere getrennte Repeateridentitäten, eine
Identität mit mehreren Radios und explizite RF-Bridges werden im
[Multi-Repeater-Entwurf](multi-repeater-architecture.md) getrennt behandelt.
Sprint 3 bereitet Routing-Policies und die nötigen Schnittstellen vor; die oben
beschriebene Single-Radio-Laufzeit und Konfiguration bleiben unverändert.
