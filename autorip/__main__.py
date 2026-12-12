# SPDX-License-Identifier: GPL-3.0-or-later
"""Einstiegspunkt: ``python3 -m autorip`` bzw. ``autorip``.

Startet den Dienst mit Web-Oberfläche (Standard: http://127.0.0.1:8765/):
  * CD einlegen -> rippen, MusicBrainz-Tags, Cover (mit „CD 1/2/…“-Schild bei Boxen), auswerfen
  * Bibliothek & Verlauf, Tags/Cover nachträglich ändern
  * Synchronisation auf ein Netzlaufwerk (smb://…)
"""
import argparse
import os
import shutil
import sys

from . import __version__, app, config


def main(argv=None):
    p = argparse.ArgumentParser(prog="autorip",
                                description="Audio-CDs automatisch digitalisieren – Dienst mit Web-Oberfläche")
    p.add_argument("--config", default=config.CONFIG_FILE, help="Einstellungsdatei (Standard: %(default)s)")
    p.add_argument("--port", type=int)
    p.add_argument("--host")
    p.add_argument("--out", help="Musikordner (überschreibt die Einstellung)")
    p.add_argument("--no-drive", action="store_true", help="CD-Laufwerk nicht überwachen")
    p.add_argument("--version", action="version", version=f"autorip {__version__}")
    args = p.parse_args(argv)

    config.migrate_legacy_dirs()
    config.CONFIG_FILE = args.config
    cfg = config.load_config(args.config)
    if not os.path.exists(args.config):
        config.save_config(cfg, args.config)
    for k in ("port", "host", "out"):
        if getattr(args, k) is not None:
            cfg[k] = getattr(args, k)
    missing = [t for t in ("cdparanoia", "lame", "eject") if not shutil.which(t)]
    if missing and not args.no_drive:
        sys.exit("Fehlt: sudo apt install " + " ".join(missing))
    app.run(cfg, drive=not args.no_drive)


if __name__ == "__main__":
    main()
