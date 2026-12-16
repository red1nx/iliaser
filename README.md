# iliaser

Lädt die Dateien aus deinen ILIAS-Kursen in eine übersichtliche Ordnerstruktur.
Welche Kurse geladen werden und wie die Ordner heißen, bestimmt dein
ILIAS-**Dashboard**. Standardmäßig werden **nur PDFs** geladen.

iliaser liest nur: Es lädt nichts hoch, tritt nichts bei, meldet nichts ab und
öffnet keine Tests oder Übungen.

## Einrichten

macOS und Linux:

```bash
./run.sh setup
```

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File .\run.ps1 setup
```

Das lädt uv, Python und Chromium in den Projektordner (gut 1 GB). Auf einem
frischen Linux können Systembibliotheken für Chromium fehlen. Die Fehlermeldung
nennt sie dann; installieren musst du sie selbst.

## Benutzen

| Befehl | Wirkung |
|---|---|
| `./run.sh login <ilias-url>` | Öffnet ein Browserfenster. Du loggst dich ein, der Rest geht automatisch. |
| `./run.sh login <ilias-url> --terminal` | Login ohne Fenster, zum Beispiel auf einem Server (siehe unten). |
| `./run.sh check` | Prüft, ob die Sitzung noch gilt. |
| `./run.sh courses` | Zeigt die Einträge deines Dashboards mit ihrer `ref_id`. |
| `./run.sh sync --dry-run` | Zeigt, was geladen würde, ohne etwas zu laden. |
| `./run.sh sync` | Lädt neue und geänderte Dateien. |
| `./run.sh test` | Startet die Tests. |

Unter Windows steht überall `.\run.ps1` statt `./run.sh`.

Zusätze für `sync`: `--target PFAD` (anderer Zielordner), `--course REF_ID` (nur
dieser Eintrag, mehrfach möglich), `--details` (nicht unterstützte Objekte
einzeln auflisten).

ILIAS beendet Sitzungen nach einiger Zeit ohne Aktivität. iliaser meldet das und
bittet um einen neuen Login. Der nächste `sync` macht dann dort weiter.

Als `<ilias-url>` reicht die Adresse deiner Hochschule, zum Beispiel
`www.ilias.fh-dortmund.de`. Beim nächsten Mal genügt `./run.sh login`.

## Login ohne Fenster

```bash
./run.sh login <ilias-url> --terminal
```

Ein unsichtbarer Browser öffnet die Anmeldeseite, und du antwortest im Terminal:

```text
Anmeldeweg:
  1) SSO (zentrale Anmeldung der Hochschule)
  2) ILIAS-Konto (Anmeldename und Passwort)
Nummer: 1
[login.microsoftonline.com] Anmeldename oder E-Mail: …
[login.microsoftonline.com] Passwort (bleibt unsichtbar):
Bestätige in deiner Authenticator-App die Zahl 47 …
```

- In eckigen Klammern steht der Server, an den deine Eingabe geht. Prüfe ihn, bevor
  du das Passwort eingibst.
- Das Passwort wird nicht gespeichert. Nach drei Fehlversuchen bricht iliaser ab,
  damit dein Konto nicht gesperrt wird.
- Als zweiter Faktor gehen die Bestätigung in der Authenticator-App und Einmalcodes.
  Passkeys, Windows Hello, Sicherheitsschlüssel und Captchas brauchen ein Fenster.
- Seiten, die iliaser nicht kennt, zeigt es an und bricht dann ab. Nutzungsbedingungen
  bestätigt es nie für dich.
- Unter Linux ohne grafische Oberfläche startet dieser Weg auch ohne `--terminal`.

Klappt das an deiner Hochschule nicht, geht `./run.sh login <ilias-url> --cookie`: Du
loggst dich in einem Browser ein, auch auf einem anderen Gerät, und fügst den
Sitzungs-Cookie im Terminal ein. Die Anleitung dazu zeigt der Befehl.

Auch ohne Fenster gilt: Läuft die Sitzung ab, musst du dich neu einloggen.

## Ordnerstruktur

```text
downloads/<Dashboard-Kategorie>/<Kurs>/<Ordner in ILIAS>/<Datei>
```

- Jeder Ordner wird mit allen Unterordnern gelesen, auch Cloud-Ordner (Sciebo).
- Die Kategorien kommen aus der Gruppierung auf dem Dashboard. Stellst du dort
  die Sortierung um, ändern sich die Ordnernamen für neue Dateien.
- Nur im Seitentext verlinkte Dateien und Ordner landen in `Verlinkt/`.

## Einstellungen: config.toml

Die Datei wird beim ersten Aufruf angelegt und danach nie überschrieben. Fehlt
eine Einstellung, gilt der Standard.

```toml
[allgemein]
ziel = "downloads"
pause_sekunden = 1.0
dateitypen = ["pdf"]
ausschliessen = [123456, "Titel eines Kurses"]

