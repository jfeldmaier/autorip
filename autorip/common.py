# SPDX-License-Identifier: GPL-3.0-or-later
"""Gemeinsames: Version, User-Agent, Protokoll."""
import collections
import time

import musicbrainzngs

from . import HOMEPAGE, __version__

VERSION = __version__
# MusicBrainz verlangt einen aussagekräftigen User-Agent mit Kontaktmöglichkeit
UA = {"User-Agent": f"autorip/{VERSION} ( {HOMEPAGE} )"}

musicbrainzngs.set_useragent("autorip", VERSION, HOMEPAGE)

LOG = collections.deque(maxlen=300)


def log(*a):
    line = time.strftime("[%H:%M:%S] ") + " ".join(str(x) for x in a)
    LOG.append(line)
    print(line, flush=True)
