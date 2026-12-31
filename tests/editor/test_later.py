"""Scanning goes on while the person works: what is changed on the scan on screen after the next one of the film was made goes
into that one (app/scanning/later.py), and the scans that are only earlier copies are told and removed (app/scans/room.py). A simulated
driver, no scanner."""

import json
import os
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.scanning import joins, scanner
from app.scans import room
from optiscan.film import frames
from optiscan.plustek.sequences import framescan
from tests.editor import test_frames_kept as kept_tests  # the module: its tests are not run twice
from tests.editor.test_scanner import Base as _Base, wait


def put(folder: Path, file: str, doc) -> None:
    path = folder / file
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(doc))
    os.utime(path, ns=(time.time_ns() + 10**9,) * 2)  # surely after the scan was made, whatever the clock of the disk counts in


def edits(folder: Path) -> dict:
    return json.loads((folder / "edit.json").read_text())["frames"]


class Film(_Base):
    FRAMES = kept_tests.Chain.FRAMES

    def setUp(self):
        super().setUp()
        patcher = mock.patch.multiple(framescan, LEAST_FIRST_LINE=0, FAR_END_EARLY=0, CROSS_LEAST=24)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.station = self.simulated()
        self.station.plan = lambda folder: {"name": "preview", "frames": self.FRAMES}
        (self.scans / "preview").mkdir(parents=True)
        for button in (self.station.connect, self.station.start, self.station.load):
            button()
            wait(self.station)

    def scan(self, *exposures) -> Path:
        """A scan of the frames that have an exposure (0: left out)."""
        self.assertTrue(self.station.scan_frames({"name": "preview", "exposures": list(exposures), "mirror": False}))
        s = wait(self.station)
        self.assertIsNone(s["error"])
        time.sleep(1.1)  # the folders are named by the second
        return Path(s["last_scan"])


class Late(Film):
    def test_what_is_changed_after_the_next_scan_goes_into_it(self):
        first = self.scan(3, 0, 0)
        self.station.opened(first.name)
        self.assertIsNone(self.station.snapshot()["unopened"])
        put(first, "edit.json", {"frames": {"1": {"exposure": 1}}})
        second = self.scan(0, 2, 0)
        self.assertEqual(edits(second), {"1": {"exposure": 1}})
        self.assertEqual(self.station.snapshot()["unopened"], {"name": second.name, "frames": [2], "preview": False})
        put(first, "edit.json", {"frames": {"1": {"exposure": 2}}})
        third = self.scan(0, 0, 3)  # another one before the person looks: made of the second
        self.assertEqual(self.station.snapshot()["unopened"]["frames"], [2, 3])
        put(third, "edit.json", {"frames": {"1": {"exposure": 1}, "3": {"exposure": 9}}})
        self.assertEqual(self.station.bring_late(first), {second.name, third.name})
        self.assertEqual(edits(third), {"1": {"exposure": 2}, "3": {"exposure": 9}})
        self.assertEqual(self.station.bring_late(first), set())  # nothing new
        self.station.opened(third.name)
        put(first, "edit.json", {"frames": {"1": {"exposure": 5}}})  # opened again later: a scan of its own by then
        self.assertEqual(self.station.bring_late(first), set())

    def test_marks_removed_meanwhile_do_not_stay(self):
        first = self.scan(3, 0, 0)
        window = json.loads((first / "cut.json").read_text())["windows"][0]
        (first / "OptiScan data" / "dust-marks").mkdir(parents=True)
        put(first, "OptiScan data/dust-marks/marks.json", {"frames": {"1": {"window": window, "marks": ["a", "b"]}}})
        second = self.scan(0, 2, 0)
        kept = lambda: json.loads((second / "OptiScan data" / "dust-marks" / "marks.json").read_text())["frames"]  # noqa: E731
        self.assertEqual(kept()["1"]["marks"], ["a", "b"])
        put(first, "OptiScan data/dust-marks/marks.json", {"frames": {"1": {"window": window, "marks": ["b"]}}})
        self.station.bring_late(first)
        self.assertEqual(kept()["1"]["marks"], ["b"])
        put(first, "OptiScan data/dust-marks/marks.json", {"frames": {}})
        self.station.bring_late(first)
        self.assertFalse((second / "OptiScan data" / "dust-marks" / "marks.json").exists())

    def test_a_cut_changed_meanwhile(self):
        first = self.scan(3, 2, 0)
        a, b = json.loads((first / "cut.json").read_text())["windows"]
        second = self.scan(0, 0, 3)
        moved = [a[0] + 2, *a[1:]]
        put(first, "cut.json", {"windows": [moved, b]})
        self.station.bring_late(first)
        self.assertEqual(json.loads((second / "cut.json").read_text())["windows"][:2], [moved, b])
        self.assertEqual([f["window"] for f in json.loads((second / "scan.json").read_text())["frames"]][:2], [moved, b])
        # frame 1 taken out: the correction kept at place 1 is that of frame 2 now
        put(first, "cut.json", {"windows": [b]})
        put(first, "edit.json", {"frames": {"1": {"exposure": 7}}})
        self.station.bring_late(first)
        self.assertNotIn("not taken over", " ".join(self.station.snapshot()["log"]))
        self.assertEqual(edits(second), {"2": {"exposure": 7}})

    def test_a_new_strip_forgets(self):
        first = self.scan(3, 0, 0)
        self.station.new_strip()
        self.assertIsNone(self.station.snapshot()["unopened"])
        self.assertEqual(self.station.bring_late(first), set())


