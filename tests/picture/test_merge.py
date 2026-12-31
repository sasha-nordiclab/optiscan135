"""optiscan/picture/merge.py on synthetic passes: a long pass that lies on the short one
with a wandering shift, another scale and offset, and clips in the bright part."""

import contextlib
import io
import json
import unittest
from pathlib import Path
from unittest import mock

try:
    import numpy as np
except ImportError:  # numpy comes with the extra "editor"
    np = None

if np is not None:
    from optiscan.picture import merge

LINES, WIDTH = 1500, 5184
A, B, CLIP = 1.04, -12.0, 30000.0


def dy_true(j):
    return -40.0 + 5.0 * np.sin(j / 300.0)


@unittest.skipIf(np is None, "numpy is not installed")
class RobustLineTest(unittest.TestCase):
    def test_what_follows_an_overflowing_run_in_a_line_is_not_taken_from_the_long_pass(self):
        """A channel driven far over its ceiling spills along the line: after a run of clipped pixels the long pass
        is not used, so a patch of false light on the dark holder beyond the frame does not reach the join."""
        ref = np.full((8, 400, 3), 100, np.uint16)
        ref[:, 50:250] = 30000  # the frame; the rest is the holder
        long = np.full((8, 400, 3), 300, np.float32)
        long[:, 50:250, 0] = 65535  # red at the ceiling over the whole frame
        long[:, 50:250, 1:] = 60000
        long[2:6, 320:340, 0] = 40000  # spilt charge on the holder, red only
        valid = np.ones((8, 400), bool)
        w = merge.weight(long[:, :, 0], valid, 65535.0)
        self.assertTrue((w[:, :45] == 1).all())  # before the run the long pass counts
        self.assertTrue((w[:, 50:] == 0).all())
        self.assertTrue((merge.weight(long[:, :, 1], valid, 65535.0)[:, 300:] == 1).all())  # green did not overflow
        j = merge.Joiner(ref, 1.0)
        j.add(long, valid, [(3.0, 0.0, 0.0, 65535.0)] * 3, 3.0)
        self.assertTrue((j.result()[:, 300:, 0] == 100).all())
        speck = np.full((2, 400), 300, np.float32)
        speck[:, 100:110] = 65535  # ten clipped pixels: a speck, not an overflow
        self.assertTrue((merge.weight(speck, np.ones((2, 400), bool), 65535.0)[:, 120:] == 1).all())

    def test_points_on_the_line_exactly(self):
        # two equal passes (the simulation replays one pass for all): every block lies on the line, the spread is 0
        x = np.linspace(100.0, 40000.0, 200)
        a, b, sd = merge.robust_line(x, 2.0 * x + 5.0)
        self.assertAlmostEqual(a, 2.0, places=6)
        self.assertAlmostEqual(b, 5.0, places=3)
        self.assertLess(sd, 1e-6)

    def test_equal_passes_of_a_real_frame(self):
        # 2026-12-10: equal passes at 3600 left the rounding error alone as residuals, all of them past 3 spreads, and
        # the next fit had no point ("expected non-empty vector for x")
        # (green of frame 2 at 3.4 and 5.7 in the simulation). The fit's rounding is put in by hand: every residual
        # 1e-12 off, spread over 1e-14.
        x = 1.0 + np.arange(1000.0) / 1000.0  # small numbers, so that 1e-14 is not lost to rounding itself
        y = x + np.where(np.arange(1000) % 2, 1e-14, -1e-14)
        def polyfit(x, y, deg):
            if not len(x):
                raise TypeError("expected non-empty vector for x")  # as numpy's
            return 1.0, 1e-12

        with mock.patch.object(merge.np, "polyfit", polyfit):
            a, b, sd = merge.robust_line(x, y)
        self.assertEqual((a, b), (1.0, 1e-12))


