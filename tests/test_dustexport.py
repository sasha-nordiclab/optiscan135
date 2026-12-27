"""The dust repair in the editor's export (app/exports.py Exports.export, app/dust.py): a frame without marks is written as
it always was, a marked frame is repaired once and the patch laid into every format, and the marks keep to their frame
through an edit, a turn, the other side of the film and a new cut. On a made-up 300 dpi pass, with a fill that is not
the model."""

import gc
import inspect
import io
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import openscan  # noqa: E402
import scanner  # noqa: E402
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
from optiscan import frames, session  # noqa: E402
from optiscan.picture import chain, develop  # noqa: E402
from test_develop import read_tiff  # noqa: E402

W = frames.WIDTH
LINES = session.pass_lines(300)
FORMATS = ("tiff", "tiff-prophoto", "jpeg", "instagram")
SPECK = (280.5, 102.5)  # the middle of the speck in frame 1, in pixels of the frame as scanned (not mirrored, not turned)
MARK = {"kind": "dust", "r": 6, "points": [list(SPECK)]}
FAR = {"kind": "dust", "r": 5, "points": [[60, 200]]}  # a second place, too far from the speck for one piece of the fill
PROFILE = develop.srgb_profile()  # made anew it carries the second it was made in: one for all the files that are compared
REAL_LAMA = dust.lama  # the tests put one in its place that must not be called
_pass = None


def dusty_pass() -> bytes:
    """A 300 dpi pass: the holder dark, in each of its windows a negative with slow waves of density, and in the first
    one a speck of dust that lets hardly any light through, where the positive is dark."""
    global _pass
    if _pass is None:
        rng = np.random.default_rng(2)
        data = np.full((LINES, W, 3), 600, "<u2")
        data += rng.integers(0, 40, data.shape, dtype="<u2")
        p0, p1 = frames.ACROSS
        for a, b in frames._windows(300):
            lines, pixels = np.arange(b - a)[:, None], np.arange(p1 - p0)[None, :]
            level = 12000 + 14000 * (0.5 + 0.5 * np.sin(lines / 60 + pixels / 700))
            data[a:b, p0:p1] = (level[..., None] * np.array([1.0, 0.8, 0.6]) * rng.uniform(0.97, 1.03, level.shape + (3,))).astype("<u2")
        x0, _, y0, _ = frames.find_windows(frames.words(data.tobytes(), W), 300, W)[0]
        speck = (slice(x0 + 278, x0 + 283), slice(y0 + 12 * 100, y0 + 12 * 105))  # 5 lines, 5 rows of the frame
        data[speck] = (data[speck] * 0.25).astype("<u2")
        _pass = data.tobytes()
    return _pass


class Handler:
    """What dust.route asks of the editor's request handler."""

    def __init__(self, body=None):
        self.sent, self._body = None, body

    def json(self, obj, status=200):
        self.sent = (status, obj)

    def send(self, body, kind, status=200):
        self.sent = (status, body)

    def body(self):
        return self._body


class Bed(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)  # Windows removes no file that is mapped: what mocks and errors keep in a cycle goes first
        self.scans = Path(self.tmp.name) / "scans"
        self.folder = self.scans / "film"
        self.folder.mkdir(parents=True)
        (self.folder / "pass.raw").write_bytes(dusty_pass())
        self.lama = mock.Mock(side_effect=AssertionError("the model was asked for"))
        for target, name, value in ((scanner, "SCANS", self.scans), (dust, "SIDE", 128), (dust, "INNER", 16), (dust, "TOGETHER", 1), (dust, "lama", self.lama), (dust, "_open", None),
                                    (develop, "srgb_profile", mock.Mock(return_value=PROFILE))):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.calls = 0
        self.scan = self.open()

    def open(self, mirror=False):
        scan = openscan.Scan(self.folder, mirror)
        scan.load()
        self.assertIsNone(scan.error)
        dust.marks_of(scan).fill = self.fill
        return scan

    def fill(self, tile, hidden):
        """In place of the model: what is hidden becomes a dark grey."""
        self.calls += 1
        return np.where(hidden[..., None], np.float32(0.2), tile)

    @property
    def marks(self):
        return dust.marks_of(self.scan)

    def export(self, fmt="tiff", n=1):
        files = self.scan.export([n], fmt)
        self.assertEqual(len(files), 1)
        return self.folder / files[0]

    def picture(self, fmt="tiff", n=1):
        path = self.export(fmt, n)
        return read_tiff(path).copy() if path.suffix == ".tif" else np.asarray(Image.open(path).convert("RGB"))

    def patch(self, n=1):
        with np.load(self.marks.out / f"patch-{n}.npz") as z:
            return z["rows"], z["cols"], z["words"]

    def kept_file(self):
        return json.loads(self.marks.file.read_text())


