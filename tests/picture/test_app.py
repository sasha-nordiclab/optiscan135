"""The picture maths and the ring of the editor (optiscan/picture/chain.py) on made-up data."""

import unittest

try:
    import numpy as np
except ImportError:  # numpy comes with the extra "editor"
    np = None
else:
    from optiscan.picture import chain, negative as positive


@unittest.skipIf(np is None, "numpy is not installed")
class Pack(unittest.TestCase):
    def test_smallest_filter_is_taken_off(self):
        self.assertEqual(chain.normalize_cmy([10, 5, 15]), [5, 0, 10])
        self.assertEqual(chain.normalize_cmy([-10, 0, 5]), [0, 10, 15])
        self.assertEqual(chain.normalize_cmy([3, 3, 3]), [0, 0, 0])

    def test_clean_puts_everything_in_range(self):
        s = chain.clean({"cmy": [20, 20, 30], "brightness": 99, "contrast": 0.2, "saturation": 5, "rotation": 450, "patch": [2, -1, 9]})
        self.assertEqual(s["cmy"], [0, 0, 10])
        self.assertEqual((s["brightness"], s["contrast"], s["saturation"], s["rotation"]), (60, 0.5, 2.0, 90))  # the slider stops at 1; below is what a positive film takes (chain.slide)
        self.assertEqual(s["patch"], [1.0, 0.0, 1.5])
        self.assertEqual(chain.clean(None), chain.clean({}))


@unittest.skipIf(np is None, "numpy is not installed")
class Ring(unittest.TestCase):
    def test_colour_sectors(self):
        table = chain.COLOUR_SECTORS
        self.assertEqual([a for a, *_ in table], [0, 60, 120, 180, 240, 300])
        s = chain.clean({"cmy": [0, 5, 15]})
        got = {name: chain.sector_settings(s, "colour", k, 10)["cmy"] for k, (_, name, *_) in enumerate(table)}
        self.assertEqual(got["redder"], [5, 0, 10])  # [10, 5, 15], the smallest off
        self.assertEqual(got["more cyan"], [0, 15, 25])  # [-10, 5, 15]
        self.assertEqual(got["yellower"], [0, 5, 5])
        self.assertEqual(got["greener"], [0, 15, 15])
        self.assertEqual(got["bluer"], [0, 5, 25])
        self.assertEqual(got["more magenta"], [5, 0, 20])  # [0, -5, 15]

    def test_tone_sectors(self):
        s = chain.clean({})
        up = chain.sector_settings(s, "tone", 1, 10)
        self.assertEqual((up["brightness"], up["contrast"]), (10, 1.8))
        self.assertEqual(chain.sector_settings(s, "tone", 3, 10)["brightness"], -10)
        self.assertAlmostEqual(chain.sector_settings(s, "tone", 0, 10)["contrast"], 2.0)
        self.assertAlmostEqual(chain.sector_settings(s, "tone", 2, 5)["contrast"], 1.7)
        self.assertEqual([(a, name) for a, name, *_ in chain.TONE_SECTORS], [(0, "more contrast"), (90, "lighter"), (180, "less contrast"), (270, "darker")])
        self.assertTrue(all((brightness == 0) != (contrast == 0) for *_, brightness, contrast in chain.TONE_SECTORS))  # one thing each

    def test_the_steps_begin_with_the_largest(self):
        self.assertEqual(chain.STEPS, (20.0, 10.0, 5.0, 2.5))

    def test_contrast_stays_in_range(self):
        s = chain.clean({"contrast": 2.95})
        self.assertEqual(chain.sector_settings(s, "tone", 0, 20)["contrast"], 3.0)

    def test_label(self):
        self.assertEqual(chain.sector_label(chain.clean({}), "colour", 0, 5), "redder · C 5")


