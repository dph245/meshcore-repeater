# Kontrollierter erster Hardware-/Live-TX-Test

Diese Schritte wurden dokumentiert, **nicht ausgeführt**. Genau ein freigegebenes
OpenHop-Labormodem und ein zweites, unabhängig betriebenes MeshCore-Gerät verwenden.
Das andere vorhandene OpenHop-Modem bleibt in seinem bisherigen Repeaterbetrieb.
Keine Firmware flashen, kein Gerät umkonfigurieren und keine Dienste automatisch
stoppen. Ist das Labormodem belegt, Test verschieben oder einen freien Testaufbau
bereitstellen; kein zweiter Client gegen einen produktiven Modembesitzer.

## 1. Offline vorbereiten

1. `python -m pytest -q` ausführen. Kein Hardware-Endpunkt wird dabei verwendet.
2. Bestehende lokale Konfiguration sichern; genau einen freigegebenen Host/Port
   eintragen, `mode = "observe"`, `format = "jsonl"`. `--check-config` ausführen.
3. Bereits vorhandene Funkparameter beider Geräte aus ihrer dokumentierten
   Konfiguration vergleichen: Frequenz, BW, SF, CR, Syncword und Preamble müssen
   zum Testnetz passen. Der Host kann dies nicht aus den Default-Treiberlogs erkennen.
   Bei Abweichungen abbrechen; dieses Verfahren konfiguriert nichts um.
4. Airtime-Profil in TOML an die vorhandenen Werte anpassen. Sendeleistung,
   Frequenzzulässigkeit und Betriebsbedingungen des bestehenden Aufbaus vor einer
   späteren RF-Freigabe eigenständig prüfen. Budgetfaktor 99 ist nur Host-Pacing.
5. `meshcore-repeater --config config.local.toml --init-identity` genau einmal
   ausführen. Öffentlichen Schlüssel notieren; privaten Schlüssel nicht kopieren,
   anzeigen, in Tickets/Logs aufnehmen oder im Repository ablegen. Private Backups
   separat schützen. Einen vorhandenen Schlüssel stattdessen weiterverwenden.

## 2. Observe

```sh
meshcore-repeater --config config.local.toml
```

Auf dem unabhängigen MeshCore-Gerät bewusst eine einzelne Testnachricht/ein Advert
initiieren. RX-Log muss Typ, Pfad, MeshCore-ID, Raw-SHA256, Länge und Pegel zeigen.
Nur AUTH/PING/RX_START dürfen am TCP-Modem ankommen; es darf kein TX_REQUEST von
diesem Prozess geben. Mit Ctrl-C beenden und vollständiges Prozessende abwarten.
Die zweite bestehende OpenHop-Installation bleibt unberührt.

## 3. Simulate

`mode = "simulate"` setzen und denselben Startbefehl verwenden. Eine neue,
eindeutige Nachricht am unabhängigen Gerät erzeugen. Erwartung:

- `rx` für jedes beobachtete Exemplar; `tx_simulated` für eine zugelassene Weiterleitung.
- Flood: eigener Public-Key-Präfix im Pfad angehängt, Payloadlänge/MeshCore-ID gleich,
  Rohhash und Paketgröße verändert. Duplikate im 30-s-Fenster ohne weitere Weiterleitung.
- Direct: nur weiterleiten, wenn unser Public-Key-Präfix nächster Hop ist; diesen
  Pfadanteil entfernen. Ohne vorgegebene Route ist dieser Teil mit zwei Geräten
  nicht zwangsläufig erreichbar. Automatisierte Tests decken ihn lokal ab.
- Am TCP-Modem weiterhin **kein** CAD_REQUEST/TX_REQUEST/SET_CONFIG.

Ctrl-C, vollständiges Ende prüfen. Eventuell gestartete Aufzeichnung enthält nur
Metadaten und Hashes, keine Tokens oder Schlüssel. Reconnect kann durch eine
bewusste Trennung ausschließlich der Testverbindung geprüft werden; keine fremden
Services dafür stoppen. Nach Reconnect keine alten wartenden TX nachspielen.

## 4. Bewusste Livefreigabe – erst nach erfolgreicher Simulation

Vorher die [Forwarding-Analyse](forwarding-analysis.md) beachten: Ein isolierter
gewöhnlicher REQ-Flood-Test mit 1-/2-Byte-Pfad ist untersucht. Der fixierte Core
setzt nicht alle Firmware-Payloadregeln durch und scheitert bei TRACE 63→64.
Keine pauschale Freigabe für unselektierten Netzverkehr daraus ableiten; wenn der
Testverkehr nicht isolierbar ist, bis zur Klärung dieser Grenzen `simulate` belassen.


Nur für den jetzt freigegebenen, beaufsichtigten Test `mode = "repeater"` setzen.
Ohne Flag muss der Start fehlschlagen, bevor eine Verbindung entsteht:

```sh
meshcore-repeater --config config.local.toml
```

Der folgende Befehl ist der **bewusste Schritt in echten RF-Sendebetrieb**:

```sh
meshcore-repeater --config config.local.toml --enable-rf-tx
```

Kein Autostart/Servicefile mit diesem Flag einrichten. Es werden keine eigenen
Start-Adverts erzeugt, aber bereits vorhandener eingehender Netzverkehr kann
unmittelbar weitergeleitet werden. Daher ein kontrolliertes Testnetz verwenden.
Eine einzelne neue Testnachricht vom unabhängigen MeshCore-Gerät auslösen.
Erwartung: RX → Jitter/Budget → CAD frei → TX_REQUEST → TX_DONE → RX_START;
`tx_result.success = true`, eigener Hop im weitergeleiteten Paket.
Bei Busy/CAD-Timeout darf kein TX_REQUEST erfolgen. TX_DONE bestätigt nur das
Modem, nicht die erfolgreiche Zustellung beim unabhängigen Gerät.

Das unabhängige Gerät kann sein eigenes zurückkehrendes Paket bereits per Dedup
unterdrücken. Falls es Roh-RX-/Trace-Diagnostik unterstützt, damit Pfad und
Paketkennung nachweisen; eine sichtbare Chat-Nachricht allein ist kein Relay-Nachweis.
Ohne solche Diagnose sind mit zwei Geräten nur RX und Modem-TX-Bestätigung
nachweisbar. End-to-End-Reichweiten-/Mehrhopnachweis benötigt später einen weiteren
Empfänger oder geeignete RF-Messtechnik.

## 5. Beenden und protokollieren

Ctrl-C; keine neuen TX mehr zulassen, Task-/Threadende prüfen. Ein bereits laufendes
Modem-TX kann noch fertig werden. `mode = "observe"` zurücksetzen; nächster Start
ohne Freigabeflag. Keine automatische Rückkehr in Livebetrieb.

Festhalten: Softwarecommit, Firmwareversionen (nur lesen), bestehende Funkparameter,
öffentlicher Schlüssel, Betriebsmodus, Testzeit, anonymisierte RX/TX-Metadaten,
Nachweis des Pfads, CAD-Verhalten, Reconnect/Stop-Ergebnis und Empfangslücken.
Abbruch bei unerwarteten Befehlen, falschem Pfad, TX ohne Freigabe, wiederholten
Sendungen derselben gewöhnlichen MeshCore-ID im Dedupfenster oder unklarer
Modemzuständigkeit. Nicht durch Änderungen an anderen laufenden Geräten „reparieren“.
