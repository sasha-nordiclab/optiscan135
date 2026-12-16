"""The owner's test of an OpticFilm 8300i (tools/live8300i.py): that it finds what is wrong, stops moving after an error
and gives a clean report; and, where pyopticfilm has a working simulator, the whole of it."""

import argparse
import contextlib
import io
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import live8300i as live  # noqa: E402

try:
    from pyopticfilm.usb.fake import MockScannerTransport
    SIMULATOR = hasattr(MockScannerTransport, "home_field")  # without it the simulator fails its own calibration
except ImportError:
    SIMULATOR = False


def picture(seed=0, rows=300, cols=450):
    """A smooth made-up frame with detail in every direction."""
    rng = np.random.default_rng(seed)
    coarse = np.kron(rng.random((rows // 10, cols // 10)), np.ones((10, 10)))
    return np.clip(np.stack([6000 + 30000 * coarse] * 3, axis=2) + rng.normal(0, 100, (rows, cols, 3)), 0, 65535).astype(np.uint16)


class Measures(unittest.TestCase):
    def refused(self, rgb, word):
        with self.assertRaises(live.Failed) as caught:
            live.check_levels(live.levels(rgb))
        self.assertIn(word, str(caught.exception))

    def test_a_good_frame_passes(self):
        live.check_levels(live.levels(picture()))

    def test_dark_flat_and_cut_off_frames_are_found(self):
        self.refused(picture() // 64, "almost black")
        self.refused(np.full((300, 450, 3), 20000, np.uint16), "flat")
        bright = picture()
        bright[:60, :, 2] = 65535
        self.refused(bright, "blue is cut off")

    def test_the_shift_between_two_scans_is_measured(self):
        a = picture()
        same = live.alike(a, np.roll(a, (-3, 2), axis=(0, 1)))
        self.assertEqual(same["shift"], [-2, 3])
        self.assertGreater(same["correlation"], 0.99)

    def test_another_picture_and_another_brightness_are_told(self):
        self.assertLess(live.alike(picture(1), picture(2))["correlation"], 0.5)
        self.assertAlmostEqual(live.alike(picture(), (picture() * 0.5).astype(np.uint16))["level_ratio"], 0.5, places=2)

    def test_noise_follows_the_noise(self):
        rng = np.random.default_rng(1)
        low, high = (live.noise(20000 + rng.normal(0, s, (320, 320, 3))) for s in (50, 200))
        self.assertTrue(all(3 < h / v < 5 for v, h in zip(low, high)))


class Running(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name).resolve()
        self.quiet = contextlib.redirect_stdout(io.StringIO())
        self.quiet.__enter__()
        self.addCleanup(self.quiet.__exit__, None, None, None)

    def run_of(self, **more):
        return live.Run(argparse.Namespace(**{"out": self.out, "simulate": True, "yes": True, "full": False, "no_pictures": False, **more}))

    def test_after_a_scanner_error_nothing_moves(self):
        run, moved = self.run_of(), []

        def broken():
            raise live.ScannerError("motor timeout")
        run.step("a scan", broken)
        run.step("another scan", lambda: moved.append(1))
        run.step("an export", lambda: {"files": 1}, moves=False)
        self.assertEqual(moved, [])
        self.assertEqual([s["result"] for s in run.steps], [live.FAILED, live.SKIPPED, live.PASSED])

    def test_a_failed_measure_does_not_stop_the_rest(self):
        run = self.run_of()

        def dark():
            raise live.Failed("almost black")
        run.step("a scan", dark)
        self.assertTrue(run.step("another scan", lambda: None))

    def test_an_unusual_noise_ends_the_motion(self):
        run = self.run_of(yes=False, simulate=False)
        moved = []
        with mock.patch.object(run, "preflight", return_value={}), mock.patch.object(run.editor, "start"), mock.patch.object(run, "connect", return_value={}), \
                mock.patch.object(run, "refusals", return_value={}), mock.patch.object(run, "scan", side_effect=lambda **k: moved.append(k) or {}), \
                mock.patch.object(run, "export", return_value={}), mock.patch.object(run, "look"), mock.patch("builtins.input", side_effect=["", "n"]):
            self.assertEqual(run.run(), 1)
        self.assertEqual(len(moved), 1)

    def test_the_report_holds_no_home_folder_and_no_scans(self):
        run = self.run_of()

        def lost():
            raise live.Failed(f"not in {Path.home()}/Documents")
        run.step("a step", lost, moves=False)
        (run.scans / "strip").mkdir()
        (run.out / "server.log").write_text(f"opened {Path.home()}/x and {run.out}/scans\n")
        self.assertEqual(run.finish(), 1)
        with zipfile.ZipFile(self.out / f"{run.name}.zip") as z:
            self.assertEqual(sorted(Path(n).name for n in z.namelist()), ["report.json", "report.md", "server.log"])
            for n in z.namelist():
                self.assertNotIn(str(Path.home()), z.read(n).decode())

    def test_a_live_scanner_needs_a_person(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            live.main(["--yes"])

    @unittest.skipUnless(SIMULATOR, "pyopticfilm with a working simulated 8300i is not installed")
    def test_the_whole_of_it_on_the_simulated_scanner(self):
        code = live.main(["--simulate", "--yes", "--out", str(self.out)])
        report = json.loads(next(self.out.glob("*/report.json")).read_text())
        self.assertEqual({s["step"]: s.get("note") for s in report["steps"] if s["result"] != live.PASSED}, {})
        self.assertEqual(code, 0)
        self.assertGreater(len(report["steps"]), 14)


if __name__ == "__main__":
    unittest.main()
