"""The dust marks of a frame: what is replaced under a mark."""

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import dust  # noqa: E402
import joins  # noqa: E402


def film(h=200, w=260, seed=1):
    """A negative of even film with grain, and one speck that takes a third of the light in every colour."""
    rng = np.random.default_rng(seed)
    picture = (20000 * (1 + 0.02 * rng.normal(size=(h, w, 3)))).astype(np.float32)
    picture[98:103, 118:123] *= 0.67
    return picture


class Defects(unittest.TestCase):
    def test_only_what_stands_out_under_a_mark_is_replaced(self):
        positive = np.full((120, 120, 3), 0.3, dtype=np.float32)
        positive[58:62, 58:62] = 0.9
        mask = dust.defects(positive, [{"kind": "dust", "r": 12, "points": [[60, 60]]}])
        self.assertTrue(mask[59, 60])
        self.assertFalse(mask[60, 70])  # under the brush, but film like the film around
        self.assertLess(mask.sum(), 100)

    def test_a_long_scratch_is_replaced_where_it_is_faint_too(self):
        """One threshold for the whole mark left its faint parts standing (issue 5, 2026-12-23)."""
        positive = np.random.default_rng(1).normal(0.3, 0.004, (1200, 120, 3)).astype(np.float32)
        positive[:600, 58:62] += 0.5                  # strong over one half of the frame,
        positive[600:, 58:62] += 0.05                 # faint over the other
        mask = dust.defects(positive, [{"kind": "scratch", "r": 10, "points": [[60, 0], [60, 1199]]}])
        self.assertGreater(mask[700:1150, 58:62].mean(), 0.95)
        self.assertLess(mask[700:1150, 50:54].mean(), 0.1)  # and not the film beside it

    def test_a_wide_brush_leaves_no_holes_in_a_long_scratch(self):
        rng = np.random.default_rng(1)
        y, x = np.mgrid[0:200, 0:900]
        film = 0.4 + 0.1 * np.sin(x / 9) * np.sin(y / 7) + rng.normal(0, 0.01, x.shape)
        hair = np.abs(y - (60 + x * 0.08)) <= 2
        picture = np.repeat(np.where(hair, film + 0.3, film)[..., None], 3, axis=2).astype(np.float32)
        for r in (12, 15, 20):
            with np.errstate(invalid="raise"):
                mask = dust.defects(picture, [{"kind": "scratch", "r": r, "points": [[0, 60], [899, 60 + 899 * 0.08]]}])
            self.assertGreater(mask[hair].mean(), 0.995, r)

    def test_a_mark_on_even_film_takes_the_whole_brush(self):
        positive = np.full((120, 120, 3), 0.3, dtype=np.float32)
        mask = dust.defects(positive, [{"kind": "dust", "r": 5, "points": [[60, 60]]}])
        self.assertTrue(mask[60, 60])


class MarksFile(unittest.TestCase):
    class Scan:
        """What Marks asks of the editor's scan to say which frame its marks are of."""
        windows = [(0, 300, 0, 200)]
        mirror, dpi, width, labels = False, 3600, 5184, [1]

        def __init__(self, folder):
            self.dir = Path(folder)

        def settings(self, n):
            return {"rotation": 0}

        def look(self, s):
            return s

        def final_size(self, n, rotation):
            return (300, 200) if rotation % 180 == 0 else (200, 300)

    def test_no_folder_until_saved_and_damaged_file_kept(self):
        with tempfile.TemporaryDirectory() as t:
            marks = dust.Marks(self.Scan(t))
            self.assertFalse((Path(t) / "dust-marks").exists())
            marks.save()
            self.assertEqual(json.loads(marks.file.read_text()), {"frames": {}})
            marks.file.write_text("{broken")
            again = dust.Marks(self.Scan(t))
            self.assertEqual(again.data, {"frames": {}})
            self.assertEqual((marks.out / "marks.json.bak").read_text(), "{broken")