class WithoutMarks(Bed):
    def test_the_files_are_what_they_were_and_nothing_of_the_repair_is_loaded(self):
        had = "onnxruntime" in sys.modules
        s = self.scan
        settings = s.look(s.settings(1))
        want = Path(self.tmp.name) / "want"
        for fmt in FORMATS:
            got = self.export(fmt)
            words = s.with_pass(lambda samples, data: develop.developed(data, s.windows[0], s.dpi, s.mirror, s.gains, s.numbers, 1, settings, None))
            if fmt in ("tiff", "tiff-prophoto"):
                space = "prophoto" if fmt == "tiff-prophoto" else "srgb"
                s.with_pass(lambda samples, data: develop.export_frame(data, s.windows[0], s.dpi, s.mirror, s.gains, s.numbers, 1, settings, want, space=space, scanner=s.scanner_name()))
            elif fmt == "jpeg":
                develop.save_jpeg(develop.to_8bit(words), want, 95, develop.pitch_dpi(s.dpi, s.width), s.scanner_name())
            else:
                develop.save_jpeg(develop.instagram_image(words, "white"), want, 92, scanner=s.scanner_name())
            self.assertEqual(got.read_bytes(), want.read_bytes(), fmt)
            self.assertEqual(s.export_dust, {"repaired": [], "unrepaired": []})
        self.lama.assert_not_called()
        self.assertEqual(self.calls, 0)
        self.assertEqual("onnxruntime" in sys.modules, had)
        self.assertFalse((self.folder / "dust-marks").exists())
        self.assertEqual(s.export_state, {"running": False})

    def test_marks_in_another_frame_leave_this_one_alone(self):
        before = self.export("tiff", 2).read_bytes()
        self.marks.put(1, {"marks": [MARK]})
        self.assertEqual(self.export("tiff", 2).read_bytes(), before)
        self.assertEqual((self.calls, self.scan.export_dust), (0, {"repaired": [], "unrepaired": []}))


