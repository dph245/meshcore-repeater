# MeshCore-Identitäten importieren und exportieren

Nach Installation des Projekts (`python -m pip install -e .`) steht
`meshcore-identity` zur Verfügung; alternativ `python -m meshcore_repeater.identity_cli`.
Das Tool arbeitet vollständig offline und ändert keine Repeater-Konfiguration.

In einem eigenen Verzeichnis mit Modus `0700` arbeiten:

```bash
mkdir -m 0700 identity-transfer
cd identity-transfer
meshcore-identity import --output identity.key
meshcore-identity export --input identity.key --output identity.hex
meshcore-identity show-public --input identity.key
```

Import fragt den privaten Schlüssel verdeckt ab; ohne geeignetes Terminal bricht
er ab. Alternativ `meshcore-identity import --input source.hex --output identity.key`.
Eingabedateien müssen dem aktuellen Benutzer gehören, regulär sein und Modus `0600`
haben; ihr Elternverzeichnis braucht `0700`. Symlinks und mehrfach verlinkte Dateien
werden abgewiesen. Für neue Dateien gelten dieselben Rechte. Bestehende Ausgabepfade
werden niemals überschrieben. Alle drei Kommandos zeigen nur den Public Key an.
Den angezeigten Public Key mit der bisherigen MeshCore-Identität vergleichen.

Hexeingaben enthalten exakt 128 Hexzeichen, Groß-/Kleinschreibung ist beliebig;
äußere Leerzeichen/Zeilenumbrüche werden entfernt. Export verwendet Kleinbuchstaben
und einen abschließenden Zeilenumbruch. Die 64 Schlüsselbytes bleiben unverändert.
Exportdateien sind genauso geheim wie die binären Schlüssel.

## Format und Prüfung

Geprüft anhand des offiziellen MeshCore-Quellcodes:

- [keypair.c](https://github.com/meshcore-dev/MeshCore/blob/main/lib/ed25519/keypair.c):
  SHA-512 des Seeds, Clamping der ersten 32 Bytes, Public Key durch
  Ed25519-Basispunktmultiplikation dieses Skalars.
- [Identity.cpp](https://github.com/meshcore-dev/MeshCore/blob/main/src/Identity.cpp):
  `readFrom(64)` leitet den Public Key direkt ab; `validatePrivateKey` enthält
  das in den Tests verwendete bekannte private/öffentliche Schlüsselpaar und
  sperrt die Public-Key-Präfixe `00` und `ff`.

Das Tool akzeptiert das kanonische 64-Byte-Expanded-Format `scalar || nonce-prefix`,
prüft Länge, Hexcodierung, Clamping-Bits und reservierte Routingpräfixe. Es nutzt
`openhop_core.protocol.LocalIdentity` für die Ableitung ohne erneutes Hashen.
Der Signaturpräfix hat keine separat prüfbare Prüfsumme; ein formal gültiger Schlüssel
beweist daher nicht, dass er zur gewünschten Identität gehört. Nichtkanonische
Skalare werden abgelehnt, auch wenn einzelne Firmwareversionen sie akzeptieren.

32-Byte-Seeds und das Format `seed || public-key` sind keine Importformate.
Vorhandene 32-Byte-Dateien aus der bisherigen Identity-Erzeugung bleiben vom
Repeater unterstützt, werden vom Konvertierungstool jedoch ausdrücklich abgelehnt.
Es erzeugt bei Fehlern keine Ersatzidentität. Für Container die importierte Datei
anschließend wie in [deployment.md](deployment.md) beschrieben für UID/GID 10001
bereitstellen; Produktivdateien niemals versehentlich ersetzen.
