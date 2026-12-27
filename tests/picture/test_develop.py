"""The numbers of a strip and the export of a frame (optiscan/picture/develop.py)
on made-up data."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from optiscan.film import frames

try:
    import numpy as np
except ImportError:  # numpy comes with the extra "editor"
    np = None
else:
    from PIL import Image

    from optiscan.picture import chain, detail, develop, negative

W = frames.WIDTH
WINDOW = (200, 500, 1000, 1180)  # lines, then pixels of the sensor: 300 x 180 samples


def read_tiff(path):
    """(rows x columns x 3 uint16, as written by optiscan/core/tiff.py)."""
    raw = Path(path).read_bytes()
    at = struct.unpack_from("<L", raw, 4)[0]
    tags = {}
    for i in range(struct.unpack_from("<H", raw, at)[0]):
        tag, kind, count = struct.unpack_from("<HHL", raw, at + 2 + 12 * i)
        tags[tag] = struct.unpack_from("<H" if kind == 3 and count == 1 else "<L", raw, at + 10 + 12 * i)[0]
    height, width, offset = tags[257], tags[256], tags[273]
    return np.frombuffer(raw, "<u2", height * width * 3, offset).reshape(height, width, 3)


def made_up(smooth: bool):
    """A pass with a negative in WINDOW: a gentle slope across, a little
    texture along, three colours of different base."""
    rng = np.random.default_rng(5)
    data = np.full((900, W, 3), 600, dtype="<u2")
    x0, x1, y0, y1 = WINDOW
    lag = frames.SHIFT
    yy, xx = np.mgrid[0 : y1 - y0, 0 : x1 - x0]
    base = 12000 + 30000 * (0.5 + 0.5 * np.sin(xx / 150.0 + yy / 250.0))
    if not smooth:
        base = base * rng.uniform(0.9, 1.1, base.shape)
    for c, scale in enumerate((1.0, 0.8, 0.6)):
        # the colour c of line i is read lag lines late: put it there
        data[x0 + lag[c] : x1 + lag[c], y0:y1, c] = (base.T * scale).astype("<u2")
    return data


def strip_pictures(data):
    return [negative.binned(negative.window(data, *WINDOW), 3)] * 2


@unittest.skipIf(np is None, "numpy is not installed")
class WidePass(unittest.TestCase):
    """A pass of 10368 pixels a line made by repeating the pixels across
    gives the pictures of the normal pass."""

    def test_window_and_export_are_those_of_the_normal_pass(self):
        data = made_up(smooth=False)
        wide = np.repeat(data, 2, axis=1)
        x0, x1, y0, y1 = WINDOW
        self.assertTrue(np.array_equal(negative.window(wide, x0, x1, 2 * y0, 2 * y1), negative.window(data, *WINDOW)))
        self.assertEqual(negative.window(wide, x0, x1, 2 * y0, 2 * y1, 7200).shape[0], 2 * (y1 - y0))
        gains = np.ones((W, 3), dtype=np.float32)
        self.assertEqual(stripes_streaks(wide), stripes_streaks(data))
        numbers = develop.measure([negative.window(data, *WINDOW)])
        settings = {"rotation": 0}
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.tif", Path(d) / "b.tif"
            develop.export_frame(data, WINDOW, 3600, False, gains, numbers, 1, settings, a)
            develop.export_frame(wide, (x0, x1, 2 * y0, 2 * y1), 3600, False, np.repeat(gains, 2, axis=0), numbers, 1, settings, b)
            self.assertEqual(a.read_bytes(), b.read_bytes())


@unittest.skipIf(np is None, "numpy is not installed")
class NumbersOfTheWholeFilm(unittest.TestCase):
    """A scan that holds one frame of a film is developed by the numbers of the whole film, not by its own colours."""

    def test_a_frame_takes_the_numbers_of_its_strip(self):
        frame = negative.window(made_up(smooth=True), *WINDOW)
        other = frame * np.array([0.5, 0.8, 1.0], dtype=np.float32)  # the rest of the film: another colour
        film = develop.measure([frame, other])
        alone, within = develop.measure([frame]), develop.measure([frame], film)
        for k in ("low", "high", "balance", "exposure"):
            self.assertEqual(within[k], film[k])
        self.assertNotEqual(alone["low"], film["low"])
        self.assertEqual(within["frames"], film["frames"][:1])  # the frame comes out as it does in the scan of the whole film
        self.assertEqual(len(within["frames"]), 1)

    def test_windows_without_film_are_not_the_film(self):
        """A strip shorter than the holder: the bare light of the empty windows is not the base of the film, nor its
        exposure (a strip of two frames in the holder of six had 65535 as its base in the three colours, and came out blue)."""
        frame = negative.window(made_up(smooth=True), *WINDOW)
        bare = np.full_like(frame, 65535)
        for auto in (False, True):
            film, short = develop.measure([frame, frame], auto=auto), develop.measure([frame, frame, bare, bare, bare, bare], auto=auto)
            for k in ("low", "high", "balance", "exposure"):
                self.assertEqual(short[k], film[k], (auto, k))
            self.assertEqual(short["frames"][:2], film["frames"])
            self.assertEqual(len(short["frames"]), 6)  # a window stays a frame of the scan, whatever is in it
        self.assertEqual(develop.measure([bare], auto=True)["high"], [65535.0] * 3)  # nothing but light: measured as it is


@unittest.skipIf(np is None, "numpy is not installed")
class FilmEndsInAWindow(unittest.TestCase):
    """The light past the end of a strip, in the window the film ends in (0.3.4 took it for the base of the film: blue)."""

    def setUp(self):
        self.film = negative.window(made_up(smooth=False), *WINDOW)  # 180 x 300
        rows = np.random.default_rng(6).normal(1.0, 0.004, (len(self.film), 1, 1))  # each pixel of the line its own level
        self.lights = {"top of the scale": np.full_like(self.film, 65535),
                       "clipped in a longer pass": np.broadcast_to(np.rint(np.array([43344.0, 46275.0, 47531.0]) * rows), self.film.shape).astype(np.float32)}

    def ends_at(self, line, light, slant=0):
        """The frame with the light from `line` on, the end of the film cut `slant` lines askew, one line of it blurred."""
        out, end = self.film.copy(), np.round(line + slant * np.linspace(-0.5, 0.5, len(self.film))).astype(int)
        for row, at in enumerate(end):
            out[row, at:] = light[row, at:]
            out[row, at - 1] = (out[row, at - 1] + light[row, at]) / 2
        return out

    def test_the_numbers_are_of_the_film(self):
        whole = {auto: develop.measure([self.film] * 2, auto=auto) for auto in (False, True)}
        for name, light in self.lights.items():
            for line, slant in ((295, 0), (270, 0), (200, 14), (160, 0), (100, -14), (30, 0)):
                for auto in (False, True):
                    with self.subTest(light=name, line=line, slant=slant, auto=auto):
                        got = develop.measure([self.film] * 2 + [self.ends_at(line, light, slant)] + [light] * 3, auto=auto)
                        for k in ("low", "high"):
                            np.testing.assert_allclose(got[k], whole[auto][k], rtol=0.01)
                        self.assertAlmostEqual(got["exposure"] / whole[auto]["exposure"], 1.0, delta=0.15)
                        self.assertEqual(got["frames"][:2], develop.measure([self.film] * 2, got, auto=auto)["frames"])
                        self.assertEqual(len(got["frames"]), 6)

    def test_a_frame_is_as_light_as_its_film_alone(self):
        strip = develop.measure([self.film] * 2, auto=True)
        for name, light in self.lights.items():
            for line in (250, 160, 90):
                with self.subTest(light=name, line=line):
                    alone, got = (develop.measure([p], strip, auto=True)["frames"][0] for p in (self.film[:, :line], self.ends_at(line, light)))
                    self.assertAlmostEqual(got["shift"], alone["shift"], delta=0.02)
                    self.assertAlmostEqual(got["pivot"], alone["pivot"], delta=0.03)

    def test_one_window_with_little_film_is_all_there_is(self):
        for name, light in self.lights.items():
            with self.subTest(light=name):
                got = develop.measure([self.ends_at(90, light), light], auto=True)
                np.testing.assert_allclose(got["high"], develop.measure([self.film[:, :90]], auto=True)["high"], rtol=0.01)
                self.assertEqual(develop.measure([light, light], auto=True)["high"], np.percentile(negative.inner(light).reshape(-1, 3), negative.HIGH, axis=0).tolist())

    def test_light_of_the_longest_exposures(self):
        """At exposure 8 clipped light reads 20480, 20992, 21888 on a 135i, less than the film's base in red."""
        rows = np.random.default_rng(8).normal(1.0, 0.004, (len(self.film), 1, 1))
        light = np.broadcast_to(np.rint(np.array([20480.0, 20992.0, 21888.0]) * rows), self.film.shape).astype(np.float32)
        film = self.film * np.array([1.0, 0.45, 0.3], dtype=np.float32)  # the orange of a colour negative
        half = film.copy()
        half[:, 160:] = light[:, 160:]
        whole = develop.measure([film] * 2, auto=True)
        for got in (develop.measure([film, film, half, light], auto=True), develop.measure([film[:, :160], half], auto=True)):
            np.testing.assert_allclose(got["high"], whole["high"], rtol=0.01)

    def test_a_turned_frame(self):
        """The frames of a holder pushed by hand are turned: the lines run the other way."""
        turned = np.rot90(self.ends_at(160, self.lights["clipped in a longer pass"]))
        self.assertAlmostEqual(negative.without_light(turned)[1], negative.without_light(np.rot90(turned, -1))[1], delta=0.01)
        self.assertAlmostEqual(negative.without_light(turned)[1], 0.5, delta=0.05)

    def test_film_is_no_light(self):
        """The clear base of a black and white film reads as much as clipped light: it has grain, and is kept as it is."""
        clear = np.random.default_rng(7).normal(47000.0, 60.0, self.film.shape).astype(np.float32)
        for p in (self.film, clear):
            self.assertIs(negative.without_light(p)[0], p)
        self.assertFalse(negative.open_light(np.rint(clear / 20) * 20).any())  # the same sample twice by chance is not enough


