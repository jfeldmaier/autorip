# SPDX-License-Identifier: GPL-3.0-or-later
"""Datei-/Ordnernamen und ID3-Tags."""
import re
import unicodedata

from mutagen.id3 import APIC, ID3, TALB, TCON, TDRC, TIT2, TLEN, TPE1, TPE2, TPOS, TRCK, TXXX, ID3NoHeaderError


def norm(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "", s)


def safe(s, maxlen=120):
    s = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "-", s).strip(" .")
    return s[:maxlen].strip(" .") or "Unbekannt"


def album_tag(meta, suffix=True):
    a = meta["album"]
    if meta["discs"] > 1 and suffix:
        a += f" (CD{meta['disc']})"
    return a


def folder_name(meta, suffix=True):
    return safe(f"{meta['artist']} - {album_tag(meta, suffix)}", 180)


def track_filename(i, artist, title):
    return safe(f"{i:02d} - {artist} - {title}", 200) + ".mp3"


ID_TAGS = (("MusicBrainz Album Id", "release_id"),
           ("MusicBrainz Release Group Id", "release_group_id"),
           ("MusicBrainz Disc Id", "disc_id"),
           ("AUTORIP Album Id", "uuid"))
LEGACY_ID_TAGS = {"uuid": "CDRIP Album Id"}  # bis 2.1.0 hieß das Projekt cdrip


def write_tags(path, meta, i, suffix, cover_data=None):
    """Schreibt/aktualisiert ID3v2.3-Tags. cover_data=None lässt das vorhandene Cover unverändert."""
    tr = meta["tracks"][i - 1]
    n = len(meta["tracks"])
    try:
        tags = ID3(path)
    except ID3NoHeaderError:
        tags = ID3()
    for k in ("TIT2", "TPE1", "TPE2", "TALB", "TRCK", "TPOS", "TDRC", "TYER", "TCON"):
        tags.delall(k)
    tags.add(TIT2(encoding=1, text=tr["title"]))
    tags.add(TPE1(encoding=1, text=tr.get("artist") or meta["artist"]))
    tags.add(TPE2(encoding=1, text=meta["artist"]))
    tags.add(TALB(encoding=1, text=album_tag(meta, suffix)))
    tags.add(TRCK(encoding=1, text=f"{i}/{n}"))
    tags.add(TPOS(encoding=1, text=f"{meta['disc']}/{meta['discs']}"))
    if meta.get("year"):
        tags.add(TDRC(encoding=1, text=str(meta["year"])))
    if meta.get("genre"):
        tags.add(TCON(encoding=1, text=meta["genre"]))
    if tr.get("length"):
        tags.delall("TLEN")
        tags.add(TLEN(encoding=1, text=str(tr["length"])))
    for desc, key in ID_TAGS:
        if meta.get(key):
            tags.delall("TXXX:" + desc)
            if key in LEGACY_ID_TAGS:
                tags.delall("TXXX:" + LEGACY_ID_TAGS[key])
            tags.add(TXXX(encoding=1, desc=desc, text=meta[key]))
    if cover_data is not None:
        tags.delall("APIC")
        tags.add(APIC(encoding=0, mime="image/jpeg", type=3, desc="Cover", data=cover_data))
    tags.save(path, v2_version=3)
