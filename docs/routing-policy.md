# Sprint 3a – instanzgebundene RoutingPolicy und Flood-Hop-Limits

Stand: 2026-10-22. Implementiert für die bestehende Single-Radio-Anwendung.
Keine Multi-Radio- oder Bridgefunktion, keine Hardwarekontakte und keine Änderung
an `config.local.toml`. Der [Multi-Repeater-Entwurf](multi-repeater-architecture.md)
bleibt Grundlage: jede logische Repeaterinstanz besitzt ihre eigene Policy.

## Konfiguration und Betriebsarten

Optionaler neuer Abschnitt (die Zahlen entsprechen den geprüften Firmwaredefaults):

```toml
[routing_policy]
mode = "disabled" # disabled | observe | enforce
flood_max = 64
flood_max_unscoped = 64
flood_max_advert = 8
```

Alle Limits sind Integer **0..64**. Booleans, Floats, Strings, negative Zahlen,
Werte über 64, unbekannte Optionen und unbekannte Modi werden abgewiesen.
Fehlende Felder erhalten die obigen Defaults. Ohne Abschnitt ist die Policy
`disabled`: bisheriges Forwarding und bisherige Logentscheidungen bleiben erhalten.
Ein explizites `mode="enforce"` mit ansonsten leeren Einstellungen aktiviert somit
auch das Advert-Limit 8; dies ist eine bewusste neue Policyfreigabe.

| Policy-Modus | Verhalten |
|---|---|
| `disabled` | Kein Scope-Resolver-/Policyprüfaufruf im Forwardpfad, keine zusätzlichen Policylogs, bisherige technische Prüfungen bleiben aktiv |
| `observe` | Alle zutreffenden Limits auswerten und protokollieren; ein hypothetisches Deny verhindert keine sonst erlaubte Weiterleitung |
| `enforce` | Deny stoppt den Forward vor Builder/Taskanlage und damit vor Jitter, Budgetwartezeit, CAD und TX |

Der Policy-Modus ist **unabhängig vom Betriebsmodus** `observe`/`simulate`/`repeater`.
Betriebsmodus observe besitzt weiterhin keinen Dispatcher und keine Forwardingprüfung;
er bleibt RX-only. Policy-observe wird im Dispatcher von simulate/repeater ausgewertet.
Policy-enforce kann zuerst vollständig im Betriebsmodus simulate geprüft werden.
Kein Policywert aktiviert RF-TX oder umgeht die bisherigen Live-/Identitäts-/RF-Gates.
Es gibt keinen Hot-Reload; eine spätere Übernahme erfolgt durch bewussten Neustart.
Die neue Beispielkonfiguration belässt die Policy ausdrücklich bei disabled.

## Exakte Grenzwertsemantik

Geprüfte MeshCore-Referenz: Commit
`81dbae592ffad40b4212bc0b37e82b38da08f4bc`:

