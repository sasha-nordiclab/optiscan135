"""The dust marks are not lost: a scan opened again while a repair runs keeps one record of marks (app/scans/dust.py
marks_of), a repair of a frame cut anew meanwhile writes nothing, the marks of a heavily painted frame fit a request
(app/server.py), the Dust page says when they were not kept, and it opens on the frame chosen in Edit."""

import io
import json
import unittest
import unittest.mock
from pathlib import Path

import numpy as np

from app import server
from app.scans import dust, openscan
from tests.editor import test_dustexport as bed  # the made-up pass and the scan opened on it

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "static"
OTHER = {"kind": "dust", "r": 4, "points": [[30, 40]]}


class OpenedAgain(bed.Bed):
    def test_one_record_for_a_folder_whatever_scan_is_made_of_it(self):
        first = self.marks
        first.put(1, {"marks": [bed.MARK]})
        old, self.scan = self.scan, self.open()
        self.assertIsNot(self.marks, first)  # of the new scan
        self.assertIs(self.marks.data, first.data)
        self.assertIs(self.marks.lock, first.lock)
        self.assertIs(self.marks.job, first.job)
        self.assertIs(dust.marks_of(old), first)  # an export that still runs on the scan before keeps its own
        self.assertIs(dust.marks_of(self.scan), self.marks)  # and does not take the place of the scan made last
        self.marks.put(2, {"marks": [OTHER]})
        self.assertEqual(len(first.kept(2)["marks"]), 1)

    def test_a_running_job_is_seen_after_the_scan_is_opened_again(self):
        first = self.marks
        first.job["running"] = True
        self.scan = self.open()
        h = bed.Handler()
        dust.route(h, "GET", ["repair"], self.scan)
        self.assertTrue(h.sent[1]["running"])
        self.assertFalse(self.marks.start_repair(1))  # and no second one beside it
        first.job["running"] = False
        with unittest.mock.patch.object(dust.threading, "Thread"):
            self.assertTrue(self.marks.start_repair(1))
        self.assertIs(self.marks.job, first.job)  # a job started later is the one the earlier Marks see too
        self.assertTrue(first.job["running"])

    def test_marks_of_another_folder_are_let_go_unless_their_job_runs(self):
        first = self.marks
        other = self.scans / "other"
        other.mkdir()
        (other / "pass.raw").write_bytes(bed.dusty_pass())
        scan = openscan.Scan(other, False)
        scan.load()
        dust.marks_of(scan)
        self.scan = self.open()
        self.assertIsNot(self.marks.data, first.data)  # nothing ran: read again from the file
        running = self.marks
        running.job["running"] = True
        dust.marks_of(scan)
        self.scan = self.open()
        self.assertIs(self.marks.data, running.data)

    def test_a_repair_that_ends_after_the_scan_was_opened_again_keeps_what_was_marked_meanwhile(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})

        def fill(tile, hidden):  # while the repair runs: the scan is opened again and another frame is marked
            if self.calls == 0:
                self.scan = self.open()
                dust.route(bed.Handler({"marks": [OTHER]}), "PUT", ["marks", "2"], self.scan)
                dust.marks_of(self.scan).fill = fill
            return self.fill(tile, hidden)

        marks.fill = fill
        marks.repair(1)
        self.assertGreater(self.calls, 0)
        doc = self.kept_file()
        self.assertEqual(doc["frames"]["2"]["marks"][0]["points"], [[30.0, 40.0]])
        self.assertEqual(doc["frames"]["1"]["repaired"]["marks"], 1)
        self.assertTrue(self.marks.is_repaired(1))
        dust.route(bed.Handler({"marks": [OTHER, OTHER]}), "PUT", ["marks", "2"], self.scan)  # the next save keeps the repair
        self.assertIn("repaired", self.kept_file()["frames"]["1"])


