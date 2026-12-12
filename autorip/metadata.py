# SPDX-License-Identifier: GPL-3.0-or-later
"""Metadaten von MusicBrainz (Disc-ID-Abfrage) und Album-Vorschläge (MusicBrainz, iTunes)."""
import re
import threading
import time

import musicbrainzngs
import requests

from .common import UA, log
from .covers import caa_covers, caa_url


def mb_lookup(disc, ntracks):
    """Liefert Liste von Metadaten-Kandidaten und die Roh-Releases."""
    try:
        r = musicbrainzngs.get_releases_by_discid(
            disc["id"], toc=disc["toc"], cdstubs=True,
            includes=["artists", "recordings", "release-groups", "artist-credits", "labels"])
    except musicbrainzngs.ResponseError as e:
        if "404" not in str(e):
            log("MusicBrainz-Fehler:", e)
        r = {}
    except musicbrainzngs.WebServiceError as e:
        log("MusicBrainz nicht erreichbar:", e)
        r = {}
    # "disc" = exakter Treffer über die Disc-ID. "release-list" allein = nur ähnliche
    # Spurlängen (Fuzzy-TOC) – oft völlig andere CDs, daher nie automatisch übernehmen.
    releases = r.get("disc", {}).get("release-list") or []
    fuzzy = [] if releases else (r.get("release-list") or [])
    cands = [release_to_meta(rel, disc["id"], ntracks) for rel in releases]
    if not cands and "cdstub" in r:
        s = r["cdstub"]
        cands.append({
            "source": "cdstub", "label": f"CD-Stub: {s.get('artist', '')} – {s.get('title', '')}",
            "artist": s.get("artist", ""), "album": s.get("title", ""), "year": "",
            "disc": 1, "discs": 1,
            "tracks": [{"title": t.get("title", "")} for t in s.get("track-list", [])]})
    if not cands:
        cands.append({"source": "manual", "label": "Keine Daten gefunden – bitte eintragen",
                      "artist": "", "album": "", "year": "", "disc": 1, "discs": 1, "tracks": []})
    for rel in fuzzy:
        m = release_to_meta(rel, disc["id"], ntracks)
        m.update(source="musicbrainz-fuzzy", cover=None, release_id=None, release_group_id=None,
                 label="unsicher, nur ähnliche Spurlängen: " + m["label"])
        cands.append(m)
    for c in cands:  # Titelliste auf Anzahl der Tracks bringen
        t = c["tracks"][:ntracks]
        t += [{"title": f"Titel {i + 1}"} for i in range(len(t), ntracks)]
        c["tracks"] = t
        c["disc_id"] = disc["id"]
    return cands, releases


def release_to_meta(rel, disc_id, ntracks, prefer_disc=None):
    media = rel.get("medium-list", [])
    medium = next((m for m in media if any(d["id"] == disc_id for d in m.get("disc-list", []))), None)
    if medium is None and prefer_disc:
        medium = next((m for m in media if int(m.get("position", 0)) == int(prefer_disc)), None)
    if medium is None:
        medium = next((m for m in media if int(m.get("track-count", 0)) == ntracks),
                      media[0] if media else {})
    artist = rel.get("artist-credit-phrase", "")
    tracks = []
    for t in medium.get("track-list", []):
        rec = t.get("recording", {})
        tracks.append({"title": t.get("title") or rec.get("title", ""), "length": t.get("length"),
                       "artist": t.get("artist-credit-phrase") or rec.get("artist-credit-phrase") or artist})
    caa = rel.get("cover-art-archive", {})
    labels = ", ".join(li.get("label", {}).get("name", "") for li in rel.get("label-info-list", []) if li.get("label"))
    meta = {
        "source": "musicbrainz", "release_id": rel["id"],
        "release_group_id": rel.get("release-group", {}).get("id"),
        "artist": artist, "album": rel.get("title", ""), "year": rel.get("date", "")[:4],
        "disc": int(medium.get("position", 1)),
        "discs": int(rel.get("medium-count", len(media) or 1)),
        "tracks": tracks,
        "cover": caa_url(rel["id"]) if caa.get("front") == "true" else None,
    }
    extra = " · ".join(x for x in (rel.get("date", ""), rel.get("country", ""), labels,
                                   rel.get("barcode", "")) if x)
    meta["label"] = f"{artist} – {meta['album']} (CD {meta['disc']}/{meta['discs']}) {extra}"
    return meta