- [RoutingPolicy.h: isFloodHopLimitExceeded](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RoutingPolicy.h)
- [MyMesh::allowPacketForward](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp#L434)
- [Firmwaredefaults 64/64/8](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp#L906)
- [CommonCLI: zulässige Limits bis 64](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/CommonCLI.cpp#L550)

Der Referenzhelper betrachtet `getPathHashCount()` des **eingehenden** Flood-Pakets:

| Limit | Wann zutreffend | Ablehnung |
|---|---|---|
| `flood_max` | Plain Flood und Transport Flood | `received_hops >= flood_max` |
| `flood_max_unscoped` | Genau `ROUTE_TYPE_FLOOD` (Routewert 1) | `received_hops >= flood_max_unscoped` |
| `flood_max_advert` | Flood, einschließlich Transport Flood, mit Typ ADVERT | `received_hops >= flood_max_advert` |

Alle zutreffenden Limits wirken gemeinsam; das strengste bestimmt praktisch die
Zulassung. Die Diagnose enthält **alle** erreichten Limits, auch wenn die Firmware
nach dem ersten Treffer zurückkehrt. Primärer Grund in fester Reihenfolge:
allgemein → unscoped → advert. Gründe: `flood_max_reached`,
`flood_max_unscoped_reached`, `flood_max_advert_reached`; ansonsten
`flood_limits_allow`, `not_flood` oder bei direktem Testaufruf `policy_disabled`.

Beispiel Limit 8: RX mit 7 Hops darf durch die Policy und der originale Builder
kann den eigenen Hop auf **8** ergänzen. RX mit 8 oder 9 Hops wird abgelehnt.
Limit **0 sperrt alle zutreffenden Floods**, auch 0-Hop-RX; es bedeutet nicht
„unbegrenzt“ oder „ausgeschaltet“. Limit 64 hebt keine technischen Bounds auf.
Die normale Pfadkodierung kann nur 0..63 Hops repräsentieren, und Hashbreite /
64-Byte-Pfadkapazität können schon früher begrenzen. Keine Bytezahl wird als
Hopzahl interpretiert. 1-/2-/3-Byte-Pfadhashes behalten die bestehenden Grenzen.

Direct und Transport Direct sind von allen drei Limits ausgenommen, auch Direct-
ADVERT und Direct-TRACE. Ein Flood-TRACE wird dadurch nicht neu zulässig: seine
bestehende Forwarding-Validierung sperrt ihn weiterhin. Die vorherigen TRACE-,
Payload-, Signatur-, Pfad- und MTU-Sicherheitsprüfungen bleiben unverändert.

**Übereinstimmung:** Die Hopvergleiche, Kombinationen, Route-/Typauswahl und Defaults
entsprechen dem Referenzhelper. Die TOML-Validierung bildet den beabsichtigten
CLI-Bereich 0..64 streng ab; Überläufe durch C-`atoi`/uint8-Konvertierung werden
nicht nachgebildet. **Bewusste Unterschiede:** deaktivierter Default für
Rückwärtskompatibilität, zusätzlicher Beobachtungsmodus und mehr Diagnosegründe.

Das ist **nicht die gesamte Firmware-Forwardpolicy**: `MyMesh::allowPacketForward`
prüft zusätzlich globale Weiterleitungssperre, erkannte/erlaubte Region und
konfigurierbare Schleifenerkennung. Die bestehende lokale Implementierung übernimmt
mit Sprint 3a ausschließlich den beschriebenen Hoplimitanteil. Insbesondere ist
Policy-`allow` noch keine Region-/Scope-Autorisierung.

## Komponente, Eigentümerschaft und Integration

[routing_policy.py](../src/meshcore_repeater/routing_policy.py) enthält:

- `RoutingPolicyConfig`: unveränderliche Einstellungen mit zentraler Validierung.
- `PolicyInput`: Routingmodus, Pakettyp, empfangene Hops, Transportcodes, RX-ID,
  Ingress-Radio-ID und interner unveränderlicher Snapshot der Paketbytes.
- `PolicyDecision`: `allowed`, maschinenlesbarer Grund, zutreffende/erreichte Limits
  und getrennte Scopeinformationen.
- `RoutingPolicy`: pro `ManagedDispatcher` neu angelegt, keine globale Instanz,
  keine Hardware-, TCP-, asyncio- oder Schedulerabhängigkeit. Die reinen Tests
  benötigen nur Eingabedaten und Konfiguration.

Der vorhandene Single-Radio-Dispatcher repräsentiert die logische Repeaterinstanz
und besitzt Identität und Policy gemeinsam. Mehrere solche Instanzen können
unterschiedliche Konfigurationen haben; weder RF-Konfiguration noch Policyzustand
werden global geteilt. `ScopeInfo`-Defaults und Policykonfigurationen sind immutable.

Integration in [ManagedDispatcher._build_client_repeat_forward](../src/meshcore_repeater/repeater.py):

1. Vorhandene Validierung des eingehenden Pakets einschließlich Signatur-/TRACE-
   Schutz. Ungültige Pakete behalten die bisherigen Ablehnungsgründe.
2. Instanzpolicy auswerten, sofern aktiviert; Entscheidung protokollieren.
3. Bei enforced Deny `None` zurückgeben, **bevor** der originale Forwardbuilder und
   die anschließende Core-`create_task`-Planung erreicht werden.
4. Sonst unveränderten Core-Builder ausführen und dessen Ergebnis wie bisher prüfen.

Der Policy-Aufruf erfolgt nach der bestehenden Core-Deduplizierung. Als Duplikat
unterdrückte RX erhalten daher weiterhin `duplicate`, keine zusätzliche Policy-
Entscheidung. Ein policyabgelehntes Paket kann im Seen-Cache bereits eingetragen
sein. Das ist bewusst beibehaltenes Core-Verhalten; keine zweite Dedupprüfung oder
Änderung des 30-Sekunden-Fensters. Sprint 3b muss die Policy-/Dedup-Reihenfolge für
unterschiedliche Regionskontexte gesondert klären.

Kein abgelehnter Forwardtask, keine Airtimeabbuchung, kein Schedulerumbau und keine
zusätzlichen CAD-/TX-Kommandos. Der Core kann vor dem Builder weiterhin die vorhandene
RX-Qualitätswartezeit anwenden; sie ist keine TX-Planung. `send_packet` für direkt
programmatisch erzeugte lokale Pakete wird nicht als empfangener Forward behandelt.
Eine erneute Policyprüfung beim TX ist für die hier unveränderliche Konfiguration
nicht ergänzt; Hot-Reload und spätere Egress-/Regionsrevisionen benötigen dafür
einen eigenen Vertrag. Diese Grenzen sind keine bereits implementierte Bridgepolicy.

## Logs

Jeder Empfang bleibt im bisherigen `rx`-Log sichtbar. Aktivierte Policy erzeugt
für den geprüften Forwardkandidaten ein korreliertes `routing_policy`-Ereignis:

| Feld | Bedeutung |
|---|---|
| `rx_id`, `radio_id`, Pakettyp/Routingmodus, `received_hops` | Bestehender Empfangskontext |
| `policy_mode` | disabled/observe/enforce; disabled erzeugt im normalen Pfad kein solches Event |
| `policy_decision`, `policy_reason` | allow/deny und eindeutiger Policygrund |
| `policy_enforced` | true nur bei tatsächlich durchgesetztem Deny |
| `applicable_limits`, `policy_limits` | Namen und Werte aller zutreffenden Grenzen |
| `exceeded_limits` | Alle mit `hops >= limit` erreichten Grenzen |
| `scope_transport_kind` | unscoped, transport oder unknown, nur aus Routingformat abgeleitet |
| `scope_region_status`, `scope_region_id` | Aktuell unknown/null; keine scheinbare Regionsbestätigung |

Diese Felder bleiben im korrelierten `routing_decision` und gegebenenfalls den
geplanten/abgeschlossenen TX-Ereignissen verfügbar. Bei enforced Deny lautet die
Routingentscheidung `policy_blocked` mit demselben primären Grund. In Policy-observe
kann `policy_decision=deny` neben `routing_decision=forwarded` stehen: das dokumentiert
die bewusst nicht durchgesetzte Policy. Ein Policy-allow garantiert umgekehrt keine
Weiterleitung, weil der Core zum Beispiel noch die technische Pfadkapazität sperrt.

Paketbytes im PolicyInput sind ausschließlich interner Resolverkontext. Sie werden
weder als Dictionary serialisiert noch in Policylogs übernommen. Keine neuen
Payload-, Schlüssel- oder Tokenlogs. Fehler im Resolver laufen über den vorhandenen
`internal_error`-Pfad und erzeugen keinen Forwardtask.

## Unscoped ist nicht dasselbe wie unbekannte Region

Die Unscoped-Limitentscheidung ist bereits zuverlässig möglich: Die Referenz prüft
**den Routingtyp**, nicht erfolgreiches Schlüsselmatching. Plain Flood hat Route 1,
Transport Flood Route 0. Ein unbekannter, leerer oder nicht aufgelöster Transportcode
ändert Route 0 nicht in Route 1. Der Resolver `describe_scope` klassifiziert genau
so; unbekannte Zustände werden nicht als unscoped interpretiert. Plain Flood kann
zugleich `transport_kind=unscoped` und `region_status=unknown` haben: ein vorhandener
Wildcard-Regionseintrag samt Erlaubnis wurde damit noch nicht geprüft.

Der unveränderte `openhop_core` Commit
`e07722ea96093752ac8b3c6772d653f8b68224bf` enthält keinen entsprechenden
`flood_max*`-Policyhelper. Seine technischen Forwardbuilder und PathUtils werden
weiterverwendet. Folgende vorhandene Scopefunktionen sind für Sprint 3b relevant:

- [RegionMap.find_match](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/region_map.py#L116):
  vorhandene Transportcodeprüfung mit Regionenschlüsseln und Flagmaske.
- [capture_recv_region](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/region_map.py#L169):
  unterscheidet aufgelöste Transportregion, erlaubte Plain-Flood-Wildcard und
  unbekannten Zustand; `region_map=None` ist ein No-op. Dient zunächst Reply-Scope.
- `choose_reply_scope` / `apply_reply_scope`: Scope für Antworten, **keine** generelle
  Forwarding-ACL. Nicht zur automatischen Umschreibung empfangener Pakete benutzen.
- [transport_keys.py](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/transport_keys.py):
  vorhandene Schlüssel-/Transportcodeprimitive; keine zweite Kryptografie schreiben.

`RoutingPolicy(..., scope_resolver=...)` bereitet einen injizierbaren Resolver pro
Instanz vor. Dieser erhält auch die unveränderten Packetbytes, damit ein späterer
Adapter mit dem **Core-Parser** ein Packet für RegionMap herstellen kann, ohne
Transportcodealgorithmen nachzubauen. Heute beeinflusst sein Ergebnis ausschließlich
die Scope-Diagnose, nicht eine Regionsfreigabe. Die Bridge-/Domain-Zulassung bleibt
außerhalb des Sprint-3a-Umfangs und standardmäßig nicht vorhanden.

## Sprint 3b – offene Entscheidungen und Arbeiten

1. Instanzgebundene RegionMap konfigurieren, sichere Ablage privater Regionsschlüssel
   und stabile Region-/Policyrevisionen definieren; keine Secrets in TOML oder Logs.
2. Mit Core-Helfern eindeutige Zustände unterscheiden: matched, denied, unknown sowie
   explizit erlaubtes unscoped/wildcard. Unknown nie implizit autorisieren. Deny und
   fehlender Match dürfen nicht ohne belegbare Unterscheidung umbenannt werden.
3. Tatsächliche Ingress-/spätere Egress-ACL vor Forwardplanung und erneut bei relevanter
   Policyrevision prüfen. `REGION_DENY_DIRECT` ist im Core reserviert, kein fertiger
   Direct-Filter; Direct/TRACE benötigen eigene, quellenbelegte Policyentscheidungen.
4. Reihenfolge von Region-Matching und Seen-/Pending-Zustand so definieren, dass ein
   unzulässiger Regionskontext keine zulässigen späteren Empfänge vergiftet.
5. Schedulerfolgen getrennt bearbeiten: Pending-Dedup, Queuekapazität, Alters- und
   Überlastentscheidung, Cancel veralteter Generationen. Keine Änderung daran in 3a.
6. Kein stilles Entscopen/Rescopen, keine Bridge und kein zweites Radio. Die spätere
   explizite Bridge- und Egressarchitektur bleibt verbindlich.

## Tests und Validierung

[test_routing_policy.py](../tests/test_routing_policy.py) deckt Grenzen 0/1/8/21/63/64,
kumulative Limits, 1-/2-/3-Byte-Pfadhashes, gültige vom Core erzeugte/signierte Adverts,
Direct und Transport Direct einschließlich TRACE, drei Policymodi, alte/neue TOML,
getrennte Policyinstanzen, unbekannte Regionszustände und den Resolverkontext ab.
Zusätzlich: ein enforced Deny ohne TX-Planung/Budgetverbrauch, erhaltene RX-Logs über
Loopback und technische Pfadgrenzen trotz Policy-allow. Abstrakte Policytests bei
64/65 empfangenen Hops behaupten keine Wiregültigkeit solcher Pakete; der Core lässt
deren gewöhnliche Pfadkodierung weiterhin nicht zu.

Abschließendes Ergebnis: **450 Projekttests bestanden** (19,90 s), davon
**77 neue Policyfälle**. Außerdem die **vollständige openhop_core-Testsuite:
1.827 Tests bestanden** (74,45 s), nicht nur die bisherige ausgewählte Teilmenge.
Alle Läufe ohne reale Hardware oder RF-TX; Projektintegration nur mit lokalen
Loopback-Testmodems. Die Beispielkonfiguration besteht den Offlinecheck,
`git diff --check` ist ohne Befund.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -o addopts= -q .research/openhop_core/tests
.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config
```

Der zweite Befehl setzt den lokal vorhandenen, oben fixierten Upstream-Checkout
voraus. Weder dessen Quellcode noch produktive Konfigurationen wurden verändert.
