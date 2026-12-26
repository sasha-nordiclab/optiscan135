"""The frames found by the picture (optiscan/framefind.py) as the editor, the scan plan and the prescan take them:
framefind.frame_windows, meter.measure, scanner.holder_choice and Station.plan, openscan.found_windows and the holder of a
Scan. Drawn passes only (no local/)."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from optiscan import framefind, frames, meter, session

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(ROOT / "tests"))
import scanner  # noqa: E402
import livepicture  # noqa: E402
import joins  # noqa: E402
import openscan  # noqa: E402
import server  # noqa: E402
from test_framefind import a_pass  # noqa: E402

HOLDER, BASE, PICTURE = 60, 20000, 9000


def a_panorama(lengths=(58.5, 59.3, 59.6), gap=2.0, dpi=300, start=20.0):
    """Samples of a whole pass at `dpi` through an open channel (a strip holder with its bars cut): film from `start`
    mm on, frames of `lengths` mm with `gap` mm of clear base between them, open light after the film."""
    lines = session.pass_lines(dpi)
    mm = dpi / 25.4
    data = np.full((lines, frames.WIDTH, 3), HOLDER, dtype="<u2")
    a0, a1 = frames.ACROSS
    rng = np.random.default_rng(3)
    at = round(start * mm)
    film = np.zeros(lines, bool)
    for i, length in enumerate(lengths):
        n = round(length * mm)
        data[at : at + n, a0:a1] = (PICTURE * rng.uniform(0.3, 1.0, (n, a1 - a0, 1))).astype("<u2")
        film[at : at + n] = True
        at += n
        if i < len(lengths) - 1:
            g = round(gap * mm)
            data[at : at + g, a0:a1] = BASE
            at += g
    data[at + 1 :, a0:a1] = 65535  # past the film the channel is open
    return frames.words(data.tobytes())


class FrameWindows(unittest.TestCase):
    def test_the_strip_holder_keeps_the_windows_of_find_windows_exactly(self):
        samples = a_pass(range(6))
        windows, about = framefind.frame_windows(samples, 300)
        self.assertEqual([tuple(w) for w in windows], [tuple(w) for w in frames.find_windows(samples, 300)])
        self.assertEqual((about["holder"], about["fallback"], about["grid"]), (framefind.STRIP, False, True))
        self.assertEqual(len(about["frames"]), 6)
        self.assertEqual(framefind.describe(about, len(windows)), "Strip holder · 6 frames")

    def test_a_dark_window_is_still_the_window_of_find_windows(self):
        samples = a_pass([0, 1, 3, 4, 5])
        windows, about = framefind.frame_windows(samples, 300)
        self.assertEqual([tuple(w) for w in windows], [tuple(w) for w in frames.find_windows(samples, 300)])
        self.assertEqual(about["frames"][2]["start"], "grid")

    def test_a_window_without_film_keeps_its_place_and_is_no_frame(self):
        samples = np.array(a_pass([0, 1, 2, 3]))
        data = samples.reshape(-1, frames.WIDTH, 3)
        for a, b, p0, p1 in frames.find_windows(a_pass(range(6)), 300)[4:]:
            data[a : b + 2, p0:p1] = 65535
        windows, about = framefind.frame_windows(frames.words(memoryview(samples)), 300)
        self.assertEqual(len(windows), 6)
        self.assertEqual([bool(f.get("empty")) for f in about["frames"]], [False] * 4 + [True] * 2)
        self.assertEqual(framefind.describe(about, 6), "Strip holder · 4 frames, 2 empty")
        self.assertIn("window 5 holds no film", about["notes"])
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "preview").mkdir()
            (Path(tmp) / "preview" / "pass.raw").write_bytes(samples.tobytes())
            plan = scanner.Station(None, Path(tmp)).plan(Path(tmp) / "preview")
        self.assertEqual([f["number"] for f in plan["frames"] if f.get("empty")], [5, 6])

    def test_nothing_found_is_the_fixed_windows_and_says_so(self):
        samples = a_pass([])
        windows, about = framefind.frame_windows(samples, 300)
        self.assertEqual([tuple(w) for w in windows], [tuple(w) for w in frames.find_windows(samples, 300)])
        self.assertTrue(about["fallback"])
        self.assertEqual(framefind.describe(about, len(windows)), "Holder not recognised · 6 windows")

    def test_a_finder_that_fails_gives_the_fixed_windows(self):
        samples = a_pass(range(6))
        with mock.patch.object(framefind, "find_frames", side_effect=IndexError("drawn")):
            windows, about = framefind.frame_windows(samples, 300)
        self.assertEqual([tuple(w) for w in windows], [tuple(w) for w in frames.find_windows(samples, 300)])
        self.assertTrue(about["fallback"])
        self.assertIn("drawn", about["notes"][0])

    def test_the_strip_holder_chosen_is_the_fixed_windows_whatever_lies_in_it(self):
        samples = a_panorama()
        windows, about = framefind.frame_windows(samples, 300, holder="strip")
        self.assertEqual([tuple(w) for w in windows], [tuple(w) for w in frames.find_windows(samples, 300)])
        self.assertEqual(framefind.describe(about, len(windows)), "Strip holder · 6 frames")

    def test_panoramic_frames_in_an_open_channel(self):
        windows, about = framefind.frame_windows(a_panorama(), 300)
        self.assertEqual(about["holder"], framefind.OPEN)
        self.assertFalse(about["grid"])
        self.assertEqual(len(windows), 3)
        for w, length in zip(windows, (58.5, 59.3, 59.6)):
            self.assertAlmostEqual((w[1] - w[0]) / 300 * 25.4, length, delta=1.0)
        self.assertEqual(framefind.describe(about, len(windows)), "Open holder · 3 frames")

    def test_a_holder_named_by_the_person_is_named_so_and_takes_the_frames_as_found(self):
        samples = a_pass(range(6))
        windows, about = framefind.frame_windows(samples, 300, holder="panorama")
        self.assertEqual(len(windows), 6)
        self.assertEqual(framefind.describe(about, 6), "Panorama holder · 6 frames")
        self.assertEqual([tuple(w) for w in windows], framefind.find_frames(samples, 300).windows())
        self.assertEqual(framefind.frame_windows(samples, 300, holder="nonsense")[1]["chosen"], "auto")


class Meter(unittest.TestCase):
    def test_the_plan_of_a_strip_is_as_before(self):
        samples = a_pass(range(6))
        result = meter.measure(samples, 300)
        self.assertEqual([f["lines"] for f in result["frames"]], [w[:2] for w in frames.find_windows(samples, 300)])
        self.assertEqual(result["found"]["holder"], framefind.STRIP)

    def test_a_panoramic_frame_is_planned_over_all_its_lines(self):
        result = meter.measure(a_panorama(), 300)
        self.assertEqual(len(result["frames"]), 3)
        longest = session.pass_lines(3600) // 6  # more than a window of the strip holder takes
        self.assertTrue(all(f["pass"]["lines"] > longest for f in result["frames"]))

    def test_windows_given_are_taken(self):
        samples = a_pass(range(6))
        result = meter.measure(samples, 300, windows=frames.find_windows(samples, 300)[:2])
        self.assertEqual(len(result["frames"]), 2)
        self.assertIsNone(result["found"])


class Plan(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scans = Path(self.tmp.name)
        (self.scans / "preview").mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, samples, holder=None):
        (self.scans / "preview" / "pass.raw").write_bytes(samples.tobytes())
        if holder is not None:
            (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"holder": holder}))
        return scanner.Station(None, self.scans).plan(self.scans / "preview")

    def test_the_holder_is_read_from_the_settings(self):
        self.assertEqual(scanner.holder_choice(self.scans), "auto")
        for kept, choice in (({"holder": "slides"}, "slides"), ({"holder": "other"}, "auto"), ([1], "auto")):
            (self.scans / scanner.PREFS_FILE).write_text(json.dumps(kept))
            self.assertEqual(scanner.holder_choice(self.scans), choice)

    def test_the_plan_says_what_holder_and_how_many_frames(self):
        plan = self.plan(a_pass(range(6)))
        self.assertEqual(len(plan["frames"]), 6)
        self.assertEqual(plan["holder"]["label"], "Strip holder · 6 frames")
        self.assertEqual(plan["holder"]["chosen"], "auto")

    def test_a_panorama_plans_three_long_frames(self):
        plan = self.plan(a_panorama())
        self.assertEqual(plan["holder"]["label"], "Open holder · 3 frames")
        self.assertEqual([f["number"] for f in plan["frames"]], [1, 2, 3])
        self.assertTrue(all(f["lines"] > 5532 for f in plan["frames"]))

    def test_another_holder_in_the_settings_makes_another_plan(self):
        station = scanner.Station(None, self.scans)
        (self.scans / "preview" / "pass.raw").write_bytes(a_panorama().tobytes())
        self.assertEqual(len(station.plan(self.scans / "preview")["frames"]), 3)
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"holder": "strip"}))
        plan = station.plan(self.scans / "preview")
        self.assertEqual(plan["holder"]["label"], "Strip holder · 6 frames")

    def test_the_live_fill_counts_the_frames_of_the_plan(self):
        rows = livepicture.film_rows(3600, 0, 100, 100, [(2000, 3000)])
        self.assertEqual(np.flatnonzero(rows).tolist(), list(range(21, 30)))
        self.assertTrue(livepicture.film_rows(3600, 0, 400, 100).any())  # before a preview: the windows of the holder


class Server(unittest.TestCase):
    def test_found_windows_keeps_the_scanned_ones_with_their_marks(self):
        samples = a_pass(range(6))
        data = np.frombuffer(samples, dtype="<u2").reshape(-1, frames.WIDTH, 3).copy()
        for w in frames.find_windows(samples, 300)[3:]:
            data[w[0] : w[1]] = 0  # a scan of frames 1 to 3 only: zeros where nothing was scanned
        windows, about = openscan.found_windows(samples, data, 300, frames.WIDTH)
        self.assertEqual(windows, frames.find_windows(samples, 300)[:3])
        self.assertEqual((about["count"], about["label"], len(about["frames"])), (3, "Strip holder · 3 frames", 3))

    def test_a_positive_is_looked_at_as_slide_film(self):
        samples = a_pass(range(6))
        data = np.frombuffer(samples, dtype="<u2").reshape(-1, frames.WIDTH, 3)
        with mock.patch.object(framefind, "frame_windows", wraps=framefind.frame_windows) as seen:
            openscan.found_windows(samples, data, 300, frames.WIDTH, "slides", positive=True)
        self.assertEqual(seen.call_args.args[3:], ("slides", False))

    def test_a_scan_takes_the_holder_of_the_settings_and_caches_apart(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = scanner.SCANS
            scanner.SCANS = Path(tmp)
            try:
                folder = Path(tmp) / "20261218-100000"
                folder.mkdir()
                (folder / "pass.raw").write_bytes(b"")
                plain = openscan.Scan(folder, False)
                (Path(tmp) / scanner.PREFS_FILE).write_text(json.dumps({"holder": "slides"}))
                named = openscan.Scan(folder, False)
            finally:
                scanner.SCANS = old
        self.assertEqual((plain.holder, named.holder), ("auto", "slides"))
        self.assertEqual(named.ckey, plain.ckey + "-hslides")
        self.assertIn("found", plain.info())

    def test_frames_of_an_earlier_finder_are_found_anew_but_not_under_settings_of_the_person(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(scanner, "SCANS", Path(tmp)):
            folder = Path(tmp) / "20261218-100000"
            folder.mkdir()
            (folder / "pass.raw").write_bytes(b"")
            scan = openscan.Scan(folder, False)
            opened, strip = {"found": {"grid": False}}, {"found": {"grid": True}}
            self.assertTrue(scan._found_before(opened))
            self.assertFalse(scan._found_before({**opened, "finder": framefind.FINDER}))
            self.assertFalse(scan._found_before(strip))
            scan.cache.mkdir()
            for name, meta in (("meta-m", opened), ("meta-p", strip), ("meta-m-w01234567", opened)):
                (scan.cache / f"{name}.json").write_text(json.dumps(meta))
            scan.reset_cut()
            self.assertEqual(sorted(p.stem for p in scan.cache.glob("*.json")), ["meta-m-w01234567", "meta-p"])

    def test_a_holder_named_anew_cuts_the_open_scan_anew_unless_it_was_cut_by_hand(self):
        """POST /api/cut/holder (decision of 2026-12-18): the open scan is opened again with the new holder at once; a
        cut of the person's stays, and the same holder changes nothing."""
        class Page:
            json = staticmethod(lambda doc, status=200: doc)
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(server.threading, "Thread") as thread:
            old, kept = scanner.SCANS, server.Handler.scan
            scanner.SCANS = Path(tmp)
            try:
                folder = Path(tmp) / "20261218-100000"
                folder.mkdir()
                (folder / "pass.raw").write_bytes(b"")
                server.Handler.scan = openscan.Scan(folder, False)
                same = server.Handler.holder_changed(Page())
                (Path(tmp) / scanner.PREFS_FILE).write_text(json.dumps({"holder": "panorama"}))
                anew = server.Handler.holder_changed(Page())
                opened = server.Handler.scan
                (folder / joins.CUT_FILE).write_text(json.dumps({"windows": [[0, 100, 0, 100]]}))
                server.Handler.scan = openscan.Scan(folder, False)
                (Path(tmp) / scanner.PREFS_FILE).write_text(json.dumps({"holder": "slides"}))
                by_hand = server.Handler.holder_changed(Page())
                server.Handler.scan = None
                none = server.Handler.holder_changed(Page())
            finally:
                scanner.SCANS, server.Handler.scan = old, kept
        self.assertEqual(same, {"recut": False, "kept": False})
        self.assertEqual(anew, {"recut": True, "kept": False})
        self.assertEqual(opened.holder, "panorama")
        self.assertEqual(by_hand, {"recut": False, "kept": True})
        self.assertEqual(none, {"recut": False, "kept": False})
        self.assertEqual(thread.call_count, 1)  # only the change opened the scan again


if __name__ == "__main__":
    unittest.main()
