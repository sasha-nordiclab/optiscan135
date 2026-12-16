"""The OpticFilm 8300i through pyopticfilm (optiscan/of8300i.py): its frames written as a strip that the editor reads
back exactly, the Station's Scan frame, the HTTP route, the command, and, where pyopticfilm is installed, its
simulated 8300i SE from the scan to the opened strip. No test sends anything to a scanner."""

import contextlib
import http.client
import io
import json
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import server  # noqa: E402
server.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
server.BACKGROUND = False  # and without work done ahead in a thread
import handover  # noqa: E402  (app/handover.py)
import scanner  # noqa: E402  (app/scanner.py)
from optiscan import __main__ as cli, detect, frames, models, of8300i  # noqa: E402
from optiscan.picture import develop, negative  # noqa: E402
from optiscan.usbio import ScannerNotFound  # noqa: E402

try:
    import pyopticfilm
except ImportError:  # the simulated 8300i is pyopticfilm's: those tests are skipped without it
    pyopticfilm = None


def frame(rows=180, cols=270, seed=0):
    """A made-up colour negative as pyopticfilm gives one (rows x columns x 3, linear 16-bit): an orange film base,
    a picture of slopes and a disc, the holder dark along the edges. Uneven in every direction, so that a turn or a
    mirror would show."""
    rng = np.random.default_rng(seed)
    y, x = np.mgrid[0:rows, 0:cols].astype(np.float32)
    picture = 0.35 + 0.4 * x / cols + 0.15 * y / rows + 0.25 * (((x - cols * 0.3) ** 2 + (y - rows * 0.4) ** 2) < (rows * 0.2) ** 2)
    base = np.array([52000, 30000, 17000], dtype=np.float32)
    rgb = base * (1.0 - 0.7 * picture[..., None]) + rng.normal(0, 150, (rows, cols, 3))
    rgb[:4], rgb[:, :5] = 500, 500  # the holder at the top and the left edge
    return np.clip(rgb, 0, 65535).astype(np.uint16)


def image(rgb, ir=None):
    return types.SimpleNamespace(rgb=rgb, ir=ir, dpi=3600, ir_tracks_image=False if ir is not None else None)


class FakeScanner:
    """In the place of pyopticfilm's Scanner: what of8300i.Driver calls, recorded; scan() gives the frames in turn."""

    def __init__(self, frames_=None, product=of8300i.PRODUCT_ID, fail=None, seconds=0.0):
        self.model = types.SimpleNamespace(usb_product_id=product, model="OpticFilm 8300i SE")
        self.frames, self.fail, self.seconds = list(frames_ or []), fail, seconds
        self.calls, self.closed = [], False

    def warmup(self):
        self.calls.append(("warmup",))

    def status(self):
        return types.SimpleNamespace(is_at_home=True, is_lamp_on=True, is_motor_enabled=False)

    def scan(self, progress=None, cancel=None, **kwargs):
        self.calls.append(("scan", kwargs))
        end = time.monotonic() + self.seconds
        while time.monotonic() < end:
            if cancel is not None and cancel.is_set():
                raise ScanCancelled("cancelled")
            time.sleep(0.01)
        if self.fail:
            raise self.fail
        for share in (0.0, 0.5, 1.0):
            if progress:
                progress(share)
        rgb = self.frames.pop(0) if self.frames else frame(seed=len(self.calls))
        return image(rgb, rgb[..., 1].copy() if kwargs.get("infrared") else None)

    def close(self):
        self.closed = True


class ScanCancelled(Exception):
    """Named as pyopticfilm's: the Station tells a cancel by the name."""


def wait_idle(station, seconds=20.0):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        s = station.snapshot()
        if not s["busy"]:
            return s
        time.sleep(0.02)
    raise AssertionError("the station stayed busy")


class Options(unittest.TestCase):
    def test_defaults_and_what_pyopticfilm_is_asked(self):
        o = of8300i.check({})
        self.assertEqual(o, of8300i.Options(3600, "single", 1, False))
        self.assertEqual(of8300i.scan_kwargs(o), {"resolution": 3600, "mode": "color", "infrared": False, "n_passes": 1})
        o = of8300i.check({"dpi": 7200, "exposure": "fixed", "passes": 3})
        self.assertEqual(of8300i.scan_kwargs(o), {"resolution": 7200, "mode": "color", "infrared": False, "n_passes": 3,
                                                  "multi_exposure": True, "me_long_mode": "fixed"})
        self.assertEqual(of8300i.describe(o), "7200 dpi, multi-exposure 4x, 3 passes")
        o = of8300i.check({"exposure": "adaptive", "infrared": True})
        self.assertEqual(of8300i.scan_kwargs(o), {"resolution": 3600, "mode": "color", "infrared": True, "n_passes": 1,
                                                  "multi_exposure": True, "me_long_mode": "adaptive"})
        self.assertEqual(of8300i.describe(o), "3600 dpi, multi-exposure, infrared")

    def test_what_is_refused(self):
        for bad in ({"dpi": 600}, {"dpi": True}, {"dpi": "3600"}, {"exposure": "long"}, {"passes": 0}, {"passes": 5},
                    {"passes": True}, {"dpi": 3600.0}, {"passes": 1.0}, {"infrared": 1},
                    {"passes": 2, "infrared": True}):  # pyopticfilm does not repeat the infrared pass
            with self.assertRaises(ValueError, msg=bad):
                of8300i.check(bad)
        with self.assertRaises(ValueError):
            of8300i.check([])


