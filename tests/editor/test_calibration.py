"""The calibration of the scanner (bad pixels of the sensor): the station's pass over an empty holder on the simulated driver, the
file it writes, and the editor's server using it. No scanner and no USB; everything under a temporary directory."""

import json
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path, PurePosixPath, PureWindowsPath
from unittest import mock

import numpy as np

from app import server
from app.scanning import scanner, simulated
from app.scans import openscan, projects
from app.system import desktop
from optiscan.film import frames
from optiscan.picture import chain, defects, negative
from optiscan.plustek.chip import session
from tests.helpers import loading

openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
W = frames.WIDTH


def wait(station, timeout=10.0):
    end = time.time() + timeout
    while station.snapshot()["busy"] and time.time() < end:
        time.sleep(0.01)
    assert not station.snapshot()["busy"], "job did not end"
    return station.snapshot()


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        (self.dir / "stored.raw").write_bytes(np.zeros((200, W, 3), "<u2").tobytes())
        self.scans = self.dir / "scans"
        self.scans.mkdir()

    def tearDown(self):
        loading.finish()
        self.tmp.cleanup()

    def station(self):
        return scanner.Station(lambda report: simulated.SimulatedDriver(self.dir / "stored.raw", report, 0.2, 0.05), self.scans)

    def loaded(self):
        station = self.station()
        for button in (station.connect, station.start, station.load):
            button()
            wait(station)
        return station


class Calibrate(Base):
    def test_a_pass_over_an_empty_holder_stores_the_calibration(self):
        station = self.loaded()
        self.assertTrue(station.calibrate())
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIsNone(s["last_scan"])  # nothing is opened in the editor
        self.assertIsNone(s["pass"])
        self.assertIn("Calibrated: 1 columns out, noise R/G/B 40/40/40.", s["message"])
        doc = defects.load(self.scans / scanner.CALIBRATION_FILE)
        self.assertEqual(doc["columns"], [{"x": 1234, "channel": "green", "reasons": ["hot"]}])
        self.assertEqual(doc["scanner"]["id"], "07b3:1422")
        self.assertTrue(doc["source"].startswith("calibration/"))
        folders = list((self.scans / "calibration").iterdir())
        self.assertEqual(len(folders), 1)
        self.assertTrue((folders[0] / "dark-lines.bin").is_file() and (folders[0] / "white-lines.bin").is_file())
        self.assertEqual(station._driver.state, "scanned")  # the holder stays inside
        self.assertFalse((folders[0] / "scan.json").exists())

    def test_the_pass_is_not_in_the_list_of_scans(self):
        station = self.loaded()
        station.calibrate()
        wait(station)
        with mock.patch.object(scanner, "SCANS", self.scans):
            self.assertEqual(projects.scan_list(scanner.SCANS), ([], None))

    def test_a_new_calibration_replaces_the_file(self):
        station = self.loaded()
        station.calibrate()
        wait(station)
        first = defects.load(self.scans / scanner.CALIBRATION_FILE)["source"]
        time.sleep(1.05)  # the folder is named by the second
        station.calibrate()
        wait(station)
        self.assertNotEqual(defects.load(self.scans / scanner.CALIBRATION_FILE)["source"], first)

    def test_it_needs_a_loaded_holder(self):
        station = self.station()
        station.connect()
        wait(station)
        station.calibrate()
        s = wait(station)
        self.assertEqual(s["error"]["kind"], "refused")
        self.assertFalse((self.scans / scanner.CALIBRATION_FILE).exists())

    def test_cancel_stops_the_pass_and_stores_nothing(self):
        station = scanner.Station(lambda report: simulated.SimulatedDriver(self.dir / "stored.raw", report, 30, 0.05), self.scans)
        for button in (station.connect, station.start, station.load):
            button()
            wait(station)
        station.calibrate()
        end = time.time() + 5
        while station.snapshot()["pass"] is None or not station.snapshot()["pass"]["got"]:
            self.assertLess(time.time(), end)
            time.sleep(0.01)
        station.cancel()
        wait(station)
        self.assertFalse((self.scans / scanner.CALIBRATION_FILE).exists())