# --------------------------------------------------------------------------- Album-Suche (Vorschläge)

# Vorschläge: kurzer Cache + nur die jeweils neueste Anfrage geht an MusicBrainz
_SUG_CACHE = {}
_SUG_LATEST = {"q": None}
_MB_LOCK = threading.Lock()
_MB_LAST = [0.0]
_LUCENE_SPECIAL = re.compile(r'([+\-!(){}\[\]^"~*?:\\/]|&&|\|\|)')


class _NoCache(Exception):
    pass


def _sug_cached(key, fn):
    hit = _SUG_CACHE.get(key)
    if hit and time.time() - hit[0] < 3600:
        return hit[1]
    try:
        res = fn()
    except _NoCache:  # Fehler nicht merken, beim nächsten Mal neu versuchen
        return []
    if res is not None:
        if len(_SUG_CACHE) > 300:
            _SUG_CACHE.clear()
        _SUG_CACHE[key] = (time.time(), res)
    return res


def mb_query(q):
    """Lucene-Anfrage für die Suche beim Tippen: alle Wörter (letztes als Präfix) bevorzugt, sonst lose."""
    words = [_LUCENE_SPECIAL.sub(r"\\\1", w) for w in q.split()]
    words = [w for w in words if w and w.upper() not in ("AND", "OR", "NOT")]
    if not words:
        return None
    loose = " ".join(words)
    strict = " AND ".join(words[:-1] + [words[-1] + ("*" if len(words[-1]) >= 2 and not q.endswith(" ") else "")])
    return f"({strict})^3 OR ({loose})"


def suggest_mb(q):
    """MusicBrainz-Vorschläge. None = veraltet (inzwischen wurde weitergetippt)."""
    def fetch():
        query = mb_query(q)
        if not query:
            return []
        with _MB_LOCK:  # höchstens 1 Anfrage/s, veraltete Anfragen fallen weg
            if _SUG_LATEST["q"] not in (None, q):
                return None
            wait = 1.0 - (time.time() - _MB_LAST[0])
            if wait > 0:
                time.sleep(wait)
            if _SUG_LATEST["q"] not in (None, q):
                return None
            for attempt in (1, 2, 3):
                _MB_LAST[0] = time.time()
                try:
                    r = requests.get("https://musicbrainz.org/ws/2/release", timeout=6,
                                     headers=dict(UA, Accept="application/json"),
                                     params={"query": query, "limit": 8, "fmt": "json"})
                except requests.RequestException as e:
                    log("MusicBrainz-Suche:", type(e).__name__)
                    raise _NoCache from e
                if r.status_code == 503 and attempt < 3:  # Server drosselt: kurz warten, falls noch aktuell
                    time.sleep(1.2)
                    if _SUG_LATEST["q"] not in (None, q):
                        return None
                    continue
                if r.status_code != 200:
                    log("MusicBrainz-Suche: HTTP", r.status_code)
                    raise _NoCache
                break
        out = []
        for rel in r.json().get("releases", []):
            media = rel.get("media", [])
            fmt = ", ".join(sorted({m.get("format", "") for m in media if m.get("format")}))
            artist = "".join(a.get("name", "") + a.get("joinphrase", "") for a in rel.get("artist-credit", []))
            out.append({"source": "MusicBrainz", "id": rel["id"], "artist": artist,
                        "album": rel.get("title", ""), "year": (rel.get("date") or "")[:4],
                        "discs": int(rel.get("media-count") or len(media) or 1),
                        "tracks": int(rel.get("track-count") or 0) or None,
                        "extra": " · ".join(x for x in (fmt, rel.get("country", "")) if x),
                        "thumb": caa_url(rel["id"], "250")})
        return out
    if len(q.strip()) < 3:
        return []
    return _sug_cached(("mb", q.strip().lower(), q.endswith(" ")), fetch)


