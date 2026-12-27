"""The scan-quality numbers of the editor: sharpness of a frame (optiscan/picture/sharpness.py) and how full
the converter was (optiscan/picture/fill.py, and the live version in app/scanning/livepicture.py) on made-up pictures."""

import time
import unittest

try:
    import numpy as np
except ImportError:  # the project's .venv may have no numpy
    np = None
else:
    from app.scanning import livepicture, scanner
    from optiscan.picture import fill, sharpness
    from optiscan.plustek.sequences import scan


def blurred(sigma: float, size: int = 1024, floor: float = 0.01, seed: int = 4) -> np.ndarray:
    """White noise run through a Gaussian of `sigma` pixels, plus white noise of `floor` of its size."""
    rng = np.random.default_rng(seed)
    f = np.fft.fftfreq(size)
    gain = np.exp(-2 * np.pi**2 * sigma**2 * (f[:, None] ** 2 + f[None, :] ** 2))
    plane = np.fft.ifft2(np.fft.fft2(rng.normal(size=(size, size))) * gain).real
    return plane / plane.std() + floor * rng.normal(size=(size, size))


@unittest.skipIf(np is None, "numpy is not installed")
class Sharpness(unittest.TestCase):
    def test_white_noise_has_no_detail_above_the_floor(self):
        r = sharpness.analyse(np.random.default_rng(1).normal(size=(1024, 1024)))
        self.assertEqual((r["across"]["status"], r["along"]["status"]), ("none", "none"))

    def test_flat_picture(self):
        r = sharpness.analyse(np.full((600, 600), 7.0))
        self.assertEqual((r["across"]["status"], r["along"]["status"]), ("flat", "flat"))

    def test_small_picture(self):
        self.assertEqual(sharpness.analyse(np.zeros((100, 900)))["across"]["status"], "small")

    def test_blur_lowers_the_cutoff_in_order(self):
        cut = {s: sharpness.analyse(blurred(s)) for s in (0.8, 1.5)}
        for axis in ("across", "along"):
            a, b = cut[0.8][axis], cut[1.5][axis]
            self.assertEqual((a["status"], b["status"]), ("cutoff", "cutoff"))
            self.assertGreater(a["cutoff"], b["cutoff"] + 0.03)
            self.assertLess(a["cutoff"], 0.5)

    def test_detail_to_the_pixel_pitch_is_full(self):
        """White noise cut off at 0.45 cycles per pixel with a faint floor: nothing is lost below the floor band."""
        size = 1024
        f = np.fft.fftfreq(size)
        keep = (np.abs(f[:, None]) < 0.45) & (np.abs(f[None, :]) < 0.45)
        rng = np.random.default_rng(3)
        plane = np.fft.ifft2(np.fft.fft2(rng.normal(size=(size, size))) * keep).real
        plane = plane / plane.std() + 1e-3 * rng.normal(size=(size, size))
        r = sharpness.analyse(plane)
        self.assertEqual((r["across"]["status"], r["along"]["status"]), ("full", "full"))

    def test_axes_are_told_apart(self):
        """Blur along the columns only: the along cut-off falls, the across one does not."""
        size = 1024
        rng = np.random.default_rng(2)
        f = np.fft.fftfreq(size)
        plane = np.fft.ifft2(np.fft.fft2(rng.normal(size=(size, size))) * np.exp(-2 * np.pi**2 * 1.5**2 * f[None, :] ** 2)).real
        plane = plane / plane.std() + 0.01 * rng.normal(size=(size, size))
        r = sharpness.analyse(plane)
        self.assertEqual(r["across"]["status"], "none")  # white noise across
        self.assertEqual(r["along"]["status"], "cutoff")

    def test_pitch_and_crop(self):
        self.assertEqual(sharpness.pitch_dpi(3600, 5184), 3600)
        self.assertEqual(sharpness.pitch_dpi(7200, 5184), 3600)
        self.assertEqual(sharpness.pitch_dpi(7200, 10368), 7200)
        self.assertEqual(sharpness.pitch_dpi(300, 5184), 300)
        x0, x1, y0, y1 = sharpness.crop_window((1000, 6000, 900, 4400), 3600, 5184)
        self.assertEqual((x1 - x0, y1 - y0), (2048, 2048))
        self.assertEqual(((x0 + x1) // 2, (y0 + y1) // 2), (3500, 2650))
        x0, x1, y0, y1 = sharpness.crop_window((1000, 6000, 900, 4400), 7200, 5184)
        self.assertEqual(x1 - x0, 4096)  # 2048 pictures pixels of two lines each

    def test_measure_frame_on_a_synthetic_pass(self):
        data = np.empty((1400, 1200, 3), dtype="<u2")
        for c in range(3):
            data[..., c] = np.exp(8 + 0.4 * blurred(1.6, 1400)[:, :1200]).clip(0, 65535)
        r = sharpness.measure_frame(data, (100, 1300, 100, 1100), 3600)
        self.assertEqual((r["nominal_dpi"], r["scan_dpi"], r["crop"]), (3600, 3600, [1000, 1200]))
        for axis in ("across", "along"):
            self.assertEqual(r[axis]["status"], "cutoff")
            self.assertEqual(r[axis]["detail_dpi"], round(r[axis]["cutoff"] / 0.5 * 3600))


@unittest.skipIf(np is None, "numpy is not installed")
class Fill(unittest.TestCase):
    def picture(self, red, green, blue, size=300):
        return np.stack([np.full((size, size), v, dtype=np.float32) for v in (red, green, blue)], axis=-1)

    def test_the_dark_end_of_the_picture_is_reported(self):
        p = self.picture(40000, 40000, 40000)
        p[: 150] = 8000   # half the picture is dense film
        p[150:, :, 2] = 0  # and blue is cut off at zero in the other half
        r = fill.measure([p], 2)
        red, _, blue = r["channels"]
        self.assertAlmostEqual(red["floor"], 8000 / scan.FLAT[1][0] * 1.5, places=3)
        self.assertLess(red["floor"], red["peak"])
        self.assertEqual(red["zero"], 0)
        self.assertAlmostEqual(blue["zero"], 0.5, places=2)
        h = fill.Histogram()
        h.add(p.astype(np.uint16), 2)
        live = h.result(2)["channels"]
        self.assertAlmostEqual(live[0]["floor"], red["floor"], places=2)
        self.assertAlmostEqual(live[2]["zero"], 0.5, places=2)

    def test_black_and_white_drops_the_colour_and_keeps_the_tone(self):
        from optiscan.picture import chain
        s = chain.clean({"cmy": [10, -10, 0], "brightness": 7, "saturation": 1.4, "ranges": {"shadows": {"cmy": [5, 0, -5], "brightness": 3}},
                         "curves": {"master": [[0, 0.1], [1, 1]], "red": [[0, 0], [0.5, 0.7], [1, 1]]}})
        m = chain.mono(s)
        self.assertEqual((m["saturation"], m["cmy"], m["ranges"]["shadows"]["cmy"]), (0.0, [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]))
        self.assertEqual(m["curves"]["red"], [[0.0, 0.0], [1.0, 1.0]])
        self.assertEqual((m["brightness"], m["ranges"]["shadows"]["brightness"], m["curves"]["master"]), (7.0, 3.0, s["curves"]["master"]))
        self.assertEqual(s["saturation"], 1.4)  # the settings themselves are left as they were

    def test_known_levels_at_exposure_2(self):
        r = fill.measure([self.picture(40000, 50000, 30000)], 2)
        self.assertEqual(r["basis"], "film")
        want = [v / scan.FLAT[1][c] * 1.5 for c, v in enumerate((40000, 50000, 30000))]  # 2 x 0xC000 / 65536
        for ch, w in zip(r["channels"], want):
            self.assertAlmostEqual(ch["peak"], w, places=3)
            self.assertAlmostEqual(ch["typical"], w, places=3)
            self.assertEqual(ch["clipped"], 0)
        self.assertLessEqual(max(want), fill.HEADROOM)
        self.assertEqual(r["recommended"], 3)  # 3 loads the converter as 2 does (meter.line_gain), and is the longer

    def test_room_to_spare_recommends_longer(self):
        r = fill.measure([self.picture(30000, 30000, 30000)], 1, allowed=(1, 2, 3))
        self.assertEqual(r["recommended"], 3)
        self.assertEqual(sorted(r["at"]), [1, 2, 3])
        self.assertLess(r["at"][1], r["at"][2])

    def test_clipping_is_counted_and_lowers_the_recommendation(self):
        p = self.picture(40000, 40000, 40000)
        p[:, 40:100, 0] = 65535  # 60 columns of the 220 inside the margin, red
        r = fill.measure([p], 2)
        red = r["channels"][0]
        self.assertAlmostEqual(red["clipped"], 60 / 220, delta=0.03)
        self.assertEqual(r["channels"][1]["clipped"], 0)
        self.assertGreater(red["peak"], fill.HEADROOM)
        self.assertEqual(r["recommended"], 1)

    def test_too_full_without_clipping_is_over_the_line(self):
        r = fill.measure([self.picture(60000, 60000, 60000)], 2)  # 0.879 of the scale at exposure 2: under the line
        self.assertEqual(r["recommended"], 3)
        r = fill.measure([self.picture(64000, 64000, 64000)], 2)
        self.assertEqual(r["recommended"], 1)
        self.assertEqual(r["channels"][0]["clipped"], 0)

    def test_unknown_exposure_falls_back_to_the_plain_level(self):
        r = fill.measure([self.picture(32768, 32768, 32768)], None)
        self.assertEqual((r["basis"], r["recommended"], r["exposure"]), ("level", None, None))
        self.assertAlmostEqual(r["channels"][0]["peak"], 32768 / 65535, places=3)
        self.assertIn("note", r)

    def test_histogram_agrees_with_measure(self):
        rng = np.random.default_rng(5)
        rows = (rng.uniform(0.2, 0.9, (400, 200, 3)) * 65535).astype("<u2")
        h = fill.Histogram()
        for block in np.array_split(rows, 7):
            h.add(block, 2)
        got, want = h.result(2), fill.measure([rows.astype(np.float32)], 2)
        for g, w in zip(got["channels"], want["channels"]):
            self.assertAlmostEqual(g["peak"], w["peak"], delta=0.01)
            self.assertAlmostEqual(g["typical"], w["typical"], delta=0.01)
        self.assertIsNone(fill.Histogram().result(2))


@unittest.skipIf(np is None, "numpy is not installed")
class Live(unittest.TestCase):
    def test_rows_inside_the_windows_only(self):
        keep = livepicture.film_rows(300, 0, 300, 3)  # rows 0..299 = lines 0..897 of a pass at 300 dpi
        self.assertFalse(keep[0] or keep[50])  # the open light before the first window
        self.assertTrue(keep[150])             # line 450, inside the first window (about 295 to 722)

    def test_station_gathers_the_fill_while_a_pass_comes_in(self):
        station = scanner.Station()
        station._pass = {"got": 0, "total": 900, "of_rows": 300, "dpi": 300, "exposure": 1, "start": time.monotonic()}
        station._hist_exposure, station._hist_basis = 1, "film"
        lines = 900
        data = np.full((lines, 5184, 3), 30000, dtype="<u2")
        data[:300] = 65535  # open light before the first window: not counted
        raw = data.tobytes()
        step = 5184 * 6 * 70
        for i in range(0, len(raw), step):
            station._on_data(raw[i : i + step], 3)
        f = station.snapshot()["pass"]["fill"]
        self.assertEqual(f["basis"], "film")
        want = 30000 / scan.FLAT[1][0] * 0.75  # exposure 1: 0xC000 / 65536
        self.assertAlmostEqual(f["channels"][0]["peak"], want, delta=0.01)
        self.assertEqual(f["channels"][0]["clipped"], 0)


if __name__ == "__main__":
    unittest.main()
