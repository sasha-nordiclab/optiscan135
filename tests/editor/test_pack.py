"""TIFF Pack in the editor (app/scans/pack.py): a frame written with the scanner's data inside, and a scan made of the file again
that gives the same picture. On the made-up pass of tests/editor/test_dustexport.py, whose dust repair is not the model, and
on a made-up film of an 8200i, whose holder is pushed by hand (as tests/editor/test_other_models.py makes one)."""

import gc
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.scanning import scanner
from app.scans import dust, openscan, pack, projects
from app.system import desktop, jsonfile
from optiscan.core import tiffpack
from optiscan.film import frames
from optiscan.picture import chain, develop, infrared
from optiscan.plustek.model8200i import editor8200i
from tests.editor import test_exportopts
from tests.editor.test_dustexport import LINES, MARK, Bed, W
from tests.editor.test_other_models import negative_frame
from tests.picture.test_develop import read_tiff
from tests.picture.test_tiffpack import array, plane

openscan.AUTO_TURN = False
openscan.BACKGROUND = False
SETTINGS = {"brightness": 4.0, "rotation": 90, "contrast": 2.0}


def rewritten(path, change):
    """The pack at `path` with its notes or images as `change(notes, planes)` leaves them."""
    was = tiffpack.read(path)
    notes, planes = json.loads(json.dumps(was.notes)), {name: plane(array(v), v.about, (300, 300)) for name, v in was.inside.items()}
    picture = plane(array(was.picture))
    change(notes, planes)
    notes["inside"] = list(planes)
    tiffpack.write(path, picture, planes, notes)
    return path


