# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP-Server: JSON-API und Web-Oberfläche."""
import hashlib
import io
import json
import os
import subprocess
import sys
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from PIL import Image

from .artwork import final_cover, jpeg_bytes, squarify
from .common import log
from .config import DEFAULTS, SECRET_KEYS, save_config
from .covers import db_cover_search, has_web_key, web_image_search, web_search_url
from .library import Library
from .metadata import suggest, suggestion_detail

UI_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui")


def make_handler(app):
    class H(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *a):
            pass

        def send(self, body, ctype="application/json", code=200, cache=False):
            if isinstance(body, (dict, list)):
                body = json.dumps(body, ensure_ascii=False).encode()
            elif isinstance(body, str):
                body = body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "max-age=300" if cache else "no-store")
            self.end_headers()
            self.wfile.write(body)

        def err(self, msg, code=400):
            self.send({"error": str(msg)}, code=code)

        def body_json(self):
            n = int(self.headers.get("Content-Length", 0))
            return json.loads(self.rfile.read(n) or b"{}")

        def allowed(self, post=False):
            """Schutz vor fremden Webseiten im selben Browser:
            * Host-Header muss passen (verhindert DNS-Rebinding),
            * POST braucht den Header X-Autorip (den dürfen fremde Seiten nicht ohne CORS-Freigabe setzen)."""
            host = (self.headers.get("Host") or "").rsplit(":", 1)[0].strip("[]").lower()
            ok_hosts = {"127.0.0.1", "localhost", "::1"}
            bind = str(app.cfg.get("host") or "")
            if bind in ("0.0.0.0", "::", ""):
                ok_hosts = None  # bewusst im Heimnetz freigegeben: jeder Host-Name erlaubt
            elif bind not in ok_hosts:
                ok_hosts.add(bind.lower())
            if ok_hosts is not None and host not in ok_hosts:
                self.close_connection = True
                self.err("Host nicht erlaubt", 403)
                return False
            if post and self.headers.get("X-Autorip") != "1":
                self.close_connection = True
                self.err("Anfrage nicht erlaubt", 403)
                return False
            return True

        def do_GET(self):
            if not self.allowed():
                return
            u = urllib.parse.urlparse(self.path)
            q = {k: v[0] for k, v in urllib.parse.parse_qs(u.query).items()}
            try:
                return self.route_get(u.path, q)
            except KeyError as e:
                self.err(f"nicht gefunden: {e}", 404)
            except Exception as e:  # noqa: BLE001
                self.err(e, 500)

        def route_get(self, path, q):
            if path in ("/", "/index.html"):
                return self.send(open(os.path.join(UI_DIR, "index.html"), "rb").read(), "text/html; charset=utf-8")
            if path == "/api/status":
                return self.send(app.status())
            if path == "/api/job":
                j = app.job
                if not j or j.state != "input":
                    return self.send({"job": None})
                d = j.public(full=True)
                d["genre"] = app.cfg["genre"]
                return self.send({"job": d})
            if path == "/api/covers":
                term = q.get("q", "")
                if q.get("web"):
                    return self.send({"covers": web_image_search(term, app.cfg)})
                return self.send({"covers": db_cover_search(term) or web_image_search(term, app.cfg)})
            if path == "/api/suggest":
                res = suggest(q.get("q", ""), q.get("src"))
                return self.send({"results": res or [], "stale": res is None})
            if path == "/api/suggest/detail":
                return self.send(suggestion_detail(q["source"], q["id"], int(q.get("n") or 0),
                                                        q.get("disc")))
            if path == "/api/library":
                pend = app.sync.pending_albums()
                albums = [dict({k: v for k, v in a.items() if k != "tracks"},
                               tracks_n=len(a["tracks"]), sync_pending=a["id"] in pend)
                          for a in app.library.scan()]
                return self.send({"albums": albums, "root": app.library.root,
                                  "never_synced": not app.sync.manifest})
            if path == "/api/album":
                a = app.library.get(q["id"])
                a["genre"] = a["genre"] or app.cfg["genre"]
                return self.send(a)
            if path == "/api/album/cover":
                img = app.library.cover_image(q["id"], original=bool(q.get("original")))
                return self.send(Library.thumb(img, min(int(q.get("size", 200)), 800)), "image/jpeg",
                                 cache=bool(q.get("v")))
            if path == "/api/history":
                return self.send({"history": app.library.history()})
            if path == "/api/sync":
                return self.send(app.sync.status())
            if path == "/api/config":
                c = dict(app.cfg)
                for k in SECRET_KEYS:
                    c[k] = "••••" + c[k][-4:] if c.get(k) else ""
                c["web_key"] = has_web_key(app.cfg)
                return self.send(c)
            if path == "/api/websearch_url":
                return self.send({"url": web_search_url(q.get("q", ""))})
            if path.startswith("/boxcover/"):
                p = app.library.original_path(os.path.basename(path)[:-4] if path.endswith(".jpg") else os.path.basename(path))
                if not p:
                    raise KeyError(path)
                return self.send(Library.thumb(Image.open(p), 300), "image/jpeg")
            if path == "/preview":
                size = min(int(q.get("size", 600)), 1000)
                img = squarify(app.load_image(q["src"]), size)
                disc, discs = int(q.get("disc") or 1), int(q.get("discs") or 1)
                return self.send(jpeg_bytes(final_cover(img, disc, discs), 85), "image/jpeg")
            raise KeyError(path)

        def do_POST(self):
            if not self.allowed(post=True):
                return
            path = urllib.parse.urlparse(self.path).path
            try:
                if path == "/api/upload":
                    n = int(self.headers.get("Content-Length", 0))
                    body = self.rfile.read(n)
                    try:
                        Image.open(io.BytesIO(body)).verify()
                    except Exception:  # noqa: BLE001
                        return self.err("Kein gültiges Bild")
                    uid = hashlib.sha1(body).hexdigest()[:12]
                    app.uploads[uid] = body
                    return self.send({"src": "upload:" + uid})
                data = self.body_json()
                if path.startswith(("/api/sync/", "/api/job/", "/api/album/save")):
                    log("Web-Oberfläche:", path)
                if path == "/api/job/submit":
                    j = app.job
                    if not j or j.id != data.get("job") or j.state != "input":
                        return self.err("Dieser Auftrag ist nicht mehr aktiv")
                    squarify(app.load_image(data["cover"]), 50)
                    j.result = data
                    j.submitted.set()
                    return self.send({"ok": True})
                if path == "/api/job/cancel":
                    j = app.job
                    if j and j.state in ("detect", "rip", "input"):
                        j.cancelled.set()
                        if j.ripper:
                            j.ripper.cancel()
                    return self.send({"ok": True})
                if path == "/api/album/save":
                    new_id = app.library.save_album(data["id"], data["data"], app.load_image)
                    app.sync.trigger_auto("nach Bearbeitung " + new_id)
                    return self.send({"ok": True, "id": new_id})
                if path == "/api/sync/start":
                    started = app.sync.start("manuell")
                    return self.send({"ok": True, "queued": not started})
                if path == "/api/sync/cancel":
                    app.sync.cancel()
                    return self.send({"ok": True})
                if path == "/api/sync/check":
                    return self.send(app.sync.check())
                if path == "/api/eject":
                    if app.job and app.job.state not in ("done", "error", "cancelled"):
                        return self.send({"error": "Es wird gerade eine CD verarbeitet"})
                    r = subprocess.run(["eject", app.cfg["device"]], capture_output=True, text=True, timeout=60)
                    if r.returncode:
                        return self.send({"error": r.stderr.strip() or "Auswerfen fehlgeschlagen"})
                    return self.send({"ok": True})
                if path == "/api/sync/mount":
                    return self.send({"ok": app.sync.mount()})
                if path == "/api/config":
                    for k, v in data.items():
                        if k not in DEFAULTS:
                            continue
                        if k in SECRET_KEYS and str(v).startswith("••••"):
                            continue  # unverändert
                        if isinstance(DEFAULTS[k], bool):
                            v = bool(v)
                        elif isinstance(DEFAULTS[k], int):
                            v = int(v)
                        elif isinstance(DEFAULTS[k], float):
                            v = max(1.0, float(v))
                        app.cfg[k] = v
                    save_config(app.cfg)
                    log("Einstellungen gespeichert")
                    return self.send({"ok": True})
                self.err("nicht gefunden", 404)
            except Exception as e:  # noqa: BLE001
                log("Fehler bei", path, e)
                self.err(e)
    return H


class QuietServer(ThreadingHTTPServer):
    daemon_threads = True

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], (BrokenPipeError, ConnectionResetError)):
            return  # Browser hat die Anfrage abgebrochen (z. B. beim Weitertippen)
        super().handle_error(request, client_address)
