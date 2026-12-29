"""The cut table without the waits (app/scans/openscan.py: a scan opened again after its cut changed reads back the previews of
the windows that stayed, begins with the frame that was moved, gives up an opening nobody waits for and clears the
cache of cuts no longer in use; full-size crops with no lock held, kept, and given up when a newer one is asked for;
app/static/cut/cut.js, cutview.js, detail.js): the pictures and numbers are those of a scan made from nothing."""

import gc
import http.client
import io
import json
import os
import re
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from app import server
from app.scanning import joins, scanner
from app.scans import openscan
from optiscan.film import frames
from optiscan.picture import colour, develop, negative

ROOT = Path(__file__).resolve().parents[2]
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread
STATIC = ROOT / "app" / "static"
W = frames.WIDTH
LINES = 1261  # no whole pass has so many lines: read as 3600 dpi, where the numbers are measured on the previews
WINDOWS = [[20, 400, 1000, 1900], [420, 800, 1000, 1900], [820, 1200, 1000, 1900]]  # a frame the person cuts is 360 lines at least
MOVED = [WINDOWS[0], [426, 806, 1000, 1900], WINDOWS[2]]  # the second one six lines on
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


class Table(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(gc.collect)  # Windows removes no file that is mapped: what mocks and errors keep in a cycle goes first
        self.scans = Path(self.tmp.name) / "scans"
        self.folder = self.film("film", WINDOWS)
        p = mock.patch.object(scanner, "SCANS", self.scans)
        p.start()
        self.addCleanup(p.stop)

    def film(self, name, windows):
        folder = self.scans / name
        folder.mkdir(parents=True)
        (folder / "pass.raw").write_bytes(small_pass())
        (folder / joins.CUT_FILE).write_text(json.dumps({"windows": windows}))
        return folder

    def opened(self, folder=None, prior=None, first=()):
        scan = openscan.Scan(folder or self.folder, False, prior=prior)
        scan.first = list(first)
        scan.load()
        self.assertIsNone(scan.error)
        self.assertTrue(scan.ready)
        return scan

    def moved(self, scan, windows=MOVED):
        scan.put_cut(windows, list(range(1, len(windows) + 1)))
        scan.dropped = True
        return self.opened(prior=scan, first=[2])


class Recut(Table):
    """One box moved: only its window is read from the pass again, and everything is as a scan made from nothing has it."""

    def test_one_window_moved_is_one_window_made_and_the_same_scan(self):
        cold = self.opened(self.film("cold", MOVED))  # the moved cut opened with no cache at all
        scan = self.opened()
        with mock.patch.object(negative, "window", wraps=negative.window) as made:
            again = self.moved(scan)
        self.assertEqual([tuple(c.args[1:5]) for c in made.call_args_list], [tuple(MOVED[1])])  # the two others were read back
        self.assertIsNone(again.prior)  # the scan before is not held
        self.assertEqual(json.dumps(again.numbers), json.dumps(cold.numbers))
        self.assertEqual(again.stats, cold.stats)
        self.assertEqual(again.fills, cold.fills)
        self.assertEqual(again.fill, cold.fill)
        self.assertEqual(again.strip_jpg, cold.strip_jpg)
        self.assertEqual(again.tag(), cold.tag())
        for n in (1, 2, 3):
            self.assertTrue(np.array_equal(again.density[n], cold.density[n]), n)
            self.assertEqual(again.thumb(n), cold.thumb(n), n)
            a, b = (np.load(s.cache / f"preview-{n}-{s.tag()}.npy") for s in (again, cold))
            self.assertTrue(np.array_equal(a, b) and a.dtype == b.dtype, n)
        self.assertEqual(json.loads((again.cache / f"meta-{again.ktag()}.json").read_text()), json.loads((cold.cache / f"meta-{cold.ktag()}.json").read_text()))
        self.assertEqual(again.detail_crop(2, again.settings(2), 0.5, 0.5, 96, 64), cold.detail_crop(2, cold.settings(2), 0.5, 0.5, 96, 64))
        self.assertEqual(json.dumps(again.info()["frames"]), json.dumps(cold.info()["frames"]))
        # and opened once more, from the cache alone
        with mock.patch.object(negative, "window", wraps=negative.window) as made:
            warm = self.opened()
        self.assertEqual(made.call_count, 0)
        self.assertEqual(json.dumps(warm.numbers), json.dumps(cold.numbers))
        self.assertTrue(np.array_equal(warm.density[2], cold.density[2]))

    def test_the_moved_frame_is_measured_first(self):
        scan, order, real = self.opened(), [], develop.measure

        def measure(pics, strip=None, positive=False, stock=None, auto=False):
            pics = list(pics)
            if len(pics) == 1:
                order.append(pics[0].shape)
            return real(pics, strip, positive, stock, auto)

        scan.put_cut([WINDOWS[0], WINDOWS[1], [820, 1194, 1000, 1900]], [1, 2, 3])  # the third one shorter: known by its shape
        with mock.patch.object(develop, "measure", measure), mock.patch.object(openscan, "workers", lambda each: 1):
            again = self.opened(prior=scan, first=[3])
        shapes = [again.density.shape(n) for n in (1, 2, 3)]
        self.assertNotEqual(shapes[2], shapes[0])
        self.assertEqual(order, [shapes[2], shapes[0], shapes[1]])

    def test_every_frame_that_can_be_shown_is_listed_while_the_others_are_made(self):
        scan, go, real = self.opened(), threading.Event(), develop.measure
        first = scan.density.shape(1)

        def measure(pics, strip=None, positive=False, stock=None, auto=False):
            pics = list(pics)
            if len(pics) == 1 and measure.held is None:
                measure.held = True
            elif len(pics) == 1:
                go.wait(20)  # every frame after the first one measured is held up
            return real(pics, strip, positive, stock, auto)

        measure.held = None
        scan.put_cut(MOVED, [1, 2, 3])
        again = openscan.Scan(self.folder, False, prior=scan)
        again.first = [2]
        with mock.patch.object(develop, "measure", measure), mock.patch.object(openscan, "workers", lambda each: 1):
            worker = threading.Thread(target=again.load)
            worker.start()
            try:
                until = time.time() + 20
                while time.time() < until and 2 not in again.density:
                    time.sleep(0.01)
                info = again.info()
                self.assertFalse(info["ready"])
                self.assertEqual([f["number"] for f in info["made"]], [2])  # the moved one, before the first
                self.assertEqual(info["frames"], [])  # the row from the first, which Edit counts on, has not begun
                self.assertEqual(info["made"][0]["full"], list(develop.frame_size(MOVED[1], 3600, W))[::-1])
                self.assertEqual(len(again.thumb(2)) > 100, True)
            finally:
                go.set()
                worker.join(30)
        self.assertTrue(again.ready)
        self.assertNotIn("made", again.info())
        self.assertEqual(first, again.density.shape(1))

    def test_previews_older_than_the_pass_of_another_side_or_of_other_columns_are_not_taken(self):
        scan = self.opened()
        self.assertEqual(sorted(scan._donors(3600, LINES)), [tuple(w) for w in WINDOWS])
        self.assertEqual(scan._donors(1800, LINES), {})
        self.assertEqual(scan._donors(3600, LINES + 1), {})
        self.assertEqual(openscan.Scan(self.folder, True)._donors(3600, LINES), {})  # the other side of the film
        other = openscan.Scan(self.folder, False)
        other.ckey_columns = "-c0123abcd"  # another calibration: other bad columns drawn over
        self.assertEqual(other._donors(3600, LINES), {})
        later = time.time() + 100
        os.utime(self.folder / "pass.raw", (later, later))  # the pass written again since
        self.assertEqual(scan._donors(3600, LINES), {})

    def test_a_preview_that_cannot_be_read_back_is_made_from_the_pass(self):
        cold = self.opened(self.film("cold", MOVED))
        scan = self.opened()
        (scan.cache / f"preview-1-{scan.tag()}.npy").write_bytes(b"not a picture")
        again = self.moved(scan)
        self.assertTrue(np.array_equal(again.density[1], cold.density[1]))
        self.assertEqual(json.dumps(again.numbers), json.dumps(cold.numbers))


class Cache(Table):
    def test_the_files_of_cuts_no_longer_in_use_are_removed(self):
        scan = self.opened()
        old = scan.tag()
        (scan.cache / f"sharpness-1{scan.ckey}.json").write_text("{}")
        (scan.cache / f"noise-2{scan.ckey}.json").write_text("{}")
        stay = ["auto-crop.json", "meta-m.json", "preview-1-m.npy", "strip-m.jpg", "sharpness-1.json", "table3-m-0123abcd.jpg", "table3-raw-m.jpg",
                "table3-raw-m.top", "meta-m-hslides.json", "other-p-w01234567.bin"]  # the frames as found (of the other side here), the tables, what is not known
        for name in stay:
            (scan.cache / name).write_bytes(b"kept")
        (self.folder / "preview-1-p-w01234567.npy").write_bytes(b"not in the cache")
        scan.table_jpg(), scan.table_jpg(raw=True)
        tables = sorted(p.name for p in scan.cache.glob("table3-*"))
        again = self.moved(scan)
        names = sorted(p.name for p in again.cache.iterdir())
        self.assertEqual([n for n in names if old[1:] in n], [])  # previews, meta, strip, sharpness and noise of the cut before
        for name in stay + ["gains.npy"] + tables:
            self.assertIn(name, names)
        self.assertEqual([n for n in names if again.ckey_cut in n],
                         sorted([f"meta-{again.ktag()}.json", again.strip_path().name] + [f"preview-{n}-{again.tag()}.npy" for n in (1, 2, 3)]))
        self.assertTrue((self.folder / "preview-1-p-w01234567.npy").exists())
        self.assertEqual([n for n in names if n.endswith(".tmp")], [])
        # the cache does not grow with the changes: the same count after another one
        count = len(names)
        third = self.moved(again, [WINDOWS[0], [422, 802, 1000, 1900], WINDOWS[2]])
        self.assertEqual(len(list(third.cache.iterdir())), count)
        # back to the frames as found: no cut in use, the files of the last one go when that scan is made
        third.reset_cut()
        with mock.patch.object(openscan, "found_windows", return_value=([tuple(w) for w in WINDOWS], None)):
            found = self.opened(prior=third)
        self.assertIsNone(found.ckey_cut)
        self.assertEqual([p.name for p in found.cache.iterdir() if "-w" in p.name and p.name != "other-p-w01234567.bin"], [])

    def test_a_scan_replaced_after_it_was_made_leaves_the_files_of_the_newer_cut(self):
        scan = self.opened()
        scan.put_cut(MOVED, [1, 2, 3])
        newer = openscan.Scan(self.folder, False, prior=scan)
        late = newer.with_pass(lambda samples, data: newer._build(None, {}, samples, data))[2]
        scan.dropped = True  # as Handler.recut marks it; its own cache is written behind (Scan._keep in its thread)
        newer._keep(late)
        scan._keep(lambda: None)  # the one replaced comes last: it takes nothing of the cut in force away
        self.assertTrue((newer.cache / f"meta-{newer.ktag()}.json").exists())
        self.assertTrue(all((newer.cache / f"preview-{n}-{newer.tag()}.npy").exists() for n in (1, 2, 3)))
        self.assertEqual([q.name for q in newer.cache.iterdir() if q.name.endswith(".tmp")], [])

    def test_a_cut_that_reads_its_own_previews_back_leaves_no_file_half_named(self):
        scan = self.opened()
        scan.strip_path().unlink()  # the previews and the meta are there
        again = self.opened()
        self.assertEqual(again.strip_jpg, scan.strip_jpg)
        (scan.cache / f"preview-2-{scan.tag()}.npy").unlink()  # one preview gone: the others are their own donors
        third = self.opened()
        self.assertEqual(third.numbers, scan.numbers)
        self.assertEqual([q.name for q in third.cache.iterdir() if q.name.endswith(".tmp")], [])
        self.assertTrue((third.cache / f"preview-2-{third.tag()}.npy").exists())

    def test_two_changes_of_the_cut_that_cross_leave_one_scan_at_work(self):
        first = self.opened()
        made = []
        real = server.Handler.recut

        def recut(scan, moved=None):
            made.append(scan)
            real(scan, moved)

        class Ask(server.Handler):
            def __init__(self, body):
                self._body, self.said = body, None

            def body(self):
                return self._body

            def json(self, obj, status=200):
                self.said = (status, obj)

        with mock.patch.object(server.Handler, "scan", first), mock.patch.object(server.Handler, "recut", staticmethod(recut)):
            asks = [Ask({"windows": w, "origin": [1, 2, 3]}) for w in (MOVED, [WINDOWS[0], [430, 810, 1000, 1900], WINDOWS[2]])]
            threads = [threading.Thread(target=a.cut_route, args=("POST", [])) for a in asks]
            [t.start() for t in threads]
            [t.join(30) for t in threads]
            last = server.Handler.scan
            until = time.time() + 30
            while time.time() < until and not (last.ready or last.error):
                time.sleep(0.01)
            # each change was taken from the scan in force at its turn (or sent back to be asked again): every scan but
            # the last is marked as replaced
            self.assertIn(sorted(a.said[0] for a in asks), ([200, 200], [200, 503]))
            for old in made:
                self.assertTrue(old.dropped)
            self.assertFalse(last.dropped)
            self.assertIsNone(last.error)
            self.assertEqual(last.windows, [tuple(w) for w in openscan.Scan.cut_of(self.folder)])

    def test_what_is_a_file_of_a_cut(self):
        yes = ["preview-12-m-w0123abcd.npy", "preview-1-p-c89abcdef-w0123abcd-hslides.npy", "meta-m-w0123abcd-pos.json", "strip-p-w0123abcd.jpg",
               "sharpness-3-w0123abcd.json", "noise-3-c89abcdef-w0123abcd.json", "table-raw-m-w0123abcd.jpg"]
        no = ["gains.npy", "auto-crop.json", "meta-m.json", "preview-1-m.npy", "table3-m-0123abcd.jpg", "table3-raw-m.jpg", "table3-raw-m.top",
              "sharpness-3.json", "strip-m-hslides.jpg", "frame-1-w0123abcd.npy", "dust-w0123abcd.json"]
        for name in yes:
            self.assertEqual(openscan.PRUNED.match(name).group(1), "0123abcd", name)
        for name in no:
            self.assertIsNone(openscan.PRUNED.match(name), name)

    def test_a_scan_replaced_while_it_is_opened_stops_and_writes_nothing(self):
        scan = self.opened()
        scan.put_cut(MOVED, [1, 2, 3])
        gone = openscan.Scan(self.folder, False, prior=scan)
        gone.dropped = True
        gone.load()
        self.assertFalse(gone.ready)
        self.assertTrue(gone.kept.is_set())
        self.assertFalse((gone.cache / f"meta-{gone.ktag()}.json").exists())
        self.assertTrue((scan.cache / f"meta-{scan.ktag()}.json").exists())  # the last whole cut stays, for the next one to read back

    def test_a_cut_changed_again_is_taken_while_the_last_one_is_made(self):
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        port = httpd.server_address[1]

        def ask(method, path, body=None):
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
            try:
                c.request(method, path, body=json.dumps(body) if body is not None else None, headers={"Host": f"127.0.0.1:{port}"})
                r = c.getresponse()
                return r.status, r.read()
            finally:
                c.close()

        go, real = threading.Event(), develop.measure

        def measure(pics, strip=None, positive=False, stock=None, auto=False):
            if not go.is_set():
                go.wait(20)  # the first of the two cuts hangs in its statistics
            return real(pics, strip, positive, stock, auto)

        first = self.opened()
        with mock.patch.object(server.Handler, "scan", first), mock.patch.object(develop, "measure", measure):
            try:
                self.assertEqual(ask("POST", "/api/cut", {"windows": MOVED, "origin": [1, 2, 3]})[0], 200)
                slow = server.Handler.scan
                self.assertIsNot(slow, first)
                self.assertEqual(slow.first, [2])
                until = time.time() + 20
                while time.time() < until and slow.stage != "statistics":
                    time.sleep(0.01)
                self.assertFalse(slow.ready)
                self.assertEqual(ask("GET", "/api/cut")[0], 503)  # nothing to read yet
                last = [WINDOWS[0], [430, 810, 1000, 1900], WINDOWS[2]]
                self.assertEqual(ask("POST", "/api/cut", {"windows": last, "origin": [1, 2, 3]})[0], 200)  # but a newer cut is taken
                newest = server.Handler.scan
                self.assertIsNot(newest, slow)
                self.assertTrue(slow.dropped)
            finally:
                go.set()
            until = time.time() + 30
            while time.time() < until and not (newest.ready or newest.error):
                time.sleep(0.01)
            self.assertIsNone(newest.error)
            self.assertEqual(newest.windows, [tuple(w) for w in last])
            until = time.time() + 30
            while time.time() < until and not slow.kept.is_set():
                time.sleep(0.01)
            self.assertFalse(slow.ready)  # given up, not finished behind the newer one
            self.assertEqual(json.loads(ask("GET", "/api/cut")[1])["windows"], last)
            # a picture nobody waits for any more is answered as such
            with mock.patch.object(openscan.Scan, "detail_crop", side_effect=openscan.Superseded("cut")):
                self.assertEqual(ask("GET", "/api/frame/1/detail.jpg?x=0.5&y=0.5&w=64&h=64&for=cut")[0], 409)
            self.assertEqual(ask("GET", "/api/frame/1/detail.jpg?x=0.5&y=0.5&w=64&h=64&for=cut")[0], 200)


class Crops(Table):
    def as_before(self, scan, n, settings, cx, cy, w, h):
        """detail_crop as it was: one render under the lock, burned as one piece."""
        s = scan.look(openscan.chain.clean(settings))
        W_, H_ = scan.final_size(n, s["rotation"])
        w, h = max(1, min(w, W_)), max(1, min(h, H_))
        x0, y0 = min(max(round(cx * W_ - w / 2), 0), W_ - w), min(max(round(cy * H_ - h / 2), 0), H_ - h)
        rows, cols = develop.frame_size(scan.windows[n - 1], scan.dpi, scan.width)
        r0, r1, c0, c1 = develop.pre_box((rows, cols), scan.mirror, s["rotation"], (x0, x0 + w, y0, y0 + h))
        v = scan.with_pass(lambda samples, data: develop.render_float(data, scan.windows[n - 1], scan.dpi, scan.gains, scan.numbers, n, s, (r0, r1, c0, c1)))
        return openscan.jpeg(colour.to_srgb(develop.orient(v, scan.mirror, s["rotation"])), 92)

    def test_a_crop_is_the_same_picture_and_is_kept(self):
        scan = self.opened()
        for n, turn, place in ((1, 0, (0.5, 0.5, 300, 200)), (2, 90, (0.2, 0.7, 120, 180)), (3, 180, (0.9, 0.1, 64, 64))):
            s = {**scan.settings(n), "rotation": turn, "brightness": 0.1 * n}
            self.assertEqual(scan.detail_crop(n, s, *place), self.as_before(scan, n, s, *place), n)
        s = scan.settings(1)
        with mock.patch.object(develop, "render_float", wraps=develop.render_float) as rendered:
            a = scan.detail_crop(1, s, 0.4, 0.4, 200, 100)
            b = scan.detail_crop(1, s, 0.4, 0.4, 200, 100)
            self.assertEqual(rendered.call_count, 1)  # the same place again: nothing rendered
            self.assertEqual(a, b)
            scan.detail_crop(1, {**s, "patch": [0.1, 0.2, 0.3]}, 0.4, 0.4, 200, 100)  # where the loupe of Edit stands is not the picture
            self.assertEqual(rendered.call_count, 1)
            c = scan.detail_crop(1, {**s, "brightness": 0.2}, 0.4, 0.4, 200, 100)
            self.assertEqual(rendered.call_count, 2)  # other settings: another picture
            self.assertNotEqual(a, c)
            scan.detail_crop(1, s, 0.6, 0.4, 200, 100)
            self.assertEqual(rendered.call_count, 3)

    def test_only_the_last_crops_are_kept(self):
        scan = self.opened()
        s = scan.settings(1)
        one = len(scan.detail_crop(1, s, 0.3, 0.5, 200, 100))
        with mock.patch.object(openscan, "CROPS_KEPT", int(one * 2.5)):
            for x in (0.4, 0.5, 0.6, 0.7):
                scan.detail_crop(1, s, x, 0.5, 200, 100)
            self.assertLessEqual(sum(len(b) for b in scan.crops.values()), one * 2.5)
            self.assertIn(len(scan.crops), (1, 2))
            with mock.patch.object(develop, "render_float", wraps=develop.render_float) as rendered:
                scan.detail_crop(1, s, 0.7, 0.5, 200, 100)  # the newest is there
                self.assertEqual(rendered.call_count, 0)
                scan.detail_crop(1, s, 0.3, 0.5, 200, 100)  # the oldest is not
                self.assertEqual(rendered.call_count, 1)

    def test_nothing_waits_behind_the_lock_of_the_whole_frame(self):
        scan = self.opened()
        scan.table_jpg(), scan.table_jpg(raw=True)
        done = []

        def work():
            done.append(len(scan.table_jpg()))
            done.append(len(scan.table_jpg(raw=True)))
            done.append(len(scan.detail_crop(1, scan.settings(1), 0.5, 0.5, 64, 64)))
            done.append(len(scan.thumb(1)))
            done.append(scan.grain_level(1, scan.settings(1)) is not None)

        with scan.detail_lock:  # a whole frame is being rendered for Fit
            t = threading.Thread(target=work)
            t.start()
            t.join(30)
            self.assertFalse(t.is_alive())
        self.assertEqual(len(done), 5)

    def test_a_table_picture_asked_for_twice_at_once_is_made_once_and_written_whole(self):
        scan = self.opened()
        with mock.patch.object(scan, "_table_picture", wraps=scan._table_picture) as made:
            threads = [threading.Thread(target=scan.table_jpg) for _ in range(3)]
            [t.start() for t in threads]
            [t.join(30) for t in threads]
            self.assertEqual(made.call_count, 1)
        self.assertEqual([p.name for p in scan.cache.iterdir() if p.name.endswith(".tmp")], [])
        self.assertEqual(scan.table_jpg(), next(scan.cache.glob("table3-p-*.jpg")).read_bytes())

    def test_the_newest_request_of_a_view_takes_the_place_of_the_one_before(self):
        scan = self.opened()
        first = scan.latest("cut")
        first(), first(10, 100)  # as develop's progress calls it
        other = scan.latest("loupe")
        first()  # another view does not count
        second = scan.latest("cut")
        self.assertRaises(openscan.Superseded, first)
        self.assertRaises(openscan.Superseded, first, 10, 100)
        second(), other()
        free = scan.latest(None)
        scan.latest(None)
        free()  # a request that names no view is never given up

    def test_a_crop_given_up_stops_between_its_blocks_and_is_not_kept(self):
        scan, real = self.opened(), develop.render_float
        s = scan.settings(1)

        def render(*args, progress=None, **more):
            scan.latest("cut")  # a newer request of the view comes while this one renders
            return real(*args, progress=progress, **more)

        with mock.patch.object(develop, "render_float", render):
            self.assertRaises(openscan.Superseded, scan.detail_crop, 1, s, 0.5, 0.5, 200, 100, "cut")
        self.assertEqual(scan.crops, {})
        self.assertEqual(scan.detail_crop(1, s, 0.5, 0.5, 200, 100, "cut"), self.as_before(scan, 1, s, 0.5, 0.5, 200, 100))

    def test_a_fit_that_waited_and_is_no_longer_the_newest_renders_nothing(self):
        scan = self.opened()
        s, out = scan.settings(1), []

        def fit():
            try:
                out.append(scan.detail_fit(1, s, 100, "edit"))
            except openscan.Superseded:
                out.append("superseded")

        with mock.patch.object(develop, "developed", wraps=develop.developed) as rendered:
            with scan.detail_lock:  # an older Fit is rendering
                t = threading.Thread(target=fit)
                t.start()
                until = time.time() + 10
                while time.time() < until and scan.asked.get("edit") != 1:
                    time.sleep(0.005)
                scan.latest("edit")  # and a newer one has come
            t.join(30)
            self.assertEqual(out, ["superseded"])
            self.assertEqual(rendered.call_count, 0)
            a = scan.detail_fit(1, s, 100, "edit")
            self.assertEqual(rendered.call_count, 1)
            self.assertEqual(scan.detail_fit(1, s, 100), a)  # kept: the same settings are not rendered again
            self.assertEqual(rendered.call_count, 1)

    def test_the_picture_over_the_canvas_is_in_its_colours(self):
        """space "p3": burned to Display P3 as the canvas of a wide screen is, and saying so; read back through its profile it is the
        sRGB picture where that holds the colour."""
        scan = self.opened()
        s = scan.settings(1)
        for make in (lambda space: scan.detail_crop(1, s, 0.5, 0.5, 200, 100, None, space), lambda space: scan.detail_fit(1, s, 200, None, space)):
            plain, wide = (Image.open(io.BytesIO(make(space))) for space in (None, "p3"))
            self.assertEqual(make(None), make(None))
            self.assertNotIn("icc_profile", plain.info)
            self.assertEqual(wide.info["icc_profile"], colour.display_p3_profile())
            self.assertEqual(wide.size, plain.size)
        v = scan.render(1, scan.density[1], s, "p3")
        np.testing.assert_allclose(v, develop.burn(develop.render_wide(scan.density[1], scan.numbers, 1, scan.look(s)), "p3"), atol=1e-6)

    def test_a_fit_given_up_while_it_renders_leaves_no_picture_under_its_key(self):
        scan, real = self.opened(), develop.developed
        s = scan.settings(1)
        whole = scan.detail_fit(1, s, 100)

        def developed(*args, progress=None, **more):
            scan.latest("edit")
            progress(1, 2)
            return real(*args, **more)

        with mock.patch.object(develop, "developed", developed):
            self.assertRaises(openscan.Superseded, scan.detail_fit, 1, {**s, "brightness": 0.3}, 100, "edit")
        self.assertEqual(scan.fit_cache, {})
        self.assertEqual(scan.detail_fit(1, s, 100), whole)


class Page(unittest.TestCase):
    def test_the_cut_view_drops_what_nobody_waits_for_and_does_not_wait_itself(self):
        js = (STATIC / "cut/cutview.js").read_text(encoding="utf-8")
        self.assertIn("AbortController", js)
        self.assertIn("&for=cut", js)
        self.assertIn("&for=loupe", js)
        self.assertIn("sharpAsk?.abort()", js)
        self.assertIn("lAsk?.abort()", js)
        self.assertNotIn("later(800)", js)  # a page loaded waited 0.8 s before it asked for the frame
        self.assertNotIn("later(100", js)
        self.assertNotIn("later(200", js)
        self.assertIn("if (timer && at >= due) return;", js)  # of several askings the soonest counts
        self.assertIn("scan.ready ? scan.frames : scan.made", js)  # the frame is shown when it is made, not when all are
        self.assertIn("size=${SMALL}", js)  # a small picture at once
        self.assertIn("askSharp(AROUND)", js)  # the view itself first, the wider part after
        self.assertNotIn('soft.style.visibility = "hidden"; busy(); later(100', js)

    def test_the_cut_table_sends_a_change_at_once_and_shows_each_frame_as_it_comes(self):
        js = (STATIC / "cut/cut.js").read_text(encoding="utf-8")
        self.assertIn("const POLL = 150;", js)
        self.assertIn("res.status !== 503", js)  # sent again while the server cannot take it, not held back until the last cut is made
        self.assertNotIn("await untilReady();\n      if (pending) continue;", js)
        self.assertIn("scan.ready ? scan.frames : scan.made", js)
        self.assertIn("scan.progress?.stage", js)
        self.assertLess(js.index('window.dispatchEvent(new Event("optiscan:cut"))'), js.index("const whole = await untilReady("))
        self.assertIn("if (scan.error) return { failed: scan.error };", js)  # a scan that could not be opened is not waited for for ever
        self.assertIn("if (whole.failed)", js)

    def test_the_detail_view_of_edit_asks_only_for_the_newest_picture(self):
        js = (STATIC / "edit/detail.js").read_text(encoding="utf-8")
        self.assertIn("AbortController", js)
        self.assertIn("asking?.abort()", js)
        self.assertIn("&for=edit", js)
        self.assertIn("signal: ask.signal", js)
        self.assertLessEqual(int(re.search(r"const DELAY = (\d+);", js).group(1)), 100)  # 250 once


if __name__ == "__main__":
    unittest.main()
