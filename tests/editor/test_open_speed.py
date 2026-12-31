"""A scan opened frame by frame (app/scans/openscan.py: Scan._build, Densities, film_head, Scan.info before "ready", the cache
written through a file of its own, the automatic turn after "ready"): the frames come one after another and are the
same pictures and numbers as when all were made before anything was shown."""

import http.client
import io
import json
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np

from app import server
from app.scanning import joins, scanner
from app.scans import openscan, orient
from optiscan.film import frames
from optiscan.picture import chain, develop, negative

ROOT = Path(__file__).resolve().parents[2]
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
W = frames.WIDTH
LINES = 731  # no whole pass has so many lines: read as 3600 dpi, where the numbers are measured on the previews
WINDOWS = [[40, 250, 1000, 2200], [260, 470, 1000, 2200], [480, 690, 1000, 2200]]
_pass = None


def small_pass() -> bytes:
    """A few lines of a 3600 dpi pass: the holder dark, and in three windows a negative with slow waves of density, each
    frame denser than the one before."""
    global _pass
    if _pass is None:
        rng = np.random.default_rng(5)
        data = np.full((LINES, W, 3), 600, "<u2")
        data += rng.integers(0, 40, data.shape, dtype="<u2")
        for i, (x0, x1, y0, y1) in enumerate(WINDOWS):
            lines, pixels = np.arange(x1 - x0 + 30)[:, None], np.arange(y1 - y0)[None, :]
            level = (9000 + 3000 * i) + 14000 * (0.5 + 0.5 * np.sin(lines / 40 + pixels / 300))
            data[x0 : x1 + 30, y0:y1] = (level[..., None] * np.array([1.0, 0.8, 0.6]) * rng.uniform(0.97, 1.03, level.shape + (3,))).astype("<u2")
        _pass = data.tobytes()
    return _pass


def pictures(count=3, seed=3):
    """Pictures as the previews of a scan are: float32, film all over."""
    rng = np.random.default_rng(seed)
    return [(rng.uniform(6000 + 2000 * i, 50000, (120, 180, 3)) * np.array([1.0, 0.8, 0.6])).astype(np.float32) for i in range(count)]