class Repaired(Bed):
    def test_a_mark_is_repaired_in_every_format(self):
        plain = {fmt: self.picture(fmt) for fmt in FORMATS}
        x, y = int(SPECK[0]), int(SPECK[1])
        self.assertGreater(int(plain["tiff"][y, x].min()), 60000)  # the speck: white on a dark place
        self.marks.put(1, {"marks": [MARK]})
        states = []
        fill = self.marks.fill
        self.marks.fill = lambda tile, hidden: (states.append(dict(self.scan.export_state)), fill(tile, hidden))[1]
        got = self.picture("tiff")
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})
        self.assertEqual({k: states[0][k] for k in ("running", "format", "frame", "at", "of")}, {"running": True, "format": "tiff", "frame": 1, "at": 1, "of": 1})
        self.assertEqual(self.scan.export_state, {"running": False})
        rows, cols, words = self.patch()
        mask = np.zeros(got.shape[:2], dtype=bool)
        mask[rows, cols] = True
        self.assertTrue(mask[y, x])
        self.assertLess(int(mask.sum()), 400)
        self.assertTrue(np.array_equal(got[rows, cols], words))
        self.assertTrue(np.array_equal(got[~mask], plain["tiff"][~mask]))
        self.assertLess(int(got[y, x].max()), 20000)  # the speck is gone
        pro = self.picture("tiff-prophoto")
        self.assertTrue(np.array_equal(pro[rows, cols], develop.reburned(words, "prophoto")))
        self.assertTrue(np.array_equal(pro[~mask], plain["tiff-prophoto"][~mask]))
        self.assertFalse(np.array_equal(pro[rows, cols], words))  # another space, other numbers
        self.assertLess(int(pro[y, x].max()), 20000)
        full = self.picture("jpeg")
        self.assertGreater(int(plain["jpeg"][y, x].min()), 200)
        self.assertLess(int(full[y, x].max()), 100)
        self.assertGreater(int(np.abs(self.picture("instagram").astype(int) - plain["instagram"].astype(int)).max()), 30)
        self.assertEqual(sorted(p.name for p in self.marks.out.iterdir()), ["marks.json", "patch-1.npz"])  # no half-written file left

    def test_a_stop_during_the_repair_writes_nothing_and_keeps_what_was_filled(self):
        self.marks.put(1, {"marks": [MARK, FAR]})
        fill, asked = self.marks.fill, []
        self.marks.remember = True

        def stopping(tile, hidden):
            asked.append(1)
            self.scan.stop_export()
            return fill(tile, hidden)

        self.marks.fill = stopping
        self.assertEqual(self.scan.export([1], "tiff"), [])
        self.assertTrue(self.scan.export_stopped)
        self.assertEqual(self.scan.export_dust, {"repaired": [], "unrepaired": []})
        self.assertEqual(list((self.folder / "export").rglob("frame-*")), [])
        first = len(asked)
        self.marks.fill = lambda tile, hidden: (asked.append(1), fill(tile, hidden))[1]
        self.export("tiff")
        self.assertEqual((first, len(asked)), (1, 2))  # two places: the one filled before the stop is not asked for again
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})

    def test_a_stop_after_the_repair_does_not_call_a_dng_repaired(self):
        self.marks.put(1, {"marks": [MARK]})
        mend = dust.Marks.mend

        def then_stop(*args, **kwargs):
            done = mend(*args, **kwargs)
            self.scan.stop_export()
            return done

        with mock.patch.object(dust.Marks, "mend", then_stop):
            out = self.scan.export_many([1], [{"format": "dng"}, {"format": "jpeg"}])
        self.assertEqual([o["files"] for o in out], [["export/dng/frame-1.dng"], []])
        self.assertEqual(self.scan.export_dust, {"repaired": [], "unrepaired": []})

    def test_a_stop_while_another_frame_is_repaired_does_not_wait_for_it(self):
        self.marks.put(1, {"marks": [MARK]})
        waits, got = threading.Event(), []
        busy = SimpleNamespace(acquire=lambda timeout: waits.set() or time.sleep(0.01), locked=lambda: True)  # the Dust page repairs, and goes on
        with mock.patch.object(self.marks, "mending", busy):
            t = threading.Thread(target=lambda: got.append(self.scan.export([1], "tiff")), daemon=True)
            t.start()
            self.assertTrue(waits.wait(20))
            self.scan.stop_export()
            t.join(20)
            self.assertFalse(t.is_alive())
        self.assertEqual((got, self.scan.export_stopped, self.scan.export_dust["unrepaired"]), ([[]], True, []))

    def test_the_state_says_how_far_the_repair_is(self):
        self.marks.put(1, {"marks": [MARK, FAR]})
        states, fill = [], self.marks.fill
        self.marks.fill = lambda tile, hidden: (states.append(dict(self.scan.export_state)), fill(tile, hidden))[1]
        self.export("tiff")
        self.assertGreater(len(states), 1)  # two places: the state at the second piece is that after the first
        last = states[-1]
        self.assertEqual({k: last[k] for k in ("running", "format", "frame", "at", "of", "what")},
                         {"running": True, "format": "tiff", "frame": 1, "at": 1, "of": 1, "what": "dust"})
        self.assertTrue(0 < last["done"] < last["total"], last)
        self.assertEqual(self.scan.export_state, {"running": False})

    def test_the_fill_runs_once_for_all_formats_and_for_the_page(self):
        self.marks.put(1, {"marks": [MARK]})
        tif = self.picture("tiff-prophoto")  # the patch is made for the first format, whichever it is
        made = self.calls
        self.assertGreater(made, 0)
        srgb = self.picture("tiff")
        for fmt in FORMATS:
            self.export(fmt)
            self.assertEqual(self.scan.export_dust["repaired"], [1], fmt)
        self.assertEqual(self.calls, made)
        self.assertTrue(np.array_equal(self.picture("tiff-prophoto"), tif))
        self.marks.repair(1)  # the Repair of the Dust page takes the same patch
        self.assertEqual(self.calls, made)
        self.assertTrue(np.array_equal(read_tiff(self.marks.out / "repaired-1.tif"), srgb))
        self.assertTrue((self.marks.out / "repaired-1.jpg").is_file())
        self.assertTrue(self.marks.is_repaired(1))
        self.assertEqual(self.marks.kept(1)["repaired"]["marks"], 1)
        self.marks.put(1, {"marks": [MARK, FAR]})  # other marks: another repair
        self.export("tiff")
        self.assertGreater(self.calls, made)

    def test_the_patch_made_for_prophoto_is_the_one_made_for_srgb(self):
        for settings in ({}, {"sharpen": 40, "grain": -20}):  # written in blocks, and filtered as one piece
            self.scan.put_settings(1, settings)
            self.marks.put(1, {"marks": [MARK]})
            self.export("tiff-prophoto")  # no patch yet: made on the sRGB twin of the frame, not on what is written
            first = self.patch()
            (self.marks.out / "patch-1.npz").unlink()
            self.export("tiff")
            for a, b in zip(first, self.patch()):
                self.assertTrue(np.array_equal(a, b), settings)

    def test_the_page_repairs_first_and_the_export_takes_it(self):
        self.marks.put(1, {"marks": [MARK]})
        self.marks.repair(1)
        made = self.calls
        got = self.picture("tiff")
        self.assertEqual(self.calls, made)
        self.assertTrue(np.array_equal(got, read_tiff(self.marks.out / "repaired-1.tif")))

    def test_with_detail_work_the_page_has_the_frame_of_the_export(self):
        self.scan.put_settings(1, {"sharpen": 40, "grain": -20})
        s = self.scan
        settings = s.look(s.settings(1))
        self.assertTrue(s.needs_grain(settings))
        self.assertTrue(np.array_equal(self.marks.words(1), self.picture("tiff")))
        self.marks.put(1, {"marks": [MARK]})
        got = self.picture("tiff")
        rows, cols, words = self.patch()
        self.assertTrue(np.array_equal(got[rows, cols], words))

    def test_the_page_and_the_srgb_twin_take_the_grain_level_of_the_export(self):
        """By what develop.developed is given: on this pass the grain level is flat, and the picture is the same
        with it and without."""
        self.scan.put_settings(1, {"sharpen": 40, "grain": -20})
        s = self.scan
        level = s.grain_level(1, s.look(s.settings(1)))
        self.assertIsNotNone(level)
        self.marks.put(1, {"marks": [MARK]})
        names = inspect.signature(develop.developed)
        given = lambda call: names.bind(*call.args, **call.kwargs).arguments  # noqa: E731
        with mock.patch.object(develop, "developed", wraps=develop.developed) as made:
            self.marks.words(1)  # the frame of the Dust page
            self.assertEqual(made.call_count, 1)
            self.assertIs(given(made.call_args)["grain"], level)
            made.reset_mock()
            self.export("tiff-prophoto")  # the frame that is written, then its sRGB twin for the repair
            self.assertEqual([given(c).get("space") for c in made.call_args_list], ["prophoto", None])
            for c in made.call_args_list:
                self.assertIs(given(c)["grain"], level)
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})

    def test_the_grain_of_a_slide_is_measured_in_the_contrast_it_is_shown_in(self):
        """look() counts a slide's contrast from the film's own; done twice (or clamped again) the grain was measured in a
        picture much flatter than the one that is sharpened."""
        s, names = self.scan, inspect.signature(develop.render_float)
        for contrast in (1.8, 0.6):
            settings = chain.slide(chain.clean({"contrast": contrast, "sharpen": 40}))
            with self.subTest(contrast), mock.patch.object(s, "film", "positive"), \
                    mock.patch.object(develop, "render_float", wraps=develop.render_float) as made:
                s.grain_level(1, settings)
                given = names.bind(*made.call_args.args, **made.call_args.kwargs).arguments["settings"]
                self.assertIsInstance(given, chain.Clean)
                self.assertEqual((given["contrast"], given["sharpen"]), (contrast / chain.CONTRAST, 0.0))