@unittest.skipIf(np is None, "numpy is not installed")
class Chain(unittest.TestCase):
    def test_default_settings_equal_positive(self):
        rng = np.random.default_rng(3)
        yy, xx = np.mgrid[0:120, 0:160]
        base = 8000 + 40000 * (0.5 + 0.5 * np.sin(xx / 17.0 + yy / 29.0))
        picture = (base[..., None] * np.array([1.0, 0.8, 0.6]) * rng.uniform(0.9, 1.1, (120, 160, 3))).astype(np.float32)
        low, high = positive.levels([picture])
        balance, exposure = positive.look([picture], low, high, 2.5, 0.18, True, None, True)
        d = positive.bend(positive.density(picture, low, high), balance)
        x = positive.linear(picture, low, high, 2.5, balance, exposure, 0.2)
        black, white = positive.ends(x)
        pivot = positive.middle(positive.finish(x, black, white, positive.SATURATION, 1.0))
        want = positive.finish(x, black, white, positive.SATURATION, positive.CONTRAST, pivot)
        got = chain.render(d, chain.clean(None), exposure, black, white, pivot)
        self.assertLess(float(np.abs(got - want).max()), 1e-4)

    def test_pack_takes_colour_out(self):
        d = np.full((2, 2, 3), 0.5, dtype=np.float32)
        plain = chain.render(d, chain.clean(None), 10.0, 0.0, 1.0, 0.4)
        cyan = chain.render(d, chain.clean({"cmy": [20, 0, 0]}), 10.0, 0.0, 1.0, 0.4)
        self.assertGreater(cyan[0, 0, 0], plain[0, 0, 0])  # more cyan filter -> redder, as in printing


