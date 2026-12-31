"""What is learned from the exported frames (app/scans/learn.py) and offered for others: the examples kept in the scans folder, the
corrections reckoned from them, and that no picture changes before the person applies them. Every example here is made
up; the pass is the small one of tests/editor/test_open_speed.py."""

import gc
import io
import json
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

from app import server
from app.scanning import joins, scanner
from app.scans import learn, openscan
from app.system import support
from optiscan.picture import chain, develop
from tests.editor.test_open_speed import WINDOWS, small_pass

ROOT = Path(__file__).resolve().parents[2]
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
TONES = [[-0.1, 0.32, 0.40], [0.0, 0.40, 0.45], [0.1, 0.48, 0.50], [0.02, 0.44, 0.38]]


def made(strip, frame, settings, tone=(0.0, 0.4, 0.45), film="colour", model="135"):
    return learn.example(f"{strip}/{frame}", strip, film, model, list(tone), {}, settings)


def strips(count, settings, frames=4, **kw):
    """`count` strips of `frames` frames; settings: of every frame, or a function (strip, frame, tone) that gives them."""
    return [made(f"s{s}", f, settings(s, f, TONES[f % 4]) if callable(settings) else settings, TONES[f % 4], **kw) for s in range(count) for f in range(frames)]


class Numbers(unittest.TestCase):
    """A correction as a row of numbers and back."""

    def test_there_and_back(self):
        for s in ({}, {"brightness": -12, "contrast": 2.05, "saturation": 0.9}, {"cmy": [4, 0, 1.5]}, {"sharpen": 30, "grain": -20, "microcontrast": 15},
                  {"ranges": {"shadows": {"cmy": [0, 3, 0], "brightness": 5}, "mids": {}, "highs": {"brightness": -7.5}}},
                  {"curves": {"master": [[0, 0.02], [0.25, 0.2], [0.5, 0.5], [0.75, 0.8], [1, 1]], "blue": [[0, 0.05], [0.25, 0.28], [0.5, 0.52], [0.75, 0.76], [1, 1]]}}):
            with self.subTest(s):
                self.assertEqual(learn.corrections(learn.look(learn.vector(s))), learn.corrections(s))

    def test_auto_and_the_same_added_to_all_three_colours_are_no_correction(self):
        for s in ({}, {"cmy": [5, 5, 5]}, {"rotation": 90, "patch": [0.2, 0.3, 0.4]}):
            self.assertFalse(learn.vector(s).any(), s)

    def test_a_start_is_never_more_than_a_small_correction(self):
        for sign in (1, -1):
            v = learn.vector(learn.look(np.full(learn.SIZE, sign * 1000.0)))
            self.assertTrue((np.abs(v) <= learn._MOST / learn._UNIT + 0.01).all())
        self.assertEqual(learn.corrections(learn.look(np.full(learn.SIZE, np.nan))), learn.NONE)

    def test_a_grain_whose_slider_is_hidden_is_left_out(self):
        v = learn.vector({"grain": 30, "sharpen": 20})
        self.assertEqual([learn.look(v, grain)["grain"] for grain in (True, False)], [30, 0])
        self.assertEqual(learn.look(v, False)["sharpen"], 20)

    def test_every_setting_is_learned_or_left_out_on_purpose(self):
        """A setting added to a frame has to be thought of here too."""
        self.assertEqual(set(chain.clean({})), {"brightness", "contrast", "saturation", "cmy", "ranges", "curves", "sharpen", "grain", "microcontrast", "rotation", "patch", "highlights", "shadows"})
        self.assertEqual(learn.look(learn.vector({"highlights": -50}), True)["highlights"], 0)  # what lies in the lights of one frame says nothing of the next


AUTO_GIVES = [[-0.1612, 0.3645, 0.8487], [-0.0002, 0.4207, 0.8205], [0.1488, 0.4656, 0.8093]]  # learn.tone of the three pictures below


