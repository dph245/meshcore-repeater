# Roadmap

1. **Sprint 1 abgeschlossen:** RX-only, Parser, Metadaten, TCP-Reconnect,
   strikte Command-Allowlist und lokale Modemtests.
2. **Sprint 2 implementiert:** genau ein Modem, persistente private Host-Identität,
   Core-Flood/Direct/TRACE-Forwarding, Dedup, Timing, observe/simulate/repeater,
   separate Livefreigabe, sichere Task-/Reconnect-Lebensdauer. Lokale Tests bestanden;
   Livebeobachtungen und Schedulerbefunde sind dokumentiert. Belastbare
   Last-/Dauerbetriebsfreigabe einschließlich Raspberry Pi bleibt offen.
3. **Sprint 3a implementiert: RoutingPolicy und Flood-Hop-Limits.** Instanzgebundene
   Policy mit disabled/observe/enforce, allgemeinem, Unscoped- und Advert-Limit;
   Referenzsemantik `received_hops >= limit`, Prüfung vor Forwardplanung.
   Bestehende Konfigurationen bleiben disabled. Kein Scheduler-/Multi-Radio-Umbau.
   Details und Tests: [RoutingPolicy](routing-policy.md).
   **Sprint 3b implementiert:** instanzgebundene öffentliche RegionMap, paketabhängiges
   Core-Scope-Matching, explizite Wildcard-/Regionsfreigabe, Kollisionsdiagnose und
   Prüfung vor Seen-Dedup. Direct/TRACE unverändert. Offen bleiben private Keystores,
   aktive Home-/Default-/Reply-Scope-Nutzung, Policyrevisionen und Direct-Regeln.
   Separat bleiben Queue-/Alters-/Überlastpolicy und Cancel veralteter Generationen
   aus der Scheduleranalyse zu bearbeiten.
   Spätere Egress-/Airtime-/Interferenzschnittstellen gemäß verbindlichem
   [Multi-Repeater-Entwurf](multi-repeater-architecture.md); weiterhin Single Radio.
4. **Später: Multi-Repeater / RF Fabric / optionale RF-Bridge.** Drei Varianten:
   unabhängige Identitäten mit je einem Radio, gemeinsame Identität mit mehreren
   Radios und explizit erlaubte gerichtete Bridges zwischen RF-Domains. Jedes Modem
   erhält sein eigenes vollständiges RF-/Airtime-/CAD-/LBT-Profil und eigene
   Firmwareprüfung/TX-Freigabe. Fabric allein löst weder Bridging noch getrennte
   Budgets. Mehridentitäts-Bridging benötigt zusätzlich belegte Hop-/Rückwegsemantik.
   Default: getrennte Repeater, kein Bridging, kein impliziter Egress-Fallback.
   Das zweite Modem bleibt bis zur ausdrücklich freigegebenen späteren Umsetzung
   unabhängig; Sprint 3 implementiert keinen Multi-Radio-Betrieb.
5. **Sprint 3c implementiert:** ausdrücklich aktivierbare DISCOVER-Antworten und
   signierte Zero-Hop-Repeater-Adverts mit unabhängigem Anzeigenamen und optionaler
   Position. Defaults aus; bestehende Identität/TX-Strecke unverändert.
   [Referenz, Tests und App-Praxistest](discovery.md). Offen: Management,
   authentifizierte lokale Zustellung und gesonderte scoped Flood-Adverts.
   Der Top-Level-Name bleibt lokale Instanz-ID; `[repeater].name` ist der Anzeigename.
   **Sprint 3d implementiert:** opt-in öffentliche ANON_REQ-Auskunft für Regionen,
   Name/Owner und Basic Clock; Core-Kryptografie, explizite Direct-Rückwege,
   eigener Rate-Limiter und bestehende TX-Gates. Keine Login-/Admin-Funktion und
   kein Flood-Fallback. [Formate, Grenzen und App-Test](anonymous-requests.md).
   Offen: Informationsantworten bei deaktiviertem Repeating mit weiterhin wirksamem
   Airtime-Budget; gespeicherte Clientrückwege nur mit eigener späterer Architektur.
   **Sprint 3e implementiert:** striktes Self-in-Path für Floods unabhängig von Seen,
   begrenzte aktive Flood-Reservierungen und 180-s-Cache nach erfolgreichem TX.
   Direct/TRACE unverändert; [Ursache und Regressionen](flood-loop-prevention.md).
   Allgemeine Queue-/Alters-/Überlastregeln bleiben separat offen.
6. **Betriebsfestigkeit:** begrenzte RX-/Logqueues, Last-/Langzeittests,
   metrische TX-Verwerfungsgründe, Schutz gegen parallele Prozessinstanzen,
   verifizierte Live-Airtime-Parameter und Raspberry-Pi-Hardwaretests.
7. **Später:** MQTT/OnAir und WebTerminal, ohne fremde Services zu verändern.
