"""The faster ways of optiscan/picture/develop.py and chain.py (blocks of a frame on threads, one power in the
contrast curve, the curve outside 0..1 only where a pixel is outside) give the very bits of the plain ways, which
are written out here; the progress of an export. Made-up data."""

import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from optiscan.film import frames

try:
    import numpy as np
except ImportError:  # numpy comes with the extra "editor"
    np = None
else:
    from optiscan.picture import chain, develop, negative, threads
    from tests.picture.test_develop import WINDOW, W, made_up, read_tiff

BLOCK = 32  # the frame of made_up has 180 rows: six blocks


def old_contrast_curve(v, pivot, contrast):
    v = np.clip(v, 0.0, 1.0)
    below = pivot * (np.clip(v, 0.0, pivot) / pivot) ** contrast
    above = 1.0 - (1.0 - pivot) * ((1.0 - np.clip(v, pivot, 1.0)) / (1.0 - pivot)) ** contrast
    return np.where(v < pivot, below, above)


def old_extend(fn, v, f0, f1):
    v = np.asarray(v, dtype=np.float32)
    inside = fn(np.clip(v, 0.0, 1.0))
    high = 2.0 * f1 - fn(np.clip(2.0 - v, 0.0, 1.0))
    low = 2.0 * f0 - fn(np.clip(-v, 0.0, 1.0))
    out = np.where(v > 1.0, high, np.where(v < 0.0, low, inside))
    out = np.where(v > 2.0, 2.0 * f1 - f0 + (v - 2.0), out)
    out = np.where(v < -1.0, 2.0 * f0 - f1 + (v + 1.0), out)
    return out.astype(np.float32)


def old_float(data, window, dpi, gains, numbers, n, settings, block):
    """The frame as the block loop made it before the threads: one block after another, the margin kept to the end."""
    x0, x1, y0, y1 = window
    across = frames.picture_steps(dpi, data.shape[1])[0]
    rows = (y1 - y0) // across
    parts = []
    for first in range(0, rows, block):
        last = min(rows, first + block)
        lo, hi = max(0, first - develop.MARGIN), min(rows, last + develop.MARGIN)
        picture = negative.window(data, x0, x1, y0 + lo * across, y0 + hi * across, dpi, False, gains)
        v = develop.render_wide(develop.density(picture, numbers, n), numbers, n, settings)
        parts.append(v[first - lo : first - lo + last - first])
    return np.concatenate(parts)


def same(a, b):
    return a.dtype == b.dtype and a.shape == b.shape and a.tobytes() == b.tobytes()


@unittest.skipIf(np is None, "numpy is not installed")
class Curves(unittest.TestCase):
    def setUp(self):
        rng = np.random.default_rng(11)
        self.v = np.concatenate([rng.uniform(-3.5, 4.5, 19999), rng.uniform(0, 1, 20000),
                                 [-2.0, -1.0, -0.0, 0.0, 0.45, 1.0, 2.0, 3.0, np.nan]]).astype(np.float32).reshape(-1, 3)

    def test_the_contrast_curve_keeps_its_bits(self):
        for v in (self.v, self.v.astype(np.float64), np.float32(0.3)):
            for pivot, contrast in ((0.45, 1.8), (0.18, 0.7), (0.5, 1.0), (0.9, 3.0)):
                with np.errstate(invalid="ignore"):
                    self.assertTrue(same(np.asarray(chain.contrast_curve(v, pivot, contrast)), np.asarray(old_contrast_curve(v, pivot, contrast))))

    def test_a_curve_continued_outside_keeps_its_bits(self):
        table = chain.curve_table([[0, 0.03], [0.3, 0.22], [0.7, 0.8], [1, 0.97]])
        grid = np.arange(256)
        curves = ((lambda t: chain.contrast_curve(t, 0.45, 1.8), 0.0, 1.0),
                  (lambda t: old_contrast_curve(t, 0.3, 0.6), 0.0, 1.0),
                  (lambda t: np.interp(t * 255.0, grid, table), table[0], table[255]))
        inside = np.clip(self.v[:4000], 0.0, 1.0)  # nothing outside: no second call of the curve
        for fn, f0, f1 in curves:
            for v in (self.v, self.v[..., 0], inside, self.v[:0]):
                with np.errstate(invalid="ignore"):
                    self.assertTrue(same(chain.extend(fn, v, f0, f1), old_extend(fn, v, f0, f1)))
        calls = []
        chain.extend(lambda t: calls.append(t.size) or t, inside, 0.0, 1.0)
        self.assertEqual(calls, [inside.size])

    def test_the_argument_is_left_as_it_was(self):
        v = self.v.copy()
        chain.extend(lambda t: t, v, 0.0, 1.0)  # a curve that gives back what it was given: still not written into
        self.assertTrue(same(v, self.v))

    def test_render_wide_keeps_its_bits(self):
        rng = np.random.default_rng(3)
        d = rng.uniform(-0.2, 1.2, (50, 70, 3)).astype(np.float32)
        s = chain.clean({"contrast": 1.6, "saturation": 1.7, "brightness": 25, "curves": {"master": [[0, 0.03], [0.5, 0.6], [1, 0.97]]},
                         "ranges": {"highs": {"cmy": [0, 2, 5], "brightness": -6}}})
        new = chain.render_wide(d, s, 1.3, 0.02, 0.9, 0.45)
        with mock.patch.object(chain, "contrast_curve", old_contrast_curve), mock.patch.object(chain, "extend", old_extend):
            self.assertTrue(same(new, chain.render_wide(d, s, 1.3, 0.02, 0.9, 0.45)))