@unittest.skipIf(np is None, "numpy is not installed")
class RangesAndCurves(unittest.TestCase):
    def test_new_keys_default_and_old_settings_load(self):
        s = chain.clean({"cmy": [0, 5, 0], "rotation": 90})  # as an old edit.json
        self.assertEqual(s["ranges"], chain.clean(None)["ranges"])
        self.assertEqual(s["ranges"]["mids"], {"cmy": [0.0, 0.0, 0.0], "brightness": 0.0})
        self.assertEqual(s["curves"], {c: [[0.0, 0.0], [1.0, 1.0]] for c in ("master", "red", "green", "blue")})
        self.assertEqual(chain.clean(s), s)
        self.assertEqual(chain.clean({"ranges": "x", "curves": 3}), chain.clean(None))

    def test_ranges_are_clamped_and_not_normalised(self):
        s = chain.clean({"ranges": {"shadows": {"cmy": [-80, 10, 70], "brightness": 99}, "highs": {"cmy": [5, 5, 5]}}})
        self.assertEqual(s["ranges"]["shadows"], {"cmy": [-60.0, 10.0, 60.0], "brightness": 60.0})
        self.assertEqual(s["ranges"]["highs"]["cmy"], [5.0, 5.0, 5.0])

    def test_curve_points_are_cleaned(self):
        c = chain.clean_curve([[0.9, 0.8], [0.3, 2], [0.305, 0.1], [0.1, 0.4], [1, 0.5]])
        xs = [p[0] for p in c]
        self.assertEqual((xs[0], xs[-1]), (0.0, 1.0))
        self.assertTrue(all(b - a >= 0.01 for a, b in zip(xs, xs[1:])))
        self.assertEqual(xs, sorted(xs))
        self.assertEqual(chain.clean_curve([[0.5, 0.5]]), [[0.0, 0.0], [1.0, 1.0]])
        self.assertEqual(chain.clean_curve([[0.2, 0.3], [0.8, 0.9]]), [[0.0, 0.3], [1.0, 0.9]])  # ends forced to x = 0 and 1, y kept
        many = [[i / 20, (i / 20) ** 2] for i in range(21)]
        self.assertEqual(len(chain.clean_curve(many)), 12)

    def test_curve_table(self):
        ident = chain.curve_table([[0, 0], [1, 1]])
        self.assertLess(float(np.abs(ident - np.arange(256) / 255.0).max()), 1e-6)
        t = chain.curve_table([[0, 0], [0.2, 0.5], [0.6, 0.55], [1, 1]])
        self.assertTrue(np.all(np.diff(t) >= -1e-12))  # monotone points, monotone table
        self.assertAlmostEqual(t[51], 0.5, places=2)
        # a known case: three points on a parabola, the PCHIP slopes at 0.5 are the harmonic mean
        t = chain.curve_table([[0, 0], [0.5, 0.7], [1, 1]])
        self.assertAlmostEqual(float(t[0]), 0.0)
        self.assertAlmostEqual(float(t[255]), 1.0)
        self.assertAlmostEqual(float(t[128]), 0.7016464, places=6)
        self.assertTrue(np.all(np.diff(t) >= 0))

    def test_sector_with_a_range(self):
        s = chain.clean({"cmy": [0, 5, 5]})
        r = chain.sector_settings(s, "colour", 0, 10, "shadows")
        self.assertEqual(r["cmy"], s["cmy"])
        self.assertEqual(r["ranges"]["shadows"]["cmy"], [10.0, 0.0, 0.0])
        self.assertEqual(r["ranges"]["mids"], s["ranges"]["mids"])
        t = chain.sector_settings(s, "tone", 1, 10, "highs")  # lighter
        self.assertEqual((t["brightness"], t["ranges"]["highs"]["brightness"], t["contrast"]), (0.0, 10.0, 1.8))
        self.assertAlmostEqual(chain.sector_settings(s, "tone", 0, 10, "highs")["contrast"], 1.8 + 0.2)  # of the whole picture
        self.assertEqual(chain.sector_settings(s, "colour", 0, 10, "all"), chain.sector_settings(s, "colour", 0, 10))

    def test_a_range_moves_its_tonal_region(self):
        d = np.zeros((3, 1, 3), dtype=np.float32)
        d[:, 0, :] = np.array([0.3, 0.6, 0.9], dtype=np.float32)[:, None]
        plain = chain.render(d, chain.clean(None), 10.0, 0.0, 1.0, 0.4)
        grey = np.clip(plain, 0, 1)
        pushed = chain.render(d, chain.clean({"ranges": {"shadows": {"cmy": [0, 0, 0], "brightness": 40}}}), 10.0, 0.0, 1.0, 0.4)
        moved = np.abs(pushed - plain).max(axis=-1)[:, 0]
        lum = (plain @ chain.LUMA)[:, 0]
        order = np.argsort(lum)  # darkest first
        self.assertGreater(moved[order[0]], moved[order[1]])
        self.assertGreater(moved[order[1]], moved[order[2]] - 1e-9)
        self.assertLess(moved[order[2]], 1e-6 + 0.0)
        weights = chain.range_weights(np.linspace(0, 1, 11).astype(np.float32))
        self.assertLess(float(np.abs(sum(weights) - 1).max()), 1e-6)
        self.assertGreater(float(np.asarray(weights).min()), -1e-6)
        red = chain.range_delta({"cmy": [10, 0, 0], "brightness": 0})  # luminance stays
        self.assertAlmostEqual(float(red @ chain.LUMA), 0.0, places=6)

    def test_a_curve_is_applied(self):
        d = np.full((1, 1, 3), 0.5, dtype=np.float32)
        plain = chain.render(d, chain.clean(None), 10.0, 0.0, 1.0, 0.4)
        s = chain.clean({"curves": {"master": [[0, 0], [0.5, 0.7], [1, 1]]}})
        lifted = chain.render(d, s, 10.0, 0.0, 1.0, 0.4)
        table = chain.curve_table(s["curves"]["master"])
        self.assertTrue(np.all(lifted > plain))
        for c in range(3):
            self.assertAlmostEqual(float(lifted[0, 0, c]), float(np.interp(plain[0, 0, c] * 255, np.arange(256), table)), places=5)
        blue = chain.render(d, chain.clean({"curves": {"blue": [[0, 0], [0.5, 0.5], [1, 0.5]]}}), 10.0, 0.0, 1.0, 0.4)
        self.assertLess(blue[0, 0, 2], plain[0, 0, 2] + 1e-6)
        self.assertEqual(float(blue[0, 0, 0]), float(plain[0, 0, 0]))


if __name__ == "__main__":
    unittest.main()
