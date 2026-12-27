"""optiscan/picture/wide.py on small synthetic arrays (16 pixels a line)."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from optiscan.picture import threads, wide
from optiscan.plustek.chip import shading

PIXELS, STILL = 16, 8
TARGETS = [40000.0, 30000.0, 20000.0]


def directory_with(sensor, dark, white, dark_white=None, dpi=3600, targets=TARGETS, exposure_dark="dark lines"):
    """A directory as optiscan/plustek/driver.py leaves it, the still blocks being
    constant over their lines."""
    d = tempfile.TemporaryDirectory()
    out = Path(d.name)
    dark_white = dark if dark_white is None else dark_white
    info = {"line_pixels": PIXELS, "dpi": dpi, "exposure": 1, "still_lines": STILL, "targets": targets,
            "dark": "dark lines, exposure 2", "dark_white": "dark lines", "white": "white lines"}
    (out / "sensor.json").write_text(json.dumps(info))
    for key, level in (("dark", dark), ("dark_white", dark_white), ("white", white)):
        block = np.broadcast_to(np.asarray(level, dtype="<u2"), (STILL, PIXELS, 3)).astype("<u2")
        (out / wide.file_name(info[key])).write_bytes(block.tobytes())
    (out / "sensor.raw").write_bytes(np.asarray(sensor, dtype="<u2").tobytes())
    return d, out


class Level(unittest.TestCase):
    def test_drops_the_outliers(self):
        block = np.full((16, 2, 3), 100.0)
        block[0], block[1] = 0, 0          # the two smallest
        block[2], block[3] = 60000, 60000  # the two largest
        self.assertTrue(np.all(wide.level(block) == 100.0))
        self.assertEqual(wide.level(block).shape, (2, 3))

    def test_keeps_the_middle(self):
        block = np.arange(16, dtype=np.float64).reshape(16, 1, 1)
        self.assertEqual(wide.level(block)[0, 0], np.mean(np.arange(2, 14)))


class Table(unittest.TestCase):
    def test_target_over_light(self):
        dark = np.full((2, 3), 100.0)
        white = dark + np.array([[20000.0, 20000.0, 20000.0]] * 2)
        gain = wide.table(dark, white, TARGETS)
        np.testing.assert_allclose(gain[0], [2.0, 1.5, 1.0])

    def test_limited_and_dark_pixels(self):
        dark = np.zeros((4, 3))
        white = np.array([[1.0] * 3, [0.0] * 3, [-5.0] * 3, [30000.0] * 3])
        gain = wide.table(dark, white, [50000.0] * 3)
        top = 0xFFFF / shading.UNITY_GAIN
        self.assertAlmostEqual(float(gain[0, 0]), top, places=3)  # 50000 / 1 over the limit
        self.assertAlmostEqual(float(gain[1, 0]), top, places=3)  # white == dark
        self.assertAlmostEqual(float(gain[2, 0]), top, places=3)  # white < dark
        self.assertAlmostEqual(float(gain[3, 0]), 50000 / 30000, places=4)
        self.assertEqual(gain.dtype, np.float32)

    def test_the_limit(self):
        self.assertAlmostEqual(wide.GAIN_MOST, 4.0, places=3)  # 0xFFFF / 0x4000


class Distance(unittest.TestCase):
    def test_row_distance(self):
        self.assertEqual((wide.row_distance(3600), wide.row_distance(7200)), (2, 4))


class Corrected(unittest.TestCase):
    def sensor(self, lines=10):
        s = np.zeros((lines, PIXELS, 3), dtype="<u2")
        for y in range(lines):
            s[y, 1::2] = 1000 + y        # odd pixels: own line
            s[y, 0::2] = 5000 + y        # even pixels
        return s

    def test_rows_come_from_their_lines(self):
        s = self.sensor()
        out = wide.corrected(s, 0, 10, np.zeros((PIXELS, 3), np.float32), np.ones((PIXELS, 3), np.float32), 2)
        for y in range(10):
            self.assertTrue(np.all(out[y, 1::2] == 1000 + y))
            self.assertTrue(np.all(out[y, 0::2] == 5000 + max(y - 2, 0)))
        some = wide.picked(s, np.array([7, 2, 9]), None, None, 2)  # any lines, and without levels: as the sensor gave them
        self.assertTrue((some == out[[7, 2, 9]]).all())
        back = wide.corrected(s, 0, 10, np.zeros((PIXELS, 3), np.float32), np.ones((PIXELS, 3), np.float32), -2)
        for y in range(10):  # a pass that ran backwards: the other row is the early one
            self.assertTrue(np.all(back[y, 1::2] == 1000 + y))
            self.assertTrue(np.all(back[y, 0::2] == 5000 + min(y + 2, len(s) - 1)))
        out = wide.corrected(s, 3, 6, np.zeros((PIXELS, 3), np.float32), np.ones((PIXELS, 3), np.float32), 4)
        self.assertTrue(np.all(out[0, 0::2] == 5000))       # y = 3, 3 - 4 < 0
        self.assertTrue(np.all(out[2, 0::2] == 5001))       # y = 5
        self.assertTrue(np.all(out[2, 1::2] == 1005))

    def test_a_known_scene_comes_out_flat(self):
        rng = np.random.default_rng(1)
        dark = rng.uniform(100, 400, (PIXELS, 3))
        gain = rng.uniform(1.0, 3.0, (PIXELS, 3))
        flat = np.array([20000.0, 15000.0, 10000.0])
        raw = np.rint(dark + flat / gain)
        s = np.broadcast_to(raw, (6, PIXELS, 3)).astype("<u2")
        out = wide.corrected(s, 0, 6, dark.astype(np.float32), gain.astype(np.float32), 2)
        np.testing.assert_allclose(out.astype(float), np.broadcast_to(flat, out.shape), atol=gain.max() + 1)

    def test_clips(self):
        s = np.zeros((2, PIXELS, 3), dtype="<u2")
        s[0], s[1] = 100, 65000
        dark = np.full((PIXELS, 3), 500, np.float32)
        out = wide.corrected(s, 0, 2, dark, np.full((PIXELS, 3), 4.0, np.float32), 0)
        self.assertEqual(out[0].max(), 0)
        self.assertEqual(out[1].min(), 65535)
        self.assertEqual(out.dtype, np.dtype("<u2"))


class Develop(unittest.TestCase):
    def scene(self, lines=11, dpi=3600):
        dark, white = np.full((PIXELS, 3), 200), np.full((PIXELS, 3), 20200)
        sensor = np.zeros((lines, PIXELS, 3), dtype="<u2")
        for y in range(lines):
            sensor[y, 1::2] = 200 + 100 * y
            sensor[y, 0::2] = 200 + 100 * y + 50
        return directory_with(sensor, dark, white, dpi=dpi)

    def test_files_and_lines(self):
        d, out = self.scene()
        with d:
            said = []
            path = wide.develop(out, said.append)
            self.assertEqual(path, out / "pass.raw")
            self.assertEqual(path.stat().st_size, 11 * PIXELS * 6)
            meta = json.loads((out / "pass.json").read_text())
            self.assertEqual(meta, {"line_pixels": PIXELS, "dpi": 3600, "lines": 11, "row_distance": 2})
            self.assertEqual(len(said), 1)
            self.assertIn("11 lines of 16 pixels", said[0])

    def test_the_arithmetic_and_the_rows(self):
        d, out = self.scene()
        with d:
            wide.develop(out, lambda s: None)
            got = wide.lines_of(np.fromfile(out / "pass.raw", dtype="<u2"), PIXELS)
            # dark is the third block (exposure 2), 200; white less dark_white 200 is 20000: gain = target / 20000
            gain = np.array(TARGETS) / 20000.0
            for y in range(11):
                odd = np.rint(100 * y * gain)
                even_y = max(y - 2, 0)
                even = np.rint((100 * even_y + 50) * gain)
                np.testing.assert_array_equal(got[y, 1], odd.astype("<u2"))
                np.testing.assert_array_equal(got[y, 0], even.astype("<u2"))

    def test_7200_has_distance_4(self):
        d, out = self.scene(dpi=7200)
        with d:
            wide.develop(out, lambda s: None)
            self.assertEqual(json.loads((out / "pass.json").read_text())["row_distance"], 4)
            got = wide.lines_of(np.fromfile(out / "pass.raw", dtype="<u2"), PIXELS)
            self.assertEqual(int(got[6, 0, 0]), int(round((100 * 2 + 50) * TARGETS[0] / 20000)))
            self.assertEqual(int(got[2, 0, 0]), int(round(50 * TARGETS[0] / 20000)))

    def test_chunk_borders_change_nothing(self):
        d, out = self.scene()
        with d:
            wide.develop(out, lambda s: None)
            one = (out / "pass.raw").read_bytes()
            for chunk in (1, 3, 4):
                with mock.patch.object(wide, "CHUNK", chunk):
                    wide.develop(out, lambda s: None)
                self.assertEqual((out / "pass.raw").read_bytes(), one, chunk)

    def test_threads_change_nothing(self):
        rng = np.random.default_rng(3)
        d, out = directory_with(rng.integers(0, 65536, (90, PIXELS, 3)), np.full((PIXELS, 3), 200), np.full((PIXELS, 3), 20200))
        with d, mock.patch.object(wide, "CHUNK", 4):
            made = []
            for workers in (1, 4):
                with mock.patch.object(threads, "WORKERS", workers):
                    wide.develop(out, lambda s: None, average=True, reverse=True)
                made.append((out / "pass.raw").read_bytes())
            self.assertEqual(made[0], made[1])

    def test_a_block_that_fails_leaves_no_pass(self):
        d, out = self.scene(lines=40)
        with d, mock.patch.object(wide, "CHUNK", 4):
            real = wide.corrected
            # a plain function, not a mock: a mock keeps what it was called with, the file mapped, and Windows would not remove it
            with mock.patch.object(wide, "corrected", lambda s, y0, *a: (_ for _ in ()).throw(MemoryError()) if y0 == 20 else real(s, y0, *a)):
                with self.assertRaises(MemoryError):
                    wide.develop(out, lambda s: None)
            self.assertEqual(list(out.glob("pass*")), [])

    def test_values_clip(self):
        dark, white = np.full((PIXELS, 3), 0), np.full((PIXELS, 3), 100)
        sensor = np.full((3, PIXELS, 3), 60000, dtype="<u2")
        sensor[1] = 0
        d, out = directory_with(sensor, dark, white)
        with d:
            wide.develop(out, lambda s: None)
            got = wide.lines_of(np.fromfile(out / "pass.raw", dtype="<u2"), PIXELS)
            self.assertEqual(int(got[0].min()), int(got[0].max()))
            self.assertEqual(int(got[0].max()), 65535)
            self.assertEqual(int(got[1, 1].max()), 0)


class Averaged(unittest.TestCase):
    def test_pairs_are_averaged_as_floats_before_the_clip(self):
        s = np.zeros((6, PIXELS, 3), dtype="<u2")
        for y in range(6):
            s[y, 1::2] = 1000 + 10 * y   # odd: own line
            s[y, 0::2] = 2000 + 10 * y   # even: from line y - 2
        zero, one = np.zeros((PIXELS, 3), np.float32), np.ones((PIXELS, 3), np.float32)
        out = wide.corrected(s, 0, 6, zero, one, 2, average=True)
        self.assertEqual(out.shape, (6, PIXELS // 2, 3))
        self.assertTrue(np.all(out[4] == (2020 + 1040) // 2))
        self.assertTrue(np.all(out[0] == (2000 + 1000) // 2))  # no line 2 earlier: line 0
        # a pair of -3 and 10 after the dark level: the float mean 3.5 rounds to 4 (clipped first it would be 5)
        t = np.zeros((1, PIXELS, 3), dtype="<u2")
        t[0, 0::2], t[0, 1::2] = 97, 110
        got = wide.corrected(t, 0, 1, np.full((PIXELS, 3), 100, np.float32), one, 0, average=True)
        self.assertTrue(np.all(got == 4))

    def test_develop_pass_json_and_values(self):
        d, out = Develop.scene(self)
        with d:
            said = []
            path = wide.develop(out, said.append, average=True)
            self.assertEqual(path.stat().st_size, 11 * PIXELS // 2 * 6)
            meta = json.loads((out / "pass.json").read_text())
            self.assertEqual(meta, {"line_pixels": PIXELS // 2, "dpi": 3600, "lines": 11, "row_distance": 2, "averaged": True})
            got = np.fromfile(path, dtype="<u2").reshape(11, PIXELS // 2, 3)
            # gain 2 (40000 over 20000 of light): even pixel of y - 2 has 100 (y - 2) + 50, odd 100 y
            self.assertTrue(np.all(got[5, :, 0] == 2 * (350 + 500) // 2))
            self.assertIn("lines of 8 pixels", said[0])

    def test_exposure_keys_by_number(self):
        by = {"1": {}, "2": {}, "2.8": {}}
        for e in (2, 2.0, "2"):
            self.assertEqual(wide.exposure_key(by, e), "2")
        self.assertEqual(wide.exposure_key(by, 2.8), "2.8")
        with self.assertRaises(KeyError):
            wide.exposure_key(by, 3)

    def test_develop_finds_a_float_exposure(self):
        d, out = DevelopByExposure.directory(self)
        with d:
            wide.develop(out, lambda s: None, sensor="frame-2-sensor.raw", out="frame-2.raw", exposure=2.0, average=True)
            self.assertEqual(json.loads((out / "frame-2.json").read_text())["line_pixels"], PIXELS // 2)


class DevelopByExposure(unittest.TestCase):
    """Two passes of a scan frame by frame: their own dark file and targets."""

    def directory(self):
        d = tempfile.TemporaryDirectory()
        out = Path(d.name)
        by = {"1": {"dark": "dark lines", "targets": [40000.0, 30000.0, 20000.0]},
              "2": {"dark": "dark lines, exposure 2", "targets": [20000.0, 15000.0, 10000.0]}}
        info = {"line_pixels": PIXELS, "dpi": 3600, "exposure": 1, "still_lines": STILL, "dark_white": "dark lines",
                "white": "white lines", "by_exposure": by, **by["1"]}
        (out / "sensor.json").write_text(json.dumps(info))
        for name, level in (("dark lines", 100), ("dark lines, exposure 2", 300), ("white lines", 20100)):
            block = np.full((STILL, PIXELS, 3), level, dtype="<u2")
            (out / wide.file_name(name)).write_bytes(block.tobytes())
        sensor = np.full((6, PIXELS, 3), 10300, dtype="<u2")
        (out / "frame-1-sensor.raw").write_bytes(sensor.tobytes())
        (out / "frame-2-sensor.raw").write_bytes(sensor.tobytes())
        return d, out

    def test_the_dark_file_and_the_targets_of_the_exposure(self):
        d, out = self.directory()
        with d:
            said = []
            path = wide.develop(out, said.append, sensor="frame-2-sensor.raw", out="frame-2.raw", exposure=2)
            self.assertEqual(path, out / "frame-2.raw")
            self.assertEqual(path.stat().st_size, 6 * PIXELS * 6)
            meta = json.loads((out / "frame-2.json").read_text())
            self.assertEqual(meta, {"line_pixels": PIXELS, "dpi": 3600, "lines": 6, "row_distance": 2})
            self.assertFalse((out / "pass.raw").exists() or (out / "pass.json").exists())
            self.assertIn("frame-2.raw", said[0])
            # dark 300, open light 20100 - 100 -> targets 20000, 15000, 10000: gain 1, the signal 10000 stays
            got = np.fromfile(path, dtype="<u2").reshape(6, PIXELS, 3)
            self.assertTrue(np.all(got[2:4, 4] == [10000, 7500, 5000]), got[2, 4])

    def test_another_exposure_takes_the_other_dark_file(self):
        d, out = self.directory()
        with d:
            wide.develop(out, lambda s: None, sensor="frame-1-sensor.raw", out="frame-1.raw", exposure=1)
            got = np.fromfile(out / "frame-1.raw", dtype="<u2").reshape(6, PIXELS, 3)
            # dark 100: signal 10200 against 20000 of light, targets 40000, 30000, 20000
            self.assertTrue(np.all(got[2:4, 4] == [20400, 15300, 10200]), got[2, 4])
            self.assertTrue((out / "frame-1.json").exists())


if __name__ == "__main__":
    unittest.main()