@unittest.skipIf(np is None, "numpy is not installed")
class InOrder(unittest.TestCase):
    def test_results_come_in_order_and_few_are_under_way(self):
        lock, now, most = threading.Lock(), [0], [0]

        def work(i):
            with lock:
                now[0] += 1
                most[0] = max(most[0], now[0])
            time.sleep(0.002 * (i % 3))
            with lock:
                now[0] -= 1
            return i * i

        with mock.patch.object(threads, "WORKERS", 3):
            self.assertEqual(list(threads.in_order(work, range(40))), [i * i for i in range(40)])
        self.assertLessEqual(most[0], 3)

    def test_no_more_is_begun_than_is_taken(self):
        begun = []
        with mock.patch.object(threads, "WORKERS", 2):
            it = threads.in_order(lambda i: begun.append(i) or i, range(50))
            self.assertEqual([next(it), next(it)], [0, 1])
            time.sleep(0.05)
            self.assertLessEqual(len(begun), 4)  # those taken and no more than WORKERS ahead
            it.close()
            time.sleep(0.05)
            self.assertLessEqual(len(begun), 4)

    def test_one_item_and_one_worker_are_made_by_the_caller(self):
        me = threading.current_thread()
        self.assertEqual(list(threads.in_order(lambda i: threading.current_thread() is me, [1])), [True])
        with mock.patch.object(threads, "WORKERS", 1):
            self.assertEqual(list(threads.in_order(lambda i: threading.current_thread() is me, range(5))), [True] * 5)

    def test_a_failure_reaches_the_caller(self):
        def work(i):
            if i == 5:
                raise KeyError("five")
            return i

        got = []
        with self.assertRaises(KeyError):
            for i in threads.in_order(work, range(20)):
                got.append(i)
        self.assertEqual(got, [0, 1, 2, 3, 4])

    def test_a_call_from_a_worker_does_not_wait_for_the_workers(self):
        inner = lambda i: sum(threads.in_order(lambda j: j, range(6)))
        self.assertEqual(list(threads.in_order(inner, range(12))), [15] * 12)


