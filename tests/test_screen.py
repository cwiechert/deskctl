"""Screen helpers on synthetic images (no real capture is needed)."""

import os
import unittest
from unittest import mock

import cv2
import numpy as np

from deskctl import _sendinput as si
from deskctl import screen
from deskctl.screen import HSVRange, Region
from support import TempHomeMixin

DESK = Region(0, 0, 1920, 1080)


def _patch_desktop(test):
    patcher = mock.patch.object(screen, "virtual_screen", lambda: DESK)
    patcher.start()
    test.addCleanup(patcher.stop)


class ScreenshotTest(TempHomeMixin, unittest.TestCase):
    def setUp(self):
        super().setUp()
        _patch_desktop(self)
        patcher = mock.patch.object(si, "cursor_position", lambda: (50, 50))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_reduced_to_max_side(self):
        image = np.zeros((1080, 1920, 3), np.uint8)
        info = screen.screenshot(None, image=image)
        self.assertEqual(info["size"], [1280, 720])
        self.assertAlmostEqual(info["scale"], 1280 / 1920, places=3)
        self.assertEqual(info["region"], [0, 0, 1920, 1080])
        self.assertTrue(os.path.isfile(info["path"]))
        self.assertTrue(info["path"].startswith(self.home))

    def test_zoom_and_grid_lines(self):
        image = np.zeros((100, 200, 3), np.uint8)
        info = screen.screenshot((100, 100, 200, 100), image=image, scale=2, grid=50, cursor=False)
        self.assertEqual(info["size"], [400, 200])
        saved = screen.load_image(info["path"])
        # Grid lines at screen x = 150, 200, 250 -> image x = 100, 200, 300 (magenta blend).
        for ix in (100, 200, 300):
            b, g, r = saved[150, ix]
            self.assertGreater(int(r), 100)
            self.assertGreater(int(b), 100)
            self.assertLess(int(g), 50)

    def test_out_path_and_pruning(self):
        image = np.zeros((10, 10, 3), np.uint8)
        target = os.path.join(self.home, "sub", "x.png")
        info = screen.screenshot((0, 0, 10, 10), image=image, path=target)
        self.assertEqual(os.path.normcase(info["path"]), os.path.normcase(os.path.abspath(target)))
        for _ in range(5):
            screen.screenshot((0, 0, 10, 10), image=image)
        with mock.patch.object(screen, "MAX_SHOTS", 3):
            screen._prune_shots(3)
        self.assertEqual(len(list(screen.state.shots_dir().glob("shot-*.png"))), 3)

    def test_bad_scale(self):
        with self.assertRaises(ValueError):
            screen.screenshot((0, 0, 10, 10), image=np.zeros((10, 10, 3), np.uint8), scale=10)


class RegionTest(unittest.TestCase):
    def setUp(self):
        _patch_desktop(self)

    def test_to_region(self):
        self.assertEqual(screen.to_region((1, 2, 3, 4)), Region(1, 2, 3, 4))
        self.assertEqual(screen.to_region({"left": 1, "top": 2, "width": 3, "height": 4}), Region(1, 2, 3, 4))
        self.assertEqual(screen.to_region(None), DESK)

    def test_clip(self):
        self.assertEqual(screen.clip_region((1900, 1000, 100, 100)), Region(1900, 1000, 20, 80))
        with self.assertRaises(ValueError):
            screen.clip_region((3000, 0, 10, 10))


class FindImageTest(unittest.TestCase):
    def setUp(self):
        _patch_desktop(self)
        rng = np.random.default_rng(7)
        self.hay = rng.integers(0, 60, size=(300, 500, 3), dtype=np.uint8)
        self.needle = rng.integers(0, 255, size=(20, 30, 3), dtype=np.uint8)
        self.spots = [(40, 50), (200, 120), (420, 260)]
        for x, y in self.spots:
            self.hay[y:y + 20, x:x + 30] = self.needle
        self.region = (100, 100, 500, 300)

    def test_all_matches_with_offset(self):
        found = screen.find_image(self.needle, self.region, haystack=self.hay, max_results=10)
        self.assertEqual(sorted((m.left, m.top) for m in found),
                         sorted((x + 100, y + 100) for x, y in self.spots))
        self.assertTrue(all(m.score > 0.99 for m in found))
        self.assertEqual(found[0].to_dict()["center"], [found[0].left + 15, found[0].top + 10])

    def test_max_results_and_confidence(self):
        self.assertEqual(len(screen.find_image(self.needle, self.region, haystack=self.hay)), 1)
        other = np.random.default_rng(99).integers(0, 255, size=(20, 30, 3), dtype=np.uint8)
        self.assertEqual(screen.find_image(other, self.region, haystack=self.hay), [])

    def test_flat_template(self):
        self.assertTrue(screen.is_flat(np.zeros((5, 5, 3), np.uint8)))
        self.assertEqual(screen.find_image(np.zeros((20, 30, 3), np.uint8), self.region, haystack=self.hay), [])
        hay = self.hay.copy()
        hay[150:190, 300:360] = (10, 200, 30)
        found = screen.find_image(np.full((20, 30, 3), (10, 200, 30), np.uint8), self.region, haystack=hay)
        self.assertEqual(len(found), 1)
        self.assertGreater(found[0].score, 0.99)

    def test_template_bigger_than_area(self):
        self.assertEqual(screen.find_image(self.hay, (0, 0, 50, 50), haystack=self.hay[:50, :50]), [])