class Head(unittest.TestCase):
    """film_head and one frame at a time give the numbers develop.measure gives of all at once, to the last digit."""

    def one_by_one(self, pics, strip, positive):
        head = openscan.film_head(pics, strip, positive)
        return {**head, "frames": [develop.measure([p], head, positive, auto=True)["frames"][0] for p in pics]}

    def test_a_negative_measured_on_its_own_pictures(self):
        pics = pictures()
        whole = develop.measure(pics, None, False, auto=True)
        self.assertEqual(json.dumps(self.one_by_one(pics, None, False)), json.dumps(whole))  # the order of the keys too: the meta is this text
        self.assertEqual(openscan.film_head(pics, None, False)["frames"], [])

    def test_a_strip_that_ends_inside_a_window(self):
        pics = pictures(3)
        light = np.full_like(pics[0], 65535)
        pics[2] = pics[2].copy()
        pics[2][:, pics[2].shape[1] // 2 :] = 65535
        pics += [light, light]
        whole = develop.measure(pics, None, False, auto=True)
        self.assertLess(max(whole["high"]), 0.9 * 65535)
        self.assertEqual(json.dumps(self.one_by_one(pics, None, False)), json.dumps(whole))

    def test_a_negative_with_the_numbers_of_its_film(self):
        film = develop.measure(pictures(4, seed=8), None, False, auto=True)
        strip = {k: film[k] for k in ("auto", "low", "high", "balance", "exposure")}
        pics = pictures(2)
        self.assertEqual(json.dumps(self.one_by_one(pics, strip, False)), json.dumps(develop.measure(pics, strip, False, auto=True)))

    def test_a_positive(self):
        film = develop.measure(pictures(4, seed=8), None, True, auto=True)
        strip = {k: film[k] for k in ("low", "high", "balance", "exposure")}
        pics = pictures(2)
        self.assertEqual(json.dumps(self.one_by_one(pics, strip, True)), json.dumps(develop.measure(pics, strip, True, auto=True)))
        self.assertIsNone(openscan.film_head(pics, None, True))  # measured on its own pictures: all at once

    def test_on_threads_the_same(self):
        from concurrent.futures import ThreadPoolExecutor
        pics = pictures()
        with ThreadPoolExecutor(3) as pool:
            self.assertEqual(json.dumps(openscan.film_head(pics, None, False, pool.map)), json.dumps(openscan.film_head(pics, None, False)))


class BaseOfAFilmPushedByHand(unittest.TestCase):
    def test_the_light_past_the_end_of_the_film_is_no_base(self):
        """A frame of an 8200i the film ends in, scanned at exposure 1, 2 and 8 and brought to the scale of 1: the clipped light
        reads 65535, 32768 and 8192 there. Taken for the base it was kept in scan.json and changed every frame of the film."""
        rng = np.random.default_rng(9)
        film = (rng.uniform(0.1, 1.0, (300, 200, 1)) * [30000.0, 14000.0, 8000.0] * rng.normal(1, 0.003, (300, 200, 3))).astype(np.float32)
        kept = joins.film_base(None, {1: film})
        for level in (65535, 32768, 8192):
            light, half = np.full_like(film, level), film.copy()
            half[150:] = level  # turned: the light lies across
            with self.subTest(level=level):
                self.assertIsNone(joins.film_base(None, {2: light}))
                self.assertEqual(joins.film_base(kept, {2: light}), kept)
                got = joins.film_base(kept, {2: half})
                self.assertEqual((got["low"], got["high"], got["frames"]), (kept["low"], kept["high"], [1, 2]))
                np.testing.assert_allclose(joins.film_base(None, {2: half})["high"], kept["high"], rtol=0.01)


class Lazy(unittest.TestCase):
    def test_a_density_is_made_once_when_first_asked_for(self):
        calls = []

        def slow(n, preview):
            calls.append(n)
            time.sleep(0.1)
            return preview * 2

        d = openscan.Densities(slow)
        d.offer(2, np.ones((4, 5, 3), np.float32))
        d.offer(1, np.ones((6, 7, 3), np.float32))
        self.assertEqual((sorted(d), len(d), 1 in d, 3 in d, d.shape(1)), ([1, 2], 2, True, False, (6, 7, 3)))
        self.assertEqual(calls, [])  # nothing developed by being listed
        got = []
        threads = [threading.Thread(target=lambda: got.append(d[1])) for _ in range(4)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(calls, [1])
        self.assertTrue(all(g is got[0] for g in got))
        self.assertTrue(np.array_equal(d[1], np.full((6, 7, 3), 2, np.float32)))
        with self.assertRaises(KeyError):
            d[3]

    def test_densities_nobody_asks_for_go_and_are_made_again(self):
        read = []

        def again(n):
            read.append(n)
            return np.full((2, 2, 3), n, np.float32)

        d = openscan.Densities(lambda n, preview: preview * 2, again)
        for n in (1, 2, 3):
            d.offer(n, np.full((2, 2, 3), n, np.float32))
        d[4] = np.zeros((1, 1, 3))  # not from a preview
        with mock.patch.object(openscan.time, "monotonic") as now:
            for n, at in ((1, 100.0), (2, 150.0), (3, 199.0), (4, 100.0)):
                now.return_value = at
                d[n]
            now.return_value = 210.0
            self.assertFalse(d.let_go(120.0))
            now.return_value = 221.0
            self.assertTrue(d.let_go(120.0))  # frame 2 rests more than half as long and goes with frame 1
            self.assertEqual([d.held(n) for n in (1, 2, 3, 4)], [False, False, True, True])
            self.assertFalse(d.let_go(0.0, but=3))
            self.assertTrue(np.array_equal(d[2], np.full((2, 2, 3), 4, np.float32)))
        self.assertEqual((read, sorted(d), d.shape(1)), ([2], [1, 2, 3, 4], (2, 2, 3)))

    def test_a_cache_file_is_whole_or_not_there(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview-1-p.npy"
            openscan.keep_file(path, lambda fh: np.save(fh, np.arange(6)))
            self.assertTrue(np.array_equal(np.load(path), np.arange(6)))

            def broken(fh):
                fh.write(b"half")
                raise OSError("disk full")

            with self.assertRaises(OSError):
                openscan.keep_file(path, broken)
            self.assertTrue(np.array_equal(np.load(path), np.arange(6)))  # the file of before, not half of the new one
            self.assertEqual([p.name for p in Path(tmp).iterdir()], ["preview-1-p.npy"])

    def test_threads_by_the_size_of_a_frame(self):
        self.assertEqual(openscan.workers(1.0), min(4, openscan.os.cpu_count() or 2))
        self.assertEqual(openscan.workers(openscan.OPEN_MEMORY), 1)
        self.assertEqual(openscan.workers(10 * openscan.OPEN_MEMORY), 1)


class Opened(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scans = Path(self.tmp.name) / "scans"
        self.folder = self.scans / "film"
        self.folder.mkdir(parents=True)
        (self.folder / "pass.raw").write_bytes(small_pass())
        (self.folder / joins.CUT_FILE).write_text(json.dumps({"windows": WINDOWS}))
        p = mock.patch.object(scanner, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)

    def as_before(self, mirror=False):
        """(previews, numbers, densities) made the way a scan was opened before: one frame after another, the numbers of all at once."""
        data = np.frombuffer(small_pass(), dtype="<u2").reshape(-1, W, 3)
        gains = openscan.stripes.gains(data, 3600)
        previews = [negative.binned(negative.window(data, *w, 3600, mirror, gains), 3) for w in WINDOWS]
        numbers = openscan.strip_numbers(data, WINDOWS, 3600, mirror, gains, previews)
        return previews, numbers, [develop.density(p, numbers, n) for n, p in enumerate(previews, 1)]

    def opened(self):
        scan = openscan.Scan(self.folder, False)
        with mock.patch("sys.stderr", new_callable=io.StringIO):
            scan.load()
        self.assertIsNone(scan.error)
        return scan

    def test_after_an_export_only_the_frame_on_the_screen_stays_in_memory(self):
        scan = self.opened()
        levels = {(n, k): scan.level(n, k).copy() for n in (1, 3, 2) for k in (0, 1, 2, 3)}
        whole, thumb = scan.detail_fit(1, scan.settings(1), 200), scan.thumb(1, 14)
        scan.level(2, 0)
        before = sorted((p.name, p.stat().st_size) for p in scan.cache.iterdir())
        files = scan.export([1, 3], "jpeg")
        self.assertEqual(len(files), 2)
        self.assertEqual([scan.density.held(n) for n in (1, 2, 3)], [False, True, False])
        self.assertEqual(({n for n, k in scan.levels if k < openscan.SMALL}, scan.fit_cache, scan.crops), ({2}, {}, {}))
        scan.thumbs.clear()
        self.assertEqual(scan.thumb(1, 14), thumb)
        np.testing.assert_array_equal(scan.level(1, 3), levels[1, 3])
        self.assertFalse(scan.density.held(1))  # what the page shows first and the thumbnail are made of the small ones that stay
        self.assertEqual(sorted((p.name, p.stat().st_size) for p in scan.cache.iterdir()), before)  # nothing on the disk goes
        (scan.cache / f"preview-3-{scan.tag()}.npy").unlink()  # and without its file a frame is made from the pass
        for key, want in levels.items():
            np.testing.assert_array_equal(scan.level(*key), want)
        self.assertEqual(scan.detail_fit(1, scan.settings(1), 200), whole)

    def test_what_nobody_asks_for_goes_after_a_while(self):
        scan = self.opened()
        with mock.patch.object(openscan.time, "monotonic", return_value=1000.0) as now:
            for n in (1, 2, 3):
                scan.level(n, 1)
            scan.detail_crop(3, scan.settings(3), 0.5, 0.5, 60, 40)
            now.return_value += openscan.RESTS - 1
            self.assertFalse(scan.let_go(openscan.RESTS, openscan.RESTS))
            now.return_value += 1
            self.assertTrue(scan.let_go(openscan.RESTS, openscan.RESTS))
            self.assertEqual(([n for n in (1, 2, 3) if scan.density.held(n)], len(scan.crops)), ([3], 0))
            self.assertFalse(scan.let_go(openscan.RESTS, openscan.RESTS))

    def test_highlights_are_the_same_on_the_page_and_in_the_file(self):
        for mirror in (False, True):
            with self.subTest(mirror=mirror):
                self.lit_alike(mirror)

    def lit_alike(self, mirror: bool):
        scan = openscan.Scan(self.folder, mirror)
        scan.load()
        self.assertIsNone(scan.error)
        scan.put_settings(1, {"highlights": -80})
        s, d = scan.look(scan.settings(1), 1), scan.density[1]
        self.assertIs(s.light, scan.light_map(1))  # one map for the page, the small pictures and the export
        self.assertEqual(s.light.mirror, mirror)
        self.assertIsNone(scan.look(scan.settings(2), 2).light)  # a frame without them has none measured
        words = scan.with_pass(lambda samples, data: develop.developed(data, scan.windows[0], scan.dpi, mirror, scan.gains, scan.numbers, 1, s))
        k = words.shape[0] // d.shape[0]
        h, w = (min(words.shape[i] // k, d.shape[i]) for i in (0, 1))
        file, page = words[: h * k, : w * k].reshape(h, k, w, k, 3).mean((1, 3)) / 65535, scan.render(1, d)
        self.assertLess(np.abs(file - page[:h, :w]).mean(), 0.004)
        self.assertGreater(np.abs(page - scan.render(1, d, {})).max(), 0.02)  # it does something here
        self.assertNotEqual(scan.detail_fit(1, scan.settings(1), 64), scan.detail_fit(1, {}, 64))  # and in the frame of Fit

    def test_a_frame_without_highlights_and_shadows_keeps_its_key(self):
        """The repairs of dust kept with a scan go by frame_key: those made before there were Highlights and Shadows stay."""
        scan = self.opened()
        s = scan.look(scan.settings(1), 1)
        before = {k: v for k, v in s.items() if k not in ("highlights", "shadows")}  # as a version without them had the settings
        self.assertEqual(scan.frame_key(1, s), scan.frame_key(1, before))
        for name in ("highlights", "shadows"):
            self.assertNotEqual(scan.frame_key(1, scan.look(chain.clean({name: 30}), 1)), scan.frame_key(1, s), name)
        self.assertNotEqual(scan.frame_key(1, scan.look(chain.clean({"highlights": 30}), 1)), scan.frame_key(1, scan.look(chain.clean({"shadows": 30}), 1)))

    def test_a_cache_that_cannot_be_read_is_made_again(self):
        """Files an earlier version wrote in place, or a disk that lost them: a scan opened with any of them broken is
        the scan opened without a cache."""
        first = self.opened()
        numbers, windows = json.dumps(first.numbers), first.windows
        files = {name: (first.cache / name).read_bytes() for name in (f"meta-{first.ktag()}.json", f"preview-2-{first.tag()}.npy", "gains.npy",
                                                                     first.strip_path().name)}
        for name, whole in files.items():
            for what, data in (("empty", b""), ("cut short", whole[: len(whole) // 2]), ("something else", b"[1, 2, 3]")):
                with self.subTest(name, what=what):
                    (first.cache / name).write_bytes(data)
                    scan = self.opened()
                    self.assertTrue(scan.ready)
                    self.assertEqual((json.dumps(scan.numbers), scan.windows), (numbers, windows))
                    self.assertEqual((first.cache / name).read_bytes(), whole)  # made again, the same
        meta = first.cache / f"meta-{first.ktag()}.json"
        kept = json.loads(meta.read_text())
        for what, change in (("a frame without numbers", {"numbers": {**kept["numbers"], "frames": kept["numbers"]["frames"][:2]}}),
                             ("numbers of nothing", {"numbers": None}), ("no dpi", {"dpi": None})):
            with self.subTest(what):
                doc = {**kept, **change}
                meta.write_text(json.dumps({k: v for k, v in doc.items() if v is not None or k == "numbers"}))
                self.assertEqual(json.dumps(self.opened().numbers), numbers)

    def test_edits_that_cannot_be_read_are_put_aside(self):
        for text in ("", '{"frames": {"1": ', "[]"):
            with self.subTest(text):
                (self.folder / "edit.json").write_text(text)
                scan = self.opened()
                self.assertEqual(scan.edits, {})
                aside = list(self.folder.glob("edit-unreadable-*.json"))
                self.assertEqual([p.read_text() for p in aside], [text])
                aside[0].unlink()
                self.assertFalse((self.folder / "edit.json").exists())

    def test_a_scan_that_cannot_be_opened_says_so_instead_of_not_yet(self):
        class Ask(server.Handler):
            def __init__(self):  # no socket: the answers are taken
                self.said = None

            def json(self, obj, code=200):
                self.said = code, obj

        def answer(method, *path):
            ask = Ask()
            (ask.cut_route(method, list(path[1:])) if path[0] == "cut" else ask.not_ready(server.Handler.scan))
            return ask.said

        scan = openscan.Scan(self.folder, False)
        with mock.patch.object(server.Handler, "scan", scan):
            self.assertEqual(answer("GET", "strip")[0], 503)  # not begun: asked again
            with mock.patch.object(openscan.Scan, "_load", side_effect=MemoryError("no room")), mock.patch("traceback.print_exc"):
                scan.load()
            self.assertEqual(answer("GET", "strip"), (500, {"error": "MemoryError: no room"}))
            self.assertEqual(answer("DELETE", "cut"), (500, {"error": "MemoryError: no room"}))
            self.assertEqual(scan.info()["error"], "MemoryError: no room")
            scan.dropped = True  # given up for a newer cut, which takes its place in a moment
            self.assertEqual(answer("GET", "strip")[0], 503)
            self.assertIsNone(scan.info()["error"])

    def test_the_scan_is_the_same_as_made_all_at_once(self):
        previews, numbers, densities = self.as_before()
        scan = openscan.Scan(self.folder, False)
        scan.load()
        self.assertIsNone(scan.error)
        self.assertTrue(scan.ready)
        self.assertEqual(scan.dpi, 3600)
        self.assertEqual(json.dumps(scan.numbers), json.dumps(numbers))
        self.assertEqual(sorted(scan.density), [1, 2, 3])
        for n in (1, 2, 3):
            self.assertTrue(np.array_equal(scan.density[n], densities[n - 1]), n)
            self.assertTrue(np.array_equal(np.load(scan.cache / f"preview-{n}-{scan.tag()}.npy"), previews[n - 1]), n)
            self.assertTrue(np.array_equal(scan.level(n, 0), densities[n - 1]), n)
            self.assertTrue(np.array_equal(scan.level(n, 2), develop.smaller(densities[n - 1], 4, numbers["exposure"])), n)
        self.assertEqual(json.loads((scan.cache / f"meta-{scan.ktag()}.json").read_text())["numbers"], numbers)
        self.assertEqual([p.name for p in scan.cache.iterdir() if p.name.endswith(".tmp")], [])
        info = scan.info()
        self.assertEqual(([f["number"] for f in info["frames"]], info["count"], info["turning"], info["turned"]), ([1, 2, 3], 3, False, []))
        self.assertEqual([(f["width"], f["height"]) for f in info["frames"]], [(d.shape[1], d.shape[0]) for d in densities])
        # opened again from the cache: the same pictures, each developed only when it is asked for
        with mock.patch.object(develop, "density", wraps=develop.density) as made:
            again = openscan.Scan(self.folder, False)
            again.load()
            self.assertTrue(again.ready)
            self.assertEqual(made.call_count, 0)
            self.assertEqual(json.dumps(again.info()["frames"]), json.dumps(info["frames"]))
            self.assertTrue(np.array_equal(again.density[2], densities[1]))
            again.density[2]
            self.assertEqual(made.call_count, 1)
        self.assertEqual(again.strip_jpg, scan.strip_jpg)
        self.assertEqual(again.thumb(1), scan.thumb(1))

    def test_the_first_frame_is_shown_while_the_second_is_measured(self):
        previews, numbers, densities = self.as_before()
        go, real = threading.Event(), develop.measure

        def measure(pics, strip=None, positive=False, stock=None, auto=False):
            pics = list(pics)
            if len(pics) == 1 and pics[0].shape == previews[1].shape and np.array_equal(pics[0], previews[1]):
                go.wait(20)  # frame 2 is held up
            return real(pics, strip, positive, stock, auto)

        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]

        def ask(path):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
            try:
                c.request("GET", path, headers={"Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                return r.status, r.read()
            finally:
                c.close()

        scan = openscan.Scan(self.folder, False)
        with mock.patch.object(develop, "measure", measure), mock.patch.object(server.Handler, "scan", scan):
            worker = threading.Thread(target=scan.load)
            worker.start()
            try:
                until = time.time() + 20
                while time.time() < until and not (1 in scan.density and 3 in scan.density):
                    time.sleep(0.01)
                info = scan.info()
                self.assertFalse(info["ready"])
                self.assertEqual(([f["number"] for f in info["frames"]], info["count"]), ([1], 3))  # frame 3 is made, but the page counts on a row from the first
                self.assertEqual((info["frames"][0]["black"], info["frames"][0]["white"], info["frames"][0]["pivot"]),
                                 tuple(numbers["frames"][0][k] for k in ("black", "white", "pivot")))  # the numbers it keeps
                self.assertEqual(info["strip"]["exposure"], numbers["exposure"])
                self.assertIsNotNone(info["frames"][0]["fill"])
                self.assertTrue(np.array_equal(scan.density[1], densities[0]))
                self.assertNotIn(2, scan.density)
                status, body = ask("/api/frame/1/density?level=0")
                self.assertEqual((status, body), (200, np.round(densities[0] * 65535).astype("<u2").tobytes()))
                self.assertEqual(ask("/api/frame/1/thumb.jpg")[0], 200)
                self.assertEqual(ask("/api/frame/1/settings")[0], 200)
                self.assertEqual(ask("/api/frame/2/density?level=0")[0], 503)
                self.assertEqual(ask("/api/frame/2/settings")[0], 503)
                self.assertEqual(ask("/api/strip.jpg")[0], 503)
                self.assertEqual(ask("/api/cut")[0], 503)
                self.assertFalse(json.loads(ask("/api/scan")[1])["ready"])
                early = scan.thumb(1)
            finally:
                go.set()
                worker.join(30)
            self.assertIsNone(scan.error)
            self.assertTrue(scan.ready)
            self.assertEqual(json.dumps(scan.numbers), json.dumps(numbers))
            self.assertEqual([f["number"] for f in scan.info()["frames"]], [1, 2, 3])
            self.assertEqual(scan.thumb(1), early)  # what was shown early is what stays
            self.assertEqual(ask("/api/strip.jpg")[0], 200)

    def test_a_scan_below_3600_is_measured_all_at_once(self):
        with mock.patch.object(server.frames, "dpi_of", return_value=1800):
            scan = openscan.Scan(self.folder, False)
            with mock.patch.object(openscan, "film_head", side_effect=AssertionError("asked for")):
                scan.load()
        self.assertIsNone(scan.error)
        self.assertEqual([f["number"] for f in scan.info()["frames"]], [1, 2, 3])

    # ---- the automatic turn after the scan is shown ----
    def turning(self, turn=90):
        return (mock.patch.object(openscan, "AUTO_TURN", True), mock.patch.object(openscan, "auto_turn_chosen", return_value=True),
                mock.patch.object(orient, "available", return_value=True), mock.patch.object(orient, "turn", return_value=(turn, 0.99)))

    def test_in_the_background_the_scan_is_ready_before_its_frames_are_turned(self):
        looking, go = threading.Event(), threading.Event()

        def turn(picture):
            looking.set()
            go.wait(20)
            return 90, 0.99

        a, b, c, _ = self.turning()
        with a, b, c, mock.patch.object(orient, "turn", turn), mock.patch.object(openscan, "BACKGROUND", True), mock.patch.object(openscan.Scan, "table_jpg", return_value=b""):
            scan = openscan.Scan(self.folder, False)
            scan.load()
            try:
                self.assertTrue(scan.ready)
                self.assertTrue(looking.wait(20))
                info = scan.info()
                self.assertEqual((info["ready"], info["turning"], info["turned"]), (True, True, []))
                self.assertEqual(scan.settings(1)["rotation"], 0)
                scan.put_frame_settings(2, {**scan.settings(2), "brightness": 3.0}, 0)  # the person edits frame 2 meanwhile
            finally:
                go.set()
            until = time.time() + 20
            while time.time() < until and scan.info()["turning"]:
                time.sleep(0.01)
            until = time.time() + 20
            while time.time() < until and any(t.name.startswith("optiscan-bg") for t in threading.enumerate()):
                time.sleep(0.01)
        info = scan.info()
        self.assertEqual((info["turning"], info["turned"]), (False, [1, 3]))
        self.assertEqual([scan.settings(n)["rotation"] for n in (1, 2, 3)], [90, 0, 90])  # frame 2 was touched: left as it lies
        self.assertEqual(scan.settings(2)["brightness"], 3.0)
        self.assertEqual(scan.turned_by(), {"1": "auto", "3": "auto"})
        self.assertTrue((scan.cache / f"meta-{scan.ktag()}.json").exists())  # the cache was written after the scan was ready
        self.assertEqual([p.name for p in scan.cache.iterdir() if p.name.endswith(".tmp")], [])

    def test_a_frame_edited_before_the_scan_was_ready_is_not_turned(self):
        scan = openscan.Scan(self.folder, False)
        self.assertEqual(scan.touched, set())  # from the start: a frame is shown, and can be edited, before `ready`
        scan.windows, scan.dpi = [tuple(w) for w in WINDOWS], 3600
        scan.put_frame_settings(2, {"brightness": 2.0}, 0)
        self.assertEqual(scan.touched, {2})
        a, b, c, d = self.turning(90)
        with a, b, c, d:
            scan.load()
        self.assertEqual([scan.settings(n)["rotation"] for n in (1, 2, 3)], [90, 0, 90])
        self.assertIsNone(scan.touched)  # the turn has ended: nothing more to leave alone

    def test_a_save_that_has_not_heard_of_the_turn_keeps_it(self):
        scan = openscan.Scan(self.folder, False)
        scan.load()
        a, b, c, d = self.turning(270)
        with a, b, c, d:
            self.assertEqual(scan.turn_new(), [1, 2, 3])
        # the page read frame 1 before the turn (turn 0) and saves another change: the turn stays, and nobody turned by hand
        out = scan.put_frame_settings(1, {**scan.settings(1), "rotation": 0, "brightness": 4.0}, 0)
        self.assertEqual((out["rotation"], out["brightness"]), (270, 4.0))
        self.assertEqual(scan.turned_by()["1"], "auto")
        # it has heard (the answer said 270) and the person turns the frame back: a turn by hand
        out = scan.put_frame_settings(1, {**scan.settings(1), "rotation": 0}, 270)
        self.assertEqual(out["rotation"], 0)
        self.assertEqual(scan.turned_by()["1"], "hand")
        # a save that does not say what it had is taken as it is, as before
        self.assertEqual(scan.put_frame_settings(2, {**scan.settings(2), "rotation": 0})["rotation"], 0)
        self.assertEqual(scan.turned_by()["2"], "hand")
        # the turn the page sends is not the one it had: the person turned the frame, whatever happened here
        self.assertEqual(scan.put_frame_settings(3, {**scan.settings(3), "rotation": 180}, 0)["rotation"], 180)
        self.assertEqual(scan.turned_by()["3"], "hand")

    def test_without_background_work_the_frames_are_turned_before_ready(self):
        a, b, c, d = self.turning(180)
        with a, b, c, d:
            scan = openscan.Scan(self.folder, False)
            scan.load()
        self.assertEqual([scan.settings(n)["rotation"] for n in (1, 2, 3)], [180, 180, 180])
        self.assertEqual((scan.info()["turning"], scan.info()["turned"]), (False, [1, 2, 3]))

    def test_a_file_left_half_written_long_ago_is_taken_away(self):
        import os
        cache = self.folder / "OptiScan data" / "app-cache"
        cache.mkdir(parents=True)
        old, new = cache / "preview-1-p.npy.1-2.tmp", cache / "preview-2-p.npy.3-4.tmp"
        old.write_bytes(b"half")
        new.write_bytes(b"half")  # another opening may be writing it now
        os.utime(old, (time.time() - 3600, time.time() - 3600))
        scan = openscan.Scan(self.folder, False)
        scan.load()
        self.assertIsNone(scan.error)
        self.assertEqual((old.exists(), new.exists()), (False, True))

    def test_the_turn_by_the_button_and_a_scan_handed_on_wait_for_the_turn_at_work(self):
        self.assertIn("self.settled()", (ROOT / "app" / "scans" / "openscan.py").read_text(encoding="utf-8").split("def turn_upright(")[1].split("if undo:")[0])
        handed = (ROOT / "app" / "server.py").read_text(encoding="utf-8").split("def handed_scan(")[1].split("def raw_crop(")[0]
        self.assertIn("shown.settled()", handed)
        self.assertIn("scan.settled()", handed)
        page = (ROOT / "app" / "static" / "edit/main.js").read_text(encoding="utf-8")
        self.assertIn("scan.turning || (early && scan.turned?.length)", page)  # a turn that ended before the page saw "ready"

    def test_an_export_waits_for_the_turn_at_work(self):
        scan = openscan.Scan(self.folder, False)
        scan.load()
        scan.settled(5)  # nothing at work: at once
        scan.turning = True
        threading.Timer(0.2, lambda: setattr(scan, "turning", False)).start()
        began = time.time()
        scan.settled(5)
        self.assertFalse(scan.turning)
        self.assertLess(time.time() - began, 3)
        self.assertIn("scan.settled()", (ROOT / "app" / "server.py").read_text(encoding="utf-8").split("def export(self, scan")[1][:200])


class Page(unittest.TestCase):
    """What the page's part of it rests on, read from the sources."""

    def test_the_page_asks_often_while_a_scan_opens_and_shows_small_levels_first(self):
        main = (ROOT / "app" / "static" / "edit/main.js").read_text(encoding="utf-8")
        self.assertIn("setTimeout(r, 150)", main)
        self.assertNotIn("setTimeout(r, 700)", main)
        self.assertIn("...[2, 3].map(level)]).then(([light, ...small])", main)
        self.assertIn("Promise.all([0, 1].map(level))", main)
        self.assertIn("&was=", main)
        self.assertLess(main.index("await entry.whole;"), main.index("for (const m of [n + 1, n - 1])"))  # the neighbours after the whole frame
        scanner_js = (ROOT / "app" / "static" / "scan/scanner.js").read_text(encoding="utf-8")
        self.assertNotIn("setTimeout(r, 400)", scanner_js)


if __name__ == "__main__":
    unittest.main()
