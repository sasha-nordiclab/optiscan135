"""The editor's 8200i side (app/scanner.py Station.frame, app/server.py Scan) over the simulated 8200i: each frame is
appended to pass.raw of the film's folder (issue 22). No scanner and no USB; everything is written under a temporary directory."""

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import handover  # noqa: E402
import joins  # noqa: E402
import scanner  # noqa: E402
import simulated  # noqa: E402
import openscan  # noqa: E402
from optiscan import frames, models  # noqa: E402

openscan.AUTO_TURN = False
openscan.BACKGROUND = False
DPI = 1200
FRAME_OPTS = {"dpi": DPI, "exposure": 1, "mirror": False}


def wait(station, timeout=30.0):
    end = time.time() + timeout
    while station.snapshot()["busy"] and time.time() < end:
        time.sleep(0.01)
    assert not station.snapshot()["busy"], "job did not end"
    return station.snapshot()


class ScansMadeByHand(unittest.TestCase):
    def test_both_models_are_told_by_their_scans(self):
        """Their film lies the other way than in a 135: each kind is asked for the side chosen last for it alone."""
        with tempfile.TemporaryDirectory() as tmp:
            for i, (model, mirror) in enumerate((("8200i", False), ("8300i", True), (None, False), ("135i", False))):
                folder = Path(tmp) / f"2026122{i}-000000"
                folder.mkdir()
                (folder / "scan.json").write_text(json.dumps({"mirror": mirror, **({"model": model} if model else {})}))
                self.assertEqual(handover.by_hand(folder), model in models.BY_HAND)
                if model == "8300i":
                    self.assertIs(handover.last_side(Path(tmp), hand=True), True)
            self.assertIs(handover.last_side(Path(tmp), hand=True), True)
            self.assertIs(handover.last_side(Path(tmp)), False)