@unittest.skipIf(np is None, "numpy is not installed")
class NumbersWhateverTheSize(unittest.TestCase):
    """A frame gives the same numbers however many pixels its picture has: a 300 dpi preview binned to 100 dpi once
    kept 64 samples a frame inside a margin of 40 pixels, and its strip numbers were the ends of those."""

    def frame(self):
        return negative.window(made_up(smooth=False), *WINDOW)  # 180 x 300

    def assertClose(self, a, b, rel):
        np.testing.assert_allclose(np.asarray(a, dtype=float), np.asarray(b, dtype=float), rtol=rel)

    def test_one_frame_at_three_sizes(self):
        small = negative.binned(self.frame(), 2)  # 90 x 150, as a frame of a preview at 100 dpi
        got = [develop.measure([np.repeat(np.repeat(small, k, axis=0), k, axis=1)]) for k in (1, 3, 12)]
        for numbers in got[1:]:
            self.assertClose(numbers["low"], got[0]["low"], 0.03)
            self.assertClose(numbers["high"], got[0]["high"], 0.03)
            self.assertClose(numbers["exposure"], got[0]["exposure"], 0.03)
            for k in ("black", "white", "pivot"):
                self.assertAlmostEqual(numbers["frames"][0][k], got[0]["frames"][0][k], delta=0.02)

    def test_lines_of_no_pass_are_left_out(self):
        frame = self.frame()
        holed = frame.copy()
        holed[:, :40] = 0     # a window of a scan frame by frame that lies 40 lines off its frame
        holed[:, 40:46] = 620  # and the holder
        clean, got = develop.measure([frame[:, 46:]]), develop.measure([holed])
        for k in ("low", "high"):
            self.assertClose(got[k], clean[k], 0.001)
        self.assertAlmostEqual(got["frames"][0]["white"], clean["frames"][0]["white"], delta=0.001)
        self.assertIs(negative.film_only(frame), frame)


