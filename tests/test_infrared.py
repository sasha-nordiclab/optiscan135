"""Dust from an infrared pass (optiscan/picture/infrared.py), on synthetic film."""
import unittest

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
        t[5, 5:15] = 0.85          # maybe only
        t[10, 5:15] = 0.85
        t[10, 5] = 0.5             # one sure pixel
        m = infrared.dust_mask(t, grow=0)
        self.assertEqual(m[10, 5], 255)
        self.assertTrue((m[10, 6:15] == 128).all())
        self.assertTrue((m[5] == 0).all())

    def test_places(self):
        found = infrared.places(self.mask)
        for y, x in self.specks:
            self.assertTrue(any(abs(p["y"] - y) < 3 and abs(p["x"] - x) < 3 for p in found), (y, x))
        self.assertTrue(all(p["pixels"] >= 3 and p["r"] > 0 for p in found))
        self.assertEqual(infrared.places(np.zeros((9, 9), np.uint8)), [])


if __name__ == "__main__":
    unittest.main()