class Changed(Bed):
    def test_an_edit_after_marking_gives_the_page_and_the_export_the_new_frame(self):
        self.marks.put(1, {"marks": [MARK]})
        old = self.picture("tiff")
        made = self.calls
        jpg = self.marks.frame(1)
        self.assertEqual(self.marks.frame(1), jpg)  # kept while nothing changes
        self.scan.put_settings(1, {"brightness": 25})
        s = self.scan
        new = s.with_pass(lambda samples, data: develop.developed(data, s.windows[0], s.dpi, s.mirror, s.gains, s.numbers, 1, s.look(s.settings(1)), None))
        now = self.marks.frame(1)  # what GET /api/dust/frame/1.jpg sends
        self.assertNotEqual(now, jpg)
        shown = np.asarray(Image.open(io.BytesIO(now)).convert("RGB")).astype(int)
        self.assertLess(float(np.abs(shown - develop.to_8bit(new)).mean()), 3.0)
        self.assertGreater(float(np.abs(shown - develop.to_8bit(old)).mean()), 3.0)
        self.assertTrue(np.array_equal(self.marks.words(1), new))
        got = self.picture("tiff")
        self.assertGreater(self.calls, made)  # another picture: the repair is made again
        rows, cols, words = self.patch()
        mask = np.zeros(got.shape[:2], dtype=bool)
        mask[rows, cols] = True
        self.assertTrue(np.array_equal(got[~mask], new[~mask]))
        self.assertTrue(np.array_equal(got[rows, cols], words))

    def test_a_repair_is_not_the_repair_of_a_frame_edited_since(self):
        self.marks.put(1, {"marks": [MARK]})
        self.marks.repair(1)
        self.assertTrue(self.marks.is_repaired(1))
        self.assertEqual(self.marks.kept(1)["repaired"]["marks"], 1)
        h = Handler()
        dust.route(h, "GET", ["info"], self.scan)
        self.assertEqual(h.sent[1]["repaired"], [1])
        self.scan.put_settings(1, {"brightness": 25})
        self.assertTrue((self.marks.out / "repaired-1.jpg").is_file())  # still there, of the frame as it was
        self.assertFalse(self.marks.is_repaired(1))
        self.assertIsNone(self.marks.kept(1)["repaired"])
        dust.route(h, "GET", ["info"], self.scan)
        self.assertEqual((h.sent[0], h.sent[1]["repaired"]), (200, []))
        self.marks.repair(1)  # made again, it counts again
        self.assertTrue(self.marks.is_repaired(1))

    def test_the_key_of_a_frame(self):
        s = self.scan
        settings = s.look(s.settings(1))
        key = s.frame_key(1, settings)
        self.assertEqual(key, s.frame_key(1, settings))
        self.assertEqual(key, s.frame_key(1, {**settings, "patch": [0.1, 0.2, 0.5]}))  # where the patch of the picker lies changes no picture
        self.assertNotEqual(key, s.frame_key(2, settings))
        self.assertNotEqual(key, s.frame_key(1, {**settings, "brightness": 3}))
        with mock.patch.object(develop, "_code", "another"):  # the code that develops was changed
            self.assertNotEqual(key, s.frame_key(1, settings))
        self.marks.put(1, {"marks": [MARK]})
        self.export("tiff")
        made = self.calls
        with mock.patch.object(develop, "_code", "another"):
            self.export("tiff")
        self.assertGreater(self.calls, made)
        (self.folder / "pass.raw").rename(self.folder / "away.raw")  # a scan open from its cache alone
        self.assertNotEqual(key, s.frame_key(1, settings))
        h = Handler()
        dust.route(h, "GET", ["info"], s)
        self.assertEqual((h.sent[0], h.sent[1]["marked"], h.sent[1]["repaired"]), (200, {"1": 1}, []))
        dust.route(h, "GET", ["marks", "1"], s)
        self.assertEqual((h.sent[0], len(h.sent[1]["marks"])), (200, 1))

    def turned(self, mirror, rotation):
        """Where the speck lies in the frame mirrored and turned, from develop.orient on a picture of it."""
        w, h = self.scan.final_size(1, 0)
        at = np.zeros((h, w), dtype=bool)
        at[int(SPECK[1]), int(SPECK[0])] = True
        y, x = np.argwhere(develop.orient(at, mirror, rotation))[0]
        return x + 0.5, y + 0.5

    def test_a_turn_after_marking_carries_the_marks_over(self):
        x, y = int(SPECK[0]), int(SPECK[1])
        self.marks.put(1, {"marks": [MARK], "checked": [[270, 90, 300, 120]], "review": [{"box": [0, 0, 213, 145], "verdict": "good"}]})
        self.assertEqual(self.kept_file()["frames"]["1"]["size"], [427, 290])
        review = {90: [145, 0, 290, 213], 270: [0, 214, 145, 427], 180: [214, 145, 427, 290], 0: [0, 0, 213, 145]}  # the top left quarter
        for rotation in (90, 270, 180, 0):
            self.scan.put_settings(1, {"rotation": rotation})
            want = self.turned(False, rotation)
            got = self.picture("tiff")
            entry = self.kept_file()["frames"]["1"]
            self.assertEqual(entry["marks"][0]["points"], [list(want)], rotation)
            self.assertEqual((entry["rotation"], entry["size"]), (rotation, [427, 290] if rotation % 180 == 0 else [290, 427]))
            x0, y0, x1, y1 = entry["checked"][0]
            self.assertTrue(x0 < want[0] < x1 and y0 < want[1] < y1 and (x1 - x0) * (y1 - y0) == 900, entry["checked"])
            self.assertEqual((entry["review"][0]["box"], entry["review"][0]["verdict"]), (review[rotation], "good"), rotation)
            self.assertEqual(self.scan.export_dust["repaired"], [1])
            self.assertLess(int(got[int(want[1]), int(want[0])].max()), 20000, rotation)  # the speck is gone where it lies now
        self.assertEqual(self.kept_file()["frames"]["1"]["marks"][0]["points"], [list(SPECK)])  # all the way round: exactly back
        self.assertEqual(self.kept_file()["frames"]["1"]["checked"], [[270, 90, 300, 120]])
        self.assertEqual(self.kept_file()["frames"]["1"]["review"][0]["box"], [0, 0, 213, 145])
        self.assertLess(int(got[y, x].max()), 20000)

    def test_the_other_side_of_the_film_carries_the_marks_over(self):
        self.marks.put(1, {"marks": [MARK]})
        self.scan = self.open(mirror=True)
        self.scan.put_settings(1, {"rotation": 90})
        want = self.turned(True, 90)
        self.assertEqual(self.marks.kept(1)["marks"][0]["points"], [list(want)])
        got = self.picture("tiff")
        entry = self.kept_file()["frames"]["1"]
        self.assertEqual((entry["mirror"], entry["rotation"], entry["marks"][0]["points"]), (True, 90, [list(want)]))
        self.assertLess(int(got[int(want[1]), int(want[0])].max()), 20000)