class Auto(unittest.TestCase):
    def test_what_auto_gives_has_not_changed(self):
        """The examples say what the person did after this very Auto. A failure here means that Auto develops otherwise now: if that
        is meant, raise learn.AUTO (the earlier examples are then passed over) and write the new numbers."""
        rng = np.random.default_rng(3)
        pics = []
        for i in range(3):
            y, x = np.mgrid[0:240, 0:360]
            level = (9000 + 3000 * i) + 14000 * (0.5 + 0.5 * np.sin(y / 40 + x / 55))
            pics.append((level[..., None] * np.array([1.0, 0.8, 0.6]) * rng.uniform(0.98, 1.02, (240, 360, 3))).astype(np.float32))
        numbers = develop.measure(pics, None, False, auto=True)
        got = [learn.tone(develop.density(learn.sample(p), numbers, n), numbers, n) for n, p in enumerate(pics, 1)]
        self.assertEqual(learn.AUTO, 1)
        np.testing.assert_allclose(got, AUTO_GIVES, atol=0.003)


class Learned(unittest.TestCase):
    """learn.Model: the corrections offered for a frame."""

    def start(self, examples, tone=TONES[1], **kw):
        return learn.Model(examples).start(list(tone), **kw)

    def test_nothing_before_the_second_strip(self):
        self.assertIsNone(self.start([]))
        self.assertIsNone(self.start(strips(1, {"contrast": 2.3, "brightness": 15, "cmy": [8, 0, 0]}, frames=12)))

    def test_strips_that_contradict_each_other_teach_nothing(self):
        self.assertIsNone(self.start(strips(2, lambda s, f, t: {"contrast": 1.8 + (0.4 if s else -0.4), "cmy": [6, 0, 0] if s else [0, 0, 6]})))

    def test_frames_exported_as_auto_gave_them_teach_auto(self):
        self.assertIsNone(self.start(strips(8, {})))

    def test_the_more_strips_the_nearer_and_never_past_it(self):
        want, last = {"contrast": 2.2, "brightness": -16, "saturation": 0.8, "sharpen": 40}, 0.0
        for count in (2, 3, 5, 10, 20):
            got = learn.vector(self.start(strips(count, want)))
            part = float(got @ learn.vector(want) / (learn.vector(want) ** 2).sum())
            self.assertGreater(part, last, count)
            self.assertLess(part, 1.0, count)
            last = part
        self.assertLess(learn.vector(self.start(strips(2, want))) @ learn.vector(want) / (learn.vector(want) ** 2).sum(), 0.5)  # few: nearly Auto
        self.assertGreater(last, 0.8)

    def test_brightness_goes_by_how_the_picture_looks(self):
        """Dark pictures were made lighter and the others left alone: only a dark one starts lighter."""
        many = strips(10, lambda s, f, t: {"brightness": 20 if t[1] < 0.35 else 0})
        dark, light = self.start(many, TONES[0]), self.start(many, TONES[2]) or learn.NONE
        self.assertGreater(dark["brightness"], 8)
        self.assertLess(abs(light["brightness"]), 4)

    def test_colour_is_one_habit_and_never_goes_by_the_picture(self):
        """No balance from the subject: until 2026-12-13 it turned warm and green strips blue and violet. Even when the person's own
        corrections went by the picture, every frame starts with the same colour."""
        many = strips(10, lambda s, f, t: {"cmy": [10, 0, 0] if t[1] < 0.35 else [2, 0, 0], "saturation": 0.8, "brightness": 20 if t[1] < 0.35 else 0,
                                           "ranges": {"shadows": {"cmy": [0, 0, 6]}}, "curves": {"red": [[0, 0.05], [1, 1]]}})
        got = [self.start(many, t) for t in (*TONES, [-0.9, 0.05, 0.1], [0.9, 0.95, 0.9])]
        self.assertGreater(got[0]["cmy"][0], 1)
        for s in got[1:]:
            self.assertEqual((s["cmy"], s["saturation"], [s["ranges"][r]["cmy"] for r in chain.RANGES], [s["curves"][c] for c in ("red", "green", "blue")]),
                             (got[0]["cmy"], got[0]["saturation"], [got[0]["ranges"][r]["cmy"] for r in chain.RANGES], [got[0]["curves"][c] for c in ("red", "green", "blue")]))
        self.assertNotEqual(got[0]["brightness"], got[2]["brightness"])

    def test_one_kind_of_correction_does_not_lean_on_another(self):
        """A steady contrast is learned beside a colour that went another way on every strip."""
        s = self.start(strips(6, lambda s, f, t: {"contrast": 2.2, "cmy": [8, 0, 0] if s % 2 else [0, 8, 8]}))
        self.assertGreater(s["contrast"], 2.0)
        self.assertEqual(s["cmy"], [0, 0, 0])

    def test_a_picture_unlike_all_the_others_is_not_followed_beyond_them(self):
        many = strips(10, lambda s, f, t: {"brightness": round(200 * (0.4 - t[1]))})
        self.assertLessEqual(abs(self.start(many, [-3.0, 0.0, 1.0])["brightness"]), 16)

    def test_an_old_strip_gives_way(self):
        with mock.patch.object(learn, "STRIPS", 3):
            model = learn.Model(strips(6, {"contrast": 2.0}))
        self.assertEqual((model.strips, {e["strip"] for e in model.examples}), (3, {"s3", "s4", "s5"}))


