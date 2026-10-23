# MeshCore-Identitäten importieren und exportieren

Import und Export laufen direkt mit dem systemweiten Python 3 aus dem Repository.
Es sind weder venv noch pip noch zusätzliche Hostpakete erforderlich. Das Tool
verwendet dafür ausschließlich die Python-Standardbibliothek und arbeitet offline.

Im Repository ein privates Arbeitsverzeichnis anlegen:

```bash
mkdir -m 0700 identity-transfer
python3 tools/identity.py import --output identity-transfer/identity.key
python3 tools/identity.py export --input identity-transfer/identity.key --output identity-transfer/identity.hex
```

Import fragt den privaten Schlüssel verdeckt ab; ohne geeignetes Terminal bricht
er ab. Alternativ aus einer privaten Hexdatei lesen:

```bash
python3 tools/identity.py import --input identity-transfer/source.hex --output identity-transfer/identity.key
```

Eingabedateien müssen dem aktuellen Benutzer gehören, regulär sein und Modus `0600`
haben; ihr Elternverzeichnis braucht `0700`. Symlinks und mehrfach verlinkte Dateien
werden abgewiesen. Für neue Dateien gelten dieselben Rechte. Bestehende Ausgabepfade
werden niemals überschrieben. Erfolgreicher Import/Export bleibt ohne Terminalausgabe;
bei Fehlern endet das Tool mit Status 1, ohne Schlüsselmaterial auszugeben.

## Public Key separat im Docker-Image prüfen

Die Public-Key-Ableitung benötigt die bereits im Repeater-Image vorhandene
Kryptografiebibliothek. Für eine gerade importierte Datei beispielsweise im
Repository ausführen (vorhandenes Image `meshcore-repeater-west:local` verwenden):

```bash
docker run --rm --network none --read-only \
  --user "$(id -u):$(id -g)" --cap-drop ALL --security-opt no-new-privileges \
  --mount "type=bind,src=$(pwd)/identity-transfer,dst=/identity,readonly" \
  --entrypoint python meshcore-repeater-west:local \
  -m meshcore_repeater.identity_cli show-public --input /identity/identity.key
```

Das startet nur das Identity-Kommando ohne Netzwerkzugang, keinen Repeater.
Es zeigt ausschließlich den Public Key an und prüft auch reservierte Routingpräfixe.
Den angezeigten Public Key mit der bisherigen MeshCore-Identität vergleichen.
`show-public` auf dem Host ohne Kryptografiebibliothek verweist auf diese Anleitung;
Import und Export benötigen diese Bibliothek nicht. Compose und Dockerfile bleiben
unverändert. Das bestehende `meshcore-identity`-Kommando im Image bleibt verfügbar.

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
prüft beim Import/Export Länge, Hexcodierung und Clamping-Bits. Die separate
Public-Key-Prüfung nutzt `openhop_core.protocol.LocalIdentity` für die Ableitung
ohne erneutes Hashen und prüft reservierte Routingpräfixe. Ein erfolgreicher
Import allein bestätigt daher noch nicht die MeshCore-Verwendbarkeit.
Der Signaturpräfix hat keine separat prüfbare Prüfsumme; ein formal gültiger Schlüssel
beweist daher nicht, dass er zur gewünschten Identität gehört. Nichtkanonische
Skalare werden abgelehnt, auch wenn einzelne Firmwareversionen sie akzeptieren.

32-Byte-Seeds und das Format `seed || public-key` sind keine Importformate.
Vorhandene 32-Byte-Dateien aus der bisherigen Identity-Erzeugung bleiben vom
Repeater unterstützt, werden vom Konvertierungstool jedoch ausdrücklich abgelehnt.
Es erzeugt bei Fehlern keine Ersatzidentität. Für Container die importierte Datei
anschließend wie in [deployment.md](deployment.md) beschrieben für UID/GID 10001
bereitstellen; Produktivdateien niemals versehentlich ersetzen.