class CutAnew(Bed):
    def cut(self, windows, origin=None):
        """The cut of the Cut table; the scan is opened again, as the editor does."""
        self.scan.put_cut([list(w) for w in windows], origin)
        self.scan = self.open()

    def on_film(self, n, x, y):
        """The place in the pass (line, pixel) of a point of frame n as it is now."""
        g = self.marks.geometry(n)
        w, (across, along) = g["window"], frames.picture_steps(self.scan.dpi, self.scan.width)
        r, c = develop.unoriented(develop.frame_size(w, self.scan.dpi, self.scan.width), g["mirror"], g["rotation"], x, y)
        return w[0] + c * along, w[2] + r * across

    def test_the_marks_go_with_the_film_when_a_frame_is_cut_anew(self):
        far = {"kind": "dust", "r": 4, "points": [[8, 100]]}  # in the 20 lines the new cut leaves out
        self.scan.put_settings(1, {"rotation": 90})
        w = self.marks.geometry(1)["size"][0]
        self.marks.put(1, {"marks": [{**MARK, "points": [[w - SPECK[1], SPECK[0]]]}, {**far, "points": [[w - 100, 8]]}], "checked": [[20, 60, 90, 120]]})
        places = [self.on_film(1, *m["points"][0]) for m in self.marks.entry(1)["marks"]]
        windows = list(self.scan.windows)
        a = windows[0]
        self.cut([(a[0] + 20, a[1] - 20, a[2] + 120, a[3])] + windows[1:], list(range(1, 7)))
        kept = self.marks.kept(1)
        self.assertNotIn("misfit", kept)
        self.assertEqual((len(kept["marks"]), len(kept["checked"])), (1, 1))
        for got, want in zip(self.on_film(1, *kept["marks"][0]["points"][0]), places[0]):
            self.assertAlmostEqual(got, want, delta=1.5)
        self.assertEqual([len(e["marks"]) for e in self.kept_file()["aside"]], [1])  # waits for a frame that reaches it
        self.export("tiff")
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})
        self.cut(windows, list(range(1, 7)))  # cut back: both are there, where they were
        back = sorted(self.on_film(1, *m["points"][0]) for m in self.marks.kept(1)["marks"])
        for got, want in zip(back, sorted(places)):
            self.assertAlmostEqual(got[0], want[0], delta=0.3)
            self.assertAlmostEqual(got[1], want[1], delta=1.5)
        self.assertEqual(len(back), 2)
        self.assertNotIn("aside", self.kept_file())

    def test_two_frames_made_one_and_one_made_two_keep_their_marks(self):
        self.marks.put(1, {"marks": [MARK]})
        self.marks.put(2, {"marks": [FAR]})
        w = list(self.scan.windows)
        places = [self.on_film(1, *SPECK), self.on_film(2, *FAR["points"][0])]
        self.cut([(w[0][0], w[1][1], *w[0][2:])] + w[2:], [1, 3, 4, 5, 6])
        self.assertEqual([tuple(round(v) for v in self.on_film(1, *m["points"][0])) for m in self.marks.kept(1)["marks"]],
                         [tuple(round(v) for v in p) for p in places])
        line = {"kind": "scratch", "r": 3, "points": [[5, 50], [800, 50]]}  # from the one picture into the other
        self.marks.put(1, {"marks": [*self.marks.kept(1)["marks"], line]})
        self.cut(w, [1, None, 2, 3, 4, 5])
        one, two = (self.marks.kept(n)["marks"] for n in (1, 2))
        self.assertEqual([m["kind"] for m in one + two], ["dust", "scratch"] * 2)
        size = self.marks.geometry(2)["size"]
        self.assertTrue(all(0 <= x <= size[0] and 0 <= y <= size[1] for m in two for x, y in m["points"]))

    def test_a_record_of_another_cut_is_written_without_the_repair_and_says_so(self):
        """A record that does not say its size and side cannot be carried over (one of an early version)."""
        self.marks.out.mkdir()
        a = self.scan.windows[0]
        old = {"size": [427, 290], "window": [a[0] + 20, a[1] - 20, a[2], a[3]], "marks": [MARK]}
        self.marks.file.write_text(json.dumps({"frames": {"1": old}}))
        with mock.patch.object(dust, "_open", None):
            self.scan = self.open()
            was = self.marks.file.read_bytes()
            self.export("tiff")
            self.assertIn("cut anew", self.scan.export_dust["unrepaired"][0]["why"])
            kept = self.marks.kept(1)
            self.assertEqual((kept["marks"], kept["repaired"]), ([], None))
            self.assertIn("the 1 mark no longer fit", kept["misfit"])
            self.assertEqual(self.marks.file.read_bytes(), was)  # looking at it changes nothing
            h = Handler()
            dust.route(h, "POST", ["repair", "1"], self.scan)
            self.assertEqual(h.sent[0], 409)
            dust.route(Handler({"marks": [{"kind": "dust", "r": 4, "points": [[30, 40]]}]}), "PUT", ["marks", "1"], self.scan)
            doc = self.kept_file()
            self.assertEqual((doc["aside"][0]["frame"], doc["aside"][0]["marks"]), (1, [MARK]))
            self.assertEqual(doc["frames"]["1"]["marks"][0]["points"], [[30.0, 40.0]])

    def test_a_repair_that_is_stopped_leaves_the_frame_as_it_was_and_goes_on_from_there(self):
        marks, h = self.marks, Handler()
        marks.put(1, {"marks": [MARK, FAR]})
        marks.remember = True
        real = marks.fill

        def fill(tile, hidden):  # Stop is pressed while the first piece is made
            dust.route(h, "POST", ["stop"], self.scan)
            return real(tile, hidden)

        dust.route(h, "POST", ["stop"], self.scan)
        self.assertEqual(h.sent, (200, {"stopping": False}))  # nothing runs
        marks.fill = fill
        with mock.patch.object(dust, "MODEL", Path(__file__)):
            marks.job.update({"what": "repair", "frame": 1, "running": True, "stop": False, "stopped": False, "error": None})
            marks._run("repair", 1)
            self.assertEqual((marks.job["stopped"], marks.job["error"], marks.job["running"], self.calls), (True, None, False, 1))
            self.assertFalse((marks.out / "patch-1.npz").exists() or (marks.out / "repaired-1.jpg").exists())
            self.assertEqual(len(marks.kept(1)["marks"]), 2)
            marks.fill = real
            marks.job.update({"running": True, "stop": False, "stopped": False})
            marks._run("repair", 1)
        self.assertEqual((marks.job["stopped"], marks.job["error"], self.calls), (False, None, 2))  # only the second piece was asked for
        self.assertTrue(marks.is_repaired(1))

    def test_a_stop_keeps_the_pieces_of_the_repair_before(self):
        marks = self.marks
        marks.remember, real = True, marks.fill

        def repair():
            marks.job.update({"what": "repair", "frame": 1, "running": True, "stop": False, "stopped": False, "error": None})
            marks._run("repair", 1)

        with mock.patch.object(dust, "MODEL", Path(__file__)):
            marks.put(1, {"marks": [MARK, FAR]})
            repair()
            self.assertEqual(self.calls, 2)
            marks.put(1, {"marks": [{"kind": "dust", "r": 5, "points": [[180, 30]]}, MARK, FAR]})  # comes before the others
            marks.fill = lambda tile, hidden: (marks.stop(), real(tile, hidden))[1]
            repair()
            self.assertTrue(marks.job["stopped"])
            marks.fill = real
            repair()
        self.assertEqual((marks.job["stopped"], self.calls), (False, 3))  # each piece was asked for once

    def test_stop_ends_a_repair_that_waits_for_that_of_the_export(self):
        marks = self.marks
        marks.put(1, {"marks": [MARK]})
        marks.words(1)
        marks.job.update({"what": "repair", "frame": 1, "running": True, "stop": False, "stopped": False, "error": None})
        with marks.mending:  # the export repairs another frame
            t = threading.Thread(target=marks._run, args=("repair", 1))
            t.start()
            time.sleep(0.05)
            self.assertTrue(marks.stop())
            t.join(5)
            self.assertFalse(t.is_alive())
        self.assertEqual((marks.job["stopped"], self.calls), (True, 0))
        self.assertFalse(marks.mending.locked())

    def test_marks_of_a_frame_taken_out_come_back_with_a_frame_that_reaches_them(self):
        w = list(self.scan.windows)
        self.marks.put(6, {"marks": [MARK]})
        place = self.on_film(6, *SPECK)
        self.cut(w[:5], [1, 2, 3, 4, 5])
        short = (w[5][1] + 5, w[5][1] + 45, *w[5][2:])  # meets no frame that was
        self.cut(w[:5] + [short], [1, 2, 3, 4, 5, None])
        self.marks.put(6, {"marks": [{"kind": "dust", "r": 2, "points": [[4, 50]]}]})
        self.cut(w[:5] + [(w[5][0] - 5, *w[5][1:])], [1, 2, 3, 4, 5, None])
        self.assertIn(tuple(round(v) for v in place), [tuple(round(v) for v in self.on_film(6, *m["points"][0])) for m in self.marks.kept(6)["marks"]])

    def test_marks_follow_their_frame_when_the_numbers_change(self):
        """A frame taken out on the Cut table: the frames after it are the same pictures under other numbers."""
        other = {"kind": "scratch", "r": 3, "points": [[10, 10], [40, 12]]}
        self.marks.put(1, {"marks": [MARK]})
        self.marks.put(2, {"marks": [other]})
        windows = list(self.scan.windows)
        self.cut(windows[1:], [2, 3, 4, 5, 6])
        doc = self.kept_file()
        self.assertEqual(doc["frames"]["1"]["marks"], [other])  # what was frame 2
        self.assertEqual(doc["frames"]["1"]["window"], list(windows[1]))
        self.assertEqual([(e["frame"], e["marks"]) for e in doc["aside"]], [(1, [MARK])])  # its window is no more
        self.assertEqual(set(doc["frames"]), {"1"})
        self.assertNotIn("misfit", self.marks.kept(1))
        self.assertEqual(self.marks.kept(1)["marks"], [other])
        self.cut(windows, [None, 1, 2, 3, 4, 5])  # the frame is put back: every record to its window again
        doc = self.kept_file()
        self.assertEqual((doc["frames"]["1"]["marks"], doc["frames"]["2"]["marks"]), ([MARK], [other]))
        self.assertNotIn("aside", doc)
        self.export("tiff")
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})

    def test_marks_made_on_the_new_cut_are_there_in_the_old_one_too(self):
        self.marks.put(1, {"marks": [MARK]})
        windows = list(self.scan.windows)
        a = windows[0]
        self.cut([(a[0] + 20, a[1] - 20, a[2], a[3])] + windows[1:], list(range(1, 7)))
        new = {"kind": "dust", "r": 4, "points": [[30, 40]]}
        self.marks.put(1, {"marks": [*self.marks.kept(1)["marks"], new]})
        self.cut(windows, list(range(1, 7)))
        self.assertEqual([m["points"] for m in self.kept_file()["frames"]["1"]["marks"]], [[list(SPECK)], [[50.0, 40.0]]])

    def test_an_old_record_without_a_window(self):
        self.marks.out.mkdir()
        old = {"size": [427, 290], "mirror": False, "rotation": 0, "marks": [MARK], "repaired": {"marks": 1, "pixels": 99}}
        self.marks.file.write_text(json.dumps({"frames": {"1": old, "2": {**old, "size": [400, 290]}}}))
        with mock.patch.object(dust, "_open", None):
            marks = dust.marks_of(self.scan)
            kept = marks.kept(1)
            self.assertEqual((kept["marks"], kept["repaired"]), ([MARK], None))  # the repair kept says nothing of the frame of now
            self.assertEqual(marks.entry(1)["window"], list(self.scan.windows[0]))
            self.assertIn("cut anew", marks.kept(2)["misfit"])
            self.assertNotIn("window", marks.entry(2))
            self.scan.put_settings(1, {"rotation": 180})  # an old record is carried over a turn as well
            self.assertEqual(marks.kept(1)["marks"][0]["points"], [[427 - SPECK[0], 290 - SPECK[1]]])


