"""Repair of all frames in one go (app/dust.py Marks.repair_all, "All frames" of the Dust page): which frames it goes
through, that each comes out as from its own Repair, and what a stop, a failure or a new opening of the scan leaves."""

import json
import re
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import test_dustexport as bed  # noqa: E402  (the made-up pass and the scan opened on it)

WAIT = 60


class AllFrames(bed.Bed):
    def ask(self, method, *parts):
        h = bed.Handler()
        dust.route(h, method, list(parts), self.scan)
        return h.sent

    def run_all(self):
        """POST repair, and the job when it has ended."""
        status, got = self.ask("POST", "repair")
        self.assertEqual(status, 200, got)
        until = time.time() + WAIT
        while self.marks.job["running"] and time.time() < until:
            time.sleep(0.01)
        self.assertFalse(self.marks.job["running"])
        return got["started"], self.ask("GET", "repair")[1]

    def waiting(self):
        return self.ask("GET", "info")[1]["waiting"]

    def test_every_marked_frame_is_repaired_as_by_its_own_repair(self):
        marks = self.marks
        for n in (1, 3):
            marks.put(n, {"marks": [bed.MARK, bed.FAR]})
        marks.repair(1)
        alone = self.patch(1), (marks.out / "repaired-1.jpg").read_bytes()
        (marks.out / "patch-1.npz").unlink()
        (marks.out / "repaired-1.jpg").unlink()
        self.assertEqual(self.waiting(), [1, 3])
        started, job = self.run_all()
        self.assertEqual((started, job["repaired"], job["empty"], job["failed"], job["error"]), ([1, 3], [1, 3], [], [], None))
        self.assertTrue(all(np.array_equal(a, b) for a, b in zip(self.patch(1), alone[0])))
        self.assertEqual((marks.out / "repaired-1.jpg").read_bytes(), alone[1])
        self.assertTrue(marks.kept(3)["repaired"]["current"])
        self.assertEqual(self.waiting(), [])

    def test_a_frame_that_is_repaired_is_left_alone_until_its_marks_change(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})
        marks.put(2, {"marks": [bed.FAR]})
        self.run_all()
        self.assertEqual(self.ask("POST", "repair")[0], 400)  # nothing is left
        h = bed.Handler({"marks": [bed.FAR, bed.MARK]})
        dust.route(h, "PUT", ["marks", "2"], self.scan)
        self.assertEqual(h.sent, (200, {"kept": 2, "waits": True}))
        self.assertEqual(self.waiting(), [2])
        calls = self.calls
        self.assertEqual(self.run_all()[0], [2])
        self.assertGreater(self.calls, calls)
        h = bed.Handler({"marks": []})
        dust.route(h, "PUT", ["marks", "2"], self.scan)
        self.assertFalse(h.sent[1]["waits"])

    def test_a_job_of_one_frame_says_nothing_of_a_queue(self):
        for n in (1, 2):
            self.marks.put(n, {"marks": [bed.MARK]})
        self.run_all()
        with mock.patch.object(dust.threading, "Thread"):
            self.assertTrue(self.marks.start_repair(1))
            self.assertEqual(self.ask("POST", "repair")[0], 400)
            self.marks.put(1, {"marks": [bed.FAR]})
            self.assertEqual(self.ask("POST", "repair")[0], 409)  # one runs
        self.assertEqual([self.marks.job[k] for k in ("queue", "turn", "repaired", "empty", "failed")], [[], 0, [], [], []])

    def test_a_stop_ends_the_run_and_the_frames_before_stay_repaired(self):
        marks, real = self.marks, self.marks.fill
        for n in (1, 2, 3):
            marks.put(n, {"marks": [bed.MARK, bed.FAR]})
        marks.fill = lambda tile, hidden: (marks.job["frame"] == 2 and marks.stop(), real(tile, hidden))[1]
        _, job = self.run_all()
        self.assertEqual((job["stopped"], job["repaired"], job["frame"], job["turn"], job["error"]), (True, [1], 2, 1, None))
        self.assertTrue(marks.is_repaired(1))
        self.assertFalse((marks.out / "repaired-2.jpg").exists() or (marks.out / "repaired-3.jpg").exists())
        marks.fill = real
        self.assertEqual(self.run_all()[0], [2, 3])

    def test_a_frame_that_fails_is_named_and_the_others_go_on(self):
        marks, real = self.marks, self.marks.fill
        for n in (1, 2, 3):
            marks.put(n, {"marks": [bed.MARK]})

        def fill(tile, hidden):
            if marks.job["frame"] == 2:
                raise ValueError("broken here")
            return real(tile, hidden)

        marks.fill = fill
        with mock.patch("traceback.print_exc"):
            _, job = self.run_all()
        self.assertEqual((job["repaired"], job["failed"], job["error"]), ([1, 3], [{"frame": 2, "why": "broken here"}], None))
        self.assertEqual(self.waiting(), [2])

    def test_without_the_model_no_frame_is_developed_for_nothing(self):
        for n in (1, 2):
            self.marks.put(n, {"marks": [bed.MARK]})
        self.marks.fill = None
        self.lama.side_effect = dust.NotRepaired("no model")
        with mock.patch("traceback.print_exc"), mock.patch.object(dust.Marks, "words", side_effect=AssertionError("developed")):
            _, job = self.run_all()
        self.assertEqual((job["error"], job["repaired"], job["failed"]), ("NotRepaired: no model", [], []))

    def test_the_infrared_of_frames_nobody_opened_is_looked_through_first(self):
        marks = self.marks
        found = {1: [{**bed.MARK, "ir": True}], 2: []}
        with mock.patch.object(dust.Marks, "has_infrared", return_value=True), mock.patch.object(dust.Marks, "infrared_on", return_value=True), \
             mock.patch.object(dust.Marks, "infrared_found", side_effect=lambda n, s=None: found.get(n, [bed.FAR])) as looked:
            marks.put(3, {"marks": [bed.MARK]})
            self.assertEqual(self.waiting()[:3], [1, 2, 3])
            _, job = self.run_all()
            self.assertEqual((job["repaired"][:2], job["empty"], job["failed"]), ([1, 3], [2], []))
            self.assertEqual(len(marks.entry(3)["marks"]), 2)  # the hand mark and what the infrared showed
            self.assertEqual(self.waiting(), [])
            times = looked.call_count
            marks.put(1, {"marks": []})  # rubbed out: not looked for again
            self.assertEqual(self.ask("POST", "repair")[0], 400)
            self.assertEqual(looked.call_count, times)

    def test_black_and_white_film_and_infrared_switched_off_wait_for_nothing(self):
        with mock.patch.object(dust.Marks, "has_infrared", return_value=True), mock.patch.object(dust.Marks, "infrared_on", return_value=True) as on:
            self.assertTrue(self.waiting())
            on.return_value = False
            self.assertEqual(self.waiting(), [])
            on.return_value = True
            with mock.patch.object(type(self.scan), "bw", new_callable=mock.PropertyMock, return_value=True):
                self.assertEqual(self.waiting(), [])

    def test_the_scan_opened_again_meanwhile_and_a_window_that_is_gone(self):
        """The editor makes its scan anew while the run goes on: the next frames are those of the scan made last, known by
        their windows whatever numbers they have now."""
        first, real = self.marks, self.marks.fill
        windows = [tuple(int(v) for v in w) for w in self.scan.windows]
        for n in (1, 2, 3):
            first.put(n, {"marks": [bed.MARK]})

        def fill(tile, hidden):
            if self.calls == 0:
                self.scan.put_cut([list(windows[0]), list(windows[2])], None)  # frame 2 taken out: 3 is the second now
                self.scan = self.open()
            return real(tile, hidden)

        first.fill = fill
        _, job = self.run_all()
        self.assertIsNot(self.marks, first)
        self.assertEqual((job["repaired"], [v["frame"] for v in job["failed"]]), ([1, 2], [2]))
        self.assertEqual(tuple(int(v) for v in self.marks.scan.windows[1]), windows[2])
        self.assertTrue(self.marks.is_repaired(2))
        self.assertEqual(len(json.loads(self.marks.file.read_text())["frames"]), 2)

    def test_the_export_takes_what_the_run_repaired(self):
        self.marks.put(1, {"marks": [bed.MARK]})
        self.run_all()
        calls = self.calls
        self.export("tiff", 1)
        self.assertEqual((self.scan.export_dust, self.calls), ({"repaired": [1], "unrepaired": []}, calls))


class Page(unittest.TestCase):
    """The text of the page's script."""

    def test_all_frames_waits_for_the_last_saving_and_locks_the_other_buttons(self):
        page = (ROOT / "app" / "static" / "dust.html").read_text(encoding="utf-8")
        body = re.search(r"async function repairAll\(\) \{(.*?)\n(?://|async)", page, re.S).group(1)
        self.assertLess(body.index("lock(true)"), body.index("await sending"))
        self.assertLess(body.index("await sending"), body.index("fetch(ours('repair'), { method: 'POST' })"))
        self.assertIn("$('repair').disabled = $('repair-all').disabled = $('redo-ir').disabled = v", page)
        refresh = page[page.index("async function refresh()"):page.index("const lab = ")]
        self.assertNotIn("'keys'", refresh)  # by them the page sees that a frame was developed anew


if __name__ == "__main__":
    unittest.main()
