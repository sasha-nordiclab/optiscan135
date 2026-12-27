"""Bad pixels of the line sensor (optiscan/picture/defects.py): found, repaired, stored."""
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from optiscan.picture import defects

W = 5184


def make(seed=1, hot=(), weak=(), noisy=()):
    """A dark and a white block (128 lines each), the first 32 columns unlit, a slope across the lit part."""
    rng = np.random.default_rng(seed)
    dark = rng.normal(600, 40, (128, W, 3))
    base = np.linspace(40000, 48000, W)[:, None] * np.ones(3)
    white = base[None] + rng.normal(0, 420, (128, W, 3))
    white[:, :32] = 20 + rng.normal(0, 3, (128, 32, 3))
    for x, c, add in hot:
        dark[:, x, c] += add
    for x, c, k in weak:
        white[:, x, c] *= k
    for x, c, k in noisy:
        white[:, x, c] = base[x, c] + rng.normal(0, 420 * k, 128)
    return dark.clip(0, 65535).astype("<u2"), white.clip(0, 65535).astype("<u2")


class Measure(unittest.TestCase):
    def test_a_clean_sensor_has_no_bad_columns(self):
        r = defects.measure(*make())
        self.assertEqual(r["columns"], [])
        self.assertEqual(r["lit"], [32, W - 1])
        self.assertAlmostEqual(r["summary"]["red"]["dark_noise"], 40, delta=1.5)
        self.assertAlmostEqual(r["summary"]["green"]["white_noise"], 420, delta=15)
        self.assertGreater(r["summary"]["blue"]["snr"], 90)

    def test_each_kind_is_found_with_its_reason(self):
        dark, white = make(hot=[(1000, 1, 150)], weak=[(2500, 0, 0.5), (4000, 2, 0.1)], noisy=[(3000, 2, 6.0)])
        got = {(c["x"], c["channel"]): c["reasons"] for c in defects.measure(dark, white)["columns"]}
        self.assertEqual(got[(1000, "green")], ["hot"])
        self.assertEqual(got[(2500, "red")], ["weak"])
        self.assertIn("weak", got[(4000, "blue")])
        self.assertEqual(got[(3000, "blue")], ["noisy"])
        self.assertEqual(len(got), 4)

    def test_the_unlit_edge_is_not_judged(self):
        r = defects.measure(*make())
        self.assertTrue(all(c["x"] >= 32 for c in r["columns"]))

    def test_arrays_and_bytes_are_both_taken(self):
        dark, white = make()
        a = defects.measure(dark, white)["summary"]
        b = defects.measure(dark.tobytes(), white.tobytes())["summary"]
        self.assertEqual(a, b)

    def test_a_wrong_width_is_refused(self):
        with self.assertRaises(ValueError):
            defects.measure(np.zeros((4, 100, 3), "<u2"), np.zeros((4, 100, 3), "<u2"))


class Repair(unittest.TestCase):
    def test_nothing_to_repair_returns_the_input(self):
        a = np.zeros((3, 10, 3), "<u2")
        self.assertIs(defects.repair(a, [[], [], []]), a)

    def test_a_column_and_a_run_are_drawn_between_the_good_ones(self):
        a = np.tile(np.arange(10, dtype="<u2") * 10, (4, 1))[:, :, None].repeat(3, axis=2)
        a[:, 3, 0] = 9999
        a[:, 6:8, 1] = 0
        out = defects.repair(a, [[3], [6, 7], []])
        self.assertTrue((out[:, 3, 0] == 30).all())
        self.assertEqual(list(out[0, 5:9, 1]), [50, 60, 70, 80])  # the colour's own neighbours: 50 and 80
        self.assertEqual(out[0, 6, 1], 60)
        self.assertEqual(out[0, 7, 1], 70)
        self.assertTrue((out[:, :, 2] == a[:, :, 2]).all())
        self.assertEqual(a[0, 3, 0], 9999)  # the input is left alone

    def test_an_end_column_is_held(self):
        a = np.arange(5, dtype="<u2")[None, :, None].repeat(3, axis=2) * 100
        a[:, 0, 0] = 5000
        self.assertEqual(defects.repair(a, [[0], [], []])[0, 0, 0], 100)

    def test_gains_for_marks_nan(self):
        g = defects.gains_for([[2], [], [4]], 8)
        self.assertTrue(np.isnan(g[2, 0]) and np.isnan(g[4, 2]))
        self.assertEqual(int(np.isnan(g).sum()), 2)


class Store(unittest.TestCase):
    def test_save_and_load(self):
        r = defects.measure(*make(hot=[(1000, 0, 200)]))
        with tempfile.TemporaryDirectory() as t:
            path = Path(t) / "sub" / "scanner-calibration.json"
            doc = defects.save(path, r, {"model": "OpticFilm 135", "usb": "07b3:1422"}, "20261208-000000")
            got = defects.load(path)
            self.assertEqual(got, json.loads(json.dumps(doc)))
            self.assertEqual(got["source"], "20261208-000000")
            self.assertEqual(defects.by_channel(got["columns"]), [[1000], [], []])
            self.assertIn("date", got)
            self.assertNotIn("per_column", got)
            self.assertIsNone(defects.load(Path(t) / "none.json"))
            (Path(t) / "bad.json").write_text("{")
            self.assertIsNone(defects.load(Path(t) / "bad.json"))


if __name__ == "__main__":
    unittest.main()