def suggest_itunes(q):
    def fetch():
        try:
            r = requests.get("https://itunes.apple.com/search", headers=UA, timeout=5,
                             params={"term": q, "entity": "album", "country": "DE", "limit": 8})
            if r.status_code != 200:
                log("iTunes-Suche: HTTP", r.status_code)
                raise _NoCache
            return [{"source": "iTunes", "id": str(it["collectionId"]), "artist": it.get("artistName", ""),
                     "album": it.get("collectionName", ""), "year": it.get("releaseDate", "")[:4],
                     "discs": None, "tracks": it.get("trackCount"), "extra": it.get("primaryGenreName", ""),
                     "thumb": (it.get("artworkUrl100") or "").replace("100x100bb", "200x200bb")}
                    for it in r.json().get("results", [])]
        except (requests.RequestException, ValueError, KeyError) as e:
            log("iTunes-Suche:", type(e).__name__)
            raise _NoCache from e
    if len(q.strip()) < 3:
        return []
    return _sug_cached(("it", q.strip().lower()), fetch)


def suggest(q, src=None):
    """Vorschläge für die Album-Suche im Editor. src: 'mb', 'itunes' oder None (beide)."""
    _SUG_LATEST["q"] = q
    if src == "mb":
        return suggest_mb(q)
    if src == "itunes":
        return suggest_itunes(q)
    return (suggest_mb(q) or []) + suggest_itunes(q)


def suggestion_detail(source, sid, ntracks, disc=None):
    """Vollständige Daten (Titelliste, CD x/y, Cover) zu einem Vorschlag."""
    if source == "MusicBrainz":
        rel = musicbrainzngs.get_release_by_id(sid, includes=[
            "artists", "recordings", "release-groups", "artist-credits", "labels", "media"])["release"]
        m = release_to_meta(rel, None, ntracks, prefer_disc=disc)
        m["media"] = [{"position": int(x.get("position", i + 1)), "tracks": int(x.get("track-count", 0))}
                      for i, x in enumerate(rel.get("medium-list", []))]
        m["covers"] = [dict(c, keep=True) for c in caa_covers(m, [rel])]
        return m
    if source == "iTunes":
        r = requests.get("https://itunes.apple.com/lookup", headers=UA, timeout=15,
                         params={"id": sid, "entity": "song", "country": "DE", "limit": 200}).json()
        res = r.get("results", [])
        coll = next(x for x in res if x.get("wrapperType") == "collection")
        songs = [x for x in res if x.get("wrapperType") == "track"]
        by_disc = {}
        for s in songs:
            by_disc.setdefault(int(s.get("discNumber") or 1), []).append(s)
        discs = max([int(coll.get("discCount") or 1)] + list(by_disc) or [1])
        if disc and int(disc) in by_disc:
            d = int(disc)
        else:
            d = next((k for k, v in sorted(by_disc.items()) if len(v) == ntracks), min(by_disc or {1: 0}))
        tracks = sorted(by_disc.get(d, []), key=lambda s: s.get("trackNumber") or 0)
        art = coll.get("artworkUrl100") or ""
        artist = coll.get("artistName", "")
        return {"source": "iTunes", "artist": artist, "album": coll.get("collectionName", ""),
                "year": coll.get("releaseDate", "")[:4], "disc": d, "discs": discs,
                "tracks": [{"title": s.get("trackName", ""), "length": s.get("trackTimeMillis"),
                            "artist": s.get("artistName") if s.get("artistName") != artist else None}
                           for s in tracks],
                "media": [{"position": k, "tracks": len(v)} for k, v in sorted(by_disc.items())],
                "release_id": None, "release_group_id": None,
                "covers": [{"src": art.replace("100x100bb", "1200x1200bb"), "thumb": art.replace("100x100bb", "300x300bb"),
                            "source": "iTunes", "label": coll.get("collectionName", ""), "keep": True}] if art else []}
    raise ValueError("unbekannte Quelle")


def same_meta(a, b):
    key = lambda m: (m["artist"], m["album"], m["disc"], m["discs"], [t["title"] for t in m["tracks"]])  # noqa: E731
    return key(a) == key(b)