class WhatWasRepaired(bed.Bed):
    """The page counted the marks of a repair and took the first so many for the repaired ones: a mark rubbed out and another
    made left the count as it was, and the new mark was called repaired (review of 2026-12-24)."""

    def test_the_record_of_a_repair_names_its_marks_and_the_page_is_told_when_they_are_others(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})
        marks.repair(1)
        s = marks.settings(1)
        self.assertEqual(self.kept_file()["frames"]["1"]["repaired"]["of"], marks.patch_key(1, s)[1])
        self.assertIs(marks.kept(1)["repaired"]["current"], True)
        marks.put(1, {"marks": [{**bed.MARK, "points": [[p[0] + 40, p[1]] for p in bed.MARK["points"]]}]})  # one rubbed out, one made: as many as before
        self.assertIs(marks.kept(1)["repaired"]["current"], False)
        marks.put(1, {"marks": [bed.MARK]})
        self.assertIs(marks.kept(1)["repaired"]["current"], True)

    def test_a_piece_repaired_alone_leaves_the_marks_of_the_others_waiting(self):
        """"Repair this piece" (the author, 2026-12-31): the marks in it and those repaired before, no others; the export does them all."""
        marks, box = self.marks, lambda m: [m["points"][0][0] - 1, m["points"][0][1] - 1, m["points"][0][0] + 1, m["points"][0][1] + 1]
        marks.put(1, {"marks": [bed.MARK, OTHER]})
        for wrong, why in (([0, 0, 1, 1], "nothing is marked in this piece"), ([1, 2], "a piece is [x0, y0, x1, y1]")):
            h = bed.Handler({"box": wrong})
            dust.route(h, "POST", ["repair", "1"], self.scan)
            self.assertEqual(h.sent, (400, {"error": why}))
        marks.repair(1, box(OTHER))
        done = marks.kept(1)["repaired"]
        self.assertEqual((done["marks"], done["which"], done["current"]), (1, [1], False))
        self.assertTrue(marks.waits(1))
        s = marks.settings(1)
        self.assertIsNone(marks.kept_patch(1, s))  # not taken by the export for the repair of the frame
        marks.put(1, {"marks": [bed.MARK, OTHER, {**OTHER, "points": [[60, 90]]}]})
        marks.repair(1, box(bed.MARK))
        done = marks.kept(1)["repaired"]
        self.assertEqual((done["which"], done["current"]), ([0, 1], False))  # the piece before stays repaired
        marks.put(1, {"marks": [bed.MARK, OTHER]})  # the mark never repaired is rubbed out: nothing waits
        self.assertIs(marks.kept(1)["repaired"]["current"], True)
        self.assertFalse(marks.waits(1))

    def test_an_infrared_mark_is_another_mark_to_the_repair(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})
        s = marks.settings(1)
        plain = marks.patch_key(1, s)[1]
        marks.put(1, {"marks": [{**bed.MARK, "ir": True}]})
        self.assertNotEqual(marks.patch_key(1, s)[1], plain)
        self.assertEqual(marks.patch_key(1, s)[0][0].get("ir"), True)

    def test_a_kept_patch_does_not_wait_for_the_repair_of_another_frame(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})
        marks.repair(1)
        s = marks.settings(1)
        self.assertTrue(marks.mending.acquire(timeout=1))  # as while another frame is repaired
        try:
            waited = []
            p = marks.patch(1, s, lambda: self.fail("developed again"), waiting=lambda: waited.append(1))
        finally:
            marks.mending.release()
        self.assertFalse(p["made"])
        self.assertEqual(waited, [])

    def test_a_mark_that_is_no_place_in_a_frame_is_refused(self):
        marks = self.marks
        for bad in ({**bed.MARK, "r": float("nan")}, {**bed.MARK, "points": [[float("inf"), 3]]}):
            with self.assertRaises(ValueError):
                marks.put(1, {"marks": [bad]})
        marks.put(1, {"marks": [{**bed.MARK, "r": -3}, {**bed.MARK, "r": 5000}]})
        self.assertEqual([m["r"] for m in self.kept_file()["frames"]["1"]["marks"]], [0.5, 200.0])

    def test_marks_kept_from_redo_count_as_the_search_of_this_cut(self):
        """Redo while Infrared capture was off (or on black and white film) left no note of the search: with the capture on
        again the next opening put every infrared mark back, the ones a person had rubbed out too."""
        marks = self.marks
        marks.put(1, {"marks": [{**bed.MARK, "ir": True}], "redone": True})
        self.assertTrue(marks.infrared_done(1))
        self.assertEqual(self.kept_file()["frames"]["1"]["infrared"]["places"], 1)
        marks.put(2, {"marks": [{**bed.MARK, "ir": True}]})
        self.assertFalse(marks.infrared_done(2))


class CutMeanwhile(bed.Bed):
    def cut(self):
        a = self.scan.windows[0]
        self.scan.put_cut([[a[0] + 20, a[1] - 20, a[2], a[3]]] + [list(w) for w in self.scan.windows[1:]], list(range(1, 7)))
        self.scan = self.open()

    def test_a_frame_cut_anew_while_it_is_repaired_gets_no_repair(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})

        def fill(tile, hidden):
            if self.calls == 0:
                self.cut()
            return self.fill(tile, hidden)

        marks.fill = fill
        with self.assertRaises(dust.NotRepaired):
            marks.repair(1)
        self.assertFalse((marks.out / "repaired-1.jpg").exists())
        self.assertFalse((marks.out / "repaired-1.tif").exists())
        self.assertNotIn("repaired", self.kept_file()["frames"]["1"])
        self.assertIsNone(self.marks.kept_patch(1, self.marks.settings(1)))  # what was made is not the patch of the new cut

    def test_the_job_says_that_the_repair_was_not_made(self):
        marks = self.marks
        marks.put(1, {"marks": [bed.MARK]})

        def fill(tile, hidden):
            if self.calls == 0:
                self.cut()
            return self.fill(tile, hidden)

        marks.fill = fill
        marks.job["running"] = True
        marks._run("repair", 1)
        self.assertFalse(marks.job["running"])
        self.assertIn("press Repair again", marks.job["error"])


