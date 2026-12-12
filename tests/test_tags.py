# SPDX-License-Identifier: GPL-3.0-or-later
import os
import tempfile
import unittest

from mutagen.id3 import ID3
from PIL import Image

from autorip.artwork import final_cover, jpeg_bytes, squarify
from autorip.library import Library
from autorip.tags import album_tag, folder_name, norm, safe, track_filename, write_tags


def meta(**kw):
    m = {"artist": "Sven Nordqvist", "album": "Pettersson und Findus", "year": "2004",
         "genre": "Kinderhörspiel", "disc": 2, "discs": 3, "uuid": "u-1", "release_id": "r-1",
         "tracks": [{"title": "Teil 1"}, {"title": "Teil 2", "artist": "Gast"}]}
    m.update(kw)
    return m


class NamingTest(unittest.TestCase):
    def test_norm(self):
        self.assertEqual(norm("Die drei ??? Kids – Folge 1"), "diedreikidsfolge1")
        self.assertEqual(norm("Blümchen"), "blumchen")

    def test_safe_removes_path_chars(self):
        self.assertEqual(safe('a/b\\c:d*e?"f<g>h|'), "a-b-c-d-e--f-g-h-")
        self.assertEqual(safe("  ..  "), "Unbekannt")
        self.assertEqual(len(safe("x" * 500)), 120)

    def test_album_suffix_only_for_boxes(self):
        self.assertEqual(album_tag(meta()), "Pettersson und Findus (CD2)")
        self.assertEqual(album_tag(meta(), suffix=False), "Pettersson und Findus")
        self.assertEqual(album_tag(meta(disc=1, discs=1)), "Pettersson und Findus")

    def test_file_and_folder_names(self):
        self.assertEqual(folder_name(meta()), "Sven Nordqvist - Pettersson und Findus (CD2)")
        self.assertEqual(track_filename(3, "A", "B/C"), "03 - A - B-C.mp3")


class TagRoundTripTest(unittest.TestCase):
    def test_write_and_read_back(self):
        root = tempfile.mkdtemp()
        album = os.path.join(root, folder_name(meta()))
        os.makedirs(album)
        cover = jpeg_bytes(final_cover(squarify(Image.new("RGB", (400, 300), "navy"), 300), 2, 3))
        m = meta()
        for i, t in enumerate(m["tracks"], 1):
            f = os.path.join(album, track_filename(i, m["artist"], t["title"]))
            with open(f, "wb") as fh:
                fh.write(b"\xff\xfb\x90\x00" * 100)  # Dummy-MP3-Rahmen
            write_tags(f, m, i, True, cover)
        tags = ID3(os.path.join(album, track_filename(2, m["artist"], "Teil 2")))
        self.assertEqual(str(tags["TALB"]), "Pettersson und Findus (CD2)")
        self.assertEqual(str(tags["TPOS"]), "2/3")
        self.assertEqual(str(tags["TRCK"]), "2/2")
        self.assertEqual(str(tags["TPE1"]), "Gast")
        self.assertEqual(str(tags["TXXX:AUTORIP Album Id"]), "u-1")
        self.assertEqual(tags.version[:2], (2, 3))
        self.assertTrue(tags.getall("APIC")[0].data.startswith(b"\xff\xd8"))

        lib = Library({"out": root, "cover_size": 300})
        albums = lib.scan()
        self.assertEqual(len(albums), 1)
        a = lib.get(albums[0]["id"])
        self.assertEqual((a["artist"], a["album"], a["disc"], a["discs"]),
                         ("Sven Nordqvist", "Pettersson und Findus", 2, 3))
        self.assertEqual([t["title"] for t in a["tracks"]], ["Teil 1", "Teil 2"])

    def test_library_rejects_paths_outside_music_dir(self):
        lib = Library({"out": tempfile.mkdtemp(), "cover_size": 300})
        with self.assertRaises(KeyError):
            lib.get("../../etc")


if __name__ == "__main__":
    unittest.main()


class LegacyTagTest(unittest.TestCase):
    """Bis 2.1.0 hieß das Projekt cdrip: dessen Album-Id muss weiter erkannt und beim Schreiben ersetzt werden."""

    def test_old_cdrip_album_id(self):
        from mutagen.id3 import TXXX
        root = tempfile.mkdtemp()
        album = os.path.join(root, folder_name(meta()))
        os.makedirs(album)
        m = meta()
        files = []
        for i, t in enumerate(m["tracks"], 1):
            f = os.path.join(album, track_filename(i, m["artist"], t["title"]))
            with open(f, "wb") as fh:
                fh.write(b"\xff\xfb\x90\x00" * 100)
            write_tags(f, m, i, True)
            tags = ID3(f)
            tags.delall("TXXX:AUTORIP Album Id")
            tags.add(TXXX(encoding=1, desc="CDRIP Album Id", text="alt-1"))
            tags.save(f, v2_version=3)
            files.append(f)

        lib = Library({"out": root, "cover_size": 300})
        self.assertEqual(lib.scan()[0]["uuid"], "alt-1")

        write_tags(files[0], meta(uuid="alt-1"), 1, True)
        tags = ID3(files[0])
        self.assertEqual(str(tags["TXXX:AUTORIP Album Id"]), "alt-1")
        self.assertNotIn("TXXX:CDRIP Album Id", tags)