@unittest.skipIf(np is None, "numpy is not installed")
class FarShiftTest(unittest.TestCase):
    def test_a_pass_further_off_than_the_blocks_reach_is_found(self):
        """At 7200 dpi the later passes of an OptiScan frame lay 203 and 397 lines late (2026-12-13), beyond the
        130 lines the blocks look: the shift of the whole pass is found first and the blocks look near it."""
        rng = np.random.default_rng(11)
        lines, width, late = 2400, 2800, 397
        scene = 20000 + 3000 * rng.normal(size=(lines + late + 10, width))
        early = np.repeat(scene[:lines, :, None], 3, axis=2)
        later = np.repeat(scene[late : late + lines, :, None], 3, axis=2)  # later[i] = early[i + late]
        as_pass = lambda a: np.clip(a, 0, 65535).astype(np.uint16)
        for short, long, want in ((early, later, -late), (later, early, late)):
            rows = merge.shift_map(as_pass(short), as_pass(long))
            good = [r for r in rows if r[3] >= merge.GOOD]
            self.assertGreaterEqual(len(good), merge.MIN_BLOCKS)
            for centre, dy, dx, corr in good:
                self.assertAlmostEqual(dy, want, delta=0.5)
                self.assertEqual(dx, 0)


@unittest.skipIf(np is None, "numpy is not installed")
class MergeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(7)
        tex = rng.normal(size=(LINES + 200, WIDTH + 8))
        tex = (tex[:, :-2] + 2 * tex[:, 1:-1] + tex[:, 2:]) / 4  # a little smooth across
        level = np.linspace(9000, 42000, LINES + 200)[:, None] + 2500 * tex[:, :WIDTH]
        scene = np.stack([level, level * 0.6, level * 0.4], axis=2)  # film, as the short pass sees it
        cls.short = np.clip(scene[100 : 100 + LINES] + rng.normal(0, 150, (LINES, WIDTH, 3)), 0, 65535).astype(np.uint16)
        # long[j] = scene at line j - dy(j), pixels moved by one (dx = -1), scale A, offset B, clipped at CLIP in red
        j = np.arange(LINES)
        pos = 100 + j - dy_true(j)
        i0 = np.floor(pos).astype(int)
        f = (pos - i0)[:, None, None]
        along = (1 - f) * scene[i0] + f * scene[i0 + 1]
        moved = np.roll(along, -1, axis=1)
        long = A * moved + B + rng.normal(0, 40, moved.shape)
        long[:, :, 0] = np.minimum(long[:, :, 0], CLIP + rng.normal(0, 150, long.shape[:2]))
        cls.long = np.clip(long, 0, 65535).astype(np.uint16)
        rows = merge.shift_map(cls.short, cls.long)
        cls.rows = rows
        cls.dy, cls.dx, cls.good = merge.line_shifts(rows, LINES)
        cls.longr, cls.valid = merge.resample(cls.long, cls.dy, cls.dx, LINES)
        cls.fits = [merge.fit_scale(cls.short, cls.longr, cls.valid, c) for c in range(3)]
        cls.merged, cls.wts = merge.merge(cls.short, cls.longr, cls.valid, cls.fits)

    def test_threads_change_nothing(self):
        with mock.patch.object(merge, "in_order", lambda work, items: (work(i) for i in items)):  # one line after another, on this thread
            longr, valid = merge.resample(self.long, self.dy, self.dx, LINES)
        np.testing.assert_array_equal(valid, self.valid)
        np.testing.assert_array_equal(longr, self.longr)

    def test_shift_map_recovered(self):
        for centre, dy, dx, corr in self.rows:
            if corr >= merge.GOOD:
                self.assertAlmostEqual(dy, dy_true(centre + dy_true(centre)), delta=0.4)
                self.assertEqual(round(dx), -1)
        self.assertGreaterEqual(len(self.good), 5)
        mid = np.arange(300, LINES - 300)
        self.assertLess(np.abs(self.dy[mid] - dy_true(mid + dy_true(mid))).max(), 1.0)

    def test_scale_recovered(self):
        for c in (1, 2):
            a, b, sd, clip = self.fits[c]
            self.assertAlmostEqual(a, A, delta=0.01)
            self.assertAlmostEqual(b, B, delta=60)
            self.assertEqual(clip, merge.FULL)
        self.assertAlmostEqual(self.fits[0][0], A, delta=0.015)

    def test_clip_found_in_red_only(self):
        self.assertAlmostEqual(self.fits[0][3], CLIP, delta=1500)

    def test_clipped_from_short_unclipped_from_long(self):
        red = self.wts[:, :, 0]
        has = self.valid.any(axis=1)
        bright = self.short[:, :, 0].astype(float) > 38000  # long (red) is clipped there
        dark = self.short[:, :, 0].astype(float) < 0.3 * CLIP  # the long pass is used whole below half its clip level
        sel = has[:, None] & bright
        self.assertGreater(sel.sum(), 10000)
        self.assertLess(red[sel].mean(), 0.05)
        self.assertTrue((self.merged[:, :, 0][sel & (red == 0)] == self.short[:, :, 0][sel & (red == 0)]).all())
        sel = has[:, None] & dark
        self.assertGreater(red[sel].mean(), 0.9)
        self.assertEqual(self.wts[:, 10:-10, 1][has].min(), 1.0)
        # in the unclipped part the merged pass follows the long one, so it is cleaner than the short one
        scene_err = lambda img: np.abs(np.diff(img[300:-300, 100:-100, 1].astype(float), axis=1)).std()
        self.assertLess(scene_err(self.merged), scene_err(self.short))

    def test_lines_without_long_data_keep_short(self):
        none = ~self.valid.any(axis=1)
        self.assertGreater(none.sum(), 0)
        self.assertTrue((self.merged[none] == self.short[none]).all())

    def test_too_few_matching_blocks(self):
        rows = [(r[0], r[1], r[2], 0.1) for r in self.rows]
        with self.assertRaises(merge.MergeError):
            merge.line_shifts(rows, LINES)

    def test_reference_is_the_shortest(self):
        rec = lambda n, e: {"number": n, "exposure": e}
        ref, others = merge.reference_first([rec(1, 6), rec(2, 2), rec(3, 4)])
        self.assertEqual((ref["number"], [o["number"] for o in others]), (2, [1, 3]))
        # equal exposures are fine now: the first is the reference
        ref, others = merge.reference_first([rec(1, 2), rec(2, 2)])
        self.assertEqual((ref["number"], others[0]["number"]), (1, 2))
        with self.assertRaises(merge.MergeError):
            merge.reference_first([rec(1, None), rec(2, 2)])