class OtherPrograms(unittest.TestCase):
    def ps(self, out):
        return mock.patch.object(of8300i.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, stdout=out))

    def test_a_scanning_program_is_found_by_its_process_and_named(self):
        with self.ps("/sbin/launchd\n/Applications/SilverFast 9/SilverFast 9.app/Contents/MacOS/SilverFast 9\n"):
            self.assertEqual(of8300i.other_app_running(), "SilverFast (SilverFast 9)")
        with self.ps("/Applications/VueScan.app/Contents/MacOS/VueScan\n"):
            self.assertEqual(of8300i.other_app_running(), "VueScan")
        with self.ps("/usr/bin/zsh\n/usr/sbin/cupsd\n"):
            self.assertIsNone(of8300i.other_app_running())
        with mock.patch.object(of8300i.subprocess, "run", side_effect=OSError("no ps")):
            self.assertIsNone(of8300i.other_app_running())  # pyopticfilm says so itself if it cannot claim the scanner


class Strip(unittest.TestCase):
    """add_frame writes what the editor's own functions (negative.window, develop.orient) read back as the very frame."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "strip"

    def shown(self, n):
        """Frame n as the editor shows and exports it before any setting: its window of pass.raw, mirrored as scan.json
        says and turned as edit.json says."""
        doc = frames.declared(self.folder / "pass.raw")
        width = frames.pass_width(self.folder / "pass.raw")
        data = np.fromfile(self.folder / "pass.raw", dtype="<u2").reshape(-1, width, 3)
        mirror = json.loads((self.folder / "scan.json").read_text())["mirror"]
        rotation = json.loads((self.folder / "edit.json").read_text())["frames"][str(n)]["rotation"]
        return develop.orient(negative.window(data, *doc["windows"][n - 1], doc["dpi"], False, None), mirror, rotation)

    def test_every_resolution_reads_back_as_the_frame(self):
        for dpi in of8300i.DPIS:
            with self.subTest(dpi=dpi):
                self.folder = Path(self.tmp.name) / f"strip-{dpi}"
                pictures = [frame(seed=1), frame(seed=2)[::-1].copy(), frame(seed=3)]
                for p in pictures:
                    of8300i.add_frame(self.folder, image(p), of8300i.Options(dpi=dpi))
                doc = frames.declared(self.folder / "pass.raw")
                self.assertEqual((doc["dpi"], len(doc["windows"])), (dpi, 3))
                for n, p in enumerate(pictures, 1):
                    self.assertTrue(np.array_equal(self.shown(n), p.astype(np.float32)), n)
                width = frames.pass_width(self.folder / "pass.raw")
                self.assertEqual(frames.pitch_dpi(dpi, width), dpi)  # what the exports write as their resolution
                self.assertEqual(frames.picture_steps(dpi, width), (of8300i.repeat(dpi), 1))

    def test_pass_json_and_the_first_turn(self):
        of8300i.add_frame(self.folder, image(frame()), of8300i.Options(3600, "adaptive", 2, False), scanner="OpticFilm 8300i SE")
        doc = json.loads((self.folder / "pass.json").read_text())
        self.assertEqual((doc["source"], doc["scanner"], doc["dpi"], doc["line_pixels"], doc["repeat"]),
                         (frames.FOREIGN, "OpticFilm 8300i SE", 3600, 270, 1))
        self.assertEqual(doc["frames"][0]["window"], [0, 180, 0, 270])
        self.assertEqual((doc["frames"][0]["exposure"], doc["frames"][0]["passes"]), ("adaptive", 2))
        self.assertEqual(doc["lines"], 180 + 24)  # red lags 24 lines at 3600: the editor takes the lag out again
        self.assertEqual((self.folder / "pass.raw").stat().st_size, doc["lines"] * 270 * 6)
        self.assertEqual(json.loads((self.folder / "scan.json").read_text()), {"mirror": True, "scanner": "OpticFilm 8300i SE"})
        self.assertEqual(json.loads((self.folder / "edit.json").read_text()), {"frames": {"1": {"rotation": 90}}})
        self.assertEqual(of8300i.count(self.folder), 1)
        self.assertEqual(frames.declared(self.folder / "pass.raw")["scanner"], "OpticFilm 8300i SE")

    def test_settings_side_and_cut_of_earlier_frames_stay(self):
        o = of8300i.Options()
        of8300i.add_frame(self.folder, image(frame()), o, mirror=False)
        (self.folder / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 0, "brightness": 12}}}))
        (self.folder / "cut.json").write_text(json.dumps({"windows": [[2, 170, 3, 260]]}))
        added = of8300i.add_frame(self.folder, image(frame(seed=5)), o, mirror=True)
        self.assertEqual(added["number"], 2)
        self.assertEqual(added["window"][0], 180 + 24 + of8300i.gap(3600))
        edits = json.loads((self.folder / "edit.json").read_text())["frames"]
        self.assertEqual(edits, {"1": {"rotation": 0, "brightness": 12}, "2": {"rotation": 90}})
        self.assertFalse(json.loads((self.folder / "scan.json").read_text())["mirror"])  # the strip keeps its side
        self.assertEqual(json.loads((self.folder / "cut.json").read_text())["windows"], [[2, 170, 3, 260], added["window"]])

    def test_a_frame_of_another_resolution_or_width_is_refused(self):
        of8300i.add_frame(self.folder, image(frame()), of8300i.Options(3600))
        size = (self.folder / "pass.raw").stat().st_size
        with self.assertRaises(ValueError):
            of8300i.add_frame(self.folder, image(frame()), of8300i.Options(1800))
        with self.assertRaises(ValueError):
            of8300i.add_frame(self.folder, image(frame(cols=280)), of8300i.Options(3600))
        self.assertEqual((self.folder / "pass.raw").stat().st_size, size)
        self.assertEqual(of8300i.count(self.folder), 1)

    def test_a_pass_of_the_135_is_never_added_to(self):
        self.folder.mkdir()
        (self.folder / "pass.raw").write_bytes(bytes(5184 * 6 * 10))
        with self.assertRaises(ValueError):
            of8300i.add_frame(self.folder, image(frame()), of8300i.Options())
        self.assertEqual((self.folder / "pass.raw").stat().st_size, 5184 * 6 * 10)
        self.assertIsNone(frames.declared(self.folder / "pass.raw"))

    def test_what_a_broken_write_left_goes_with_the_next_frame(self):
        of8300i.add_frame(self.folder, image(frame()), of8300i.Options())
        with open(self.folder / "pass.raw", "ab") as f:
            f.write(b"\x01" * 1000)  # a frame whose write broke off before pass.json heard of it
        second = frame(seed=9)
        of8300i.add_frame(self.folder, image(second), of8300i.Options())
        self.assertTrue(np.array_equal(self.shown(2), second.astype(np.float32)))
        self.assertEqual((self.folder / "pass.raw").stat().st_size, json.loads((self.folder / "pass.json").read_text())["lines"] * 270 * 6)

    def test_the_first_turn_goes_by_the_place_in_the_persons_cut(self):
        for seed in (1, 2, 3):
            of8300i.add_frame(self.folder, image(frame(seed=seed)), of8300i.Options())
        windows = [f["window"] for f in of8300i.side(self.folder)["frames"]]
        (self.folder / "cut.json").write_text(json.dumps({"windows": [windows[0], windows[2]]}))  # the second was taken out
        (self.folder / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 90}, "2": {"rotation": 90}}}))
        of8300i.add_frame(self.folder, image(frame(seed=4)), of8300i.Options())
        self.assertEqual(len(json.loads((self.folder / "cut.json").read_text())["windows"]), 3)
        self.assertEqual(json.loads((self.folder / "edit.json").read_text())["frames"]["3"], {"rotation": 90})

    def test_a_frame_that_cannot_be_written_leaves_the_strip_as_it_was(self):
        o, real = of8300i.Options(), of8300i._write_json

        def full(path, doc):
            if path.name == of8300i.SIDE:
                raise OSError(28, "No space left on device")
            real(path, doc)
        with mock.patch.object(of8300i, "_write_json", full), self.assertRaises(OSError):
            of8300i.add_frame(self.folder, image(frame()), o)
        self.assertFalse(self.folder.exists())
        first = frame()
        of8300i.add_frame(self.folder, image(first, ir=first[..., 0]), o)
        (self.folder / "cut.json").write_text(json.dumps({"windows": [[0, 180, 0, 270]]}))
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        with mock.patch.object(of8300i, "_write_json", full), self.assertRaises(OSError):
            of8300i.add_frame(self.folder, image(frame(seed=2)), o)
        self.assertEqual({p.name: p.read_bytes() for p in self.folder.iterdir()}, before)

    def test_infrared_lies_on_the_lines_of_its_frame(self):
        o = of8300i.Options(dpi=1800)
        first, second = frame(seed=1), frame(seed=2)
        of8300i.add_frame(self.folder, image(first), o)  # no infrared
        of8300i.add_frame(self.folder, image(second, ir=second[..., 0].copy()), o)
        doc = json.loads((self.folder / "pass.json").read_text())
        width, lines = doc["line_pixels"], doc["lines"]
        ir = np.fromfile(self.folder / "infrared.raw", dtype="<u2").reshape(-1, width)
        self.assertEqual(ir.shape[0], lines)
        x0, x1, y0, y1 = doc["frames"][1]["window"]
        self.assertTrue(np.array_equal(ir[x0:x1, y0:y1:2], second[..., 0]))
        self.assertFalse(ir[: doc["frames"][0]["window"][1]].any())
        self.assertEqual([f["infrared"] for f in doc["frames"]], [False, True])
        of8300i.add_frame(self.folder, image(frame(seed=3)), o)  # and the file follows the strip after it
        self.assertEqual((self.folder / "infrared.raw").stat().st_size, json.loads((self.folder / "pass.json").read_text())["lines"] * width * 2)

    def test_a_plane_that_does_not_fit_the_frame_is_left_out(self):
        rgb = frame()
        of8300i.add_frame(self.folder, image(rgb, ir=np.zeros((10, 10), np.uint16)), of8300i.Options())
        self.assertFalse((self.folder / "infrared.raw").exists())
        self.assertFalse(json.loads((self.folder / "pass.json").read_text())["frames"][0]["infrared"])

    def test_new_folders_do_not_meet(self):
        scans = Path(self.tmp.name)
        with mock.patch.object(of8300i.time, "strftime", return_value="20261215-120000"):
            a = of8300i.new_folder(scans)
            a.mkdir()
            b = of8300i.new_folder(scans)
        self.assertEqual((a.name, b.name), ("20261215-120000-8300i", "20261215-120000-8300i-2"))


class Opened(unittest.TestCase):
    """The editor (app/server.py) opens a strip of the 8300i: its frames where pass.json says, at its resolution, without
    the 135's streaks and calibration; the hand-over to NegPy and the export see the frames as pyopticfilm gave them."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scans = Path(self.tmp.name) / "scans"
        self.folder = self.scans / "20261215-120000-8300i"
        p = mock.patch.object(server, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)
        self.pictures = [frame(260, 390, seed=1), frame(260, 390, seed=2)]  # large enough for a cut at 1800 dpi (validate_windows)
        for rgb in self.pictures:
            of8300i.add_frame(self.folder, image(rgb), of8300i.Options(1800), scanner="OpticFilm 8300i SE")

    def open(self):
        mirror = json.loads((self.folder / "scan.json").read_text())["mirror"]
        scan = server.Scan(self.folder, mirror)
        scan.load()
        self.assertIsNone(scan.error)
        return scan

    def test_frames_resolution_and_no_streaks(self):
        s = self.open()
        self.assertEqual((s.dpi, len(s.windows), s.scanner_model), (1800, 2, "OpticFilm 8300i SE"))
        self.assertTrue((s.gains == 1).all())  # its scanner's shading took the streaks out: none of the 135's finder
        self.assertEqual(s.windows, frames.declared(self.folder / "pass.raw")["windows"])
        self.assertEqual(s.info()["scanner"], "OpticFilm 8300i SE")
        self.assertEqual([f["full"] for f in s.info()["frames"]], [[260, 390], [260, 390]])  # columns, rows before the turn
        self.assertFalse((self.folder / "app-cache-2" / "gains.npy").exists())
        again = self.open()  # from the cache this time
        self.assertEqual(again.windows, s.windows)
        self.assertTrue((again.gains == 1).all())

    def test_a_frame_added_after_opening_is_there_when_opened_again(self):
        """The strip grows in the same pass.raw: what the editor kept of the shorter strip is not taken for the longer."""
        s = self.open()
        before = s.table_jpg(raw=True)  # the pictures of the pass the Scan and Cut windows ask for
        s.table_jpg()
        third = frame(260, 390, seed=3)
        of8300i.add_frame(self.folder, image(third), of8300i.Options(1800))
        again = self.open()
        self.assertEqual(len(again.windows), 3)
        self.assertEqual(again.info()["lines"], json.loads((self.folder / "pass.json").read_text())["lines"])
        self.assertEqual(sorted(p.name for p in self.folder.glob("app-cache*")), ["app-cache-2", "app-cache-3"])  # the shorter one may still be in use
        from PIL import Image
        with Image.open(io.BytesIO(again.table_jpg(raw=True))) as im, Image.open(io.BytesIO(before)) as was:
            self.assertGreater(im.size[1], was.size[1] * 1.4)  # the picture of the pass has the third frame's lines too

    def test_settings_saved_while_a_frame_comes_in_lose_nothing(self):
        s = self.open()
        of8300i.add_frame(self.folder, image(frame(260, 390, seed=3)), of8300i.Options(1800))
        s.put_settings(1, {"rotation": 180})  # the Scan of two frames, still open
        saved = json.loads((self.folder / "edit.json").read_text())["frames"]
        self.assertEqual((saved["1"]["rotation"], saved["3"]["rotation"]), (180, 90))
        with self.assertRaises(ValueError):
            s.put_cut([list(w) for w in s.windows])  # a cut of the shorter strip would drop the new frame

    def test_the_135s_calibration_is_not_laid_on_it(self):
        doc = {"width": frames.pass_width(self.folder / "pass.raw"), "columns": [[10, 0]], "date": "2026-12-01"}
        (self.scans / scanner.CALIBRATION_FILE).write_text(json.dumps(doc))
        s = self.open()
        self.assertIsNone(s.calibration)

    def test_the_hand_over_gives_the_frame_turned_back(self):
        s = self.open()
        words, dpi = handover.frame_of_scan(s, 2)
        self.assertEqual(dpi, 1800)
        # mirrored as the scan says and not yet turned: a quarter turn of the frame (develop.orient turns it back)
        self.assertTrue(np.array_equal(np.rot90(words, -1), self.pictures[1]))

    def test_the_export_is_landscape_and_the_dng_names_the_scanner(self):
        s = self.open()
        files = s.export([1, 2], "tiff")
        self.assertEqual(len(files), 2)
        from PIL import Image
        with Image.open(self.folder / files[0]) as im:
            self.assertEqual(im.size, (390, 260))
        with mock.patch.object(server.dng, "write") as write:
            s.export([1], "dng")
        self.assertEqual(write.call_args.kwargs["model"], "OpticFilm 8300i SE")
        self.assertEqual(write.call_args.args[1:3], (390, 260))

    def test_auto_crop_and_find_again_keep_to_its_frames(self):
        s = self.open()
        out = s.auto_cut(0)
        self.assertEqual(len(out["windows"]), 2)
        for w, d in zip(out["windows"], frames.declared(self.folder / "pass.raw")["windows"]):
            self.assertTrue(d[0] <= w[0] < w[1] <= d[1] and d[2] <= w[2] < w[3] <= d[3], (w, d))
        s.reset_cut()
        self.assertEqual(self.open().windows, frames.declared(self.folder / "pass.raw")["windows"])

    def test_calibration_from_this_scan_is_refused(self):
        h = server.Handler.__new__(server.Handler)
        replies = []
        h.json = lambda obj, status=200: replies.append((status, obj))
        h.calibrate_from({"name": self.folder.name})
        self.assertEqual(replies[0][0], 400)
        self.assertIn("another scanner", replies[0][1]["error"])


