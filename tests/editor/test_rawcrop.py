"""Raw crops: Station.raw_lines over simulated jobs (a plain scan, a frames job) and the endpoint's arithmetic
(Scan.raw_crop against the raw table picture, crop_window's clamping and size limit). No scanner, no USB."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.scanning import livepicture
from app.scans import openscan
from optiscan.film import frames
from optiscan.picture import wide
from optiscan.plustek.chip import session
from tests.editor import test_scanner  # the module, not its test classes: they would be collected here a second time
from tests.editor.test_scanner import LINES, OPTS, Base, wait

openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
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


class RawLinesOfAFramesJob(test_scanner.Frames):
    def station(self, seconds=0.5):  # the tests that look while it runs ask for 1 s or 2
        station = self.simulated(seconds=seconds)
        station.plan = lambda folder: {"name": "preview", "frames": self.FRAMES}
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        return station

    def before_the_join(self, station, poll) -> list:
        """What poll() returns on every look before the passes are joined. From then to the end of the job raw_window has its
        lines from pass.raw, and those are not the simulated sensor's: there is hardly time for a look, but a slow machine
        had one (GitHub, 2026-12-27). raw_lines tells the two apart: it has no line of such a pass until it is joined."""
        looks = during(station, lambda: (poll(), station.raw_lines(0, 0)[1]))
        return [look for look, joined in looks if not joined]

    def stored(self, first, count):
        """The lines the job should hold at first .. first + count: frames 1 and 3 where they lie, zeros between."""
        out = np.zeros((count, W, 3), dtype="<u2")
        # a pass of the one plan (framescan.from_where) covers a few lines more than its frame: 10 after the first, 8 before the last
        for a, b in ((100, 160), (292, 340)):
            for i in range(count):
                if a <= first + i < b:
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

    def joined(self, lines, lowest):
        """Lines `lines` of the pass as raw_window makes them from the sensor file of a pass whose lowest line read so far
        is `lowest`: the simulated sensor has every stored pixel twice, the pixel of one row from two lines earlier, so
        the average of the pair is the mean of the stored line and the one two before it (no still lines: no levels)."""
        early = np.maximum(np.asarray(lines) - 2, lowest)
        return np.rint((self.data[lines].astype(np.float32) + self.data[early]) / 2).astype("<u2")

    def test_the_window_of_a_pass_at_sensor_speed_1_has_its_lines_while_it_runs(self):
        station = self.station(2.0)
        station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False})
        looks = self.before_the_join(station, lambda: (station.raw_window(90, 80), station.raw_window(200, 60), station.snapshot()["busy"]))
        partial = 0
        for (rows, first, more, have), (between, *_), busy in looks:
            self.assertIsNone(between)  # the frame left out: nothing to show there
            if rows is None or not busy or have != session.pass_lines(3600):
                continue  # nothing read yet
            lines = np.arange(first, first + len(rows))
            inside = (lines >= 100) & (lines < 160)
            self.assertTrue(inside.any())
            self.assertTrue((rows[inside] == self.joined(lines[inside], 100)).all())
            self.assertTrue((rows[~inside] == 0).all())
            self.assertEqual(more, first + len(rows) < 160)  # lines of the frame still to come
            self.assertEqual(first, 90)
            partial += more
        self.assertGreater(partial, 0)
        wait(station)
        rows, first, more, have = station.raw_window(90, 80)  # joined: as raw_lines
        self.assertFalse(more)
        self.assertTrue((rows == self.stored(90, 80)).all())
        rows, first, more, _ = station.raw_window(95, 20, 3)
        self.assertEqual(first, 95)
        self.assertTrue((rows == self.stored(95, 20)[::3]).all())

    def test_the_window_of_a_backward_pass_fills_from_its_far_side(self):
        station = self.previewed()
        station._driver.seconds = 2.0
        calls = self.spied(station)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 3}, {"exposure": 0}, {"exposure": 2}], "mirror": False})
        looks = self.before_the_join(station, lambda: (station.raw_window(280, 80), station.snapshot()["busy"]))
        p = next(p for p in calls[0] if p["pass_of_frame"] == 0)
        self.assertTrue(p["reverse"])
        lo, end = p["at_line"], p["at_line"] + p["lines"]
        partial = 0
        for (rows, first, more, have), busy in looks:
            if rows is None or not busy or have != session.pass_lines(3600):
                continue  # nothing read yet, or the lines are the preview's
            lines = np.arange(first, first + len(rows))
            inside = (lines >= lo) & (lines < end)
            if more:  # the part read so far: from its lowest line to the far side of the region asked for
                self.assertGreater(first, lo)
                self.assertEqual(first + len(rows), 360)
                partial += 1
            else:
                self.assertEqual(first, 280)
            self.assertTrue((rows[inside] == self.joined(lines[inside], max(first, lo))).all())
            self.assertTrue((rows[~inside] == 0).all())
        self.assertGreater(partial, 0)
        wait(station)

    def test_a_later_pass_of_a_frame_is_not_served(self):
        station = self.station(1.0)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 0}], "mirror": False})
        looks = self.before_the_join(station, lambda: (station.raw_lines(0, 400), station.raw_window(90, 80)))
        self.assertEqual({first for _, (rows, first, *_) in looks if rows is not None}, {90})  # the first pass fills it from its near side; the second comes from the far one
        for (rows, have), _ in looks:
            if rows is not None:
                self.assertTrue((rows == self.stored(0, len(rows))).all())
                self.assertLessEqual(have, self.FRAMES[0]["first_line"] + self.FRAMES[0]["lines"])  # the first pass only
        wait(station, 60)


class Window(unittest.TestCase):
    def test_clamped_to_the_pass(self):
        self.assertEqual(openscan.crop_window(-10, -5, 50, 40, 1, 100, 200), (0, 0, 40, 35))
        self.assertEqual(openscan.crop_window(90, 190, 50, 40, 1, 100, 200), (90, 190, 10, 10))
        self.assertIsNone(openscan.crop_window(100, 0, 10, 10, 1, 100, 200))
        self.assertIsNone(openscan.crop_window(0, 200, 10, 10, 1, 100, 200))
        self.assertIsNone(openscan.crop_window(0, 0, 10, 10, 1, 0, 200))

    def test_the_size_limit_and_the_steps(self):
        self.assertEqual(openscan.crop_window(0, 0, 2048, 2048, 1, 5000, 5184), (0, 0, 2048, 2048))
        with self.assertRaises(ValueError):
            openscan.crop_window(0, 0, 2049, 100, 1, 5000, 5184)
        with self.assertRaises(ValueError):
            openscan.crop_window(0, 0, 100, 2049, 1, 5000, 5184)
        self.assertEqual(openscan.crop_window(0, 0, 4096, 4096, 2, 5000, 5184), (0, 0, 4096, 4096))
        for bad in (0, 3, 16):
            with self.assertRaises(ValueError):
                openscan.crop_window(0, 0, 10, 10, bad, 5000, 5184)


class RoughAndSharp(unittest.TestCase):
    """The rough picture of a pass under way and the crops that lie on it are of one light."""

    def test_the_rows_of_both_sensor_rows_get_the_levels_the_crops_have(self):
        wide_pixels, n = 2 * W, 40
        light = np.linspace(4000, 30000, wide_pixels * 3).reshape(wide_pixels, 3)
        dark = 500 + 300 * (np.arange(wide_pixels) % 2)[:, None] * np.ones(3)
        line = (light + dark).astype("<u2")
        with tempfile.TemporaryDirectory() as d:
            out = Path(d)
            for name, block in (("dark lines", dark), ("dark lines, exposure 12", dark), ("white lines", dark + 40000)):
                (out / wide.file_name(name)).write_bytes(np.repeat(block.astype("<u2")[None], 64, 0).tobytes())
            kinds = {"1": {"dark": "dark lines", "targets": [60000] * 3}, "12": {"dark": "dark lines, exposure 12", "targets": [5000] * 3}}
            (out / "sensor.json").write_text(json.dumps({"line_pixels": wide_pixels, "dpi": 3600, "exposure": 1, "dark": "dark lines",
                                                         "dark_white": "dark lines", "white": "white lines", "targets": [60000] * 3, "by_exposure": kinds}))
            data = np.repeat(line[None], n, 0).tobytes()
            (out / "frame-1-sensor.raw").write_bytes(data)
            live = livepicture.LivePicture()
            live._line_bytes = wide_pixels * 6
            live._raw = {"kind": "frames", "out": out, "wide": True, "joined": False, "whole": n, "width": W, "dpi": 3600, "got": [n], "kept": None,
                         "sensor_bytes": wide_pixels * 6, "levels_in": [out], "levels": {},
                         "passes": [{"pass_of_frame": 0, "at_line": 0, "lines": n, "exposure": 2}]}
            live._made = 2
            live._on_data(data, livepicture.strip_step(3600), False)
            crop = live.raw_window(0, n)[0]
            fine = live.strip_rows(fine=True)[1]
            self.assertTrue(np.array_equal(fine[1], crop[livepicture.fine_step(3600), :: livepicture.FINE_PIXELS]))
            self.assertGreater(int(np.abs(fine[1].astype(int) - livepicture.thin(line, livepicture.FINE_PIXELS)).max()), 1000)
            live._rows, live._fine, live._lines, live._made = [], [], 0, None  # not known what the pass is made with: as the sensor gave it
            live._on_data(data, livepicture.strip_step(3600), False)
            self.assertTrue(np.array_equal(live.strip_rows(fine=True)[1][1], livepicture.thin(line, livepicture.FINE_PIXELS)))


class LiveColours(unittest.TestCase):
    """A live crop takes each colour from its own line, as the finished frames do (frames.shift)."""

    def test_an_edge_lies_at_one_line_in_all_three_colours(self):
        lag = frames.shift(frames.DPI)
        rows = np.zeros((200, 4, 3), dtype="<u2")
        for c in range(3):  # the film's edge at line 100 of the picture, read lag[c] lines later in colour c
            rows[100 + lag[c]:, :, c] = 1000
        for step in (1, 2, 4):
            got = openscan.colours_aligned(rows[::step], lag, step, 150 // step)
            edge = [int(np.argmax(got[:, 0, c] > 0)) * step for c in range(3)]
            self.assertEqual(edge, [100, 100, 100], f"step {step}")

    def test_the_front_of_a_pass_takes_the_last_line_there_is(self):
        rows = np.arange(10, dtype="<u2")[:, None, None].repeat(3, axis=2)
        got = openscan.colours_aligned(rows, (24, 12, 0), 1, 10)
        self.assertEqual(got.shape, (10, 1, 3))
        self.assertEqual(got[:, 0, 0].tolist(), [9] * 10)
        self.assertEqual(got[:, 0, 2].tolist(), list(range(10)))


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
        s = openscan.Scan(self.dir, mirror)
        s.dpi, s.gains, s.ready = 300, np.linspace(0.9, 1.1, W)[:, None].repeat(3, 1).astype(np.float32), True
        s.gains[17, 1] = np.nan
        return s

    def picture(self, s, rows, cols):
        """What the table picture's arithmetic gives for these lines and displayed columns of the full-resolution pass."""
        lag, gains = frames.shift(300), np.where(np.isnan(s.gains), 1.0, s.gains)
        sensor = cols if s.mirror else W - 1 - cols
        block = np.stack([self.data[rows + lag[c]][:, sensor, c] for c in range(3)], axis=-1).astype(np.float32) * gains[sensor]
        return block

    def test_a_crop_is_the_table_arithmetic_at_full_resolution(self):
        import io

        from PIL import Image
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
        self.assertEqual(s.raw_top_value(), openscan.Scan._raw_top_of(picture))
        self.assertTrue(s._top_path().exists())
        again = self.scan(True)  # a later run: from the cache, no pass read
        with mock.patch.object(openscan.Scan, "with_pass", side_effect=AssertionError("read the pass")):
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
