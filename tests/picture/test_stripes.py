"""optiscan/picture/stripes.py on small made-up passes: the streaks of single sensor pixels, the factors `gains`
gives (ones where there is nothing to go by, NaN for a pixel too far off) and `apply` at the ends and with too few
good rows. The block size and the window of the sensor are made small for the test (patched), so a pass is a few
dozen lines. Needs numpy."""

import unittest
from unittest import mock

try:
    import numpy as np
except ImportError:  # pragma: no cover
    np = None

from optiscan.film import frames

if np is not None:
    from optiscan.picture import stripes

PIXELS, LINES, LEVEL = 720, 40, 20000.0
SMALL = {"BLOCK": 8, "STEP": 1, "LEAST_BLOCKS": 3}


def pass_with(off=None):
    """A flat pass of LINES lines (factors given by `off` as {(pixel, colour): factor}); the colours are one level."""
    data = np.full((LINES, PIXELS, 3), LEVEL, dtype=np.float64)
    for (pixel, colour), factor in (off or {}).items():
        data[:, pixel, colour] *= factor
    return data.round().astype(np.uint16)


def small(test):
    """The window of the sensor from 10 to 700 and blocks of 8 lines, for the length of the test."""
    def run(self, *a):
        with mock.patch.multiple(stripes, **SMALL), mock.patch.object(frames, "ACROSS", (10, 700)):
            return test(self, *a)
    run.__name__ = test.__name__
    return run


@unittest.skipIf(np is None, "numpy is not installed")
class Smooth(unittest.TestCase):
    def test_the_mean_of_the_neighbours_without_the_pixel_and_the_ones_next_to_it(self):
        v = np.zeros(61)
        v[30] = 1.0
        out = stripes.smooth(v)
        self.assertEqual(out[30], 0.0)                     # the pixel itself is not in its own neighbourhood
        self.assertAlmostEqual(out[30 + 3], 1 / (2 * (stripes.REACH - stripes.SKIP)))
        self.assertEqual(out[30 + 2], 0.0)                 # within SKIP: left out
        self.assertEqual(out[30 + stripes.REACH + 1], 0.0)  # beyond REACH: not in the window

    def test_a_flat_row_and_the_ends_held(self):
        np.testing.assert_allclose(stripes.smooth(np.full(10, 3.0)), 3.0)    # shorter than the reach: the ends held
        np.testing.assert_allclose(stripes.smooth(np.full((10, 3), 3.0)), 3.0)

    def test_colours_are_separate(self):
        v = np.zeros((40, 3))
        v[20, 1] = 1.0
        out = stripes.smooth(v)
        self.assertEqual(out[:, 0].any() or out[:, 2].any(), False)
        self.assertTrue(out[:, 1].any())


@unittest.skipIf(np is None, "numpy is not installed")
class Gains(unittest.TestCase):
    @small
    def test_a_flat_pass_has_no_streaks(self):
        s = stripes.streaks(pass_with())
        self.assertIsNotNone(s)
        self.assertEqual(s.shape, (PIXELS, 3))
        np.testing.assert_allclose(s, 0.0, atol=1e-9)
        g = stripes.gains(pass_with())
        self.assertEqual((g.shape, g.dtype), ((PIXELS, 3), np.float32))
        np.testing.assert_allclose(g, 1.0, atol=1e-6)

    @small
    def test_a_light_pixel_gets_the_factor_that_takes_it_down(self):
        g = stripes.gains(pass_with({(300, 0): 1.03}))
        self.assertAlmostEqual(float(g[300, 0]), 1 / 1.03, places=3)
        self.assertTrue(np.isnan(g).sum() == 0)
        np.testing.assert_allclose(g[:, 1:], 1.0, atol=1e-6)     # the other colours are not touched
        g = stripes.gains(pass_with({(300, 2): 0.97}))
        self.assertAlmostEqual(float(g[300, 2]), 1 / 0.97, places=3)

    @small
    def test_a_pixel_more_than_5_per_cent_off_is_NaN_and_only_that_colour(self):
        g = stripes.gains(pass_with({(300, 0): 1.10, (400, 1): 0.90}))
        self.assertEqual(set(zip(*np.nonzero(np.isnan(g)))), {(300, 0), (400, 1)})

    @small
    def test_the_sides_of_the_window_are_left_alone(self):
        g = stripes.gains(pass_with({(15, 0): 1.03, (690, 0): 1.03, (40, 0): 1.03}))
        self.assertEqual((float(g[15, 0]), float(g[690, 0])), (1.0, 1.0))     # within EDGE of the window's sides
        self.assertAlmostEqual(float(g[40, 0]), 1 / 1.03, places=3)

    @small
    def test_too_little_film_gives_ones(self):
        for data in (pass_with()[: 2 * SMALL["BLOCK"]],            # two blocks, three are needed
                     pass_with()[: SMALL["BLOCK"] - 1],             # not a whole block
                     pass_with()[:0]):                              # nothing
            with self.subTest(lines=len(data)):
                self.assertIsNone(stripes.streaks(data))
                g = stripes.gains(data)
                self.assertEqual((g.shape, g.dtype), ((PIXELS, 3), np.float32))
                self.assertTrue((g == 1.0).all())

    @small
    def test_a_pass_of_the_holder_only_gives_ones(self):
        data = np.full((LINES, PIXELS, 3), 600, dtype=np.uint16)   # the holder reads about 620, below the film threshold
        self.assertIsNone(stripes.streaks(data))
        self.assertTrue((stripes.gains(data) == 1.0).all())

    @small
    def test_blocks_with_a_bar_of_the_holder_are_left_out(self):
        data = pass_with({(300, 0): 1.03})
        data[8:16] = 600                                          # one block of six is holder: five of film are enough
        data = np.concatenate([data, pass_with({(300, 0): 1.03})[:8]])
        g = stripes.gains(data)
        self.assertAlmostEqual(float(g[300, 0]), 1 / 1.03, places=3)
        data[0:32] = 600                                          # now two blocks of film: too few
        self.assertTrue((stripes.gains(data) == 1.0).all())

    @small
    def test_a_streak_in_fewer_than_half_of_the_blocks_falls_out(self):
        data = pass_with()
        data[:16, 300, 0] = (data[:16, 300, 0] * 1.03).round().astype(np.uint16)   # two of five blocks
        g = stripes.gains(data)
        self.assertEqual(float(g[300, 0]), 1.0)

    @small
    def test_the_input_is_not_changed(self):
        data = pass_with({(300, 0): 1.03})
        before = data.copy()
        stripes.gains(data)
        self.assertTrue((data == before).all())


