"""A repair made in a scan of a film goes along when frames are added to the film (app/scanning/joins.py carry_repair): the
frame of the new scan takes it when it is developed to the very same picture (app/scans/dust.py Marks.adopt), and not when the
picture or the marks are others."""

import json
import shutil
import unittest
from pathlib import Path

import numpy as np

from app.scanning import joins
from tests.editor import test_dustexport as bed  # the made-up pass and the scan opened on it

ROOT = Path(__file__).resolve().parents[2]


class Carried(bed.Bed):
    def setUp(self):
        super().setUp()
        self.marks.put(1, {"marks": [bed.MARK]})
        self.marks.repair(1)
        self.assertEqual(self.calls, 1)
        self.base, self.old_key = self.folder, self.marks.entry(1)["repaired"]["frame"]
        self.before = (self.base / "OptiScan data" / "dust-marks" / "repaired-1.jpg").read_bytes()
        self.folder = self.scans / "film-more"  # the scan the frames were added to: the same pass under another file
        self.folder.mkdir()
        shutil.copyfile(self.base / "pass.raw", self.folder / "pass.raw")
        about = (self.base / "pass.raw").stat()
        import os
        os.utime(self.folder / "pass.raw", ns=(about.st_atime_ns, about.st_mtime_ns + 5_000_000_000))

    def carry(self):
        count = len(self.scan.windows)
        numbers = list(range(1, count + 1))
        joins.carry_settings(self.base, self.folder, numbers, numbers)
        self.scan = self.open()

    def left(self):
        return sorted(p.name for p in (self.folder / "OptiScan data" / "dust-marks").glob("carried-*"))

    def test_the_repair_of_the_same_picture_is_taken(self):
        self.carry()
        self.assertEqual(len(self.left()), 5)
        self.assertNotEqual(self.scan.frame_key(1, self.marks.settings(1)), self.old_key)  # another pass file: another key
        self.marks.frame(1)  # the page opens the frame: it is developed, and the repair is looked at
        self.assertEqual(self.left(), [])
        kept = self.marks.kept(1)
        self.assertEqual(kept["repaired"]["marks"], 1)
        self.assertEqual((self.folder / "OptiScan data" / "dust-marks" / "repaired-1.jpg").read_bytes(), self.before)
        s = self.marks.settings(1)
        self.assertIsNotNone(self.marks.kept_patch(1, s))  # the export lays the same patch in, the model is not asked
        self.marks.repair(1)
        self.assertEqual(self.calls, 1)
        self.assertTrue((self.base / "OptiScan data" / "dust-marks" / "repaired-1.jpg").exists())  # nothing was taken from the earlier scan

    def test_another_picture_does_not_take_it(self):
        self.carry()
        path = self.folder / "OptiScan data" / "dust-marks" / "carried-1.npy"
        words = np.load(path)
        words[0, 0, 0] ^= 1
        path.unlink()  # a link to the earlier scan's file: that one is not to be written into
        np.save(path, words)
        self.marks.frame(1)
        self.assertEqual(self.left(), [])
        self.assertIsNone(self.marks.kept(1)["repaired"])
        self.assertIsNone(self.marks.kept_patch(1, self.marks.settings(1)))
        self.assertEqual(len(self.marks.kept(1)["marks"]), 1)  # the marks are there for Repair

    def test_other_marks_do_not_take_it(self):
        self.carry()
        self.marks.put(1, {"marks": [bed.MARK, bed.FAR]})
        self.marks.frame(1)
        self.assertEqual(self.left(), [])
        self.assertIsNone(self.marks.kept_patch(1, self.marks.settings(1)))

    def test_a_frame_that_was_not_repaired_carries_nothing(self):
        doc = json.loads((self.base / "OptiScan data" / "dust-marks" / "marks.json").read_text())
        del doc["frames"]["1"]["repaired"]
        (self.base / "OptiScan data" / "dust-marks" / "marks.json").write_text(json.dumps(doc))
        self.carry()
        self.assertEqual(self.left(), [])

    def test_a_frame_scanned_again_carries_nothing(self):
        count = len(self.scan.windows)
        numbers = list(range(1, count + 1))
        joins.carry_settings(self.base, self.folder, numbers, numbers, {1})
        self.assertFalse((self.folder / "OptiScan data" / "dust-marks").exists() and self.left())


if __name__ == "__main__":
    unittest.main()
