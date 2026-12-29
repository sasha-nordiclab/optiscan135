"""The detail controls (optiscan/picture/detail.py) and the JPEG outputs (optiscan/picture/develop.py) on made-up data."""

import tempfile
import unittest
from pathlib import Path

try:
    import numpy as np
except ImportError:  # numpy comes with the extra "editor"
    np = None
else:
    from PIL import Image

    from optiscan.picture import chain, colour, detail, develop


def grainy_edge(size=256, seed=1):
    """A step edge (0.3 | 0.7) with film-like grain: noise blurred a little, as the film makes it."""
    rng = np.random.default_rng(seed)
    noise = detail.gaussian(rng.standard_normal((size, size)).astype(np.float32), 0.7)
    noise *= 0.02 / noise.std()
    y = np.where(np.arange(size)[None, :] < size // 2, 0.3, 0.7).astype(np.float32) + 0 * noise
    # the edge itself is a little soft, as a scan makes it
    y = detail.gaussian(y, 1.0) + noise
    return np.clip(np.repeat(y[..., None], 3, axis=2), 0, 1).astype(np.float32)


def flat_noise(img):
    """The std of the fine band in a flat part, away from the edge."""
    y = img @ detail.LUMA
    b = y - detail.gaussian(y, detail.FINE)
    return float(b[40:-40, 20:80].std())


def edge_slope(img):
    y = (img @ detail.LUMA).mean(axis=0)
    return float(np.abs(np.diff(y)).max())


@unittest.skipIf(np is None, "numpy is not installed")
class Detail(unittest.TestCase):
    def test_new_keys_are_cleaned(self):
        s = chain.clean({"sharpen": 150, "grain": -300, "microcontrast": -5})
        self.assertEqual((s["sharpen"], s["grain"], s["microcontrast"]), (100.0, -100.0, 0.0))
        self.assertEqual(chain.clean({"rotation": 90})["sharpen"], 0.0)  # an old edit.json
        self.assertFalse(detail.active(chain.clean(None)))
        self.assertTrue(detail.active(chain.clean({"grain": -1})))

    def test_zeros_are_the_identity(self):
        img = grainy_edge()
        self.assertTrue(detail.apply(img, {}) is img)
        self.assertTrue(np.array_equal(detail.apply(img, {"sharpen": 0, "grain": 0, "microcontrast": 0}), img))

    def test_gaussian_keeps_a_constant_and_the_mean(self):
        a = np.full((40, 50), 0.4, dtype=np.float32)
        self.assertLess(float(np.abs(detail.gaussian(a, 1.5) - 0.4).max()), 1e-6)
        self.assertLess(float(np.abs(detail.gaussian(a, 30) - 0.4).max()), 1e-5)
        rng = np.random.default_rng(2).random((200, 300)).astype(np.float32)
        self.assertAlmostEqual(float(detail.gaussian(rng, 30).mean()), float(rng.mean()), places=2)

    def test_sharpen_raises_the_edge_and_not_the_grain(self):
        img = grainy_edge()
        out = detail.apply(img, {"sharpen": 50})
        self.assertGreater(edge_slope(out), 1.15 * edge_slope(img))
        self.assertLess(flat_noise(out), 1.10 * flat_noise(img))

    def test_grain_goes_both_ways(self):
        img = grainy_edge()
        self.assertGreater(flat_noise(detail.apply(img, {"grain": 50})), 1.3 * flat_noise(img))
        soft = detail.apply(img, {"grain": -50})
        self.assertLess(flat_noise(soft), 0.8 * flat_noise(img))
        self.assertGreater(edge_slope(soft), 0.9 * edge_slope(img))  # edges are kept

    def test_microcontrast_adds_local_contrast_without_clipping(self):
        yy, xx = np.mgrid[0:300, 0:400]
        y = (0.5 + 0.12 * np.sin(xx / 40.0) * np.cos(yy / 50.0)).astype(np.float32)
        img = np.repeat(y[..., None], 3, axis=2)
        out = detail.apply(img, {"microcontrast": 60})
        low = lambda a: float(detail.gaussian(a @ detail.LUMA, 10)[60:-60, 60:-60].std())
        self.assertGreater(low(out), 1.05 * low(img))
        clipped = lambda a: float(((a <= 0.001) | (a >= 0.999)).mean())
        self.assertLessEqual(clipped(out), clipped(img))

    def test_a_crop_with_margin_equals_the_whole(self):
        rng = np.random.default_rng(4)
        yy, xx = np.mgrid[0:420, 0:520]
        base = 0.5 + 0.25 * np.sin(xx / 60.0) * np.cos(yy / 80.0) + 0.1 * (xx > 260)
        img = np.clip(np.repeat(base[..., None], 3, axis=2) + detail.gaussian(rng.standard_normal((420, 520)).astype(np.float32), 0.7)[..., None] * 0.02, 0, 1).astype(np.float32)
        s = {"sharpen": 40, "grain": -30, "microcontrast": 50}
        grain = detail.measure_grain(img)
        whole = detail.apply(img, s, 3600.0, grain)
        m = detail.margin()
        a, b, c, d = 100, 250, 150, 330
        r0, r1, c0, c1 = max(0, a - m), min(420, b + m), max(0, c - m), min(520, d + m)
        part = detail.apply(img[r0:r1, c0:c1], s, 3600.0, grain)[a - r0 : b - r0, c - c0 : d - c0]
        self.assertLess(float(np.abs(part - whole[a:b, c:d]).max()), 2 / 255)

    def test_the_radii_follow_the_pitch(self):
        img = grainy_edge()
        # at 7200 dpi the same picture is read with twice the radii: the fine band is wider, so the same settings act differently
        self.assertGreater(float(np.abs(detail.apply(img, {"sharpen": 50}, 7200.0) - detail.apply(img, {"sharpen": 50}, 3600.0)).max()), 1e-4)
        self.assertEqual(detail.margin(7200.0), 2 * detail.margin(3600.0))


@unittest.skipIf(np is None, "numpy is not installed")
class Instagram(unittest.TestCase):
    def frame(self, h, w):
        yy, xx = np.mgrid[0:h, 0:w]
        v = (xx / w * 65535).astype("<u2")
        return np.stack([v, (yy / h * 65535).astype("<u2"), np.full((h, w), 30000, "<u2")], axis=-1)

    def test_landscape_is_1080_wide(self):
        out = develop.instagram_image(self.frame(1000, 1500))
        self.assertEqual(out.shape, (720, 1080, 3))
        self.assertEqual(out.dtype, np.uint8)

    def test_portrait_is_1080_by_1350_in_every_border_mode(self):
        words = self.frame(1500, 1000)  # 2:3, taller than 4:5
        for border in ("white", "black", "crop"):
            out = develop.instagram_image(words, border)
            self.assertEqual(out.shape, (1350, 1080, 3), border)
        white, black = develop.instagram_image(words, "white"), develop.instagram_image(words, "black")
        self.assertTrue((white[:, :5] == 255).all())
        self.assertTrue((black[:, :5] == 0).all())
        self.assertEqual(white.shape, black.shape)
        # nothing cropped: the whole height is there (the first row has the red ramp's start, the last row the green ramp's end)
        self.assertLess(int(white[2, 540, 1]), 5)
        self.assertGreater(int(white[-3, 540, 1]), 250)
        crop = develop.instagram_image(words, "crop")
        self.assertGreater(int(crop[2, 540, 1]), 20)  # a part of the top is gone

    def test_the_file_is_a_jpeg_with_a_profile(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.jpg"
            size = develop.save_jpeg(develop.instagram_image(self.frame(1500, 1000), "white"), path, 92)
            self.assertEqual(size, path.stat().st_size)
            with Image.open(path) as im:
                self.assertEqual((im.format, im.size), ("JPEG", (1080, 1350)))
                self.assertGreater(len(im.info.get("icc_profile", b"")), 100)
                self.assertEqual(im.layer, [(1, 1, 1, 0), (2, 1, 1, 1), (3, 1, 1, 1)])  # 4:4:4

    def test_rounding_is_from_16_bit(self):
        words = np.full((300, 400, 3), 128 * 257 + 100, "<u2")  # a little above 8-bit level 128
        self.assertEqual(int(develop.to_8bit(words)[0, 0, 0]), 128)
        words[...] = 128 * 257 + 160
        self.assertEqual(int(develop.to_8bit(words)[0, 0, 0]), 129)


@unittest.skipIf(np is None, "numpy is not installed")
class Colour(unittest.TestCase):
    def test_matrix_against_known_values(self):
        m = colour.SRGB_TO_PROPHOTO
        for got, want in zip(m[0], (0.5293, 0.3300, 0.1407)):
            self.assertAlmostEqual(float(got), want, delta=1e-3)
        self.assertLess(float(np.abs(m.sum(axis=1) - 1).max()), 1e-6)  # white stays white
        self.assertAlmostEqual(float(colour.PROPHOTO_TO_XYZ50[:, 0].sum()), 0.7977 + 0.2880 + 0.0000, delta=2e-3)  # red colorant X + Y + Z (known: 0.7977, 0.2880, 0)

    def test_greys_stay_grey_and_primaries_land_inside(self):
        g = np.linspace(0, 1, 33, dtype=np.float32)
        out = colour.srgb_to_prophoto(np.stack([g, g, g], axis=-1))
        self.assertLess(float(np.abs(out - out[..., :1]).max()), 1e-5)
        corners = np.array([[1, 0, 0], [0, 1, 0], [0, 0, 1], [1, 1, 0], [0, 1, 1], [1, 0, 1]], dtype=np.float32)
        out = colour.srgb_to_prophoto(corners)
        self.assertTrue((out > 0).all() and (out < 1).all())

    def test_profile_is_valid(self):
        data = colour.prophoto_profile()
        self.assertEqual(int.from_bytes(data[:4], "big"), len(data))
        self.assertEqual(data[36:40], b"acsp")

    def test_tiff_profile_is_embedded_and_plain_files_are_unchanged(self):
        from optiscan.core import tiff
        rows = [bytes(range(12))] * 2
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.tif", Path(d) / "b.tif"
            tiff.write(a, 2, 2, rows, 3600)
            profile = colour.prophoto_profile()
            tiff.write(b, 2, 2, rows, 3600, None, profile)
            self.assertEqual(a.read_bytes(), tiff.header(2, 2, 3600) + b"".join(rows))
            with Image.open(b) as im:
                self.assertEqual(im.info["icc_profile"], profile)
                self.assertEqual(im.size, (2, 2))
            self.assertTrue(b.read_bytes().endswith(b"".join(rows)))

    def test_littlecms_agrees(self):
        try:
            from PIL import ImageCms
        except ImportError:
            self.skipTest("PIL.ImageCms is not available")
        v = np.arange(256)
        grey = np.stack([v, v, v], axis=-1).astype(float)

        def ramps(saturation):  # grey ramp, then each primary ramp mixed with grey by `saturation`
            rows = [grey]
            for ch in range(3):
                c = np.zeros((256, 3))
                c[:, ch] = v
                rows.append(np.round(saturation * c + (1 - saturation) * grey))
            return np.repeat(np.stack(rows), 8, axis=0).astype(np.uint8)

        src = ImageCms.ImageCmsProfile(__import__("io").BytesIO(colour.prophoto_profile()))
        dst = ImageCms.createProfile("sRGB")

        def worst(saturation):
            ramp = ramps(saturation)
            pro = np.round(colour.srgb_to_prophoto(ramp / 255.0) * 255).astype(np.uint8)  # 8 bit, as ImageCms needs
            back = ImageCms.profileToProfile(Image.fromarray(pro), src, dst, renderingIntent=ImageCms.Intent.RELATIVE_COLORIMETRIC, outputMode="RGB")
            return int(np.abs(np.asarray(back).astype(int) - ramp.astype(int)).max())

        # relative colorimetric, no black point compensation set. The ProPhoto copy is quantised to 8 bits
        # and the way back amplifies it (pure sRGB primaries sit near the edge of ProPhoto), so the pure
        # primaries are only held to 16 levels; ordinary colours (0.3 saturation) to 2.
        self.assertLessEqual(worst(0.3), 2)
        self.assertLessEqual(worst(1.0), 16)


@unittest.skipIf(np is None, "numpy is not installed")
class ForTheScreen(unittest.TestCase):
    def test_a_display_p3_picture_says_so_and_reads_as_the_same_colours(self):
        import io
        from PIL import ImageCms
        srgb = np.array([[[0.5, 0.5, 0.5], [0.8, 0.4, 0.3], [0.2, 0.5, 0.7], [0.05, 0.05, 0.05], [0.9, 0.85, 0.7]]], dtype=np.float32)  # in the core of both
        p3 = Image.fromarray(np.round(255 * colour.to_display_p3(srgb)).astype(np.uint8))
        profile = ImageCms.ImageCmsProfile(io.BytesIO(colour.display_p3_profile()))
        back = np.asarray(ImageCms.profileToProfile(p3, profile, ImageCms.createProfile("sRGB")), dtype=float)
        self.assertLess(float(np.abs(back - 255 * colour.to_srgb(srgb)).max()), 2.0)
        self.assertGreater(float(np.abs(np.asarray(p3, dtype=float) - 255 * colour.to_srgb(srgb)).max()), 8.0)  # without its profile it would not

    def test_a_picture_made_smaller_keeps_its_light(self):
        rng = np.random.default_rng(2)
        lin = np.clip(0.25 + 0.2 * rng.standard_normal((400, 600, 3)), 0.0, 1.0)
        words = np.round(65535 * colour.encode(lin)).astype("<u2")
        out = develop.fitted(words, (100, 67))
        self.assertEqual((out.shape, out.dtype), ((67, 100, 3), np.uint8))
        self.assertLess(abs(float(colour.linear(out / 255.0).mean() - lin.mean())), 0.002)
        plain = np.asarray(Image.fromarray(develop.to_8bit(words)).resize((100, 67), Image.LANCZOS))
        self.assertLess(float(plain.mean()), float(out.mean()) - 5)  # averaged as encoded it is darker
        self.assertTrue(np.array_equal(develop.fitted(words, (600, 400)), develop.to_8bit(words)))


class Wide(unittest.TestCase):
    """The extended-range working chain and the output conversions."""

    SETTINGS = {"saturation": 1.5, "cmy": [10, 0, 5], "ranges": {"shadows": {"cmy": [10, 0, 0], "brightness": 5}},
                "curves": {"master": [[0, 0], [0.5, 0.6], [1, 1]], "blue": [[0, 0.02], [0.5, 0.55], [1, 1]]}}

    def density(self, n=4000, seed=1):
        return np.random.default_rng(seed).random((n, 3)).astype(np.float32)

    def test_pixels_the_old_chain_never_clipped_come_out_the_same(self):
        d = self.density(30000)
        for settings in ({}, self.SETTINGS):
            wide, hit = chain.render_wide(d, settings, 10.0, 0.02, 0.9, 0.4, clipped=True)
            old = chain.render(d, settings, 10.0, 0.02, 0.9, 0.4)
            keep = ~hit & self.core(colour.linear(wide))
            self.assertGreater(int(keep.sum()), 100)
            self.assertGreater(int(hit.sum()), 100)
            self.assertLess(float(np.abs(colour.to_srgb(wide)[keep] - old[keep]).max()), 1e-5)  # outside the core even in-gamut pixels move a little

    def test_values_outside_the_gamut_are_kept(self):
        d = self.density()
        wide = chain.render_wide(d, self.SETTINGS, 10.0, 0.02, 0.9, 0.4)
        old = chain.render(d, self.SETTINGS, 10.0, 0.02, 0.9, 0.4)
        self.assertLess(float(wide.min()), -0.05)
        self.assertGreater(float(wide.max()), 1.05)
        self.assertGreaterEqual(float(old.min()), 0.0)
        self.assertLessEqual(float(old.max()), 1.0)

    def test_reflections_are_continuous(self):
        eps = 1e-4
        f = lambda t: chain.contrast_curve(t, 0.45, 1.8)
        table = chain.curve_table([[0, 0.05], [0.3, 0.2], [0.7, 0.9], [1, 0.95]])
        grid = np.arange(256)
        g = lambda t: np.interp(np.asarray(t) * 255.0, grid, table)
        for fn, f0, f1 in ((f, 0.0, 1.0), (g, float(table[0]), float(table[255]))):
            for at in (-1.0, 0.0, 1.0, 2.0):
                a, b = chain.extend(fn, np.float32(at - eps), f0, f1), chain.extend(fn, np.float32(at + eps), f0, f1)
                self.assertLess(abs(float(a) - float(b)), 6 * eps, (at, float(a), float(b)))
            x = np.linspace(-3, 3, 7, dtype=np.float32)
            y = chain.extend(fn, x, f0, f1)
            self.assertTrue(np.all(np.isfinite(y)))
        # point reflections: odd about (0, 0), and about (1, 1)
        v = np.float32(0.3)
        self.assertAlmostEqual(float(chain.extend(f, -v, 0, 1)), -float(f(v)), places=6)
        self.assertAlmostEqual(float(chain.extend(g, -v, float(table[0]), float(table[255]))), 2 * float(table[0]) - float(g(v)), places=6)
        self.assertAlmostEqual(float(chain.extend(f, 1 + v, 0, 1)), 2 - float(f(1 - v)), places=6)
        self.assertAlmostEqual(float(chain.extend(f, np.float32(5), 0, 1)), 5.0)

    @staticmethod
    def core(lin):
        a = lin.max(axis=-1)
        d = (a[:, None] - lin) / np.maximum(a[:, None], 1e-30)
        return (a >= colour.TOE) & (a <= colour.KNEE) & (d <= colour.THRESHOLD).all(axis=-1)

    def test_compress_is_the_identity_in_the_core(self):
        rng = np.random.default_rng(3)
        lin = (rng.random((20000, 3)) * 1.4 - 0.2).astype(np.float32)
        out = colour.compress(lin)
        core = self.core(lin)
        self.assertGreater(int(core.sum()), 2000)
        self.assertTrue(np.array_equal(out[core], lin[core]))
        self.assertFalse(np.array_equal(out[~core], lin[~core]))

    def test_compress_stays_strictly_inside(self):
        rng = np.random.default_rng(4)
        lin = (rng.random((50000, 3)) * 25 - 5).astype(np.float32)
        lin[:5] = [[-5, -5, -5], [20, 20, 20], [0, 0, 0], [20, -5, -5], [-5, -5, 20]]
        out = colour.compress(lin)
        self.assertTrue(np.isfinite(out).all())
        self.assertGreater(float(out.min()), 0.0)
        self.assertLess(float(out.max()), 1.0)
        for fn in (colour.to_srgb, colour.to_prophoto, colour.to_display_p3):
            e = fn(rng.random((2000, 3)).astype(np.float32) * 6 - 2)
            self.assertTrue(np.isfinite(e).all() and e.min() > 0.0 and e.max() < 1.0)
        self.assertTrue(np.isfinite(colour.compress(np.array([[np.nan, 1, 2], [0, 0, 0]], dtype=np.float32))).all())

    def test_compress_is_monotone(self):
        s = np.linspace(0, 6, 4000, dtype=np.float32)  # saturation: from grey through the surface and far beyond
        ray = np.stack([np.full_like(s, 0.4), 0.4 - 0.4 * s, 0.4 - 0.2 * s], axis=-1)
        out = colour.compress(ray)
        sat = (out.max(axis=-1) - out.min(axis=-1)) / out.max(axis=-1)
        self.assertTrue(np.all(np.diff(sat) > 0))
        b = np.linspace(0.5, 4, 2000, dtype=np.float32)  # brightness beyond white (further out float32 runs out of steps below 1)
        out = colour.compress(np.stack([b, b * 0.9, b * 0.8], axis=-1))
        self.assertTrue(np.all(np.diff(out[:, 0]) > 0))
        t = np.linspace(-0.05, 0.01, 4000, dtype=np.float32)  # and through the toe, down to below black
        self.assertTrue(np.all(np.diff(colour.compress(np.stack([t, t, t], axis=-1))[:, 0]) > 0))

    def test_compress_is_continuous_at_the_edges(self):
        e = 1e-5
        for edge in (colour.TOE, colour.KNEE):
            pair = colour.compress(np.array([[edge - e] * 3, [edge + e] * 3], dtype=np.float32))
            self.assertLess(abs(float(pair[1, 0] - pair[0, 0])), 4 * e)
        # chroma: grey 0.5 with the red channel at d = THRESHOLD +- e
        pair = colour.compress(np.array([[0.5 * (1 - colour.THRESHOLD - e), 0.5, 0.5], [0.5 * (1 - colour.THRESHOLD + e), 0.5, 0.5]], dtype=np.float32))
        self.assertLess(abs(float(pair[1, 0] - pair[0, 0])), 4 * e)

    def test_compress_keeps_the_order_of_the_channels(self):
        rng = np.random.default_rng(5)
        lin = (rng.random((20000, 3)) * 8 - 1).astype(np.float32)
        out = colour.compress(lin)
        # steps 2 and 3 keep the order; step 1 adds the same to all, so the order of the inputs is the order of the outputs
        a, b = np.argsort(lin, axis=-1, kind="stable"), np.argsort(out, axis=-1, kind="stable")
        distinct = (np.diff(np.sort(lin, axis=-1), axis=-1) > 1e-3).all(axis=-1) & (np.diff(np.sort(out, axis=-1), axis=-1) > 1e-6).all(axis=-1)
        self.assertGreater(int(distinct.sum()), 1000)
        self.assertTrue(np.array_equal(a[distinct], b[distinct]))

    def test_distinct_colours_beyond_the_gamut_stay_distinct(self):
        r = np.linspace(1.0, 3.0, 500, dtype=np.float32)
        out = colour.to_srgb(np.stack([r, np.full_like(r, 0.2), np.full_like(r, 0.1)], axis=-1))
        self.assertEqual(len({tuple(row) for row in out}), 500)

    def test_neutrals(self):
        v = np.array([[1.4, 1.4, 1.4], [-0.3, -0.3, -0.3], [0.5, 0.5, 0.5]], dtype=np.float32)
        out = colour.to_srgb(v)
        self.assertTrue(out[0, 0] > 0.97 and out[0, 0] < 1.0)  # beyond white: just under 1
        self.assertTrue(0.0 < out[1, 0] < 0.03)  # below black: just over 0
        self.assertTrue(np.allclose(out[2], 0.5, atol=1e-5))

    def test_matrices(self):
        for m in (colour.SRGB_TO_P3, colour.SRGB_TO_PROPHOTO):
            self.assertLess(float(np.abs(m.sum(axis=1) - 1).max()), 1e-6)
        for got, want in zip(colour.SRGB_TO_P3[0], (0.8225, 0.1774, 0.0)):
            self.assertAlmostEqual(float(got), want, delta=2e-4)
        self.assertAlmostEqual(float(colour.P3_LUMA.sum()), 1.0, places=6)
        self.assertAlmostEqual(float(colour.PROPHOTO_LUMA.sum()), 1.0, places=3)

    def test_prophoto_holds_what_srgb_cannot(self):
        v = np.array([[0.8, -0.03, 0.4], [0.5, 0.85, -0.02], [-0.02, 0.4, 0.8]], dtype=np.float32)  # outside sRGB, inside ProPhoto
        lin = colour.linear(v)
        pro = colour.to_prophoto(v).astype(np.float64)
        back = (pro ** colour.PROPHOTO_GAMMA) @ np.linalg.inv(colour.SRGB_TO_PROPHOTO).T
        err_pro = float(np.abs(back - lin).max())
        err_srgb = float(np.abs(colour.linear(colour.to_srgb(v)) - lin).max())
        self.assertLess(err_pro, 0.02)  # compression moves it a little, it is not cut
        self.assertGreater(err_srgb, 0.03)
        self.assertGreater(err_srgb, 2 * err_pro)


@unittest.skipIf(np is None, "numpy is not installed")
class BurnTakenBack(unittest.TestCase):
    """colour.from_srgb: the burn to sRGB backwards, for the dust repair of a ProPhoto file."""

    @staticmethod
    def held(limit, knee):
        """What compress gives for `limit`: the furthest expand goes back from."""
        x = (limit - knee) / (1 - knee)
        return knee + (1 - knee) * x / (1 + x)

    def words(self):
        """16-bit sRGB words, and which of them the burn gives for values inside the limits of expand."""
        x = np.random.default_rng(1).integers(1, 65535, (200000, 3)) / 65535
        lin = np.where(x <= 0.04045, x / 12.92, ((x + 0.055) / 1.055) ** 2.4)
        m = lin.max(axis=1)
        inside = (1 - lin.min(axis=1) / m <= self.held(colour.EXPAND_CHROMA, colour.THRESHOLD)) & (m <= self.held(colour.EXPAND_LIGHT, colour.KNEE))
        return x, inside

    def test_the_burn_of_what_comes_back_is_the_word_again(self):
        x, inside = self.words()
        self.assertGreater(float(inside.mean()), 0.8)
        back = colour.to_srgb(colour.from_srgb(x[inside]))
        self.assertLess(float(np.abs(back - x[inside]).max()) * 65535, 0.1)

    def test_where_the_burn_changes_nothing_neither_does_the_way_back(self):
        rng = np.random.default_rng(2)
        top = rng.uniform(0.002, 0.95, 5000)
        lin = top[:, None] * (1 - rng.uniform(0, 0.9, (5000, 3)) * np.array([1, 1, 0]))  # the third channel is the largest
        v = colour.encode(lin.astype(np.float32))
        self.assertLess(float(np.abs(colour.from_srgb(colour.to_srgb(v)) - v).max()), 1e-4)

    def test_a_channel_cut_off_at_zero_is_no_colour_from_nowhere(self):
        """A repaired pixel with grain on it may hold a 0 the burn never gives under a bright channel: taken back
        without a limit it lies so far outside every gamut that ProPhoto has it black."""
        pro = lambda *w: develop.reburned(np.array(w, dtype="<u2"), "prophoto").astype(int)
        zero, some = pro(40000, 40000, 0), pro(40000, 40000, 3000)
        self.assertGreater(int(zero[:2].min()), 25000)  # a yellow still
        self.assertLess(int(np.abs(zero - some).max()), 1500)
        self.assertTrue(np.array_equal(zero, pro(40000, 40000, 300)))  # held at the limit all the way down
        self.assertGreater(int(pro(40000, 0, 0)[0]), 5000)  # a red, not black
        self.assertTrue(np.array_equal(pro(0, 0, 0), [0, 0, 0]))

    def test_a_channel_cut_off_at_the_top_leaves_the_others_where_they_were(self):
        pro = lambda *w: develop.reburned(np.array(w, dtype="<u2"), "prophoto").astype(int)
        top, under = pro(65535, 30000, 30000), pro(65500, 30000, 30000)
        self.assertLess(int(np.abs(top - under)[1:].max()), 100)
        self.assertGreater(int(top[0]), 65000)
        white = pro(65535, 65535, 65535)
        self.assertTrue(white[0] == white[1] == white[2] and white[0] > 65300)
        self.assertTrue(np.isfinite(colour.from_srgb(np.array([[1.0, 1.0, 1.0], [0.0, 0.0, 0.0], [1.0, 0.0, 0.5]]))).all())


if __name__ == "__main__":
    unittest.main()