class Strip(Bed):
    """A frame of a whole pass of a strip."""

    def with_infrared(self):
        ir = np.random.default_rng(3).integers(30000, 40000, (LINES, W), dtype="<u2")
        (self.folder / infrared.FILE).write_bytes(ir.tobytes())
        return ir

    def packed(self, **more):
        self.scan.put_settings(1, {**self.scan.settings(1), **SETTINGS, **more})
        return self.export("tiff-pack")

    def test_the_name_of_the_film_comes_back(self):
        self.scan.film_named = {"film_name": "Kodak Gold 200"}
        self.assertEqual(self.again(self.packed()).film_named, self.scan.film_named)

    def again(self, path):
        folder = pack.unpack(path, self.scans)
        with mock.patch.object(self, "folder", folder):
            return self.open(bool(jsonfile.read(folder / "scan.json")["mirror"]))

    def test_the_file_has_the_picture_and_the_samples_of_the_scanner(self):
        ir, path = self.with_infrared(), self.packed()
        self.assertEqual(path.relative_to(self.folder).as_posix(), "Export/tiff-pack/frame-1.tiffpack.tif")
        held = tiffpack.read(path)
        self.assertTrue(np.array_equal(array(held.picture), self.picture("tiff")))
        self.assertEqual(list(held.inside), ["data", "infrared", "dust", "streaks"])
        x0, x1, y0, y1 = self.scan.windows[0]
        at = held.notes["window"]
        first, last = x0 - at["first_line"], x0 - at["first_line"] + held.inside["data"].height
        self.assertLess(first, x0)
        self.assertGreater(last, x1)
        whole, lag = np.frombuffer((self.folder / "pass.raw").read_bytes(), "<u2").reshape(LINES, W, 3), frames.shift(300)
        data = array(held.inside["data"])
        for c in range(3):  # one place of the film in all three colours, and nothing done to a sample
            self.assertTrue(np.array_equal(data[..., c], whole[first + lag[c]:last + lag[c], :, c]))
        self.assertTrue(np.array_equal(array(held.inside["infrared"]), ir[first:last]))
        self.assertEqual((at["lines"], at["first_pixel"], at["pixels"]), (x1 - x0, y0, y1 - y0))
        self.assertEqual((held.notes["scan"], held.notes["frame"], held.notes["dpi"], held.notes["infrared"], held.notes["settings"]["rotation"]),
                         ("film", 1, 300, True, 90))

    def test_without_an_infrared_picture_it_is_left_out(self):
        held = tiffpack.read(self.packed())
        self.assertEqual((list(held.inside), held.notes["infrared"], held.notes["dust"]["layer"]), (["data", "dust", "streaks"], False, "none"))
        self.assertFalse(array(held.inside["dust"]).any())

    def test_the_dust_layer_is_what_the_repair_painted(self):
        self.scan = self.open(mirror=True)
        self.scan.put_settings(1, {**self.scan.settings(1), **SETTINGS})
        self.marks.put(1, {"marks": [MARK]})
        held = tiffpack.read(self.export("tiff-pack"))
        self.assertEqual((held.notes["dust"]["layer"], self.scan.export_dust["repaired"]), ("repaired", [1]))
        rows, cols, _ = self.patch()
        painted = np.zeros((held.picture.height, held.picture.width), bool)
        painted[rows, cols] = True
        at, (across, along) = held.notes["window"], frames.picture_steps(300, W)
        layer = array(held.inside["dust"])
        cut = layer[at["first_line"]:at["first_line"] + at["lines"], at["first_pixel"]:at["first_pixel"] + at["pixels"]]
        self.assertEqual(int((layer > 0).sum()), int(painted.sum()) * across * along)  # nothing outside the window
        self.assertEqual(set(np.unique(layer)), {0, 255})
        laid = cut[::along, ::across].T[:at["pixels"] // across] > 0  # rows: pixels of a line, columns: lines, as develop.orient takes it
        self.assertTrue(np.array_equal(develop.orient(laid, True, 90), painted))

    def test_marks_that_were_not_repaired_are_drawn(self):
        self.marks.put(1, {"marks": [MARK]})
        self.marks.fill = mock.Mock(side_effect=RuntimeError("no model"))
        held = tiffpack.read(self.export("tiff-pack"))
        self.assertEqual((held.notes["dust"]["layer"], [u["frame"] for u in self.scan.export_dust["unrepaired"]]), ("marks", [1]))
        self.assertGreater(int((array(held.inside["dust"]) > 0).sum()), 0)

    def test_opened_again_it_gives_the_same_picture_and_goes_on(self):
        self.with_infrared()
        self.packed()
        self.marks.put(1, {"marks": [MARK]})
        path, before, numbers = self.export("tiff-pack"), self.picture("tiff"), self.scan.numbers
        scan = self.again(path)
        self.assertEqual((scan.dir.name, scan.dpi, scan.labels, len(scan.windows)), ("film-frame-01", 300, [1], 1))
        self.assertEqual(scan.settings(1), self.scan.settings(1))
        self.assertEqual({k: scan.numbers[k] for k in ("low", "high", "exposure")}, {k: numbers[k] for k in ("low", "high", "exposure")})
        self.assertEqual(len(dust.marks_of(scan).entry(1)["marks"]), 1)
        self.assertTrue(np.array_equal(read_tiff(scan.dir / scan.export([1], "tiff")[0]), before))
        self.assertEqual(scan.export_dust["repaired"], [1])
        scan.put_settings(1, {**scan.settings(1), "brightness": 20.0})
        self.assertFalse(np.array_equal(read_tiff(scan.dir / scan.export([1], "tiff")[0]), before))
        listed = next(s for s in projects.scan_list(self.scans)[0] if s["name"] == "film-frame-01")
        self.assertEqual(listed["label"], "film-frame-01 · preview · TIFF Pack")
        self.scan = scan  # and packed again it still says which scan it is of
        with mock.patch.object(self, "folder", scan.dir):
            self.assertEqual(tiffpack.read(self.export("tiff-pack")).notes["scan"], "film")

    def test_opened_twice_makes_two_scans(self):
        path = self.packed()
        self.assertEqual([pack.unpack(path, self.scans).name for _ in range(2)], ["film-frame-01", "film-frame-01-2"])

    def refused(self, path, words):
        before = sorted(p.name for p in self.scans.iterdir())
        with self.assertRaisesRegex(tiffpack.Refused, words):
            pack.unpack(path, self.scans)
        self.assertEqual(sorted(p.name for p in self.scans.iterdir()), before)

    def test_what_does_not_go_together_is_refused_and_leaves_nothing(self):
        path = self.packed()
        raw = path.read_bytes()

        def broken(change, words="damaged"):
            path.write_bytes(raw)
            self.refused(rewritten(path, change), words)

        broken(lambda notes, planes: notes.update(tiff_pack=7), "layout 7")
        broken(lambda notes, planes: notes.update(model="9000x", scanner="Nobody's 9000"), "does not know \\(Nobody's 9000\\)")
        broken(lambda notes, planes: planes.pop("data"))
        broken(lambda notes, planes: notes["window"].update(lines=10 ** 6))
        broken(lambda notes, planes: notes["window"].update(first_line=-4))
        broken(lambda notes, planes: notes.update(dpi="300"))
        broken(lambda notes, planes: notes.pop("film"))
        path.write_bytes(raw[:200] + bytes(300) + raw[500:])  # seen only when the samples are read
        self.refused(path, "damaged")

    def test_what_is_said_of_the_exposure_is_looked_at(self):
        path = self.packed()
        raw = path.read_bytes()
        self.refused(rewritten(path, lambda notes, planes: notes.update(exposure="3")), "damaged")
        path.write_bytes(raw)
        folder = pack.unpack(rewritten(path, lambda notes, planes: notes.update(of_frame={"passes": ["a"], "exposure": -1})), self.scans)
        with mock.patch.object(self, "folder", folder):
            self.assertIsNone(self.open(False).error)

    def test_an_unpacking_the_program_did_not_live_to_end_is_taken_away(self):
        path = self.packed()
        for name, age in (("a-frame-01.1.part", 7200), ("b-frame-01.2.part", 0)):
            (self.scans / name).mkdir()
            (self.scans / name / pack.COMING).write_bytes(b"")
            os.utime(self.scans / name / pack.COMING, (time.time() - age,) * 2)
        (self.scans / "mine-frame-01.part").mkdir()  # no pass of ours in it
        pack.unpack(path, self.scans)
        self.assertEqual(sorted(p.name for p in self.scans.glob("*.part")), ["b-frame-01.2.part", "mine-frame-01.part"])

    def test_a_file_names_no_place_outside_the_scans_and_its_marks_are_looked_at(self):
        path = self.packed()
        self.marks.put(1, {"marks": [MARK]})
        path = self.export("tiff-pack")

        def change(notes, planes):
            notes["scan"] = "../../etc/x"
            notes["settings"]["brightness"] = 1e9
            notes["dust"]["record"]["marks"][0]["points"] = [["a", None]]

        folder = pack.unpack(rewritten(path, change), self.scans)
        self.assertEqual((folder.parent, folder.name), (self.scans, "etc-x-frame-01"))
        self.assertFalse((folder / "OptiScan data" / "dust-marks").exists())
        self.assertEqual(self.again(path).settings(1)["brightness"], chain.LIMITS["brightness"][1])

    def test_a_stop_leaves_no_file(self):
        real = tiffpack.write

        def stopping(*args, **more):
            self.scan.stop_export()
            return real(*args, **more)

        with mock.patch.object(tiffpack, "write", stopping):
            self.scan.export([1], "tiff-pack")
        self.assertTrue(self.scan.export_stopped)
        self.assertEqual([p for p in (self.folder / "Export").rglob("*") if p.is_file()], [])


class FedByHand(unittest.TestCase):
    """A shot of an 8200i, whose holder is pushed by hand: the frames lie one after the other in one pass, each between bars of
    holder, and the numbers of the film come from all of them."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)  # Windows removes no file that is mapped
        self.scans = Path(tmp.name).resolve() / "scans"
        self.film = self.scans / "film"
        self.film.mkdir(parents=True)
        for target, name, value in ((scanner, "SCANS", self.scans), (dust, "lama", mock.Mock(side_effect=AssertionError("the model was asked for")))):
            patch = mock.patch.object(target, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.lines, self.listed = 0, []

    def add(self, frame):
        """A frame more at the end of the pass, as Station._frame stores it."""
        block, w = editor8200i.as_pass(frame, 600)
        with open(self.film / "pass.raw", "ab") as f:
            f.write(block.astype("<u2").tobytes())
        self.listed.append({"number": len(self.listed) + 1, "exposure": 1, "passes": [1], "window": [self.lines + w[0], self.lines + w[1], w[2], w[3]]})
        self.lines += len(block)
        (self.film / "pass.json").write_text(json.dumps({"line_pixels": W, "dpi": 600, "lines": self.lines}))
        (self.film / "scan.json").write_text(json.dumps({"dpi": 600, "exposure": 1, "model": "8200i", "frames": self.listed}))

    def open(self, folder):
        scan = openscan.Scan(folder, False)
        scan.load()
        self.assertIsNone(scan.error)
        dust.marks_of(scan).fill = lambda tile, hidden: tile
        return scan

    def test_there_and_back(self):
        for seed in (1, 2, 3):
            self.add(negative_frame(seed))
        ir = np.random.default_rng(3).integers(30000, 40000, (self.lines, W), dtype="<u2")
        (self.film / infrared.FILE).write_bytes(ir.tobytes())
        scan = self.open(self.film)
        self.assertTrue(scan.by_hand)
        path = scan.dir / scan.export([2], "tiff-pack")[0]
        held = tiffpack.read(path)
        first = scan.windows[1][0] - held.notes["window"]["first_line"]
        self.assertEqual((path.name, list(held.inside), held.notes["model"]), ("frame-2.tiffpack.tif", ["data", "infrared", "dust"], "8200i"))  # no streaks: none are taken out of such a scan
        lines = np.fromfile(scan.dir / "pass.raw", "<u2").reshape(-1, W, 3)
        data = array(held.inside["data"])
        for c, late in enumerate(frames.shift(scan.dpi)):
            self.assertTrue(np.array_equal(data[..., c], lines[first + late:first + late + len(data), :, c]))
        self.assertTrue(np.array_equal(array(held.inside["infrared"]), ir[first:first + len(data)]))
        self.assertGreaterEqual(first, scan.windows[0][1])  # nothing of the frame before it
        self.assertLessEqual(first + len(data), scan.windows[2][0])  # and nothing of the one after
        folder = pack.unpack(path, self.scans)
        again = self.open(folder)
        self.assertEqual((folder.name, again.labels, again.dpi, again.model.key, again.by_hand), ("film-frame-02", [2], 600, "8200i", True))
        self.assertEqual(jsonfile.read(folder / "scan.json")["like"], "film")  # the exposure of the whole film stands
        self.assertEqual([dust.grain_from(d, n) for d, n in ((scan.dir, 2), (folder, 1))], [2, 2])  # the grain of its repaired places
        self.assertEqual((again.numbers["low"], again.numbers["high"], again.numbers["exposure"]), (scan.numbers["low"], scan.numbers["high"], scan.numbers["exposure"]))
        self.assertTrue(np.array_equal(read_tiff(again.dir / again.export([1], "tiff")[0]), read_tiff(scan.dir / scan.export([2], "tiff")[0])))


class OnThePage(test_exportopts.Served):
    def asked(self, body):
        with mock.patch.object(scanner, "SCANS", self.scans):
            status, answer, _ = self.call("/api/open-pack", body)
        return status, json.loads(answer)

    def test_the_file_is_opened_as_a_scan(self):
        status, body, _ = self.call("/api/export", {"frames": [1], "format": "tiff-pack"})
        self.assertEqual(status, 200)
        path = self.folder / json.loads(body)["files"][0]
        with mock.patch.object(desktop, "choose_tiff", return_value=None):
            self.assertEqual(self.asked({}), (200, {"cancelled": True}))
        self.assertEqual(self.asked({"path": str(path)})[0], 200)
        self.assertTrue((self.scans / "film-frame-01" / "pass.raw").exists())
        with mock.patch.object(desktop, "choose_tiff", return_value=path):
            self.assertEqual(self.asked({})[0], 200)
        path.write_bytes(b"something else")
        status, answer = self.asked({"path": str(path)})
        self.assertEqual(status, 400)
        self.assertIn("frame-1.tiffpack.tif: This is not a TIFF Pack", answer["error"])
        self.assertEqual(self.asked({"path": "film/frame.tif"})[0], 400)


if __name__ == "__main__":
    unittest.main()
