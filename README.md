# autorip

**Digitize audio CDs automatically – made for kids' audio plays.**

Insert a CD and autorip does the rest: it rips and encodes to MP3, looks the disc up on
MusicBrainz, writes correct ID3 tags, embeds cover art into every file, ejects the disc and
syncs the result to your NAS. A small web UI shows the progress, lets you pick between
several matches and fix tags or covers afterwards.

> 🇩🇪 Deutsche Anleitung: [README.de.md](README.de.md). The web UI is currently German only.

![Covers of a 3-CD set with coloured CD 1 / CD 2 / CD 3 badges](docs/screenshots/covers.png)

## Screenshots

| Ripping in progress | Library |
|---|---|
| ![Status page while a CD is being ripped](docs/screenshots/status.png) | ![Library with covers, disc numbers and NAS status](docs/screenshots/library.png) |
| **Editor with album search & autocomplete** | **NAS sync** |
| ![Album editor with autocomplete suggestions from MusicBrainz and iTunes](docs/screenshots/editor.png) | ![NAS sync status and controls](docs/screenshots/sync.png) |

<sub>Screenshots show a demo library with made-up audio plays and generated covers.</sub>

## Features

- **Fully automatic pipeline:** `cdparanoia` → `lame` (VBR `-V2`) → ID3v2.3 tags → cover → eject → NAS sync.
  Ripping starts immediately while metadata is being looked up.
- **Metadata from MusicBrainz** (disc ID lookup, CD stubs). Fuzzy TOC matches are flagged as
  "uncertain" and are never applied automatically.
