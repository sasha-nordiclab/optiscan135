"""Raw crops: Station.raw_lines over simulated jobs (a plain scan, a frames job) and the endpoint's arithmetic
(Scan.raw_crop against the raw table picture, crop_window's clamping and size limit). No scanner, no USB."""

import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import scanner  # noqa: E402
import server  # noqa: E402
server.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
server.BACKGROUND = False  # and without work done ahead in a thread
from optiscan import frames, session  # noqa: E402

import test_scanner  # noqa: E402  (the module, not its test classes: they would be collected here a second time)
from test_scanner import Base, LINES, OPTS, wait  # noqa: E402

W = frames.WIDTH


def during(station, poll, seconds=15.0) -> list:
    """What poll() returns on every look while a job runs, until it ends."""
    out, end = [], time.time() + seconds
    while station.snapshot()["busy"] and time.time() < end:
        out.append(poll())
        time.sleep(0.01)
    return out


class RawLinesOfAPlainScan(Base):
    def run_scan(self, seconds=1.0):
        station = self.simulated(seconds=seconds)
        station.one_way = False  # a plain pass, its lines served as they come (not the preview that stays at the far end)
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        return station

    def test_lines_served_while_the_pass_comes_equal_the_stored_ones(self):
        station = self.run_scan()
        self.assertEqual(station.raw_lines(0, 10), (None, 0))  # nothing yet
        station.scan(OPTS)
        looks = during(station, lambda: station.raw_lines(0, LINES))
        seen = [(len(rows), have) for rows, have in looks if rows is not None]
        self.assertTrue(any(0 < have < LINES for _, have in seen), seen)  # looked while it was coming
        for rows, have in looks:
            if rows is None:
                continue
            self.assertEqual(len(rows), have)  # never beyond what had arrived
            self.assertTrue((rows == self.data[:have]).all())
        wait(station)
        rows, have = station.raw_lines(0, LINES)  # after the pass: still served
        self.assertEqual(have, LINES)
        self.assertTrue((rows == self.data).all())

    def test_a_step_and_a_start(self):
        station = self.run_scan(0.2)
        station.scan(OPTS); wait(station)
        rows, have = station.raw_lines(7, 100, 4)
        self.assertTrue((rows == self.data[7:107:4]).all())
        self.assertEqual(len(station.raw_lines(LINES + 5, 10)[0]), 0)  # past the lines that hold data: empty
        self.assertEqual(station.raw_lines(0, 10)[1], LINES)

    def test_the_pass_says_what_it_is(self):
        station = self.run_scan(0.2)
        station.scan({**OPTS, "mirror": True})
        while not station.snapshot()["pass"]:
            time.sleep(0.01)
        p = station.snapshot()["pass"]
        self.assertEqual((p["dpi"], p["line_pixels"], p["raw"]), (300, W, True))
        wait(station)
        self.assertEqual(station.raw_pass(), {"dpi": 300, "whole": session.pass_lines(300), "width": W, "mirror": True})

    def test_a_calibration_is_not_served(self):
        station = self.run_scan(0.2)
        station.scan(OPTS); wait(station)
        station.calibrate(); wait(station)
        self.assertEqual(station.raw_lines(0, 10), (None, 0))
        self.assertIsNone(station.raw_pass())


class RawLinesOfAFramesJob(test_scanner.FrameByFrame):
    def station(self, seconds=0.5):  # the inherited tests need no time to look in; those that look while it runs ask for 1 s
        station = self.simulated(seconds=seconds)
        station.plan = lambda folder: {"name": "preview", "frames": self.FRAMES}
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        return station

    def stored(self, first, count):
        """The lines the job should hold at first .. first + count: frames 1 and 3 where they lie, zeros between."""
        out = np.zeros((count, W, 3), dtype="<u2")
        for f in (self.FRAMES[0], self.FRAMES[2]):
            for i in range(count):
                if f["first_line"] <= first + i < f["first_line"] + f["lines"]:
                    out[i] = self.data[first + i]
        return out

    def test_frames_at_their_lines_and_zeros_between_while_it_runs(self):
        station = self.station(1.0)
        station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False})
        looks = during(station, lambda: station.raw_lines(0, 400))
        partial = 0
        for rows, have in looks:
            if rows is None:
                continue
            self.assertLessEqual(len(rows), have)
            self.assertTrue((rows == self.stored(0, len(rows))).all())
            self.assertTrue((rows[have:] == 0).all())
            partial += 0 < have < 340
        self.assertEqual(partial, 0)  # sensor speed 1 gives no picture while it runs: the lines are served once the rows are joined
        s = wait(station)
        rows, have = station.raw_lines(0, 400)  # joined into pass.raw: the same lines
        self.assertEqual(have, session.pass_lines(3600))
        self.assertTrue((rows == self.stored(0, 400)).all())
        rows, _ = station.raw_lines(95, 20, 3)
        self.assertTrue((rows == self.stored(95, 20)[::3]).all())
        self.assertTrue((rows[:2] == 0).all() and (rows[2:] == self.data[101:115:3]).all())

    def test_a_later_pass_of_a_frame_is_not_served(self):
        station = self.station(1.0)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 0}], "mirror": False})
        looks = during(station, lambda: station.raw_lines(0, 400))
        for rows, have in looks:
            if rows is not None:
                self.assertTrue((rows == self.stored(0, len(rows))).all())
                self.assertLessEqual(have, self.FRAMES[0]["first_line"] + self.FRAMES[0]["lines"])  # the first pass only
        wait(station, 60)


