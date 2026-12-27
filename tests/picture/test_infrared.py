"""Dust from an infrared pass (optiscan/picture/infrared.py), on synthetic film."""
import itertools
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from optiscan.picture import infrared

H, W, BLOCK = 1200, 600, 300
SHIFT = (5, 1)  # ir[y + 5, x + 1] belongs to rgb[y, x]
SCRATCH = (620, 1000, 450)  # first line, line after the last, pixel


def make(seed=2):
    rng = np.random.default_rng(seed)
    yy, xx = np.mgrid[0:H, 0:W]
    base = 20000 * (1.2 + 0.4 * np.sin(yy / 90.0) * np.cos(xx / 70.0))
    tint = 1 + 0.05 * np.cos(xx[..., None] / 25.0 + np.array([0, 1, 2]))
    rgb = base[..., None] * np.array([1.0, 0.8, 0.5]) * tint
    rgb = rgb * rng.normal(1, 0.02, rgb.shape)
    rgb[:, 300:] *= 0.4  # a dark edge of the picture, rgb only (and through the crosstalk a little in ir)
    clear = 20000 * (1 + 0.2 * np.cos(np.arange(W) / 200.0))
    ir = clear * (rgb[..., 0] / 20000.0) ** 0.1 * rng.normal(1, 0.01, (H, W))
    specks = []
    for b in range(H // BLOCK):  # a dozen in every block, off the edge and the block borders
        while sum(1 for y, _ in specks if y // BLOCK == b) < 12:
            y, x = rng.integers(b * BLOCK + 30, (b + 1) * BLOCK - 30), rng.integers(20, 280) if rng.random() < 0.5 else rng.integers(330, 580)
            if all((y - y2) ** 2 + (x - x2) ** 2 > 400 for y2, x2 in specks) and abs(x - SCRATCH[2]) > 15:
                specks.append((y, x))
    dust = np.zeros((H, W), bool)
    for y, x in specks:
        dust |= (yy - y) ** 2 + (xx - x) ** 2 <= 9
    dust[SCRATCH[0]:SCRATCH[1], SCRATCH[2]] = True
    rgb[dust] *= 0.3
    ir[dust] *= 0.4
    ir = np.roll(ir, SHIFT, axis=(0, 1))
    return rgb, ir, specks, dust


class Infrared(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rgb, cls.ir, cls.specks, cls.dust = make()
        cls.ir_a, cls.shifts = infrared.aligned(cls.ir, cls.rgb, block=BLOCK)
        cls.t = infrared.transmission(cls.ir_a, cls.rgb)
        cls.mask = infrared.dust_mask(cls.t)

    def test_clear_level_follows_the_light_across(self):
        level = infrared.clear_level(self.ir)
        self.assertEqual(level.shape, (W,))
        expect = 1 + 0.2 * np.cos(np.arange(W) / 200.0)
        self.assertLess(np.abs(level[5:280] / level[5:280].mean() - expect[5:280] / expect[5:280].mean()).max(), 0.15)

    def test_shift_found_in_every_block(self):
        self.assertTrue((self.shifts == SHIFT).all(), self.shifts)

    def test_a_block_without_dust_takes_its_neighbours_shift(self):
        rgb, ir = self.rgb.copy(), self.ir.copy()
        rgb[300:600] = rgb[300:600].mean()
        ir[300:600] = ir[300:600].mean()
        _, shifts = infrared.aligned(ir, rgb, block=BLOCK)
        self.assertTrue((shifts == SHIFT).all(), shifts)

    def test_specks_and_scratch_in_mask(self):
        for y, x in self.specks:
            self.assertEqual(self.mask[y, x], 255, (y, x))
        self.assertTrue((self.mask[SCRATCH[0] + 5:SCRATCH[1] - 5, SCRATCH[2]] == 255).all())

    def test_clean_picture_detail_is_not(self):
        self.assertEqual(self.mask[:, 280:320][~infrared._dilate(self.dust.astype(np.uint8), 5)[:, 280:320].astype(bool)].sum(), 0)
        near = infrared._dilate(self.dust.astype(np.uint8), 6).astype(bool)
        self.assertLess((self.mask[~near] > 0).mean(), 1e-3)

    def test_fit_does_not_learn_the_dust(self):
        self.assertLess(self.t[self.dust].mean(), 0.6)
        self.assertAlmostEqual(float(np.median(self.t[~self.dust])), 1.0, delta=0.03)

    def test_hysteresis_needs_a_sure_place(self):
        t = np.ones((20, 40))
        t[5, 5:15] = 0.95          # maybe only
        t[10, 5:15] = 0.95
        t[10, 5] = 0.5             # one sure pixel
        m = infrared.dust_mask(t, grow=0)
        self.assertEqual(m[10, 5], 255)
        self.assertTrue((m[10, 6:15] == 128).all())
        self.assertTrue((m[5] == 0).all())

    def test_the_holder_round_the_film_is_not_dust(self):
        ir = self.ir.copy()
        ir[:40] = ir[-40:] = 400        # the holder: about 2 % of the clear level
        ir[:, :30] = 400
        area = infrared.film_area(ir)
        self.assertFalse(area[:40].any() or area[-40:].any() or area[:, :30].any())
        self.assertGreater(area.mean(), 0.8)
        mask = infrared.dust_mask(infrared.transmission(ir, area=area))
        near = infrared._dilate(area.astype(np.uint8), 1).astype(bool)   # a place is grown by a pixel
        self.assertEqual(mask[~near].sum(), 0)
        inside = [(y + SHIFT[0], x + SHIFT[1]) for y, x in self.specks if area[y + SHIFT[0], x + SHIFT[1]]]
        self.assertGreater(len(inside), 30)
        for y, x in inside:             # the infrared alone, not laid on the colour: specks where it has them
            self.assertEqual(mask[y, x], 255, (y, x))

    def test_a_defect_wider_than_the_local_box_is_marked_all_over(self):
        # the plain mean of 31 pixels took the middle of anything wider for clean film: a strip of 60 x 200 had a
        # fifth of its pixels in the mask (code review of 2026-12-18)
        rng = np.random.default_rng(5)
        ir = 30000 * rng.normal(1, 0.008, (600, 500))
        ir[:30] = ir[-30:] = 600                      # the holder
        strip, disc = np.zeros(ir.shape, bool), np.zeros(ir.shape, bool)
        strip[150:350, 100:160] = True
        yy, xx = np.mgrid[0:600, 0:500]
        disc |= (yy - 420) ** 2 + (xx - 350) ** 2 <= 40 ** 2
        ir[strip | disc] *= 0.3
        ir[200:204, 400:404] *= 0.3                   # and a speck, as before
        area = infrared.film_area(ir)
        mask = infrared.dust_mask(infrared.transmission(ir, area=area)) > 0
        self.assertGreater(mask[strip].mean(), 0.999)
        self.assertGreater(mask[disc].mean(), 0.999)
        self.assertTrue(mask[200:204, 400:404].all())
        grown = infrared._dilate((strip | disc).astype(np.uint8), 2).astype(bool)
        grown[198:206, 398:406] = True
        self.assertEqual(mask[~grown].sum(), 0)       # and nothing beside them
        old = infrared.dust_mask(infrared.transmission(ir, area=area, wide=0)) > 0   # the plain mean: the rim only
        self.assertFalse(old[240:260, 125:135].any())
        self.assertLess(old[strip].mean(), 0.7)

    def test_a_defect_wider_than_the_wide_box_keeps_its_rim(self):
        ir = np.full((700, 700), 30000.0)
        ir[150:550, 150:550] *= 0.3                   # 400 pixels: no clean film within reach of its middle
        mask = infrared.dust_mask(infrared.transmission(ir)) > 0
        self.assertTrue(mask[150:550, 150:160].all() and mask[150:160, 150:550].all())
        self.assertFalse(mask[340:360, 340:360].any())  # known: the middle is left, as it was before

    def test_in_bands_the_mask_is_that_of_the_whole_picture(self):
        ir = self.ir_a.copy()
        ir[:40] = ir[-40:] = 400
        ir[500:700, 100:160] *= 0.3                   # a wide strip across the borders of the bands
        ir[90:99, 200:400] *= 0.5                     # and a hair along one
        channels = [self.rgb[..., c] for c in range(3)]
        for wide in (127, 0):
            whole = infrared.dust_mask(infrared.transmission(ir, self.rgb, area=infrared.film_area(ir), wide=wide))
            self.assertGreater((whole > 0).sum(), 5000)
            for band in (None, 8, 96, 400):
                np.testing.assert_array_equal(infrared.mask_in_bands(ir, channels, band=band, wide=wide), whole, str(band))
        whole = infrared.dust_mask(infrared.transmission(ir, area=infrared.film_area(ir)))
        np.testing.assert_array_equal(infrared.mask_in_bands(ir, band=96), whole)  # without the colour

    def test_dilate_in_blocks_of_lines(self):
        rng = np.random.default_rng(3)
        a = (rng.random((70, 40)) > 0.97).astype(np.uint8) * 255
        for n in (0, 1, 3):
            for block in (1, 2, 16, 512):
                np.testing.assert_array_equal(infrared._dilate_rows(a.copy(), n, block), infrared._dilate(a, n))

    def test_places(self):
        found = infrared.places(self.mask)
        for y, x in self.specks:
            self.assertTrue(any(abs(p["y"] - y) < 3 and abs(p["x"] - x) < 3 for p in found), (y, x))
        self.assertTrue(all(p["pixels"] >= 3 and p["r"] > 0 for p in found))
        self.assertEqual(infrared.places(np.zeros((9, 9), np.uint8)), [])


class Stored(unittest.TestCase):
    """The stored infrared picture: infrared.raw beside pass.raw, made from the lines of a Toggle pass."""

    SHIFT, LATE, PAIRS, WIDTH = (24, 12, 0), 1, 90, 40

    def toggle(self):
        rng = np.random.default_rng(5)
        picture = rng.integers(40000, 50000, (self.PAIRS, self.WIDTH)).astype("<u2")  # the infrared on the lines of the picture
        picture[30:33, 10:13] = 9000
        lines = np.zeros((2 * self.PAIRS, self.WIDTH, 3), "<u2")
        lines[1::2] = rng.integers(1000, 60000, (self.PAIRS, self.WIDTH, 3))
        for c, s in enumerate(self.SHIFT):  # the chip leaves the three rows where the sensor has them
            lines[2 * (s + self.LATE)::2, :, c] = picture[:self.PAIRS - s - self.LATE]
        return lines, picture

    def test_the_shift_is_that_of_the_frames(self):
        from optiscan.film import frames
        self.assertEqual(infrared.SHIFT, frames.SHIFT)

    def test_a_toggle_pass_gives_the_colour_lines_as_they_came_and_infrared_on_the_lines_of_the_picture(self):
        lines, picture = self.toggle()
        colour, infra = infrared.toggle_split(lines, self.SHIFT, self.LATE)
        np.testing.assert_array_equal(colour, lines[1::2])
        self.assertEqual((infra.shape, infra.dtype), ((self.PAIRS, self.WIDTH), np.dtype("<u2")))
        whole = self.PAIRS - max(self.SHIFT) - self.LATE  # below that every row has its line
        np.testing.assert_array_equal(infra[:whole], picture[:whole])
        self.assertTrue((infra[whole:] > 0).all())  # the end of the pass holds the last lines

    def test_written_in_blocks_it_is_the_same_and_opens_only_at_the_size_of_the_pass(self):
        import tempfile
        from pathlib import Path
        lines, _ = self.toggle()
        colour, infra = infrared.toggle_split(lines[:-1], self.SHIFT, self.LATE)  # an odd line at the end is dropped
        self.assertEqual(len(colour), self.PAIRS - 1)
        colour, infra = infrared.toggle_split(lines, self.SHIFT, self.LATE)
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(infrared.write_toggle(lines, t, self.SHIFT, self.LATE, block=7), self.PAIRS)
            self.assertEqual((Path(t) / "pass.raw").read_bytes(), colour.tobytes())
            np.testing.assert_array_equal(infrared.stored(t, self.WIDTH, self.PAIRS), infra)
            self.assertIsNone(infrared.stored(t, self.WIDTH, self.PAIRS + 1))
            self.assertIsNone(infrared.stored(Path(t) / "none", self.WIDTH, self.PAIRS))

    def test_a_toggle_pass_is_laid_across_by_the_holders_edges(self):
        x = np.arange(1024, dtype=np.float64)

        def line(left, right, film):
            return film * np.clip((x - left) / 2 + 0.5, 0, 1) * np.clip((right - x) / 2 + 0.5, 0, 1) + 300

        lines = np.empty((2400, 1024, 3), "<u2")                         # infrared and colour lines in turn
        lines[0::2], lines[1::2] = line(200.0, 800.0, 52000)[None, :, None], line(199.4, 801.6, 20000)[None, :, None]
        with tempfile.TemporaryDirectory() as t:
            infrared.write_toggle(lines, t, (0, 0, 0), 0)
            kept = json.loads((Path(t) / "infrared.json").read_text())["across"]
            self.assertAlmostEqual(kept[1][1], 1.6, delta=0.1)
            colour = np.memmap(Path(t) / "pass.raw", dtype="<u2", mode="r").reshape(-1, 1024, 3)
            after = infrared.across_shifts(infrared.stored(t, 1024, 1200), colour)
            self.assertLess(max(abs(after[0][1]), abs(after[1][1])), 0.1)
            del colour  # mapped: Windows would not remove the folder
            self.assertIsNone(infrared.lay_across(Path(t) / "none", 1024))

    def test_the_mask_of_a_window_has_the_specks_of_the_window(self):
        rgb, ir, specks, dust = make()
        ir = np.roll(ir, (-SHIFT[0], -SHIFT[1]), axis=(0, 1))  # stored: already on the lines of the picture
        window = (300, 900, 100, 500)
        mask = infrared.window_mask(rgb.astype("<u2"), ir.astype("<u2"), window, shift=(0, 0, 0))
        self.assertEqual(mask.shape, (600, 400))
        inside = [(y, x) for y, x in specks if 300 <= y < 900 and 100 <= x < 500]
        self.assertGreater(len(inside), 5)
        for y, x in inside:
            self.assertTrue(mask[y - 300, x - 100], (y, x))
        self.assertLess((mask > 0).sum(), 3 * dust[300:900, 100:500].sum() + 200)


class SecondLook(unittest.TestCase):
    """Small dust, too pale in the soft infrared for the levels, is asked after where the colours show a small dark spot."""

    LINES, WIDTH = 900, 500

    @staticmethod
    def soft(held, ky=1.0, kx=1.0):
        """Light held back as the infrared picture draws it: about 8 lines by 10 pixels wide at half its height, at 3600."""
        for axis, wide in ((0, 8 * ky), (1, 10 * kx)):
            x = np.arange(-int(2 * wide), int(2 * wide) + 1)
            bell = np.exp(-4 * np.log(2) * (x / wide) ** 2)
            held = np.apply_along_axis(np.convolve, axis, held, bell / bell.sum(), "same")
        return held

    def film(self, ky=1.0, kx=1.0, seed=7, show=0.8):
        """(colour, infrared, places of small dust, places of small dark spots of the picture)."""
        h, w = int(self.LINES * ky), int(self.WIDTH * kx)
        rng = np.random.default_rng(seed)
        yy, xx = np.mgrid[0:h, 0:w]
        held, drawn, dust, spots = np.zeros((h, w)), np.zeros((h, w)), [], []
        cells = [(y, x) for y in range(60, self.LINES - 50, 60) for x in range(60, self.WIDTH - 50, 60)]
        for k, i in enumerate(rng.permutation(len(cells))[:60]):
            y, x = int(cells[i][0] * ky), int(cells[i][1] * kx)
            (dust if k % 2 else spots).append((y, x))
            to = held if k % 2 else drawn
            to[((yy - y) / ky) ** 2 + ((xx - x) / kx) ** 2 <= 2.2 ** 2] = 0.55
        rgb = 20000 * (1 + 0.3 * np.sin(yy / 90 / ky)[..., None]) * np.array([1, 0.6, 0.4]) * ((1 - held) * (1 - drawn))[..., None]
        rgb = rgb * rng.normal(1, 0.03, rgb.shape)
        ir = 46000 * (1 - show * self.soft(held, ky, kx)) * rng.normal(1, 0.008, (h, w))
        return rgb.astype("<u2"), ir.astype("<u2"), dust, spots

    @staticmethod
    def hit(mask, places, by=3):
        return sum(bool(mask[y - by:y + by + 1, x - by:x + by + 1].any()) for y, x in places)

    def look(self, rgb, ir, faint, **more):
        return infrared.mask_in_bands(ir, [rgb[..., c] for c in range(3)], faint=faint, **more)

    def test_small_dust_is_found_and_a_small_spot_of_the_picture_is_not(self):
        for ky, kx in ((1.0, 1.0), (0.5, 1.0), (2.0, 2.0)):  # scans at 3600, 1800 and 7200
            with self.subTest(lines=ky, pixels=kx):
                rgb, ir, dust, spots = self.film(ky, kx)
                self.assertLess(self.hit(self.look(rgb, ir, None), dust), 0.3 * len(dust))
                mask = self.look(rgb, ir, (ky, kx))
                self.assertGreaterEqual(self.hit(mask, dust), 0.9 * len(dust))
                self.assertEqual(self.hit(mask, spots), 0)
                self.assertLessEqual(len(infrared.places(mask)), len(dust) + 1)

    def test_the_mark_covers_the_speck_and_not_the_wide_shadow_it_has_in_the_infrared(self):
        rgb, ir, dust, _ = self.film()
        found = infrared.shapes(self.look(rgb, ir, (1.0, 1.0)) == 64)
        self.assertGreater(len(found), 0.7 * len(dust))
        self.assertTrue(all(len(s["points"]) == 1 and 4 < s["r"] < 9 for s in found), found)

    def test_the_same_in_bands_and_with_the_first_look_unchanged(self):
        rgb, ir, _, _ = self.film()
        ir[300:306, 200:207] = 9000  # a large speck for the first look
        rgb[300:306, 200:207] = 900
        whole, first = self.look(rgb, ir, (1.0, 1.0)), self.look(rgb, ir, None)
        for band in (64, 200, 1000):
            np.testing.assert_array_equal(self.look(rgb, ir, (1.0, 1.0), band=band), whole, str(band))
        self.assertTrue(first[303, 203])
        np.testing.assert_array_equal(whole[first > 0], first[first > 0])
        self.assertEqual(set(np.unique(whole[first == 0])), {0, 64})

    def test_a_film_whose_picture_shows_in_the_infrared_gets_no_marks_of_it(self):
        """Silver, or a dye that holds the infrared back: every detail is dark in both, and only as dark as the picture."""
        rgb, _, dust, spots = self.film(show=0)
        shown = np.log(rgb[..., 1].astype(float) + 1)
        shown = self.soft(shown - shown.mean())[20:-20, 20:-20]
        noise = np.random.default_rng(1).normal(1, 0.008, shown.shape)
        for share in (0.05, 0.1, 0.2):
            ir = (46000 * np.exp(share * shown) * noise).astype("<u2")
            mask = self.look(rgb[20:-20, 20:-20], ir, (1.0, 1.0)) == 64
            self.assertLessEqual(self.hit(mask, [(y - 20, x - 20) for y, x in dust + spots]), 3, share)

    def test_the_first_look_is_the_same_where_its_level_hangs_on_far_lines(self):
        """The bright rim of a film and a wide dark band: the level of the first look reaches further than a band is read."""
        rgb, ir, _, _ = self.film()
        ir = ir.astype(float)
        ir[200:212] *= 1.25
        ir[212:240] *= 0.3
        ir *= (1 - 0.12 * np.abs(np.sin(np.arange(len(ir)) / 45.0)))[:, None]
        ir = np.clip(ir, 0, 65535).astype("<u2")
        for band in (96, 192):
            first, both = (self.look(rgb, ir, f, band=band) for f in (None, (1.0, 1.0)))
            np.testing.assert_array_equal(np.where(both == 64, 0, both), first, str(band))

    def spot(self, dark, pale, long=1, shape=None):
        """The mask values around one spot on grainless even film: `dark` of the colours held back over 4 x 4*`long` pixels, and
        `pale` times what a speck there would show in the infrared, or a picture `shape` of its own."""
        held = np.zeros((400, 400))
        held[198:202, 200 - 2 * long:200 + 2 * long] = dark
        rng = np.random.default_rng(3)
        rgb = 20000 * (1 - held)[..., None] * rng.normal(1, 0.01, (400, 400, 3))
        ir = 46000 * (1 - (pale * self.soft(held) if shape is None else shape)) * rng.normal(1, 0.002, (400, 400))
        return set(np.unique(self.look(rgb.astype("<u2"), ir.astype("<u2"), (1.0, 1.0))[185:216, 170:231]))

    def test_each_condition_by_itself(self):
        self.assertIn(64, self.spot(0.4, 0.9))
        self.assertNotIn(64, self.spot(0.4, 0.3))            # of the right form, but too little of it
        self.assertNotIn(64, self.spot(0.12, 0.9))           # hardly darker than the film
        beside = np.zeros((400, 400))
        beside[198:202, 206:210] = 0.4
        with mock.patch.object(infrared, "FAINT_FOUND", 0.05):
            self.assertIn(64, self.spot(0.4, 0.3))
            self.assertNotIn(64, self.spot(0.4, 0.3, long=7))  # a line, not a speck
            self.assertNotIn(64, self.spot(0.4, 0, shape=0.6 * self.soft(beside)))  # something pale there, of another form

    def test_a_spot_beside_a_mark_of_the_first_look_is_left_to_it(self):
        mask = np.zeros((60, 60), np.uint8)
        mask[20:24, 20:24] = 255
        run = lambda y, x: (y, x, np.array([y]), np.array([x - 1]), np.array([x + 2]))  # noqa: E731
        got = infrared._with_faint(mask, [run(22, 27), run(22, 40), run(22, 44)], (1.0, 1.0))
        self.assertEqual([int(got[22, x]) for x in (27, 40, 44)], [0, 64, 64])  # and two specks side by side are both kept

    def test_nothing_to_ask_after(self):
        rgb, ir, _, _ = self.film()
        flat = np.full_like(rgb, 20000)
        self.assertFalse((self.look(flat, ir, (1.0, 1.0)) == 64).any())             # no speck in the colours
        np.testing.assert_array_equal(infrared.mask_in_bands(ir, faint=(1.0, 1.0)), infrared.mask_in_bands(ir))  # no colours
        self.look(rgb[:20], ir[:20], (1.0, 1.0))                                      # a piece smaller than what is looked at around a speck

    def test_a_window_of_a_scan_asks_for_it(self):
        rgb, ir, dust, _ = self.film()
        window = (40, 860, 40, 460)
        plain, both = (infrared.window_mask(rgb, ir, window, shift=(0, 0, 0), faint=f) for f in (None, (1.0, 1.0)))
        at = [(y - 40, x - 40) for y, x in dust if 50 <= y < 850 and 50 <= x < 450]
        self.assertGreater(self.hit(both, at), self.hit(plain, at) + 0.7 * len(at))


class SensorColumns(unittest.TestCase):
    """What a fault of the sensor draws along the infrared of a frame is no scratch of the film (infrared.sensor_columns)."""

    LINES, WIDTH = 1600, 400

    def film(self):
        rng = np.random.default_rng(5)
        ir = 46000 * (1 + rng.normal(0, 0.008, (self.LINES, self.WIDTH)))
        for _ in range(25):
            y, x = int(rng.integers(20, self.LINES - 20)), int(rng.integers(20, self.WIDTH - 20))
            ir[y - 3:y + 3, x - 3:x + 3] *= 0.5
        return ir.astype("<u2"), rng

    def mask(self, ir):
        rgb = np.full((self.LINES, self.WIDTH, 3), 20000, "<u2")
        return infrared.window_mask(rgb, ir, (0, self.LINES, 0, self.WIDTH), shift=(0, 0, 0)) > 0

    def test_dirt_and_bad_pixels_are_no_scratch(self):
        clean, rng = self.film()
        self.assertEqual(infrared.sensor_columns(clean), [])
        without = self.mask(clean)
        noise = 1 + rng.normal(0, 0.08, (self.LINES, 1))
        for name, wide, factor in (("dirt", 3, 0.92), ("wide dirt", 9, 0.9), ("dead in one colour", 1, 0.667), ("flickers", 1, noise)):
            with self.subTest(name):
                ir = clean.copy()
                ir[:, 200:200 + wide] = np.clip(ir[:, 200:200 + wide] * factor, 0, 65535)
                self.assertEqual(infrared.sensor_columns(ir), [(200, 200 + wide)])
                before = ir.copy()
                mask = self.mask(ir)
                self.assertTrue(np.array_equal(ir, before))  # the picture of the scan is not touched
                self.assertLess(mask[:, 195:215].mean(), without[:, 195:215].mean() + 0.02)
                self.assertTrue(np.array_equal(mask[:, :150], without[:, :150]))

    def test_a_scratch_along_the_film_stays_a_scratch(self):
        """The one of an owner's strips (issue 5): 12 pixels wide, 11 % dark, wandering 6 pixels in a frame."""
        ir, _ = self.film()
        for y in range(self.LINES):
            x = 200 + round(6 * y / self.LINES)
            ir[y, x:x + 12] = ir[y, x:x + 12] * 0.89
        self.assertEqual(infrared.sensor_columns(ir), [])
        self.assertGreater(self.mask(ir)[:, 200:220].any(axis=1).mean(), 0.95)

    def test_a_short_piece_and_the_side_of_the_holder_are_left_alone(self):
        ir, _ = self.film()
        ir[:, :12] = ir[:, :12] * 0.3  # up to the side of the window: the holder, not a pixel
        self.assertEqual(infrared.sensor_columns(ir), [])
        ir[:, 200] = ir[:, 200] * 0.5
        self.assertEqual(infrared.sensor_columns(ir[:700]), [])


class Shapes(unittest.TestCase):
    """infrared.shapes: what a brush would paint over each defect."""

    @staticmethod
    def painted(shapes, size):
        from PIL import Image, ImageDraw
        picture = Image.new("L", (size[1], size[0]), 0)
        draw = ImageDraw.Draw(picture)
        for s in shapes:
            r, points = s["r"], [(x + 0.5, y + 0.5) for x, y in s["points"]]
            if len(points) > 1:
                draw.line(points, fill=255, width=round(2 * r))
            for x, y in points:
                draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
        return np.asarray(picture) > 0

    def test_a_speck_is_a_point_and_a_hair_a_line_along_it(self):
        mask = np.zeros((200, 300), np.uint8)
        mask[40:46, 50:56] = 255                      # a speck
        for i in range(120):                          # a hair, three pixels wide, slanting
            mask[100 + i // 3:103 + i // 3, 60 + i] = 255
        speck, hair = sorted(infrared.shapes(mask, pad=2.0), key=lambda s: s["pixels"])
        self.assertEqual(len(speck["points"]), 1)
        self.assertAlmostEqual(speck["points"][0][0], 52.5, delta=0.01)
        self.assertAlmostEqual(speck["points"][0][1], 42.5, delta=0.01)
        self.assertLess(speck["r"], 7.5)
        self.assertGreater(len(hair["points"]), 5)
        self.assertLess(hair["r"], 6)                 # half its width and the pad, not half its length
        self.assertFalse((mask > 0)[~self.painted([speck, hair], mask.shape)].any())

    def test_a_hair_that_folds_back_is_cut_into_lines(self):
        mask = np.zeros((300, 300), np.uint8)
        mask[50:250, 60:63] = 255
        mask[50:250, 160:163] = 255
        mask[248:251, 60:163] = 255                   # a U
        shapes = infrared.shapes(mask, pad=2.0)
        self.assertGreater(len(shapes), 1)
        painted = self.painted(shapes, mask.shape)
        self.assertFalse((mask > 0)[~painted].any())
        self.assertLess(painted.sum(), 8 * (mask > 0).sum())  # along the hair, not a disc over the whole U

    def test_a_scratch_along_the_film_stays_narrow_where_it_touches_something_wide(self):
        """As one line with a spur it became one brush of 135 pixels over the whole frame (issue 5, 2026-12-23)."""
        mask = np.zeros((4000, 700), np.uint8)
        mask[:, 400:406] = 255
        mask[3990:, 100:600] = 255                    # the end of the film, across the frame
        shapes = infrared.shapes(mask)
        self.assertLess(max(s["r"] for s in shapes), 20)
        self.assertGreater(((mask > 0) & self.painted(shapes, mask.shape)).sum() / (mask > 0).sum(), 0.99)

    def test_nothing_gives_nothing_and_small_places_are_left_out(self):
        mask = np.zeros((20, 20), np.uint8)
        self.assertEqual(infrared.shapes(mask), [])
        mask[5, 5] = 255
        self.assertEqual(infrared.shapes(mask, min_pixels=3), [])


class ByTheDust(unittest.TestCase):
    """The infrared laid on the colour by the dust in both, with no bar of a holder in sight (a panorama holder)."""

    @staticmethod
    def film(late=120, drift=0.0, dust=60, seed=5, lines=2400, width=512, way=None, own=()):
        """(infrared, colour as the scanner sends it with red 24 lines late) of one stretch of film. `way(y, x)`: the (lines, pixels)
        a speck of the infrared lies off besides; `own`: specks (line, pixel) only the infrared has."""
        rng = np.random.default_rng(seed)
        ys, xs = rng.integers(40, lines - 40, dust), rng.integers(20, width - 20, dust)
        yy, xx = np.mgrid[0:lines, 0:width]
        picture = 15000 * (1.3 + 0.5 * np.sin(yy / 40.0) * np.cos(xx / 30.0)) * np.where((xx // 90 + yy // 170) % 2, 1.0, 0.5)
        ir = np.full((lines, width), 45000.0)
        for y, x in zip(ys, xs):
            picture[y:y + 5, x:x + 5] *= 0.5
            at = int(round(y + late + drift * y))
            more, aside = way(y, x) if way else (0, 0)
            at, xi = int(round(at + more)), int(round(x + aside))
            ir[max(0, at):max(0, at + 5), max(0, xi):max(0, xi + 5)] *= 0.7
        for y, x in own:
            ir[y:y + 5, x:x + 5] *= 0.4
        ir[:, 200:206] *= 0.9                          # a scratch along the film tells nothing of the lines
        picture[:, 200:206] *= 0.6
        colour = np.zeros((lines, width, 3))
        for c, s in enumerate((24, 12, 0)):
            colour[s:, :, c] = picture[:lines - s]
        grain = lambda a: np.clip(a * rng.normal(1, 0.02, a.shape), 0, 65535).astype(np.uint16)  # noqa: E731
        return grain(ir), grain(colour)

    def test_found_with_the_drift_of_the_film(self):
        place = infrared.dust_place(*self.film(late=110, drift=0.005), red=24)
        for y in (200, 1200, 2200):
            self.assertAlmostEqual(place["late"][0] + place["late"][1] * y, 110 + 0.005 * y, delta=2)
        self.assertLess(max(abs(d) for _, d in place["shifts"]), 1.5)

    def test_another_frames_dust_and_clean_film_are_not_believed(self):
        ir, colour = self.film()
        self.assertIsNone(infrared.dust_place(self.film(seed=6)[0], colour, red=24))
        self.assertIsNone(infrared.dust_place(self.film(dust=0)[0], colour, red=24))
        self.assertIsNone(infrared.dust_place(ir[:900], colour[:900], red=24))  # too short to look 400 lines either way

    def test_a_few_specks_that_happen_to_fit_are_not_believed(self):
        _, colour = self.film()
        rng = np.random.default_rng(5)
        ys, xs = rng.integers(40, 2360, 60), rng.integers(20, 492, 60)       # the dust of that picture
        for own in ([(ys[7] - 250, xs[7])], [(ys[7] - 250, xs[7]), (ys[9] - 250, xs[9])], [(700, 90)], [(700, 90), (1500, 300), (2100, 400)]):
            own = [(int(y), int(x)) for y, x in own if y > 0]
            self.assertIsNone(infrared.dust_place(self.film(dust=0, own=own)[0], colour, red=24), own)

    def off_by(self, way, seed, **more):
        """How far each speck of a film lies off the picture once laid: (lines, pixels), at most and in the middle of them."""
        ir, colour = self.film(seed=seed, way=way, **more)
        place = infrared.dust_place(ir, colour, red=24)
        mark = np.zeros(ir.shape, np.uint16)
        rng, dust = np.random.default_rng(seed), more.get("dust", 60)
        lines, width = ir.shape
        ys, xs = rng.integers(40, lines - 40, dust), rng.integers(20, width - 20, dust)
        for i, (y, x) in enumerate(zip(ys, xs), 1):
            down, aside = way(y, x)
            at, xi = int(round(y + 120 + down)), int(round(x + aside))
            if 0 <= at < lines - 5 and 0 <= xi < width - 5:
                mark[at:at + 5, xi:xi + 5] = i
        laid = infrared.moved_along(mark, place["late"], place["path"])
        on = np.nonzero(laid)
        which = laid[on]
        many = np.maximum(np.bincount(which, minlength=dust + 1), 1)
        middle = [np.bincount(which, weights=v, minlength=dust + 1) / many for v in on]
        there = np.unique(which)
        self.assertGreater(len(there), 0.7 * dust)
        return place, np.stack([np.abs(m[there] - (v[there - 1] + 2)) for m, v in zip(middle, (ys, xs))], axis=1)

    def test_the_dust_is_followed_where_the_holder_moves_unevenly(self):
        place, off = self.off_by(lambda y, x: (6 * np.sin(y / 500), 0), 5, dust=90, lines=3600)
        self.assertLess(np.percentile(off[:, 0], 90), 2.5)
        self.assertFalse(place["path"]["aside"].any())
        self.assertGreater(max(np.abs(v).max() for v in place["path"]["late"]), 3)

    def test_a_picture_that_swung_aside_after_a_turn_is_followed(self):
        """The first frame after a turn on an owner's 135i: 46 pixels aside and half a degree round, then back (issue 26)."""
        def way(y, x):
            much = float(np.interp(y, [0, 1500, 2100], [1, 1, 0]))
            return much * (x - 256) * 0.008, 46 * much

        place, off = self.off_by(way, 8, dust=220, lines=5000)
        self.assertGreater(np.abs(place["path"]["aside"]).max(), 40)
        self.assertLess(max(np.median(off, axis=0)), 2)
        self.assertLess(np.percentile(off[:, 0], 90), 4)
        self.assertLess(np.percentile(off[:, 1], 90), 8)      # where it swings back the pieces are longer than the swing is even

    def test_a_piece_without_common_dust_does_not_turn_the_frame(self):
        for seed in range(6):
            rng = np.random.default_rng(100 + seed)
            _, colour = self.film(seed=seed, dust=90, lines=3600)
            ir, _ = self.film(seed=seed, dust=90, lines=3600)
            ir[2400 + 120:] = rng.normal(45000, 900, ir[2400 + 120:].shape).astype(np.uint16)
            for y, x in zip(rng.integers(2540, 3590, 40), rng.integers(20, 490, 40)):
                ir[y:y + 5, x:x + 5] = 30000                              # dust of its own
            place = infrared.dust_place(ir, colour, red=24)
            for y in (300, 1800, 3300):
                more = np.interp(y, place["path"]["lines"], place["path"]["late"][0]) if place["path"] else 0
                self.assertAlmostEqual(place["late"][0] + place["late"][1] * y + more, 120, delta=4, msg=f"seed {seed}, line {y}")

    def test_a_frame_with_little_dust_is_found_near_the_others(self):
        from app.scanning import joins

        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            for n in (1, 2):
                ir, colour = self.film(late=118 + 4 * n, seed=n)
                ir.tofile(out / (joins.INFRARED_PART % n))
                colour.tofile(out / f"part-{n}.raw")
            real, asked = infrared.dust_place, []

            def place(infra, colour, red=0, reach=400):  # not sure of frame 2 over the whole reach
                asked.append(reach)
                return None if len(asked) == 2 else real(infra, colour, red, reach)

            with mock.patch.object(infrared, "dust_place", place):
                late = joins.infrared_place(out, 2, 512)
            self.assertEqual((asked, late), ([400, 400, joins.NEIGHBOUR], {1: 0, 2: 0}))
            said = json.loads((out / "infrared.json").read_text())["frames"]["2"]
            self.assertEqual(said["by"], "dust")
            self.assertAlmostEqual(said["late"], 126, delta=2)
            again = real(np.fromfile(out / (joins.INFRARED_PART % 2), "<u2").reshape(-1, 512), self.film(late=126, seed=2)[1], red=24)
            self.assertLess(abs(again["late"][0]), 2)

    def test_a_frame_with_little_dust_can_be_written_down(self):
        from app.scanning import joins

        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            ir, colour = self.film(dust=12, lines=3600)     # the whole frame is sure, its pieces across are not
            ir.tofile(out / (joins.INFRARED_PART % 1))
            colour.tofile(out / "part-1.raw")
            joins.infrared_place(out, 1, 512)
            self.assertEqual(json.loads((out / "infrared.json").read_text())["frames"]["1"]["by"], "dust")

    def test_after_the_swing_a_frame_is_neither_turned_nor_aside(self):
        def way(y, x):
            much = float(np.interp(y, [0, 1500, 2100], [1, 1, 0]))
            return much * (x - 256) * 0.03, 46 * much

        # dust after the swing in one half only; and hardly any there at all
        count = itertools.count()
        for name, clean in (("one half", lambda y, x: y > 2100 and x > 240), ("little", lambda y, x: y > 2100 and next(count) >= 16)):
            with self.subTest(name):
                ir, colour = self.film(seed=8, way=way, dust=220, lines=6000)
                rng = np.random.default_rng(8)
                for y, x in zip(rng.integers(40, 5960, 220), rng.integers(20, 492, 220)):
                    if clean(y, x):
                        ir[y + 118:y + 128, max(0, x - 2):x + 8] = 45000
                place = infrared.dust_place(ir, colour, red=24)
                path = place["path"]
                self.assertGreater(np.abs(path["aside"]).max(), 40)
                y = 5400
                for late in path["late"]:
                    self.assertAlmostEqual(place["late"][0] + place["late"][1] * y + np.interp(y, path["lines"], late), 120, delta=4)
                self.assertLess(abs(np.interp(y, path["lines"], path["aside"])), 4)

    def test_a_frame_scanned_the_other_way_is_not_laid_as_its_neighbours(self):
        from app.scanning import joins

        one = lambda n, way, light: [{"frame": n, "pass_of_frame": -1, "crossing": True, "dpi": 300},  # noqa: E731
                                     {"frame": n, "pass_of_frame": 0, "reverse": way}, {"frame": n, "pass_of_frame": 1, "reverse": not way},
                                     {"frame": n, "pass_of_frame": -1, "infrared": True, "crossing": True, "reverse": light}]
        ways = joins.infrared_ways(one(1, True, False) + one(2, True, False) + one(3, True, True))
        self.assertEqual(ways, {1: False, 2: False, 3: True})
        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            for n in (1, 2, 3):
                ir, colour = self.film(late=104, dust=0 if n == 3 else 60, seed=n)
                ir.tofile(out / (joins.INFRARED_PART % n))
                colour.tofile(out / f"part-{n}.raw")
            # (a plain function, not a mock: a mock keeps what it was called with, here the files mapped, and Windows removes none of those)
            with mock.patch.object(infrared, "along_shift", lambda *a, **k: 0):  # what the bars said of frame 3, and it is right
                self.assertEqual(joins.infrared_place(out, 3, 512, ways=ways)[3], 0)
            for n in (1, 2):
                self.film(late=104, seed=n)[0].tofile(out / (joins.INFRARED_PART % n))
            with mock.patch.object(infrared, "along_shift", lambda *a, **k: 0):
                self.assertAlmostEqual(joins.infrared_place(out, 3, 512)[3], 104, delta=2)

    def slipped(self, shows, clean=(), off=118):
        """A run whose infrared pass of frame n shows the film of frame shows[n - 1], laid: (late, slip, {frame: its part or None}, json)."""
        from app.scanning import joins

        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            films = {n: self.film(late=off, dust=0 if n in clean else 60, seed=10 + n) for n in range(1, len(shows) + 1)}
            for n, of in enumerate(shows, 1):
                ir = films[of][0].copy() if isinstance(of, int) else of(films)
                ir.tofile(out / (joins.INFRARED_PART % n))
                films[n][1].tofile(out / f"part-{n}.raw")
            slip = {}
            late = joins.infrared_place(out, len(shows), 512, slip=slip)
            self.assertFalse(list(out.glob("*.new")))
            parts = {n: np.fromfile(p, "<u2").reshape(-1, 512) if (p := out / (joins.INFRARED_PART % n)).exists() else None for n in films}
            on = {n: infrared.dust_place(p, films[n][1], red=24) for n, p in parts.items() if p is not None}
            self.assertFalse(any((p == 65535).any() for p in parts.values() if p is not None))  # a step to it is marked as dust
            return late, slip, on, json.loads((out / "infrared.json").read_text())

    def test_the_infrared_of_the_frame_beyond_is_given_back_to_it(self):
        """An owner's 135i: every infrared pass read the frame beyond its own, the first one its own only by half (issue 37)."""
        def half(films):  # there and back again: the second half is the first one turned round
            one = films[4][0].copy()
            one[1200:] = one[:1200][::-1]
            return one

        late, slip, on, said = self.slipped([2, 3, 4, half])
        self.assertEqual({n: f["of"] for n, f in slip["found"].items()}, {2: 1, 3: 2, 4: 3})
        self.assertEqual(slip["lost"], [1])
        self.assertEqual(said["lost"], [1])
        self.assertEqual(sorted(on), [2, 3, 4])            # frame 1 has none: clear film in the scan, and no marks
        for n, place in on.items():
            self.assertLess(abs(place["late"][0]), 2, n)
            self.assertEqual(late[n], 0)

    def test_a_part_that_lies_far_off_is_laid_too(self):
        late, slip, on, said = self.slipped([2, 3, 3], off=500)
        self.assertEqual(({n: f["of"] for n, f in slip["found"].items()}, slip["lost"]), ({2: 1, 3: 2}, [1]))
        self.assertLess(abs(on[2]["late"][0]), 2)

    def test_a_run_that_kept_its_place_is_left_alone(self):
        for clean in ((), (2,), (1, 2, 3)):                # nor is a clean frame's infrared taken for another's
            with self.subTest(clean):
                late, slip, on, said = self.slipped([1, 2, 3], clean)
                self.assertEqual((slip, sorted(on), sorted(late)), ({}, [1, 2, 3], [1, 2, 3]))
                self.assertNotIn("lost", said)

    def test_what_is_said_of_a_slip(self):
        from app.scanning import joins

        self.assertEqual(joins.slip_note({2: {}, 1: {}}, [3], [4, 5, 6]),
                         "The holder was not where the infrared passes were planned. Frames 4 and 5: the infrared was found in the pass of the "
                         "frame beside and put in its place. Frame 6: no infrared, so no dust is marked from it. Scan again for that.")

    def test_the_editor_lays_every_frame_and_a_clean_one_as_its_neighbours(self):
        from app.scanning import joins

        with tempfile.TemporaryDirectory() as t:
            out = Path(t)
            for n, (late, dust) in enumerate(((118, 60), (126, 60), (122, 0)), 1):
                ir, colour = self.film(late=late, dust=dust, seed=n)
                ir.tofile(out / (joins.INFRARED_PART % n))
                colour.tofile(out / f"part-{n}.raw")
            late = joins.infrared_place(out, 3, 512)
            self.assertEqual((late[1], late[2]), (0, 0))   # their parts were rewritten on the lines of the picture
            self.assertAlmostEqual(late[3], 122, delta=2)
            again = infrared.dust_place(np.fromfile(out / (joins.INFRARED_PART % 1), "<u2").reshape(-1, 512), self.film(late=118, seed=1)[1], red=24)
            self.assertLess(abs(again["late"][0]), 2)
            said = json.loads((out / "infrared.json").read_text())["frames"]
            self.assertEqual(said["2"]["by"], "dust")

    def test_a_scratch_of_the_films_whole_length_is_not_the_level_of_clean_film(self):
        rng = np.random.default_rng(3)
        ir = 45000 * (1 + 0.15 * np.cos(np.arange(400) / 200.0)) * rng.normal(1, 0.008, (1500, 400))
        ir[:, 200:209] *= 0.91
        mask = infrared.mask_in_bands(ir.astype(np.uint16)) > 0
        self.assertGreater(mask[100:-100, 200:209].any(axis=1).mean(), 0.95)
        self.assertLess(mask[100:-100, 30:180].mean(), 0.001)


if __name__ == "__main__":
    unittest.main()
