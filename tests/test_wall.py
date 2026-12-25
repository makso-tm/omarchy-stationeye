"""The camera wall's geometry (#61): grid shape, cells and the monitor's usable area."""

import unittest

from stationeye import wall


def monitor(name="DP-1", width=1920, height=1080, scale=1.0, transform=0, x=0, y=0,
            reserved=(0, 30, 0, 0), focused=False, workspace=1, **extra):
    return {"name": name, "x": x, "y": y, "width": width, "height": height, "scale": scale,
            "transform": transform, "reserved": list(reserved), "focused": focused,
            "activeWorkspace": {"id": workspace}, **extra}


# Landscape and portrait monitors of different sizes and scales.
MONITORS = [
    monitor("laptop", 2736, 1824, scale=2, reserved=(0, 26, 0, 0)),
    monitor("full-hd", 1920, 1080),
    monitor("4k", 3840, 2160, scale=1.5, x=1368),
    monitor("ultrawide", 3440, 1440),
    monitor("portrait", 2560, 1440, transform=1, y=900),
    monitor("portrait-hidpi", 3840, 2160, scale=2, transform=3, reserved=(0, 0, 0, 30)),
]


class Cells(unittest.TestCase):
    def test_every_feed_fits_its_monitor_without_overlap(self):
        for mon in MONITORS:
            area = wall.monitor_area([mon])["area"]
            ax, ay, aw, ah = area
            for count in range(1, 17):
                with self.subTest(monitor=mon["name"], count=count):
                    rects = wall.cells(count, area)
                    self.assertEqual(len(rects), count)
                    for x, y, w, h in rects:
                        self.assertGreaterEqual(x, ax)
                        self.assertGreaterEqual(y, ay)
                        self.assertLessEqual(x + w, ax + aw)
                        self.assertLessEqual(y + h, ay + ah)
                        self.assertEqual(h, w * 9 // 16)       # 16:9 feeds
                    for i, a in enumerate(rects):
                        for b in rects[i + 1:]:
                            apart = (a[0] + a[2] <= b[0] or b[0] + b[2] <= a[0]
                                     or a[1] + a[3] <= b[1] or b[1] + b[3] <= a[1])
                            self.assertTrue(apart, f"{a} overlaps {b}")

    def test_title_bars_get_room_above_each_row(self):
        for count in (2, 4, 9):
            with self.subTest(count=count):
                rects = wall.cells(count, (8, 34, 1352, 870), bar=30)
                for x, y, w, h in rects:
                    self.assertGreaterEqual(y - 30, 34)                # the top bar stays inside
                    self.assertLessEqual(y + h, 34 + 870)
                rows = sorted({r[1] for r in rects})
                for upper, lower in zip(rows, rows[1:]):
                    # The lower row's title bar starts below the upper row's window.
                    self.assertGreaterEqual(lower - 30, upper + rects[0][3] + wall.GAP)

    def test_shape_follows_the_monitors_aspect_ratio(self):
        landscape = [wall.shape(n, 1904, 1034) for n in (1, 2, 4, 6, 9, 16)]
        self.assertEqual(landscape, [(1, 1), (2, 1), (2, 2), (3, 2), (3, 3), (4, 4)])
        portrait = [wall.shape(n, 1046, 1904) for n in (1, 2, 4, 9, 16)]
        self.assertEqual(portrait, [(1, 1), (1, 2), (1, 4), (2, 5), (2, 8)])

    def test_a_single_feed_fills_the_area_and_is_centred(self):
        [(x, y, w, h)] = wall.cells(1, (8, 38, 1904, 1500))     # as wide as the area
        self.assertEqual((x, w, h), (8, 1904, 1071))
        self.assertAlmostEqual(y - 38, 38 + 1500 - (y + h), delta=1)
        [(x, y, w, h)] = wall.cells(1, (8, 38, 1904, 1034))     # as high as the area
        self.assertEqual((y, w), (38 + (1034 - 1033) // 2, 1838))
        self.assertAlmostEqual(x - 8, 8 + 1904 - (x + w), delta=1)

    def test_a_short_last_row_is_centred(self):
        rects = wall.cells(3, (0, 0, 1904, 1034))         # 2 x 2 with one feed below
        first_row = rects[0][0] + (rects[1][0] + rects[1][2])
        self.assertAlmostEqual(rects[2][0] * 2 + rects[2][2], first_row, delta=2)

    def test_nothing_to_show(self):
        self.assertEqual(wall.cells(0, (0, 0, 1920, 1080)), [])


class Pages(unittest.TestCase):
    def test_pages(self):
        self.assertEqual([wall.pages(n, 4) for n in (0, 1, 4, 5, 9, 30)], [1, 1, 1, 2, 3, 8])
        self.assertEqual(wall.pages(5, 0), 5)                # at least one per page


class MonitorArea(unittest.TestCase):
    def test_logical_size_without_the_bar(self):
        found = wall.monitor_area([monitor("eDP-1", 2736, 1824, scale=2, reserved=(0, 26, 0, 0),
                                           focused=True, workspace=4)])
        self.assertEqual(found["name"], "eDP-1")
        self.assertEqual(found["workspace"], 4)
        g = wall.GAP
        self.assertEqual(found["area"], (g, 26 + g, 1368 - 2 * g, 912 - 26 - 2 * g))

    def test_rotated_and_offset(self):
        found = wall.monitor_area([monitor("side", 2560, 1440, transform=1, x=1920, y=0, reserved=(0, 0, 0, 0))])
        g = wall.GAP
        self.assertEqual(found["area"], (1920 + g, g, 1440 - 2 * g, 2560 - 2 * g))

    def test_choice_of_monitor(self):
        mons = [monitor("eDP-1", focused=True), monitor("DP-1"), monitor("DP-2", disabled=True)]
        self.assertEqual(wall.monitor_area(mons, ["DP-1", "eDP-1"])["name"], "DP-1")      # pinned
        self.assertEqual(wall.monitor_area(mons, ["HDMI-A-1", "DP-1"])["name"], "DP-1")   # pinned one missing
        self.assertEqual(wall.monitor_area(mons, ["DP-2"])["name"], "eDP-1")             # disabled: focused
        self.assertEqual(wall.monitor_area(mons)["name"], "eDP-1")
        self.assertEqual(wall.monitor_area([monitor("A"), monitor("B")])["name"], "A")   # none focused
        self.assertIsNone(wall.monitor_area([]))


if __name__ == "__main__":
    unittest.main()
