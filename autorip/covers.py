# SPDX-License-Identifier: GPL-3.0-or-later
"""Cover-Suche: Cover Art Archive, iTunes, Deezer und Websuche (serper.dev, Brave)."""
import urllib.parse

import requests

from .common import UA, log


def caa_url(release_id, size="1200"):
    return f"https://coverartarchive.org/release/{release_id}/front-{size}"


def caa_covers(meta, releases):
    out = []
    for rel in releases:
        if rel.get("cover-art-archive", {}).get("front") == "true":
            rid = rel["id"]
            out.append({"src": caa_url(rid), "thumb": caa_url(rid, "250"), "source": "MusicBrainz",
                        "label": f"{rel.get('title', '')} {rel.get('date', '')} {rel.get('country', '')}",
                        "exact": rid == meta.get("release_id")})
    rg = meta.get("release_group_id")
    if rg and not out:
        try:
            r = requests.head(f"https://coverartarchive.org/release-group/{rg}/front-500",
                              headers=UA, timeout=10, allow_redirects=False)
            if r.status_code in (302, 307):
                u = f"https://coverartarchive.org/release-group/{rg}/front-1200"
                out.append({"src": u, "thumb": u.replace("1200", "250"), "source": "MusicBrainz",
                            "label": "Release-Gruppe", "exact": False})
        except requests.RequestException:
            pass
    return out


def search_itunes(term):
    out = []
    for entity in ("album", "audiobook"):
        try:
            r = requests.get("https://itunes.apple.com/search", headers=UA, timeout=10, params={
                "term": term, "entity": entity, "country": "DE", "limit": 10})
            for it in r.json().get("results", []):
                a = it.get("artworkUrl100")
                if a:
                    out.append({"src": a.replace("100x100bb", "1200x1200bb"),
                                "thumb": a.replace("100x100bb", "300x300bb"), "source": "iTunes",
                                "label": f"{it.get('artistName', '')} – {it.get('collectionName', '')}"})
        except (requests.RequestException, ValueError):
            pass
    return out


def search_deezer(term):
    try:
        r = requests.get("https://api.deezer.com/search/album", headers=UA, timeout=10,
                         params={"q": term, "limit": 12})
        return [{"src": a["cover_xl"], "thumb": a["cover_medium"], "source": "Deezer",
                 "label": f"{a.get('artist', {}).get('name', '')} – {a.get('title', '')}"}
                for a in r.json().get("data", []) if a.get("cover_xl")]
    except (requests.RequestException, ValueError, KeyError):
        return []


def dedupe(covers):
    seen, out = set(), []
    for c in covers:
        if c["src"] not in seen:
            seen.add(c["src"])
            out.append(c)
    return out


def db_cover_search(term):
    return dedupe(search_itunes(term) + search_deezer(term)) if term.strip() else []


WEB_SOURCE = "Web"


def search_serper(term, key):
    """Google-Bilder-Treffer über serper.dev (kostenloses Kontingent, keine Kreditkarte)."""
    r = requests.post("https://google.serper.dev/images", timeout=15,
                      headers={"X-API-KEY": key, "Content-Type": "application/json"},
                      json={"q": term + " cover", "gl": "de", "hl": "de", "num": 20})
    if r.status_code != 200:
        raise RuntimeError(f"Serper HTTP {r.status_code}: {r.text[:200]}")
    return [{"src": i["imageUrl"], "thumb": i.get("thumbnailUrl") or i["imageUrl"],
             "source": WEB_SOURCE, "label": f"{i.get('title', '')} ({i.get('source', '')})"}
            for i in r.json().get("images", []) if i.get("imageUrl")]


def search_brave(term, key):
    r = requests.get("https://api.search.brave.com/res/v1/images/search", timeout=15,
                     headers={"Accept": "application/json", "X-Subscription-Token": key},
                     params={"q": term + " cover", "count": 20, "country": "de",
                             "search_lang": "de", "safesearch": "strict"})
    if r.status_code != 200:
        raise RuntimeError(f"Brave HTTP {r.status_code}: {r.text[:200]}")
    return [{"src": it["properties"]["url"], "thumb": it.get("thumbnail", {}).get("src") or it["properties"]["url"],
             "source": WEB_SOURCE, "label": it.get("title", "")}
            for it in r.json().get("results", []) if it.get("properties", {}).get("url")]


def web_image_search(term, cfg):
    """Websuche mit dem eingetragenen Schlüssel. Ohne Schlüssel: [] (UI öffnet DuckDuckGo im Browser)."""
    if not term.strip():
        return []
    for key, fn in ((cfg.get("serper_key"), search_serper), (cfg.get("brave_key"), search_brave)):
        if key:
            try:
                return fn(term, key)
            except (requests.RequestException, ValueError, KeyError, RuntimeError) as e:
                log("Websuche fehlgeschlagen:", e)
    return []


def has_web_key(cfg):
    return bool(cfg.get("serper_key") or cfg.get("brave_key"))


def web_search_url(term):
    """DuckDuckGo-Bildersuche zum Öffnen im Browser (ohne Schlüssel)."""
    return "https://duckduckgo.com/?" + urllib.parse.urlencode(
        {"q": term + " cover", "iax": "images", "ia": "images"})
