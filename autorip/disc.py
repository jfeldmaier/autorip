# SPDX-License-Identifier: GPL-3.0-or-later
"""CD lesen (Disc-ID, Titellängen) und titelweise rippen mit Zeitlimit und Wiederholung."""
import os
import subprocess
import threading
import time
import urllib.parse
from concurrent.futures import ThreadPoolExecutor

from .common import log

_discid = None


def get_discid():
    """Erst bei Bedarf laden – libdiscid spricht schon beim Import das Laufwerk an
    (ein hängendes Laufwerk soll Web-Oberfläche/Bibliothek/Sync nicht blockieren)."""
    global _discid
    if _discid is None:
        try:
            from libdiscid.compat import discid as d
        except ImportError:  # pip-Paket "discid"
            import discid as d
        _discid = d
    return _discid



def no_audio_state(dev):
    """Statustext, wenn keine Audio-CD lesbar ist (leer, Fach offen oder Daten-CD)."""
    try:
        import fcntl
        fd = os.open(dev, os.O_RDONLY | os.O_NONBLOCK)
        try:
            st = fcntl.ioctl(fd, 0x5327, 0)  # CDROM_DISC_STATUS
        finally:
            os.close(fd)
    except OSError:
        return "Warte auf CD"
    if st in (101, 102, 103, 104, 105):  # CDS_DATA_1/2, XA_2_1/2, MIXED ohne lesbare Audio-Titel
        label = ""
        try:
            with open(dev, "rb") as f:
                f.seek(16 * 2048 + 40)
                label = f.read(32).decode("ascii", "replace").strip()
        except OSError:
            pass
        return ("Keine Audio-CD: Daten-CD" + (f" „{label}“" if label else "")
                + " (z. B. PC-Spiel) – bitte auswerfen")
    return "Warte auf CD"


def read_disc(dev):
    d = get_discid().read(dev)
    qs = urllib.parse.parse_qs(urllib.parse.urlparse(d.submission_url).query)
    toc = qs["toc"][0].replace("+", " ") if "toc" in qs else None
    lengths = {}
    try:
        for t in d.tracks:
            lengths[int(t.number)] = float(getattr(t, "seconds", 0) or getattr(t, "sectors", 0) / 75)
    except Exception:  # noqa: BLE001
        pass
    return {"id": d.id, "toc": toc, "first": d.first_track_num, "last": d.last_track_num,
            "lengths": lengths}


class Ripper(threading.Thread):
    """Liest Titel für Titel mit cdparanoia und kodiert parallel mit lame.

    Unlesbare Titel werden übersprungen:
      1. Versuch: normale Fehlerkorrektur, Zeitlimit = max(3 min, timeout_factor × Titellänge)
      2. Versuch: ohne Fehlerkorrektur (-Z, schnell), Zeitlimit = max(90 s, halb so lang)
      danach wird der Titel ausgelassen. Reagiert das Laufwerk bei 3 Titeln in Folge nicht,
      wird die CD abgebrochen.
    """

    MIN_TIMEOUT = 180  # Sekunden, 1. Versuch
    MIN_TIMEOUT2 = 90  # Sekunden, 2. Versuch

    def __init__(self, dev, first, last, tmp, lame_opts, lengths=None, timeout_factor=3.0):
        super().__init__(daemon=True)
        self.dev, self.first, self.last, self.tmp = dev, first, last, tmp
        self.lame_opts = lame_opts
        self.lengths = lengths or {}
        self.timeout_factor = float(timeout_factor)
        self.total = last - first + 1
        self.ripped = self.encoded = 0
        self.error = None
        self.files = {}  # Titelnummer -> mp3-Pfad
        self.skipped = []  # nicht lesbare Titelnummern
        self.note = ""
        self._cancel = threading.Event()
        self._proc = None

    def cancel(self):
        self._cancel.set()
        if self._proc and self._proc.poll() is None:
            self._proc.kill()

    @property
    def status(self):
        if self.error:
            return "FEHLER: " + self.error
        s = f"Gelesen {self.ripped}/{self.total} · kodiert {self.encoded}/{self.total}"
        if self.skipped:
            s += " · übersprungen: " + ", ".join(map(str, self.skipped))
        return s + (f" · {self.note}" if self.note else "")

    def _encode(self, n, wav):
        mp3 = os.path.join(self.tmp, f"t{n:02d}.mp3")
        r = subprocess.run(["lame", "--quiet", *self.lame_opts, wav, mp3],
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(f"lame Titel {n}: {r.stderr.strip()}")
        os.remove(wav)
        self.files[n] = mp3
        self.encoded += 1

    def _rip_once(self, n, wav, extra, timeout):
        """True = gelesen, False = Fehler/Zeitüberschreitung."""
        errf = os.path.join(self.tmp, f"t{n:02d}.err")
        with open(errf, "w") as ef:
            self._proc = subprocess.Popen(["cdparanoia", "-q", *extra, "-d", self.dev, str(n), wav],
                                          stdout=subprocess.DEVNULL, stderr=ef)
        start = time.time()
        while self._proc.poll() is None:
            if self._cancel.is_set():
                self._proc.kill()
                raise RuntimeError("abgebrochen")
            if time.time() - start > timeout:
                log(f"Titel {n}: nach {int(timeout // 60)} min {int(timeout % 60)} s nicht fertig – breche ab")
                self._proc.kill()
                try:  # hängt das Laufwerk, kann der Prozess noch eine Weile festhängen
                    self._proc.wait(30)
                except subprocess.TimeoutExpired:
                    log(f"Titel {n}: cdparanoia reagiert nicht auf Abbruch – mache trotzdem weiter")
                break
            time.sleep(1)
        ok = self._proc.poll() == 0 and os.path.exists(wav) and os.path.getsize(wav) > 44
        if not ok:
            try:
                err = open(errf).read().strip()[-300:]
            except OSError:
                err = ""
            if err:
                log(f"Titel {n}: {err}")
            if os.path.exists(wav):
                os.remove(wav)
        return ok

    def run(self):
        pool = ThreadPoolExecutor(max(1, (os.cpu_count() or 2) - 1))
        futs = []
        dead_in_row = 0
        try:
            for n in range(self.first, self.last + 1):
                if self._cancel.is_set():
                    raise RuntimeError("abgebrochen")
                wav = os.path.join(self.tmp, f"t{n:02d}.wav")
                secs = self.lengths.get(n) or 600
                t1 = max(self.MIN_TIMEOUT, self.timeout_factor * secs)
                ok = self._rip_once(n, wav, [], t1)
                if self._cancel.is_set():
                    raise RuntimeError("abgebrochen")
                if not ok:
                    self.note = f"Titel {n} schwer lesbar – 2. Versuch ohne Fehlerkorrektur"
                    log(self.note)
                    ok = self._rip_once(n, wav, ["-Z"], max(self.MIN_TIMEOUT2, t1 / 2))
                    self.note = ""
                if not ok:
                    self.skipped.append(n)
                    dead_in_row += 1
                    log(f"Titel {n} nicht lesbar – wird übersprungen")
                    if dead_in_row >= 3:
                        raise RuntimeError("Laufwerk reagiert nicht mehr (3 Titel in Folge unlesbar)")
                    continue
                dead_in_row = 0
                self.ripped += 1
                futs.append(pool.submit(self._encode, n, wav))
            for f in futs:
                f.result()
            if len(self.skipped) == self.total:
                raise RuntimeError("kein einziger Titel lesbar")
        except Exception as e:  # noqa: BLE001
            self.error = str(e)
        finally:
            pool.shutdown(wait=True)