[kursnamen]
123456 = "Mathe 1"
```

`dateitypen` legt fest, was geladen wird:

| Wert | Bedeutung |
|---|---|
| `["pdf"]` | nur PDFs (Standard) |
| `["pdf", "docx", "zip"]` | diese Endungen |
| `["alle"]` | alles **außer Videos** |
| `["pdf", "video"]` | PDFs und Videos |
| `["alle", "video"]` | wirklich alles |

Wegen des Typs übersprungene Dateien zählt `sync` am Ende auf.

## Was mit vorhandenen Dateien passiert

- iliaser löscht und überschreibt nie eine deiner Dateien.
- Ändert sich eine Datei in ILIAS, kommt die neue Fassung mit Datum dazu:
  `Skript (2026-11-01).pdf`.
- Liegt dort schon eine fremde Datei mit diesem Namen, heißt die geladene
  `Skript (2).pdf`.
- Löschst oder verschiebst du eine geladene Datei, wird sie beim nächsten `sync`
  erneut geladen.
- Neue Namen in `config.toml` gelten nur für neue Dateien.
- Was geladen wurde, steht in `state.json`. Ohne diese Datei lädt iliaser alles
  noch einmal, als `… (2).pdf` neben den vorhandenen.

## Grenzen

- Nicht geladen werden zum Beispiel Weblinks, Foren, Tests, Übungen, Lernmodule
  und eingebettete Videos. `sync` listet die Typen am Ende auf.
- Geprüft mit ILIAS 9 (FH Dortmund). Die Link-Formen aus ILIAS 8 und 10 sind
  berücksichtigt, aber nicht an einer echten Instanz getestet.
- Kurse in Kachelansicht werden als „Unbekannte Darstellung“ gemeldet.
- `run.ps1` und Linux sind noch nicht getestet.

## Sicherheit

`session.json` enthält deine Anmeldung. Wer sie hat, kann ILIAS in deinem Namen
benutzen, solange die Sitzung gilt. Gib sie nicht weiter. Sie ist nur für dein
Benutzerkonto lesbar und steht wie die Downloads in `.gitignore`. Gespeichert werden
nur die Cookies von ILIAS, nicht die des SSO-Anbieters und nie dein Passwort.

## Deinstallieren

1. Sichere `downloads/`, falls du die Dateien behalten willst.
2. Lösche den Projektordner. Darin liegen Programm, Python, Browser, Caches und
   deine Anmeldung (`session.json`). Auf dem Server läuft die Sitzung danach von
   selbst ab. Ein Abmelden in deinem normalen Browser beendet sie nicht.

Unter **macOS** legt das sichtbare Login-Fenster außerdem kleine Dateien außerhalb
des Projektordners an. Das lässt sich nicht verhindern. Andere Programme, die
„Chrome for Testing“ benutzen, teilen sich diese Dateien. Wenn das bei dir nicht
der Fall ist, kannst du sie löschen:

```bash
rm -r ~/Library/"Application Support"/Google/"Chrome for Testing"
```

```bash
rm ~/Library/Preferences/com.google.chrome.for.testing.plist
```

```bash
rm -r "$(getconf DARWIN_USER_CACHE_DIR)"com.google.chrome.for.testing*
```

Unter Windows und Linux ist noch nicht geprüft, ob Chromium dort Spuren außerhalb
des Projektordners hinterlässt.
