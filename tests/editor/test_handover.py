"""Frames handed to another program (app/scans/handover.py, GET /api/scanner/negative): linear words, the side of the film,
the cut of a preview from its plan. No scanner, no USB."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from app.scans import handover
from optiscan.core import tiff
from optiscan.film import frames

W = frames.WIDTH


def scan_like(data: np.ndarray, windows: list, labels: list, mirror: bool = False) -> SimpleNamespace:
    """What frame_of_scan reads of an app/scans/openscan.py Scan."""
    return SimpleNamespace(dir=Path("scan"), labels=labels, windows=windows, dpi=frames.DPI, gains=None, mirror=mirror,
                           width=data.shape[1], with_pass=lambda work: work(None, data))


class Words(unittest.TestCase):
    def setUp(self):
        lag = max(frames.shift())
        self.data = np.zeros((400 + lag, W, 3), dtype="<u2")
        for c, s in enumerate(frames.shift()):  # each colour at its own lag, as the sensor gives it
            self.data[100 + s : 300 + s, 50:150, c] = (1000, 2000, 3000)[c]

    def test_a_frame_of_a_scan_is_the_samples_with_the_colours_on_one_line(self):
        words, dpi = handover.frame_of_scan(scan_like(self.data, [(100, 300, 50, 150)], [4]), 4)
        self.assertEqual(dpi, frames.DPI)
        self.assertEqual(words.dtype, np.dtype("<u2"))
        self.assertEqual(words.shape, (100, 200, 3))  # rows = sensor pixels, columns = lines
        self.assertEqual(words[0, 0].tolist(), [1000, 2000, 3000])

    def test_the_frame_is_found_by_its_number_on_the_film(self):
        windows = [(0, 100, 0, 10), (100, 300, 50, 150)]
        words, _ = handover.frame_of_scan(scan_like(self.data, windows, [2, 5]), 5)
        self.assertEqual(words.shape[:2], (100, 200))
        with self.assertRaises(KeyError):
            handover.frame_of_scan(scan_like(self.data, windows, [2, 5]), 3)

    def test_mirror_turns_the_rows_over(self):
        self.data[100:300 + max(frames.shift()), 50] = 7  # the first sensor pixel of the window marked
        plain, _ = handover.frame_of_scan(scan_like(self.data, [(100, 300, 50, 150)], [1]), 1)
        turned, _ = handover.frame_of_scan(scan_like(self.data, [(100, 300, 50, 150)], [1], mirror=True), 1)
        self.assertEqual(plain[0, 0, 0], 7)
        self.assertEqual(turned[-1, 0, 0], 7)

    def test_tiff_is_the_header_then_the_words(self):
        words = np.arange(2 * 3 * 3, dtype="<u2").reshape(2, 3, 3)
        body = handover.tiff_bytes(words, 3600)
        head = tiff.header(3, 2, 3600)
        self.assertEqual(body[: len(head)], head)
        self.assertEqual(np.frombuffer(body[len(head):], dtype="<u2").reshape(2, 3, 3).tolist(), words.tolist())


class Previews(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.folder = Path(self.tmp.name) / "20261214-120000"
        self.folder.mkdir()

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, mirror=None):
        data = np.full((200, W, 3), 500, dtype="<u2")
        data[40:80, 100:200] = 9000
        data.tofile(self.folder / "pass.raw")
        about = {"dpi": 300, "exposure": 1}
        if mirror is not None:
            about["mirror"] = mirror
        (self.folder / "scan.json").write_text(json.dumps(about))

    def test_a_preview_frame_is_cut_where_the_plan_puts_it(self):
        self.write()
        plan = {"frames": [{"number": 1, "window": [40 * handover.PLAN_SCALE, 80 * handover.PLAN_SCALE, 100, 200]}]}
        words, dpi = handover.frame_of_preview(self.folder, plan, 1)
        self.assertEqual(dpi, 300)
        self.assertEqual(words.shape[2], 3)
        self.assertGreater(int(words.mean()), 5000)  # the film, not the holder around it
        with self.assertRaises(KeyError):
            handover.frame_of_preview(self.folder, plan, 2)

    def test_the_side_is_the_one_of_the_scan_and_else_of_the_newest(self):
        self.assertIsNone(handover.side(self.folder))
        self.write(mirror=True)
        self.assertIs(handover.side(self.folder), True)
        older = Path(self.tmp.name) / "20261201-120000"
        older.mkdir()
        (older / "scan.json").write_text(json.dumps({"mirror": False}))
        self.assertIs(handover.last_side(Path(self.tmp.name)), True)
        (self.folder / "scan.json").write_text("{}")  # the newest does not tell: the one before does
        self.assertIs(handover.last_side(Path(self.tmp.name)), False)
        self.assertIs(handover.last_side(Path(self.tmp.name) / "none"), False)

    def test_an_8200i_has_a_side_of_its_own(self):
        with tempfile.TemporaryDirectory() as d:
            for name, about in (("20261220-1", {"mirror": True, "model": "8200i"}), ("20261221-1", {"mirror": True}), ("20261221-2", {"mirror": False, "model": "8200i"})):
                (Path(d) / name).mkdir()
                (Path(d) / name / "scan.json").write_text(json.dumps(about))
            self.assertIs(handover.last_side(Path(d)), True)               # a 135's, not the newer 8200i's
            self.assertIs(handover.last_side(Path(d), hand=True), False)
            self.assertTrue(handover.by_hand(Path(d) / "20261221-2"))
            self.assertIs(handover.last_side(Path(d) / "none", hand=True), True)   # no scan yet: the film lies emulsion down
            self.assertFalse(handover.by_hand(Path(d) / "20261221-1") or handover.by_hand(Path(d) / "none"))


if __name__ == "__main__":
    unittest.main()