@unittest.skipIf(np is None, "numpy is not installed")
class ExportWithRangesAndCurves(unittest.TestCase):
    def test_a_curve_and_a_range_change_the_export_in_their_direction(self):
        data = made_up(smooth=True)
        numbers = develop.measure([negative.window(data, *WINDOW)])
        gains = np.ones((W, 3), dtype=np.float32)
        lift = {"rotation": 0, "curves": {"master": [[0, 0], [0.5, 0.7], [1, 1]]},
                "ranges": {"shadows": {"cmy": [0, 0, 0], "brightness": 30}}}
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "plain.tif", Path(d) / "lift.tif"
            develop.export_frame(data, WINDOW, 3600, False, gains, numbers, 1, {"rotation": 0}, a)
            develop.export_frame(data, WINDOW, 3600, False, gains, numbers, 1, lift, b)
            plain, lifted = read_tiff(a).astype(np.int32), read_tiff(b).astype(np.int32)
        self.assertEqual(plain.shape, lifted.shape)
        self.assertGreater(float((lifted - plain).mean()), 1000.0)   # lighter overall
        self.assertGreater(float((lifted >= plain).mean()), 0.9)     # and hardly anywhere darker (the chroma squeeze can move a channel of a very saturated pixel)


@unittest.skipIf(np is None, "numpy is not installed")
class ExportWithDetail(unittest.TestCase):
    def setUp(self):
        self.data = made_up(smooth=False)
        self.numbers = develop.measure([negative.window(self.data, *WINDOW)])
        self.gains = np.ones((W, 3), dtype=np.float32)
        self.settings = {"rotation": 90, "sharpen": 40, "grain": -20, "microcontrast": 30}

    def test_blocks_leave_no_seams(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "a.tif", Path(d) / "b.tif"
            develop.export_frame(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, self.settings, a, block=32)
            develop.export_frame(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, self.settings, b, block=10000)
            self.assertEqual(a.read_bytes(), b.read_bytes())
            plain = Path(d) / "p.tif"
            develop.export_frame(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, {"rotation": 90}, plain)
            self.assertNotEqual(a.read_bytes(), plain.read_bytes())  # the detail work is in the TIFF

    def test_a_region_equals_the_same_place_of_the_whole(self):
        s = chain.clean({"sharpen": 40, "grain": 30})
        rows, cols = develop.frame_size(WINDOW, 3600, W)
        whole = develop.render_float(self.data, WINDOW, 3600, self.gains, self.numbers, 1, s)
        grain = detail.measure_grain(whole)
        whole = develop.render_float(self.data, WINDOW, 3600, self.gains, self.numbers, 1, s, None, grain)
        a, b, c, d = 40, 120, 60, 200
        m = detail.margin()
        region = (max(0, a - m), min(rows, b + m), max(0, c - m), min(cols, d + m))
        part = develop.render_float(self.data, WINDOW, 3600, self.gains, self.numbers, 1, s, region, grain)
        part = part[a - region[0] : b - region[0], c - region[2] : d - region[2]]
        self.assertLess(float(np.abs(part - whole[a:b, c:d]).max()), 3 / 65535 + 1e-4)

    def test_pre_box_follows_mirror_and_rotation(self):
        shape = (40, 70)
        for mirror in (False, True):
            for rotation in (0, 90, 180, 270):
                img = np.arange(40 * 70, dtype=np.int32).reshape(shape)
                final = develop.orient(img, mirror, rotation)
                box = (5, 30, 3, 20)  # x0, x1, y0, y1 of the final picture
                r0, r1, c0, c1 = develop.pre_box(shape, mirror, rotation, box)
                again = develop.orient(img[r0:r1, c0:c1], mirror, rotation)
                self.assertTrue(np.array_equal(again, final[3:20, 5:30]), (mirror, rotation))

    def test_jpeg_and_instagram_files(self):
        s = chain.clean(self.settings)
        words = develop.developed(self.data, WINDOW, 3600, False, self.gains, self.numbers, 1, s)
        with tempfile.TemporaryDirectory() as d:
            full = Path(d) / "full.jpg"
            develop.save_jpeg(develop.to_8bit(words), full, 95, 3600, "OpticFilm 135")
            insta = Path(d) / "insta.jpg"
            develop.save_jpeg(develop.instagram_image(words, "white"), insta, 92)
            with Image.open(full) as f, Image.open(insta) as i:
                self.assertEqual(f.size, (words.shape[1], words.shape[0]))
                self.assertIn("icc_profile", f.info)
                self.assertEqual(tuple(map(round, f.info["dpi"])), (3600, 3600))
                self.assertEqual([f.getexif()[tag] for tag in (0x010F, 0x0110, 0x011A, 0x0128)], ["Plustek", "OpticFilm 135", 3600, 2])
                self.assertEqual(i.info["jfif_unit"], 0)  # a post has no resolution on the film
                self.assertEqual(i.size, (1080, 1350))  # the frame is turned: a portrait, padded


def stripes_streaks(data):
    from optiscan.picture import stripes
    return stripes.streaks(data) is None


@unittest.skipIf(np is None, "numpy is not installed")
class Develop(unittest.TestCase):
    def setUp(self):
        self.data = made_up(smooth=True)
        self.numbers = develop.measure([negative.window(self.data, *WINDOW)])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)

    def export(self, settings=None, **kw):
        path = Path(self.tmp.name) / "frame.tif"
        size = develop.export_frame(self.data, WINDOW, 3600, False, None, self.numbers, 1, chain.clean(settings), path, **kw)
        return read_tiff(path), size

    def test_numbers_go_through_json(self):
        pics = [negative.window(self.data, *WINDOW)] * 2
        numbers = develop.measure(pics)
        again = json.loads(json.dumps(numbers))
        self.assertEqual(numbers, again)
        self.assertEqual(len(again["frames"]), 2)
        self.assertEqual(set(again["frames"][0]), {"black", "white", "pivot"})
        d = develop.density(pics[0], numbers)
        self.assertTrue(np.array_equal(d, develop.density(pics[0], again)))

    def test_export_is_the_render_of_the_density(self):
        settings = {"cmy": [0, 10, 0], "brightness": 12, "contrast": 2.2, "saturation": 0.9}
        got, size = self.export(settings, block=64)  # several blocks, so that the seams show
        picture = negative.window(self.data, *WINDOW)
        want = develop.burn(develop.render_wide(develop.density(picture, self.numbers), self.numbers, 1, chain.clean(settings)), None)
        self.assertEqual(size, (300, 180))
        self.assertEqual(got.shape, want.shape)
        # the file holds the render rounded to 16 bits
        self.assertLessEqual(float(np.abs(got / 65535.0 - want).max()), 1.0 / 65535)

    def test_export_matches_the_preview(self):
        # The editor shows the strip binned 3 x 3. On a smooth frame the render
        # is nearly straight over three samples, so the mean of the full-size
        # render is the render of the mean up to the curvature of the tone
        # curves: 0.01 of full scale is well above that here and well below
        # a visible difference.
        got, _ = self.export()
        preview = develop.burn(develop.render_wide(develop.density(negative.binned(negative.window(self.data, *WINDOW), 3), self.numbers),
                                 self.numbers, 1, chain.clean(None)), None)
        h, w = preview.shape[:2]
        mean = (got[: h * 3, : w * 3] / 65535.0).reshape(h, 3, w, 3, 3).mean(axis=(1, 3))
        self.assertLess(float(np.abs(mean - preview).max()), 0.01)

    def test_rotation_turns_the_picture(self):
        plain, _ = self.export()
        for rotation, shape in ((90, (300, 180)), (180, (180, 300)), (270, (300, 180))):
            got, (width, height) = self.export({"rotation": rotation})
            self.assertEqual(got.shape[:2], shape)
            self.assertEqual((height, width), shape)
            self.assertTrue(np.array_equal(got, np.rot90(plain, -rotation // 90)))

    def test_mirror_turns_the_rows_over(self):
        path = Path(self.tmp.name) / "m.tif"
        develop.export_frame(self.data, WINDOW, 3600, True, None, self.numbers, 1, chain.clean(None), path, block=50)
        plain, _ = self.export()
        self.assertTrue(np.array_equal(read_tiff(path), plain[::-1]))


@unittest.skipIf(np is None, "numpy is not installed")
class Touched(unittest.TestCase):
    """What the editor's dust repair stands on: points that follow the turn of a frame, the burn of sRGB words into
    another space, and the whole frame handed over just before it is written."""

    def setUp(self):
        self.data = made_up(smooth=False)
        self.numbers = develop.measure([negative.window(self.data, *WINDOW)])
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        profile = develop.srgb_profile()  # made anew it carries the second it was made in: one for the files that are compared
        p = mock.patch.object(develop, "srgb_profile", mock.Mock(return_value=profile))
        p.start()
        self.addCleanup(p.stop)

    def test_points_follow_orient_both_ways(self):
        shape = (5, 7)
        rows = np.broadcast_to(np.arange(5)[:, None], shape)
        cols = np.broadcast_to(np.arange(7)[None, :], shape)
        for mirror in (False, True):
            for rotation in (0, 90, 180, 270):
                r, c = develop.orient(rows, mirror, rotation), develop.orient(cols, mirror, rotation)
                for y in range(r.shape[0]):
                    for x in range(r.shape[1]):  # the centre of pixel (x, y) of the turned frame
                        at = develop.unoriented(shape, mirror, rotation, x + 0.5, y + 0.5)
                        self.assertEqual((at[0] - 0.5, at[1] - 0.5), (r[y, x], c[y, x]), (mirror, rotation, x, y))
                        self.assertEqual(develop.oriented(shape, mirror, rotation, *at), (x + 0.5, y + 0.5))

    def test_reburned_is_the_other_burn_of_the_same_frame(self):
        s = chain.clean({"brightness": 5, "saturation": 1.4})
        srgb = develop.developed(self.data, WINDOW, 3600, True, None, self.numbers, 1, s)
        pro = develop.developed(self.data, WINDOW, 3600, True, None, self.numbers, 1, s, space="prophoto")
        self.assertIs(develop.reburned(srgb, None), srgb)
        self.assertIs(develop.reburned(srgb, "srgb"), srgb)
        got = develop.reburned(srgb, "prophoto")
        self.assertEqual((got.dtype, got.shape), (pro.dtype, pro.shape))
        off = np.abs(got.astype(np.int32) - pro.astype(np.int32))
        self.assertLessEqual(float(np.median(off)), 2)
        self.assertLess(int(off.max()), 600)  # the few pixels beyond the limits of colour.expand
        self.assertLess(float((off > 66).mean()), 0.01)
        self.assertGreater(int(np.abs(srgb.astype(np.int32) - pro.astype(np.int32)).max()), 2000)  # the two burns do differ

    def test_touch_gets_the_frame_as_it_is_written(self):
        for settings in ({"rotation": 90}, {"rotation": 90, "sharpen": 40}):  # written in blocks, and filtered as one piece
            s = chain.clean(settings)
            seen = []

            def touch(words):
                seen.append((words.shape, words.dtype.str, words[3, 5].copy()))
                words[np.array([3, 4]), np.array([5, 6])] = np.array([[1, 2, 3], [4, 5, 6]], dtype="<u2")

            plain, touched, again = (Path(self.tmp.name) / name for name in ("plain.tif", "touched.tif", "again.tif"))
            develop.export_frame(self.data, WINDOW, 3600, True, None, self.numbers, 1, s, plain, space="srgb")
            develop.export_frame(self.data, WINDOW, 3600, True, None, self.numbers, 1, s, touched, space="srgb", touch=touch)
            develop.export_frame(self.data, WINDOW, 3600, True, None, self.numbers, 1, s, again, space="srgb", touch=None)
            was, now = read_tiff(plain), read_tiff(touched)
            self.assertEqual(len(seen), 1)
            self.assertEqual(seen[0][:2], (was.shape, "<u2"))  # mirrored and turned already
            self.assertTrue(np.array_equal(seen[0][2], was[3, 5]))
            self.assertEqual((now[3, 5].tolist(), now[4, 6].tolist()), ([1, 2, 3], [4, 5, 6]))
            now = now.copy()
            now[3, 5], now[4, 6] = was[3, 5], was[4, 6]
            self.assertTrue(np.array_equal(now, was))  # nothing else moved
            self.assertEqual(again.read_bytes(), plain.read_bytes())
            self.assertTrue(np.array_equal(was, develop.developed(self.data, WINDOW, 3600, True, None, self.numbers, 1, s)))

    def test_code_is_a_short_text_that_stays(self):
        self.assertEqual(develop.code(), develop.code())
        self.assertEqual(len(develop.code()), 12)


class Slide(unittest.TestCase):
    """A positive film (E6): the picture is the light the film lets through."""

    def picture(self):
        rng = np.random.default_rng(3)
        return rng.uniform(300.0, 60000.0, (300, 260, 3))

    def test_the_default_settings_give_the_light_of_the_film(self):
        p = self.picture()
        n = develop.measure([p], positive=True)
        self.assertTrue(n["positive"])
        self.assertEqual(len(set(n["high"])), 1)  # one white for the three colours: no balance from the picture
        self.assertEqual((n["exposure"], n["frames"][0]["black"], n["frames"][0]["white"]), (1.0, 0.0, 1.0))
        v = develop.render(develop.density(p, n), n, 1, chain.slide(chain.clean(None)))
        floor = 10.0**-chain.RANGE
        t = (develop.slide_light(p, n["high"]) - floor) / (1.0 - floor)
        self.assertLess(np.abs(v - np.where(t <= 0.0031308, t * 12.92, 1.055 * t ** (1 / 2.4) - 0.055)).max(), 1e-4)

    def test_a_contrast_below_the_default_is_kept_as_the_page_shows_it(self):
        # chain.slide counts a slide's contrast from the film's own (contrast / CONTRAST), as ring.js slide() does for
        # the shader; the file must not clamp it again to LIMITS (0.5): sliders 0.5 to 0.9 once gave the same file.
        d = np.random.default_rng(5).random((64, 3)).astype(np.float32)
        for render in (chain.render, chain.render_wide):
            flat, less = (render(d, chain.slide(chain.clean({"contrast": c})), 1.0, 0.0, 1.0, 0.4) for c in (0.6, 0.9))
            self.assertGreater(np.abs(flat - less).max(), 1e-3, render.__name__)
            self.assertLess(np.abs(flat - 0.4).mean(), np.abs(less - 0.4).mean(), render.__name__)  # flatter: nearer the pivot

    def test_a_lighter_place_of_the_film_is_lighter_in_the_picture(self):
        p = np.full((300, 260, 3), 2000.0)
        p[:, 130:] = 40000.0
        n = develop.measure([p], positive=True)
        v = develop.render(develop.density(p, n), n, 1, chain.slide(chain.clean(None)))
        self.assertLess(v[150, 50].mean(), v[150, 200].mean())
        p += np.random.default_rng(4).normal(0.0, 50.0, p.shape)  # film has grain: a clear place without any is the light itself (negative.open_light)
        negative_numbers = develop.measure([p])
        w = develop.render(develop.density(p, negative_numbers), negative_numbers, 1, chain.clean(None))
        self.assertGreater(w[150, 50].mean(), w[150, 200].mean())  # the same samples as a negative: the other way

    def test_a_scan_of_some_frames_takes_the_white_of_the_whole_film(self):
        strip = develop.measure([self.picture()], positive=True)
        n = develop.measure([np.full((300, 260, 3), 9000.0)], strip, positive=True)
        self.assertEqual(n["high"], strip["high"])

class NothingInTheWindow(unittest.TestCase):
    def test_a_black_picture_gives_numbers(self):
        """An 8200i's holder between two frames: NaN went out in the page's JSON and no scan opened (2026-12-21)."""
        for value in (0, 1, 65535):
            m = develop.measure([np.full((200, 288, 3), value, dtype="<u2")], auto=True)
            json.dumps(m, allow_nan=False)


class AutoGrey(unittest.TestCase):
    """measure_auto: the film's own grey line from the base of the strip, nothing matched between the pictures."""

    BASE = np.array([40000.0, 20000.0, 11000.0])

    def picture(self, greens, tint=(0.0, 0.0, 0.0)):
        """A frame of flat patches side by side: grey places of the film at the densities of green given, `tint` added."""
        a, b, c, d = develop.AUTO_LINE
        out = np.empty((120, 60 * len(greens), 3))
        for i, g in enumerate(greens):
            foot = 1.0 - np.exp(-g / develop.AUTO_FOOT)
            dens = np.array([a * g + b * foot, g, c * g + d * foot]) + np.asarray(tint) * (g > 0)
            out[:, 60 * i : 60 * (i + 1)] = self.BASE * 10.0 ** -dens
        return out

    def test_grey_places_of_the_film_come_out_grey(self):
        p = self.picture([0.0, 0.2, 0.5, 0.8, 1.1])
        n = develop.measure_auto([p])
        v = develop.render(develop.density(p, n, 1), n, 1, {})
        for i in range(5):
            r, g, b = v[60, 60 * i + 30]
            self.assertLess(max(r, g, b) - min(r, g, b), 0.02, i)

    def test_a_strip_of_one_colour_keeps_it(self):
        warm = (0.0, 0.0, -0.12)  # less density of blue: a warm light
        pics = [self.picture([0.0, 0.3, 0.6, 0.9, 1.1], warm) for _ in range(3)]
        n = develop.measure_auto(pics)
        r, g, b = develop.render(develop.density(pics[0], n, 1), n, 1, {})[60, 150]
        self.assertGreater(r - b, 0.05)

    def test_a_frame_alone_takes_the_film_from_its_strip(self):
        strip = develop.measure_auto([self.picture([0.0, 0.3, 0.6, 0.9, 1.1])])
        alone = self.picture([0.3, 0.5, 0.7, 0.9, 1.0])  # nothing black in it
        n = develop.measure_auto([alone], strip)
        for k in ("low", "high", "balance", "exposure"):
            self.assertEqual(n[k], strip[k])
        v = develop.render(develop.density(alone, n, 1), n, 1, {})
        r, g, b = v[60, 30]
        self.assertLess(max(r, g, b) - min(r, g, b), 0.02)

    def test_a_light_frame_is_moved_darker_than_a_dark_one(self):
        light, dark = self.picture([0.0, 0.8, 0.9, 1.0, 1.1]), self.picture([0.0, 0.1, 0.2, 0.3, 1.1])
        n = develop.measure_auto([light, dark])
        self.assertLess(n["frames"][0]["shift"], n["frames"][1]["shift"])

    def test_the_black_and_the_white_of_a_frame_are_measured_on_the_curve_it_is_drawn_with(self):
        light, dark = self.picture([0.12, 0.8, 0.9, 1.0, 1.1]), self.picture([0.0, 0.1, 0.2, 0.3, 1.1])
        n = develop.measure_auto([light, dark])
        f = n["frames"][0]
        self.assertLess(f["shift"], -0.02)
        d = develop.auto_density(develop.negative.film_only(light), n, f["shift"])
        x = develop.negative.linear(develop.as_picture(d), develop._LOW, develop._HIGH, chain.RANGE, develop._ONE, n["exposure"], 0.0)
        np.testing.assert_allclose((f["black"], f["white"]), develop.negative.ends(x), rtol=1e-6)
        flat = develop.auto_density(develop.negative.film_only(light), n)
        plain = develop.as_picture(np.clip(flat + f["shift"], 0, 1))
        self.assertNotAlmostEqual(f["black"], develop.negative.ends(develop.negative.linear(plain, develop._LOW, develop._HIGH, chain.RANGE, develop._ONE, n["exposure"], 0.0))[0], places=6)

    def test_a_very_grainy_post_is_written_too(self):
        noise = np.random.default_rng(1).integers(0, 256, (1350, 1080, 3), dtype=np.uint8)
        with tempfile.TemporaryDirectory() as t:
            self.assertGreater(develop.save_jpeg(noise, Path(t) / "a.jpg", 92), 1080 * 1350)
            with Image.open(Path(t) / "a.jpg") as p:
                self.assertEqual(p.size, (1080, 1350))
                p.load()

    def test_the_shadows_of_a_frame_made_darker_are_kept(self):
        d = np.linspace(0.0, 1.0, 2001)
        for shift in (-0.05, -0.24, -0.4):
            out = develop.moved(d, shift)
            self.assertEqual(out[0], 0.0)                                  # the film's base stays black
            self.assertTrue((np.diff(out) > 0).all(), shift)               # nothing falls together (36 % of a frame did)
            above = d >= develop.TOE * -shift
            np.testing.assert_allclose(out[above], d[above] + shift, atol=1e-9)
            self.assertLess(np.abs(np.diff(out, 2)).max(), 1e-5)           # no corner where the two meet
        np.testing.assert_array_equal(develop.moved(d, 0.1), np.clip(d + 0.1, 0.0, 1.0))

    def test_the_purity_step_of_the_chain_is_undone(self):
        d = np.random.default_rng(1).uniform(0.0, 1.0, (4, 5, 3))
        u = develop.unpure(d)
        back = u + 3.0 * chain.PURITY * (u - u.mean(axis=-1, keepdims=True))
        np.testing.assert_allclose(back, d, atol=1e-9)


if __name__ == "__main__":
    unittest.main()


class StockGrey(unittest.TestCase):
    """A film of negative.STOCKS keeps the colour of a strip that is mostly one colour: its grey is the film's own."""

    def strip(self):
        import numpy as np

        from optiscan.picture import negative
        a, b, c, d = negative.STOCKS["kodak-gold"]
        rng = np.random.default_rng(3)
        green = rng.uniform(0.0, 1.0, (300, 400))
        green[20:30, 100:300], green[40:50, 100:300] = 0.0, 1.0  # the base and the densest place are on the strip
        density = np.stack([a * green + b, green, c * green + d], axis=-1)
        density[20:30, 100:300] = 0.0
        warm = np.zeros((300, 400), dtype=bool)
        warm[60:, :] = True  # four fifths of the strip are warm: less density in blue (a room with wood and bread)
        density[..., 2] -= 0.2 * warm * (green > 0.3)
        high = np.array([40000.0, 20000.0, 10000.0])
        return high * 10.0 ** -np.clip(density, 0.0, None), warm

    def test_the_grey_of_the_film_stays_grey_on_a_warm_strip(self):
        import numpy as np

        from optiscan.picture import develop
        picture, warm = self.strip()
        grey = ~warm
        grey[20:30, 100:300] = False

        def spread(numbers):
            d = develop.density(picture, numbers)[grey]
            return float(np.abs(d[:, 2] - d[:, 1]).mean()), float(np.abs(d[:, 0] - d[:, 1]).mean())

        blue, red = spread(develop.measure([picture], stock="kodak-gold"))
        self.assertLess(blue, 0.02)
        self.assertLess(red, 0.02)
        blue_by_the_strip, _ = spread(develop.measure([picture]))
        self.assertGreater(blue_by_the_strip, 3 * blue)  # the colours of the strip taken for a cast: the grey goes blue

    def test_the_numbers_are_otherwise_those_of_the_strip(self):
        from optiscan.picture import develop
        picture, _ = self.strip()
        own, stock = develop.measure([picture]), develop.measure([picture], stock="kodak-gold")
        for k in ("low", "high", "exposure"):
            self.assertEqual(own[k], stock[k])
        self.assertNotEqual(own["balance"], stock["balance"])

    def test_every_stock_gives_a_balance_that_rises(self):
        import numpy as np

        from optiscan.picture import negative
        low, high = np.array([4000.0, 1300.0, 400.0]), np.array([44000.0, 20000.0, 11000.0])
        for stock in negative.STOCKS:
            rows = negative.stock_balance(low, high, stock)
            self.assertEqual(rows.shape, (negative.STOCK_KNOTS, 3), stock)
            self.assertTrue((np.diff(rows, axis=0) >= 0).all(), stock)
            self.assertEqual(rows[0].tolist(), [0.0] * 3, stock)
            self.assertEqual(rows[-1].tolist(), [1.0] * 3, stock)
            d = negative.bend(np.linspace(0, 1, 50)[:, None].repeat(3, axis=1), rows)
            self.assertTrue((np.diff(d, axis=0) >= 0).all(), stock)
        self.assertTrue(set(negative.MEASURED_STOCKS) <= set(negative.STOCKS))
