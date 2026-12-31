"""Remove object (app/scans/dust.py take_out): a thing painted over or drawn round is replaced whole, filled in a reduced picture, apart from the dust."""

import unittest
from unittest import mock

import numpy as np

from app.scans import dust, pack
from tests.editor.test_dustexport import MARK, Bed

THING = {"kind": "object", "r": 4, "points": [[150, 60], [230, 60], [230, 130], [150, 130]], "loop": True}  # as the page sends it


def asked(*marks):  # as Marks.to_repair gives them
    return [{"r": m["r"], "points": m["points"], **({"object": True, "loop": bool(m.get("loop"))} if m["kind"] == "object" else {})} for m in marks]


class TakeOut(unittest.TestCase):
    def setUp(self):
        for name, value in (("SIDE", 128), ("INNER", 16), ("TOGETHER", 1)):
            p = mock.patch.object(dust, name, value)
            p.start()
            self.addCleanup(p.stop)

    def film(self, h=600, w=800):
        rng = np.random.default_rng(1)
        return np.clip(0.5 + rng.normal(0, 0.01, (h, w, 3)), 0, 1).astype(np.float32)

    fill = staticmethod(lambda tile, hidden: np.where(hidden[..., None], np.float32(0.5), tile))

    def test_all_that_is_painted_goes_even_what_does_not_stand_out(self):
        film = self.film()
        film[200:400, 300:500] = 0.1
        before = film.copy()
        ring = {"kind": "object", "r": 6, "points": [[290, 190], [510, 190], [510, 410], [290, 410]], "loop": True}
        mask = dust.repair_picture(film, asked(ring), self.fill, 1)
        self.assertGreater(film[200:400, 300:500].min(), 0.4)
        self.assertTrue(np.array_equal(film[~mask], before[~mask]))
        self.assertTrue(mask[190:410, 290:510].all())
        self.assertLess(int(mask.sum()), 280 * 280)
        self.assertAlmostEqual(float(film[230:370, 330:470].std()), 0.01, delta=0.004)  # the grain of the film is in it

    def test_the_same_marks_give_the_same_picture_and_edges_of_the_frame_are_no_trouble(self):
        for box in ([[0, 0], [200, 0], [200, 200], [0, 200]], [[700, 500], [790, 500], [810, 620], [700, 610]], [[-20, 250], [90, 250], [90, 320], [-20, 320]]):
            a, b = self.film(), self.film()
            marks = asked({"kind": "object", "r": 5, "points": box, "loop": True})
            dust.repair_picture(a, marks, self.fill, 3)
            dust.repair_picture(b, marks, self.fill, 3)
            self.assertTrue(np.array_equal(a, b))
            self.assertTrue(np.isfinite(a).all())

    def test_a_small_frame_and_too_much_of_a_frame(self):
        dust.repair_picture(self.film(140, 150), asked({"kind": "object", "r": 12, "points": [[70, 70]]}), self.fill, 1)
        with self.assertRaises(dust.NotRepaired):
            dust.repair_picture(self.film(), asked({"kind": "object", "r": 5, "points": [[5, 5], [790, 5], [790, 590], [5, 590]], "loop": True}), self.fill, 1)

    def test_two_things_are_two_pieces_and_neither_is_made_of_the_other(self):
        film = self.film()
        film[210:250, 310:350], film[210:250, 400:440] = 0.0, 1.0
        said = []
        marks = asked({"kind": "object", "r": 34, "points": [[330, 230]]}, {"kind": "object", "r": 34, "points": [[420, 230]]})
        seen = []
        fill = lambda tile, hidden: (seen.append((tile[~hidden].min(), tile[~hidden].max())), self.fill(tile, hidden))[1]  # noqa: E731
        dust.repair_picture(film, marks, fill, 1, piece=lambda k, of, box, part: said.append((k, of)))
        self.assertEqual(said, [(0, 2), (1, 2), (2, 2)])
        self.assertTrue(all(lo > 0.4 and hi < 0.6 for lo, hi in seen), seen)


