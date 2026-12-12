# autorip – Audio-CDs automatisch digitalisieren

> 🇬🇧 English: [README.md](README.md)

![Cover einer 3-CD-Box mit farbigen Schildern CD 1 / CD 2 / CD 3](docs/screenshots/covers.png)

CD einlegen, den Rest erledigt autorip: rippen, als MP3 speichern, bei MusicBrainz nachschlagen,
ID3-Tags schreiben, das Cover in jede Datei einbetten, die CD auswerfen und alles aufs NAS
übertragen. Gemacht für Kinder-Hörspiele: Bei Mehrfach-CDs bekommt das Cover ein farbiges
Schild „CD 1“, „CD 2“ …, damit auch Kinder, die noch nicht lesen können, die richtige CD finden.

## Screenshots

| CD wird gerippt | Bibliothek |
|---|---|
| ![Status, während eine CD gerippt wird](docs/screenshots/status.png) | ![Bibliothek mit Covern, CD-Nummern und NAS-Status](docs/screenshots/library.png) |
| **Bearbeiten mit Album-Suche und Vorschlägen** | **NAS-Synchronisation** |
| ![Bearbeiten-Dialog mit Vorschlägen von MusicBrainz und iTunes](docs/screenshots/editor.png) | ![Status und Knöpfe der NAS-Synchronisation](docs/screenshots/sync.png) |

<sub>Die Screenshots zeigen eine Demo-Bibliothek mit erfundenen Hörspielen und gezeichneten Covern.</sub>

## Installation (Ubuntu/Debian)

```sh
git clone https://github.com/jfeldmaier/autorip.git ~/autorip
cd ~/autorip
./install.sh
```

Das Skript installiert die nötigen Pakete (mit `sudo apt-get`), richtet den Hintergrunddienst
ein (startet automatisch beim Anmelden) und legt den Startmenü-Eintrag „CDs digitalisieren“ an.
Danach **http://127.0.0.1:8765/** öffnen und unter *Einstellungen* Musikordner und – falls
gewünscht – das Netzlaufwerk eintragen.

```
systemctl --user start autorip      # starten
systemctl --user stop autorip       # stoppen
systemctl --user restart autorip    # nach Änderungen an Port/Host
journalctl --user -u autorip -f     # Protokoll
```

## Web-Oberfläche
- **Status:** aktuelle CD mit Fortschritt (gelesen/kodiert), Abbrechen-Knopf, zuletzt verarbeitete CDs, Protokoll.
  Ist eine Auswahl nötig, öffnet sich die Auswahl automatisch (dazu eine Desktop-Benachrichtigung).
  Wird eine Daten-CD (z. B. ein PC-Spiel) eingelegt, erscheint ein Hinweis mit Auswerfen-Knopf.
- **Bibliothek:** alle Alben im Musikordner mit Cover, CD-Nummer, Datum und NAS-Status.
  Ein Klick auf ein Album öffnet die Bearbeitung: Tags, Titel, CD x von y und Cover ändern.
  Oben im Dialog gibt es die **Album-Suche mit Vorschlägen** (MusicBrainz + iTunes, erscheinen beim
  Tippen; Pfeiltasten/Enter oder Klick; das letzte Wort darf unvollständig sein, z. B. „regenbogenf“).
  Ein Vorschlag übernimmt Interpret, Album, Jahr, CD x von y, alle Titel und das Cover; bei Boxen
  lässt sich die passende CD wählen. Dateien und Ordner werden auf Wunsch passend umbenannt.
  Das CD-Schild wird aus dem gespeicherten Originalcover neu gezeichnet, also nie doppelt.
- **Verlauf:** wann welche CD überspielt oder bearbeitet wurde.
- **Synchronisation:** Status, Fortschritt und die Knöpfe „Jetzt synchronisieren“, „Abbrechen“,
  „Prüfen“ (zeigt nur, was passieren würde) und „Netzlaufwerk verbinden“. Dazu der Schalter für die Automatik.
- **Einstellungen:** Ordner, NAS-Ziel, Genre, Qualität, API-Schlüssel, Verhalten.

## Ablauf pro CD
1. Das Rippen startet sofort (cdparanoia → lame `-V2`), gleichzeitig läuft die Erkennung über MusicBrainz.
2. Bei einem eindeutigen Treffer mit passendem Cover läuft alles automatisch. Sonst kommt die Auswahl:
   Treffer wählen, Felder korrigieren, Cover anklicken.
3. Cover-Quellen: Cover Art Archive (exakt), Cover der vorherigen CD derselben Box, iTunes, Deezer.
   Mehrere Treffer → Auswahl per Klick. Keine Treffer → Websuche:
   - mit **serper.dev**-Schlüssel (kostenlos, 2.500 Suchen, keine Kreditkarte) oder Brave-Schlüssel:
     Treffer direkt in der Auswahl
   - ohne Schlüssel: Die DuckDuckGo-Bildersuche öffnet sich. Das Bild auf die Seite ziehen oder mit Strg+V einfügen.
4. Mehrere CDs: farbiges Schild „CD 1“, „CD 2“ … auf dem Cover. Das Album heißt dann „Album (CD1)“.
5. ID3v2.3-Tags mit Cover in jeder MP3, dazu `folder.jpg`. Danach wird die CD ausgeworfen und mit dem NAS synchronisiert.
6. Wird eine schon überspielte CD erneut eingelegt, kommt ein Hinweis und eine Rückfrage.
7. Unlesbare Titel: nach 3× Titellänge (mind. 3 min) zweiter Versuch ohne Fehlerkorrektur, danach wird der
   Titel ausgelassen (Hinweis im Status und Verlauf). 3 unlesbare Titel in Folge → CD wird abgebrochen.
8. MusicBrainz-Treffer, die nur über ähnliche Spurlängen gefunden wurden („unsicher“), werden nie automatisch
   übernommen – das sind oft völlig andere CDs.

## Synchronisation mit dem NAS
- Ziel z. B. `smb://nas.local/freigabe/ordner/` oder ein lokaler Pfad. SMB wird über das
  GNOME-Netzlaufwerk (gvfs) verbunden, mit den im Schlüsselbund gespeicherten Zugangsdaten.
- Die Übertragung geht nur in eine Richtung, vom PC zum NAS. Liegt eine Datei schon gleich groß auf dem NAS, wird sie nicht erneut kopiert.
- **Gelöscht wird auf dem NAS nur, was autorip selbst dorthin kopiert hat**, z. B. alte Dateinamen nach
  einer Umbenennung. Alle anderen Ordner auf dem NAS bleiben unangetastet.
- Die erste Synchronisation wird von Hand gestartet, danach läuft sie automatisch nach jeder CD oder Änderung.
  Ausstehendes wird alle 15 Minuten nachgeholt, etwa wenn das NAS aus war.

## Sicherheit
- Die Oberfläche hat **kein Passwort**. Standardmäßig ist sie nur am eigenen PC erreichbar (`127.0.0.1`).
  Mit `0.0.0.0` kann jeder im Heimnetz Alben bearbeiten.
- Anfragen fremder Webseiten an die Oberfläche werden abgewiesen.

## Dateien
- Programm: `autorip/` (Python-Paket), Start mit `python3 -m autorip`
- Einstellungen: `~/.config/autorip/config.json`
- Verlauf, Originalcover, Sync-Manifest: `~/.local/share/autorip/`

Lizenz: GPL-3.0-or-later, siehe [LICENSE](LICENSE). Abhängigkeiten und deren Lizenzen: siehe [README.md](README.md#dependencies-and-licenses).
