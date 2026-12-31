"""Opening a folder from anywhere and cutting the frames by hand (app/server.py): validation, cut.json, the settings that follow
their frame, the cache key, and a scan outside the scans folder served, edited and exported where it is."""

import json
import shutil
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

from app import server
from app.scanning import joins, scanner, simulated
from app.scans import dust, openscan
from optiscan.film import frames
from optiscan.picture import negative
from optiscan.plustek.chip import session
from tests.helpers import loading

openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
W = frames.WIDTH
LINES = session.pass_lines(300)


def film_pass(path: Path) -> list:
    """A 300 dpi pass: holder dark, a lit window where each frame of the holder lies. Returns the windows frames finds in it."""
    data = np.full((LINES, W, 3), 600, "<u2")
    data += np.random.default_rng(2).integers(0, 40, data.shape, dtype="<u2")
    for a, b in frames._windows(300):
        data[a:b, frames.ACROSS[0] : frames.ACROSS[1]] = np.linspace(12000, 30000, frames.ACROSS[1] - frames.ACROSS[0]).astype("<u2")[None, :, None]  # light and dark places: a flat frame is all base, black
    path.write_bytes(data.tobytes())
    return [tuple(w) for w in frames.find_windows(frames.words(data.tobytes(), W), 300, W)]


class Validate(unittest.TestCase):
    def check(self, windows, **kw):
        return openscan.validate_windows(windows, kw.get("lines", 3000), kw.get("width", W), kw.get("dpi", 300))

    def test_good_windows_come_back_as_int_tuples(self):
        self.assertEqual(self.check([[10, 300, 100, 3000], [300, 600, 100.4, 3000]]), [(10, 300, 100, 3000), (300, 600, 100, 3000)])

    def test_each_fault_is_named(self):
        for windows, word in [([], "list"), ("x", "list"), ([[1, 2, 3]], "four"), ([[0, 300, 0, True]], "four"), ([[-1, 300, 0, 3000]], "outside"),
                              ([[0, 3001, 0, 3000]], "outside"), ([[0, 300, 0, W + 1]], "outside"), ([[10, 20, 0, 3000]], "small"),
                              ([[0, 300, 0, 50]], "small"), ([[0, 500, 0, 3000], [400, 900, 0, 3000]], "overlap"),
                              ([[500, 900, 0, 3000], [0, 400, 0, 3000]], "overlap")]:
            with self.assertRaisesRegex(ValueError, word):
                self.check(windows)

    def test_a_window_ends_where_all_three_colours_do(self):
        """Red comes 24 lines late at 3600 dpi: the last lines of a pass have no red and no green of their own."""
        for dpi, late in ((300, 2), (1800, 12), (3600, 24), (7200, 48)):
            for end in (9000, 9000 - late + 1, 9000 - late, 9000 - late - 1):
                with self.subTest(dpi=dpi, end=end):
                    self.assertEqual(self.check([[5000, end, 0, 3000]], lines=9000, dpi=dpi), [(5000, min(end, 9000 - late), 0, 3000)])
        with self.assertRaisesRegex(ValueError, "small"):
            self.check([[8630, 9000, 0, 3000]], lines=9000, dpi=3600)

    def test_at_most_forty(self):
        self.check([[i * 50, i * 50 + 40, 0, 3000] for i in range(40)], lines=5000, dpi=300)
        with self.assertRaisesRegex(ValueError, "at most 40"):
            self.check([[i * 50, i * 50 + 40, 0, 3000] for i in range(41)], lines=5000)


