"""Opening a folder from anywhere and cutting the frames by hand (app/server.py): validation, cut.json, the settings that follow
their frame, the cache key, and a scan outside the scans folder served, edited and exported where it is."""

import json
import sys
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

import loading

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import dust  # noqa: E402
import scanner  # noqa: E402
import server  # noqa: E402
server.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
server.BACKGROUND = False  # and without work done ahead in a thread
from optiscan import frames, session  # noqa: E402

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
        return server.validate_windows(windows, kw.get("lines", 3000), kw.get("width", W), kw.get("dpi", 300))

    def test_good_windows_come_back_as_int_tuples(self):
        self.assertEqual(self.check([[10, 300, 100, 3000], [300, 600, 100.4, 3000]]), [(10, 300, 100, 3000), (300, 600, 100, 3000)])

    def test_each_fault_is_named(self):
        for windows, word in [([], "list"), ("x", "list"), ([[1, 2, 3]], "four"), ([[0, 300, 0, True]], "four"), ([[-1, 300, 0, 3000]], "outside"),
                              ([[0, 3001, 0, 3000]], "outside"), ([[0, 300, 0, W + 1]], "outside"), ([[10, 20, 0, 3000]], "small"),
                              ([[0, 300, 0, 50]], "small"), ([[0, 500, 0, 3000], [400, 900, 0, 3000]], "overlap"),
                              ([[500, 900, 0, 3000], [0, 400, 0, 3000]], "overlap")]:
            with self.assertRaisesRegex(ValueError, word):
                self.check(windows)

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
        patch = mock.patch.object(server, "SCANS", self.scans)
        patch.start()
        self.addCleanup(patch.stop)
        self.addCleanup(self.tmp.cleanup)
        self.folder = self.dir / "elsewhere" / "my scan"
        self.folder.mkdir(parents=True)
        self.found = film_pass(self.folder / "pass.raw")

    def scan(self, mirror=False):
        s = server.Scan(self.folder, mirror)
        s.dpi, s.windows = 300, list(self.found)
        return s

    def test_the_test_pass_has_frames(self):
        self.assertGreaterEqual(len(self.found), 2)

    def test_round_trip_and_the_cache_key(self):
        s = self.scan()
        self.assertEqual((s.cut, s.tag()), (None, "p"))
        a, b = self.found[0], self.found[1]
        s.put_cut([list(a), [b[0] + 10, b[1] - 10, b[2], b[3]]])
        again = server.Scan(self.folder, False)
        self.assertEqual(again.cut, [a, (b[0] + 10, b[1] - 10, b[2], b[3])])
        self.assertTrue(again.tag().startswith("p-w"))
        self.assertTrue(again.cut_info()["custom"])
        s.put_cut([list(a), [b[0] + 20, b[1] - 10, b[2], b[3]]])
        self.assertNotEqual(server.Scan(self.folder, False).tag(), again.tag())
        s.reset_cut()
        self.assertEqual(server.Scan(self.folder, False).tag(), "p")
        self.assertFalse((self.folder / "cut.json").exists())

    def test_the_cut_is_used_instead_of_the_found_windows(self):
        s = self.scan()
        a = self.found[0]
        s.put_cut([[a[0] + 5, a[1] - 5, a[2], a[3]]])
        t = server.Scan(self.folder, False)
        t.cache.mkdir()
        t.with_pass(lambda samples, data: t._build(None, {}, samples, data))
        self.assertEqual(t.windows, [(a[0] + 5, a[1] - 5, a[2], a[3])])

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
        for target, name in ((server, "SCANS"), (scanner, "SCANS")):
            p = mock.patch.object(target, name, self.scans)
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
        self.assertTrue((self.folder / "app-cache").is_dir())
        code, d = self.j("/api/export", {"format": "tiff", "frames": [1]})
        self.assertEqual(code, 200)
        self.assertTrue((self.folder / "export" / "tiff-srgb" / "frame-1.tif").is_file())  # a folder of its own for each format
        self.assertEqual(list(self.scans.iterdir()), [])  # nothing was written into the scans folder
        code, d = self.j("/api/open", {"path": str(self.folder), "mirror": True})  # the film-side switch of the page
        self.assertEqual(code, 200)
        self.assertTrue(json.loads((self.folder / "scan.json").read_text())["mirror"])
        self.ready()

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
        self.assertFalse((self.folder / "export").exists())
        code, d = self.j("/api/export", {"format": "jpeg", "frames": [1], "folder": str(self.dir / "gone")})
        self.assertEqual(code, 400)
        self.assertIn("not there", d["error"])
        self.assertEqual(self.j("/api/export", {"format": "jpeg", "frames": [1], "folder": "relative"})[0], 400)
        code, d = self.j("/api/export", {"format": "jpeg", "frames": [1]})  # without a folder: beside the scan
        self.assertEqual((code, d["files"]), (200, ["export/jpeg/frame-1.jpg"]))
        code, d = self.j("/api/export", {"format": "instagram", "frames": [1], "folder": str(chosen)})
        self.assertEqual((code, d["files"]), (200, [str(chosen / "my scan-frame-1.jpg")]))  # into the folder itself

    def test_the_export_says_how_far_it_is_and_what_became_of_the_dust(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        self.assertEqual(self.j("/api/export"), (200, {"running": False}))  # none is running
        code, d = self.j("/api/export", {"format": "tiff", "frames": [1]})
        self.assertEqual(code, 200)
        self.assertNotIn("dust", d)  # nothing is marked: nothing to say
        self.assertEqual(self.j("/api/dust/marks/1", {"marks": [{"kind": "dust", "r": 6, "points": [[200, 100]]}]}, method="PUT"), (200, {"kept": 1}))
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
        self.assertEqual((code, d["files"], d["dust"]["repaired"]), (200, ["export/jpeg/frame-1.jpg"], []))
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

    def test_the_scans_folder_chosen_in_the_settings(self):
        settings, default = self.dir / "support" / "settings.json", self.dir / "default"
        for name, value in (("SETTINGS_FILE", settings), ("DEFAULT_SCANS", default)):
            p = mock.patch.object(server, name, value)
            p.start()
            self.addCleanup(p.stop)
        (self.scans / server.PREFS_FILE).write_text('{"step": 5}')
        (self.scans / scanner.CALIBRATION_FILE).write_text("{}")
        other = self.dir / "other disk" / "scans"
        code, d = self.j("/api/scans/folder", {"path": str(other)})
        self.assertEqual((code, d["full"], d["kept"]), (200, str(other.resolve()), True))
        self.assertEqual((server.SCANS, scanner.SCANS, server.Handler.station.scans), (other.resolve(),) * 3)
        self.assertEqual(json.loads((other / server.PREFS_FILE).read_text()), {"step": 5})  # the choices go along
        self.assertTrue((other / scanner.CALIBRATION_FILE).is_file())
        self.assertEqual(json.loads(settings.read_text()), {"scans": str(other.resolve())})  # kept for the next start
        self.assertEqual(self.j("/api/scans/folder")[1]["full"], str(other.resolve()))
        (other / server.PREFS_FILE).write_text('{"step": 20}')
        self.j("/api/scans/folder", {"path": str(self.scans)})  # back: its own choices stay as they were
        self.assertEqual(json.loads((self.scans / server.PREFS_FILE).read_text()), {"step": 5})
        self.assertEqual(self.j("/api/scans/folder", {"default": True})[1]["full"], str(default.resolve()))
        self.assertEqual(self.j("/api/scans/folder", {"path": "relative"})[0], 400)
        with mock.patch.object(server.desktop, "choose_folder", return_value=None):
            self.assertEqual(self.j("/api/scans/folder", {}), (200, {"cancelled": True}))
        with mock.patch.object(server.Handler.station, "snapshot", return_value={"busy": "scan"}):
            self.assertEqual(self.j("/api/scans/folder", {"path": str(other)})[0], 409)
        self.assertEqual(server.SCANS, default.resolve())

    def test_cut_through_the_api_and_back(self):
        self.j("/api/open", {"path": str(self.folder)})
        self.ready()
        code, c = self.j("/api/cut")
        self.assertEqual((code, c["custom"], len(c["windows"]), c["lines"], c["pixels"]), (200, False, len(self.found), LINES, W))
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
        scanner.SimulatedDriver._calibration_lines(self.folder)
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
        """What scanner.own_fills stores (a word, a table and numbers beside the three channels) still reaches the page."""
        got = self.stored_fill("red", basis="film", well=[[1, 1, 1], [1, 1, 1]])
        self.assertEqual((got["each"], got["basis"], got["well"]), ([1, 1, 1], "film", [[1, 1, 1], [1, 1, 1]]))


if __name__ == "__main__":
    unittest.main()


class FilmNumbers(unittest.TestCase):
    """server.film_numbers: the number on the film of the frame in each window of a scan made frame by frame."""

    W2, W3, W5 = [8914, 14026, 944, 4431], [14290, 19402, 945, 4428], [25042, 30130, 946, 4426]

    def test_by_the_place_of_each_frame(self):
        listed = [{"number": 2, "window": self.W2}, {"number": 3, "window": self.W3}, {"number": 5, "window": self.W5}]
        self.assertEqual(server.film_numbers([self.W2, self.W3, self.W5], listed), [2, 3, 5])
        # the windows cut again by hand or by Auto crop: a little smaller, still where the frames lie
        tight = [[w[0] + 120, w[1] - 90, w[2] + 30, w[3] - 30] for w in (self.W2, self.W3, self.W5)]
        self.assertEqual(server.film_numbers(tight, listed), [2, 3, 5])
        # a frame left out and one drawn where none was scanned: the lowest number not taken
        self.assertEqual(server.film_numbers([self.W3, [1000, 3000, 900, 4400]], listed), [3, 1])

    def test_without_places(self):
        self.assertEqual(server.film_numbers([self.W2, self.W3], [{"number": 2}, {"number": 5}]), [2, 5])  # as many: in order
        self.assertEqual(server.film_numbers([self.W2, self.W3], [{"number": 2}]), [1, 2])  # not as many: by the windows
        self.assertEqual(server.film_numbers([self.W2, self.W3], None), [1, 2])
