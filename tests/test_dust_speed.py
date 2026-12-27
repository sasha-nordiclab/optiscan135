"""The Dust tab does not make anybody wait for what they did not ask for (app/dust.py, app/static/dust.html): a frame
that is being developed holds up neither the marks nor another frame, a frame the page has left is not developed, the
repair says how far it is piece by piece and is there at the end, and the model is not asked twice for the
same piece. None of it changes a picture: the repair is compared with the loop it was before. On the made-up 300 dpi
pass of tests/test_dustexport.py, with a fill that is not the model."""

import io
import re
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import dust  # noqa: E402
import test_dustexport as bed  # noqa: E402  (the made-up pass and the scan opened on it)
from optiscan.picture import develop  # noqa: E402

STATIC = ROOT / "app" / "static"
WAIT = 20  # seconds a thread of a test may take before the test says it hangs


def repair_as_it_was(picture, marks, fill, seed=0, progress=None):
    """dust.repair_picture before its pieces became a walk of their own (2026-12-18), word for word."""
    side, room = dust.SIDE, dust.INNER
    h, w = picture.shape[:2]
    mask = dust.defects(picture, marks)
    left = mask.copy()
    total = int(mask.sum())
    rng = np.random.default_rng(seed)
    while True:
        rows = np.flatnonzero(left.any(axis=1))
        if not len(rows):
            break
        y = int(rows[0])
        x = int(np.flatnonzero(left[y])[0])
        y0, x0 = min(max(y - 96, 0), max(h - side, 0)), min(max(x - side // 2, 0), max(w - side, 0))
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        tile, hidden = picture[here], mask[here]
        inner = np.zeros((side, side), dtype=bool)
        inner[(room if y0 else 0):(side - room if y0 + side < h else side), (room if x0 else 0):(side - room if x0 + side < w else side)] = True
        now = left[here] & inner
        now[y - y0, x - x0] = True
        got = np.where(now[..., None], fill(tile, hidden), tile)
        ring = dust.grow(hidden, 10) & ~dust.grow(hidden, 2)
        share = np.maximum(dust.blur(ring.astype(np.float32), 12), 1e-3)
        fine, gave = tile - dust.soft(tile), got - dust.soft(got)
        want = np.stack([dust.blur(np.where(ring, fine[..., c] ** 2, 0), 12) / share for c in range(3)], -1)
        have = np.stack([dust.blur(np.where(now, gave[..., c] ** 2, 0), 12) / np.maximum(dust.blur(now.astype(np.float32), 12), 1e-3) for c in range(3)], -1)
        noise = rng.normal(size=tile.shape).astype(np.float32)
        noise -= dust.soft(noise)
        noise /= noise.std()
        picture[here] = np.where(now[..., None], got + noise * np.sqrt(np.maximum(want - have, 0)), tile)
        left[here] &= ~now
        if progress:
            progress(total - int(left.sum()), total)
    return mask


def smooth(tile, hidden):
    """In place of the model: what is hidden becomes the film around it, blurred."""
    return np.where(hidden[..., None], dust.soft(dust.soft(tile)), tile)


class Pieces(unittest.TestCase):
    def test_the_repair_is_value_for_value_what_it_was(self):
        rng = np.random.default_rng(3)
        film = (0.5 + 0.2 * np.sin(np.arange(420)[None, :, None] / 40) + rng.normal(0, 0.02, (300, 420, 3))).astype(np.float32)
        marks = []
        for x, y in ((20, 15), (200, 40), (215, 60), (400, 150), (60, 280), (300, 290), (130, 130)):
            film[y - 2:y + 3, x - 2:x + 3] *= 0.3
            marks.append({"kind": "dust", "r": 5, "points": [[x, y]]})
        marks.append({"kind": "scratch", "r": 3, "points": [[100, 200], [330, 230]]})  # longer than a piece is wide
        with mock.patch.object(dust, "SIDE", 128), mock.patch.object(dust, "INNER", 16), mock.patch.object(dust, "EVEN", 0), \
                mock.patch.object(dust, "TOGETHER", 1):  # every place to the fill, in a piece of its own, as it was
            was, now, steps, said, parts = film.copy(), film.copy(), [], [], []
            mask_was = repair_as_it_was(was, marks, smooth, 7, lambda done, total: steps.append((done, total)))
            mask = dust.repair_picture(now, marks, smooth, 7, lambda done, total: said.append((done, total)),
                                       lambda k, of, box, part: parts.append((k, of, box, None if part is None else part.copy())))
            plain = film.copy()
            dust.repair_picture(plain, marks, smooth, 7)  # as the export calls it: nobody listens
        self.assertTrue(np.array_equal(mask, mask_was))
        self.assertTrue(np.array_equal(now, was))
        self.assertTrue(np.array_equal(plain, was))
        self.assertFalse(np.array_equal(was, film))
        self.assertEqual(said, steps)
        self.assertGreater(len(steps), 3)
        # the pieces are counted before the first one is filled, and each says where it put something
        self.assertEqual([p[0] for p in parts], list(range(len(steps) + 1)))
        self.assertEqual({p[1] for p in parts}, {len(steps)})
        self.assertIsNone(parts[0][2])
        seen = np.zeros(mask.shape, bool)
        for _, _, (x0, y0, x1, y1), part in parts[1:]:
            self.assertEqual(part.shape, (y1 - y0, x1 - x0, 3))
            seen[y0:y1, x0:x1] = True
        self.assertTrue(seen[mask].all())  # everything replaced lies in a box that was told
        last = parts[-1]
        self.assertTrue(np.array_equal(last[3], now[last[2][1]:last[2][3], last[2][0]:last[2][2]]))


class Remembered(bed.Bed):
    def setUp(self):
        super().setUp()
        self.marks.remember = True

    def test_a_piece_the_fill_has_seen_is_not_asked_for_again_and_the_patch_is_the_same(self):
        m = self.marks
        m.put(1, {"marks": [bed.MARK, bed.FAR]})
        m.repair(1)
        first = self.calls
        self.assertEqual(first, 2)  # two places too far apart for one piece
        self.assertTrue((m.out / "fills-1.npz").exists())
        third = {"kind": "dust", "r": 4, "points": [[150.0, 20.0]]}
        m.put(1, {"marks": [bed.MARK, bed.FAR, third]})
        m.repair(1)
        self.assertLess(self.calls - first, 3)  # not every piece anew
        self.assertGreater(self.calls, first)   # but the one that is new
        with_memory = [a.copy() for a in self.patch()]
        (m.out / "patch-1.npz").unlink()
        (m.out / "fills-1.npz").unlink()
        m.remember, before = False, self.calls
        m.repair(1)
        self.assertEqual(self.calls - before, 3)
        self.assertFalse((m.out / "fills-1.npz").exists())
        for a, b in zip(with_memory, self.patch()):
            self.assertEqual(a.dtype, b.dtype)
            self.assertTrue(np.array_equal(a, b))

    def test_fills_of_another_version_are_made_again_never_read(self):
        m = self.marks
        m.put(1, {"marks": [bed.MARK]})
        m.repair(1)
        self.assertEqual(self.calls, 1)
        (m.out / "patch-1.npz").unlink()
        m.repair(1)
        self.assertEqual(self.calls, 1)  # the patch is made again from what the fill gave
        (m.out / "patch-1.npz").unlink()
        with mock.patch.object(dust, "FILLS", dust.FILLS + 1):
            m.repair(1)
        self.assertEqual(self.calls, 2)
        (m.out / "patch-1.npz").unlink()
        (m.out / "fills-1.npz").write_bytes(b"not a file of fills")
        m.repair(1)
        self.assertEqual(self.calls, 3)

    def test_a_stand_in_fill_is_not_remembered_unless_asked(self):
        m = self.marks
        m.remember = None  # as the editor has it: only what the model gave is kept
        m.put(1, {"marks": [bed.MARK]})
        m.repair(1)
        self.assertFalse((m.out / "fills-1.npz").exists())


class Waiting(bed.Bed):
    """What waits for what while a frame is developed."""

    def setUp(self):
        super().setUp()
        self.real, self.held, self.go, self.began, self.developed = develop.developed, set(), threading.Event(), threading.Event(), []
        self.addCleanup(self.go.set)  # no thread is left waiting when a test fails

        def developed(data, window, dpi, mirror, gains, numbers, n, *rest):
            self.developed.append(n)
            if n in self.held:
                self.began.set()
                self.go.wait(WAIT)
            return self.real(data, window, dpi, mirror, gains, numbers, n, *rest)

        p = mock.patch.object(dust.develop, "developed", developed)
        p.start()
        self.addCleanup(p.stop)

    def thread(self, work):
        out = {}

        def run():
            try:
                out["got"] = work()
            except Exception as e:  # noqa: BLE001  (shown by the test that waits for it)
                out["error"] = e

        t = threading.Thread(target=run, daemon=True)
        t.out = out
        t.start()
        return t

    def get(self, *parts):
        h = bed.Handler()
        dust.route(h, "GET", list(parts), self.scan)
        return h.sent

    def test_the_marks_and_another_frame_do_not_wait_for_a_frame_that_is_developed(self):
        m = self.marks
        self.held = {1}
        one = self.thread(lambda: m.frame(1))
        self.assertTrue(self.began.wait(WAIT))
        done = self.thread(lambda: (m.put(1, {"marks": [bed.MARK]}), m.kept(1), m.put(2, {"marks": [bed.FAR]}), m.kept(2), m.frame(2), self.get("info")))
        done.join(WAIT)
        self.assertFalse(done.is_alive())
        self.assertNotIn("error", done.out)
        self.assertEqual(len(done.out["got"][1]["marks"]), 1)
        self.assertEqual(done.out["got"][4][:2], b"\xff\xd8")  # frame 2, developed beside frame 1
        self.assertTrue(one.is_alive())
        self.go.set()
        one.join(WAIT)
        self.assertEqual(one.out["got"][:2], b"\xff\xd8")
        self.assertEqual(sorted(self.developed), [1, 2])

    def test_a_frame_is_developed_once_whoever_asks(self):
        m = self.marks
        self.held = {1}
        asked = [self.thread(lambda: m.frame(1)), self.thread(lambda: m.words(1))]
        self.assertTrue(self.began.wait(WAIT))
        self.go.set()
        for t in asked:
            t.join(WAIT)
            self.assertNotIn("error", t.out)
        self.assertEqual(self.developed, [1])
        self.assertTrue(np.array_equal(asked[1].out["got"], np.load(m.out / "frame-1.npy")))

    def test_a_frame_that_is_kept_is_given_without_waiting_for_its_lock(self):
        m = self.marks
        kept = m.frame(2)
        hold, let = threading.Event(), threading.Event()

        def holder():
            with m.making(2):
                hold.set()
                let.wait(WAIT)

        self.thread(holder)
        self.assertTrue(hold.wait(WAIT))
        asked = self.thread(lambda: (m.frame(2), m.kept(2)))
        asked.join(WAIT)
        let.set()
        self.assertFalse(asked.is_alive())
        self.assertEqual(asked.out["got"][0], kept)
        self.assertEqual(self.developed, [2])

    def test_a_frame_the_page_has_left_is_not_developed(self):
        m = self.marks
        m.rooms = threading.BoundedSemaphore(1)  # one place, so that the second frame has to wait for it
        self.held = {1}
        one = self.thread(lambda: self.get("frame", "1.jpg"))
        self.assertTrue(self.began.wait(WAIT))
        two = self.thread(lambda: self.get("frame", "2.jpg"))
        time.sleep(0.2)
        self.assertTrue(two.is_alive())  # waits for the place
        three = self.thread(lambda: self.get("frame", "3.jpg"))
        two.join(WAIT)
        self.assertEqual(two.out["got"][0], 409)  # given up, and said so
        self.assertNotIn(2, self.developed)
        self.assertTrue(three.is_alive())
        self.go.set()
        for t in (one, three):
            t.join(WAIT)
            self.assertEqual(t.out["got"][0], 200)
            self.assertEqual(t.out["got"][1][:2], b"\xff\xd8")
        self.assertEqual(self.developed, [1, 3])  # the one that was begun is finished and kept
        self.assertFalse((m.out / "frame-2.npy").exists())
        self.assertEqual(self.get("frame", "2.jpg")[0], 200)  # asked for again, it is developed
        m.want(5)
        self.assertEqual(m.words(4).dtype, np.dtype("<u2"))  # a repair or an export asks nobody whether the frame is wanted

    def test_the_frames_come_out_as_they_did_under_one_lock(self):
        m = self.marks
        s = self.scan
        got = m.words(1)
        want = s.with_pass(lambda samples, data: self.real(data, s.windows[0], s.dpi, s.mirror, s.gains, s.numbers, 1, m.settings(1), None))
        self.assertTrue(np.array_equal(got, want))
        self.assertEqual(Image.open(io.BytesIO(m.frame(1))).size, tuple(m.geometry(1)["size"]))


class Job(bed.Bed):
    def wait(self, m):
        until = time.time() + WAIT
        while m.job["running"] and time.time() < until:
            time.sleep(0.01)
        self.assertFalse(m.job["running"])

    def test_the_repair_says_how_far_it_went(self):
        m = self.marks
        m.put(1, {"marks": [bed.MARK, bed.FAR]})
        self.assertTrue(m.start_repair(1))
        self.wait(m)
        self.assertIsNone(m.job["error"])
        self.assertTrue(m.is_repaired(1))
        self.assertTrue((m.out / "repaired-1.tif").exists())
        self.assertEqual((m.job["step"], m.job["pieces"], m.job["of"], len(m.job["boxes"])), ("writing", 2, 2, 2))
        h = bed.Handler()
        dust.route(h, "GET", ["repair"], self.scan)
        self.assertIn("since", h.sent[1])
        self.assertNotIn("at", h.sent[1])
        repaired = bed.read_tiff(m.out / "repaired-1.tif")
        for k, (x0, y0, x1, y1) in enumerate(m.job["boxes"], 1):  # what each piece put in, for the page to show at once
            h = bed.Handler()
            dust.route(h, "GET", ["piece", f"1.{k}.png"], self.scan)
            self.assertEqual(h.sent[0], 200)
            piece = np.asarray(Image.open(io.BytesIO(h.sent[1])))
            self.assertEqual(piece.shape, (y1 - y0, x1 - x0, 3))
            self.assertTrue(np.array_equal(piece, develop.to_8bit(repaired[y0:y1, x0:x1])))  # no other piece wrote there after
        for name in ("1.3.png", "2.1.png", "1.png", "1.x.png"):
            h = bed.Handler()
            dust.route(h, "GET", ["piece", name], self.scan)
            self.assertEqual(h.sent[0], 404)

    def test_the_page_is_told_the_size_of_every_frame_and_a_key_of_what_it_is_developed_from(self):
        h = bed.Handler()
        dust.route(h, "GET", ["info"], self.scan)
        info, m = h.sent[1], self.marks
        self.assertEqual(info["sizes"], {n: m.geometry(n)["size"] for n in range(1, m.count + 1)})
        self.assertEqual(sorted(info["keys"]), list(range(1, m.count + 1)))
        self.assertTrue(all(re.fullmatch(r"[0-9a-f]{16}", k) for k in info["keys"].values()))
        was = info["keys"][1]
        self.scan.put_settings(1, {**self.scan.settings(1), "rotation": 90})
        dust.route(h, "GET", ["info"], self.scan)
        self.assertEqual(h.sent[1]["keys"][2], info["keys"][2])
        self.assertNotEqual(h.sent[1]["keys"][1], was)  # developed from other settings: another frame for the page
        self.assertEqual(h.sent[1]["sizes"][1], info["sizes"][1][::-1])


class Page(unittest.TestCase):
    """The text of the page's script."""

    def setUp(self):
        self.page = (STATIC / "dust.html").read_text(encoding="utf-8")
        self.open = re.search(r"async function open\(n\) \{(.*?)\n\n", self.page, re.S).group(1)

    def test_a_quick_picture_is_shown_while_the_frame_is_developed(self):
        o = self.open
        self.assertIn("for (const q of ['', '&size=1600']) load(`/api/frame/${n}/thumb.jpg?v=${key}${q}`).then(i => { if (turn == opening && !picture", o)  # the pictures Edit has already
        self.assertIn("!(rough && rough.naturalWidth >= i.width)", o)  # the small one never takes the place of the wide one
        self.assertIn("frameSize = info.sizes?.[n] || null", o)
        # asked for at once, waited for last: nothing is drawn later because of it, and the marks do not wait for it
        self.assertLess(o.index("thumb.jpg?v=${key}${q}"), o.index("const full = load(API + 'frame/' + n + '.jpg?v=' + key)"))
        self.assertLess(o.index("const full = load("), o.index("await get('marks/' + n)"))
        self.assertLess(o.index("await get('marks/' + n)"), o.index("const img = await full; if (turn != opening) return;"))
        self.assertIn("picture = img; rough = null; place();", o)
        self.assertNotIn("fit()", o)  # the full picture comes into the view the quick one was looked at in
        self.assertIn("function place() { if (placed) { draw(); return; }", self.page)
        self.assertIn("g.drawImage(after ? repaired : shown, 0, 0, d[0], d[1])", self.page)  # the quick picture at the size of the frame
        self.assertIn("a quick picture: the frame is being developed…", self.page)
        self.assertIn("$('busy').hidden = !frame || !!picture || failed", self.page)
        self.assertIn('id="busy"', self.page)
        self.assertIn("  if (!picture) return;\n  if (erasing())", self.page)  # nothing is marked on the quick picture

    def test_the_view_of_a_frame_is_kept_for_the_next_time_the_page_is_loaded(self):
        self.assertIn("sessionStorage.setItem(VIEW", self.page)
        self.assertIn("v.name == info.name && v.frame == n && v.key && v.key == info.keys?.[n]", self.open)
        self.assertIn("if (back && back.cw == c.width && back.ch == c.height) { zoom = back.zoom; ox = back.ox; oy = back.oy;", self.page)
        self.assertIn("revive('mark')", self.open)
        self.assertIn("revive('check')", self.open)

    def test_the_repair_shows_its_pieces_and_a_bar_that_moves(self):
        page = self.page
        body = re.search(r"async function repair\(\) \{(.*?)\n\n", page, re.S).group(1)
        self.assertLess(body.index("lock(true)"), body.index("await fetch(ours('repair/' + n)"))  # a second press starts nothing
        self.assertIn("setInterval(tick, 100)", body)
        self.assertIn("load(`${API}piece/${n}.${i + 1}.png`)", body)
        self.assertIn('id="bar"', page)
        for word in ("Writing the repaired frame…", "Developing the frame…", "Repairing: piece ${"):
            self.assertIn(word, page)
        self.assertIn("for (const q of pieced) g.drawImage(q.img, q.box[0], q.box[1])", page)

    def test_the_cards_are_made_once_and_the_mouse_draws_once_a_frame(self):
        page = self.page
        cards = page[page.index("function cards()"):page.index("async function load(")]
        self.assertIn("if (f.children.length != info.frames) { f.innerHTML = '';", cards)
        self.assertEqual(cards.count("innerHTML = ''"), 1)
        move = page[page.index("c.onpointermove"):page.index("c.onpointerup")]
        self.assertIn("soon(); };", move)
        self.assertNotIn("draw()", move)
        self.assertIn("requestAnimationFrame(run)", page)


if __name__ == "__main__":
    unittest.main()