class Cutting(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.scans = self.dir / "scans"
        self.scans.mkdir()
        patch = mock.patch.object(scanner, "SCANS", self.scans)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)
        self.folder = self.dir / "elsewhere" / "my scan"
        self.folder.mkdir(parents=True)
        self.found = film_pass(self.folder / "pass.raw")

    def scan(self, mirror=False):
        s = openscan.Scan(self.folder, mirror)
        s.dpi, s.windows = 300, list(self.found)
        return s

    def test_the_test_pass_has_frames(self):
        self.assertGreaterEqual(len(self.found), 2)

    def test_round_trip_and_the_cache_key(self):
        s = self.scan()
        self.assertEqual((s.cut, s.tag()), (None, "p"))
        a, b = self.found[0], self.found[1]
        s.put_cut([list(a), [b[0] + 10, b[1] - 10, b[2], b[3]]])
        again = openscan.Scan(self.folder, False)
        self.assertEqual(again.cut, [a, (b[0] + 10, b[1] - 10, b[2], b[3])])
        self.assertTrue(again.tag().startswith("p-w"))
        self.assertTrue(again.cut_info()["custom"])
        s.put_cut([list(a), [b[0] + 20, b[1] - 10, b[2], b[3]]])
        self.assertNotEqual(openscan.Scan(self.folder, False).tag(), again.tag())
        s.reset_cut()
        self.assertEqual(openscan.Scan(self.folder, False).tag(), "p")
        self.assertFalse((self.folder / "cut.json").exists())

    def test_the_cut_a_scan_of_frames_wrote_itself_is_not_the_persons(self):
        """A scan made frame by frame writes cut.json too, the windows its scan.json lists: the page does not ask about
        frames set by hand before it cuts such a scan again."""
        a, b = (list(w) for w in self.found[:2])
        (self.folder / "scan.json").write_text(json.dumps({"dpi": 300, "frames": [{"number": 1, "window": a}, {"number": 2, "window": b}]}))
        s = self.scan()
        s.windows = [tuple(a), tuple(b)]
        s.put_cut([a, b])
        self.assertFalse(openscan.Scan(self.folder, False).cut_info()["custom"])
        s.put_cut([a, [b[0] + 10, b[1], b[2], b[3]]])
        self.assertTrue(openscan.Scan(self.folder, False).cut_info()["custom"])

    def test_chosen_frames_nobody_touched_are_whole_and_go_back_to_where_they_were_laid(self):
        """A scan of chosen frames lays them itself. How each came to be is known before the scan is built, and the window a frame was
        scanned with stays beside the person's cut when a later scan takes the frame along (joins.with_cut)."""
        a, b = (list(w) for w in self.found[:2])
        laid = [[a[0] + 3, *a[1:]], [b[0] + 3, *b[1:]]]
        mine = [b[0] + 30, b[1] - 30, *b[2:]]
        entry = joins.with_cut({"number": 2, "window": laid[1]}, mine)
        self.assertEqual(entry, {"number": 2, "window": mine, "whole": laid[1]})
        self.assertEqual(joins.with_cut(entry, laid[0])["whole"], laid[1])  # cut once more: the first one is still the whole
        self.assertEqual(joins.with_cut(entry, mine), entry)
        (self.folder / "scan.json").write_text(json.dumps({"dpi": 300, "frames": [{"number": 1, "window": laid[0]}, entry]}))
        with mock.patch.object(openscan.Scan, "only_preview", False):
            s = self.scan()
            s.put_cut([laid[0], mine])
            s = openscan.Scan(self.folder, False)
            self.assertEqual(s.cut_info()["how"], ["whole", "hand"])
            s.windows = [tuple(laid[0]), tuple(mine)]
            s.reset_cut(2)
            self.assertEqual((s.cut_of(self.folder), openscan.Scan(self.folder, False).cut_info()["how"]), ([tuple(w) for w in laid], ["whole"] * 2))
            s.put_cut([laid[0], mine])
            for press in (None, None, 1, 2):  # a second press moves nothing: they are not searched for
                s = openscan.Scan(self.folder, False)
                s.windows = list(s.cut)
                with mock.patch.object(s, "with_pass", side_effect=AssertionError("searched for")):
                    s.reset_cut(press)
                self.assertEqual((s.cut_of(self.folder), openscan.Scan(self.folder, False).cut_info()["custom"]), ([tuple(w) for w in laid], False))

    def test_how_a_frame_was_cut_goes_along_into_the_next_scan(self):
        a, b = (list(w) for w in self.found[:2])
        cut = [[a[0] + 9, *a[1:]], [b[0] + 9, *b[1:]]]
        said = {"dpi": 300, "frames": [{"number": 1, "window": a}, {"number": 2, "window": b}]}
        (self.folder / "cut.json").write_text(json.dumps({"windows": cut, "how": ["auto", "hand"]}))
        ways = joins.cut_ways(self.folder, said)
        self.assertEqual(ways, {1: "auto", 2: "hand"})
        listed = [joins.with_cut(f, w, ways[f["number"]]) for f, w in zip(said["frames"], cut)]
        (self.folder / "scan.json").write_text(json.dumps({**said, "frames": listed}))
        (self.folder / "cut.json").write_text(json.dumps({"windows": cut}))  # as the join of the next scan writes it
        with mock.patch.object(openscan.Scan, "only_preview", False):
            s = self.scan()
            self.assertEqual((s.cut_info()["how"], s.cut_info()["custom"]), (["auto", "hand"], True))
        self.assertNotIn("way", joins.with_cut(listed[0], a))  # whole again

    def test_a_frame_taken_out_is_asked_about_before_all_come_back(self):
        a, b = (list(w) for w in self.found[:2])
        asked = lambda: openscan.Scan(self.folder, False).cut_info()["custom"]  # noqa: E731
        s = self.scan()
        s.windows = [tuple(a), tuple(b)]
        s.put_cut([a, b], [1, 2], ["auto", "auto"])
        self.assertFalse(asked())
        s.cut = s.cut_of(self.folder)
        s.put_cut([b], [2])
        self.assertTrue(asked())
        s.cut = s.cut_of(self.folder)
        s.windows = list(s.cut)
        s.put_cut([a, b], [None, 1], ["auto", "auto"])  # put back
        self.assertFalse(asked())
        s.cut = s.cut_of(self.folder)
        s.windows = list(s.cut)
        s.put_cut([[a[0], b[1], *a[2:]]], [1])  # joined with its neighbour: none is missing, and the box is the person's
        self.assertNotIn("removed", json.loads((self.folder / "cut.json").read_text()))

    def test_a_neighbour_that_reaches_in_is_not_to_be_removed(self):
        a, b = (list(w) for w in self.found[:2])
        s = self.scan()
        s.windows = [tuple(a), (a[1] - 20, *b[1:])]
        with self.assertRaisesRegex(ValueError, "reaches into this one: make its box smaller first"):
            s._put_one(1, [tuple(a), tuple(b)], "whole")
        s.windows = [tuple(a), (a[0] + 10, a[1], *a[2:])]
        with self.assertRaisesRegex(ValueError, "Another box lies on the same photograph"):
            s._put_one(1, [tuple(a), tuple(b)], "whole")

    def test_the_cut_is_used_instead_of_the_found_windows(self):
        s = self.scan()
        a = self.found[0]
        s.put_cut([[a[0] + 5, a[1] - 5, a[2], a[3]]])
        t = openscan.Scan(self.folder, False)
        t.cache.mkdir(parents=True)
        t.with_pass(lambda samples, data: t._build(None, {}, samples, data))
        self.assertEqual(t.windows, [(a[0] + 5, a[1] - 5, a[2], a[3])])

    def test_a_frame_down_to_the_last_line_of_the_pass_opens(self):
        """It once did not, and neither did the scan any more: cut.json had the window."""
        last = frames.last_line(LINES, 300)
        s = self.scan()
        self.assertEqual(s.cut_info()["lines"], last)  # as far as the page lets a frame go
        a = self.found[-1]
        s.put_cut([[a[0], LINES, a[2], a[3]]])
        self.assertEqual(json.loads((self.folder / "cut.json").read_text())["windows"], [[a[0], last, a[2], a[3]]])
        for kept in (last, LINES):  # LINES: a cut kept by an earlier version
            with self.subTest(kept):
                (self.folder / "cut.json").write_text(json.dumps({"windows": [[a[0], kept, a[2], a[3]]]}))
                t = openscan.Scan(self.folder, False)
                t.load()
                self.assertIsNone(t.error)
                self.assertEqual(t.windows, [(a[0], last, a[2], a[3])])
                self.assertEqual(t.with_pass(lambda samples, data: negative.window(data, *t.windows[0], 300)).shape[1], last - a[0])

    def test_auto_crop_after_a_frame_was_taken_out_leaves_the_settings_with_their_frames(self):
        s = self.scan()
        (self.folder / "edit.json").write_text(json.dumps({"frames": {"1": {"brightness": 1}, "2": {"brightness": 2}}}))
        s = self.scan()
        s.put_cut([list(w) for w in self.found[1:]], origin=list(range(2, len(self.found) + 1)))  # frame 1 taken out: 2 is 1 now
        s = openscan.Scan(self.folder, False)
        s.dpi, s.windows = 300, list(self.found[1:])
        s.cache.mkdir(parents=True, exist_ok=True)
        s.auto_cut()  # finds all of them again
        self.assertEqual(json.loads((self.folder / "edit.json").read_text())["frames"], {"2": {"brightness": 2}})

    def test_all_as_found_after_a_frame_was_taken_out_leaves_the_settings_with_their_frames(self):
        (self.folder / "edit.json").write_text(json.dumps({"frames": {"1": {"brightness": 1}, "2": {"brightness": 2}}}))
        s = self.scan()
        s.put_cut([list(w) for w in self.found[1:]], origin=list(range(2, len(self.found) + 1)))
        s = openscan.Scan(self.folder, False)
        s.dpi, s.windows = 300, list(self.found[1:])
        s.reset_cut()  # frame 1 is there again, with what it had
        self.assertEqual(json.loads((self.folder / "edit.json").read_text())["frames"], {"1": {"brightness": 1}, "2": {"brightness": 2}})

    def test_a_frame_put_back_is_cut_as_it_was(self):
        s = self.scan()
        a, b = (list(w) for w in self.found[:2])
        s.windows = [tuple(a), tuple(b)]
        s._put_one(1, [a], "auto")
        s = openscan.Scan(self.folder, False)
        s.windows = [tuple(a), tuple(b)]
        s.put_cut([b], origin=[2])
        s = openscan.Scan(self.folder, False)
        s.windows = [tuple(b)]
        s.put_cut([a, b], origin=[None, 1])
        self.assertEqual(openscan.Scan(self.folder, False).cut_info()["how"][0], "auto")

    def test_settings_follow_their_frame(self):
        s = self.scan()
        (self.folder / "edit.json").write_text(json.dumps({"frames": {"1": {"brightness": 1}, "2": {"brightness": 2}, "3": {"brightness": 3}}}))
        s = self.scan()
        w = [list(x) for x in self.found]
        extra = [w[1][1] + 1, w[1][1] + 200, w[1][2], w[1][3]]
        if len(w) < 3:
            w.append([w[1][1] + 300, w[1][1] + 600, w[1][2], w[1][3]])
        # frame 2 moved to the front's place is not possible; delete frame 1, keep 2 (becomes 1), add a new one after
        s.put_cut([w[1], [w[1][1] + 300, w[1][1] + 600, w[1][2], w[1][3]]], origin=[2, None])
        kept = json.loads((self.folder / "edit.json").read_text())["frames"]
        self.assertEqual(kept, {"1": {"brightness": 2}})
        self.assertEqual(extra[0], w[1][1] + 1)
        with self.assertRaises(ValueError):
            s.put_cut([w[1]], origin=[1, 2])

    def test_without_origin_the_numbers_stay(self):
        (self.folder / "edit.json").write_text(json.dumps({"frames": {"1": {"brightness": 1}, "2": {"brightness": 2}}}))
        s = self.scan()
        s.put_cut([list(self.found[0])])
        self.assertEqual(json.loads((self.folder / "edit.json").read_text())["frames"], {"1": {"brightness": 1}})

    def test_a_frame_put_back_has_its_corrections_again(self):
        a, b = [list(x) for x in self.found][:2]
        moved = [b[0] + 10, *b[1:]]
        whole = [{"frames": {"1": {"brightness": 1}, "2": {"brightness": 2}}}, {"1": "hand", "2": "auto"}]
        out, new = [{"frames": {"1": {"brightness": 2}}}, {"1": "auto"}], [{"frames": {"2": {"brightness": 2}}}, {"2": "auto"}]

        def after(*cuts):
            """What is kept of frames `a` and `b` after these cuts, each by a Scan of its own as the page opens it."""
            for name, doc in zip(("edit.json", "turns.json"), whole):
                (self.folder / name).write_text(json.dumps(doc))
            now = [a, b]
            for windows, origin in cuts:
                s = self.scan()
                s.windows = [tuple(w) for w in now]
                s.put_cut(windows, origin=origin)
                now = windows
            return [json.loads((self.folder / name).read_text()) for name in ("edit.json", "turns.json")]

        self.assertEqual(after(([b], [2])), out)
        self.assertEqual(after(([b], [2]), ([a, b], [None, 1])), whole)
        self.assertEqual(after(([b], [2]), ([b], [1]), ([a, b], [None, 1])), whole)  # put back and out again before the page sent it: the same cut once more
        self.assertEqual(after(([b], [2]), ([moved], [1]), ([a, moved], [None, 1])), new)  # another change ended the step back
        self.assertEqual(after(([moved], [2]), ([moved], [1]), ([b], [None])), [{"frames": {}}, {}])  # neither is in b's window
        self.assertEqual(after(([a, b], [None, 2])), new)  # drawn anew in one and the same cut: a new frame

    def test_turn_records_follow_their_frame(self):
        (self.folder / "turns.json").write_text(json.dumps({"1": "auto", "2": "hand"}))
        s = self.scan()
        w = [list(x) for x in self.found]
        # frame 1 is taken out: frame 2, turned by hand, is frame 1 now, and the new frame 2 is one nobody has turned
        s.put_cut([w[1], [w[1][1] + 300, w[1][1] + 600, w[1][2], w[1][3]]], origin=[2, None])
        self.assertEqual(json.loads((self.folder / "turns.json").read_text()), {"1": "hand"})

    def test_without_origin_the_turn_record_of_a_frame_no_longer_there_is_forgotten(self):
        (self.folder / "turns.json").write_text(json.dumps({"1": "hand", "2": "auto"}))
        s = self.scan()
        s.put_cut([list(self.found[0])])
        self.assertEqual(json.loads((self.folder / "turns.json").read_text()), {"1": "hand"})

    def test_a_bad_cut_changes_nothing(self):
        s = self.scan()
        with self.assertRaises(ValueError):
            s.put_cut([[0, 5, 0, 5]])
        self.assertFalse((self.folder / "cut.json").exists())


