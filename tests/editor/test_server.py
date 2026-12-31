"""HTTP layer of the editor (app/server.py): static files, the Host check, body limit, query errors, 500 answers, prefs."""

import contextlib
import http.client
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from urllib.parse import quote

import numpy as np

from app import server
from app.scanning import scanner
from app.scans import openscan
from app.system import scanfolder, support
from optiscan.picture import chain
from optiscan.plustek import models

ROOT = Path(__file__).resolve().parents[2]
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread


class FakeScan:
    ready = True
    density = {1: None}

    def thumb(self, n, size):
        return b""

    def level(self, n, level):
        raise RuntimeError("boom")


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (scanner.SCANS, server.Handler.scan)
        scanner.SCANS = Path(self.tmp.name)
        server.Handler.scan = None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        scanner.SCANS, server.Handler.scan = self.old
        self.tmp.cleanup()

    def ask(self, method, path, body=None, headers=None):
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_static_and_missing(self):
        status, data = self.ask("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", data.lower())
        self.assertEqual(self.ask("GET", "/nothing.js")[0], 404)
        self.assertEqual(self.ask("GET", "/../server.py")[0], 404)

    def test_foreign_host_refused(self):
        self.assertEqual(self.ask("GET", "/", headers={"Host": "example.com"})[0], 403)
        self.assertEqual(self.ask("GET", "/", headers={"Host": "127.0.0.1:1"})[0], 403)
        self.assertEqual(self.ask("GET", "/", headers={"Origin": "http://evil.example"})[0], 403)

    def test_body_limit(self):
        for length in (server.BODY_LIMIT + 1, -5):  # the claim is refused before any body is read
            status, data = self.ask("PUT", "/api/prefs", headers={"Content-Length": str(length)})
            self.assertEqual(status, 413)
            self.assertIn("error", json.loads(data))
        self.assertEqual(self.ask("PUT", "/api/prefs", body=b"[]")[0], 400)  # not an object

    def test_bad_query_is_400_with_a_message(self):
        server.Handler.scan = FakeScan()
        status, data = self.ask("GET", "/api/frame/1/density?level=abc")
        self.assertEqual(status, 400)
        self.assertIn("level", json.loads(data)["error"])
        status, data = self.ask("GET", "/api/frame/1/thumb.jpg?size=x")
        self.assertEqual((status, "size" in json.loads(data)["error"]), (400, True))

    def test_body_of_the_wrong_shape_is_400(self):
        # a list where an object is expected: .get() on it is an AttributeError, a bad request and not a fault
        status, data = self.ask("POST", "/api/film", body=b"[1]", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data))

    def test_internal_error_is_500_json(self):
        server.Handler.scan = FakeScan()
        err = sys.stderr
        sys.stderr = open(self.tmp.name + "/err.txt", "w")  # the traceback is meant to be printed
        try:
            status, data = self.ask("GET", "/api/frame/1/density")
        finally:
            sys.stderr.close()
            sys.stderr = err
        self.assertEqual(status, 500)
        self.assertIn("boom", json.loads(data)["error"])

    def test_prefs_round_trip(self):
        self.assertEqual(json.loads(self.ask("GET", "/api/prefs")[1]), {})
        self.assertEqual(self.ask("PUT", "/api/prefs", body=json.dumps({"a": 1}).encode())[0], 200)
        self.assertEqual(json.loads(self.ask("GET", "/api/prefs")[1]), {"a": 1})

    def test_prefs_come_inside_the_page(self):
        chosen = {"film": "bw", "note": "</script><b>"}
        self.assertEqual(self.ask("PUT", "/api/prefs", body=json.dumps(chosen).encode())[0], 200)
        page = self.ask("GET", "/")[1].decode()
        inside = page.split('id="prefs">', 1)[1].split("</script>", 1)[0]
        self.assertEqual(json.loads(inside), chosen)

    def test_infrared_is_a_setting_of_the_135i_only(self):
        """"Infrared capture" and how it is taken: on by default for an OpticFilm 135i, as a pass of its own at 1800, the
        one way the editor has there; never offered for a 135; kept with the other choices (editor.json) and read by
        scanner.infrared_choice."""
        from app.scanning import scanner
        scans = Path(self.tmp.name)
        for name in ("OpticFilm 135i", "OpticFilm 135i (simulated)"):
            self.assertEqual(scanner.infrared_choice(scans, name), {"offered": True, "capture": True, "mode": "separate", "dpi": 1800, "modes": ["separate"]})
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135"), {"offered": False, "capture": False, "mode": "toggle", "dpi": 3600, "modes": []})
        for name in ("OpticFilm 8200i Ai", "OpticFilm 8300i"):  # on or off, nothing else to choose
            self.assertEqual(scanner.infrared_choice(scans, name), {"offered": True, "capture": True, "mode": "toggle", "dpi": 3600, "modes": []})
        self.assertFalse(scanner.infrared_choice(scans, "")["offered"])  # no scanner connected
        self.assertFalse(json.loads(self.ask("GET", "/api/infrared")[1])["offered"])  # no scanner, no scan open
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared": False, "infrared_mode": "separate"}).encode())
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i"), {"offered": True, "capture": False, "mode": "separate", "dpi": 1800, "modes": ["separate"]})
        self.assertEqual(scanner.infrared_choice(scans), {"offered": True, "capture": False, "mode": "separate", "dpi": 3600, "modes": []})  # a stored scan with infrared
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared": True, "infrared_mode": "toggle", "infrared_dpi": 3600}).encode())
        choice = scanner.infrared_choice(scans, "OpticFilm 135i")  # what the person chose is kept, also where the editor has no such pass
        self.assertEqual((choice["mode"], choice["dpi"], choice["modes"]), ("toggle", 3600, ["separate"]))
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared": True, "infrared_mode": "sideways"}).encode())
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i")["mode"], "separate")
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared_mode": "separate", "infrared_dpi": 1800}).encode())
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i")["dpi"], 1800)
        self.ask("PUT", "/api/prefs", body=json.dumps({"infrared_dpi": 1200}).encode())   # not a resolution of the pass
        self.assertEqual(scanner.infrared_choice(scans, "OpticFilm 135i")["dpi"], 1800)
        self.assertEqual(server.infrared_offer("OpticFilm 135", None)["offered"], False)
        self.assertEqual(server.infrared_offer("OpticFilm 135i", None)["offered"], True)

    def test_a_135i_makes_no_infrared_pass_of_black_and_white_film(self):
        """Neither the pass nor the white lines for it; the setting itself stays on for the next colour film."""
        with tempfile.TemporaryDirectory() as t:
            scans = Path(t)
            station = scanner.Station(scans=scans)
            station._driver = driver = SimpleNamespace(infrared_separate=False, strip_infrared=True)
            prefs = scans / scanner.PREFS_FILE
            with mock.patch.object(station, "snapshot", return_value={"model": models.OF135I.name}):
                for kept, dpi in (({}, 1800), ({"film": "bw"}, None), ({"bw": True}, None), ({"film": "positive"}, 1800), ({"film": "colour", "infrared": False}, None)):
                    with self.subTest(kept):
                        prefs.write_text(json.dumps(kept))
                        self.assertEqual(station._infrared_for(False), (dpi, None))
                        self.assertEqual(driver.infrared_separate, dpi is not None)
                prefs.write_text('{"film": "bw"}')
                self.assertTrue(scanner.infrared_choice(scans, models.OF135I.name)["capture"])
                driver.strip_infrared = False  # the preview was made as of black and white film: colour now wants another
                prefs.write_text('{"film": "colour"}')
                self.assertEqual(station._infrared_for(True), (None, scanner.NO_WHITE))

    def test_a_scan_with_an_infrared_picture_offers_the_setting_without_a_scanner(self):
        folder = Path(self.tmp.name) / "scan"
        folder.mkdir()
        (folder / "pass.raw").write_bytes(bytes(4 * 8 * 6))
        scan = SimpleNamespace(dir=folder, width=8, pass_lines=lambda: 4)
        self.assertFalse(server.infrared_offer(None, scan)["offered"])
        (folder / "infrared.raw").write_bytes(bytes(4 * 8 * 2))
        self.assertTrue(server.infrared_offer(None, scan)["offered"])
        self.assertTrue(server.infrared_offer("OpticFilm 135", scan)["offered"])  # a 135 connected, a 135i scan open
        self.assertEqual(server.infrared_offer("OpticFilm 135i", scan)["modes"], ["separate"])  # the scanner's own choices, whatever is open

    def test_infrared_is_offered_by_the_name_of_the_scanner(self):
        with mock.patch.dict(models.TRIAL_MODELS, {models.OF8300I.product_id: models.OF8300I}):
            for model in (models.OF135, models.OF135I, models.OF8200I, models.OF8300I):
                for name in (model.name, f"{model.name} (simulated)"):
                    self.assertEqual(server.infrared_offer(name, None)["offered"], model is not models.OF135, name)

    # ---- what goes into the program's log and into a report ----

    def heard(self, *asks):
        """The answers to `asks` and what they put into the log."""
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            answers = [self.ask(*a) for a in asks]
        return answers, out.getvalue()

    def test_a_report_is_told_before_it_is_made(self):
        logs = Path(self.tmp.name) / "8200i-logs" / "20261221-frame"
        logs.mkdir(parents=True)
        (logs / "usb-1.log").write_text("NOTE\n")
        (logs / "pass.raw").write_bytes(b"a picture")
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(support.contents, "__defaults__", (None, Path(folder))), \
                mock.patch.object(support.report, "__defaults__", (None, Path(folder), None)), mock.patch.object(support, "reveal") as reveal, \
                mock.patch.object(server.Handler, "station", SimpleNamespace(snapshot=lambda: {"model": "OpticFilm 8200i Ai"}), create=True):
            status, data = self.ask("GET", "/api/report")
            said = json.loads(data)
            self.assertEqual((status, said["files"]), (200, ["report.txt", "8200i-logs/20261221-frame/usb-1.log"]))
            self.assertIn("8200i-logs: 1 file of 1 step,", said["text"])
            self.assertEqual(list(Path(folder).iterdir()), [])   # asking makes nothing
            self.assertEqual(self.ask("POST", "/api/report", b"{}")[0], 200)
            with zipfile.ZipFile(reveal.call_args.args[0]) as z:
                self.assertEqual(z.namelist(), said["files"])

    def test_an_error_of_the_page_goes_into_the_log(self):
        with mock.patch.object(support, "_page_times", support.deque(maxlen=support.PAGE_ERRORS)):
            answers, log = self.heard(("POST", "/api/page-error", json.dumps({"message": "x is undefined", "where": "cut.js:3"}).encode()),
                                      ("POST", "/api/page-error", None, {"Content-Length": str(server.PAGE_ERROR_LIMIT + 1)}),
                                      ("POST", "/api/page-error", b"{}", {"Origin": "http://evil.example"}))
        self.assertEqual([status for status, _ in answers], [200, 413, 403])
        self.assertEqual(json.loads(answers[0][1]), {"written": True})
        self.assertRegex(log, r"^\d\d:\d\d:\d\d page error: x is undefined \(cut\.js:3\)\n$")   # and nothing of the other two

    def test_what_is_asked_of_the_scanner_goes_into_the_log(self):
        station = SimpleNamespace(scans=Path(self.tmp.name), snapshot=dict, scan=lambda options: True, eject=lambda: False, cancel=lambda eject: None)
        for name in ("connect", "prepare", "start", "load", "calibrate"):
            setattr(station, name, lambda: True)
        with mock.patch.object(server.Handler, "station", station, create=True):
            answers, log = self.heard(("POST", "/api/scanner/scan", b'{"dpi": 300, "mirror": true}'), ("POST", "/api/scanner/eject", b"{}"),
                                      ("POST", "/api/scanner/cancel", b'{"eject": true}'), ("GET", "/api/scanner"))
        self.assertEqual([status for status, _ in answers], [202, 409, 202, 200])
        self.assertEqual([line[9:] for line in log.splitlines()], [
            'asked: scan {"dpi": 300, "mirror": true}', "asked: eject", "eject: not taken, the scanner is busy", 'asked: cancel {"eject": true}'])

    def test_the_picture_of_a_pass_made_by_hand(self):
        """GET /api/scanner/hand: the rows that came since, of the picture the page has, or all of the one there is now."""
        picture = SimpleNamespace(id=1766390400123)
        asked = []

        def hand_rows(number, since):
            asked.append((number, since))
            return (picture, since, np.arange(2 * 5 * 3, dtype="<u2").reshape(2, 5, 3)) if number else (None, 0, np.zeros((0, 0, 3), "<u2"))
        with mock.patch.object(server.Handler, "station", SimpleNamespace(hand_rows=hand_rows), create=True):
            for query, said, rows in (("?id=1766390400123&since=7", ["1766390400123", "7", "2", "5"], list(range(30))), ("", ["0", "0", "0", "0"], [])):
                c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
                self.addCleanup(c.close)
                c.request("GET", f"/api/scanner/hand{query}")
                r = c.getresponse()
                self.assertEqual([r.headers[name] for name in ("X-Id", "X-First", "X-Rows", "X-Width")], said)
                self.assertEqual(np.frombuffer(r.read(), "<u2").tolist(), rows)
        self.assertEqual(asked, [(1766390400123, 7), (0, 0)])

    def test_the_station_is_given_the_log(self):
        station = SimpleNamespace()
        with mock.patch.object(server.Handler, "station", None, create=True):
            httpd = server.editor(station)
            httpd.server_close()
        self.assertIs(station.note, support.note)


