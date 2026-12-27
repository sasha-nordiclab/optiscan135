"""The dust marks of a frame: what is replaced under a mark."""

import contextlib
import io
import json
import sys
import tempfile
import types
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

    BAR = {"r": 12, "points": [[60, 60]]}

    def speck_beside_a_bar(self):
        """Even film with a light speck, and a dark bar of the picture under the same brush that differs more than the speck."""
        picture = np.full((120, 120, 3), 0.5, dtype=np.float32)
        picture[58:62, 56:60] = 0.8   # the speck: light in the picture of a negative
        picture[40:80, 64:70] = 0.05  # the bar
        return picture

    def test_an_infrared_mark_takes_the_side_dust_lies_on_not_the_bar_beside_it(self):
        """The side was taken from whatever differed most under the brush: a dark bar of the picture was repainted and the
        speck stayed (review of 2026-12-24: 35 of 754 infrared marks of a 3600 dpi frame, 216 of 1259 at 1800)."""
        picture = self.speck_beside_a_bar()
        mask = dust.defects(picture, [{"kind": "dust", "ir": True, **self.BAR}])
        self.assertTrue(mask[59, 57])
        self.assertFalse(mask[50:70, 65:69].any())  # the bar is the picture
        by_hand = dust.defects(picture, [{"kind": "dust", **self.BAR}])  # a mark made by hand: what differs most, as before
        self.assertTrue(by_hand[60, 66])
        slide = dust.defects(1 - picture, [{"kind": "dust", "ir": True, **self.BAR}], positive=True)  # on a slide dust is dark
        self.assertTrue(np.array_equal(slide, mask))

    def test_an_infrared_mark_with_nothing_under_it_changes_nothing(self):
        """The infrared saw something the picture does not show: the whole brush of good picture was replaced (a quarter of
        all that was replaced in an owner's 1800 dpi frame). A person who marks even film still gets the whole brush."""
        picture = np.full((120, 120, 3), 0.3, dtype=np.float32)
        self.assertFalse(dust.defects(picture, [{"kind": "dust", "ir": True, "r": 5, "points": [[60, 60]]}]).any())
        picture[30:90, 62:66] = 0.2  # only a dark bar of the picture under it, on a negative: not what the infrared saw
        self.assertFalse(dust.defects(picture, [{"kind": "dust", "ir": True, "r": 12, "points": [[60, 60]]}]).any())
        self.assertTrue(dust.defects(picture, [{"kind": "dust", "r": 12, "points": [[60, 60]]}])[60, 64])  # by hand it is replaced
        self.assertTrue(dust.defects(picture, [{"kind": "dust", "r": 5, "points": [[30, 30]]}])[30, 30])

    def test_an_infrared_mark_takes_a_damage_of_the_emulsion_which_is_dark_on_a_negative(self):
        """A hole or a scratch in the emulsion lets more light through: dark in the picture of a negative. The infrared marked
        it, nothing was replaced, and the page called it repaired (issue 39)."""
        rng = np.random.default_rng(1)
        film = np.clip(0.6 + rng.normal(0, 0.01, (200, 200, 3)), 0, 1).astype(np.float32)
        dot, stroke = {"ir": True, "r": 10, "points": [[60, 60]]}, {"ir": True, "r": 8, "points": [[100, 20], [100, 180]]}
        hole = film.copy()
        hole[57:63, 58:63] -= 0.15
        hole[10:190, 99:102] -= 0.12  # the scratch runs on past both ends of its stroke
        for positive, picture in ((False, hole), (True, 1 - hole)):  # on a slide it is light
            with self.subTest(positive=positive):
                mask = dust.defects(picture, [dot, stroke], positive)
                self.assertTrue(mask[58:62, 59:62].all())
                self.assertTrue(mask[30:170, 100].all())
                self.assertLess(int(mask.sum()), 2500)  # not the whole of the brushes

        edge, line, busy = film.copy(), film.copy(), film.copy()
        edge[:, 64:] -= 0.3   # the picture under the brush: an edge, a line that runs on over the rim, a dark place on uneven film
        line[59:62] -= 0.15
        busy[::12, :] -= 0.2
        busy[57:63, 58:63] -= 0.15
        for name, picture in (("line", line), ("busy", busy)):
            with self.subTest(name):
                self.assertFalse(dust.defects(picture, [dot]).any())
        self.assertFalse(dust.defects(edge, [dot])[:, 68:].any())  # its dark side stays

    def test_marks_that_changed_nothing_are_counted(self):
        marks = [{"ir": True, "r": 5, "points": [[20, 20]]}, {"ir": True, "r": 5, "points": [[60, 20]]}, {"r": 5, "points": [[90, 90]]},
                 {"ir": True, "r": 5, "points": [[-40, 20]]}, {"ir": True, "r": 3, "points": [[60, 60], [90, 60]]}]
        self.assertEqual(dust.idle(marks, np.array([21, 60]), np.array([22, 75])), 2)  # one by hand is none of them
        self.assertEqual(dust.idle(marks, np.array([], int), np.array([], int)), 4)

    def test_only_the_repairs_of_infrared_marks_are_made_again(self):
        """The rule for infrared marks has a version of its own: a frame marked by hand keeps its repair."""
        by_hand, infrared = [{"r": 5, "points": [[1, 2]]}], [{"r": 5, "points": [[1, 2]], "ir": True}]
        before = [dust.Marks.signed("frame", m) for m in (by_hand, infrared)]
        with mock.patch.object(dust, "INFRARED", dust.INFRARED + 1):
            after = [dust.Marks.signed("frame", m) for m in (by_hand, infrared)]
        self.assertEqual([a == b for a, b in zip(before, after)], [True, False])

    def test_the_pieces_are_those_of_the_plain_walk(self):
        """pieces() no longer looks through the whole frame for every piece: the same pieces in the same order."""
        rng = np.random.default_rng(3)
        mask = rng.random((300, 420)) > 0.995
        mask[120:140, 200:330] = True
        side, room = dust.SIDE, dust.INNER
        with mock.patch.object(dust, "SIDE", 128), mock.patch.object(dust, "INNER", 16):
            side, room = 128, 16
            got = list(dust.pieces(mask))
        h, w = mask.shape
        left, plain = mask.copy(), []
        while left.any():
            y = int(np.flatnonzero(left.any(axis=1))[0])
            x = int(np.flatnonzero(left[y])[0])
            y0, x0 = min(max(y - 96, 0), max(h - side, 0)), min(max(x - side // 2, 0), max(w - side, 0))
            inner = np.zeros((side, side), dtype=bool)
            inner[(room if y0 else 0):(side - room if y0 + side < h else side), (room if x0 else 0):(side - room if x0 + side < w else side)] = True
            now = left[y0:y0 + side, x0:x0 + side] & inner
            now[y - y0, x - x0] = True
            left[y0:y0 + side, x0:x0 + side] &= ~now
            plain.append((y0, x0, now, int(left.sum())))
        self.assertEqual(len(got), len(plain))
        for a, b in zip(got, plain):
            self.assertEqual((a[0], a[1], a[3]), (b[0], b[1], b[3]))
            self.assertTrue(np.array_equal(a[2], b[2]))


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

    def test_marks_that_could_not_be_read_are_not_written_over(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(t)
            marks = dust.Marks(scan)
            marks.save()
            marks.file.write_text('{"frames": {"2": {"marks": [1]}}}')
            with mock.patch.object(Path, "read_text", side_effect=PermissionError(13, "Permission denied")), \
                    mock.patch.object(dust, "_open", None), self.assertRaises(PermissionError):
                dust.marks_of(scan)
            self.assertIsNone(getattr(scan, "dust_marks", None))
            self.assertEqual(dust.Marks(scan).data["frames"]["2"]["marks"], [1])


class Together(unittest.TestCase):
    """Small places given to the model side by side in one picture (dust.together, dust.side_by_side)."""

    SPOTS = [(60, 40), (3, 4), (400, 60), (200, 150), (390, 280), (30, 260), (300, 200)]  # (x, y), one in the corner of the frame

    def setUp(self):
        for name, value in (("SIDE", 128), ("INNER", 16), ("EVEN", 0)):
            p = mock.patch.object(dust, name, value)
            p.start()
            self.addCleanup(p.stop)
        x = np.arange(426)[None, :, None] / 426
        self.truth = np.broadcast_to(0.3 + 0.4 * x, (290, 426, 3)).astype(np.float32)  # every place has a level of its own
        self.film = self.truth + (0.004 * np.random.default_rng(3).normal(size=self.truth.shape)).astype(np.float32)
        self.asked = []

    def fill(self, tile, hidden):
        """What the film next to each hidden pixel says: right only where a place has its own film around it."""
        self.asked.append(hidden.copy())
        seen = (~hidden).astype(np.float32)
        near = dust.soft3(tile * seen[..., None], 6) / np.maximum(dust.blur(seen, 6), 1e-6)[..., None]
        return np.where(hidden[..., None], near, tile).astype(np.float32)

    def specks(self, spots):
        frame = self.film.copy()
        for x, y in spots:
            frame[y - 1:y + 2, x - 1:x + 2] = 0.95
        return frame, [{"kind": "dust", "r": 5, "points": [[x, y]]} for x, y in spots]

    def test_specks_far_apart_are_filled_at_one_asking_each_from_its_own_film(self):
        frame, marks = self.specks(self.SPOTS)
        dirty, said, parts = frame.copy(), [], []
        mask = dust.repair_picture(frame, marks, self.fill, 1, lambda done, total: said.append((done, total)),
                                   lambda k, of, box, part: parts.append((k, of, box, None if part is None else part.copy())))
        self.assertEqual(len(self.asked), 1)
        self.assertEqual(self.asked[0].shape, (128, 128))
        self.assertTrue(np.array_equal(frame[~mask], dirty[~mask]))
        self.assertLess(float(np.abs(frame - self.truth)[mask].max()), 0.04)
        self.assertEqual(said, [(int(mask.sum()),) * 2])
        self.assertEqual([p[:3] for p in parts[:1]], [(0, 1, None)])
        self.assertEqual({p[:2] for p in parts[1:]}, {(1, 1)})
        self.assertEqual(len(parts), 1 + len(self.SPOTS))
        for _, _, (x0, y0, x1, y1), part in parts[1:]:  # what each place looks like in the end
            self.assertTrue(np.array_equal(part, frame[y0:y1, x0:x1]))

    def test_a_large_place_keeps_a_piece_of_its_own(self):
        frame, marks = self.specks(self.SPOTS)
        frame[50:80, 200:230] = 0.95
        marks.append({"kind": "dust", "r": 24, "points": [[215, 65]]})
        mask = dust.repair_picture(frame, marks, self.fill, 1)
        self.assertEqual(len(self.asked), 2)
        self.assertGreater(int(self.asked[1].sum()), 900)
        mask[40:90, 190:240] = False  # the stand-in does not reach the middle of the large place
        self.assertLess(float(np.abs(frame - self.truth)[mask].max()), 0.04)

    def test_specks_that_share_a_piece_are_left_to_it(self):
        frame, marks = self.specks([(200, 100), (235, 104), (170, 102)])
        lots, rest = dust.together(dust.defects(frame, marks))
        self.assertEqual(lots, [])
        self.assertTrue(np.array_equal(rest, dust.defects(frame, marks)))

    def test_more_specks_than_one_picture_holds(self):
        mask = np.zeros((900, 900), bool)
        for k in range(40):
            mask[20 + k // 7 * 140, 20 + k % 7 * 140] = True
        lots, rest = dust.together(mask)
        self.assertEqual([len(lot) for lot in lots], [16, 16, 8])
        self.assertFalse(rest.any())


class Ahead(unittest.TestCase):
    """The model given pieces before they are needed (dust.in_turn), while the grain of those before is made."""

    def setUp(self):
        for name, value in (("SIDE", 128), ("INNER", 16)):
            p = mock.patch.object(dust, name, value)
            p.start()
            self.addCleanup(p.stop)
        rng = np.random.default_rng(5)
        self.film = (0.4 + 0.02 * rng.normal(size=(500, 600, 3))).astype(np.float32)
        self.film[:, 300:] += 0.3  # an edge: the places on it go to the model, those on even film do not
        self.marks = []
        for y in range(20, 490, 40):
            for x, r in ((100, 3), (300, 3 + 20 * (y % 80 == 20)), (450, 3)):
                self.film[y - r + 1:y + r, x - r + 1:x + r] = 0.98
                self.marks.append({"kind": "dust", "r": r + 2, "points": [[x, y]]})
        self.asked = []

    def fill(self, tile, hidden):
        """As the model: it never looks at what is hidden."""
        self.asked.append(dust.threading.current_thread().name)
        seen = (~hidden).astype(np.float32)
        near = dust.soft3(np.where(hidden[..., None], 0, tile), 12) / np.maximum(dust.blur(seen, 12), 1e-3)[..., None]
        return np.where(hidden[..., None], near, tile).astype(np.float32)

    def repaired(self, ahead, progress=None):
        picture, parts, said = self.film.copy(), [], []
        mask = dust.repair_picture(picture, self.marks, self.fill, 3, progress or (lambda done, total: said.append((done, total))),
                                   lambda k, of, box, part: parts.append((k, of, box, None if part is None else part.tobytes())), ahead=ahead)
        return picture, mask, parts, said

    def test_the_picture_and_what_is_told_are_the_same_value_for_value(self):
        one = self.repaired(0)
        asked = len(self.asked)
        self.assertGreater(asked, 6)
        self.assertEqual(set(self.asked), {dust.threading.current_thread().name})
        for ahead in (1, 3, 50):
            self.asked.clear()
            other = self.repaired(ahead)
            self.assertTrue(np.array_equal(one[0], other[0]))
            self.assertTrue(np.array_equal(one[1], other[1]))
            self.assertEqual(one[2:], other[2:])
            self.assertEqual(len(self.asked), asked)
            self.assertNotIn(dust.threading.current_thread().name, self.asked)

    def test_a_stop_waits_for_the_piece_in_work_and_begins_no_other(self):
        began, ended, go = [], [], dust.threading.Event()
        real = self.fill

        def slow(tile, hidden):
            began.append(1)
            if len(began) > 1:
                go.wait(5)
            out = real(tile, hidden)
            ended.append(1)
            return out

        def stop(done, total):
            if ended:
                dust.threading.Timer(0.1, go.set).start()
                raise dust.Stopped

        self.fill = slow
        with self.assertRaises(dust.Stopped):
            self.repaired(8, stop)
        self.assertLessEqual(len(began), 2)
        self.assertEqual(len(began), len(ended))

    def test_a_fill_that_fails_says_so(self):
        def broken(tile, hidden):
            raise RuntimeError("out of memory")
        self.fill = broken
        with self.assertRaisesRegex(RuntimeError, "out of memory"):
            self.repaired(8)


class TheModel(unittest.TestCase):
    """Which file and which chip the repair takes."""

    class Runtime:
        def __init__(self, refuses=()):
            self.asked, self.refuses = [], refuses

        def get_available_providers(self):
            return ["CoreMLExecutionProvider", dust.DIRECTML, "CPUExecutionProvider"]

        ExecutionMode = types.SimpleNamespace(ORT_SEQUENTIAL="one after another")
        SessionOptions = types.SimpleNamespace

        def InferenceSession(self, path, options=None, providers=()):
            names = [p if isinstance(p, str) else p[0] for p in providers]
            self.asked.append(names)
            if names[0] in self.refuses:
                raise RuntimeError("no such chip")
            return names[0]

    def on(self, system, machine, name, refuses=()):
        runtime = self.Runtime(refuses)
        with mock.patch.object(dust.sys, "platform", system), mock.patch.object(dust.platform, "machine", return_value=machine):
            return dust.session_of(runtime, Path(name)), len(runtime.asked)

    def test_the_graphics_chip_only_for_the_rewritten_model_on_an_apple_chip(self):
        core, cpu = "CoreMLExecutionProvider", "CPUExecutionProvider"
        self.assertEqual(self.on("darwin", "arm64", dust.LEAN), (core, 1))
        self.assertEqual(self.on("darwin", "arm64", "lama_fp32.onnx"), (cpu, 1))
        self.assertEqual(self.on("darwin", "x86_64", dust.LEAN), (cpu, 1))
        self.assertEqual(self.on("linux", "x86_64", dust.LEAN), (cpu, 1))
        self.assertEqual(self.on("darwin", "arm64", dust.LEAN, refuses=(core,)), (cpu, 2))

    def test_directml_only_for_the_rewritten_model_on_windows(self):
        cpu = "CPUExecutionProvider"
        self.assertEqual(self.on("win32", "AMD64", dust.LEAN), (dust.DIRECTML, 1))
        self.assertEqual(self.on("win32", "AMD64", "lama_fp32.onnx"), (cpu, 1))
        with mock.patch.object(self.Runtime, "get_available_providers", return_value=[cpu]):  # the usual onnxruntime
            self.assertEqual(self.on("win32", "AMD64", dust.LEAN), (cpu, 1))
        with contextlib.redirect_stderr(io.StringIO()) as log:
            self.assertEqual(self.on("win32", "AMD64", dust.LEAN, refuses=(dust.DIRECTML,)), (cpu, 2))
        self.assertIn("no such chip", log.getvalue())

    def test_switched_off_in_settings_the_processor_works_and_the_model_is_loaded_again(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(dust, "MODEL", Path(t) / "lama_fp32.onnx"), \
                mock.patch.object(dust, "_lama", None), mock.patch.object(dust, "_lama_chip", None), mock.patch.object(dust.scanner, "SCANS", Path(t)):
            (Path(t) / dust.LEAN).write_bytes(b"")
            for system, machine, chip in (("darwin", "arm64", "CoreMLExecutionProvider"), ("win32", "AMD64", dust.DIRECTML)):
                runtime, dust._lama = self.Runtime(), None
                with mock.patch.object(dust.sys, "platform", system), mock.patch.object(dust.platform, "machine", return_value=machine), \
                        mock.patch.dict(sys.modules, {"onnxruntime": runtime}):
                    self.assertTrue(dust.graphics_offered())
                    for chosen in ({}, {"graphics": True}, {"graphics": False}, {"graphics": False}, {"graphics": True}):
                        (Path(t) / dust.scanner.PREFS_FILE).write_text(json.dumps(chosen))
                        dust.lama()
                    self.assertEqual([names[0] for names in runtime.asked], [chip, "CPUExecutionProvider", chip])  # only when it was changed
            for system, machine in (("darwin", "x86_64"), ("linux", "x86_64")):
                with mock.patch.object(dust.sys, "platform", system), mock.patch.object(dust.platform, "machine", return_value=machine), \
                        mock.patch.dict(sys.modules, {"onnxruntime": self.Runtime()}):
                    self.assertFalse(dust.graphics_offered())

    def failing(self, how):
        """What comes of five pieces, and the chips asked for them, when DirectML does `how` at the third."""
        asked = []

        class Session:
            def __init__(self, path, options=None, providers=()):
                self.chip = providers[0] if isinstance(providers[0], str) else providers[0][0]

            def get_providers(self):
                return [self.chip]

            def run(self, _, given):
                asked.append(self.chip)
                return [given["image"] * 255 if self.chip != dust.DIRECTML or asked.count(dust.DIRECTML) < 3 else how(given["image"])]

        runtime = self.Runtime()
        runtime.InferenceSession = Session
        with tempfile.TemporaryDirectory() as t, mock.patch.object(dust, "MODEL", Path(t) / "lama_fp32.onnx"), mock.patch.object(dust, "_lama", None), \
                mock.patch.object(dust.sys, "platform", "win32"), mock.patch.dict(sys.modules, {"onnxruntime": runtime}), \
                contextlib.redirect_stderr(io.StringIO()) as log:
            (Path(t) / dust.LEAN).write_bytes(b"")
            fill = dust.lama()
            got = [float(fill(np.full((8, 8, 3), k / 8, np.float32), np.zeros((8, 8), bool)).mean()) for k in range(5)]
            dust.lama()(np.zeros((8, 8, 3), np.float32), np.zeros((8, 8), bool))  # the next repair
        return got, asked, log.getvalue()

    def test_when_directml_fails_in_a_repair_the_processor_goes_on_from_that_piece(self):
        def lost(image):
            raise RuntimeError("the device was removed")

        for how, why in ((lost, "the device was removed"), (lambda image: image * np.nan, "no numbers")):
            got, asked, log = self.failing(how)
            self.assertEqual(got, [0, 0.125, 0.25, 0.375, 0.5])
            self.assertEqual(asked, [dust.DIRECTML] * 3 + ["CPUExecutionProvider"] * 4)  # the third twice, and the next repair
            self.assertEqual(log.count("DirectML failed"), 1)
            self.assertIn(why, log)

    def test_what_onnxruntime_wrote_for_the_chip_is_removed_and_that_of_another_program_is_not(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(dust.tempfile, "gettempdir", return_value=t):
            mine, other = Path(t) / f"onnxruntime-AB-{dust.os.getpid()}-01.mlmodelc", Path(t) / "onnxruntime-AB-1-01"
            for folder in (mine, other):
                folder.mkdir()
                (folder / "weights").write_bytes(b"x")
            self.on("darwin", "arm64", dust.LEAN)
            self.assertFalse(mine.exists())
            self.assertTrue(other.exists())

    def test_the_rewritten_model_is_taken_when_it_is_there(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.object(dust, "MODEL", Path(t) / "lama_fp32.onnx"):
            self.assertEqual(dust.model_file(), dust.MODEL)
            (Path(t) / dust.LEAN).write_bytes(b"")
            self.assertEqual(dust.model_file().name, dust.LEAN)


class RepairPicture(unittest.TestCase):
    """dust.repair_picture: the one repair of the Dust page and of the export, here with a fill that is not the model."""

    MARKS = [{"kind": "dust", "r": 8, "points": [[202, 102]]}, {"kind": "dust", "r": 8, "points": [[412, 272]]},
             {"kind": "scratch", "r": 5, "points": [[4, 6], [9, 7]]}]

    def setUp(self):
        # small pieces, so that a small frame takes several; EVEN 0: every place goes to the fill (class EvenFilm has the
        # others); TOGETHER 1: each in a piece of its own (class Together has the others)
        for name, value in (("SIDE", 128), ("INNER", 16), ("EVEN", 0), ("TOGETHER", 1)):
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


class EvenFilm(unittest.TestCase):
    """A place on even film is filled without the model: a membrane through the film at its rim, with grain made up as the
    film's (2026-12-24; on 1519 hidden places of two real frames it lay as near to the truth as the model, or nearer)."""

    SPECK = {"kind": "dust", "r": 8, "points": [[402, 302]]}

    def film(self):
        return (0.4 + 0.02 * np.random.default_rng(3).normal(size=(600, 700, 3))).astype(np.float32)

    def never(self, tile, hidden):
        self.fail("the model was asked for")

    def test_a_speck_on_even_film_is_filled_without_the_model(self):
        frame = self.film()
        frame[300:304, 400:404] = 0.95
        before, seen = frame.copy(), []
        mask = dust.repair_picture(frame, [self.SPECK], self.never, 1, lambda done, total: seen.append((done, total)))
        self.assertTrue(mask[301, 401])
        self.assertLess(float(frame[300:304, 400:404].max()), 0.5)
        self.assertTrue(np.array_equal(frame[~mask], before[~mask]))
        self.assertEqual(seen, [(int(mask.sum()), int(mask.sum()))])
        self.assertLess(abs(float(frame[mask].mean()) - 0.4), 0.01)   # the level of the film around,
        self.assertGreater(float(frame[mask].std()), 0.012)             # and its grain, not a smooth spot
        self.assertLess(float(frame[mask].std()), 0.03)
        again = before.copy()
        dust.repair_picture(again, [self.SPECK], self.never, 1)
        self.assertTrue(np.array_equal(again, frame))  # the same seed, the same picture

    def test_a_speck_on_an_edge_of_the_picture_goes_to_the_model(self):
        frame, calls = self.film(), []
        frame[:, 400:] += 0.3
        frame[300:304, 398:402] = 0.99

        def flat(tile, hidden):
            calls.append(int(hidden.sum()))
            return np.where(hidden[..., None], np.float32(0.5), tile)

        dust.repair_picture(frame, [{"kind": "dust", "r": 8, "points": [[400, 302]]}], flat)
        self.assertEqual(len(calls), 1)

    def test_a_place_wider_than_was_measured_goes_to_the_model(self):
        frame, calls = self.film(), []
        frame[280:330, 380:430] = 0.95  # 50 pixels across

        def flat(tile, hidden):
            calls.append(int(hidden.sum()))
            return np.where(hidden[..., None], np.float32(0.4), tile)

        dust.repair_picture(frame, [{"kind": "dust", "r": 40, "points": [[405, 305]]}], flat)
        self.assertGreater(len(calls), 0)

    def test_the_model_sees_the_film_as_it_was_also_where_a_place_was_filled_without_it(self):
        """All that is marked in a piece is hidden from the model, the places on even film too: what it is asked does not
        hang on the grain drawn for them, so its answers are found again (Marks.remembered)."""
        frame, hid = self.film(), []
        frame[:, 400:] += 0.3
        frame[300:304, 398:402] = 0.99   # on the edge: for the model
        frame[250:254, 300:304] = 0.95   # on even film, in the same piece

        def flat(tile, hidden):
            hid.append(int(hidden.sum()))
            return np.where(hidden[..., None], np.float32(0.5), tile)

        marks = [{"kind": "dust", "r": 8, "points": [[400, 302]]}, {"kind": "dust", "r": 8, "points": [[302, 252]]}]
        mask = dust.repair_picture(frame, marks, flat)
        self.assertEqual(hid, [int(mask.sum())])
        self.assertLess(float(frame[250:254, 300:304].max()), 0.5)

    def test_a_membrane_follows_a_slope_of_the_film(self):
        y, x = np.mgrid[0:40, 0:60]
        tile = np.repeat((0.2 + 0.01 * x + 0.005 * y)[..., None], 3, axis=2).astype(np.float32)
        m = np.zeros((40, 60), dtype=bool)
        m[10:30, 20:45] = True
        for dense in (2500, 10):  # solved outright, and by conjugate gradients
            with mock.patch.object(dust, "DENSE", dense):
                got = dust.membrane(tile, m)
            self.assertLess(float(np.abs(got - tile[m]).max()), 1e-3, dense)
            with mock.patch.object(dust, "DENSE", dense):
                self.assertIsNone(dust.membrane(tile, np.ones((40, 60), dtype=bool)))  # no film touches the place

    def test_places_are_what_touches_also_by_a_corner(self):
        m = np.zeros((6, 8), dtype=bool)
        m[1, 1] = m[2, 2] = m[4, 6] = True
        self.assertEqual(sorted(len(ys) for ys, _ in dust.places(m)), [1, 2])
        self.assertEqual(dust.places(np.zeros((6, 8), dtype=bool)), [])

    def test_the_noise_is_made_up_as_the_film_and_grey_on_grey_film(self):
        rng = np.random.default_rng(5)
        grey = np.repeat((0.4 + 0.02 * rng.normal(size=(600, 700, 1))).astype(np.float32), 3, axis=2)  # black and white film
        grain = dust.film_grain(grey, np.zeros(grey.shape[:2], dtype=bool))
        noise = dust.film_noise((200, 200), [np.random.default_rng(1)], grain)[:, :, 0]
        self.assertEqual(noise.shape, (200, 200, 3))
        self.assertLess(float(np.abs(noise[..., 0] - noise[..., 1]).max()), 1e-3)  # no colour in the grain of grey film
        fine = np.sqrt((dust.layers(noise)[0] ** 2).mean(axis=(0, 1)))
        self.assertTrue(np.all(np.abs(fine - 1) < 0.1), fine)
        self.assertIsNone(dust.film_grain(grey[:120, :120], np.zeros((120, 120), dtype=bool)))  # too small to measure
        plain = dust.film_noise((50, 60), [np.random.default_rng(1)], None)[:, :, 0]  # then the noise of before
        self.assertEqual(plain.shape, (50, 60, 3))


class Stacks(unittest.TestCase):
    """Many small places worked on at once (issue 32): every value as if each had been done by itself."""

    def setUp(self):
        rng = np.random.default_rng(3)
        self.picture = (0.5 + 0.01 * rng.normal(size=(600, 700, 3))).astype(np.float32)
        self.marks = []
        for k in range(150):  # some at the very side of the frame, some on each other
            y, x, r = int(rng.integers(0, 600)), int(rng.integers(0, 700)), int(rng.integers(1, 6))
            self.picture[max(0, y - r):y + r, max(0, x - r):x + r] += 0.2
            self.marks.append({"kind": "dust", "r": r + 5, "points": [[x, y]], **({"ir": True} if k % 3 else {})})
        self.marks.append({"kind": "scratch", "r": 6, "points": [[50, 20], [300, 400]], "ir": True})

    def test_the_means_and_the_counts_of_a_stack_are_those_of_each_box(self):
        rng = np.random.default_rng(0)
        a, m = rng.random((40, 50, 30, 3)).astype(np.float32), rng.random((40, 50, 30)) > 0.9
        for k in (1, 7, 12):
            means, counts = dust.soft3(a, k), dust.count(m, k)
            for i in range(30):
                np.testing.assert_array_equal(means[:, :, i], np.stack([dust.blur(a[:, :, i, c], k) for c in range(3)], axis=-1))
                np.testing.assert_array_equal(counts[..., i] > 0, dust.grow(m[..., i], k))

    def repaired(self, pixels: int):
        picture = self.picture.copy()
        with mock.patch.object(dust, "STACK", pixels):
            mask = dust.repair_picture(picture, self.marks, lambda tile, hidden: np.where(hidden[..., None], np.float32(0.5), tile), 1)
        return picture, mask

    def test_the_repair_is_the_same_however_many_are_done_at_once(self):
        one, many = self.repaired(1), self.repaired(200000)
        np.testing.assert_array_equal(one[1], many[1])
        np.testing.assert_array_equal(one[0], many[0])
        self.assertGreater(int(many[1].sum()), 3000)

    def test_every_box_is_done_once_and_a_large_one_alone(self):
        boxes = [(0, 10, 0, 10)] * 7 + [(0, 10, 0, 12)] + [(0, 90, 0, 90)] * 2
        with mock.patch.object(dust, "STACK", 300):
            done = [ids for ids, got in dust.in_stacks(lambda ids: ids, boxes) if got == ids]
        self.assertEqual(done, [[0, 1, 2], [3, 4, 5], [6], [7], [8], [9]])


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

    def test_the_second_look_is_asked_for_with_the_scale_of_the_scan(self):
        with tempfile.TemporaryDirectory() as t:
            scan = self.Scan(self.folder(t))
            marks, asked = dust.Marks(scan), []
            real = dust.infrared.window_mask
            with mock.patch.object(dust.infrared, "window_mask", lambda *a, **k: asked.append(k["faint"]) or real(*a, **k)):
                for dpi in (3600, 1800, 1200):
                    scan.dpi = dpi
                    marks.infrared_found(1)
            self.assertEqual(asked, [(1.0, 1.0), (0.5, 1.0), None])  # a scan coarser than 1800 does not show such specks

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