class Copies(Film):
    def test_an_earlier_scan_is_a_copy_only_while_it_holds_nothing_of_its_own(self):
        first, second = self.scan(3, 0, 0), self.scan(0, 2, 0)
        self.assertEqual(room.copies(self.scans), [(first, second)])
        self.assertEqual(room.copies(self.scans, keep={first.name}), [])
        self.assertLessEqual({second.name}, self.station.in_use())
        put(first, "edit.json", {"frames": {"1": {"exposure": 4}}})
        self.assertEqual(room.copies(self.scans), [])  # a correction the second does not have
        self.station.bring_late(first)
        self.assertEqual(room.copies(self.scans), [(first, second)])

    def test_a_frame_scanned_again_is_not_a_copy(self):
        first = self.scan(3, 0, 0)
        second = self.scan(2, 0, 0)
        data = np.memmap(second / "pass.raw", dtype="<u2", mode="r+")
        data[125 * frames.WIDTH * 3 + 5000] ^= 1  # other pixels, as a scanner gives
        data.flush()
        self.assertEqual(room.copies(self.scans, every=True), [])
        self.assertEqual(room.remove(self.scans, [first.name]), [])
        self.assertTrue(first.is_dir())

    def test_a_frame_beside_a_new_one_stays_to_its_edge(self):
        # the pass of frame 2 begins on the last lines of the window of frame 1
        wide = [{**self.FRAMES[0], "window": [110, 205, 900, 4400], "lines": 110}, *self.FRAMES[1:]]
        self.station.plan = lambda folder: {"name": "preview", "frames": wide}
        first, second = self.scan(3, 0, 0), self.scan(0, 2, 0)
        a, b = (np.fromfile(d / "pass.raw", dtype="<u2").reshape(-1, frames.pass_width(d / "pass.raw"), 3) for d in (first, second))
        self.assertTrue(np.array_equal(a[110:205], b[110:205]))
        self.assertFalse(np.array_equal(a[210:250], b[210:250]))
        self.assertEqual(joins.staying([[0, 10, 0, 5], [20, 30, 0, 5]], [[8, 22, 0, 5]]), [(0, 8), (22, 30)])
        self.assertEqual(room.copies(self.scans, every=True), [(first, second)])

    def test_only_what_is_named_goes_and_never_the_last(self):
        first, second, third = self.scan(3, 0, 0), self.scan(0, 2, 0), self.scan(0, 0, 3)
        self.assertEqual([c["name"] for c in room.listed(self.scans)], [first.name, second.name])
        self.assertEqual(room.remove(self.scans, [first.name, third.name, "../scans", "preview"]), [first.name])
        self.assertEqual([p.is_dir() for p in (first, second, third)], [False, True, True])

    def test_exports_inside_keep_it(self):
        self.scan(3, 0, 0)
        self.scan(0, 2, 0)
        with mock.patch.object(room, "exports_inside", return_value=True):
            self.assertEqual(room.copies(self.scans), [])

    def test_the_room(self):
        disk = room.disk(self.scans / "not there yet")
        self.assertGreater(disk["total"], disk["free"])
        with mock.patch.object(room.shutil, "disk_usage", return_value=mock.Mock(free=room.LOW - 1, total=10**12)):
            self.assertTrue(room.disk(self.scans)["low"])

    def test_no_room_for_the_copy_is_told_before_the_scanner_moves(self):
        self.scan(3, 0, 0)
        with mock.patch.object(scanner.sys, "platform", "win32"), mock.patch.object(scanner, "room_problem", return_value="not enough room"):
            self.station.scan_frames({"name": "preview", "exposures": [0, 2, 0], "mirror": False})
            s = wait(self.station)
        self.assertEqual(s["error"]["kind"], "refused")
        self.assertIn("Not enough room", s["error"]["text"])


if __name__ == "__main__":
    unittest.main()