class Kept(unittest.TestCase):
    """The examples in the scans folder."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scans = Path(tmp.name)
        self.file = self.scans / learn.FILE

    def test_the_last_export_of_a_frame_is_the_one_that_counts(self):
        for contrast in (2.0, 2.4):
            learn.add(self.scans, made("s", 1, {"contrast": contrast}))
        learn.add(self.scans, made("s", 2, {}))
        self.assertEqual([(e["frame"], e["settings"]["contrast"]) for e in learn.read(self.scans)], [("s/1", 2.4), ("s/2", 1.8)])
        self.assertEqual(learn.told(self.scans), {"frames": 2, "strips": 1})

    def test_numbers_only(self):
        learn.add(self.scans, made("s", 1, {"contrast": 2.0, "rotation": 90, "patch": [0.1, 0.2, 0.3]}))
        e = json.loads(self.file.read_text())
        self.assertEqual(set(e), {"frame", "strip", "film", "model", "version", "when", "tone", "auto", "settings"})
        self.assertNotIn("rotation", e["settings"])
        self.assertLess(self.file.stat().st_size, 1500)

    def test_lines_that_are_no_example_are_passed_over(self):
        good = json.dumps(made("s", 1, {"contrast": 2.0}))
        bad = ["", "no json", "[]", "{}", good[:50], json.dumps({**json.loads(good), "tone": [1, 2]}), json.dumps({**json.loads(good), "tone": [1, None, 2]}),
               json.dumps({**json.loads(good), "settings": {"cmy": "x"}}), json.dumps({**json.loads(good), "strip": 5})]
        self.file.write_text("\n".join([*bad, good, good[:80]]))
        self.assertEqual(len(learn.read(self.scans)), 1)
        learn.add(self.scans, made("s", 2, {}))  # after a line cut short
        self.assertEqual([e["frame"] for e in learn.read(self.scans)], ["s/1", "s/2"])

    def test_a_long_file_is_written_anew_without_what_no_longer_counts(self):
        with mock.patch.object(learn, "LINES", 20):
            for i in range(60):
                learn.add(self.scans, made("s", i % 3, {"brightness": i % 50}))
        self.assertLess(len(self.file.read_text().splitlines()), 40)
        self.assertEqual({e["frame"]: e["settings"]["brightness"] for e in learn.read(self.scans)}, {"s/0": 7, "s/1": 8, "s/2": 9})

    def test_each_kind_of_film_and_scanner_and_auto_for_itself(self):
        for e in (*strips(3, {"contrast": 2.4}), *strips(3, {"contrast": 1.4}, film="bw"), *strips(3, {"contrast": 1.2}, model="135i"),
                  *({**e, "strip": "old" + e["strip"], "frame": "old" + e["frame"], "version": 0} for e in strips(5, {"contrast": 1.0}))):
            learn.add(self.scans, e)
        self.assertEqual([learn.model(self.scans, *k).strips for k in (("colour", "135"), ("bw", "135"), ("colour", "135i"), ("positive", "135"))], [3, 3, 3, 0])
        self.assertGreater(learn.model(self.scans, "colour", "135").start(TONES[1])["contrast"], 1.8)
        self.assertLess(learn.model(self.scans, "bw", "135").start(TONES[1])["contrast"], 1.8)
        self.assertEqual(learn.told(self.scans)["strips"], 3)

    def test_colour_put_away_in_black_and_white_is_not_learned(self):
        e = made("s", 1, {"cmy": [9, 0, 0], "saturation": 0.3, "contrast": 2.2, "curves": {"red": [[0, 0.2], [1, 1]]}}, film="bw")
        self.assertEqual(e["settings"], learn.corrections({"contrast": 2.2}))

    def test_the_model_follows_the_file(self):
        for e in strips(3, {"contrast": 2.4}):
            learn.add(self.scans, e)
        first = learn.model(self.scans, "colour", "135")
        self.assertIs(learn.model(self.scans, "colour", "135"), first)
        learn.add(self.scans, made("s9", 1, {}))
        self.assertEqual(learn.model(self.scans, "colour", "135").strips, 4)
        learn.forget(self.scans)
        self.assertEqual((learn.model(self.scans, "colour", "135").strips, learn.told(self.scans), self.file.exists()), (0, {"frames": 0, "strips": 0}, False))
        learn.forget(self.scans)  # nothing there: no error

    def test_it_goes_along_to_another_scans_folder(self):
        old, new = self.scans / "a", self.scans / "b"
        old.mkdir(); new.mkdir()
        learn.add(old, made("s", 1, {}))
        self.assertEqual(server.carry_choices(old, new), [])
        self.assertEqual(learn.told(new), learn.told(old))
        learn.add(old, made("s", 2, {}))
        server.carry_choices(old, new)  # the new folder has its own by now
        self.assertEqual(learn.told(new)["frames"], 1)


class Bed(unittest.TestCase):
    """Scans of the made-up pass in a scans folder of their own."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.addCleanup(gc.collect)  # Windows removes no file that is mapped: what mocks and errors keep in a cycle goes first
        self.scans = Path(tmp.name) / "scans"
        self.scans.mkdir()
        p = mock.patch.object(scanner, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)

    def folder(self, name, where=None, windows=WINDOWS, **about):
        folder = (where or self.scans) / name
        folder.mkdir(parents=True)
        (folder / "pass.raw").write_bytes(small_pass())
        (folder / joins.CUT_FILE).write_text(json.dumps({"windows": windows}))
        if about:
            (folder / "scan.json").write_text(json.dumps(about))
        return folder

    def open(self, folder):
        scan = openscan.Scan(folder, False)
        scan.load()
        self.assertIsNone(scan.error)
        return scan

    def taught(self, settings=None, count=6):
        # tones of the made-up pass lie elsewhere than those of real frames: the examples have its own
        looks = getattr(Bed, "looks", None)
        if looks is None:
            with tempfile.TemporaryDirectory() as elsewhere:
                s = self.open(self.folder("x", Path(elsewhere)))
                looks = Bed.looks = [learn.tone(learn.sample(s.density[n]), s.numbers, n, s.look) for n in (1, 2, 3)]
        for s in range(count):
            for f, t in enumerate(looks):
                learn.add(self.scans, made(f"s{s}", f, settings or {"contrast": 2.2, "saturation": 0.8}, t))

    def choose(self, on):
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"learn": on}))