class Kept(Bed):
    def test_it_is_kept_exported_and_apart_from_the_dust(self):
        self.marks.put(1, {"marks": [MARK, THING]})
        self.assertEqual(self.kept_file()["frames"]["1"]["marks"][1]["loop"], True)
        before = self.picture("tiff", 1)
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})
        self.assertLess(int(before[95, 190].max()), 20000)  # what the fill of these tests gives
        for fmt in ("jpeg", "tiff-prophoto"):
            self.picture(fmt)
            self.assertEqual(self.scan.export_dust["repaired"], [1])

    def test_what_was_taken_out_is_known_after_one_more_mark(self):
        """Else the page would show the thing again, under its paint, although the repaired picture and the export are without it."""
        self.marks.put(1, {"marks": [MARK, THING]})
        self.marks.repair(1)
        told = lambda: (lambda r: (r["current"], r["removed"]))(self.marks.kept(1)["repaired"])  # noqa: E731
        self.assertEqual(told(), (True, [1]))
        self.marks.put(1, {"marks": [MARK, {**MARK, "points": [[5, 5]]}, THING]})
        self.assertEqual(told(), (False, [2]))
        self.marks.put(1, {"marks": [MARK, {**THING, "r": THING["r"] + 1}]})  # another thing by now
        self.assertEqual(told(), (False, []))

    def test_the_infrared_never_takes_it_away(self):
        self.marks.put(1, {"marks": [{**MARK, "ir": True}, THING]})
        with mock.patch.object(type(self.marks), "infrared_due", return_value=True), mock.patch.object(type(self.marks), "infrared_found", return_value=[]):
            self.marks.infrared_once(1)
        self.assertEqual([m["kind"] for m in self.marks.entry(1)["marks"]], ["object"])

    def test_the_key_of_frames_without_one_is_what_it_was(self):
        self.marks.put(1, {"marks": [MARK]})
        s = self.marks.settings(1)
        plain = self.marks.patch_key(1, s)
        self.marks.put(1, {"marks": [MARK, THING]})
        both = self.marks.patch_key(1, s)
        self.marks.put(1, {"marks": [MARK, {**THING, "loop": False}]})
        self.assertEqual(len({str(plain), str(both), str(self.marks.patch_key(1, s))}), 3)
        self.marks.put(1, {"marks": [MARK]})
        self.assertEqual(self.marks.patch_key(1, s), plain)

    def test_a_turn_carries_it_and_a_new_cut_does_not_part_it(self):
        self.marks.put(1, {"marks": [THING]})
        self.scan.put_settings(1, {"rotation": 90})
        self.picture("tiff")
        self.assertEqual((len(self.marks.entry(1)["marks"][0]["points"]), self.marks.entry(1)["marks"][0]["loop"]), (4, True))
        self.scan.put_settings(1, {"rotation": 0})
        windows = [list(w) for w in self.scan.windows]
        a = windows[0]
        for by, there in ((160, 1), (230, 0)):  # the edge goes through it: before its middle, then after
            self.scan.put_cut([[a[0] + by, a[1], a[2], a[3]]] + windows[1:], list(range(1, 7)))
            self.scan = self.open()
            kept = self.marks.kept(1)["marks"]
            self.assertEqual([len(m["points"]) for m in kept], [4] * there)
            self.scan.put_cut(windows, list(range(1, 7)))
            self.scan = self.open()
            self.assertEqual([len(m["points"]) for m in self.marks.kept(1)["marks"]], [4])

    def test_a_pack_has_it(self):
        self.marks.put(1, {"marks": [THING]})
        moved = pack._moved(self.marks.entry(1), 10)
        self.assertEqual((moved["marks"][0]["kind"], moved["marks"][0]["loop"]), ("object", True))


if __name__ == "__main__":
    unittest.main()