class Served(Base):
    """The editor's server on a free port, with SCANS in the temporary folder."""

    def setUp(self):
        super().setUp()
        patches = [mock.patch.object(scanner, "SCANS", self.scans), mock.patch.object(scanner, "SCANS", self.scans)]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        server.Handler.station = self.station()
        server.Handler.scan = None
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(setattr, server.Handler, "scan", None)

    def call(self, path, body=None, method=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.http.server_address[1]}{path}", method=method or ("POST" if body is not None else "GET"),
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def test_the_choices_of_the_page_are_kept_in_the_scans_folder(self):
        self.assertEqual(self.call("/api/prefs"), (200, {}))
        self.assertEqual(self.call("/api/prefs", {"keys": {"plain": "KeyP"}, "hidden": ["strip"]}, "PUT")[0], 200)
        self.assertEqual(self.call("/api/prefs")[1], {"keys": {"plain": "KeyP"}, "hidden": ["strip"]})
        self.assertTrue((self.scans / scanner.PREFS_FILE).is_file())
        self.assertEqual(self.call("/api/prefs", ["not", "an", "object"], "PUT")[0], 400)

    def test_black_and_white_is_kept_with_the_scan(self):
        d = self.make_scan()
        self.assertFalse(openscan.Scan(d, False).bw)
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"bw": True}))
        self.assertTrue(openscan.Scan(d, False).bw)  # a scan that says nothing takes the last choice of the page
        server.Handler.scan = scan = openscan.Scan(d, False)
        self.assertEqual(self.call("/api/film", {"film": "colour"}), (200, {"film": "colour", "scan": True, "same": False, "anew": False}))
        self.assertFalse(scan.bw)
        self.assertEqual(json.loads((d / "scan.json").read_text())["film"], "colour")
        self.assertFalse(openscan.Scan(d, False).bw)  # what the scan says wins
        self.assertEqual(scan.look(chain.clean({"saturation": 1.5}))["saturation"], 1.5)
        self.assertFalse(scan.set_film("bw"))  # the same numbers of the film: nothing is opened anew
        self.assertEqual(scan.look(chain.clean({"saturation": 1.5}))["saturation"], 0.0)
        (d / "scan.json").write_text(json.dumps({"bw": True}))  # a scan made before the positive film
        self.assertEqual(openscan.Scan(d, False).film, "bw")

    def test_the_film_of_the_next_scan_leaves_a_scan_made_before_alone(self):
        """An owner's colour scan came up black and white while black and white film was scanned (issue 5, 2026-12-25)."""
        d = self.make_scan()
        (d / "scan.json").write_text(json.dumps({"dpi": 300, "film": "colour"}))
        server.Handler.scan = scan = openscan.Scan(d, False)
        about = (d / "scan.json").read_text()
        nothing = {"film": "bw", "scan": False, "same": False, "anew": False}
        self.assertEqual(self.call("/api/film", {"film": "bw", "next": True}), (200, nothing))
        self.assertEqual(((d / "scan.json").read_text(), scan.film), (about, "colour"))
        self.assertEqual(self.call("/api/film", {"film": "positive", "next": True}), (200, {**nothing, "film": "positive"}))
        self.assertIs(server.Handler.scan, scan)  # not opened anew either
        with mock.patch.object(server.Handler.station, "in_scanner", return_value=True):  # of the film in the scanner: both
            self.assertEqual(self.call("/api/film", {"film": "bw", "next": True}), (200, {"film": "bw", "scan": True, "same": True, "anew": False}))
        self.assertEqual((json.loads((d / "scan.json").read_text())["film"], scan.film), ("bw", "bw"))

    def test_a_scan_that_does_not_name_its_film_keeps_the_one_it_was_opened_with(self):
        d = self.make_scan()
        about = {"dpi": 300, "exposure": 1, "mirror": False}
        (d / "scan.json").write_text(json.dumps(about))
        self.assertEqual(self.call("/api/open", {"name": d.name})[0], 200)
        self.assertEqual(json.loads((d / "scan.json").read_text()), {**about, "film": "colour"})
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"film": "bw"}))
        self.assertEqual(openscan.Scan(d, False).film, "colour")
        (d / "scan.json").unlink()
        openscan.Scan(d, False).keep_film()  # none is made where there is none: it would answer for the side of the film too
        self.assertFalse((d / "scan.json").exists())

    def test_a_positive_film_is_kept_with_the_scan_and_opens_it_anew(self):
        d = self.make_scan()
        server.Handler.scan = scan = openscan.Scan(d, False)
        self.assertEqual(self.call("/api/film", {"film": "slide"})[0], 400)
        self.assertEqual(self.call("/api/film", {"film": "positive"}), (200, {"film": "positive", "scan": True, "same": False, "anew": True}))
        self.assertIsNot(server.Handler.scan, scan)  # another Scan: its numbers are measured as a positive's
        self.assertTrue(server.Handler.scan.positive)
        self.assertEqual(server.Handler.scan.ktag(), server.Handler.scan.tag() + "-pos")
        self.assertEqual(json.loads((d / "scan.json").read_text())["film"], "positive")
        s = server.Handler.scan.look(chain.clean(None))  # the defaults leave the film as it is
        self.assertAlmostEqual(s["contrast"], 1.0)
        self.assertAlmostEqual(s["saturation"], 1.0)
        self.assertTrue(server.Handler.scan.set_film("colour"))

    def test_the_scan_of_before_gives_up_when_the_film_is_another(self):
        d = self.make_scan()
        server.Handler.scan = scan = openscan.Scan(d, False)
        self.assertEqual(self.call("/api/film", {"film": "positive"})[0], 200)
        self.assertIsNot(server.Handler.scan, scan)
        self.assertEqual((scan.dropped, server.Handler.scan.dropped), (True, False))  # it measures no frame and writes no cache any more

    def test_a_page_of_another_site_is_refused(self):
        url = f"http://127.0.0.1:{self.http.server_address[1]}/api/scanner/eject"
        req = urllib.request.Request(url, method="POST", data=b"{}", headers={"Origin": "http://example.com"})
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(req)
        self.assertEqual(caught.exception.code, 403)
        caught.exception.close()

    def make_scan(self, name="20261208-163500", hot=True):
        d = self.scans / name
        d.mkdir()
        simulated.SimulatedDriver._calibration_lines(d)
        if not hot:
            dark = np.fromfile(d / "dark-lines.bin", "<u2").reshape(-1, W, 3).copy()
            dark[:, 1234, 1] -= 250
            dark.tofile(d / "dark-lines.bin")
        (d / "pass.raw").write_bytes(np.zeros((session.pass_lines(300), W, 3), "<u2").tobytes())
        return d

    def test_no_calibration_is_an_empty_object(self):
        self.assertEqual(self.call("/api/calibration"), (200, {}))

    def test_from_scan_stores_and_get_returns_it(self):
        self.make_scan()
        code, doc = self.call("/api/calibration/from-scan", {"name": "20261208-163500"})
        self.assertEqual(code, 200)
        self.assertEqual([c["x"] for c in doc["columns"]], [1234])
        code, got = self.call("/api/calibration")
        self.assertEqual((code, got["source"], got["columns"]), (200, "20261208-163500", doc["columns"]))
        self.assertIsNone(got["applied"])

    def test_from_scan_refusals(self):
        self.assertEqual(self.call("/api/calibration/from-scan", {"name": "../x"})[0], 400)
        self.assertEqual(self.call("/api/calibration/from-scan", {"name": "nothing"})[0], 404)
        d = self.make_scan("20261208-170000")
        (d / "dark-lines.bin").unlink()
        self.assertEqual(self.call("/api/calibration/from-scan", {"name": d.name})[0], 400)
        wide = self.make_scan("20261208-180000")
        (wide / "pass.json").write_text(json.dumps({"line_pixels": 10368}))
        self.assertEqual(self.call("/api/calibration/from-scan", {"name": wide.name})[0], 400)
        self.assertFalse((self.scans / scanner.CALIBRATION_FILE).exists())

    def test_the_route_to_calibrate_starts_the_job(self):
        station = server.Handler.station
        for button in (station.connect, station.start, station.load):
            button()
            wait(station)
        code, _ = self.call("/api/scanner/calibrate", {})
        self.assertEqual(code, 202)
        wait(station)
        self.assertEqual(self.call("/api/calibration")[1]["columns"][0]["x"], 1234)

    def test_the_list_reads_well_and_gives_the_folder(self):
        self.make_scan("20261208-163500")
        self.make_scan("20261207-201306-flip")
        (self.scans / "odd name").mkdir()
        (self.scans / "odd name" / "pass.raw").write_bytes(b"\0" * (W * 6 * 10))
        code, listing = self.call("/api/scans")
        labels = {e["name"]: e["label"] for e in listing}
        self.assertEqual(labels["20261208-163500"], "8 Dec 2026 16:35 · preview")
        self.assertEqual(labels["20261207-201306-flip"], "7 Dec 2026 20:13 · preview · flip")
        self.assertEqual(labels["odd name"], "odd name · 10 lines")
        self.assertEqual([e["name"] for e in listing][0], "odd name")  # reverse order of the names
        code, folder = self.call("/api/scans/folder")
        self.assertEqual(code, 200)
        self.assertIn("path", folder)

    def test_home_is_shortened(self):
        self.assertEqual(desktop.folder_text(Path.home() / "Pictures" / "OptiScan"), str(Path("~", "Pictures", "OptiScan")))
        self.assertEqual(desktop.folder_text(Path("/somewhere/else")), str(Path("/somewhere/else")))

    def test_home_is_shortened_as_windows_and_a_mac_compare_paths(self):
        windows, mac = PureWindowsPath("C:/Users/x"), PurePosixPath("/Users/x")
        for path, home, want in ((r"C:\Users\x\Pictures\OptiScan", windows, r"~\Pictures\OptiScan"),
                                 ("c:/users/X/Scans", windows, r"~\Scans"),  # Windows: either separator, either case
                                 (r"C:\Users\x", windows, "~"),
                                 (r"C:\Users\x-other\Scans", windows, r"C:\Users\x-other\Scans"),
                                 (r"D:\Users\x\Scans", windows, r"D:\Users\x\Scans"),
                                 ("/Users/x/Scans", mac, "~/Scans"),
                                 ("/Users/x", mac, "~"),
                                 ("/Users/x-other", mac, "/Users/x-other"),
                                 ("/srv/scans", PurePosixPath("/"), "/srv/scans")):
            with self.subTest(path):
                self.assertEqual(desktop.folder_text(type(home)(path), home), want)

    def test_reveal_shows_the_scans_folder_in_the_file_manager(self):
        with mock.patch.object(server.desktop, "show_folder") as show:
            self.assertEqual(self.call("/api/reveal", {})[0], 200)
            show.assert_called_once_with(self.scans)