class NoModel(Bed):
    def test_a_marked_frame_is_written_unrepaired_and_the_answer_says_why(self):
        plain, plain_jpeg = self.picture("tiff"), self.picture("jpeg")
        self.marks.put(1, {"marks": [MARK]})
        self.marks.fill = None
        gone = Path(self.tmp.name) / "nothing" / "lama_fp32.onnx"
        there = Path(self.tmp.name) / "lama_fp32.onnx"
        there.write_bytes(b"")
        with mock.patch.object(dust, "lama", REAL_LAMA), mock.patch.object(dust, "_lama", None):
            with mock.patch.object(dust, "MODEL", gone):
                self.assertTrue(np.array_equal(self.picture("tiff"), plain))
                self.assertEqual(self.scan.export_dust["repaired"], [])
                self.assertEqual(self.scan.export_dust["unrepaired"][0]["frame"], 1)
                self.assertIn("no model", self.scan.export_dust["unrepaired"][0]["why"])
                self.export("tiff", 2)  # a frame without marks: nothing to say
                self.assertEqual(self.scan.export_dust, {"repaired": [], "unrepaired": []})
            with mock.patch.object(dust, "MODEL", there), mock.patch.dict(sys.modules, {"onnxruntime": None}):
                self.assertTrue(np.array_equal(self.picture("jpeg"), plain_jpeg))
                self.assertIn("onnxruntime", self.scan.export_dust["unrepaired"][0]["why"])
            self.assertFalse((self.marks.out / "patch-1.npz").exists())
            self.marks.fill = self.fill
            repaired = self.picture("tiff")  # the patch is made and kept
            self.marks.fill = None
            with mock.patch.object(dust, "MODEL", gone):
                self.assertTrue(np.array_equal(self.picture("tiff"), repaired))  # a kept patch needs no model
                self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})
        self.assertFalse(np.array_equal(repaired, plain))