class Body(unittest.TestCase):
    """server.Handler.body: how much a request may carry."""

    def handler(self, method, path, length, body=b""):
        h = object.__new__(server.Handler)
        h.command, h.path, h.headers, h.rfile = method, path, {"Content-Length": str(length)}, io.BytesIO(body)
        return h

    def test_the_marks_of_a_heavily_painted_frame_fit(self):
        rng = np.random.default_rng(1)
        points = rng.uniform(0, 15000, (60000, 2)).tolist()  # unrounded, as the page sends them
        body = json.dumps({"marks": [{"kind": "scratch", "r": 6, "points": points}], "checked": [], "review": []}).encode()
        self.assertGreater(len(body), server.BODY_LIMIT)
        got = self.handler("PUT", "/api/dust/marks/3", len(body), body).body()
        self.assertEqual(len(got["marks"][0]["points"]), 60000)

    def test_the_marks_are_bounded_and_other_requests_keep_their_limit(self):
        with self.assertRaises(server.BodyTooLarge):
            self.handler("PUT", "/api/dust/marks/3", server.MARKS_LIMIT + 1).body()
        for method, path in (("POST", "/api/dust/marks/3"), ("PUT", "/api/frame/3/settings"), ("POST", "/api/open"), ("POST", "/api/dust/repair/3")):
            with self.assertRaises(server.BodyTooLarge):
                self.handler(method, path, server.BODY_LIMIT + 1).body()


class Page(unittest.TestCase):
    """The text of the page's scripts."""

    def test_the_dust_page_looks_at_the_answer_of_a_save(self):
        page = (STATIC / "dust.html").read_text(encoding="utf-8")
        save = page[page.index("function save(more)"):page.index("function undo()")]
        self.assertIn(".catch(() => null)", save)  # no answer at all
        self.assertIn("ok = !!r && r.ok", save)
        self.assertIn("if (ok) { info.marked[n] = w.m; info.checked[n] = w.k; cards(); }", save)  # the card does not count marks that were not kept
        self.assertIn("NOT saved", save)
        self.assertIn("note = unsaved", save)  # said where the page says the rest
        self.assertIn("(note ? note + '   ' : '')", page)
        self.assertIn("function change(m, k, v)", page)
        change = page[page.index("function change(m, k, v)"):page.index("function save(more)")]
        self.assertIn("save();", change)  # the next change sends all the marks of the frame again

    def test_the_dust_page_sends_one_save_at_a_time_and_repair_waits_for_it(self):
        """Two savings on their way together could reach the editor in the other order and leave it with the older marks
        (review of 2026-12-24): one PUT at a time, of a frame only its last change, and Repair asks after the last one."""
        page = (STATIC / "dust.html").read_text(encoding="utf-8")
        save = page[page.index("function save(more)"):page.index("function undo()")]
        self.assertIn("waiting.set(frame,", save)
        self.assertIn("return sending ??= send();", save)
        self.assertIn("while (waiting.size)", save)
        repair = page[page.index("async function repair(box)"):page.index("async function follow(")]
        self.assertLess(repair.index("await sending;"), repair.index("fetch(ours('repair/' + n)"))

    def test_dust_opens_on_the_frame_of_the_scan_not_on_its_number_on_the_film(self):
        tabs = (STATIC / "shared/tabs.js").read_text(encoding="utf-8")
        line = next(v for v in tabs.splitlines() if "dust.src = " in v)
        self.assertIn("on.dataset.n", line)
        self.assertNotIn("textContent", line)
        self.assertIn('document.querySelector("#filmstrip .card.on")', tabs)
        main = (STATIC / "edit/main.js").read_text(encoding="utf-8")
        self.assertIn("card.dataset.n = f.number", main)  # what the card carries
        page = (STATIC / "dust.html").read_text(encoding="utf-8")
        self.assertIn("open(Math.min(Math.max(want, 1), info.frames))", page)  # read as the number of the frame in the scan


if __name__ == "__main__":
    unittest.main()
