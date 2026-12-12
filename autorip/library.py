# SPDX-License-Identifier: GPL-3.0-or-later
"""Bibliothek: Alben im Musikordner lesen, Verlauf führen, Tags/Cover nachträglich ändern."""
import io
import json
import os
import re
import threading
import time
import uuid as uuidlib

from mutagen.id3 import ID3, ID3NoHeaderError
from PIL import Image

from .artwork import final_cover, jpeg_bytes, open_image, squarify
from .common import log
from .tags import folder_name, norm, track_filename, write_tags

DATA_DIR = os.path.expanduser("~/.local/share/autorip")
HISTORY_FILE = os.path.join(DATA_DIR, "history.json")
ORIG_DIR = os.path.join(DATA_DIR, "originals")      # Cover ohne CD-Schild, pro Album-UUID
RECENT_FILE = os.path.join(DATA_DIR, "recent.json")  # zuletzt gerippte Boxen (für CD 2, 3, …)

SUFFIX_RE = re.compile(r"\s*[\(\[]\s*CD\s*\d+\s*[\)\]]\s*$", re.I)


def _first(tags, key, default=""):
    f = tags.get(key)
    return str(f.text[0]) if f and f.text else default


def _num(s, default):
    m = re.match(r"\s*(\d+)", s or "")
    return int(m.group(1)) if m else default


def _of(s):
    m = re.match(r"\s*\d+\s*/\s*(\d+)", s or "")
    return int(m.group(1)) if m else None


def _load_json(path, default):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _save_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