class Damaged(Bed):
    def test_an_empty_or_cut_short_kept_file_is_made_again(self):
        self.marks.put(1, {"marks": [MARK]})
        repaired = self.picture("tiff")
        frame = self.marks.words(1).copy()  # keeps frame-1.npy
        for name, again in (("patch-1.npz", lambda: self.picture("tiff")), ("frame-1.npy", lambda: self.marks.words(1))):
            path = self.marks.out / name
            for kept in (b"", path.read_bytes()[:20]):
                path.write_bytes(kept)
                got = again()
                self.assertTrue(np.array_equal(got, repaired if name.startswith("patch") else frame))
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})

    def test_a_record_that_is_not_a_record_of_marks_is_kept_aside_and_the_export_goes_on(self):
        plain = self.picture("tiff")
        for text in ("[]", '{"frames": []}', '{"frames": {"1": 5}}', "7"):
            self.marks.file.parent.mkdir(exist_ok=True)
            self.marks.file.write_text(text)
            dust._open = None  # the editor started anew: a record it holds is not read again when the scan is opened again
            self.scan = self.open()
            self.assertEqual(self.marks.data, {"frames": {}})
            self.assertEqual((self.marks.out / "marks.json.bak").read_text(), text)
            self.assertTrue(np.array_equal(self.picture("tiff"), plain))

    def test_whatever_breaks_in_the_dust_step_the_file_is_written_and_the_frame_listed(self):
        plain = self.picture("tiff")
        self.marks.put(1, {"marks": [MARK]})
        with mock.patch.object(dust.Marks, "mend", side_effect=AttributeError("odd")):
            self.assertTrue(np.array_equal(self.picture("tiff"), plain))
        self.assertEqual(self.scan.export_dust, {"repaired": [], "unrepaired": [{"frame": 1, "why": "odd"}]})

    def test_a_model_that_cannot_be_loaded_says_so(self):
        self.marks.put(1, {"marks": [MARK]})
        self.marks.fill = None
        there = Path(self.tmp.name) / "lama_fp32.onnx"
        there.write_bytes(b"not a model")

        class Runtime:
            @staticmethod
            def InferenceSession(*a, **k):
                raise RuntimeError("invalid protobuf")

        with mock.patch.object(dust, "lama", REAL_LAMA), mock.patch.object(dust, "_lama", None), mock.patch.object(dust, "MODEL", there), \
                mock.patch.dict(sys.modules, {"onnxruntime": Runtime}):
            self.export("tiff")
        self.assertIn("cannot be loaded", self.scan.export_dust["unrepaired"][0]["why"])
        self.assertIn("invalid protobuf", self.scan.export_dust["unrepaired"][0]["why"])