- **Cover art in every MP3** (plus `folder.jpg`) from the Cover Art Archive, iTunes and Deezer.
  Several hits → you click the right one. No hit → web image search
  ([serper.dev](https://serper.dev) or Brave API key, otherwise a DuckDuckGo tab; drag & drop or paste the image).
- **Multi-disc sets get a coloured "CD 1", "CD 2", … badge on the cover**, so children who
  can't read yet can still tell the discs apart. Albums are tagged "Album (CD1)" so players
  don't merge them (optional).
- **Web UI** (`http://127.0.0.1:8765/`): live progress, library, history, settings and an editor
  with **album search and autocomplete** (MusicBrainz + iTunes) to fix tags, track titles,
  disc numbers and covers later. Files and folders are renamed accordingly.
- **Robust ripping:** an unreadable track gets a time limit, then a second attempt without
  error correction, then it is skipped (and reported) instead of blocking for hours.
- **One-way NAS sync** via GNOME/gvfs (`smb://…`) with status and controls in the UI.
  autorip only ever deletes files on the NAS that it copied there itself.
- Runs as a **systemd user service** and starts at login.

## Requirements

- Linux with a CD/DVD drive. Developed and tested on **Ubuntu 22.04**; other Debian-based
  distributions should work.
- Python ≥ 3.10
- Command-line tools: `cdparanoia`, `lame`, `eject`; optional `gio` (gvfs-backends) for SMB,
  `notify-send` for desktop notifications, `xdg-open` to open the browser.

## Installation

```sh
git clone https://github.com/jfeldmaier/autorip.git ~/autorip
cd ~/autorip
./install.sh
```

`install.sh` installs the Debian packages listed below (via `sudo apt-get`), sets up the
systemd user service and a start-menu entry. Then open **http://127.0.0.1:8765/** and set your
music folder and (optionally) the NAS target under *Einstellungen* (settings).

Without the installer:

```sh
sudo apt install cdparanoia lame eject gvfs-backends libnotify-bin fonts-dejavu-core \
    python3-libdiscid python3-musicbrainzngs python3-mutagen python3-pil python3-requests
python3 -m autorip            # from the project folder
python3 -m autorip --help     # --port, --host, --out, --config, --no-drive
```

or `pip install .` (needs `libdiscid-dev` to build `python-libdiscid`) and run `autorip`.

Service control:

```sh
systemctl --user status autorip
systemctl --user restart autorip
journalctl --user -u autorip -f
```

## Configuration

Settings are edited in the web UI and stored in `~/.config/autorip/config.json` (mode 600).

| Key | Default | Meaning |
|---|---|---|
| `out` | XDG music folder | Where albums are written (`Artist - Album/NN - Artist - Title.mp3`) |
| `device` | `/dev/cdrom` | CD drive |
| `nas_target` | *(empty)* | `smb://host/share/folder/` or a local path; empty disables sync |
| `auto_sync` | `true` | Sync automatically after each CD/edit (after a first manual sync) |
| `genre` | `Kinderhörspiel` | Genre tag |
| `lame` | `-V2` | lame options |
| `cover_size` | `600` | Cover size in pixels |
| `album_suffix` | `true` | Append " (CDn)" to album names of multi-disc sets |
| `ask_always` | `false` | Always ask, even for unique matches |
| `track_timeout_factor` | `3.0` | Time limit per track = factor × track length (min. 3 min) |
| `serper_key` / `brave_key` | *(empty)* | Optional web image search; also via `SERPER_API_KEY` / `BRAVE_API_KEY` |
| `host` / `port` | `127.0.0.1` / `8765` | Web UI address |

Data (history, original covers without badge, sync manifest): `~/.local/share/autorip/`.

## Security & privacy

- The web UI has **no login**. By default it only listens on `127.0.0.1`. If you set
  `host` to `0.0.0.0`, everybody on your network can edit your library.
- Requests from other websites in your browser are rejected (host-header check against DNS
  rebinding; state-changing requests need a custom header, so cross-site requests fail).
- External services contacted: MusicBrainz and Cover Art Archive (disc ID / search terms),
  iTunes Search API and Deezer API (search terms), serper.dev / Brave (only with a key),
  and any image URL you choose. Nothing else is sent anywhere.
- Please respect the terms of use of these services. MusicBrainz asks for at most one request
  per second; autorip throttles accordingly.

## Project layout

```
autorip/
  __main__.py   command line entry point
  app.py        service: drive watcher, job per CD, startup/shutdown
  server.py     HTTP server, JSON API
  config.py     settings
  disc.py       disc ID, track-by-track ripping with timeouts/retries
  metadata.py   MusicBrainz lookup, album suggestions (MusicBrainz, iTunes)
  covers.py     cover search (Cover Art Archive, iTunes, Deezer, web)
  artwork.py    image loading, square crop, CD badge
  tags.py       file/folder names, ID3 tags
  library.py    albums on disk, history, editing
  nassync.py    one-way NAS sync
  ui/index.html single-page web UI (vanilla JS, no build step)
tests/          unit tests (unittest)
contrib/        systemd unit and desktop entry
docs/           screenshots
```

## Development

```sh
python3 -m unittest discover -s tests -t .
ruff check .
```

Tests run with a temporary `HOME`, so your real settings and library are never touched.
CI runs lint and tests on every push (`.github/workflows/ci.yml`).

## Dependencies and licenses

| Component | Used for | License |
|---|---|---|
| [mutagen](https://github.com/quodlibet/mutagen) | ID3 tags | GPL-2.0-or-later |
| [musicbrainzngs](https://github.com/alastair/python-musicbrainzngs) | MusicBrainz API | BSD-2-Clause (parts ISC) |
| [python-libdiscid](https://github.com/sebastinas/python-libdiscid) | disc ID | MIT |
| [libdiscid](https://musicbrainz.org/doc/libdiscid) | disc ID (C library) | LGPL-2.1-or-later |
| [Pillow](https://python-pillow.org/) | image processing | MIT-CMU (HPND) |
| [requests](https://requests.readthedocs.io/) | HTTP | Apache-2.0 |
| cdparanoia | ripping (external program) | GPL-2.0-or-later (libraries LGPL-2.1-or-later) |
| LAME | MP3 encoding (external program) | LGPL-2.0-or-later |
| eject, gio/gvfs, notify-send | external programs, optional except eject | GPL-2.0-or-later / LGPL-2.0-or-later / LGPL-2.1-or-later |
| DejaVu Sans (system font, not bundled) | badge text | Bitstream Vera / public domain |

No third-party code or assets are bundled in this repository. External programs are called as
separate processes. Metadata from MusicBrainz is CC0; cover images belong to their respective
rights holders and are only downloaded for your personal copies.

## License

Copyright (C) 2026 jfeldmaier

autorip is free software: you can redistribute it and/or modify it under the terms of the
**GNU General Public License, version 3 or (at your option) any later version**. See [LICENSE](LICENSE).

GPL was chosen because autorip links against mutagen (GPL-2.0-or-later).
