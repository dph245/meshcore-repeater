# RoutingPolicy und Regionen – Sprint 3a/3b

Stand: 2026-10-22. Jede logische Repeaterinstanz besitzt ihre eigene Policy und
optional einen eigenen `RegionResolver` mit Core-`RegionMap`. Keine globalen
Regions-, Identitäts- oder Policyobjekte. Single Radio, Scheduler und RF-Sperren
bleiben erhalten; Grundlage ist der [Multi-Repeater-Entwurf](multi-repeater-architecture.md).

## Konfiguration

```toml
[routing_policy]
mode = "disabled" # disabled | observe | enforce
flood_max = 64
flood_max_unscoped = 64
flood_max_advert = 8
```

Limits: Integer 0..64, keine Booleans. Ablehnung bei **received_hops >= limit**,
bevor der eigene Hop angehängt wird. Alle zutreffenden Limits gelten gemeinsam.
Unscoped-Limit nur für Route 1, Advert-Limit für Payloadtyp 4 auf Flood-Routen;
Direct/Transport-Direct und gültiges Direct-TRACE werden dadurch nicht blockiert.
Technische Pfad-/Paketgrenzen und bestehende Typ-/Signaturprüfung bleiben zusätzlich
wirksam. TRACE als Flood ist bereits in der bestehenden Validierung ausgeschlossen.

Ohne `[regions]` bleibt die bisherige Hop-only-Policy erhalten. Mit `[regions]`
gilt zusätzlich eine explizite Regionsfreigabe. Ein leerer Abschnitt erlaubt keine
Floods. Neue Einträge und die nicht ausdrücklich freigegebene Wildcard sind gesperrt.
Das folgende Beispiel ist **keine produktiv aktivierte Vorgabe**:

```toml
[regions]
# Nur validierte Metadaten: ändern weder Aussendungen noch Antwortverhalten.
# home = "de-ni"
# default = "de-ni"

[[regions.entries]]
name = "*"
allow_flood = true

[[regions.entries]]
name = "de-ni"
key_type = "public_auto" # einzig unterstützte Schlüsseldefinition; auch Default
allow_flood = true

[[regions.entries]]
name = "de-ni-wf"
parent = "de-ni"
allow_flood = true

[[regions.entries]]
name = "bsmesh"
allow_flood = true

[[regions.entries]]
name = "blocked"
# allow_flood = false ist der Default
```

Namen sind case-sensitive; `#de-ni` und `de-ni` bezeichnen denselben Eintrag.
Unterstützt wird der portable ASCII-Teilbereich `[A-Za-z0-9_-]+`, optional mit
führendem `#`, maximal 30 Bytes der angegebenen Schreibweise. `*` ist gesondert.
Das ist absichtlich enger als der sehr permissive C++-Namensparser. Doppelte Namen,
unbekannte Parents/Home/Default, Zyklen, mehr als 32 gewöhnliche Regionen,
unbekannte Optionen und private/benutzerdefinierte Schlüssel werden abgewiesen.
Eltern bedeuten **keine Vererbung** von Freigaben oder Matching. Wildcard hat ID 0,
gewöhnliche IDs werden nach sortierten kanonischen Namen vergeben. Sie sind innerhalb
dieser Konfiguration eindeutig, aber keine dauerhaften Wire-IDs; beim Hinzufügen
von Namen können sie wechseln. TOML speichert Referenzen deshalb als Namen.

`disabled` führt weder Matching noch Policyfilterung aus. `observe` berechnet dieselbe
Entscheidung wie `enforce`, protokolliert sie aber nur. `enforce` unterdrückt abgelehnte
Pakete vor Forwardplanung und Airtime-Reservierung. Der Policy-Modus ist vom
Betriebsmodus unabhängig: `simulate` sendet weiterhin ausschließlich simuliert,
`observe` weiterhin niemals LoRa-TX. Die produktive Konfiguration wurde nicht geändert.
Konfigurationswechsel erfordern einen Neustart; es gibt keinen Hotreload.

## Geprüfte Referenz und Kryptografie

Geprüfter MeshCore-main-Commit (Fetch am 2026-10-22):
`81dbae592ffad40b4212bc0b37e82b38da08f4bc`.
Installiertes `openhop_core`: Version **1.1.3**, festgelegter Commit
`e07722ea96093752ac8b3c6772d653f8b68224bf`. Core bleibt unverändert.

Relevante Quellen:

- [RegionMap.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RegionMap.cpp),
  [RegionMap.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RegionMap.h):
  `findMatch`, `getTransportKeysFor`, Flags, Wildcard und Elternmetadaten.
- [TransportKeyStore.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/TransportKeyStore.cpp):
  `getAutoKeyFor`, `calcTransportCode` und unvollständige private Schlüsselablage.