class Together(Bed):
    """Scan.export_many: each file of the formats exported at once is, byte for byte, the file of that format exported
    alone. Two TIFFs or a TIFF with a JPEG take other ways through it than one format does: the frame developed once
    for one space, or rendered once and burned for both."""

    def same_as_alone(self, formats, n=1):
        alone = {}
        for fmt in formats:
            path = self.export(fmt, n)
            alone[fmt] = path.read_bytes()
            path.unlink()  # the export at once writes its own files
        out = self.scan.export_many([n], [{"format": fmt} for fmt in formats])
        self.assertEqual([o["format"] for o in out], list(formats))
        for o in out:
            self.assertEqual(len(o["files"]), 1, o)
            self.assertEqual((self.folder / o["files"][0]).read_bytes(), alone[o["format"]], o["format"])
        self.assertEqual(self.scan.export_state, {"running": False})

    def test_formats_at_once_are_the_formats_alone(self):
        self.same_as_alone(FORMATS)
        self.same_as_alone(("tiff", "jpeg"))  # one space: one frame for both files
        self.same_as_alone(("tiff", "tiff-prophoto"))  # both spaces: one render, two burns

    def test_with_a_repair_a_turn_and_the_other_side_of_the_film(self):
        self.scan = self.open(mirror=True)
        self.marks.put(1, {"marks": [MARK]})
        self.scan.put_frame_settings(1, {**self.scan.settings(1), "rotation": 90})
        self.same_as_alone(FORMATS)
        self.assertEqual(self.scan.export_dust, {"repaired": [1], "unrepaired": []})


class Page(unittest.TestCase):
    """The text of the page's scripts: what they have to do for the repair."""

    STATIC = ROOT / "app" / "static"

    def read(self, name):
        return (self.STATIC / name).read_text(encoding="utf-8")

    def test_the_export_asks_how_far_it_is_and_says_what_was_not_repaired(self):
        js = self.read("export.js")
        self.assertIn('fetch("/api/export")', js)  # the state, while the POST is out
        self.assertIn("setInterval", js)
        self.assertIn("clearInterval(poll)", js)
        self.assertIn("Repairing dust", js)
        self.assertIn("Dust NOT repaired in frame", js)
        self.assertIn("Dust repaired in frame", js)
        said = js[js.index("const dust = dustText(done)"):]
        self.assertRegex(said, r'note\(`[^`]*\$\{dust \?')  # in the line itself, not in its tooltip
        self.assertRegex(said, r'\$\("saved"\)\.textContent = `[^;]*\$\{dust \?')  # and in the footer the Edit window shows

    def test_the_dust_page_waits_for_the_corrections_to_be_saved(self):
        tabs = self.read("tabs.js")
        wait, load = tabs.index("window.optiscanSave?.()"), tabs.index("dust.src = ")
        self.assertLess(wait, load)
        self.assertIn('if (now !== "dust") return;', tabs[wait:load])  # not for a page left meanwhile
        main = self.read("main.js")
        save = main[main.index("window.optiscanSave = "):]
        self.assertLess(save.index("await saving;"), save.index("if (dirty.size && (last || !between)) await save();"))  # the save on its way, then what is left
        self.assertIn("saving = Promise.allSettled([saving, sent]);", main)

    def test_the_dust_page_says_what_it_shows_and_when_marks_do_not_fit(self):
        page = self.read("dust.html")
        self.assertNotIn("as scanned", page)
        self.assertIn("as it is developed now", page)
        self.assertIn("kept.misfit", page)
        self.assertIn("the old marks are kept aside in marks.json", page)


if __name__ == "__main__":
    unittest.main()