@unittest.skipIf(np is None, "numpy is not installed")
class Apply(unittest.TestCase):
    def picture(self, rows=6, lines=4):
        """Row r of the picture (a pixel of the sensor) is r in every colour, so a straight line between rows is the row number."""
        p = np.zeros((rows, lines, 3))
        p[:] = np.arange(rows, dtype=float)[:, None, None]
        return p

    def test_factors_are_multiplied_in(self):
        g = np.ones((6, 3), dtype=np.float32)
        g[2, 1] = 0.5
        out = stripes.apply(self.picture(), g)
        self.assertEqual(float(out[2, 0, 1]), 1.0)
        self.assertEqual(float(out[2, 0, 0]), 2.0)

    def test_in_place_and_returned(self):
        p = self.picture()
        self.assertIs(stripes.apply(p, np.full((6, 3), 2.0, dtype=np.float32)), p)
        self.assertEqual(float(p[3, 0, 0]), 6.0)

    def test_a_NaN_row_is_drawn_between_its_neighbours(self):
        g = np.ones((6, 3), dtype=np.float32)
        g[2:4, 0] = np.nan
        out = stripes.apply(self.picture(), g)
        np.testing.assert_allclose(out[2:4, 0, 0], [2.0, 3.0])        # a straight line between rows 1 and 4
        p = self.picture()
        p[1, :, 0], p[4, :, 0] = 10.0, 40.0
        np.testing.assert_allclose(stripes.apply(p, g)[2:4, 0, 0], [20.0, 30.0])
        np.testing.assert_allclose(out[2:4, 0, 1], [2.0, 3.0])         # the other colours as they were

    def test_NaN_at_the_ends_holds_the_nearest_good_row(self):
        g = np.ones((6, 3), dtype=np.float32)
        g[0, 0] = g[1, 0] = g[5, 0] = np.nan
        p = self.picture()
        p[2, :, 0], p[4, :, 0] = 7.0, 9.0
        out = stripes.apply(p, g)
        np.testing.assert_allclose(out[:2, 0, 0], 7.0)                 # before the first good row: its value
        self.assertEqual(float(out[5, 0, 0]), 9.0)                     # after the last: its value

    def test_two_good_rows_are_enough(self):
        g = np.full((6, 3), np.nan, dtype=np.float32)
        g[1, 0], g[4, 0] = 1.0, 1.0
        p = self.picture()
        out = stripes.apply(p, g)
        np.testing.assert_allclose(out[:, 0, 0], [1.0, 1.0, 2.0, 3.0, 4.0, 4.0])

    def test_fewer_than_two_good_rows_leave_the_picture_as_it_is(self):
        for good in (0, 1):
            with self.subTest(good=good):
                g = np.full((6, 3), np.nan, dtype=np.float32)
                g[:good, 0] = 0.5
                p = self.picture()
                out = stripes.apply(p, g)
                self.assertFalse(np.isnan(out).any())                  # a NaN of the factors never gets into the picture
                np.testing.assert_allclose(out[good:, :, 0], np.broadcast_to(np.arange(good, 6, dtype=float)[:, None], (6 - good, 4)))   # unchanged
                np.testing.assert_allclose(out[:good, :, 0], 0.0)      # row 0 (value 0) times 0.5

    def test_no_bad_rows_and_no_rows(self):
        p = self.picture()
        np.testing.assert_allclose(stripes.apply(p.copy(), np.ones((6, 3), dtype=np.float32)), p)
        empty = np.zeros((0, 4, 3))
        self.assertEqual(stripes.apply(empty, np.ones((0, 3), dtype=np.float32)).shape, (0, 4, 3))

    def test_a_float32_picture_stays_float32(self):
        g = np.ones((6, 3), dtype=np.float32)
        g[3, 2] = np.nan
        out = stripes.apply(self.picture().astype(np.float32), g)
        self.assertEqual(out.dtype, np.float32)
        self.assertEqual(float(out[3, 0, 2]), 3.0)


if __name__ == "__main__":
    unittest.main()