class Station(unittest.TestCase):
    """Scan frame in the editor's Station (app/scanner.py): the 8300i through its Driver, never the 135's sequences."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scans = Path(self.tmp.name)
        self.fake = FakeScanner()
        self.opened = []

        def open_scanner():
            self.opened.append(1)
            return self.fake

        self.make = lambda report: of8300i.Driver(report=report, open_scanner=open_scanner, app_running=lambda: None)
        self.station = scanner.Station(self.make, self.scans)

    def connect(self):
        self.assertTrue(self.station.prepare())
        s = wait_idle(self.station)
        self.assertTrue(s["connected"], s)
        return s

    def scan(self, **options):
        self.assertTrue(self.station.scan_8300i(options))
        return wait_idle(self.station)

    def test_connect_warms_it_up_and_says_what_it_is(self):
        s = self.connect()
        self.assertEqual((s["kind"], s["model"], s["holder"], s["error"]), ("8300i", "OpticFilm 8300i SE", None, None))
        self.assertEqual(self.fake.calls, [("warmup",)])
        self.assertIn("Scan frame", s["message"])
        self.connect()  # Connect again reads it again: no second warm-up
        self.assertEqual((len(self.opened), self.fake.calls), (1, [("warmup",)]))

    def test_frames_go_into_one_strip_until_new_strip_or_another_resolution(self):
        self.connect()
        s = self.scan(dpi=3600, passes=2, exposure="adaptive")
        self.assertIsNone(s["error"], s)
        strip = s["strip8300i"]
        folder = Path(strip["folder"])
        self.assertEqual((strip["frames"], strip["dpi"], strip["added"], folder.parent), (1, 3600, 1, self.scans))
        self.assertEqual(s["last_scan"], str(folder))
        self.assertEqual(self.fake.calls[-1], ("scan", {"resolution": 3600, "mode": "color", "infrared": False, "n_passes": 2,
                                                       "multi_exposure": True, "me_long_mode": "adaptive"}))
        self.assertEqual(s["pass"]["got"], 1000)
        s = self.scan(dpi=3600, infrared=True)
        self.assertTrue((folder / "infrared.raw").exists())
        self.assertEqual((s["strip8300i"]["frames"], s["strip8300i"]["folder"], s["strip8300i"]["added"]), (2, str(folder), 2))
        self.assertEqual(of8300i.count(folder), 2)
        s = self.scan(dpi=1800)  # another resolution: a strip of its own
        self.assertNotEqual(s["strip8300i"]["folder"], str(folder))
        self.assertEqual(s["strip8300i"]["frames"], 1)
        self.assertIn("new strip", s["message"].lower() + " ".join(s["log"]).lower())
        self.assertTrue(self.station.new_strip())
        self.assertIsNone(self.station.snapshot()["strip8300i"])
        s = self.scan(dpi=1800)
        self.assertEqual(s["strip8300i"]["frames"], 1)
        self.assertEqual(len([d for d in self.scans.iterdir() if (d / "pass.raw").exists()]), 3)

    def test_the_new_strip_tells_the_editor(self):
        told = []
        self.station.on_lines_in = told.append
        self.connect()
        s = self.scan()
        self.assertEqual(told, [Path(s["strip8300i"]["folder"])])

    def test_bad_options_are_refused_with_nothing_sent(self):
        self.connect()
        self.assertTrue(self.station.scan_8300i({"dpi": 600}))
        s = self.station.snapshot()
        self.assertEqual(s["error"]["kind"], "refused")
        self.assertTrue(self.station.scan_8300i({"mirror": "up"}))
        self.assertEqual(len([c for c in self.fake.calls if c[0] == "scan"]), 0)

    def test_scan_frame_needs_the_8300i_connected(self):
        s = self.scan()
        self.assertEqual(s["error"]["kind"], "refused")
        self.assertEqual(self.opened, [])

    def test_a_cancel_adds_nothing(self):
        self.fake.seconds = 5.0
        self.connect()
        self.assertTrue(self.station.scan_8300i({}))
        time.sleep(0.2)
        self.station.cancel()
        s = wait_idle(self.station)
        self.assertIsNone(s["strip8300i"])
        self.assertIn("Cancelled", s["message"])
        self.assertEqual([d for d in self.scans.iterdir() if (d / "pass.raw").exists()], [])

    def test_a_failed_scan_is_said_and_connect_starts_it_anew(self):
        self.fake.fail = RuntimeError("motor timeout")
        self.connect()
        s = self.scan()
        self.assertEqual(s["error"]["kind"], "scanner")
        self.assertIn("motor timeout", s["error"]["text"])
        self.assertIsNone(s["strip8300i"])
        self.fake.fail = None
        self.connect()  # stale: closed and opened anew
        self.assertTrue(self.fake.closed)
        self.assertEqual(len(self.opened), 2)

    def test_no_scan_goes_on_over_an_error(self):
        self.fake.fail = type("ScannerStuckError", (Exception,), {})("the carriage does not move")
        self.connect()
        s = self.scan()
        self.assertFalse(s["connected"])
        self.assertIn("Switch the scanner off", s["error"]["text"])
        calls = len(self.fake.calls)
        self.assertEqual(self.scan()["error"]["kind"], "refused")
        self.assertEqual(len(self.fake.calls), calls)

    def test_a_full_disk_is_said_before_the_scan(self):
        self.connect()
        with mock.patch.object(scanner.shutil, "disk_usage", return_value=types.SimpleNamespace(free=10**6)):
            self.assertEqual(self.scan()["error"]["kind"], "disk")
        self.assertEqual(self.fake.calls, [("warmup",)])

    def test_another_scans_folder_starts_a_strip_there(self):
        self.connect()
        first = self.scan()["strip8300i"]
        other = self.scans / "other"
        other.mkdir()
        self.assertTrue(self.station.set_scans(other))
        second = self.scan()["strip8300i"]
        self.assertEqual((Path(second["folder"]).parent, second["frames"]), (other, 1))
        self.assertNotEqual(first["folder"], second["folder"])

    def test_the_buttons_of_the_135_do_nothing_with_the_8300i(self):
        self.connect()
        for press in (self.station.start, self.station.load, self.station.eject, self.station.calibrate,
                      lambda: self.station.scan({"dpi": 300, "exposure": 1}),
                      lambda: self.station.scan_frames({"name": "x", "exposures": [1]})):
            self.assertTrue(press())
            s = wait_idle(self.station)
            self.assertEqual(s["error"]["kind"], "refused")
            self.assertIn("OpticFilm 135", s["error"]["text"])
        self.assertEqual(self.fake.calls, [("warmup",)])

    def test_closing_the_program_lets_the_scanner_go(self):
        self.connect()
        self.station.release(5)
        self.assertTrue(self.fake.closed)
        self.assertFalse(self.station.snapshot()["connected"])

    def test_another_scanning_program_is_named(self):
        station = scanner.Station(lambda report: of8300i.Driver(report=report, open_scanner=lambda: self.fake,
                                                                 app_running=lambda: "SilverFast"), self.scans)
        station.prepare()
        s = wait_idle(station)
        self.assertFalse(s["connected"])
        self.assertEqual(s["error"]["kind"], "vendor_app")
        self.assertIn("SilverFast", s["error"]["text"])
        self.assertEqual(self.fake.calls, [])

    def test_without_pyopticfilm_the_message_says_how_to_install_it(self):
        def missing():
            raise of8300i.Missing(f"not installed: {of8300i.INSTALL}")
        station = scanner.Station(lambda report: of8300i.Driver(report=report, open_scanner=missing, app_running=lambda: None), self.scans)
        station.prepare()
        s = wait_idle(station)
        self.assertEqual(s["error"]["kind"], "missing")
        self.assertIn("pip install pyopticfilm", s["error"]["text"])

    def test_a_scanner_that_is_not_an_8300i_is_let_go(self):
        other = FakeScanner(product=0x1825)
        station = scanner.Station(lambda report: of8300i.Driver(report=report, open_scanner=lambda: other, app_running=lambda: None), self.scans)
        station.prepare()
        s = wait_idle(station)
        self.assertFalse(s["connected"])
        self.assertTrue(other.closed)
        self.assertEqual(other.calls, [])


class Fallback(unittest.TestCase):
    """Connect with no OpticFilm 135 on USB and an 8300i there goes on with the 8300i; the 135's driver opened nothing."""

    class No135:
        def __init__(self, report=None):
            self.connects = 0

        def connect(self):
            self.connects += 1
            raise ScannerNotFound("no scanner on USB")

        def close(self):
            pass

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeScanner()
        self.make8 = lambda report: of8300i.Driver(report=report, open_scanner=lambda: self.fake, app_running=lambda: None)

    def station(self, *ids, **more):
        """A Station whose bus holds the scanners with these product ids; `self.bus` can be changed later."""
        self.bus, self.looks = list(ids), 0

        def look():
            self.looks += 1
            return detect.on_usb(lambda: [types.SimpleNamespace(idProduct=i) for i in self.bus])
        return scanner.Station(self.No135, Path(self.tmp.name), look=look, **more)

    def connect(self, station):
        station.prepare()
        return wait_idle(station)

    def test_an_8300i_on_usb_is_connected_instead(self):
        s = self.connect(self.station(of8300i.PRODUCT_ID, make_8300i=self.make8))
        self.assertEqual((s["connected"], s["kind"]), (True, "8300i"))
        self.assertEqual(self.fake.calls, [("warmup",)])

    def test_nothing_on_usb_is_not_found_as_before(self):
        s = self.connect(self.station(make_8300i=self.make8))
        self.assertEqual((s["connected"], s["error"], s["kind"]), (False, {"kind": "not_found", "text": "Scanner not found."}, "135"))
        self.assertEqual(self.fake.calls, [])

    def test_a_scanner_that_is_not_scanned_is_named(self):
        s = self.connect(self.station(0x1825, make_8300i=self.make8))
        self.assertEqual((s["connected"], s["error"]["kind"]), (False, "not_found"))
        self.assertIn("OpticFilm 8200i SE (07b3:1825)", s["error"]["text"])
        self.assertEqual(self.fake.calls, [])

    def test_when_the_8300i_is_gone_connect_looks_for_a_135_again(self):
        station = self.station(of8300i.PRODUCT_ID, make_8300i=self.make8)
        self.assertEqual(self.connect(station)["kind"], "8300i")
        station._stale, self.bus = True, []  # as after an error: the next Connect opens the scanner anew
        s = self.connect(station)
        self.assertEqual((s["connected"], s["kind"], s["error"]["kind"]), (False, "135", "not_found"))
        self.assertTrue(self.fake.closed)

    def test_a_135_switched_on_takes_over_at_the_next_connect(self):
        station = self.station(of8300i.PRODUCT_ID, make_8300i=self.make8)
        self.assertTrue(self.connect(station)["connected"])
        self.bus.append(0x1422)
        with mock.patch.object(self.No135, "connect", return_value={"usb": {"model": "OpticFilm 135"}, "decoded": {}}), \
                mock.patch.object(self.No135, "stage", create=True, return_value={"stage": "cold_no_holder"}):
            s = self.connect(station)
        self.assertEqual((s["connected"], s["kind"]), (True, "135"))
        self.assertTrue(self.fake.closed)

    def test_a_failed_8300i_does_not_stand_in_the_way_of_a_135(self):
        def missing():
            raise of8300i.Missing("pyopticfilm is not installed")
        station = self.station(of8300i.PRODUCT_ID, make_8300i=lambda report: of8300i.Driver(report=report, open_scanner=missing, app_running=lambda: None))
        s = self.connect(station)
        self.assertEqual((s["error"]["kind"], s["connected"], s["kind"]), ("missing", False, None))

    def test_eject_before_connect_leaves_an_8300i_alone(self):
        station = self.station(of8300i.PRODUCT_ID, make_8300i=self.make8)
        self.assertTrue(station.eject())
        s = wait_idle(station)
        self.assertEqual((s["error"]["kind"], self.fake.calls), ("refused", []))

    def test_a_simulation_of_the_135_stays_with_it(self):
        s = self.connect(self.station(of8300i.PRODUCT_ID))
        self.assertEqual((s["error"]["kind"], self.looks), ("not_found", 0))

    def test_the_135s_driver_never_opens_an_8300i(self):
        self.assertNotIn(of8300i.PRODUCT_ID, models.MODELS)
        dev = types.SimpleNamespace(idVendor=0x07B3, idProduct=of8300i.PRODUCT_ID)
        with mock.patch("optiscan.usbio.find_backend", return_value=object()), \
                mock.patch("optiscan.usbio.usb.core.find", side_effect=lambda **kw: iter([dev])):
            from optiscan.usbio import UsbIo
            with self.assertRaises(ScannerNotFound) as caught:
                UsbIo.open()
        self.assertIn("OpticFilm 8300i", str(caught.exception))
        self.assertIn("pyopticfilm", str(caught.exception))