class RepairPicture(unittest.TestCase):
    """dust.repair_picture: the one repair of the Dust page and of the export, here with a fill that is not the model."""

    MARKS = [{"kind": "dust", "r": 8, "points": [[202, 102]]}, {"kind": "dust", "r": 8, "points": [[412, 272]]},
             {"kind": "scratch", "r": 5, "points": [[4, 6], [9, 7]]}]

    def setUp(self):
        for name, value in (("SIDE", 128), ("INNER", 16)):  # small pieces, so that a small frame takes several
            p = mock.patch.object(dust, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.calls = []

    def frame(self):
        frame = (0.4 + 0.01 * np.random.default_rng(3).normal(size=(290, 426, 3))).astype(np.float32)
        frame[100:104, 200:204] = 0.95
        frame[270:274, 410:414] = 0.95
        frame[5:8, 5:8] = 0.95
        return frame

    def flat(self, tile, hidden):
        self.calls.append(int(hidden.sum()))
        return np.where(hidden[..., None], np.float32(0.4), tile)

    def test_only_the_mask_changes_and_the_specks_go(self):
        frame, seen = self.frame(), []
        before = frame.copy()
        mask = dust.repair_picture(frame, self.MARKS, self.flat, 1, lambda done, total: seen.append((done, total)))
        self.assertEqual(mask.shape, frame.shape[:2])
        self.assertTrue(np.array_equal(frame[~mask], before[~mask]))
        self.assertFalse(np.array_equal(frame[mask], before[mask]))
        for speck in (frame[100:104, 200:204], frame[270:274, 410:414], frame[5:8, 5:8]):
            self.assertLess(float(speck.max()), 0.5)
        self.assertGreater(len(self.calls), 1)  # more than one piece
        self.assertEqual(seen[-1], (int(mask.sum()), int(mask.sum())))
        self.assertEqual(sorted(seen), seen)

    def test_the_same_seed_gives_the_same_picture(self):
        a, b, c = self.frame(), self.frame(), self.frame()
        dust.repair_picture(a, self.MARKS, self.flat, 4)
        dust.repair_picture(b, self.MARKS, self.flat, 4)
        dust.repair_picture(c, self.MARKS, self.flat, 5)
        self.assertTrue(np.array_equal(a, b))
        self.assertFalse(np.array_equal(a, c))  # the grain put on top is drawn from the seed

    def test_a_progress_that_raises_ends_the_work(self):
        class Stop(Exception):
            pass

        def stop(done, total):
            raise Stop

        with self.assertRaises(Stop):
            dust.repair_picture(self.frame(), self.MARKS, self.flat, 1, stop)
        self.assertEqual(len(self.calls), 1)

    def test_a_frame_smaller_than_a_piece_is_not_repaired(self):
        with mock.patch.object(dust, "SIDE", 512), self.assertRaisesRegex(dust.NotRepaired, "smaller"):
            dust.repair_picture(self.frame(), self.MARKS, self.flat)
        self.assertEqual(self.calls, [])
        self.assertTrue(issubclass(dust.Misfit, dust.NotRepaired))

    def test_no_model_and_no_onnxruntime_say_so(self):
        with mock.patch.object(dust, "_lama", None), mock.patch.object(dust, "MODEL", Path("/nonexistent/lama.onnx")):
            with self.assertRaisesRegex(dust.NotRepaired, "no model"):
                dust.lama()
        with tempfile.TemporaryDirectory() as t, mock.patch.object(dust, "_lama", None), \
                mock.patch.object(dust, "MODEL", Path(t) / "lama.onnx"), mock.patch.dict(sys.modules, {"onnxruntime": None}):
            (Path(t) / "lama.onnx").write_bytes(b"")
            with self.assertRaisesRegex(dust.NotRepaired, "onnxruntime"):
                dust.lama()


class Records(unittest.TestCase):
    class Scan(MarksFile.Scan):
        pass

    def test_a_new_record_says_which_frame_its_marks_are_of(self):
        with tempfile.TemporaryDirectory() as t:
            marks = dust.Marks(self.Scan(t))
            marks.put(1, {"marks": [
                {"kind": "dust", "r": 5, "points": [[10, 10]]},
                {"kind": "dust", "r": 5, "points": [[30, 10]], "ir": True}]})
            kept = marks.entry(1)["marks"]
            self.assertNotIn("ir", kept[0])
            self.assertEqual(kept[1]["ir"], True)
            # a new record says at once which frame its marks are of
            self.assertEqual({k: marks.entry(1)[k] for k in dust.GEOMETRY}, {"size": [300, 200], "mirror": False, "rotation": 0, "window": [0, 300, 0, 200]})


class InfraredMarks(unittest.TestCase):
    """Dust from the infrared picture of a 135i scan: put in as marks once, when the frame is first asked for."""

    WINDOW = (40, 340, 100, 300)  # lines 40..340, pixels 100..300: a frame of 300 x 200
    SPECK, HAIR = (150, 180), (220, 130)  # (line, pixel) of a speck, and of the first pixel of a hair of 60 lines

    class Scan(MarksFile.Scan):
        def __init__(self, folder, mirror=False, rotation=0):
            super().__init__(folder)
            self.windows, self.mirror, self.rotation = [InfraredMarks.WINDOW], mirror, rotation

        def settings(self, n):
            return {"rotation": self.rotation}

        def with_pass(self, work):
            return work(None, np.memmap(self.dir / "pass.raw", "<u2", "r").reshape(-1, self.width, 3))

    class Reply:
        def json(self, body, status=200):
            self.got = (status, body)

    def folder(self, t, infrared=True, prefs=None):
        """<t>/scan with a pass of 400 lines of even film, and its infrared picture with a speck and a hair."""
        scan = Path(t) / "scan"
        scan.mkdir()
        rng = np.random.default_rng(3)
        (rng.normal(20000, 200, (400 + 24, 5184, 3))).astype("<u2").tofile(scan / "pass.raw")
        if infrared:
            ir = rng.normal(50000, 400, (400 + 24, 5184))
            (y, x), (hy, hx) = self.SPECK, self.HAIR
            ir[y - 2:y + 3, x - 2:x + 3] *= 0.4
            ir[hy:hy + 60, hx:hx + 2] *= 0.4
            ir.astype("<u2").tofile(scan / "infrared.raw")
        if prefs is not None:
            (Path(t) / "editor.json").write_text(json.dumps(prefs))
        return scan

    def test_places_become_marks_of_the_frame_as_it_is_turned(self):
        shapes = [{"points": [[10.0, 20.0]], "r": 5.04, "pixels": 9}, {"points": [[30.0, 50.0], [30.0, 80.0]], "r": 4.0, "pixels": 60}]
        dot, stroke = dust.infrared_marks(shapes, self.WINDOW, 3600, 5184, False, 0)
        self.assertEqual(dot, {"kind": "dust", "r": 5.0, "points": [[20.5, 10.5]], "ir": True})  # x along the film, y across
        self.assertEqual(stroke, {"kind": "scratch", "r": 4.0, "points": [[50.5, 30.5], [80.5, 30.5]], "ir": True})
        mirrored = dust.infrared_marks(shapes, self.WINDOW, 3600, 5184, True, 0)[0]
        self.assertEqual(mirrored["points"], [[20.5, 189.5]])
        turned = dust.infrared_marks(shapes, self.WINDOW, 3600, 5184, False, 90)[0]
        self.assertEqual(turned["points"], [[189.5, 20.5]])

    def test_an_8200is_quick_infrared_is_read_with_levels_of_its_own(self):
        """A faint speck (6 % of the light): found where scan.json says the infrared pass was at 1200 dpi, else not."""
        with tempfile.TemporaryDirectory() as t:
            folder = self.folder(t)
            ir = np.fromfile(folder / "infrared.raw", "<u2").reshape(-1, 5184)
            ir[:] = 50000
            ir[148:153, 178:183] = 47000
            ir.tofile(folder / "infrared.raw")
            for entry, found in (({"number": 1}, 0), ({"number": 1, "infrared_dpi": 1200}, 1)):
                scan = self.Scan(folder)
                scan._listed = lambda entry=entry: [entry]
                self.assertEqual(len(dust.Marks(scan).infrared_found(1)), found)

    def test_the_marks_are_there_when_the_frame_is_first_asked_for_and_never_put_in_again(self):
        with tempfile.TemporaryDirectory() as t:
            marks = dust.Marks(self.Scan(self.folder(t)))
            self.assertTrue(marks.has_infrared())
            first = marks.kept(1)
            self.assertEqual(first["infrared"], len(first["marks"]))
            kinds = sorted(m["kind"] for m in first["marks"])
            self.assertEqual(kinds, ["dust", "scratch"])
            self.assertTrue(all(m["ir"] for m in first["marks"]))
            speck = next(m for m in first["marks"] if m["kind"] == "dust")
            self.assertAlmostEqual(speck["points"][0][0], self.SPECK[0] - 40 + 0.5, delta=1)
            self.assertAlmostEqual(speck["points"][0][1], self.SPECK[1] - 100 + 0.5, delta=1)
            hair = next(m for m in first["marks"] if m["kind"] == "scratch")
            self.assertGreater(max(p[0] for p in hair["points"]) - min(p[0] for p in hair["points"]), 50)
            # the person rubs the hair out and adds a mark; the page keeps what is left
            marks.put(1, {"marks": [speck, {"kind": "dust", "r": 4, "points": [[5, 5]]}]})
            self.assertEqual(marks.entry(1)["marks"][0]["ir"], True)
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                again = dust.Marks(self.Scan(marks.dir)).kept(1)  # the window opened another day
            self.assertNotIn("infrared", again)
            self.assertEqual([m["kind"] for m in again["marks"]], ["dust", "dust"])
            self.assertNotIn("ir", again["marks"][1])

    def test_a_frame_cut_anew_with_nothing_left_in_its_record_gets_the_marks_of_the_new_cut_once(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            marks = dust.Marks(scan)
            self.assertEqual(len(marks.kept(1)["marks"]), 2)
            marks.put(1, {"marks": []})  # the person rubbed everything out
            self.assertEqual(marks.kept(1)["marks"], [])  # the same cut: they stay out
            scan.windows = [(60, 360, 100, 300)]  # cut anew, 20 lines on
            again = marks.kept(1)
            self.assertEqual((again["infrared"], len(again["marks"])), (2, 2))
            self.assertNotIn("misfit", again)
            speck = next(m for m in again["marks"] if m["kind"] == "dust")
            self.assertAlmostEqual(speck["points"][0][0], self.SPECK[0] - 60 + 0.5, delta=1)  # where it is in the new cut
            self.assertEqual(marks.entry(1)["infrared"], {"places": 2, "window": [60, 360, 100, 300]})
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                self.assertNotIn("infrared", marks.kept(1))
                self.assertNotIn("infrared", dust.Marks(scan).kept(1))

    def test_a_record_from_before_the_window_was_named_is_of_its_own_window(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            marks = dust.Marks(scan)
            marks.kept(1)
            marks.put(1, {"marks": []})
            marks.entry(1)["infrared"] = {"places": 2}  # as it was written before 2026-12-18
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                self.assertNotIn("infrared", marks.kept(1))
            scan.windows = [(60, 360, 100, 300)]
            self.assertEqual(marks.kept(1)["infrared"], 2)

    def test_a_frame_cut_anew_with_marks_starts_over_with_the_infrared_marks_and_the_old_record_waits_aside(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            marks = dust.Marks(scan)
            first = marks.kept(1)
            speck = next(m for m in first["marks"] if m["kind"] == "dust")
            hand = {"kind": "dust", "r": 4.0, "points": [[5.0, 5.0]]}
            marks.put(1, {"marks": [speck, hand]})  # the hair rubbed out, a mark made by hand
            scan.windows = [(60, 360, 100, 300)]
            again = marks.kept(1)
            self.assertIn("cut anew", again["misfit"])
            self.assertEqual(again["infrared"], 2)
            self.assertEqual(sorted(m["kind"] for m in again["marks"]), ["dust", "scratch"])  # of the new cut, the hair too
            self.assertTrue(all(m.get("ir") for m in again["marks"]))  # the hand mark is a place of the old cut
            aside = marks.data["aside"]
            self.assertEqual((len(aside), aside[0]["window"], aside[0]["marks"]), (1, [40, 340, 100, 300], [speck, hand]))
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                once = marks.kept(1)
                self.assertEqual((len(once["marks"]), "misfit" in once, "infrared" in once), (2, False, False))
                scan.windows = [self.WINDOW]  # cut back: the old record returns as the person left it
                back = dust.Marks(scan).kept(1)
            self.assertEqual(back["marks"], [speck, hand])
            self.assertNotIn("infrared", back)

    def test_after_a_new_cut_only_what_was_not_looked_through_is_added_from_the_infrared(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            marks = dust.Marks(scan)
            speck = next(m for m in marks.kept(1)["marks"] if m["kind"] == "dust")
            marks.put(1, {"marks": [speck]})  # the hair rubbed out
            scan.windows = [(60, 330, 100, 300)]
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                smaller = dust.Marks(scan).kept(1)
            self.assertEqual([m["points"][0][0] for m in smaller["marks"]], [speck["points"][0][0] - 20])
            scan.windows = [(20, 400, 100, 300)]  # larger than ever: the new ends are looked through, the hair stays out
            found = [{"kind": "dust", "r": 3.0, "points": [[x, 50.0]], "ir": True} for x in (8.0, 150.0)]
            with mock.patch.object(dust.Marks, "infrared_found", return_value=found):
                larger = dust.Marks(scan).kept(1)
            self.assertEqual(sorted(m["points"][0][0] for m in larger["marks"]), [8.0, speck["points"][0][0] + 20])

    def test_a_long_scratch_is_marked_on_into_the_part_a_new_cut_adds(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            line = lambda a, b: [{"kind": "scratch", "r": 3.0, "points": [[float(a), 50.0], [float(b), 50.0]], "ir": True}]  # noqa: E731
            with mock.patch.object(dust.Marks, "infrared_found", return_value=line(0, 299)):
                self.assertEqual(len(dust.Marks(scan).kept(1)["marks"]), 1)
            scan.windows = [(20, 400, 100, 300)]
            with mock.patch.object(dust.Marks, "infrared_found", return_value=line(0, 379)):
                marks = dust.Marks(scan)
                got = marks.kept(1)["marks"]
            along = sorted((m["points"][0][0], m["points"][-1][0]) for m in got)
            self.assertEqual((along[0][0], along[-1][1], len(along)), (0.0, 379.0, 3))
            self.assertTrue(all(b[0] - a[1] <= 8 for a, b in zip(along, along[1:])), along)  # nothing left out, nothing twice
            self.assertTrue(all(b[0] > a[1] for a, b in zip(along, along[1:])), along)
            marks.put(1, {"marks": []})  # rubbed out: only what is new comes
            scan.windows = [(0, 400, 100, 300)]
            with mock.patch.object(dust.Marks, "infrared_found", return_value=line(0, 399)):
                got = dust.Marks(scan).kept(1)["marks"]
            self.assertEqual(len(got), 1)
            self.assertLess(got[0]["points"][-1][0], 20.1)

    def test_what_was_rubbed_out_stays_out_when_another_frame_takes_the_part_cut_off(self):
        for some in (True, False):
            with tempfile.TemporaryDirectory() as t:
                scan = self.Scan(self.folder(t))
                marks = dust.Marks(scan)
                hair = next(m for m in marks.kept(1)["marks"] if m["kind"] == "scratch")  # lines 220 to 280 of the pass
                marks.put(1, {"marks": [hair] if some else []})  # the speck at line 150 rubbed out, or both
                scan.windows = [(40, 120, 100, 300)]
                for end in (120, 110, 100):  # cut smaller and smaller: the record of the places searched does not grow
                    scan.windows = [(40, end, 100, 300)]
                    marks = dust.Marks(scan)
                    marks.kept(1)
                self.assertLessEqual(len(marks.data.get("aside", [])), 2)
                scan.windows = [(40, 100, 100, 300), (120, 340, 100, 300)]
                with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked again")):
                    got = dust.Marks(scan).kept(2)["marks"]
                self.assertEqual([m["kind"] for m in got], ["scratch"] if some else [])

    def test_a_frame_scanned_again_takes_no_marks_of_the_pass_before(self):
        """Two frames made one on the Cut table, then one of them scanned again (joins.carry_settings)."""
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            old = dust.Marks(scan)
            self.assertEqual(len(old.kept(1)["marks"]), 2)
            one, two = [40, 200, 100, 300], [200, 340, 100, 300]  # the speck in one, the hair in two
            new = Path(t) / "new"
            new.mkdir()
            for name in ("pass.raw", "infrared.raw"):
                (new / name).write_bytes((scan.dir / name).read_bytes())
            (new / "cut.json").write_text(json.dumps({"windows": [one, two]}))
            joins.carry_settings(scan.dir, new, [1, 2], [1, 2], {2})
            after = self.Scan(new)
            after.windows = [tuple(one), tuple(two)]
            marks = dust.Marks(after)
            self.assertEqual([m["kind"] for m in marks.entry(1)["marks"]], ["dust"])
            self.assertFalse(marks.entry(2).get("marks"))
            found = [{"kind": "dust", "r": 3.0, "points": [[30.0, 50.0]], "ir": True}]
            with mock.patch.object(dust.Marks, "infrared_found", return_value=found):
                self.assertEqual(marks.kept(2)["marks"], found)  # its own infrared was looked through
                self.assertNotIn("infrared", marks.kept(1))

    def test_marks_that_wait_go_along_when_a_frame_is_added(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            marks = dust.Marks(scan)
            marks.kept(1)
            scan.windows = [(40, 200, 100, 300)]
            self.assertEqual(len(dust.Marks(scan).kept(1)["marks"]), 1)
            new = Path(t) / "new"
            new.mkdir()
            (new / "cut.json").write_text(json.dumps({"windows": [[40, 200, 100, 300], [350, 390, 100, 300]]}))
            joins.carry_settings(scan.dir, new, [1], [1, 2], {2})
            after = self.Scan(new)
            after.windows = [self.WINDOW]
            self.assertEqual(sorted(m["kind"] for m in dust.Marks(after).entry(1)["marks"]), ["dust", "scratch"])

    def scanned_again(self, marks, t, windows, was, now, again):
        """The Marks of the scan made of that of `marks` with the films `again` scanned (once more)."""
        new = Path(t) / f"scan-{len(list(Path(t).iterdir()))}"
        new.mkdir()
        for name in ("pass.raw", "infrared.raw"):
            (new / name).write_bytes((marks.scan.dir / name).read_bytes())
        (new / "cut.json").write_text(json.dumps({"windows": [list(w) for w in windows]}))
        joins.carry_settings(marks.scan.dir, new, was, now, again)
        after = self.Scan(new)
        after.windows = [tuple(w) for w in windows]
        return dust.Marks(after)

    SPECKS = ((60, 150), (150, 150), (260, 155))  # (line, pixel) of the pass

    def looked(self, marks, n):
        """infrared_found of a film with SPECKS on it."""
        w = marks.geometry(n)["window"]
        return [{"kind": "dust", "r": 3.0, "points": [[line - w[0], p - w[2]]], "ir": True} for line, p in self.SPECKS if w[0] <= line < w[1]]

    def lines(self, marks, n):
        return sorted(round(m["points"][0][0]) + marks.scan.windows[n - 1][0] for m in marks.kept(n)["marks"])

    def test_every_speck_is_marked_once_whatever_was_cut_and_scanned_again(self):
        whole, part, rest = (40, 340, 100, 300), (40, 100, 100, 300), (100, 340, 100, 300)
        with mock.patch.object(dust.Marks, "infrared_found", lambda marks, n, s=None: self.looked(marks, n)):
            with self.subTest("cut smaller, scanned again, cut larger"), tempfile.TemporaryDirectory() as t:
                marks = dust.Marks(self.Scan(self.folder(t)))
                self.assertEqual(self.lines(marks, 1), [60, 150, 260])
                marks.scan.windows = [part]
                self.assertEqual(self.lines(dust.Marks(marks.scan), 1), [60])
                marks = self.scanned_again(marks, t, [part], [1], [1], {1})
                marks.scan.windows = [whole]
                self.assertEqual(self.lines(dust.Marks(marks.scan), 1), [60, 150, 260])
            with self.subTest("cut in two, one scanned again, made one"), tempfile.TemporaryDirectory() as t:
                marks = dust.Marks(self.Scan(self.folder(t)))
                marks.kept(1)
                marks.scan.windows = [part, rest]
                marks = dust.Marks(marks.scan)
                marks.kept(1)
                marks = self.scanned_again(marks, t, [part, rest], [1, 2], [1, 2], {2})
                marks.scan.windows = [whole]
                self.assertEqual(self.lines(dust.Marks(marks.scan), 1), [60, 150, 260])

    def test_marks_go_along_from_a_cut_with_more_frames_than_the_scan(self):
        a, b, c = (40, 100, 100, 300), (100, 200, 100, 300), (200, 340, 100, 300)
        spot = {"kind": "dust", "r": 4.0, "points": [[20.0, 50.0]]}
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t, prefs={"infrared": False}))
            scan.windows = [a, b, c]                 # film 1 cut in two, film 2 is the third
            marks = dust.Marks(scan)
            for n in (1, 2, 3):
                marks.put(n, {"marks": [spot]})
            after = self.scanned_again(marks, t, [(40, 200, 100, 300), c, (350, 390, 100, 300)], [1, 2], [1, 2, 3], {3})
            self.assertEqual([self.lines(after, n) for n in (1, 2, 3)], [[60, 120], [220], []])

    def test_what_is_marked_on_the_new_pass_is_not_taken_for_the_old_ones(self):
        one, two = (40, 220, 100, 300), (200, 340, 100, 300)     # they overlap
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t, prefs={"infrared": False}))
            scan.windows = [one, two]
            marks = dust.Marks(scan)
            marks.put(1, {"marks": [{"kind": "dust", "r": 4.0, "points": [[20.0, 50.0]]}, {"kind": "dust", "r": 4.0, "points": [[170.0, 50.0]]}]})
            marks = self.scanned_again(marks, t, [one, two], [1, 2], [1, 2], {2})
            self.assertEqual(self.lines(marks, 1), [60])         # the one at 210 was of the pass before
            marks.put(1, {"marks": marks.kept(1)["marks"] + [{"kind": "dust", "r": 4.0, "points": [[170.0, 50.0]]}]})
            marks.scan.windows = [(40, 219, 100, 300), two]
            self.assertEqual(self.lines(dust.Marks(marks.scan), 1), [60, 210])

    def test_what_was_rubbed_out_stays_out_of_a_frame_taken_out_and_put_back(self):
        one, two = (40, 200, 100, 300), (200, 340, 100, 300)
        with mock.patch.object(dust.Marks, "infrared_found", lambda marks, n, s=None: self.looked(marks, n)), tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            scan.windows = [one, two]
            marks = dust.Marks(scan)
            marks.kept(1), marks.kept(2)
            marks.put(1, {"marks": []})
            for windows in ([two], [one, two]):
                scan.windows = windows
                marks = dust.Marks(scan)
                got = [self.lines(marks, n) for n in range(1, len(windows) + 1)]
            self.assertEqual(got, [[], [260]])

    def test_a_frame_cut_anew_without_infrared_starts_over_as_before(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t, prefs={"infrared": False}))
            marks = dust.Marks(scan)
            marks.put(1, {"marks": [{"kind": "dust", "r": 4.0, "points": [[5.0, 5.0]]}]})
            scan.windows = [(60, 360, 100, 300)]
            again = marks.kept(1)
            self.assertEqual((again["marks"], "infrared" in again), ([], False))
            self.assertIn("cut anew", again["misfit"])
            self.assertEqual(len(marks.entry(1)["marks"]), 1)  # the record stays until something new is kept
            self.assertNotIn("aside", marks.data)

    def test_black_and_white_film_gets_no_infrared_marks_by_itself(self):
        # silver is dark in infrared like dust (docs/plan.md, 2026-12-18); chromogenic film cannot be told from it
        # yet, so for it the marks come on request
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            scan.bw, scan.ready = True, True
            marks = dust.marks_of(scan)
            with mock.patch.object(dust.Marks, "infrared_found", side_effect=AssertionError("looked")):
                got = marks.kept(1)
            self.assertEqual((got["marks"], got.get("infrared_bw"), "infrared" in got), ([], True, False))
            self.assertFalse(marks.out.exists())
            marks.infrared_redo(1)  # "Redo from infrared", asked for by the person
            reply = self.Reply()
            dust.route(reply, "GET", ["infrared", "1"], scan)
            self.assertEqual((reply.got[0], len(reply.got[1]["marks"])), (200, 2))
            scan.bw = False  # said to be colour film after all: put in at the next opening
            got = marks.kept(1)
            self.assertEqual((len(got["marks"]), got["infrared"], "infrared_bw" in got), (2, 2, False))

    def test_switched_off_in_the_settings_nothing_is_put_in(self):
        with tempfile.TemporaryDirectory() as t:
            marks = dust.Marks(self.Scan(self.folder(t, prefs={"infrared": False})))
            self.assertEqual(marks.kept(1)["marks"], [])
            self.assertNotIn("infrared", marks.entry(1))
            (Path(t) / "editor.json").write_text("{}")  # switched on again: put in at the next opening
            self.assertEqual(len(marks.kept(1)["marks"]), 2)

    def test_a_scan_without_an_infrared_picture_is_left_alone(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t, infrared=False))
            scan.ready = True
            marks = dust.marks_of(scan)
            self.assertFalse(marks.has_infrared())
            with mock.patch.object(dust.infrared, "window_mask", side_effect=AssertionError("asked")):
                self.assertEqual(marks.kept(1)["marks"], [])
            self.assertFalse(marks.out.exists())
            for method in ("POST", "GET"):
                reply = self.Reply()
                dust.route(reply, method, ["infrared", "1"], scan)
                self.assertEqual(reply.got[0], 404)
            (scan.dir / "infrared.raw").write_bytes(b"12")  # not of the size of the pass
            self.assertFalse(marks.has_infrared())

    def test_redo_gives_the_marks_to_the_page_and_keeps_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t, prefs={"infrared": False}))
            scan.ready = True
            marks = dust.marks_of(scan)
            reply = self.Reply()
            dust.route(reply, "GET", ["infrared", "1"], scan)
            self.assertEqual(reply.got[0], 404)  # nothing was looked for yet
            marks.infrared_redo(1)
            dust.route(reply, "GET", ["infrared", "1"], scan)
            self.assertEqual((reply.got[0], len(reply.got[1]["marks"])), (200, 2))
            self.assertEqual(marks.entry(1), {})
            scan.rotation = 90  # turned since: those marks are of another frame
            dust.route(reply, "GET", ["infrared", "1"], scan)
            self.assertEqual(reply.got[0], 404)


if __name__ == "__main__":
    unittest.main()