class ColourTest(unittest.TestCase):
    def test_suggest_ranges(self):
        red = screen.suggest_hsv_range(2, 200, 200)
        self.assertGreater(red.hue_min, red.hue_max)  # wraps around 0
        dark = screen.suggest_hsv_range(100, 200, 20)
        self.assertEqual((dark.hue_min, dark.hue_max, dark.sat_min, dark.sat_max), (0, 179, 0, 255))
        grey = screen.suggest_hsv_range(100, 10, 128)
        self.assertEqual((grey.hue_min, grey.hue_max), (0, 179))

    def test_red_wraps_in_mask(self):
        hsv = np.zeros((1, 4, 3), np.uint8)
        hsv[0, :, 0] = [175, 5, 90, 12]
        hsv[0, :, 1:] = 200
        bgr = cv2.cvtColor(hsv, cv2.COLOR_HSV2BGR)
        mask = screen.color_mask(bgr, HSVRange(170, 10, 100, 255, 100, 255))
        self.assertEqual(list(mask[0] > 0), [True, True, False, False])

    def test_default_range_matches_everything(self):
        image = np.random.default_rng(3).integers(0, 255, size=(20, 30, 3), dtype=np.uint8)
        self.assertTrue((screen.color_mask(image, HSVRange()) > 0).all())


class FindColorTest(unittest.TestCase):
    RED = HSVRange(170, 10, 100, 255, 100, 255)

    def setUp(self):
        _patch_desktop(self)

    def test_boxes_centers_and_order(self):
        frame = np.zeros((100, 200, 3), np.uint8)
        cv2.rectangle(frame, (100, 60), (109, 69), (0, 0, 255), -1)  # red square 10x10
        cv2.rectangle(frame, (10, 20), (39, 49), (0, 0, 255), -1)    # red square 30x30
        found = screen.find_color(self.RED, Region(500, 300, 200, 100), image=frame)
        self.assertEqual([d["box"] for d in found], [(510, 320, 30, 30), (600, 360, 10, 10)])
        self.assertEqual(found[0]["center"], (524, 334))
        self.assertGreater(found[0]["area"], found[1]["area"])
        bigger = screen.find_color(self.RED, Region(500, 300, 200, 100), image=frame, min_area=200)
        self.assertEqual(len(bigger), 1)

    def test_merge_joins_nearby_blobs(self):
        frame = np.zeros((40, 120, 3), np.uint8)
        for x in (10, 20, 30):  # three "letters" 6 px wide with 4 px gaps
            cv2.rectangle(frame, (x, 10), (x + 5, 29), (0, 0, 255), -1)
        cv2.rectangle(frame, (80, 10), (85, 29), (0, 0, 255), -1)  # another word, far away
        region = Region(0, 0, 120, 40)
        self.assertEqual(len(screen.find_color(self.RED, region, image=frame)), 4)
        merged = screen.find_color(self.RED, region, image=frame, merge=4)
        self.assertEqual(sorted(d["box"] for d in merged), [(10, 10, 26, 20), (80, 10, 6, 20)])
        self.assertEqual(len(screen.find_color(self.RED, region, image=frame, merge=3)), 4)
        with self.assertRaises(ValueError):
            screen.find_color(self.RED, region, image=frame, merge=-1)


class WaitTest(unittest.TestCase):
    def setUp(self):
        a = np.zeros((60, 60, 3), np.uint8)
        b = a.copy()
        b[:30] = 255
        self.a, self.b = a, b

    def test_wait_stable(self):
        frames = iter([self.a, self.b, self.a] + [self.a] * 500)
        took = screen.wait_stable(frames=lambda: next(frames), stable_for=0.15, poll=0.01, timeout=3)
        self.assertIsNotNone(took)
        self.assertGreaterEqual(took, 0.15)

    def test_wait_stable_timeout(self):
        flip = [self.a, self.b]
        state = {"i": 0}

        def frames():
            state["i"] += 1
            return flip[state["i"] % 2]

        self.assertIsNone(screen.wait_stable(frames=frames, stable_for=0.2, poll=0.01, timeout=0.3))

    def test_wait_change(self):
        frames = iter([self.a, self.a, self.b] + [self.b] * 500)
        self.assertIsNotNone(screen.wait_change(frames=lambda: next(frames), poll=0.01, timeout=2))
        self.assertIsNone(screen.wait_change(frames=lambda: self.a, poll=0.01, timeout=0.1))


if __name__ == "__main__":
    unittest.main()
