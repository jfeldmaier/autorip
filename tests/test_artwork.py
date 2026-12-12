# SPDX-License-Identifier: GPL-3.0-or-later
import unittest

from PIL import Image

from autorip.artwork import add_disc_badge, final_cover, squarify


class ArtworkTest(unittest.TestCase):
    def test_square_input_is_scaled(self):
        self.assertEqual(squarify(Image.new("RGB", (1000, 1000), "red"), 300).size, (300, 300))

    def test_landscape_input_is_padded_not_cropped(self):
        img = Image.new("RGB", (800, 400), "white")
        out = squarify(img, 400)
        self.assertEqual(out.size, (400, 400))

    def test_badge_only_for_multi_disc(self):
        base = Image.new("RGB", (300, 300), "white")
        self.assertIs(final_cover(base, 1, 1), base)
        badged = final_cover(base, 2, 3)
        self.assertEqual(badged.size, (300, 300))
        self.assertNotEqual(badged.getpixel((280, 280)), (255, 255, 255))  # Schild unten rechts

    def test_badge_colors_differ_per_disc(self):
        base = Image.new("RGB", (300, 300), "white")
        def colors(n):
            img = add_disc_badge(base, n).convert("RGB")
            return {c for _, c in img.getcolors(300 * 300) if c != (255, 255, 255)}
        self.assertTrue(colors(1))
        self.assertNotEqual(colors(1), colors(2))


if __name__ == "__main__":
    unittest.main()