class Library:
    def __init__(self, cfg):
        self.cfg = cfg
        self.lock = threading.RLock()
        self._cache = {}  # relpath -> (signature, album)
        os.makedirs(ORIG_DIR, exist_ok=True)

    @property
    def root(self):
        return os.path.expanduser(self.cfg["out"])

    # ------------------------------------------------------------ Verlauf
    def history(self):
        return _load_json(HISTORY_FILE, [])

    def add_history(self, entry):
        with self.lock:
            h = self.history()
            h.insert(0, dict(entry, time=time.time()))
            _save_json(HISTORY_FILE, h)

    def find_rip(self, disc_id):
        return next((h for h in self.history() if h.get("action") == "rip" and h.get("disc_id") == disc_id), None)

    # ------------------------------------------------------------ Boxen (mehrere CDs)
    def recent(self):
        rec = _load_json(RECENT_FILE, [])
        return [r for r in rec if os.path.exists(os.path.join(ORIG_DIR, r["uuid"] + ".jpg"))]

    def remember_box(self, meta):
        key = meta.get("release_id") or f"{norm(meta['artist'])}|{norm(meta['album'])}"
        with self.lock:
            rec = _load_json(RECENT_FILE, [])
            old = next((r for r in rec if r["key"] == key), None)
            done = sorted(set((old or {}).get("discs_done", []) + [meta["disc"]]))
            rec = [r for r in rec if r["key"] != key]
            rec.insert(0, {"key": key, "artist": meta["artist"], "album": meta["album"],
                           "year": meta.get("year", ""), "genre": meta.get("genre", ""),
                           "discs": meta["discs"], "discs_done": done,
                           "release_id": meta.get("release_id"), "uuid": meta["uuid"],
                           "time": time.time()})
            _save_json(RECENT_FILE, rec[:40])

    def find_box(self, meta, recent):
        key = meta.get("release_id") or f"{norm(meta['artist'])}|{norm(meta['album'])}"
        return next((r for r in recent if r["key"] == key), None)

    # ------------------------------------------------------------ Originalcover
    def save_original(self, uid, img):
        img.convert("RGB").save(os.path.join(ORIG_DIR, uid + ".jpg"), "JPEG", quality=92)

    def original_path(self, uid):
        p = os.path.join(ORIG_DIR, (uid or "") + ".jpg")
        return p if uid and os.path.exists(p) else None

    # ------------------------------------------------------------ Scannen
    def _album_dirs(self):
        root = self.root
        for d, subdirs, files in os.walk(root):
            subdirs[:] = sorted(s for s in subdirs if not s.startswith("."))
            if any(f.lower().endswith(".mp3") for f in files):
                yield os.path.relpath(d, root), sorted(f for f in files if f.lower().endswith(".mp3"))

    def scan(self):
        out = []
        seen = set()
        for rel, files in self._album_dirs():
            seen.add(rel)
            path = os.path.join(self.root, rel)
            try:
                sig = tuple((f, os.path.getmtime(os.path.join(path, f))) for f in files)
            except OSError:
                continue
            c = self._cache.get(rel)
            if not c or c[0] != sig:
                c = (sig, self._read_album(rel, files))
                self._cache[rel] = c
            out.append(c[1])
        for k in list(self._cache):
            if k not in seen:
                del self._cache[k]
        hist = self.history()
        rips = {}
        for h in reversed(hist):  # älteste zuerst
            if h.get("action") == "rip":
                rips.setdefault(h.get("uuid") or h.get("path"), h["time"])
        return [dict(a, ripped=rips.get(a["uuid"]) or rips.get(a["id"])) for a in out]

    def get(self, rel, fresh=True):
        path = os.path.join(self.root, rel)
        if not os.path.isdir(path) or os.path.relpath(path, self.root).startswith(".."):
            raise KeyError(rel)
        files = sorted(f for f in os.listdir(path) if f.lower().endswith(".mp3"))
        return self._read_album(rel, files)

    def _read_album(self, rel, files):
        path = os.path.join(self.root, rel)
        tracks = []
        first_tags = None
        for f in files:
            try:
                t = ID3(os.path.join(path, f))
            except (ID3NoHeaderError, Exception):  # noqa: BLE001
                t = {}
            if first_tags is None and t:
                first_tags = t
            tracks.append({"file": f, "title": _first(t, "TIT2", os.path.splitext(f)[0]),
                           "artist": _first(t, "TPE1"), "n": _num(_first(t, "TRCK"), 999),
                           "pos": _num(_first(t, "TPOS"), 1)})
        tracks.sort(key=lambda x: (x["pos"], x["n"], x["file"]))
        t = first_tags or {}
        album_full = _first(t, "TALB", os.path.basename(rel))
        disc = _num(_first(t, "TPOS"), 1)
        discs = _of(_first(t, "TPOS")) or 1
        m = re.search(r"CD\s*(\d+)\s*[\)\]]?\s*$", album_full, re.I)
        if m and discs == 1 and SUFFIX_RE.search(album_full):
            disc = int(m.group(1))
            discs = max(discs, disc)
        uid = _first(t, "TXXX:AUTORIP Album Id") or _first(t, "TXXX:CDRIP Album Id") or None  # bis 2.1.0: cdrip
        artist = _first(t, "TPE2") or _first(t, "TPE1")
        return {
            "id": rel, "folder": os.path.basename(rel), "artist": artist,
            "album": SUFFIX_RE.sub("", album_full), "album_tag": album_full,
            "year": _first(t, "TDRC")[:4] or _first(t, "TYER")[:4], "genre": _first(t, "TCON"),
            "disc": disc, "discs": discs,
            "tracks": [{"file": x["file"], "title": x["title"],
                        "artist": "" if x["artist"] == artist else x["artist"]} for x in tracks],
            "uuid": uid, "release_id": _first(t, "TXXX:MusicBrainz Album Id") or None,
            "has_original": bool(self.original_path(uid)),
            "mtime": max((os.path.getmtime(os.path.join(path, f)) for f in files), default=0),
        }

    # ------------------------------------------------------------ Cover lesen
    def embedded_cover(self, rel):
        path = os.path.join(self.root, rel)
        fj = os.path.join(path, "folder.jpg")
        for f in sorted(os.listdir(path)):
            if f.lower().endswith(".mp3"):
                try:
                    pics = ID3(os.path.join(path, f)).getall("APIC")
                except Exception:  # noqa: BLE001
                    pics = []
                if pics:
                    front = next((p for p in pics if p.type == 3), pics[0])
                    return front.data
                break
        for name in ("folder.jpg", "cover.jpg", "Folder.jpg", "Cover.jpg"):
            p = os.path.join(path, name)
            if os.path.exists(p):
                return open(p, "rb").read()
        return open(fj, "rb").read() if os.path.exists(fj) else None

    def cover_image(self, rel, original=True):
        """Originalcover (ohne CD-Schild), sonst das eingebettete Cover."""
        a = self.get(rel)
        if original and a["uuid"] and self.original_path(a["uuid"]):
            return Image.open(self.original_path(a["uuid"]))
        data = self.embedded_cover(rel)
        if not data:
            raise FileNotFoundError("kein Cover")
        return open_image(data)

    # ------------------------------------------------------------ Speichern (Nachbearbeitung)
    def save_album(self, rel, data, load_image):
        """data: artist, album, year, genre, disc, discs, tracks[{file,title,artist}], cover (src|None), rename."""
        with self.lock:
            old = self.get(rel)
            path = os.path.join(self.root, rel)
            uid = old["uuid"] or str(uuidlib.uuid4())
            meta = {
                "artist": data["artist"].strip(), "album": data["album"].strip(),
                "year": str(data.get("year", "")).strip(), "genre": data.get("genre", "").strip(),
                "disc": int(data["disc"]), "discs": int(data["discs"]), "uuid": uid,
                "release_id": data["release_id"] if "release_id" in data else old.get("release_id"),
                "release_group_id": data.get("release_group_id"),
                "tracks": [{"title": t["title"].strip() or f"Titel {i + 1}",
                            "artist": (t.get("artist") or "").strip() or None, "file": t["file"]}
                           for i, t in enumerate(data["tracks"])],
            }
            files_now = {t["file"] for t in old["tracks"]}
            if {t["file"] for t in meta["tracks"]} != files_now:
                raise ValueError("Dateien im Ordner haben sich geändert – bitte neu laden")

            size = int(self.cfg["cover_size"])
            src = data.get("cover")
            base = None
            if src and not src.startswith("album:"):
                base = squarify(load_image(src), size)
                self.save_original(uid, base)
            elif self.original_path(uid):
                base = Image.open(self.original_path(uid))
                base.load()
            elif (meta["disc"], meta["discs"]) != (old["disc"], old["discs"]):
                # altes Album ohne gespeichertes Original: eingebettetes Cover als Basis
                base = squarify(self.cover_image(rel), size)
            cover_data = jpeg_bytes(final_cover(base, meta["disc"], meta["discs"])) if base else None

            suffix = bool(self.cfg.get("album_suffix", True))
            for i, t in enumerate(meta["tracks"], 1):
                write_tags(os.path.join(path, t["file"]), meta, i, suffix, cover_data)
            if cover_data:
                with open(os.path.join(path, "folder.jpg"), "wb") as f:
                    f.write(cover_data)

            new_rel = rel
            if data.get("rename", True):
                # Dateien: erst auf Zwischennamen, dann auf Zielnamen (vermeidet Kollisionen)
                targets, used = [], set()
                for i, t in enumerate(meta["tracks"], 1):
                    name = track_filename(i, t["artist"] or meta["artist"], t["title"])
                    base_name, k = name, 2
                    while name.lower() in used:
                        name = base_name[:-4] + f" ({k}).mp3"
                        k += 1
                    used.add(name.lower())
                    targets.append((t["file"], name))
                if any(a != b for a, b in targets):
                    for a, _ in targets:
                        os.rename(os.path.join(path, a), os.path.join(path, a + ".autorip-ren"))
                    for a, b in targets:
                        os.rename(os.path.join(path, a + ".autorip-ren"), os.path.join(path, b))
                newname = folder_name(meta, suffix)
                if newname != os.path.basename(path):
                    newpath = os.path.join(os.path.dirname(path), newname)
                    if os.path.exists(newpath):
                        raise ValueError(f"Ordner '{newname}' existiert schon")
                    os.rename(path, newpath)
                    new_rel = os.path.relpath(newpath, self.root)
            self._cache.pop(rel, None)
            self.add_history({"action": "edit", "path": new_rel, "old_path": rel, "uuid": uid,
                              "artist": meta["artist"], "album": meta["album"],
                              "disc": meta["disc"], "discs": meta["discs"],
                              "tracks": len(meta["tracks"]), "cover_changed": bool(src and not src.startswith("album:"))})
            if meta["discs"] > 1 or self.original_path(uid):
                self.remember_box(meta)
            log(f"Album geändert: {new_rel}")
            return new_rel

    @staticmethod
    def thumb(img, size):
        img = img.convert("RGB")
        img.thumbnail((size, size))
        b = io.BytesIO()
        img.save(b, "JPEG", quality=80)
        return b.getvalue()
