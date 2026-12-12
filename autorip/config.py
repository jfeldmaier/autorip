# SPDX-License-Identifier: GPL-3.0-or-later
"""Einstellungen laden/speichern (~/.config/autorip/config.json)."""
import json
import os
import subprocess

CONFIG_FILE = os.path.expanduser("~/.config/autorip/config.json")


def migrate_legacy_dirs():
    """Bis Version 2.1.0 hieß das Projekt cdrip: alte Einstellungs- und Datenordner übernehmen."""
    for base in ("~/.config", "~/.local/share"):
        old = os.path.expanduser(base + "/cdrip")
        new = os.path.expanduser(base + "/autorip")
        if os.path.isdir(old) and not os.path.exists(new):
            os.rename(old, new)


def default_music_dir():
    """XDG-Musikordner (z. B. ~/Musik oder ~/Music)."""
    try:
        d = subprocess.run(["xdg-user-dir", "MUSIC"], capture_output=True, text=True, timeout=5).stdout.strip()
        if d and d != os.path.expanduser("~"):
            return d
    except (OSError, subprocess.SubprocessError):
        pass
    return os.path.expanduser("~/Music")


DEFAULTS = {
    "out": "",  # leer = XDG-Musikordner
    "device": "/dev/cdrom",
    "genre": "Kinderhörspiel",
    "lame": "-V2",
    "cover_size": 600,
    "album_suffix": True,
    "auto_eject": True,
    "ask_always": False,
    "open_browser": True,
    "nas_target": "",  # z. B. smb://nas.local/freigabe/ordner/ – leer = keine Synchronisation
    "auto_sync": True,
    "serper_key": "",
    "brave_key": "",
    "host": "127.0.0.1",
    "port": 8765,
    "track_timeout_factor": 3.0,
}
SECRET_KEYS = ("serper_key", "brave_key")


def load_config(path=CONFIG_FILE):
    cfg = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except (OSError, ValueError):
        pass
    old_key = os.path.expanduser("~/.config/autorip/brave_api_key")  # Version 1
    if not cfg["brave_key"] and os.path.exists(old_key):
        cfg["brave_key"] = open(old_key).read().strip()
    if not cfg.get("out"):
        cfg["out"] = default_music_dir()
    for env, k in (("SERPER_API_KEY", "serper_key"), ("BRAVE_API_KEY", "brave_key")):
        if os.environ.get(env):
            cfg[k] = os.environ[env]
    return cfg


def save_config(cfg, path=None):
    path = path or CONFIG_FILE
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(cfg, f, ensure_ascii=False, indent=1)
    os.chmod(path, 0o600)