class Frames8200i(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        data = np.random.default_rng(1).integers(2000, 60000, (600, frames.WIDTH, 3), dtype="<u2")
        (self.dir / "stored.raw").write_bytes(data.tobytes())
        self.scans = self.dir / "scans"
        self.station = scanner.Station(lambda report: simulated.SimulatedDriver8200i(self.dir / "stored.raw", report, 0.05), self.scans)
        for button in (self.station.connect, self.station.start):
            button()
            wait(self.station)

    def tearDown(self):
        self.tmp.cleanup()

    def frame(self, exposure=1):
        self.assertTrue(self.station.frame({**FRAME_OPTS, "exposure": exposure}))
        s = wait(self.station)
        self.assertIsNone(s["error"])
        return Path(s["last_scan"])

    def doc(self, out, name):
        return json.loads((out / name).read_text())

    def lines(self, out):
        return (out / "pass.raw").stat().st_size // (frames.WIDTH * 6)

    def test_the_snapshot_tells_when_the_scan_grew(self):
        """The page opens a finished scan when last_scan changes; a frame goes into the same folder, so it needs more."""
        a = self.frame()
        first = self.station.snapshot()["last_frames"]
        b = self.frame()
        self.assertEqual(a, b)
        self.assertEqual((first, self.station.snapshot()["last_frames"]), (1, 2))
        js = (ROOT / "app" / "static" / "scanner.js").read_text(encoding="utf-8")
        self.assertIn("s.last_frames !== seenFrames", js)

    def test_a_save_of_the_open_scan_leaves_the_corrections_of_a_frame_added_since(self):
        """The scan is open in the page while its next frame comes with the corrections of its preview."""
        out = self.frame()
        s = openscan.Scan(out.resolve(), False)
        s.load()
        self.frame()
        joins.add_settings(out, {2: ({"rotation": 90, "contrast": 2}, "hand")})
        s.put_frame_settings(1, {"brightness": 5})
        kept = self.doc(out, "edit.json")["frames"]
        self.assertEqual((kept["1"]["brightness"], kept["2"]), (5, {"rotation": 90, "contrast": 2}))
        self.assertEqual(self.doc(out, "turns.json"), {"2": "hand"})

    def test_the_table_pictures_follow_the_length_of_the_pass(self):
        out = self.frame()
        s = openscan.Scan(out.resolve(), False)
        s.load()
        one = (s.table_jpg(raw=True), s.table_jpg())
        self.frame()
        s = openscan.Scan(out.resolve(), False)
        s.load()
        two = (s.table_jpg(raw=True), s.table_jpg())
        self.assertNotEqual(one[0], two[0])
        self.assertNotEqual(one[1], two[1])
        self.assertEqual(len(list(s.cache.glob("table3-raw-p-L*.jpg"))), 1)  # the picture of the shorter pass is taken away

    def test_a_scan_of_the_135_keeps_its_cache_names(self):
        out = self.frame()
        scan = json.loads((out / "scan.json").read_text())
        scan.pop("model")
        (out / "scan.json").write_text(json.dumps(scan))
        s = openscan.Scan(out.resolve(), False)
        s.load()
        s.table_jpg(raw=True)
        self.assertTrue((s.cache / "table3-raw-p.jpg").exists())

    def test_a_frame_after_cut_reset_is_kept_and_the_earlier_ones_keep_their_places(self):
        out = self.frame()
        self.frame()
        before = self.doc(out, "cut.json")["windows"]
        (out / "cut.json").unlink()  # Cut, Reset
        self.frame()
        windows = self.doc(out, "cut.json")["windows"]
        self.assertEqual(windows[:2], before)
        self.assertEqual(len(windows), 3)
        self.assertEqual(len(self.doc(out, "scan.json")["frames"]), 3)
        self.assertEqual(self.lines(out), self.doc(out, "pass.json")["lines"])

    def test_reset_cut_of_a_scan_without_windows_in_its_entries(self):
        out = self.frame()
        self.frame()
        before = self.doc(out, "cut.json")["windows"]
        scan = self.doc(out, "scan.json")
        for f in scan["frames"]:
            f.pop("window")  # a scan of an earlier version
        (out / "scan.json").write_text(json.dumps(scan))
        (out / "cut.json").unlink()
        self.frame()
        self.assertEqual(self.doc(out, "cut.json")["windows"][:2], before)

    def test_a_failed_append_leaves_both_files_as_they_were(self):
        from unittest import mock
        out = self.frame()
        ir = out / "infrared.raw"
        ir.write_bytes(np.full((self.lines(out), frames.WIDTH), 65535, dtype="<u2").tobytes())  # frame 1 had its infrared
        sizes = (ir.stat().st_size, (out / "pass.raw").stat().st_size)
        real = open

        def failing(path, mode="r", *a, **k):
            if Path(path).name == "pass.raw" and "a" in mode:
                raise OSError("disk full")
            return real(path, mode, *a, **k)

        with mock.patch("builtins.open", failing):
            self.assertTrue(self.station.frame(FRAME_OPTS))
            self.assertIsNotNone(wait(self.station)["error"])
        self.assertEqual((ir.stat().st_size, (out / "pass.raw").stat().st_size), sizes)

    def test_a_longer_infrared_or_a_partly_written_pass_is_cut_back_at_the_next_frame(self):
        out = self.frame()
        lines = self.lines(out)
        with open(out / "infrared.raw", "wb") as f:
            f.write(bytes(lines * frames.WIDTH * 2 + 7000))  # what a failed frame left
        with open(out / "pass.raw", "ab") as f:
            f.write(bytes(5000))  # a partly written pass
        self.frame()
        two = self.lines(out)
        self.assertEqual((out / "pass.raw").stat().st_size, two * frames.WIDTH * 6)
        self.assertEqual((out / "infrared.raw").stat().st_size, two * frames.WIDTH * 2)
        self.assertEqual(self.doc(out, "pass.json")["lines"], two)

    def test_a_new_scans_folder_starts_a_new_film(self):
        first = self.frame()
        new = self.dir / "other"
        self.assertTrue(self.station.set_scans(new))
        out = self.frame()
        self.assertEqual(out.parent, new)
        self.assertNotEqual(out, first)

    def test_the_numbers_of_the_frames_stay_when_a_frame_is_removed(self):
        out = self.frame(1)
        self.frame(2)
        self.frame(1)
        cut = self.doc(out, "cut.json")
        (out / "cut.json").write_text(json.dumps({"windows": [cut["windows"][0], cut["windows"][2]]}))  # frame 2 removed in Cut
        self.frame(2)
        cut = self.doc(out, "cut.json")
        listed = self.doc(out, "scan.json")["frames"]
        self.assertEqual(openscan.film_numbers(cut["windows"], listed), [1, 3, 4])
        s = openscan.Scan(out.resolve(), False)
        s.load()
        self.assertEqual(s.labels, [1, 3, 4])

    def test_the_numbers_of_an_older_film_without_windows_still_read(self):
        listed = [{"number": n} for n in (1, 2, 3)]
        self.assertEqual(openscan.film_numbers([[0, 10, 0, 5], [20, 30, 0, 5], [40, 50, 0, 5]], listed), [1, 2, 3])

    def test_the_activity_clock_runs_through_the_percents_of_a_frame(self):
        st = self.station
        st._stage("pass", "Frame: 1 %", keep_clock=True)
        time.sleep(0.05)
        st._stage("pass", "Frame: 2 %", keep_clock=True)
        a = st.snapshot()["activity"]
        self.assertEqual(a["text"], "Frame: 2 %")
        self.assertGreater(a["seconds"], 0.04)

    def test_the_texts_of_the_8200i_name_no_eject_or_preview_step(self):
        self.station.new_strip()
        self.assertNotIn("Preview finds", self.station.snapshot()["message"])
        self.station._driver.button = lambda timeout_ms=200: 0x40
        self.station._holder, self.station._heard = True, True
        self.station._listen()
        self.assertIn("IntelliScan", self.station.snapshot()["message"])


if __name__ == "__main__":
    unittest.main()
