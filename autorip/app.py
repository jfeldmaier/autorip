# SPDX-License-Identifier: GPL-3.0-or-later
"""autorip-Dienst: CD-Laufwerk überwachen, Aufträge abarbeiten, Dienst starten."""
import os
import shlex
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid as uuidlib
import webbrowser

from PIL import Image

from .artwork import final_cover, jpeg_bytes, load_remote_image, open_image, squarify
from .common import LOG, log
from .covers import WEB_SOURCE, caa_covers, db_cover_search, dedupe, web_image_search
from .disc import Ripper, get_discid, no_audio_state, read_disc
from .library import Library
from .metadata import mb_lookup, same_meta
from .nassync import SyncManager
from .server import QuietServer, make_handler
from .tags import album_tag, folder_name, track_filename, write_tags


def notify(msg):
    try:
        subprocess.Popen(["notify-send", "-i", "media-optical-audio", "CD digitalisieren", msg],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except OSError:
        pass


# --------------------------------------------------------------------------- Auftrag für eine CD

class Job:
    def __init__(self, disc):
        self.id = uuidlib.uuid4().hex[:8]
        self.disc = disc
        self.ntracks = disc["last"] - disc["first"] + 1
        self.state = "detect"  # detect, rip, input, write, done, error, cancelled
        self.message = "CD erkannt – suche Daten …"
        self.title = ""
        self.candidates, self.covers, self.recent = [], [], []
        self.recent_match = None
        self.duplicate = None
        self.ripper = None
        self.result = None
        self.submitted = threading.Event()
        self.cancelled = threading.Event()
        self.started = time.time()
        self.finished = None
        self.outdir = None

    def public(self, full=False):
        r = self.ripper
        d = {"id": self.id, "state": self.state, "message": self.message, "title": self.title,
             "ntracks": self.ntracks, "started": self.started, "finished": self.finished,
             "outdir": self.outdir, "needs_input": self.state == "input",
             "duplicate": self.duplicate,
             "progress": {"ripped": r.ripped if r else 0, "encoded": r.encoded if r else 0,
                          "total": self.ntracks, "error": r.error if r else None,
                          "skipped": list(r.skipped) if r else [], "note": r.note if r else ""}}
        if full:
            d.update(candidates=self.candidates, covers=self.covers, recent=self.recent,
                     recent_match=self.recent_match)
        return d


class App:
    def __init__(self, cfg, drive=True):
        self.cfg = cfg
        self.library = Library(cfg)
        self.sync = SyncManager(cfg, self.library)
        self.job = None
        self.last_jobs = []
        self.uploads = {}
        self.drive_enabled = drive
        self.drive_state = "Warte auf CD" if drive else "Laufwerk-Überwachung aus"
        self.url = None

    # ------------------------------------------------------------ Bilder
    def load_image(self, src):
        if src.startswith("upload:"):
            return open_image(self.uploads[src[7:]])
        if src.startswith("album:"):
            return self.library.cover_image(src[6:], original=True)
        if src.startswith("box:"):
            p = self.library.original_path(os.path.basename(src[4:]))
            if not p:
                raise FileNotFoundError(src)
            return Image.open(p)
        return load_remote_image(src)

    # ------------------------------------------------------------ Laufwerk
    def drive_loop(self):
        last = None
        while True:
            try:
                did = get_discid().read(self.cfg["device"]).id
            except Exception:  # noqa: BLE001 (kein Medium, Fach offen, Daten-CD)
                did, last = None, None
                self.drive_state = no_audio_state(self.cfg["device"])
            if did and did != last:
                last = did
                try:
                    self.process_disc()
                except Exception as e:  # noqa: BLE001
                    log("FEHLER:", e)
                self.drive_state = "Warte auf nächste CD"
            time.sleep(3)

    def _finish_job(self, job, state, msg):
        job.state, job.message, job.finished = state, msg, time.time()
        self.last_jobs.insert(0, job.public())
        del self.last_jobs[20:]

    def process_disc(self):
        cfg = self.cfg
        disc = read_disc(cfg["device"])
        job = Job(disc)
        self.job = job
        self.drive_state = "CD wird verarbeitet"
        log(f"CD erkannt: {job.ntracks} Titel, Disc-ID {disc['id']}")
        tmp = tempfile.mkdtemp(prefix="autorip-")
        job.ripper = Ripper(cfg["device"], disc["first"], disc["last"], tmp, shlex.split(cfg["lame"]),
                                 disc.get("lengths"), cfg.get("track_timeout_factor", 3))
        job.ripper.start()
        job.state = "rip"
        try:
            cands, releases = mb_lookup(disc, job.ntracks)
            job.candidates = cands
            log("MusicBrainz:", ", ".join(c["label"] for c in cands))
            prev = self.library.find_rip(disc["id"])
            if prev:
                job.duplicate = (f"Diese CD wurde am {time.strftime('%d.%m.%Y %H:%M', time.localtime(prev['time']))} "
                                 f"schon überspielt: {prev.get('path')}")
            recent = self.library.recent()
            job.recent = recent
            meta = cover_src = None
            unique = [c for i, c in enumerate(cands) if not any(same_meta(c, d) for d in cands[:i])]
            auto = not cfg.get("ask_always") and not job.duplicate
            if auto and cands[0]["source"] == "musicbrainz" and len(unique) == 1:
                meta = dict(next((c for c in cands if c.get("cover")), cands[0]), genre=cfg["genre"])
                log(f"Eindeutig: {meta['artist']} – {meta['album']} (CD {meta['disc']}/{meta['discs']})")
            first = meta or cands[0]
            job.title = f"{first['artist']} – {first['album']}".strip(" –") or "Unbekannte CD"
            box = self.library.find_box(first, recent) if (first["artist"] or first["album"]) else None
            covers = caa_covers(first, releases)
            if meta and auto:
                if box:
                    cover_src = "box:" + box["uuid"]
                    log("Cover von vorheriger CD dieser Box übernommen")
                elif any(c.get("exact") for c in covers):
                    cover_src = next(c["src"] for c in covers if c.get("exact"))
                    log("Cover exakt aus dem Cover Art Archive")
            if cover_src is None:
                term = f"{first['artist']} {first['album']}".strip()
                job.message = "Suche Cover …"
                covers = dedupe(covers + db_cover_search(term))
                if not covers:
                    covers = web_image_search(term, cfg)
                if meta and auto and len(covers) == 1 and covers[0]["source"] != WEB_SOURCE:
                    cover_src = covers[0]["src"]
                    log("Einziger Cover-Treffer:", covers[0]["source"])
            job.covers = covers

            if meta is None or cover_src is None:
                job.recent_match = recent.index(box) if box else None
                job.state, job.message = "input", "Bitte Album und Cover auswählen"
                notify("Bitte Album und Cover auswählen")
                if cfg.get("open_browser") and self.url and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
                    webbrowser.open(self.url + "#status")
                log("Warte auf Auswahl in der Web-Oberfläche")
                while not job.submitted.wait(1):
                    if job.cancelled.is_set():
                        raise InterruptedError
                m = job.result["meta"]
                base = cands[min(int(m.get("candidate", 0)), len(cands) - 1)]
                meta = dict(base, artist=m["artist"], album=m["album"], year=m["year"],
                            genre=m["genre"], disc=int(m["disc"]), discs=int(m["discs"]))
                meta["tracks"] = [{"title": t["title"] or f"Titel {i + 1}", "artist": t.get("artist") or None,
                                   "length": (base["tracks"][i].get("length") if i < len(base["tracks"]) else None)}
                                  for i, t in enumerate(m["tracks"])]
                if "release_id" in m:  # Vorschlag aus der Album-Suche gewählt
                    meta["release_id"] = m.get("release_id")
                    meta["release_group_id"] = m.get("release_group_id")
                elif not (m["artist"] == base["artist"] and m["album"] == base["album"]):
                    for k in ("release_id", "release_group_id"):
                        meta.pop(k, None)
                cover_src = job.result["cover"]
                job.title = f"{meta['artist']} – {meta['album']}"
                job.state = "rip"

            meta.setdefault("uuid", str(uuidlib.uuid4()))
            meta.setdefault("genre", cfg["genre"])
            cover_base = squarify(self.load_image(cover_src), int(cfg["cover_size"]))
            self.library.save_original(meta["uuid"], cover_base)

            job.message = "Rippe …"
            while job.ripper.is_alive():
                if job.cancelled.is_set():
                    raise InterruptedError
                job.ripper.join(1)
            if job.ripper.error:
                raise RuntimeError(job.ripper.error)

            job.state, job.message = "write", "Schreibe Dateien …"
            outdir = self.write_album(meta, cover_base, job.ripper)
            rel = os.path.relpath(outdir, self.library.root)
            job.outdir = rel
            self.library.add_history({"action": "rip", "path": rel, "uuid": meta["uuid"],
                                      "disc_id": disc["id"], "artist": meta["artist"],
                                      "album": meta["album"], "disc": meta["disc"],
                                      "discs": meta["discs"], "tracks": len(meta["tracks"]),
                                      "seconds": round(time.time() - job.started),
                                      "skipped": job.ripper.skipped})
            self.library.remember_box(meta)
            log("Fertig:", rel)
            sk = job.ripper.skipped
            self._finish_job(job, "done", "Fertig: " + rel + (
                f" – ⚠ nicht lesbar und ausgelassen: Titel {', '.join(map(str, sk))}" if sk else ""))
            notify(f"Fertig: {meta['artist']} – {album_tag(meta, cfg['album_suffix'])}")
            self.sync.trigger_auto("nach CD " + rel)
        except InterruptedError:
            job.ripper.cancel()
            self._finish_job(job, "cancelled", "Abgebrochen")
            log("Abgebrochen")
        except Exception as e:  # noqa: BLE001
            job.ripper.cancel()
            self._finish_job(job, "error", f"Fehler: {e}")
            notify(f"Fehler: {e}")
            raise
        finally:
            job.ripper.join()
            shutil.rmtree(tmp, ignore_errors=True)
            if cfg.get("auto_eject"):
                subprocess.run(["eject", cfg["device"]], capture_output=True)

    def write_album(self, meta, cover_base, ripper):
        cfg = self.cfg
        suffix = bool(cfg.get("album_suffix", True))
        cover_data = jpeg_bytes(final_cover(cover_base, meta["disc"], meta["discs"]))
        root = self.library.root
        name = folder_name(meta, suffix)
        outdir = os.path.join(root, name)
        i = 2
        while os.path.exists(outdir):
            outdir = os.path.join(root, f"{name} [{i}]")
            i += 1
        # erst in versteckten Ordner schreiben, dann umbenennen -> Sync sieht nie halbe Alben
        stage = os.path.join(root, f".autorip-staging-{uuidlib.uuid4().hex[:6]}")
        os.makedirs(stage)
        with open(os.path.join(stage, "folder.jpg"), "wb") as f:
            f.write(cover_data)
        for i, tr in enumerate(meta["tracks"], 1):
            src = ripper.files.get(ripper.first + i - 1)
            if src is None:  # nicht lesbarer Titel
                continue
            write_tags(src, meta, i, suffix, cover_data)
            shutil.move(src, os.path.join(stage, track_filename(i, tr.get("artist") or meta["artist"], tr["title"])))
        os.rename(stage, outdir)
        return outdir

    # ------------------------------------------------------------ Status
    def status(self):
        return {"drive": {"enabled": self.drive_enabled, "state": self.drive_state,
                          "job": self.job.public() if self.job else None,
                          "last_jobs": self.last_jobs[:10]},
                "sync": {k: v for k, v in self.sync.status().items() if k != "log"},
                "log": list(LOG)[-15:]}



def run(cfg, drive=True):
    app = App(cfg, drive)
    srv = QuietServer((cfg["host"], int(cfg["port"])), make_handler(app))
    srv.daemon_threads = True
    host = "127.0.0.1" if cfg["host"] in ("0.0.0.0", "") else cfg["host"]
    app.url = f"http://{host}:{srv.server_address[1]}/"
    log(f"Web-Oberfläche: {app.url}")
    if drive:
        threading.Thread(target=app.drive_loop, daemon=True).start()
    if app.sync.auto_allowed():
        threading.Timer(20, lambda: app.sync.pending_albums() and app.sync.start("beim Start")).start()
    def stop(*_):
        log("Dienst wird beendet")
        app.sync.shutdown()
        if app.job and app.job.ripper:
            app.job.ripper.cancel()
        threading.Thread(target=srv.shutdown, daemon=True).start()
    signal.signal(signal.SIGTERM, stop)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        stop()