class Offered(Bed):
    """Scan.learned: what is offered for a frame, and that nothing changes by itself."""

    def test_off_until_it_is_switched_on(self):
        self.taught()
        scan = self.open(self.folder("a"))
        for said in (None, {}, {"learn": False}, {"learn": 1}, {"learn": "yes"}):
            with self.subTest(said):
                (self.scans / scanner.PREFS_FILE).unlink(missing_ok=True)
                if said is not None:
                    (self.scans / scanner.PREFS_FILE).write_text(json.dumps(said))
                self.assertEqual(scan.learned(1), {"on": False, "settings": None, "frames": 0, "strips": 0})

    def test_a_frame_is_autos_whatever_was_learned_until_it_is_applied(self):
        """The same picture, settings and files in the folder of the scan as without any example."""
        plain = self.open(self.folder("a"))
        auto = [plain.thumb(n) for n in (1, 2, 3)]
        self.choose(True)
        self.taught()
        scan = self.open(self.folder("b"))
        before = sorted(p.name for p in scan.dir.iterdir())
        offered = scan.learned(2)
        self.assertGreater(offered["settings"]["contrast"], 1.95)
        self.assertLess(offered["settings"]["saturation"], 0.95)
        self.assertEqual((offered["on"], offered["frames"], offered["strips"]), (True, 18, 6))
        self.assertEqual([scan.thumb(n) for n in (1, 2, 3)], auto)
        self.assertEqual([scan.settings(n) for n in (1, 2, 3)], [chain.clean({})] * 3)
        self.assertEqual(sorted(p.name for p in scan.dir.iterdir()), before)
        self.assertEqual(sorted(p.name for p in plain.dir.iterdir()), before)
        scan.put_settings(2, offered["settings"])  # what the button does
        self.assertNotEqual(scan.thumb(2), auto[1])
        self.assertEqual(learn.corrections(scan.settings(2)), offered["settings"])
        for change in (lambda: self.choose(False), lambda: learn.forget(self.scans)):  # applied, it is the person's
            change()
            self.assertEqual(learn.corrections(self.open(scan.dir).settings(2)), offered["settings"])
        scan.put_settings(2, {})
        self.assertEqual(scan.thumb(2), auto[1])

    def test_it_goes_by_the_auto_picture_not_by_the_corrections_the_frame_has(self):
        self.choose(True)
        self.taught()
        scan = self.open(self.folder("a"))
        first = scan.learned(1)
        scan.put_settings(1, {"brightness": 40, "contrast": 2.9, "cmy": [20, 0, 0]})
        self.assertEqual(scan.learned(1), first)

    def test_nothing_to_offer(self):
        self.choose(True)
        scan = self.open(self.folder("a"))
        self.assertEqual(scan.learned(1), {"on": True, "settings": None, "frames": 0, "strips": 0})
        self.taught(count=1)
        self.assertEqual(scan.learned(1), {"on": True, "settings": None, "frames": 3, "strips": 1})

    def test_a_slide_is_not_offered_what_was_learned_for_a_negative(self):
        self.choose(True)
        self.taught()
        scan = self.open(self.folder("a"))
        with mock.patch.object(scan, "film", "positive"):
            self.assertIsNone(scan.learned(2)["settings"])

    def test_the_report_of_a_problem_holds_no_example(self):
        self.taught()
        with zipfile.ZipFile(support.report(None, self.scans.parent / "logs", self.scans)) as z:
            self.assertFalse([n for n in z.namelist() if "learn" in n])


