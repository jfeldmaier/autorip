# SPDX-License-Identifier: GPL-3.0-or-later
"""Einweg-Synchronisation Musikordner -> Netzlaufwerk (SMB über GNOME/gvfs).

Sicherheitsregeln:
  * Es werden nur Dateien gelöscht, die autorip selbst vorher übertragen hat (Manifest),
    z. B. wenn ein Album nachträglich umbenannt wurde. Fremde Dateien/Ordner auf dem NAS
    bleiben immer unangetastet.
  * Liegt eine Datei schon gleich groß auf dem NAS, wird sie nicht erneut kopiert.
"""
import os
import subprocess
import threading
import time
import urllib.parse

from .common import log
from .library import DATA_DIR, _load_json, _save_json

MANIFEST = os.path.join(DATA_DIR, "sync_manifest.json")
STATE_FILE = os.path.join(DATA_DIR, "sync_state.json")
PERSIST = ("last_run", "last_ok", "last_result", "plan")
CHUNK = 1 << 20


def gvfs_path(target):
    """smb://host/share/sub -> /run/user/UID/gvfs/smb-share:server=host,share=share/sub"""
    if not target:
        return None
    if target.startswith("/"):
        return target.rstrip("/")
    u = urllib.parse.urlparse(target)
    parts = [urllib.parse.unquote(p) for p in u.path.strip("/").split("/") if p]
    if u.scheme != "smb" or not parts:
        raise ValueError("Ziel muss smb://server/freigabe/... oder ein lokaler Pfad sein")
    base = f"/run/user/{os.getuid()}/gvfs/smb-share:server={u.hostname.lower()},share={parts[0].lower()}"
    return os.path.join(base, *parts[1:])


