"""The picture inside a window of the holder (optiscan/picture/crop.py)."""

import unittest

import numpy as np

from optiscan.picture import crop

BASE = np.array([49000, 21800, 12400], dtype=np.float32)
WINDOW = (300, 2300, 900, 2900)  # lines 300..2300, pixels 900..2900
LAG = (24, 12, 0)


def a_pass(gap_at_start=0, gap_at_end=0, gap_inside=None, rebate=0, picture=0.5):
    """A pass with one window: the holder dark round it, picture inside, clear film where asked."""
    rng = np.random.default_rng(3)
    data = np.full((2700, 3200, 3), 150, dtype=np.float32)
    x0, x1, y0, y1 = WINDOW
    film = np.broadcast_to(BASE * picture, (x1 - x0, y1 - y0, 3)) * rng.uniform(0.6, 1.2, (x1 - x0, y1 - y0, 1))
    film = film.copy()
    clear = BASE * 0.96
    if gap_at_start:
        film[:gap_at_start] = clear
    if gap_at_end:
        film[-gap_at_end:] = clear
    if gap_inside:
        film[gap_inside[0] : gap_inside[1]] = clear
    if rebate:
        film[:, :rebate] = clear
    for c in range(3):  # the colours lie LAG lines apart in the pass
        data[x0 + LAG[c] : x1 + LAG[c], y0:y1, c] = film[:, :, c]
    return data.astype("<u2")


class Tighten(unittest.TestCase):
    def cut(self, data):
        (x0, x1, y0, y1), found = crop.tighten(data, WINDOW, LAG, 3600, 5184, BASE)
        return [x0 - WINDOW[0], WINDOW[1] - x1, y0 - WINDOW[2], WINDOW[3] - y1], found

    def test_a_picture_that_fills_the_window_loses_only_the_shadow_of_the_holder(self):
        self.assertEqual(self.cut(a_pass()), ([crop.SHADOW] * 4, True))

    def test_a_wide_shadow_of_the_holder_is_taken_off_whole(self):
        """On an 8200i it is 24 to 28 lines at one end, and what was left of it was a white line (issue 15)."""
        data = a_pass().astype(np.float32)
        for c in range(3):
            end = WINDOW[1] + LAG[c]
            data[end - 28 : end, :, c] *= np.linspace(0.85, 0.05, 28)[:, None]
        taken, found = self.cut(data.astype("<u2"))
        self.assertTrue(found)
        self.assertAlmostEqual(taken[1], 30, delta=3)
        self.assertEqual(taken[0], crop.SHADOW)

    def test_a_dark_edge_of_the_picture_is_no_shadow(self):
        data = a_pass().astype(np.float32)
        for c in range(3):
            end = WINDOW[1] + LAG[c]
            data[end - 200 : end, :, c] *= 0.2   # a dark foreground that goes on farther than any shadow
        self.assertEqual(self.cut(data.astype("<u2"))[0][1], crop.SHADOW)

    def test_a_sliver_of_the_gap_at_either_end(self):
        taken, found = self.cut(a_pass(gap_at_start=48, gap_at_end=30))
        self.assertTrue(found)
        self.assertAlmostEqual(taken[0], 48 + crop.INSET, delta=3)
        self.assertAlmostEqual(taken[1], 30 + crop.INSET, delta=3)
        self.assertEqual(taken[2:], [crop.SHADOW] * 2)

    def test_a_gap_inside_leaves_the_longer_part(self):
        taken, found = self.cut(a_pass(gap_inside=(400, 600)))
        self.assertTrue(found)
        self.assertAlmostEqual(taken[0], 600 + crop.INSET, delta=3)
        self.assertEqual(taken[1], crop.SHADOW)

    def test_a_preview_loses_the_same_length_of_film(self):
        # every 12th line of the pass: a preview at 300 dpi; the shadow is SHADOW lines of 3600 per inch, one line of it
        data = a_pass(gap_inside=(400, 800))[::12]
        window = (WINDOW[0] // 12, WINDOW[1] // 12, WINDOW[2], WINDOW[3])
        (x0, x1, _, _), found = crop.tighten(data, window, (2, 1, 0), 300, 5184, BASE)
        self.assertTrue(found)
        self.assertEqual(window[1] - x1, 1)
        self.assertAlmostEqual((x0 - window[0]) * 12, 800, delta=24)

    def test_a_few_clear_lines_are_no_gap(self):
        self.assertEqual(self.cut(a_pass(gap_at_start=4, gap_inside=(900, 920)))[0][:2], [crop.SHADOW] * 2)

    def test_the_clear_edge_of_the_film(self):
        taken, _ = self.cut(a_pass(rebate=60))
        self.assertAlmostEqual(taken[2], 60 + crop.INSET, delta=3)

    def test_a_frame_of_clear_film_is_left_whole(self):
        window, found = crop.tighten(a_pass(gap_inside=(0, 2000)), WINDOW, LAG, 3600, 5184, BASE)
        self.assertEqual((window, found), (WINDOW, False))

    def test_the_level_of_clear_film_comes_from_the_brightest_window(self):
        data = a_pass(gap_at_start=100)
        dark = (300, 2300, 0, 800)  # nothing but the holder
        level = crop.base_level(data, [dark, WINDOW], LAG, 3600, 5184)
        self.assertTrue(np.allclose(level, BASE * 0.96, rtol=0.02))