class Route(unittest.TestCase):
    """POST /api/scanner/frame8300i and the strip opened over HTTP, as the page does it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scans = Path(self.tmp.name)
        self.fake = FakeScanner()
        old = (server.SCANS, server.Handler.scan, getattr(server.Handler, "station", None))
        server.SCANS, server.Handler.scan = self.scans, None
        server.Handler.station = scanner.Station(
            lambda report: of8300i.Driver(report=report, open_scanner=lambda: self.fake, app_running=lambda: None), self.scans)
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

        def restore():
            self.httpd.shutdown()
            self.httpd.server_close()
            server.SCANS, server.Handler.scan, server.Handler.station = old
        self.addCleanup(restore)

    def ask(self, method, path, body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=20)
        try:
            c.request(method, path, body=None if body is None else json.dumps(body), headers={"Host": f"127.0.0.1:{self.port}"})
            r = c.getresponse()
            return r.status, json.loads(r.read() or b"null")
        finally:
            c.close()

    def idle(self):
        end = time.monotonic() + 20
        while time.monotonic() < end:
            status, s = self.ask("GET", "/api/scanner")
            if not s["busy"]:
                return s
            time.sleep(0.05)
        raise AssertionError("busy")

    def test_connect_scan_frame_and_open_it(self):
        self.assertEqual(self.ask("POST", "/api/scanner/prepare")[0], 202)
        self.assertEqual(self.idle()["kind"], "8300i")
        self.assertEqual(self.ask("POST", "/api/scanner/frame8300i", {"dpi": 3600, "mirror": True})[0], 202)
        s = self.idle()
        self.assertIsNone(s["error"], s)
        name = Path(s["strip8300i"]["folder"]).name
        self.assertEqual(self.ask("POST", "/api/open", {"name": name})[0], 200)
        end = time.monotonic() + 20
        while time.monotonic() < end:
            status, scan = self.ask("GET", "/api/scan")
            if scan.get("ready") or scan.get("error"):
                break
            time.sleep(0.05)
        self.assertTrue(scan.get("ready"), scan)
        self.assertEqual((len(scan["frames"]), scan["scanner"], scan["mirror"]), (1, "OpticFilm 8300i SE", True))
        self.assertEqual(self.ask("POST", "/api/scanner/frame8300i", {"dpi": 5})[1]["error"]["kind"], "refused")


class Command(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.fake = FakeScanner()

    def run_cli(self, **kw):
        args = types.SimpleNamespace(**{"cmd8": "scan", "out": Path(self.tmp.name) / "strip", "dpi": 3600, "exposure": "single",
                                        "passes": 1, "infrared": False, "frames": 1, "tiff": False, "json": False, **kw})
        asked = []
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.run_8300i(args, make_driver=lambda: of8300i.Driver(open_scanner=lambda: self.fake, app_running=lambda: None),
                                 ask=asked.append)
        return code, out.getvalue(), err.getvalue(), asked

    def test_status(self):
        code, out, err, _ = self.run_cli(cmd8="status")
        self.assertEqual(code, 0, err)
        self.assertIn("OpticFilm 8300i SE (07b3:181f)", out)
        self.assertIn("lamp on", out)
        self.assertTrue(self.fake.closed)

    def test_frames_one_after_another_with_tiffs(self):
        code, out, err, asked = self.run_cli(frames=3, tiff=True, infrared=True)
        self.assertEqual(code, 0, err)
        self.assertEqual(len(asked), 2)  # Enter before the second and the third
        strip = Path(self.tmp.name) / "strip"
        self.assertEqual(of8300i.count(strip), 3)
        self.assertTrue((strip / "infrared.raw").exists())
        from PIL import Image
        with Image.open(strip / "frame-3.tif") as im:
            self.assertEqual((im.size, im.mode), ((270, 180), "RGB"))  # Pillow reads 16-bit RGB as 8-bit RGB
        self.assertTrue(self.fake.closed)

    def test_a_strip_of_another_resolution_is_not_mixed(self):
        self.assertEqual(self.run_cli()[0], 0)
        code, out, err, _ = self.run_cli(dpi=1800)
        self.assertEqual(code, 6)
        self.assertIn("3600 dpi", err)

    def test_an_error_lets_the_scanner_go(self):
        self.fake.fail = RuntimeError("calibration out of range")
        code, out, err, _ = self.run_cli()
        self.assertEqual(code, 4)
        self.assertIn("calibration out of range", err)
        self.assertTrue(self.fake.closed)

    def test_the_command_parses(self):
        with mock.patch.object(cli, "run_8300i", return_value=0) as run:
            self.assertEqual(cli._main(["8300i", "scan", "--dpi", "7200", "--exposure", "fixed", "--passes", "2", "--infrared"]), 0)
        args = run.call_args.args[0]
        self.assertEqual((args.dpi, args.exposure, args.passes, args.infrared, args.frames), (7200, "fixed", 2, True, 1))
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
            cli._main(["8300i", "scan", "--dpi", "600"])


def simulator_works() -> bool:
    """pyopticfilm's simulated GL128 scanners fail their own calibration in the 1.3.12 on PyPI ("white mean 4329 < 20000");
    the sources on GitHub since December 2026 give them a white field."""
    if pyopticfilm is None:
        return False
    from pyopticfilm.usb.fake import MockScannerTransport
    return hasattr(MockScannerTransport, "home_field")


@unittest.skipUnless(simulator_works(), "pyopticfilm with a working simulated 8300i is not installed")
class Simulated(unittest.TestCase):
    """pyopticfilm's own simulated 8300i SE (Scanner.open_fake): its warm-up, a frame with multi-exposure, two passes and
    infrared, written into a strip and opened by the editor. Its pictures are made up; nothing reaches a scanner."""

    def test_a_frame_from_pyopticfilm_opens_in_the_editor(self):
        with tempfile.TemporaryDirectory() as d:
            scans = Path(d)
            driver = of8300i.Driver(open_scanner=lambda: pyopticfilm.Scanner.open_fake(pyopticfilm.MODEL_8300I_SE, calib_cache=scans / "calib.json"),
                                    app_running=lambda: None)
            status = driver.connect()
            try:
                self.assertEqual(status["usb"]["model"], "OpticFilm 8300i SE")
                o = of8300i.check({"dpi": 1200, "exposure": "fixed", "infrared": True})
                shares = []
                with contextlib.redirect_stderr(io.StringIO()):
                    picture = driver.scan(o, shares.append)
                    stacked = driver.scan(of8300i.check({"dpi": 1200, "exposure": "adaptive", "passes": 2}))
            finally:
                driver.close()
            self.assertEqual(stacked.rgb.shape, picture.rgb.shape)
            self.assertIsNone(stacked.ir)
            self.assertTrue(shares and max(shares) <= 1.0)
            self.assertEqual((picture.rgb.dtype, picture.rgb.shape[2]), (np.uint16, 3))
            folder = scans / "strip"
            of8300i.add_frame(folder, picture, o, scanner=driver.model)
            with mock.patch.object(server, "SCANS", scans):
                scan = server.Scan(folder, True)
                scan.load()
            self.assertIsNone(scan.error)
            self.assertEqual((scan.dpi, len(scan.windows)), (1200, 1))
            rows, cols = picture.rgb.shape[:2]
            self.assertEqual(scan.info()["frames"][0]["full"], [rows, cols])  # before the quarter turn
            self.assertEqual((folder / "infrared.raw").stat().st_size, json.loads((folder / "pass.json").read_text())["lines"] * 5184 * 2)


if __name__ == "__main__":
    unittest.main()