class SyncManager:
    def __init__(self, cfg, library):
        self.cfg, self.library = cfg, library
        self.lock = threading.Lock()
        self.thread = None
        self.cancel_ev = threading.Event()
        self.rerun = False
        self.log = []
        self.state = {"status": "idle", "message": "Noch nicht synchronisiert", "files_done": 0,
                      "files_total": 0, "bytes_done": 0, "bytes_total": 0, "current": "",
                      "last_run": None, "last_ok": None, "last_result": "", "plan": None}
        self.manifest = _load_json(MANIFEST, {})
        saved = _load_json(STATE_FILE, {})
        self.log = saved.get("log", [])
        for k in PERSIST:
            if saved.get(k) is not None:
                self.state[k] = saved[k]
        if self.state["last_result"]:
            self.state["message"] = "Letzter Lauf: " + self.state["last_result"]
        threading.Thread(target=self._timer, daemon=True).start()

    # ------------------------------------------------------------ Hilfen
    def _log(self, msg):
        line = time.strftime("%d.%m. %H:%M:%S  ") + msg
        self.log.insert(0, line)
        del self.log[200:]
        log("Sync:", msg)

    def target(self):
        return gvfs_path(self.cfg.get("nas_target", ""))

    def is_mounted(self):
        t = self.target()
        return bool(t) and os.path.isdir(t)

    def mount(self):
        url = self.cfg.get("nas_target", "")
        if url.startswith("/") or self.is_mounted():
            return self.is_mounted()
        share = "/".join(url.rstrip("/").split("/")[:4]) + "/"  # smb://host/share/
        try:
            r = subprocess.run(["gio", "mount", share], capture_output=True, text=True, timeout=60,
                               stdin=subprocess.DEVNULL)
            if r.returncode and "already mounted" not in r.stderr.lower():
                self._log("Verbinden fehlgeschlagen: " + (r.stderr.strip() or r.stdout.strip()))
        except (OSError, subprocess.TimeoutExpired) as e:
            self._log(f"Verbinden fehlgeschlagen: {e}")
        ok = self.is_mounted()
        if ok:
            self._log("Netzlaufwerk verbunden")
        return ok

    def _local_files(self):
        root = self.library.root
        for d, subdirs, files in os.walk(root):
            subdirs[:] = [s for s in subdirs if not s.startswith(".")]
            for f in files:
                if f.startswith(".") or f.endswith((".autorip-part", ".autorip-ren", ".cdrip-part", ".cdrip-ren", ".tmp")):
                    continue
                p = os.path.join(d, f)
                try:
                    st = os.stat(p)
                except OSError:
                    continue
                yield os.path.relpath(p, root), st.st_size, int(st.st_mtime)

    def pending_albums(self):
        """Schnelle lokale Prüfung (ohne NAS-Zugriff): Ordner mit nicht übertragenen Änderungen."""
        pend = set()
        local = set()
        for rel, size, mtime in self._local_files():
            local.add(rel)
            if self.manifest.get(rel) != [size, mtime]:
                pend.add(os.path.dirname(rel))
        for rel in self.manifest:
            if rel not in local:
                pend.add(os.path.dirname(rel))
        return pend

    # ------------------------------------------------------------ Plan
    def plan(self, check_remote=True):
        tgt = self.target()
        copy, adopt, delete = [], [], []
        local = {}
        for rel, size, mtime in self._local_files():
            local[rel] = (size, mtime)
            known = self.manifest.get(rel) == [size, mtime]
            if known and not check_remote:
                continue
            rp = os.path.join(tgt, rel)
            try:
                rsize = os.stat(rp).st_size if check_remote else None
            except OSError:
                rsize = None
            if known and rsize == size:
                continue
            if rsize == size and not known:
                adopt.append(rel)  # liegt schon gleich auf dem NAS
            else:
                copy.append((rel, size, rsize is not None))
        for rel, (size, _) in self.manifest.items():
            if rel not in local:
                delete.append((rel, size))
        return {"copy": copy, "adopt": adopt, "delete": delete, "local": local}

    @staticmethod
    def summarize(p):
        albums = {}

        def entry(rel):
            d = os.path.dirname(rel)
            return albums.setdefault(d, {"album": d, "new": 0, "update": 0, "delete": 0, "bytes": 0})

        for rel, size, exists in p["copy"]:
            a = entry(rel)
            a["update" if exists else "new"] += 1
            a["bytes"] += size
        for rel, _ in p["delete"]:
            entry(rel)["delete"] += 1
        return {"albums": sorted(albums.values(), key=lambda x: x["album"].lower()),
                "copy": len(p["copy"]), "adopt": len(p["adopt"]), "delete": len(p["delete"]),
                "bytes": sum(s for _, s, _ in p["copy"]), "time": time.time()}

    def check(self):
        """'Prüfen': zeigt, was eine Synchronisation tun würde."""
        self._log("Prüfung gestartet")
        if not self.mount():
            raise RuntimeError("Netzlaufwerk nicht erreichbar")
        s = self.summarize(self.plan())
        self.state["plan"] = s
        self._log(f"Prüfung: {s['copy']} Dateien zu übertragen, {s['delete']} zu löschen")
        return s

    # ------------------------------------------------------------ Ablauf
    def start(self, reason="manuell"):
        with self.lock:
            if self.thread and self.thread.is_alive():
                self.rerun = True
                return False
            self.cancel_ev.clear()
            self.thread = threading.Thread(target=self._run, args=(reason,), daemon=True)
            self.thread.start()
            return True

    def auto_allowed(self):
        """Automatik erst, nachdem einmal von Hand synchronisiert wurde (dann ist klar, was passiert)."""
        return bool(self.cfg.get("auto_sync") and self.cfg.get("nas_target") and self.manifest)

    def trigger_auto(self, reason):
        if self.auto_allowed():
            self.start(reason)
        elif self.cfg.get("auto_sync") and not self.manifest:
            self._log("Automatik wartet: bitte die erste Synchronisation von Hand starten")

    def cancel(self):
        self.cancel_ev.set()
        with self.lock:
            self.rerun = False

    def running(self):
        return bool(self.thread and self.thread.is_alive())

    def _save_manifest(self):
        _save_json(MANIFEST, self.manifest)
        try:
            _save_json(STATE_FILE, dict({k: self.state.get(k) for k in PERSIST}, log=self.log[:100]))
        except OSError:
            pass

    def shutdown(self, timeout=15):
        """Beim Beenden des Dienstes: laufende Übertragung sauber abbrechen."""
        if self.running():
            self.cancel()
            self.thread.join(timeout)

    def _run(self, reason):
        st = self.state
        st.update(status="running", message="Verbinde …", files_done=0, files_total=0,
                  bytes_done=0, bytes_total=0, current="", last_run=time.time())
        self._log(f"Start ({reason})")
        try:
            if not self.mount():
                raise ConnectionError("Netzlaufwerk nicht erreichbar")
            tgt = self.target()
            st["message"] = "Vergleiche Dateien …"
            p = self.plan()
            st["plan"] = self.summarize(p)
            for rel in p["adopt"]:
                self.manifest[rel] = list(p["local"][rel])
            st.update(files_total=len(p["copy"]) + len(p["delete"]),
                      bytes_total=sum(s for _, s, _ in p["copy"]))
            for d in {os.path.dirname(r) for r, _, _ in p["copy"]}:  # Reste abgebrochener Läufe
                try:
                    for f in os.listdir(os.path.join(tgt, d)):
                        if f.endswith((".autorip-part", ".cdrip-part")):
                            os.remove(os.path.join(tgt, d, f))
                except OSError:
                    pass
            for i, (rel, _size, _) in enumerate(p["copy"]):
                if self.cancel_ev.is_set():
                    raise InterruptedError
                st.update(current=rel, message=f"Übertrage {i + 1}/{len(p['copy'])}")
                self._copy(rel, tgt)
                self.manifest[rel] = list(p["local"][rel])
                st["files_done"] += 1
                if i % 10 == 0:
                    self._save_manifest()
            removed_dirs = set()
            for rel, size in p["delete"]:
                if self.cancel_ev.is_set():
                    raise InterruptedError
                rp = os.path.join(tgt, rel)
                st.update(current=rel, message="Entferne alte Dateien")
                try:
                    if os.path.exists(rp) and os.path.getsize(rp) == size:
                        os.remove(rp)
                        removed_dirs.add(os.path.dirname(rp))
                except OSError as e:
                    self._log(f"Konnte {rel} nicht löschen: {e}")
                self.manifest.pop(rel, None)
                st["files_done"] += 1
            for d in sorted(removed_dirs, key=len, reverse=True):
                try:
                    if not os.listdir(d):
                        os.rmdir(d)
                except OSError:
                    pass
            self._save_manifest()
            res = (f"{len(p['copy'])} Dateien übertragen, {len(p['delete'])} entfernt"
                   if p["copy"] or p["delete"] else "Alles aktuell")
            st.update(status="idle", message=res, last_result=res, last_ok=time.time(), current="",
                      plan=self.summarize(self.plan(check_remote=False)))
            self._log("Fertig: " + res)
        except InterruptedError:
            self._save_manifest()
            st.update(status="idle", message="Abgebrochen", last_result="Abgebrochen", current="")
            self._log("Abgebrochen")
        except Exception as e:  # noqa: BLE001
            self._save_manifest()
            st.update(status="error", message=f"Fehler: {e}", last_result=f"Fehler: {e}", current="")
            self._log(f"Fehler: {e}")
        with self.lock:
            again, self.rerun = self.rerun, False
        if again and not self.cancel_ev.is_set():
            self.start("Nachlauf")

    def _copy(self, rel, tgt):
        src = os.path.join(self.library.root, rel)
        dst = os.path.join(tgt, rel)
        os.makedirs(os.path.dirname(dst), exist_ok=True)
        part = os.path.join(os.path.dirname(dst), "." + os.path.basename(dst) + ".autorip-part")
        try:
            with open(src, "rb") as fi, open(part, "wb") as fo:
                while True:
                    if self.cancel_ev.is_set():
                        raise InterruptedError
                    b = fi.read(CHUNK)
                    if not b:
                        break
                    fo.write(b)
                    self.state["bytes_done"] += len(b)
            if os.path.exists(dst):
                os.remove(dst)
            os.rename(part, dst)
        except BaseException:
            try:
                os.remove(part)
            except OSError:
                pass
            raise

    def _timer(self):
        """Alle 15 Minuten: ausstehende Änderungen automatisch nachholen (z. B. wenn das NAS aus war)."""
        while True:
            time.sleep(900)
            try:
                if self.auto_allowed() and not self.running() and self.pending_albums():
                    self.start("automatisch, ausstehende Änderungen")
            except Exception as e:  # noqa: BLE001
                log("Sync-Timer:", e)

    def status(self):
        d = dict(self.state)
        d["mounted"] = self.is_mounted()
        d["target"] = self.cfg.get("nas_target", "")
        d["auto"] = bool(self.cfg.get("auto_sync"))
        d["first_sync_needed"] = not self.manifest
        d["log"] = self.log[:50]
        return d
