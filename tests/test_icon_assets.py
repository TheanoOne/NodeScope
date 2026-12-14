from __future__ import annotations

import unittest
from pathlib import Path

from PIL import Image


EXPECTED_SIZES = {
    (16, 16),
    (20, 20),
    (24, 24),
    (32, 32),
    (40, 40),
    (48, 48),
    (64, 64),
    (128, 128),
    (256, 256),
}


class IconAssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        path = Path(__file__).resolve().parent.parent / "assets" / "nodescope.ico"
        cls.icon = Image.open(path)
        cls.icon.load()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.icon.close()

    def _frame(self, size: int) -> Image.Image:
        return self.icon.ico.getimage((size, size)).convert("RGBA")

    def test_ico_contains_all_windows_rendering_sizes(self) -> None:
        self.assertEqual(self.icon.format, "ICO")
        self.assertEqual(set(self.icon.ico.sizes()), EXPECTED_SIZES)

    def test_every_frame_has_clean_antialiased_orange_edges(self) -> None:
        for width, height in EXPECTED_SIZES:
            size = width
            with self.subTest(size=size):
                frame = self._frame(size)
                self.assertEqual(frame.mode, "RGBA")
                self.assertEqual(frame.size, (width, height))

                # Fully transparent corners and transparent outer padding keep
                # the rounded square from clipping or producing square halos.
                for x, y in (
                    (0, 0),
                    (size - 1, 0),
                    (0, size - 1),
                    (size - 1, size - 1),
                ):
                    self.assertEqual(frame.getpixel((x, y))[3], 0)

                alpha_histogram = frame.getchannel("A").histogram()
                self.assertGreater(
                    sum(alpha_histogram[1:255]),
                    0,
                    "edges must use alpha antialiasing rather than hard steps",
                )

                # Catch the old teal/cyan highlight and dark/black fringe.
                pixels = list(frame.get_flattened_data())
                cyan_fringe = [
                    (r, g, b, a)
                    for r, g, b, a in pixels
                    if a > 0 and r < 100 and g > 120 and b > 100
                ]
                dark_fringe = [
                    (r, g, b, a)
                    for r, g, b, a in pixels
                    if a > 128 and max(r, g, b) < 100
                ]
                self.assertEqual(cyan_fringe, [])
                self.assertEqual(dark_fringe, [])

                near = max(2, round(size * 0.18))
                far = size - 1 - near
                top_left = frame.getpixel((near, near))
                bottom_right = frame.getpixel((far, far))
                self.assertEqual(top_left[3], 255)
                self.assertEqual(bottom_right[3], 255)
                self.assertGreaterEqual(top_left[0], 248)
                self.assertGreaterEqual(top_left[1], 130)
                self.assertLess(top_left[2], 90)
                self.assertGreater(top_left[0], bottom_right[0])
                self.assertGreater(top_left[1], bottom_right[1])
                self.assertGreater(top_left[2], bottom_right[2])

    def test_white_n_is_centered_and_legible_at_every_size(self) -> None:
        for width, height in EXPECTED_SIZES:
            size = width
            with self.subTest(size=size):
                frame = self._frame(size)
                white_points = [
                    (x, y)
                    for y in range(height)
                    for x in range(width)
                    if (
                        (pixel := frame.getpixel((x, y)))[3] > 128
                        and min(pixel[0], pixel[1], pixel[2]) > 220
                    )
                ]
                self.assertTrue(white_points)
                xs = [point[0] for point in white_points]
                ys = [point[1] for point in white_points]
                glyph_width = max(xs) - min(xs) + 1
                glyph_height = max(ys) - min(ys) + 1
                self.assertLessEqual(abs((min(xs) + max(xs)) / 2 - (size - 1) / 2), 0.5)
                self.assertLessEqual(abs((min(ys) + max(ys)) / 2 - (size - 1) / 2), 0.5)
                self.assertGreaterEqual(glyph_height, max(4, round(size * 0.28)))
                self.assertLessEqual(glyph_height, round(size * 0.42))
                self.assertGreaterEqual(glyph_width, max(3, round(size * 0.18)))


if __name__ == "__main__":
    unittest.main()
