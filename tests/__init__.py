# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests laufen mit einem eigenen, leeren HOME – echte Einstellungen/Verlauf bleiben unberührt."""
import os
import tempfile

os.environ["HOME"] = tempfile.mkdtemp(prefix="autorip-test-home-")