class Simulations(unittest.TestCase):
    """--simulate-model: the drivers of app/scanning/simulated.py by name."""

    def test_every_model_has_a_name(self):
        self.assertEqual(set(server.SIMULATED), set(models.KEYS.values()))

    def test_a_holder_pulled_by_the_scanner_and_one_pushed_by_hand(self):
        class Made:
            def __init__(self, raw, report=None, preview_raw=None):
                self.args = raw, report, preview_raw

        class MadeByHand:
            def __init__(self, raw, report=None):
                self.args = raw, report
        for model, name in server.SIMULATED.items():
            by_hand = model in models.BY_HAND
            with mock.patch.object(server.simulated, name, MadeByHand if by_hand else Made, create=True):
                driver = server.simulation(model, Path("a"), Path("b"))("report")
            self.assertEqual(driver.args, (Path("a"), "report") if by_hand else (Path("a"), "report", Path("b")))
            self.assertEqual(getattr(driver, "return_seconds", None), None if by_hand else 8.0)

    def test_one_that_is_not_there_is_said(self):
        err = io.StringIO()
        with tempfile.NamedTemporaryFile() as raw, contextlib.redirect_stderr(err), \
                mock.patch.dict(server.SIMULATED, {"8300i": "SimulatedDriverOfNone"}):
            self.assertEqual(server.main(["--simulate", raw.name, "--simulate-model", "8300i"]), 2)
        self.assertIn("no simulated 8300i here: app/scanning/simulated.py has no SimulatedDriverOfNone", err.getvalue())


