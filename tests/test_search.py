# SPDX-License-Identifier: GPL-3.0-or-later
import os
import unittest

from autorip.metadata import mb_query
from autorip.nassync import gvfs_path


class MusicBrainzQueryTest(unittest.TestCase):
    def test_last_word_is_prefix(self):
        self.assertEqual(mb_query("pettersson und find"),
                         "(pettersson AND und AND find*)^3 OR (pettersson und find)")

    def test_lucene_special_chars_are_escaped(self):
        self.assertIn(r"\?\?\?", mb_query("Die drei ??? Kids"))

    def test_operators_and_empty_input(self):
        self.assertIsNone(mb_query("AND OR"))
        self.assertEqual(mb_query("a"), "(a)^3 OR (a)")


class GvfsPathTest(unittest.TestCase):
    def test_smb_url(self):
        uid = os.getuid()
        self.assertEqual(gvfs_path("smb://NAS.local/Share/Kinder Hörspiele/"),
                         f"/run/user/{uid}/gvfs/smb-share:server=nas.local,share=share/Kinder Hörspiele")

    def test_local_path_and_empty(self):
        self.assertEqual(gvfs_path("/mnt/nas/"), "/mnt/nas")
        self.assertIsNone(gvfs_path(""))

    def test_rejects_other_schemes(self):
        with self.assertRaises(ValueError):
            gvfs_path("ftp://nas/share")


if __name__ == "__main__":
    unittest.main()