class Exported(Bed):
    """Where the examples come from."""

    def setUp(self):
        super().setUp()
        self.choose(True)

    def test_an_exported_frame_is_an_example(self):
        scan = self.open(self.folder("a", of="the-strip"))
        scan.put_settings(1, {"contrast": 2.3, "rotation": 90})
        self.assertEqual(learn.told(self.scans)["frames"], 0)  # corrected is not yet exported
        scan.export([1, 2], "jpeg")
        got = learn.read(self.scans)
        self.assertEqual([(e["frame"], e["strip"], e["settings"]["contrast"]) for e in got], [("the-strip/1", "the-strip", 2.3), ("the-strip/2", "the-strip", 1.8)])
        self.assertEqual(got[0]["auto"], {"exposure": scan.exposure, **scan.numbers["frames"][0]})
        again = self.open(self.folder("b", of="the-strip"))  # the same strip, scanned again
        again.put_settings(1, {"contrast": 1.6})
        again.export([1], "tiff")
        self.assertEqual(learn.told(self.scans), {"frames": 2, "strips": 1})
        self.assertEqual({e["frame"]: e["settings"]["contrast"] for e in learn.read(self.scans)}["the-strip/1"], 1.6)

    def test_with_the_learning_off_nothing_is_kept(self):
        self.choose(False)
        self.open(self.folder("a")).export([1], "jpeg")
        self.assertFalse((self.scans / learn.FILE).exists())

    def test_a_dng_alone_says_nothing_of_a_frame_nobody_corrected(self):
        scan = self.open(self.folder("a"))
        scan.put_settings(2, {"contrast": 2.0})
        scan.export([1, 2], "dng")
        self.assertEqual([e["frame"] for e in learn.read(self.scans)], ["a/2"])

    def test_a_scan_from_elsewhere_is_not_learned_from(self):
        scan = self.open(self.folder("someone", self.scans.parent / "elsewhere"))
        scan.put_settings(1, {"contrast": 2.6})
        scan.export([1], "jpeg")
        self.assertFalse((self.scans / learn.FILE).exists())

    def test_a_failure_of_the_learning_does_not_stop_an_export(self):
        scan = self.open(self.folder("a"))
        with mock.patch.object(learn, "add", side_effect=OSError("full")), mock.patch("sys.stderr", new_callable=io.StringIO) as said:
            self.assertEqual(len(scan.export([1], "jpeg")), 1)
        self.assertIn("full", said.getvalue())

    def test_from_the_exports_of_some_strips_to_the_button(self):
        """The whole way, as a person goes it: three strips corrected alike and exported, then a fourth."""
        for name in ("a", "b", "c"):
            scan = self.open(self.folder(name))
            for n in (1, 2, 3):
                scan.put_settings(n, {"contrast": 2.4})
            scan.export([1, 2, 3], "jpeg")
        got = self.open(self.folder("d")).learned(1)
        self.assertEqual((got["frames"], got["strips"]), (9, 3))
        self.assertGreater(got["settings"]["contrast"], 2.0)
        self.assertEqual({**got["settings"], "contrast": 1.8}, learn.NONE)  # and nothing else


class Served(Bed):
    def test_told_and_forgotten(self):
        self.taught(count=2)
        http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=http.serve_forever, daemon=True).start()
        self.addCleanup(http.server_close)
        self.addCleanup(http.shutdown)

        def ask(method, path="learned"):
            with urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{http.server_address[1]}/api/{path}", method=method)) as r:
                return json.loads(r.read())

        self.choose(True)
        self.addCleanup(setattr, server.Handler, "scan", server.Handler.scan)
        server.Handler.scan = self.open(self.folder("a"))
        self.assertEqual(ask("GET", "frame/1/learned"), server.Handler.scan.learned(1))
        self.assertIsNotNone(ask("GET", "frame/1/learned")["settings"])

        self.assertEqual(ask("GET"), {"frames": 6, "strips": 2})
        self.assertEqual(ask("DELETE"), {"frames": 0, "strips": 0})
        self.assertFalse((self.scans / learn.FILE).exists())


if __name__ == "__main__":
    unittest.main()
