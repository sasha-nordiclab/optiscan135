"""app/ahead.py: the passes of a frame made into one while the next frame is read. The file is the same to the byte as
the one made after the scan, and whatever goes wrong with it the frames are made after the scan as without it."""
import hashlib
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import ahead  # noqa: E402
import framesjob  # noqa: E402
import scanner  # noqa: E402
import simulated  # noqa: E402
import test_scanner  # noqa: E402
from optiscan import driver, widescan  # noqa: E402
from test_driver import WideFramesModel  # noqa: E402

LINES = 700
PIXELS = widescan.LINE_PIXELS
DARK, WHITE = 600.0, 40000.0


def picture(seed: int) -> np.ndarray:
    """Something a join can match: grain of a few pixels over a slope, as light on the sensor (0 to 1)."""
    rng = np.random.default_rng(seed)
    small = rng.uniform(0.05, 0.5, ((LINES + 60) // 4, PIXELS // 4, 3)).astype(np.float32)
    return small.repeat(4, axis=0).repeat(4, axis=1)


class Run:
    """The folder of a run of three frames as the driver leaves it when the last pass is in: the sensor's files, the
    still lines and sensor.json. The first frame has three passes, the second there and back, the second frame one, the
    third two; between the frames a crossing."""
    PASSES = [(1, 2.0, False), (1, 4.0, True), (1, 8.0, False), (2, 2.0, True), (None, 2.0, False), (3, 2.0, False), (3, 4.0, True)]

    def __init__(self, scans: Path, name: str) -> None:
        self.scans, self.out = scans, scans / name
        self.out.mkdir()
        chosen = [{"number": n, "first_line": 2000 * n, "window": [2000 * n + 40, 2000 * n + LINES - 40, 200, 5000], "exposure": 2.0,
                   "sweep": [e for f, e, _ in self.PASSES if f == n]} for n in (1, 2, 3)]
        self.job = framesjob.FramesJob(self.out, chosen, chosen, False, False, False, False, False, "")
        made: dict = {}
        for frame, exposure, reverse in self.PASSES:
            n = made[frame] = made.get(frame, -1) + 1
            self.job.passes.append({"frame": frame or 3, "pass_of_frame": n, "exposure": exposure, "lines": LINES, "first_line": 2000 * (frame or 3),
                                    "at_line": 2000 * (frame or 3), **({"reverse": True} if reverse else {}), **({"crossing": True, "pass_of_frame": -1} if frame is None else {})})
        self.run = mock.Mock()

    def known(self, folder: Path) -> None:
        """As Driver._known_rows."""
        rng = np.random.default_rng(3)
        by = {}
        for e in (1, 2, 4, 8):
            by[str(e)] = {"dark": f"dark-{e}", "targets": [60000 / e] * 3}
        for name, level in (*((v["dark"], DARK + 5 * int(e)) for e, v in by.items()), ("dark", DARK), ("white", WHITE)):
            still = rng.normal(level, 20, (16, PIXELS, 3)).clip(0, 65535).astype("<u2")
            (folder / driver_file(name)).write_bytes(still.tobytes())
        (folder / "sensor.json").write_text(json.dumps({"line_pixels": PIXELS, "dpi": 3600, "exposure": 1, "still_lines": 16, "dark_white": "dark",
                                                        "white": "white", "by_exposure": by, **by["1"]}))

    def read(self) -> None:
        """The passes in their files (made once, copied for every run)."""
        first = self.scans / "sensor files"
        if not first.exists():
            first.mkdir()
            self.made(first)
        for path in first.iterdir():
            shutil.copy(path, self.out)

    def made(self, folder: Path) -> None:
        for n, p in enumerate(self.job.passes, 1):
            light = picture(p["frame"])[7 * p["pass_of_frame"] + 7:][:LINES]
            noise = np.random.default_rng(100 + n).normal(0, 30, light.shape).astype(np.float32)
            a = (light * 9000 * p["exposure"] + DARK + noise).clip(0, 65535).astype("<u2")
            (a[::-1] if p.get("reverse") else a).tofile(folder / f"frame-{n}-sensor.raw")

    def develop(self) -> None:
        """What the driver does after the run (Driver._developed), for the passes `ahead` has not made."""
        d = driver.Driver()
        d.ahead = self.job.ahead
        n = range(1, len(self.job.passes) + 1)
        with mock.patch.object(driver.Driver, "_rows_info", staticmethod(lambda out, run: None)):
            d._developed(self.out, None, self.job.passes, [self.out / f"frame-{i}-sensor.raw" for i in n], [self.out / f"frame-{i}.raw" for i in n], True,
                         {"dpi": 3600, "passes": self.job.passes, "sensor_speed": 1, "averaged": True})


def driver_file(name: str) -> str:
    from optiscan.picture.wide import file_name
    return file_name(name)


def files(folder: Path) -> dict:
    return {str(p.relative_to(folder)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(folder.rglob("*")) if p.is_file()}


class SameFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.scans = Path(cls.tmp.name)
        cls.plain = cls.made("plain", None)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    @classmethod
    def made(cls, name: str, change) -> tuple:
        """(what scan.json is to say, the files of the folder) of a run; `change`: None without app/ahead.py, else
        called with (run, ahead) once every frame was asked for."""
        r = Run(cls.scans, name)
        r.known(r.out)
        r.read()
        if change:
            a = r.job.ahead = ahead.Ahead(r.job, cls.scans)
            a.began(r.known)
            starts = [n * LINES for n in range(len(r.job.passes) + 1)]
            for got in range(0, starts[-1] + 1, LINES // 2):
                a.whole(got, starts)
            change(r, a)
        r.develop()
        said = framesjob.put_together(r.job, cls.scans)
        return said, files(r.out)

    def test_the_file_and_what_is_said_of_it_are_the_same(self):
        seen = {}

        def note(r, a):
            settled = a.settled

            def and_note(out):
                seen["passes"] = settled(out)
                return seen["passes"]
            a.settled = and_note
        said, there = self.made("ahead", note)
        self.assertEqual(seen["passes"], {1, 2, 3, 4, 6, 7})  # every pass but the crossing was made ahead
        self.assertEqual([f.get("joined") for f in said["frames"]], [3, None, 2])  # the passes were really joined
        self.assertEqual(there["pass.raw"], self.plain[1]["pass.raw"])
        self.assertEqual(json.dumps(said, default=sorted), json.dumps(self.plain[0], default=sorted))
        self.assertEqual({k: v for k, v in there.items() if not k.startswith("frame-")}, {k: v for k, v in self.plain[1].items() if not k.startswith("frame-")})
        self.assertFalse(any(k.startswith("ahead") or "sensor.raw" in k for k in there), sorted(there))

    def test_a_process_that_dies_costs_nothing(self):
        def dies(r, a):
            a._process.terminate()
        said, there = self.made("dies", dies)
        self.assertEqual(there["pass.raw"], self.plain[1]["pass.raw"])
        self.assertEqual(json.dumps(said, default=sorted), json.dumps(self.plain[0], default=sorted))
        self.assertFalse(any(k.startswith("ahead") or "sensor.raw" in k for k in there), sorted(there))

    def test_a_process_that_is_gone_is_noticed_where_the_pipe_does_not_tell(self):
        """Windows: the wait at the pipe of a process that is gone goes on (issue 41)."""
        a = object.__new__(ahead.Ahead)
        a._conn, a._process = mock.Mock(), mock.Mock()
        a._conn.poll.return_value, a._process.is_alive.side_effect = False, [True, True, False]
        with self.assertRaisesRegex(RuntimeError, "frame 2 is gone"):
            a._answer(2)
        self.assertLessEqual(max(call.args[0] for call in a._conn.poll.call_args_list), ahead.LOOK_SECONDS)
        # it answered and went between two looks: the answer counts
        a._conn.poll.side_effect, a._process.is_alive.side_effect, a._conn.recv.return_value = [False, True, True], [False], {"said": 1}
        self.assertEqual(a._answer(2), {"said": 1})
        # alive and silent: given up in the end
        a._conn.poll.side_effect, a._process.is_alive.side_effect = None, None
        with mock.patch.object(ahead, "FRAME_SECONDS", 0), self.assertRaises(TimeoutError):
            a._answer(2)

    def test_other_still_lines_at_the_end_of_the_run_and_the_frames_are_made_anew(self):
        def other(r, a):
            a._queue.put(lambda folder: (folder / driver_file("white")).write_bytes(b"\0" * 6 * PIXELS))
        there = self.made("other", other)[1]
        self.assertEqual(there["pass.raw"], self.plain[1]["pass.raw"])

    def test_a_run_cut_short_leaves_the_sensor_files_and_no_folder(self):
        r = Run(self.scans, "short")
        r.read()
        a = r.job.ahead = ahead.Ahead(r.job, self.scans)
        a.began(r.known)
        a.whole(3 * LINES, [n * LINES for n in range(8)])  # the first frame is in
        a.drop()
        a.drop()  # twice does no harm
        self.assertFalse(a._process.is_alive())
        self.assertEqual(sorted(files(r.out)), [f"frame-{n}-sensor.raw" for n in range(1, 8)])


class ThroughTheDriver(unittest.TestCase):
    PASSES = [{"first_line": 3338, "lines": 40, "exposure": 3}, {"first_line": 8714, "lines": 30, "exposure": 2}]

    def run_it(self, ahead_of) -> tuple:
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        d.ahead = ahead_of
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            d.scan_frames(out, self.PASSES, sensor_speed=1)
            return model.sent, files(out), json.loads((out / "passes.json").read_text())

    def test_the_scanner_is_sent_the_same_and_the_lines_known_at_the_first_data_are_those_of_the_end(self):
        class Told:
            def __init__(self):
                self.folder, self.calls = tempfile.TemporaryDirectory(), 0

            def began(self, write):
                self.calls += 1
                write(Path(self.folder.name))

            def settled(self, out):
                self.other = [k for k in files(Path(self.folder.name)) if (out / k).read_bytes() != (Path(self.folder.name) / k).read_bytes()]
                self.info = [json.loads((f / "sensor.json").read_text()) for f in (Path(self.folder.name), out)]
                self.names = sorted(files(Path(self.folder.name)))
                return {1}
        told = Told()
        self.addCleanup(told.folder.cleanup)
        sent, there, about = self.run_it(told)
        plain_sent, plain, plain_about = self.run_it(None)
        self.assertEqual(sent, plain_sent)
        self.assertEqual((told.calls, told.other), (1, ["sensor.json"]))  # which names the exposure of the pass the run is at
        self.assertEqual(*({k: info[k] for k in ahead.RUN} for info in told.info))  # and is the same in what the rows are joined by
        self.assertIn("sensor.json", told.names)
        self.assertGreater(len(told.names), 2)
        self.assertEqual(about.pop("whole"), [1, 2])  # until the frames are taken over
        self.assertEqual(about, plain_about)
        self.assertIn("frame-1-sensor.raw", there)  # stays until then
        self.assertNotIn("frame-1.raw", there)
        self.assertEqual(there["frame-2.raw"], plain["frame-2.raw"])


class FromTheEditor(test_scanner.Frames):
    """When the station uses it: only when it was switched on, for a normal scan, for one run of the driver."""

    def simulated(self, seconds=0.1, load=0.01):
        return super().simulated(seconds, load)

    def scan(self, on, can=True, **more) -> tuple:
        """(the station's snapshot after a scan of two frames, the stand-in for Ahead)."""
        station = self.previewed()
        station._driver.joins_ahead = can
        (station.scans / scanner.PREFS_FILE).write_text(json.dumps({"joinahead": on}))
        given = []
        frames_ = station._driver.strip_frames

        def seen(out, passes, **kw):
            given.append(getattr(station._driver, "ahead", None))
            return frames_(out, passes, **kw)
        station._driver.strip_frames = seen
        with mock.patch.object(scanner, "Ahead") as made:
            made.return_value.problem, made.return_value.take.return_value = "", {}
            self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False, **more}))
            s = test_scanner.wait(station)
        self.assertIsNone(getattr(station._driver, "ahead", None))
        return s, made, given

    def test_on(self):
        s, made, given = self.scan(True)
        self.assertIsNone(s["error"])
        made.assert_called_once()
        self.assertEqual(given, [made.return_value])
        made.return_value.take.assert_called_once_with()
        made.return_value.drop.assert_not_called()
        starts = made.return_value.whole.call_args[0][1]
        self.assertEqual(made.return_value.whole.call_args[0][0], starts[-1])  # told of the last byte too

    def test_off_by_default_and_for_what_it_does_not_make(self):
        for on, can, more in ((False, True, {}), ("yes", True, {}), (True, False, {}), (True, True, {"ultra": True})):
            with self.subTest(on=on, can=can, **more):
                self.setUp()
                s, made, _ = self.scan(on, can, **more)
                self.assertIsNone(s["error"])
                made.assert_not_called()

    def test_a_run_that_fails_drops_it(self):
        with mock.patch.object(simulated.SimulatedDriver, "strip_frames", side_effect=ValueError("no")), mock.patch("traceback.print_exception"):
            s, made, _ = self.scan(True)
        self.assertEqual(s["error"]["kind"], "fault")
        made.return_value.drop.assert_called_once_with()

    def test_one_that_cannot_work_is_told_in_the_log_and_the_scan_is_whole(self):
        station = self.previewed()
        station._driver.joins_ahead = True  # the simulated driver tells nothing of the calibration
        (station.scans / scanner.PREFS_FILE).write_text('{"joinahead": true}')
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}))
        s = test_scanner.wait(station)
        self.assertIsNone(s["error"])
        out = Path(s["last_scan"])
        self.assertTrue((out / "pass.raw").is_file())
        self.assertFalse((out / ahead.FOLDER).exists())


if __name__ == "__main__":
    unittest.main()