class Served(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.scans = self.dir / "scans"
        self.scans.mkdir()
        p = mock.patch.object(scanner, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)
        (self.dir / "stored.raw").write_bytes(b"")
        server.Handler.station = scanner.Station(lambda report: None, self.scans)
        server.Handler.scan = None
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(setattr, server.Handler, "scan", None)
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(loading.finish)  # cleanups run last first: before the folder is removed
        self.folder = self.dir / "elsewhere" / "my scan"
        self.folder.mkdir(parents=True)
        self.trash = self.dir / "trash"
        self.trash.mkdir()
        put = mock.patch.object(server.desktop, "to_trash", lambda path: path.rename(self.trash / path.name))  # never the person's own
        put.start()
        self.addCleanup(put.stop)
        self.found = film_pass(self.folder / "pass.raw")

    def call(self, path, body=None, method=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.http.server_address[1]}{path}", method=method or ("POST" if body is not None else "GET"),
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def j(self, *a, **k):
        code, body = self.call(*a, **k)
        return code, json.loads(body)

    def ready(self):
        for _ in range(300):
            code, d = self.j("/api/scan")
            if d.get("ready") or d.get("error"):
                self.assertTrue(d.get("ready"), d.get("error"))
                return d
            time.sleep(0.1)
        self.fail("scan did not load")

    def test_a_folder_elsewhere_is_opened_edited_and_exported_there(self):
        code, d = self.j("/api/open-folder", {"path": str(self.folder)})
        self.assertEqual((code, d["name"]), (200, "my scan"))
        info = self.ready()
        self.assertTrue(info["elsewhere"])
        self.assertEqual(info["path"], str(self.folder.resolve()))
        self.assertGreaterEqual(len(info["frames"]), 2)
        code, _ = self.j("/api/frame/1/settings", {"brightness": 7}, method="PUT")
        self.assertEqual(code, 200)
        self.assertEqual(json.loads((self.folder / "edit.json").read_text())["frames"]["1"]["brightness"], 7)
        # a correction of a frame of the scan that was open before (the page had not heard yet) is not written to this one's
        self.assertEqual(self.j("/api/frame/1/settings?scan=20261201-000000", {"brightness": 30}, method="PUT")[0], 409)
        self.assertEqual(self.j("/api/frame/1/settings?scan=my%20scan", {"brightness": 7}, method="PUT")[0], 200)
        self.assertEqual(json.loads((self.folder / "edit.json").read_text())["frames"]["1"]["brightness"], 7)
        self.assertTrue((self.folder / "OptiScan data" / "app-cache").is_dir())
        code, d = self.j("/api/export", {"format": "tiff", "frames": [1]})
        self.assertEqual(code, 200)
        self.assertTrue((self.folder / "Export" / "tiff-srgb" / "frame-1.tif").is_file())  # a folder of its own for each format
        self.assertEqual(list(self.scans.iterdir()), [])  # nothing was written into the scans folder
        code, d = self.j("/api/open", {"path": str(self.folder), "mirror": True})  # the film-side switch of the page
        self.assertEqual(code, 200)
        self.assertTrue(json.loads((self.folder / "scan.json").read_text())["mirror"])
        self.ready()

    def test_the_places_of_a_previews_frames_are_kept_with_the_corrections(self):
        """For joins.carry_from_preview: after a cut and Find again, and when other frames are found, those on screen."""
        self.j("/api/open-folder", {"path": str(self.folder)})
        self.ready()
        self.j("/api/frame/1/settings", {"contrast": 2}, method="PUT")
        path = self.folder / "edit.json"
        kept = json.loads(path.read_text())
        self.assertEqual(kept["windows"], [list(w) for w in server.Handler.scan.windows])
        for doc in ({"frames": kept["frames"]}, {**kept, "windows": [[1, 2, 3, 4]]}):  # left by put_cut; of the frames found before
            path.write_text(json.dumps(doc))
            self.j("/api/open", {"path": str(self.folder)})
            self.ready()
            self.assertEqual(json.loads(path.read_text()), kept)

    def test_refusals(self):
        self.assertEqual(self.j("/api/open-folder", {"path": str(self.dir / "nothing")})[0], 400)
        empty = self.dir / "empty"
        empty.mkdir()
        self.assertEqual(self.j("/api/open-folder", {"path": str(empty)})[0], 404)
        (empty / "sensor.raw").write_bytes(b"")
        code, d = self.j("/api/open-folder", {"path": str(empty)})
        self.assertEqual(code, 404)
        self.assertIn("not opened yet", d["error"])
        (empty / "sensor.raw").unlink()
        (empty / "strip.tif").write_bytes(b"")
        self.assertIn("strip.tif", self.j("/api/open-folder", {"path": str(empty)})[1]["error"])

    def opened_with(self, link: Path, target: Path, **body) -> tuple:
        """The answer to opening self.folder when `link` in it points to `target` outside it. An opening that began is
        waited for: what it reads and writes through the link has happened when this returns."""
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target, target_is_directory=target.is_dir())
        answer = self.j("/api/open", {"path": str(self.folder), **body})
        for _ in range(300):
            scan = server.Handler.scan
            if scan is None or scan.ready or scan.error:
                break
            time.sleep(0.1)
        return answer

    def test_a_folder_with_a_link_is_not_opened_and_the_file_it_points_to_is_kept(self):
        """A scan folder may come from someone else. A link under a name the editor writes (scan.json.tmp, when the side
        of the film is set) pointed its text into a file outside the folder."""
        outside = self.dir / "outside.txt"
        outside.write_text("KEEP")
        (self.folder / "scan.json").write_text(json.dumps({"note": "from the folder"}))
        code, d = self.opened_with(self.folder / "scan.json.tmp", outside, mirror=True)
        self.assertEqual(outside.read_text(), "KEEP")
        self.assertEqual(code, 400)
        self.assertIn("scan.json.tmp", d["error"])  # the person is told which name is the link

    def test_a_link_among_the_stored_pictures_is_not_sent_to_the_page(self):
        """The large picture of the pass is sent as it lies in app-cache: a link under its name handed out another file."""
        outside = self.dir / "outside.txt"
        outside.write_text("KEEP")
        code, _ = self.opened_with(self.folder / "OptiScan data" / "app-cache" / "table3-raw-p.jpg", outside, mirror=False)
        self.assertNotEqual(self.call("/api/strip.jpg?size=table&look=raw")[1], b"KEEP")
        self.assertEqual(code, 400)

    def test_a_folder_whose_cache_is_a_link_writes_nothing_into_the_folder_it_points_to(self):
        other = self.dir / "other"
        other.mkdir()
        code, _ = self.opened_with(self.folder / "OptiScan data" / "app-cache", other)
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(code, 400)

    def test_a_scan_with_a_link_is_not_opened_for_another_program_either(self):
        """GET /api/scanner/negative opens a scan of the scans folder by itself to hand a frame to another program."""
        other = self.dir / "other"
        other.mkdir()
        scan = self.scans / "20261220-120000"
        scan.mkdir()
        film_pass(scan / "pass.raw")
        (scan / "app-cache").symlink_to(other, target_is_directory=True)
        code, _ = self.call("/api/scanner/negative?scan=20261220-120000&frame=1")
        self.assertEqual(list(other.iterdir()), [])
        self.assertEqual(code, 400)

    def test_a_folder_named_when_the_editor_starts_is_not_loaded_with_a_link_either(self):
        """python app/server.py <scan dir> loads the folder with no request at all (Scan.load)."""
        other = self.dir / "other"
        other.mkdir()
        (self.folder / "app-cache").symlink_to(other, target_is_directory=True)
        scan = openscan.Scan(self.folder, False)
        scan.load()
        self.assertEqual(list(other.iterdir()), [])
        self.assertIn("app-cache", scan.error)

    def test_the_working_copies_of_an_earlier_version_are_put_away_when_the_scan_is_opened(self):
        for name in ("app-cache/meta-p.json", "dust-marks/marks.json", "export/jpeg/frame-1.jpg"):
            (self.folder / name).parent.mkdir(parents=True)
            (self.folder / name).write_text("{}")
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        there = {p.name for p in self.folder.iterdir()}
        self.assertLessEqual({"OptiScan data", "Export", "pass.raw"}, there)
        self.assertTrue(there.isdisjoint({"app-cache", "dust-marks", "export"}))
        self.assertTrue((self.folder / "OptiScan data" / "dust-marks" / "marks.json").is_file())
        (self.folder / "dust-marks").mkdir()  # of an earlier version run meanwhile: not moved under the scan that is open
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        self.assertTrue((self.folder / "dust-marks").is_dir())

    def test_formats_whose_files_are_called_alike_get_folders_of_their_own(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        chosen = self.dir / "one folder"
        chosen.mkdir()
        targets = [{"format": f, "folder": str(chosen)} for f in ("jpeg", "instagram", "dng")]
        code, d = self.j("/api/export", {"frames": [1], "targets": targets})
        self.assertEqual((code, sorted(p.relative_to(chosen).as_posix() for p in chosen.rglob("*.*"))),
                         (200, ["instagram/my scan-frame-1.jpg", "my scan-frame-1.dng", "my scan-frame-1.jpg"]), d)
        code, d = self.j("/api/export", {"frames": [1], "targets": [{"format": "jpeg"}, {"format": "jpeg"}]})
        self.assertEqual([r["files"] for r in d["results"]], [["Export/jpeg/frame-1.jpg"], ["Export/jpeg-2/frame-1.jpg"]])

    def test_the_folder_of_the_scan_itself_means_export_in_it_and_one_that_is_gone_is_said(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        (self.folder / "mine").mkdir()
        for path, answer in ((self.folder, {"beside": True}), (self.folder / "OptiScan data", {"beside": True}), (self.folder / "mine", str(self.folder / "mine"))):
            with mock.patch.object(server.desktop, "choose_folder", return_value=path):
                said = self.j("/api/export-folder", {})[1]
            self.assertEqual(said if "beside" in said else said["path"], answer)
        self.assertEqual(self.j("/api/export-folder", {"path": str(self.dir)})[1]["path"], str(self.dir))  # typed, where there is no dialog
        self.assertEqual(self.j("/api/export-folder", {"path": str(self.dir / "gone")})[0], 400)
        code, d = self.j("/api/export", {"frames": [1], "targets": [{"format": "jpeg", "folder": str(self.dir / "gone")}]})
        self.assertEqual((code, d["gone"]), (400, True))
        self.assertEqual(self.j("/api/export?scan=another", {"frames": [1], "targets": [{"format": "jpeg"}]})[0], 409)

    def test_the_dialog_and_a_cancel_is_quiet(self):
        with mock.patch.object(server.desktop, "choose_folder", side_effect=server.desktop.NoDialog("no dialog")):
            self.assertEqual(self.j("/api/open-folder", {})[0], 501)
        with mock.patch.object(server.desktop, "choose_folder", return_value=None):
            self.assertEqual(self.j("/api/open-folder", {}), (200, {"cancelled": True}))
        with mock.patch.object(server.desktop, "choose_folder", return_value=self.folder):
            self.assertEqual(self.j("/api/open-folder", {})[1]["name"], "my scan")

    def test_export_into_a_folder_the_person_chose(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        chosen = self.dir / "my exports"
        chosen.mkdir()
        code, d = self.j("/api/export", {"format": "jpeg", "frames": [1], "folder": str(chosen)})
        self.assertEqual(code, 200, d)
        self.assertEqual(d["files"], [str(chosen / "my scan-frame-1.jpg")])  # the name of the scan first: two films do not clash
        self.assertTrue((chosen / "my scan-frame-1.jpg").is_file())
        self.assertFalse((self.folder / "Export").exists())
        code, d = self.j("/api/export", {"format": "jpeg", "frames": [1], "folder": str(self.dir / "gone")})
        self.assertEqual(code, 400)
        self.assertIn("not there", d["error"])
        self.assertEqual(self.j("/api/export", {"format": "jpeg", "frames": [1], "folder": "relative"})[0], 400)
        code, d = self.j("/api/export", {"format": "jpeg", "frames": [1]})  # without a folder: beside the scan
        self.assertEqual((code, d["files"]), (200, [str(Path("Export/jpeg/frame-1.jpg"))]))
        code, d = self.j("/api/export", {"format": "instagram", "frames": [1], "folder": str(chosen)})
        self.assertEqual((code, d["files"]), (200, [str(chosen / "instagram" / "my scan-frame-1.jpg")]))  # in the same place alone as with a JPEG: not a second version of it
        first = (self.folder / "Export" / "jpeg" / "frame-1.jpg").read_bytes()
        names = [self.j("/api/export", {"format": "jpeg", "frames": [1]})[1]["files"] for _ in range(2)]
        self.assertEqual(names, [[str(Path("Export/jpeg/frame-1-v2.jpg"))], [str(Path("Export/jpeg/frame-1-v3.jpg"))]])  # no export writes over another
        self.assertEqual((self.folder / "Export" / "jpeg" / "frame-1.jpg").read_bytes(), first)

    def test_the_export_says_how_far_it_is_and_what_became_of_the_dust(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        self.assertEqual(self.j("/api/export"), (200, {"running": False}))  # none is running
        code, d = self.j("/api/export", {"format": "tiff", "frames": [1]})
        self.assertEqual(code, 200)
        self.assertNotIn("dust", d)  # nothing is marked: nothing to say
        self.assertEqual(self.j("/api/dust/marks/1", {"marks": [{"kind": "dust", "r": 6, "points": [[200, 100]]}]}, method="PUT"), (200, {"kept": 1, "waits": True}))
        code, shown = self.call("/api/dust/frame/1.jpg")
        self.assertEqual((code, shown[:2]), (200, b"\xff\xd8"))
        marks = dust.marks_of(server.Handler.scan)
        asked = []
        marks.fill = lambda tile, hidden: (asked.append(self.j("/api/export")), tile * 0.5)[1]  # in place of the model; it asks as the page does
        with mock.patch.object(dust, "SIDE", 128), mock.patch.object(dust, "INNER", 16):
            code, d = self.j("/api/export", {"format": "tiff", "frames": [1, 2]})
            self.assertEqual((code, d["dust"]), (200, {"repaired": [1], "unrepaired": []}))
            self.assertEqual(asked[0][0], 200)  # while the export runs
            self.assertEqual({k: asked[0][1].get(k) for k in ("running", "format", "frame", "at", "of")},
                             {"running": True, "format": "tiff", "frame": 1, "at": 1, "of": 2})
            self.j("/api/frame/1/settings", {"brightness": 40}, method="PUT")
            self.assertNotEqual(self.call("/api/dust/frame/1.jpg")[1], shown)  # the page gets the frame as it is developed now
            marks.fill = None  # and no model: the frame is written all the same, the answer says what is missing
            with mock.patch.object(dust, "MODEL", self.dir / "no" / "lama_fp32.onnx"), mock.patch.object(dust, "_lama", None):
                code, d = self.j("/api/export", {"format": "jpeg", "frames": [1]})
        self.assertEqual((code, d["files"], d["dust"]["repaired"]), (200, [str(Path("Export/jpeg/frame-1.jpg"))], []))
        self.assertEqual(d["dust"]["unrepaired"][0]["frame"], 1)
        self.assertIn("no model", d["dust"]["unrepaired"][0]["why"])
        self.assertEqual(self.j("/api/export"), (200, {"running": False}))

    def test_the_export_folder_dialog_and_show(self):
        with mock.patch.object(server.desktop, "choose_folder", side_effect=server.desktop.NoDialog("no dialog")):
            self.assertEqual(self.j("/api/export-folder", {})[0], 501)
        with mock.patch.object(server.desktop, "choose_folder", return_value=None):
            self.assertEqual(self.j("/api/export-folder", {}), (200, {"cancelled": True}))
        with mock.patch.object(server.desktop, "choose_folder", return_value=self.folder):
            self.assertEqual(self.j("/api/export-folder", {})[1]["path"], str(self.folder))
        with mock.patch.object(server.desktop, "show_folder") as show:
            self.assertEqual(self.j("/api/reveal", {"path": str(self.dir / "gone")})[0], 404)
            self.assertEqual(self.j("/api/reveal", {"path": "relative"})[0], 404)
            show.assert_not_called()
            self.assertEqual(self.j("/api/reveal", {"path": str(self.folder)})[0], 200)
            show.assert_called_once_with(self.folder)

    def test_showing_the_scans_folder_never_starts_what_lies_there(self):
        """On a Mac the plain `open` acts like a double click: a folder that is an application is started, not shown. The
        scans folder is whatever the settings request named last, so it is shown with the form that only reveals."""
        settings, default = self.dir / "support" / "settings.json", self.dir / "default"
        for name, value in (("SETTINGS_FILE", settings), ("DEFAULT_SCANS", default)):
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)
        bundle = self.dir / "Thing.app"
        (bundle / "Contents").mkdir(parents=True)
        (bundle / "Contents" / "Info.plist").write_text("")
        self.assertEqual(self.j("/api/scans/folder", {"path": str(bundle)})[0], 200)
        with mock.patch.multiple(server.desktop, MAC=True, WINDOWS=False), mock.patch.object(server.desktop.subprocess, "run") as run:
            self.assertEqual(self.j("/api/reveal", {})[0], 200)
        self.assertEqual(run.call_args[0][0], ["open", "-R", str(bundle.resolve())])

    def test_the_scans_folder_chosen_in_the_settings(self):
        settings, default = self.dir / "support" / "settings.json", self.dir / "default"
        for name, value in (("SETTINGS_FILE", settings), ("DEFAULT_SCANS", default)):
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)
        (self.scans / scanner.PREFS_FILE).write_text('{"step": 5}')
        (self.scans / scanner.CALIBRATION_FILE).write_text("{}")
        other = self.dir / "other disk" / "scans"
        code, d = self.j("/api/scans/folder", {"path": str(other)})
        self.assertEqual((code, d["full"], d["kept"]), (200, str(other.resolve()), True))
        self.assertEqual((scanner.SCANS, server.Handler.station.scans), (other.resolve(),) * 2)
        self.assertEqual(json.loads((other / scanner.PREFS_FILE).read_text()), {"step": 5})  # the choices go along
        self.assertTrue((other / scanner.CALIBRATION_FILE).is_file())
        self.assertEqual(json.loads(settings.read_text()), {"scans": str(other.resolve())})  # kept for the next start
        self.assertEqual(self.j("/api/scans/folder")[1]["full"], str(other.resolve()))
        (other / scanner.PREFS_FILE).write_text('{"step": 20}')
        self.j("/api/scans/folder", {"path": str(self.scans)})  # back: its own choices stay as they were
        self.assertEqual(json.loads((self.scans / scanner.PREFS_FILE).read_text()), {"step": 5})
        self.assertEqual(self.j("/api/scans/folder", {"default": True})[1]["full"], str(default.resolve()))
        self.assertIsNone(self.j("/api/scans/folder")[1]["before"])
        settings.write_text(json.dumps({"scans_before": str(self.scans)}))  # moved by the application out of the former default
        d = self.j("/api/scans/folder")[1]
        self.assertEqual((d["before"], d["not_carried"]), (str(self.scans), []))
        settings.write_text(json.dumps({"scans_before": str(self.scans), "not_carried": [scanner.CALIBRATION_FILE, "else"]}))
        self.assertEqual(self.j("/api/scans/folder")[1]["not_carried"], [scanner.CALIBRATION_FILE])  # said by the page
        self.assertEqual(self.j("/api/scans/folder", {"path": "relative"})[0], 400)
        with mock.patch.object(server.desktop, "choose_folder", return_value=None):
            self.assertEqual(self.j("/api/scans/folder", {}), (200, {"cancelled": True}))
        with mock.patch.object(server.Handler.station, "snapshot", return_value={"busy": "scan"}):
            self.assertEqual(self.j("/api/scans/folder", {"path": str(other)})[0], 409)
        self.assertEqual(scanner.SCANS, default.resolve())

    def test_a_scan_folder_swapped_for_a_link_is_not_deleted_through_the_link(self):
        p = mock.patch.object(server, "SETTINGS_FILE", self.dir / "support" / "settings.json")
        p.start()
        self.addCleanup(p.stop)
        keep = self.dir.resolve() / "documents" / "keep"
        keep.mkdir(parents=True)
        (keep / "note.txt").write_text("KEEP")
        self.assertEqual(self.j("/api/open-folder", {"path": str(self.folder)})[0], 200)
        self.ready()
        self.folder.rename(self.dir / "moved")
        self.folder.symlink_to(keep, target_is_directory=True)  # where the scan was opened, a link to a folder of the person's
        self.assertEqual(self.j("/api/scans/folder", {"path": str(keep.parent)})[0], 200)
        code, d = self.j("/api/project/delete", {"confirm": "keep"})
        self.assertEqual(code, 400, d)
        self.assertEqual((keep / "note.txt").read_text(), "KEEP")

    def test_a_deleted_scan_is_in_the_trash_and_in_the_log(self):
        mine = self.scans / "20261201-100000"
        shutil.copytree(self.folder, mine)
        self.j("/api/open", {"name": mine.name})
        self.ready()
        self.assertEqual(self.j("/api/open", {"name": "20261203-100000"})[0], 404)  # gone: the one open stays
        with mock.patch.object(server.support, "note") as note, mock.patch.object(server.desktop, "to_trash", side_effect=server.desktop.NoTrash("none here")):
            self.assertEqual(self.j("/api/project/delete", {"confirm": mine.name})[0], 500)
            self.assertEqual(self.j("/api/project")[1]["name"], mine.name)  # it stays open
            note.assert_not_called()
        with mock.patch.object(server.support, "note") as note:
            self.assertEqual(self.j("/api/project/delete", {"confirm": mine.name})[0], 200)
        self.assertRegex(note.call_args[0][0], rf"^deleted: the scan {mine.name} \(0\.\d\d GB\) is in the {server.desktop.TRASH} now$")
        self.assertTrue((self.trash / mine.name / "pass.raw").exists())
        self.assertEqual(self.j("/api/project")[0], 404)

    def test_the_earlier_copies_removed_are_in_the_log(self):
        with mock.patch.object(server.support, "note") as note, mock.patch.object(server.room, "remove", return_value=["20261201-100000"]), \
                mock.patch.object(server.Handler, "in_use", return_value=set()):
            self.assertEqual(self.j("/api/room", {"names": ["20261201-100000", "20261202-100000"]})[1]["removed"], ["20261201-100000"])
        self.assertEqual([c[0][0] for c in note.call_args_list], ["deleted for good: the scan 20261201-100000, an earlier copy that a newer scan holds whole"])

    def two(self):
        mine, other = self.scans / "20261201-100000", self.scans / "20261202-100000"
        for folder in (mine, other):
            shutil.copytree(self.folder, folder)
        self.j("/api/open", {"name": mine.name})
        self.ready()
        return mine, other

    def test_a_change_made_on_the_scan_that_was_open_before_is_refused(self):
        mine, other = self.two()
        self.j("/api/open", {"name": other.name})
        self.ready()
        window = self.j("/api/cut")[1]["windows"][0]
        for path, body in (("cut", {"windows": [window], "origin": [1]}), ("cut/auto", {"trim": 0}), ("cut/reset", {}),
                           ("dust/repair/1", {}), ("dust/repair", {}), ("dust/infrared/1", {})):
            with self.subTest(path):
                code, said = self.j(f"/api/{path}?scan={mine.name}", body)
                self.assertEqual((code, said.get("error")), (409, f"another scan is open: {other.name}"))
        self.assertFalse((other / "cut.json").exists())
        self.assertEqual(self.j(f"/api/cut?scan={other.name}", {"windows": [window], "origin": [1]})[0], 200)
        self.ready()

    def test_a_scan_opened_while_auto_crop_worked_stays_open(self):
        mine, other = self.two()
        scan, inside, go, said = server.Handler.scan, threading.Event(), threading.Event(), []
        self.addCleanup(go.set)

        def held(trim=0, frame=None):
            inside.set()
            go.wait(30)
            return {}

        with mock.patch.object(scan, "auto_cut", held):
            worker = threading.Thread(target=lambda: said.append(self.j("/api/cut/auto", {"trim": 0})))
            worker.start()
            self.assertTrue(inside.wait(30))
            self.assertEqual(self.j("/api/open", {"name": other.name})[0], 200)  # does not wait for the search
            go.set()
            worker.join(30)
        self.assertEqual(said[0][0], 200)
        self.assertEqual(self.ready()["name"], other.name)

    def test_the_same_scan_turned_over_while_auto_crop_worked_gets_the_crop(self):
        mine, _ = self.two()
        scan, w = server.Handler.scan, [int(v) for v in self.j("/api/cut")[1]["windows"][0]]
        want = [w[0] + 20, w[1] - 20, w[2], w[3]]

        def held(trim=0, frame=None):  # opened again before the crop is kept
            self.assertEqual(self.j("/api/open", {"name": mine.name, "mirror": True})[0], 200)
            self.ready()
            scan.put_cut([want], [1])
            return {}

        with mock.patch.object(scan, "auto_cut", held):
            self.assertEqual(self.j("/api/cut/auto", {"trim": 0})[0], 200)
        self.assertTrue(self.ready()["mirror"])
        self.assertEqual(self.j("/api/cut")[1]["windows"], [want])

    def test_a_scan_handed_on_is_opened_again_after_another_calibration_or_holder(self):
        handler = server.Handler.__new__(server.Handler)
        self.addCleanup(setattr, server.Handler, "handed", None)
        with mock.patch.object(server.Handler, "scan", None):
            first = handler.handed_scan(self.folder)
            self.assertIs(handler.handed_scan(self.folder), first)
            with mock.patch.object(scanner, "holder_choice", return_value="panorama"):
                self.assertIsNot(second := handler.handed_scan(self.folder), first)
            self.assertIsNot(handler.handed_scan(self.folder), second)
            third = handler.handed_scan(self.folder)
            (self.scans / scanner.CALIBRATION_FILE).write_text("{}")
            self.assertIsNot(handler.handed_scan(self.folder), third)

    def test_a_preview_of_a_strip_that_left_gives_no_frame_of_the_one_inside(self):
        folder = self.scans / "20261201-100000"
        shutil.copytree(self.folder, folder)
        (folder / "scan.json").write_text(json.dumps({"dpi": 300, "exposure": 1}))
        plan = {"name": "20261202-100000", "kept": True, "frames": []}
        with mock.patch.object(server.Handler.station, "plan", return_value=plan):
            code, said = self.j(f"/api/scanner/negative?scan={folder.name}&frame=1")
        self.assertEqual(code, 409)
        self.assertIn("loaded after this preview", said["error"])

    def test_a_scan_being_exported_is_not_deleted(self):
        mine = self.scans / "20261201-100000"
        shutil.copytree(self.folder, mine)
        self.j("/api/open", {"name": mine.name})
        self.ready()
        scan, inside, go = server.Handler.scan, threading.Event(), threading.Event()
        self.addCleanup(go.set)

        def held(work):  # the export stands at its first frame
            inside.set()
            go.wait(30)
            raise OSError("ended by the test")

        with mock.patch.object(scan, "with_pass", held):
            worker = threading.Thread(target=lambda: self.assertRaises(OSError, scan.export_many, [1], [{"format": "jpeg", "border": "white"}]))
            worker.start()
            self.assertTrue(inside.wait(30))
            self.assertEqual(self.j("/api/work"), (200, {"export": True, "dust": False}))
            code, said = self.j("/api/project/delete", {"confirm": mine.name})
            self.assertEqual(code, 409, said)
            self.assertTrue((mine / "pass.raw").exists())
            go.set()
            worker.join(30)
        self.assertEqual(self.j("/api/work"), (200, {"export": False, "dust": False}))
        marks = server.dust.marks_of(scan)
        with marks.mending:
            self.assertEqual(self.j("/api/work"), (200, {"export": False, "dust": True}))
            self.assertEqual(self.j("/api/project/delete", {"confirm": mine.name})[0], 409)
        self.assertEqual(self.j("/api/project/delete", {"confirm": mine.name})[0], 200)
        self.assertFalse(mine.exists())

    def test_deleting_an_earlier_scan_forgets_no_strip(self):
        mine, strip = self.scans / "20261201-100000", self.scans / "20261202-100000"
        for folder in (mine, strip):
            shutil.copytree(self.folder, folder)
        station = server.Handler.station
        station._strip_root = strip.name
        for folder, root in ((mine, strip.name), (strip, None)):
            self.j("/api/open", {"name": folder.name})
            self.ready()
            self.assertEqual(self.j("/api/project/delete", {"confirm": folder.name})[0], 200)
            self.assertEqual(station._strip_root, root)

    def test_cut_through_the_api_and_back(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        code, c = self.j("/api/cut")
        self.assertEqual((code, c["custom"], len(c["windows"]), c["lines"], c["pixels"]), (200, False, len(self.found), frames.last_line(LINES, 300), W))
        w = c["windows"]
        a = w[0]
        self.assertEqual(self.j("/api/cut", {"windows": [[0, 5, 0, 5]]})[0], 400)
        self.assertEqual(self.j("/api/cut", {"windows": [[a[0] + 20, a[1] - 20, a[2], a[3]]], "origin": [1]})[0], 200)
        info = self.ready()
        self.assertEqual(len(info["frames"]), 1)
        self.assertEqual(info["custom_cut"], True)
        c = self.j("/api/cut")[1]
        self.assertEqual((c["custom"], c["windows"]), (True, [[a[0] + 20, a[1] - 20, a[2], a[3]]]))
        code, body = self.call("/api/frame/1/thumb.jpg")
        self.assertEqual(code, 200)
        self.assertEqual((server.kept({}), server.kept({"v": "1"})), ({}, {"Cache-Control": "max-age=3600"}))  # kept only by an address that says what it is of
        self.assertEqual(self.j("/api/cut", method="DELETE")[0], 200)
        info = self.ready()
        self.assertEqual((len(info["frames"]), info["custom_cut"]), (len(self.found), False))
        self.assertEqual(self.j("/api/cut/reset", {})[0], 200)
        self.ready()  # let the reload end before the folder goes

    def test_the_cut_waits_for_a_running_export_or_dust_job(self):
        # An export and a dust repair read the windows and the frames' settings of the open scan while they run: a cut
        # then would change them under it (frames written with the new windows and the old numbers).
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        scan, before = server.Handler.scan, self.j("/api/cut")[1]["windows"]
        a = before[0]
        changes = [("/api/cut/auto", {"trim": 0}, "POST"), ("/api/cut", {"windows": [[a[0] + 20, a[1] - 20, a[2], a[3]]], "origin": [1]}, "POST"),
                   ("/api/cut/reset", {}, "POST"), ("/api/cut", None, "DELETE")]
        with scan.export_lock:
            for path, body, method in changes:
                code, said = self.j(path, body, method=method)
                self.assertEqual(code, 409, path)
                self.assertIn("export", said["error"])
        marks = dust.marks_of(scan)
        marks.job["running"] = True
        try:
            self.assertEqual(self.j("/api/cut/auto", {"trim": 0})[0], 409)
        finally:
            marks.job["running"] = False
        self.assertIs(server.Handler.scan, scan)
        self.assertEqual(scan.windows, [tuple(w) for w in before])
        self.assertEqual(self.j("/api/cut/auto", {"trim": 0})[0], 200)  # once they have ended
        self.ready()

    def test_calibration_from_a_folder_elsewhere(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        simulated.SimulatedDriver._calibration_lines(self.folder)
        code, d = self.j("/api/calibration/from-scan", {"path": str(self.folder)})
        self.assertEqual((code, d["source"]), (200, "my scan"))

    def stored_fill(self, name: str, **more) -> dict:
        """The fill of frame 1 as the page gets it, for a scan.json that stores one whose first channel is called `name`."""
        channel = lambda n: {"name": n, "peak": 0.5, "typical": 0.3, "clipped": 0}  # noqa: E731
        stored = {"channels": [channel(name), channel("green"), channel("blue")], "each": [1, 1, 1], **more}
        (self.folder / "scan.json").write_text(json.dumps({"frames": [{"number": 1, "exposure": 1, "fill": stored}]}))
        self.assertEqual(self.j("/api/open-folder", {"path": str(self.folder)})[0], 200)
        return next(f["fill"] for f in self.ready()["frames"] if f["number"] == 1)

    def test_a_stored_fill_with_other_channel_names_is_measured_again(self):
        """scan.json may come from someone else: a fill whose channels are not red, green, blue is not passed to the page."""
        got = self.stored_fill('red"><b>')
        self.assertEqual([c["name"] for c in got["channels"]], ["red", "green", "blue"])
        self.assertNotIn("each", got)  # measured from pass.raw, as for a folder that stores no fill

    def test_a_stored_fill_of_the_scanner_is_kept(self):
        """What joins.own_fills stores (a word, a table and numbers beside the three channels) still reaches the page."""
        got = self.stored_fill("red", basis="film", well=[[1, 1, 1], [1, 1, 1]])
        self.assertEqual((got["each"], got["basis"], got["well"]), ([1, 1, 1], "film", [[1, 1, 1], [1, 1, 1]]))


if __name__ == "__main__":
    unittest.main()


class FilmNumbers(unittest.TestCase):
    """openscan.film_numbers: the number on the film of the frame in each window of a scan made frame by frame."""

    W2, W3, W5 = [8914, 14026, 944, 4431], [14290, 19402, 945, 4428], [25042, 30130, 946, 4426]

    def test_by_the_place_of_each_frame(self):
        listed = [{"number": 2, "window": self.W2}, {"number": 3, "window": self.W3}, {"number": 5, "window": self.W5}]
        self.assertEqual(openscan.film_numbers([self.W2, self.W3, self.W5], listed), [2, 3, 5])
        # the windows cut again by hand or by Auto crop: a little smaller, still where the frames lie
        tight = [[w[0] + 120, w[1] - 90, w[2] + 30, w[3] - 30] for w in (self.W2, self.W3, self.W5)]
        self.assertEqual(openscan.film_numbers(tight, listed), [2, 3, 5])
        # a frame left out and one drawn where none was scanned: the lowest number not taken
        self.assertEqual(openscan.film_numbers([self.W3, [1000, 3000, 900, 4400]], listed), [3, 1])

    def test_without_places(self):
        self.assertEqual(openscan.film_numbers([self.W2, self.W3], [{"number": 2}, {"number": 5}]), [2, 5])  # as many: in order
        self.assertEqual(openscan.film_numbers([self.W2, self.W3], [{"number": 2}]), [1, 2])  # not as many: by the windows
        self.assertEqual(openscan.film_numbers([self.W2, self.W3], None), [1, 2])
