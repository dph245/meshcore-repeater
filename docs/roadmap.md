# Roadmap

1. **Sprint 1 abgeschlossen:** RX-only, Parser, Metadaten, TCP-Reconnect,
   strikte Command-Allowlist und lokale Modemtests.
2. **Sprint 2 implementiert:** genau ein Modem, persistente private Host-Identität,
   Core-Flood/Direct/TRACE-Forwarding, Dedup, Timing, observe/simulate/repeater,
   separate Livefreigabe, sichere Task-/Reconnect-Lebensdauer. Lokale Tests bestanden;
   kontrollierter Hardwaretest und Raspberry-Pi-Dauerbetrieb stehen aus.
3. **Später: Dual Radio / RF Fabric.** Erst in einem späteren Sprint gemeinsame
   Identität/Dispatcher hinter Fabric, TX-Auswahl, Sticky-/Failover-Policy und
   radioübergreifende Deduplizierung. Das zweite Modem bleibt bis dahin unabhängig.
4. **Repeater-Dienste:** signierte Repeater-Advertisements, Discovery/Management,
   authentifizierte lokale Zustellung und konfigurierte Region-/Scope-Policy.
   Der aktuelle Name ist nur ein lokaler Betriebsname.
5. **Betriebsfestigkeit:** begrenzte RX-/Logqueues, Last-/Langzeittests,
   metrische TX-Verwerfungsgründe, Schutz gegen parallele Prozessinstanzen,
   verifizierte Live-Airtime-Parameter und Raspberry-Pi-Hardwaretests.
6. **Später:** MQTT/OnAir und WebTerminal, ohne fremde Services zu verändern.