N_LINES = 1200
N_WIDTH = 2592  # half the sensor's line: the fits come out the same and the run is short


def dy_n(j):
    return -35.0 + 4.0 * np.sin(j / 250.0)


def scene_n(rng):
    tex = rng.normal(size=(N_LINES + 200, N_WIDTH + 8))
    tex = (tex[:, :-2] + 2 * tex[:, 1:-1] + tex[:, 2:]) / 4
    k = np.ones(9) / 9  # smooth along too, so that interpolating between lines costs little
    tex = np.apply_along_axis(lambda v: np.convolve(v, k, "same"), 0, tex) * 3
    level = np.linspace(9000, 42000, N_LINES + 200)[:, None] + 2500 * tex[:, :N_WIDTH]
    return np.stack([level, level * 0.6, level * 0.4], axis=2)


def pass_n(scene, rng, a=1.0, b=0.0, sd=150.0, moving=True, clip=None):
    """The scene as one pass sees it: on the reference's lines (moving=False) or
    with the wandering shift, scale a, offset b, noise sd, clipped at `clip`."""
    j = np.arange(N_LINES)
    pos = 100 + j - (dy_n(j) if moving else 0 * j)
    i0 = np.floor(pos).astype(int)
    f = (pos - i0)[:, None, None]
    img = (1 - f) * scene[i0] + f * scene[i0 + 1]
    img = a * img + b + rng.normal(0, sd, img.shape)
    if clip is not None:
        img = np.minimum(img, clip + rng.normal(0, 100, img.shape))
    return np.clip(img, 0, 65535).astype(np.uint16)


def process(*args, **kwargs):
    """merge.process with the report it prints (a line per pass and colour) kept off the test output."""
    with contextlib.redirect_stdout(io.StringIO()):
        return merge.process(*args, **kwargs)


