from __future__ import annotations

import unittest

from nodescope.webui import _centered_in_work_area


class WindowCenteringTests(unittest.TestCase):
    def test_centers_inside_primary_work_area(self) -> None:
        self.assertEqual(
            _centered_in_work_area((0, 0, 1920, 1040), (1280, 800)),
            (320, 120),
        )

    def test_centers_inside_monitor_with_negative_coordinates(self) -> None:
        self.assertEqual(
            _centered_in_work_area((-1920, 0, 0, 1040), (1280, 800)),
            (-1600, 120),
        )

    def test_centers_inside_high_dpi_physical_work_area(self) -> None:
        self.assertEqual(
            _centered_in_work_area((0, 0, 2560, 1400), (1600, 1000)),
            (480, 200),
        )


if __name__ == "__main__":
    unittest.main()