- [MyMesh.cpp](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/examples/simple_repeater/MyMesh.cpp):
  `onRecvPacket` ermittelt die Region, `allowPacketForward` kombiniert sie mit Hoplimits.
- [RoutingPolicy.h](https://github.com/meshcore-dev/MeshCore/blob/81dbae592ffad40b4212bc0b37e82b38da08f4bc/src/helpers/RoutingPolicy.h):
  identische `>=`-Grenzbehandlung sowie separate Reply-Route/-Scope-Helfer.
- [Core RegionMap](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/region_map.py),
  [Core transport_keys](https://github.com/openhop-dev/openhop_core/blob/e07722ea96093752ac8b3c6772d653f8b68224bf/src/openhop_core/protocol/transport_keys.py).

Öffentlicher Key: erste 16 Bytes SHA256 des ASCII-Namens mit führendem `#`.
Transportcode: HMAC-SHA256 über **ein Byte Payloadtyp + gesamte Payload**,
erste zwei Digestbytes als Little-Endian-Zahl; 0 wird auf 1, 65535 auf 65534 abgebildet.
Route, Pfadlänge, Pfadhashes und Transportcodefelder gehören nicht zum HMAC-Input.
Weiterleitung verändert den Pfad, nicht diese Payload: Matching bleibt stabil.
Keine Entschlüsselung erforderlich. Ein 16-Bit-Treffer ist **kein Authentifizierungsnachweis**,
insbesondere keine Berechtigung für Administration; öffentliche Keys sind frei ableitbar.

Die Anwendung implementiert keine Kryptografie. Sie verwendet `RegionMap.find_match`
auf separaten Eintragsansichten, jeweils ohne Flagfilter, damit gesperrte Treffer von
unbekannten Codes unterschieden und alle Kollisionen erkannt werden. Ableitung und
HMAC bleiben vollständig bei Core. Die zweite Transportcodeposition wird wie in der
geprüften Referenz nicht für das Matching verwendet und beim Forwarding unverändert
belassen (reserviertes Home-Feld). Advertisements unterliegen ebenfalls Scope und
Advert-Hoplimit; ihre bestehende Signaturprüfung bleibt vorgeschaltet.

## Sonderfälle und ausdrücklich dokumentierte Abweichungen

| Fall | Referenz / Core | Verhalten der Anwendung |
|---|---|---|
| Plain Flood, Route 1 | Firmware prüft Wildcard-denyf | Explizite Wildcard-Freigabe erforderlich; eigener Status `unscoped` |
| Transport Flood, Code 0 | C++ `findMatch` gibt Wildcard **vor** Flagprüfung zurück; Python `find_match` liefert None | Status `wildcard`, Freigabe nach konfigurierter Wildcard; bewusst strenger als C++ bei denyf |
| Unbekannter Code | Kein Regionstreffer | `region_unknown`, keine Umdeutung zu unscoped |
| Mehrere passende Regionen | C++ erster freigegebener Treffer in Listenreihenfolge | `region_ambiguous`, deterministisch sortierte Matchliste, in enforce gesperrt – auch wenn alle Treffer erlaubt sind |
| Neue gewöhnliche Region | Firmware zunächst denyf | Ebenso default deny |
| Neue Wildcard | Firmware default allow | Bei ausdrücklich konfigurierter Regionsverwaltung default deny; Altdateien ohne `[regions]` unverändert |
| Private Region `$...` | Core kann Keylisten nutzen; C++ persistentes Keystore-Backend enthält TODOs und erfolglose Save/Delete-Pfade | Nicht unterstützt, Konfiguration wird abgewiesen; keine Ersatzableitung oder Secretfelder |
| Hierarchie | Eigene Keys/Flags je Eintrag, keine Matching-Vererbung | Ebenso; zusätzliche Validierung von Zyklen und Eltern |
| Home/Default, Antworten | Referenz und Core haben separate Reply-Scope-Helfer | Nur validierte Metadaten; nicht an Dispatcher-Replykonfiguration angeschlossen |
| Direct/Transport Direct | `REGION_DENY_DIRECT` reserviert | `not_applicable`, kein Flood-Scope-Filter; gültiges TRACE bleibt bestehen |

Transportcode 0 bleibt Route 0 und unterliegt deshalb **nicht** dem Unscoped-Hoplimit.
Ungültige/trunkierte/nicht unterstützte Transportformate ergeben in der Resolver-API
`scope_unsupported`. Im RX-Pfad kann die bestehende Parser-/Forwardvalidierung bereits
vorher mit `invalid_packet` beziehungsweise `tx_validation_failed` abbrechen; in diesem
Fall wird kein fiktiver Regionsentscheid ausgegeben.

## Pipeline, Dedup und Diagnose

Mit aktiver Regionspolicy: bestehendes RX-Logging → Parser/Forwardvalidierung →
Scope + sämtliche Hoplimits → Core-RX/Dedup → Core-Forwardbuilder → Scheduler/TX.
Ein enforced Deny erreicht weder Core-Seen-Insertion noch TX-Planung. Ein abgelehnter
Scope kann damit einen später erlaubten Scope desselben Payloadhashes nicht verdrängen.
Jede Pfadvariante wird erneut geprüft; Pfadänderungen umgehen den Scopefilter nicht.
Erlaubte Kopien werden weiterhin nach der unveränderten Core-Paketkennung dedupliziert.
In observe darf auch ein Policy-Deny den Core erreichen und dort Seen belegen; das ist
beabsichtigte Beobachtungssemantik. Ohne Regionskonfiguration bleibt die 3a-Platzierung
im Forwardbuilder erhalten. Core-Dedupfenster und Scheduler werden nicht umgebaut.

`routing_policy` und das korrelierte `routing_decision` enthalten:

- `repeater_id` (konfigurierter lokaler Name), `radio_id`, `rx_id`, MeshCore-ID und Raw-Hash;
- Pakettyp, Routingmodus, empfangene Hops, `transport_codes` (beide Wirewerte);
- `scope_transport_kind`, `scope_region_status`, `scope_region_id`, `scope_region_name`,
  `scope_matches`, `scope_allowed`, `scope_reason`;
- `policy_mode`, `policy_decision`, `policy_reason`, `policy_enforced`;
- `applicable_limits`, `exceeded_limits`, `policy_limits`.

Primärer Grund bei gleichzeitigem Hop- und Scope-Deny ist der erste überschrittene
Hopgrenzwert; `scope_reason` und `scope_allowed` erhalten zusätzlich den Scopebefund.
Scopegründe: `region_allowed`, `region_denied`, `region_unknown`, `region_ambiguous`,
`wildcard_allowed`, `wildcard_denied`, `scope_unsupported`. Disabled erzeugt keine
Policyereignisse. Ohne Regionskonfiguration bleibt der Regionsstatus unknown.

Policy-allow garantiert keinen TX: das spätere `routing_decision` kann beispielsweise
`duplicate`, `hop_limit` oder `path_limit` melden; spätere TX-Ereignisse behalten die
Korrelation über `rx_id`. Ein Policy-Deny in observe kann neben `forwarded` stehen.
Keine Payloadbytes, privaten Keys oder Tokens werden zu den Logs hinzugefügt.

## Tests und Folgearbeiten

`tests/test_regions.py` verwendet die öffentlichen Captures aus dem fixierten
Core-Test `test_transport_compat.py`: Firmware-`#nl-li` mit Code **0xFBE5** sowie den
bekannten negativen Python-Capture (**0x4709**, korrekt berechnet **0x7A65**).
Die zweite Aufnahme wird zuerst als negativer Match getestet, anschließend mit dem
in Upstream dokumentierten korrigierten Code. Keine Behauptung einer neuen
Hardwareaufnahme oder eines vollständig kompilierten Firmwaretests.

Abgedeckt: unterschiedliche Payloads, 1-/2-/3-Byte-Pfadänderungen, echte 16-Bit-Kollision
(`region-81`/`region-261` beim Firmwarevektor), Code 0/65535, Wildcard, denied/unknown,
Hierarchie ohne Vererbung, ungültige Konfiguration/Transportformate, kumulative
Advert-/Hop-/Scopegrenzen, Direct/TRACE, drei Modi, Instanzisolierung, Altdateien,
RX ohne TX, Scopeprüfung vor Dedup und spätere Duplicate-Diagnose.

Abschlusslauf: **506 Projekttests bestanden** (21,06 s), davon **56 neue Regionsfälle**.
Die vollständige **Core-Suite: 1.827 Tests bestanden** (73,56 s). Der Offlinecheck
von `config.example.toml` und `git diff --check` sind ebenfalls erfolgreich.
Keine Hardwarekontakte oder RF-TX; TCP-Integration ausschließlich mit lokalen
Loopback-Testmodems. Keine Änderungen an Diensten oder `config.local.toml`.

Offen: nachweislich kompatibler sicherer privater Keystore; echte Home-/Default- und
Reply-Scope-Integration bei späteren Repeaterdiensten; Hotreload/Policyrevisionen;
separate quellenbelegte Direct-Policies. Multi-Radio-, Bridge-/Egress-ACLs und
Scheduler-Alters-/Überlastpolicy bleiben eigene spätere Arbeiten.

```sh
.venv/bin/python -m pytest -q
.venv/bin/python -m pytest -o addopts= -q .research/openhop_core/tests
.venv/bin/python -m meshcore_repeater.cli --config config.example.toml --check-config
```