class Window(unittest.TestCase):
    def test_clamped_to_the_pass(self):
        self.assertEqual(server.crop_window(-10, -5, 50, 40, 1, 100, 200), (0, 0, 40, 35))
        self.assertEqual(server.crop_window(90, 190, 50, 40, 1, 100, 200), (90, 190, 10, 10))
        self.assertIsNone(server.crop_window(100, 0, 10, 10, 1, 100, 200))
        self.assertIsNone(server.crop_window(0, 200, 10, 10, 1, 100, 200))
        self.assertIsNone(server.crop_window(0, 0, 10, 10, 1, 0, 200))

    def test_the_size_limit_and_the_steps(self):
        self.assertEqual(server.crop_window(0, 0, 2048, 2048, 1, 5000, 5184), (0, 0, 2048, 2048))
        with self.assertRaises(ValueError):
            server.crop_window(0, 0, 2049, 100, 1, 5000, 5184)
        with self.assertRaises(ValueError):
            server.crop_window(0, 0, 100, 2049, 1, 5000, 5184)
        self.assertEqual(server.crop_window(0, 0, 4096, 4096, 2, 5000, 5184), (0, 0, 4096, 4096))
        for bad in (0, 3, 16):
            with self.assertRaises(ValueError):
                server.crop_window(0, 0, 10, 10, bad, 5000, 5184)


class ScanCrop(unittest.TestCase):
    LINES = 300

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        line, col = np.arange(self.LINES)[:, None, None], np.arange(W)[None, :, None]  # smooth: a JPEG keeps it, a shift or a flip shows
        self.data = (3000 + 90 * line + 7 * col * np.array([1, 0.8, 0.6])[None, None, :]).astype("<u2")
        (self.dir / "pass.raw").write_bytes(self.data.tobytes())

    def scan(self, mirror):
        s = server.Scan(self.dir, mirror)
        s.dpi, s.gains, s.ready = 300, np.linspace(0.9, 1.1, W)[:, None].repeat(3, 1).astype(np.float32), True
        s.gains[17, 1] = np.nan
        return s

    def picture(self, s, rows, cols):
        """What the table picture's arithmetic gives for these lines and displayed columns of the full-resolution pass."""
        lag, gains = frames.shift(300), np.where(np.isnan(s.gains), 1.0, s.gains)
        sensor = W - 1 - cols if s.mirror else cols
        block = np.stack([self.data[rows + lag[c]][:, sensor, c] for c in range(3)], axis=-1).astype(np.float32) * gains[sensor]
        return block

    def test_a_crop_is_the_table_arithmetic_at_full_resolution(self):
        from PIL import Image
        import io
        for mirror in (False, True):
            s = self.scan(mirror)
            top = s.raw_top_value()
            body, got = s.raw_crop(20, 100, 60, 90, 4)
            self.assertEqual(got, {"line": 20, "pixel": 100, "lines": 60, "pixels": 90})
            image = np.asarray(Image.open(io.BytesIO(body)))
            self.assertEqual(image.shape, (15, 23, 3))
            want = self.picture(s, np.arange(20, 80, 4), np.arange(100, 190, 4))
            want = np.rint(np.clip(want / top, 0, 1) ** (1 / 2.2) * 255)
            self.assertLess(np.abs(image.astype(float) - want).mean(), 3)  # a JPEG: close, not equal

    def test_the_white_is_the_one_of_the_table_picture_and_is_kept(self):
        s = self.scan(True)
        self.assertIsNone(s.raw_top)
        picture = s.with_pass(lambda samples, data: s._table_picture(data))
        self.assertEqual(s.raw_top_value(), server.Scan._raw_top_of(picture))
        self.assertTrue(s._top_path().exists())
        again = self.scan(True)  # a later run: from the cache, no pass read
        with mock.patch.object(server.Scan, "with_pass", side_effect=AssertionError("read the pass")):
            self.assertEqual(again.raw_top_value(), s.raw_top)

    def test_clamped_and_empty(self):
        s = self.scan(False)
        lag = max(frames.shift(300))
        body, got = s.raw_crop(-5, W - 10, 10 ** 6, 40, 4)
        self.assertEqual(got, {"line": 0, "pixel": W - 10, "lines": self.LINES - lag, "pixels": 10})
        self.assertEqual(s.raw_crop(self.LINES - lag, 0, 10, 10)[0], None)
        with self.assertRaises(ValueError):
            s.raw_crop(0, 0, 200, 2100)


if __name__ == "__main__":
    unittest.main()