if __name__ == "__main__":
    unittest.main()


def textured_pass(path: Path, seed: int = 3) -> None:
    """A 300 dpi pass: the holder dark, in each window of the holder a negative of three colours with some texture."""
    import numpy as np

    from optiscan.film import frames
    from optiscan.plustek.chip import session
    rng = np.random.default_rng(seed)
    w, tint = frames.WIDTH, np.array([1.0, 0.6, 0.35]) * np.array([1.0, 1.0 + 0.3 * (seed % 2), 1.0])
    data = np.full((session.pass_lines(300), w, 3), 600, "<u2")
    y0, y1 = frames.ACROSS
    for a, b in frames._windows(300):
        base = rng.uniform(3000, 40000, (b - a, y1 - y0))
        data[a:b, y0:y1] = np.minimum(base[..., None] * tint, 65535).astype("<u2")
    path.write_bytes(data.tobytes())


class StripNumbers(unittest.TestCase):
    """A scan of a preview's frames is developed by the numbers the preview itself shows, measured the same way at any
    resolution; the table's positive follows the numbers."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        self.preview, self.frames = root / "preview", root / "frames"
        for d in (self.preview, self.frames):
            d.mkdir()
        textured_pass(self.preview / "pass.raw")
        textured_pass(self.frames / "pass.raw", seed=4)  # as many frames as the preview has, of other colours
        (self.frames / "scan.json").write_text(json.dumps({"of": "preview"}))

    def opened(self, folder):
        s = openscan.Scan(folder, False)
        s.load()
        self.assertIsNone(s.error)
        return s

    def test_a_scan_of_as_many_frames_takes_the_numbers_of_its_preview(self):
        preview, scan = self.opened(self.preview), self.opened(self.frames)
        for k in ("low", "high", "balance", "exposure"):
            self.assertEqual(scan.numbers[k], preview.numbers[k])
        self.assertEqual(len(preview.numbers["frames"]), 6)
        self.assertEqual(len(scan.numbers["frames"]), 6)
        (self.frames / "scan.json").unlink()
        shutil.rmtree(self.frames / "OptiScan data" / "app-cache")
        self.assertNotEqual(self.opened(self.frames).numbers["low"], preview.numbers["low"])  # its own colours

    def test_a_300_dpi_pass_is_measured_at_300_dpi(self):
        import numpy as np

        from optiscan.picture import develop, negative
        s = self.opened(self.preview)
        data = np.fromfile(self.preview / "pass.raw", "<u2").reshape(-1, s.width, 3)
        self.assertEqual(s.numbers, develop.measure([negative.window(data, *w, 300, False, s.gains) for w in s.windows], auto=True))

    def test_the_strip_shows_frames_of_other_densities_as_edit_does(self):
        """Each frame of the strip has its own shift (issue 24): frames two stops apart came out almost black and washed out."""
        import numpy as np
        from PIL import Image

        from optiscan.film import frames
        from optiscan.picture import chain, colour
        from optiscan.plustek.chip import session
        w, (y0, y1) = frames.WIDTH, frames.ACROSS
        data = np.full((session.pass_lines(300), w, 3), 600, "<u2")
        for (a, b), light in zip(frames._windows(300), (1, 0.25, 0.5, 1, 0.25, 0.5)):
            data[a:b, y0:y1] = (np.broadcast_to(np.linspace(6000, 40000, y1 - y0), (b - a, y1 - y0))[..., None] * [1.0, 0.6, 0.35] * light).astype("<u2")
        (self.preview / "pass.raw").write_bytes(data.tobytes())
        for mirror in (False, True):
            s = openscan.Scan(self.preview, mirror)
            s.load()
            self.assertIsNone(s.error)
            self.assertGreater(np.ptp([f["shift"] for f in s.numbers["frames"]]), 0.05)  # the frames do differ
            strip = np.asarray(Image.open(io.BytesIO(s.strip_jpg)).convert("RGB"), np.float32) / 255
            kl, kp = max(1, openscan.STRIP_PIXELS * s.dpi // frames.DPI), s.strip_pixels()
            for n, (x0, x1, p0, p1) in enumerate(s.windows, 1):
                part = strip if mirror else strip[:, ::-1]
                got = part[x0 // kl + 2:x1 // kl - 2, p0 // kp + 2:p1 // kp - 2].mean()
                whole = colour.to_srgb(chain.render_wide(s.density[n], s.look(chain.clean(None)), s.exposure, *s.stats[n])).mean()
                self.assertAlmostEqual(got, whole, delta=0.04, msg=f"frame {n}, mirror {mirror}")

    def test_the_pass_lies_as_its_frames_do(self):
        """The strip, the table picture and a crop laid over a frame of Edit by a turn alone, not as its mirror image."""
        import numpy as np
        from PIL import Image

        from optiscan.film import frames
        from optiscan.picture import negative
        from optiscan.plustek.chip import session
        w, (y0, y1) = frames.WIDTH, frames.ACROSS
        data = np.full((session.pass_lines(300), w, 3), 600, "<u2")
        for a, b in frames._windows(300):
            data[a:b, y0:y1] = 6000
            data[a:(a + b) // 2, y0:(y0 + y1) // 2] = 40000   # one corner of each frame lets the light through
        (self.preview / "pass.raw").write_bytes(data.tobytes())
        for mirror in (False, True):
            s = openscan.Scan(self.preview, mirror)
            s.load()
            x0, x1, p0, p1 = s.windows[2]
            edit = negative.window(data, x0, x1, p0, p1, 300, mirror)[..., 1]
            h, v = edit.shape[0] // 4, edit.shape[1] // 4
            corners = np.array([[edit[h, v], edit[h, 3 * v]], [edit[3 * h, v], edit[3 * h, 3 * v]]])
            for name, body, light in (("table", s.table_jpg(raw=True), 1), ("strip", s.strip_jpg, -1), ("crop", s.raw_crop(0, 0, s.pass_lines(), w, 4)[0], 1)):
                got = np.asarray(Image.open(io.BytesIO(body)).convert("L"), float)
                kl, kp = got.shape[0] / s.pass_lines(), got.shape[1] / w
                left, right = (w - p1, w - p0) if s.flipped else (p0, p1)
                part = got[int(x0 * kl):int(x1 * kl), int(left * kp):int(right * kp)]
                h, v = part.shape[0] // 4, part.shape[1] // 4
                seen = np.array([[part[h, v], part[h, 3 * v]], [part[3 * h, v], part[3 * h, 3 * v]]])
                self.assertIn(True, [np.array_equal(np.rot90(seen, k) * light > (seen * light).mean(), corners > corners.mean()) for k in (1, 3)], (name, mirror))
                self.assertEqual(np.argmax(np.rot90(seen, 1).ravel() * light), np.argmax(corners.ravel()), (name, mirror))

    def test_the_shape_of_the_pass_is_the_films(self):
        s = self.opened(self.preview)
        self.assertAlmostEqual(s.info()["strip"]["ratio"], (5184 / 3600) / (s.pass_lines() / s.dpi), places=4)

    def test_a_strip_kept_before_the_shift_is_made_again(self):
        first = self.opened(self.preview)
        (first.cache / f"strip-{first.ktag()}.jpg").write_bytes(first.strip_path().read_bytes())
        first.strip_path().unlink()
        again = self.opened(self.preview)
        self.assertEqual(again.strip_jpg, first.strip_jpg)
        self.assertTrue(again.strip_path().is_file())

    def test_the_table_is_made_again_for_other_numbers(self):
        s = self.opened(self.preview)
        s.table_jpg(), s.table_jpg(raw=True)
        first = sorted(p.name for p in s.cache.glob("table3-*.jpg"))
        self.assertEqual(len(first), 2)
        s.numbers = dict(s.numbers, low=[v / 3 for v in s.numbers["low"]])  # numbers of another kind
        s.table_jpg()
        again = sorted(p.name for p in s.cache.glob("table3-*.jpg"))
        self.assertEqual(len(again), 2)
        self.assertNotEqual(first, again)
        self.assertIn("table3-raw-p.jpg", again)


class OfTheOpenScan(unittest.TestCase):
    """What the page asks of the open scan: the light map of a frame, the cut of one frame alone, the folder shown on its
    newest file, and the working copies put away only while nothing works in the folder."""

    setUp, tearDown, ask = HttpTest.setUp, HttpTest.tearDown, HttpTest.ask

    def film(self):
        self.folder = Path(self.tmp.name) / "film"
        self.folder.mkdir()
        textured_pass(self.folder / "pass.raw")

    def opened(self):
        self.film()
        server.Handler.scan = openscan.Scan(self.folder.resolve(), False)
        server.Handler.scan.load()
        self.assertIsNone(server.Handler.scan.error)
        return server.Handler.scan

    def j(self, method, path, body=None):
        status, answer = self.ask(method, path, None if body is None else json.dumps(body))
        return status, json.loads(answer)

    def ready(self):
        for _ in range(600):
            scan = server.Handler.scan
            if scan.ready or scan.error:
                self.assertIsNone(scan.error)
                return scan
            time.sleep(0.05)
        self.fail("the scan was not opened again")

    def test_the_light_map_of_a_frame_and_a_point_printed_with_it(self):
        scan = self.opened()
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        self.addCleanup(c.close)
        c.request("GET", "/api/frame/1/lights", headers={"Host": f"127.0.0.1:{self.port}"})
        r = c.getresponse()
        body, guide = r.read(), scan.light_map(1).map
        self.assertEqual((r.status, int(r.getheader("X-Height")), int(r.getheader("X-Width"))), (200, *guide.shape[:2]))
        sent = np.frombuffer(body, "<u2").reshape(*guide.shape) / 65535  # two numbers a pixel
        self.assertLess(np.abs(sent - np.clip(guide, 0, 1)).max(), 1e-4)
        d, settings = scan.level(1, 0), {"highlights": -80.0, "shadows": 60.0}
        whole = chain.to_bytes(scan.render(1, d, settings))
        for x, y in ((3, 2), (d.shape[1] // 2, d.shape[0] // 2), (d.shape[1] - 2, d.shape[0] - 3)):  # as the whole frame is printed there
            status, said = self.j("GET", f"/api/frame/1/pixel?x={x + 0.5}&y={y + 0.5}&settings={quote(json.dumps(settings))}")
            self.assertEqual(status, 200, said)
            self.assertLessEqual(np.abs(np.array(said["rgb"], int) - whole[y, x].astype(int)).max(), 1, (x, y))
        plain = self.j("GET", f"/api/frame/1/pixel?x={d.shape[1] // 2 + 0.5}&y={d.shape[0] // 2 + 0.5}")[1]["rgb"]
        self.assertEqual(plain, chain.to_bytes(scan.render(1, d))[d.shape[0] // 2, d.shape[1] // 2].tolist())  # and without them as before

    def test_one_frame_alone_is_cropped_and_made_whole_again(self):
        found = [list(w) for w in self.opened().windows]
        self.assertEqual(self.j("GET", "/api/cut")[1]["how"], ["whole"] * len(found))
        status, said = self.j("POST", "/api/cut/auto", {"trim": 5, "frame": 2})
        self.assertEqual((status, said["frame"], len(said["windows"])), (200, 2, len(found)), said)
        self.assertEqual([w for i, w in enumerate(said["windows"]) if i != 1], [w for i, w in enumerate(found) if i != 1])  # the others stay
        (a, b, c, e), (x0, x1, y0, y1) = said["windows"][1], found[1]
        self.assertTrue(x0 < a < b < x1 and y0 < c < e < y1, said["windows"][1])
        self.ready()
        cut = self.j("GET", "/api/cut")[1]
        self.assertEqual((cut["how"], cut["custom"]), (["whole", "auto", *["whole"] * (len(found) - 2)], False))  # nobody set one by hand
        status, said = self.j("POST", "/api/cut/reset", {"frame": 2})
        self.assertEqual((status, said["windows"]), (200, found), said)
        self.assertEqual(self.ready().cut_info()["how"], ["whole"] * len(found))
        for path in ("auto", "reset"):
            status, said = self.j("POST", f"/api/cut/{path}", {"frame": len(found) + 1})
            self.assertEqual((status, said["error"]), (400, "no such frame"))
        self.assertEqual(self.j("POST", "/api/cut/reset", {})[0], 200)  # and all of them, as before
        self.ready()
        self.assertFalse((self.folder / "cut.json").exists())

    def test_show_opens_a_folder_on_its_newest_file(self):
        out = Path(self.tmp.name) / "out"
        out.mkdir()
        with mock.patch.object(server.desktop, "show_file") as file, mock.patch.object(server.desktop, "show_folder") as folder:
            self.assertEqual(self.j("POST", "/api/reveal", {"path": str(out), "inside": True})[0], 200)  # nothing in it: the folder itself
            folder.assert_called_once_with(out)
            for at, name in enumerate(("frame-2.jpg", "frame-1.jpg", ".DS_Store")):
                (out / name).write_bytes(b"x")
                os.utime(out / name, (1000 + at, 1000 + at))
            self.assertEqual(self.j("POST", "/api/reveal", {"path": str(out), "inside": True})[0], 200)
            file.assert_called_once_with(out / "frame-1.jpg")
            self.assertEqual(self.j("POST", "/api/reveal", {"path": str(out)})[0], 200)  # not asked for: as before
            self.assertEqual((file.call_count, folder.call_count), (1, 2))

    def test_the_working_copies_are_put_away_only_while_nothing_works_in_the_folder(self):
        d = (Path(self.tmp.name) / "film").resolve()
        busy = SimpleNamespace(snapshot=lambda: {"busy": "scan"})
        idle = SimpleNamespace(snapshot=lambda: {"busy": None})
        with mock.patch.object(scanfolder, "tidy", return_value=["app-cache is OptiScan data/app-cache"]) as tidy, \
                mock.patch.object(support, "note") as note, mock.patch.object(server.Handler, "station", idle, create=True):
            with mock.patch.object(server.Handler, "scan", SimpleNamespace(dir=d)):  # the scan on the screen
                server.Handler.tidied(d)
            with mock.patch.object(server.Handler, "station", busy):  # a pass may be written into it
                server.Handler.tidied(d)
            with mock.patch.object(server.exports, "exporting", lambda folder=None: folder == d):
                server.Handler.tidied(d)
            with mock.patch.object(server.dust, "repairing", lambda folder=None: folder == d):
                server.Handler.tidied(d)
            tidy.assert_not_called()
            with mock.patch.object(server.Handler, "scan", SimpleNamespace(dir=d.parent / "another")):
                server.Handler.tidied(d)
            tidy.assert_called_once_with(d)
            note.assert_called_once_with("film: app-cache is OptiScan data/app-cache")
