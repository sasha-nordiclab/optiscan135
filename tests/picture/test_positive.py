"""The last steps of tools/passes/positive.py: filter pack, black and white of a
frame, saturation."""

import unittest

try:
    import numpy as np
except ImportError:  # numpy comes with the extra "editor"
    np = None
else:
    from optiscan.picture import negative as positive


def decoded(v):
    return np.where(v <= 0.04045, v / 12.92, ((v + 0.055) / 1.055) ** 2.4)


@unittest.skipIf(np is None, "numpy is not installed")
class Finish(unittest.TestCase):
    def test_no_filters_change_nothing_and_brightness_is_kept(self):
        self.assertTrue(np.allclose(positive.filters((0, 0, 0)), 1.0))
        for pack in ((10, 0, 0), (0, 10, 0), (0, 0, 10), (5, -20, 30)):
            self.assertAlmostEqual(float(positive.filters(pack) @ positive.LUMA), 1.0, places=5)

    def test_more_of_a_filter_takes_its_colour_out(self):
        r, g, b = positive.filters((0, 10, 0))      # magenta: greener
        self.assertTrue(g > r and g > b and abs(g / r - 10 ** 0.1) < 1e-4)
        r, g, b = positive.filters((0, 0, 10))      # yellow: bluer
        self.assertTrue(b > r and b > g)
        r, g, b = positive.filters((10, 0, 0))      # cyan: redder
        self.assertTrue(r > g and r > b)

    def test_black_and_white_of_the_frame_go_to_the_ends(self):
        x = np.full((4, 4, 3), 0.2, dtype=np.float32)
        x[0, 0] = 0.6
        out = positive.finish(x, 0.2, 0.6)
        self.assertEqual(out[1, 1].tolist(), [0.0, 0.0, 0.0])
        self.assertTrue(np.allclose(out[0, 0], 1.0))
        ramp = np.linspace(0, 1, 500 * 500 * 3, dtype=np.float32).reshape(500, 500, 3)
        black, white = positive.ends(ramp)
        self.assertTrue(0.0 < black < 0.2 and 0.8 < white < 1.0)

    def test_saturation_moves_a_colour_from_grey_and_leaves_grey(self):
        x = np.array([[[0.5, 0.3, 0.2], [0.4, 0.4, 0.4]]], dtype=np.float32)
        plain, more, none = (decoded(positive.finish(x, saturation=s)) for s in (1.0, 1.5, 0.0))
        self.assertTrue(np.allclose(plain, x, atol=1e-5))
        self.assertTrue(np.allclose(more[0, 1], x[0, 1], atol=1e-5))
        self.assertTrue(more[0, 0].max() - more[0, 0].min() > plain[0, 0].max() - plain[0, 0].min())
        self.assertTrue(np.allclose(none[0, 0], float(x[0, 0] @ positive.LUMA), atol=1e-5))
        self.assertAlmostEqual(float(more[0, 0] @ positive.LUMA), float(x[0, 0] @ positive.LUMA), places=5)

    def test_contrast_curve_keeps_the_ends_and_the_middle(self):
        v = np.array([0.0, 0.2, 0.4, 0.7, 1.0])
        got = positive.curve(v, 2.0, 0.4)
        self.assertTrue(np.allclose(got[[0, 2, 4]], [0.0, 0.4, 1.0]))
        self.assertTrue(got[1] < 0.2 and got[3] > 0.7)
        self.assertTrue(np.allclose(positive.curve(v, 1.0, 0.4), v))


if __name__ == "__main__":
    unittest.main()