@unittest.skipIf(np is None, "numpy is not installed")
class Blocks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = made_up(smooth=False)
        cls.numbers = develop.measure([negative.window(cls.data, *WINDOW)])
        cls.gains = np.ones((W, 3), dtype=np.float32)
        cls.gains[40:44, 1] = np.nan  # a streak of the sensor, drawn from its neighbours across the blocks
        cls.gains[100] = 1.03
        cls.plain = chain.clean({"rotation": 90, "contrast": 1.4})
        cls.sharp = chain.clean({"rotation": 90, "sharpen": 40, "microcontrast": 30})
        cls.old = old_float(cls.data, WINDOW, 3600, cls.gains, cls.numbers, 1, cls.plain, BLOCK)
        cls.rows, cls.cols = develop.frame_size(WINDOW, 3600, W)

    def args(self, settings):
        return self.data, WINDOW, 3600, self.gains, self.numbers, 1, settings

    def test_the_frame_in_float_keeps_its_bits(self):
        self.assertTrue(same(develop.render_float(*self.args(self.plain), block=BLOCK), self.old))
        with mock.patch.object(threads, "WORKERS", 1):
            self.assertTrue(same(develop.render_float(*self.args(self.plain), block=BLOCK), self.old))
        parts = list(develop.render_region(*self.args(self.plain), None, BLOCK))
        self.assertEqual([(a, b) for a, b, _ in parts], [(a, min(self.rows, a + BLOCK)) for a in range(0, self.rows, BLOCK)])
        self.assertTrue(same(np.concatenate([v for _, _, v in parts]), self.old))

    def test_a_region_keeps_its_bits(self):
        for region in ((10, 150, 20, 200), (70, 71, 0, 5), (0, self.rows, 0, self.cols), (33, 64, 100, 300)):
            new = develop.render_float(*self.args(self.plain), region, block=BLOCK)
            with mock.patch.object(threads, "WORKERS", 1):
                one = develop.render_float(*self.args(self.plain), region, block=BLOCK)
            self.assertTrue(same(new, one))
            self.assertEqual(new.shape, (region[1] - region[0], region[3] - region[2], 3))
        whole = develop.render_float(*self.args(self.plain), (0, self.rows, 0, self.cols), block=BLOCK)
        self.assertTrue(same(whole, self.old))
        with self.assertRaises(ValueError):
            develop.render_float(*self.args(self.plain), (50, 50, 0, 10))

    def test_the_burn_in_blocks_keeps_its_bits(self):
        for space in (None, "prophoto"):
            whole = develop.burn(self.old, space)
            self.assertTrue(same(develop.burn_rows(self.old, space, block=BLOCK), whole))
            self.assertTrue(same(develop.burn_rows(self.old, space, True, BLOCK), np.round(whole * 65535).astype("<u2")))
            self.assertTrue(same(develop.burn_rows(self.old, space), whole))  # one block
            self.assertEqual(develop.burn_rows(self.old[:0], space, True).shape, (0, self.cols, 3))

    def test_the_developed_frame_and_the_file_keep_their_bits(self):
        for space in (None, "prophoto"):
            for mirror in (False, True):
                old = np.rot90(np.round(develop.burn(self.old, space) * 65535).astype("<u2")[:: -1 if mirror else 1], -1)
                new = develop.developed(self.data, WINDOW, 3600, mirror, self.gains, self.numbers, 1, self.plain, None, BLOCK, space)
                self.assertTrue(same(new, old))
                self.assertTrue(new.flags.c_contiguous)
                with tempfile.TemporaryDirectory() as d:
                    develop.export_frame(self.data, WINDOW, 3600, mirror, self.gains, self.numbers, 1, self.plain, Path(d) / "a.tif", BLOCK, space=space)
                    self.assertTrue(same(np.array(read_tiff(Path(d) / "a.tif")), old))

    def test_with_detail_controls_threads_change_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.tif", Path(d) / "b.tif"
            develop.export_frame(self.data, WINDOW, 3600, True, self.gains, self.numbers, 1, self.sharp, a, BLOCK, space="prophoto")
            with mock.patch.object(threads, "WORKERS", 1):
                develop.export_frame(self.data, WINDOW, 3600, True, self.gains, self.numbers, 1, self.sharp, b, BLOCK, space="prophoto")
            self.assertEqual(a.read_bytes(), b.read_bytes())
            v = develop.render_float(*self.args(self.sharp), block=BLOCK)
            old = np.rot90(np.round(develop.burn(v, "prophoto") * 65535).astype("<u2")[::-1], -1)  # burned as one piece
            self.assertTrue(same(np.array(read_tiff(a)), old))

    def test_an_export_says_how_far_it_is(self):
        me = threading.current_thread()
        with tempfile.TemporaryDirectory() as d:
            for settings, kw, passes in ((self.plain, {}, 1), (self.plain, {"scale": 0.5}, 1), (self.sharp, {}, 2)):
                told, quiet, loud = [], Path(d) / "q.tif", Path(d) / "l.tif"
                size = develop.export_frame(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, settings, loud, BLOCK,
                                            progress=lambda done, total: told.append((done, total, threading.current_thread() is me)), **kw)
                self.assertEqual(size, develop.export_frame(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, settings, quiet, BLOCK, **kw))
                self.assertEqual(loud.read_bytes(), quiet.read_bytes())
                total = passes * self.rows
                self.assertEqual([t for _, t, _ in told], [total] * len(told))
                self.assertTrue(all(mine for _, _, mine in told))
                done = [x for x, _, _ in told]
                self.assertEqual(done, sorted(set(done)))  # forward only, no step twice
                self.assertEqual(done[-1], total)
                self.assertEqual(len(done), passes * len(range(0, self.rows, BLOCK)))

    def test_no_thread_reads_the_pass_after_a_failure_of_the_caller(self):
        # the editor unmaps pass.raw as the error leaves (Scan.with_pass): a block still being read then is a crash
        lock, reading, window = threading.Lock(), [0], negative.window

        def slow(*a, **kw):
            with lock:
                reading[0] += 1
            try:
                time.sleep(0.03)
                return window(*a, **kw)
            finally:
                with lock:
                    reading[0] -= 1

        def stop(done, total):
            raise KeyError("stop")

        with mock.patch.object(negative, "window", slow), tempfile.TemporaryDirectory() as d:
            for work in (lambda: develop.render_float(*self.args(self.plain), block=8, progress=stop),
                         lambda: develop.developed(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, self.plain, None, 8, progress=stop),
                         lambda: develop.export_frame(*self.args(self.sharp)[:3], False, *self.args(self.sharp)[3:], Path(d) / "a.tif", 8, progress=stop)):
                try:
                    work()
                except KeyError:
                    self.assertEqual(reading[0], 0)  # here, the error still held: what with_pass's `finally` sees
                else:
                    self.fail("the failure of progress was swallowed")

    def test_an_empty_window_is_refused(self):
        x0, x1, y0, y1 = WINDOW
        with tempfile.TemporaryDirectory() as d, self.assertRaises(ValueError):
            develop.export_frame(self.data, (x0, x1, y0, y0), 3600, False, None, self.numbers, 1, self.plain, Path(d) / "a.tif")


if __name__ == "__main__":
    unittest.main()