def rec_n(number, raw, exposure, backward=False, frame=None):
    return {"number": number, "raw": raw[::-1] if backward else raw, "exposure": exposure,
            "backward": backward, "frame": frame, "window": None}


@unittest.skipIf(np is None, "numpy is not installed")
class NPassesTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        rng = np.random.default_rng(11)
        cls.scene = scene_n(rng)
        cls.truth = cls.scene[100 : 100 + N_LINES]
        cls.ref = pass_n(cls.scene, rng, sd=300.0, moving=False)                     # exposure 2
        cls.mid = pass_n(cls.scene, rng, 1.03, -10.0, sd=200.0)                      # exposure 4
        cls.long = pass_n(cls.scene, rng, 1.05, -20.0, sd=150.0, clip=32000.0)       # exposure 6, red clips
        cls.recs = [rec_n(1, cls.ref, 2), rec_n(2, cls.mid, 4, backward=True), rec_n(3, cls.long, 6)]
        import tempfile
        cls.tmp = tempfile.TemporaryDirectory()
        cls.entries = process(cls.recs, Path(cls.tmp.name), log=lambda *a: None)
        cls.merged = np.fromfile(Path(cls.tmp.name) / "merged.raw", "<u2").reshape(N_LINES, N_WIDTH, 3)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_fits_and_clip(self):
        e = self.entries[0]
        self.assertEqual(e["reference"]["pass"], 1)
        p2, p3 = e["passes"]
        for c, name in enumerate(merge.NAMES):
            self.assertAlmostEqual(p2["fit"][name]["a"], 1.03, delta=0.015)
            self.assertAlmostEqual(p3["fit"][name]["a"], 1.05, delta=0.02)
        self.assertAlmostEqual(p3["fit"]["red"]["clip"], 32000.0, delta=2000)
        self.assertEqual(p3["fit"]["green"]["clip"], merge.FULL)
        self.assertEqual(p2["fit"]["red"]["clip"], merge.FULL)

    def test_close_to_truth_and_better_than_the_reference(self):
        sl = (slice(300, -300), slice(100, -100))
        for c in (1, 2):  # nothing clips in green and blue
            err = lambda img: np.abs(img[sl + (c,)].astype(float) - self.truth[sl + (c,)]).mean()
            self.assertLess(err(self.merged), 0.75 * err(self.ref))
            self.assertLess(err(self.merged), err(self.ref) * 0.65 + 1)
        # red: clipped pass excluded where clipped, so no sag towards 32000 in the bright part
        bright = self.truth[:, :, 0] > 33500
        sel = np.zeros_like(bright)
        sel[300:-300, 100:-100] = bright[300:-300, 100:-100]
        self.assertGreater(sel.sum(), 2000)
        self.assertLess(np.abs(self.merged[:, :, 0][sel].astype(float) - self.truth[:, :, 0][sel]).mean(), 400)

    def test_light_gain(self):
        st = self.entries[0]["stats"]
        self.assertAlmostEqual(st["light_gain"]["green"], 12 / 2, delta=0.3)   # (2 + 4 + 6) / 2 over almost all pixels
        self.assertLess(st["light_gain"]["red"], st["light_gain"]["green"] - 0.2)   # the long pass drops out in the bright part
        self.assertAlmostEqual(st["noise"]["green"]["predicted_ratio"], 1 / np.sqrt(6.0), delta=0.02)
        self.assertLess(st["noise"]["green"]["ratio"], 0.9)
        self.assertEqual(st["noise"]["green"]["passes"], 3)
        sh = st["share"]["red"]
        self.assertGreater(sh["3"], 0.15)
        self.assertGreater(sh["2"], 0.05)  # clipped part of the red: reference and the middle pass

    def test_equal_exposures_average(self):
        rng = np.random.default_rng(5)
        a = pass_n(self.scene, rng, sd=300.0, moving=False)
        b = pass_n(self.scene, rng, sd=300.0, moving=False)
        out = Path(self.tmp.name) / "eq"
        process([rec_n(1, a, 2), rec_n(2, b, 2)], out, log=lambda *x: None)
        m = np.fromfile(out / "merged.raw", "<u2").reshape(N_LINES, N_WIDTH, 3)
        mid = (slice(250, -250), slice(50, -50))
        want = (a.astype(float) + b.astype(float)) / 2
        self.assertLess(np.abs(m[mid].astype(float) - want[mid]).mean(), 3)

    def test_two_frames_two_outputs(self):
        rng = np.random.default_rng(6)
        recs = []
        for k, frame in enumerate((1, 1, 2, 2)):
            recs.append(rec_n(k + 1, pass_n(self.scene, rng, 1.0 + 0.02 * (k % 2), moving=bool(k % 2)), 2 + 2 * (k % 2),
                              backward=False, frame=frame))
        recs.append(rec_n(5, pass_n(self.scene, rng, moving=False), 2, frame=3))  # a frame with one pass
        out = Path(self.tmp.name) / "two"
        entries = process(recs, out, log=lambda *x: None)
        self.assertEqual([e["frame"] for e in entries], [1, 2, 3])
        for f in (1, 2, 3):
            self.assertTrue((out / ("merged-%d.raw" % f)).exists())
        self.assertFalse((out / "merged.raw").exists())
        meta = json.loads((out / "merged.json").read_text())
        self.assertEqual([e["frame"] for e in meta["frames"]], [1, 2, 3])
        self.assertTrue(entries[2]["reference_only"])
        self.assertFalse(entries[0]["reference_only"])
        only = np.fromfile(out / "merged-3.raw", "<u2").reshape(N_LINES, N_WIDTH, 3)
        self.assertTrue((only == recs[4]["raw"]).all())

    def test_pass_that_cannot_be_aligned_is_dropped(self):
        rng = np.random.default_rng(8)
        junk = rng.integers(0, 40000, (N_LINES, N_WIDTH, 3)).astype(np.uint16)
        recs = [rec_n(1, self.ref, 2), rec_n(2, junk, 4), rec_n(3, self.long, 6)]
        out = Path(self.tmp.name) / "drop"
        msgs = []
        entries = process(recs, out, log=msgs.append)
        e = entries[0]
        self.assertEqual([d["pass"] for d in e["dropped"]], [2])
        self.assertTrue(any("pass 2 dropped" in m for m in msgs))
        self.assertFalse(e["passes"][0]["used"])
        self.assertTrue(e["passes"][1]["used"])
        self.assertAlmostEqual(e["stats"]["light_gain"]["green"], 4.0, delta=0.3)  # (2 + 6) / 2

    def test_open_light_in_the_frame(self):
        """The film's end, or a window without film: every pixel at the top of the scale, no noise to compare with."""
        for name, part, sure, most in (("a side", np.s_[:, :600], np.s_[:, :590], 1.0),  # nothing is taken from a line after such a run (after_overflow)
                                       ("the end", np.s_[-300:], np.s_[-190:], 0.99), ("all of it", np.s_[:], np.s_[:], 1.0)):
            with self.subTest(name):
                rng, scene = np.random.default_rng(5), self.scene.copy()
                scene[part] = 102400  # open light on the table's scale
                recs = [rec_n(1, pass_n(scene, rng, sd=300.0, moving=False), 2), rec_n(2, pass_n(scene, rng, 1.03, -10.0, sd=200.0), 4)]
                merged, entry, _ = merge.join_group(1, recs, log=lambda *a: None)
                self.assertTrue((merged[sure] == 65535).all())
                noise = entry["stats"]["noise"]
                self.assertEqual(len(noise), 0 if name == "all of it" else 3)
                for said in noise.values():
                    self.assertTrue(all(0 < b["ratio"] <= most and b["level"] < 60000 for b in said["bands"]), said["bands"])
                with contextlib.redirect_stdout(io.StringIO()):
                    merge.report(entry)

    def test_a_flat_reference_has_no_ratio(self):
        flat = np.full((N_LINES, N_WIDTH, 3), 20000, np.uint16)
        flat[: N_LINES // 2] = 9000
        merged, entry, _ = merge.join_group(1, [rec_n(1, flat, 2), rec_n(2, flat.copy(), 4)], log=lambda *a: None)
        self.assertTrue(all(b["ratio"] is None for said in entry["stats"]["noise"].values() for b in said["bands"]))
        with contextlib.redirect_stdout(io.StringIO()):
            merge.report(entry)

    def test_sheet(self):
        try:
            import PIL  # noqa: F401
        except ImportError:
            self.skipTest("Pillow is not installed")
        out = Path(self.tmp.name) / "sheet"
        process(self.recs, out, sheet=True, log=lambda *x: None)
        self.assertTrue((out / "compare.png").exists())


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(np is None, "numpy")
class ReadPassesTest(unittest.TestCase):
    def test_sensor_files_beside_the_passes_are_not_passes(self):
        # an ultra-resolution scan frame by frame keeps frame-N-sensor.raw next to frame-N.raw
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for name in ("frame-1.raw", "frame-1-sensor.raw", "frame-2.raw", "frame-2-sensor.raw"):
                (d / name).write_bytes(b"\0" * 12)
            (d / "passes.json").write_text(json.dumps({"passes": [{"exposure": 2.8, "frame": 1}, {"exposure": 1, "frame": 2}]}))
            recs = merge.read_passes(d)
        self.assertEqual([r["path"].name for r in recs], ["frame-1.raw", "frame-2.raw"])
        self.assertEqual([r["exposure"] for r in recs], [2.8, 1])


class LinesWithoutLight(unittest.TestCase):
    """A pass whose first lines had no light yet, over an empty window (a 135i after a turn, issue 46): that is no
    clipping, and the scale is that of the rest of the pass."""

    def test_they_are_not_taken_for_a_pass_that_clips(self):
        rng = np.random.default_rng(6)
        level = np.kron(rng.uniform(100, 14000, (50, 100)), np.ones((8, 8)))  # in pieces as large as the blocks of the fit
        level[:40] = 20000  # the empty window: the brightest tenth of the reference
        short = np.stack([level, level * 0.95, level * 1.1], axis=2)
        long = short * 0.99
        long[:40] = short[:40] * 0.012
        short = (short + rng.normal(0, 30, short.shape)).clip(0).astype(np.uint16)
        long = (long + rng.normal(0, 30, long.shape)).clip(0).astype(np.uint16)
        for c in range(3):
            a, b, _, clip = merge.fit_scale(short, long, np.ones(level.shape, bool), c)
            self.assertEqual(clip, merge.FULL)
            self.assertAlmostEqual(a, 0.99, delta=0.01)


class ClipInTheThinnestPlacesOnly(unittest.TestCase):
    """A long pass that clips in a hundredth of the picture only: the clip level is found all the same."""

    def test_the_clip_level_is_found(self):
        rng = np.random.default_rng(5)
        level = rng.uniform(5000, 30000, (400, 800))
        level[:40, :80] = 47000  # the film base beside the picture: 1 % of the frame
        short = np.stack([level, level * 0.5, level * 0.3], axis=2)
        long = short.copy()
        long[:, :, 0] = np.minimum(long[:, :, 0], 38800)  # red of the long pass is full there
        short = (short + rng.normal(0, 100, short.shape)).astype(np.uint16)
        long = (long + rng.normal(0, 60, long.shape)).astype(np.uint16)
        valid = np.ones(level.shape, bool)
        a, b, _, clip = merge.fit_scale(short, long, valid, 0)
        self.assertAlmostEqual(clip, 38800, delta=400)
        self.assertAlmostEqual(a, 1.0, delta=0.01)
        self.assertEqual(merge.fit_scale(short, long, valid, 1)[3], merge.FULL)  # green does not clip
        fits = [merge.fit_scale(short, long, valid, c) for c in range(3)]
        merged, _ = merge.merge(short, long, valid, fits)
        self.assertAlmostEqual(float(merged[:40, :80, 0].mean()), 47000, delta=150)  # the short pass alone there