class Used(Base):
    """Scan (app/scans/openscan.py) with a stored calibration."""

    def store(self, columns, width=W):
        doc = {"date": "2026-12-08T16:40:00", "scanner": {}, "source": "x", "width": width, "summary": {}, "columns": columns}
        (self.scans / scanner.CALIBRATION_FILE).write_text(json.dumps(doc))

    def scan(self, mirror=False):
        d = self.scans / "20261208-170000"
        d.mkdir(exist_ok=True)
        with mock.patch.object(scanner, "SCANS", self.scans):
            return openscan.Scan(d, mirror)

    def test_without_a_calibration_nothing_changes(self):
        s = self.scan()
        self.assertEqual((s.calibration, s.ckey, s.tag()), (None, "", "p"))
        gains = np.ones((W, 3), "f4")
        self.assertIs(s._with_defects(gains), gains)

    def test_the_cache_name_follows_the_columns(self):
        self.store([{"x": 10, "channel": "red", "reasons": ["hot"]}])
        a = self.scan(True).tag()
        self.assertTrue(a.startswith("m-c"))
        self.store([{"x": 11, "channel": "red", "reasons": ["hot"]}])
        self.assertNotEqual(self.scan(True).tag(), a)
        self.store([{"x": 10, "channel": "red", "reasons": ["weak"]}])
        self.assertEqual(self.scan(True).tag(), a)  # the same columns, the same cache
        self.store([])
        self.assertEqual(self.scan(True).tag(), "m")

    def test_another_width_is_not_used(self):
        self.store([{"x": 10, "channel": "red", "reasons": ["hot"]}], width=10368)
        self.assertIsNone(self.scan().calibration)

    def test_the_bad_column_is_drawn_from_its_neighbours_in_the_picture(self):
        self.store([{"x": 300, "channel": "green", "reasons": ["hot"]}, {"x": 301, "channel": "green", "reasons": ["hot"]}])
        s = self.scan()
        rng = np.random.default_rng(3)
        data = np.full((600, W, 3), 20000, "<u2")
        data[:, 300:302, 1] = 60000
        data[:, :, 0] += rng.integers(0, 5, (600, W), dtype="<u2")
        gains = s._with_defects(np.ones((W, 3), "f4"))
        plain = negative.window(data, 100, 400, 200, 400, gains=np.ones((W, 3), "f4"))
        fixed = negative.window(data, 100, 400, 200, 400, gains=gains)
        self.assertGreater(plain[100:101, 100:102, 1].min(), 59000)
        self.assertTrue(np.allclose(fixed[:, 100:102, 1], 20000))
        self.assertTrue(np.array_equal(fixed[:, :, 0], plain[:, :, 0]))  # the other colours are as they were
        self.assertEqual(s.info()["calibration"], "2026-12-08T16:40:00")


if __name__ == "__main__":
    unittest.main()
