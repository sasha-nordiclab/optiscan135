"""Highlights and Shadows (optiscan/picture/lights.py): the light and the dark places of a frame printed for themselves; and in the
editor's open scan (app/scans/openscan.py), on the small pass of tests/editor/test_open_speed.py, that the page and the file have one map."""

import json
import re
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from app.scanning import joins, scanner
from app.scans import openscan
from optiscan.picture import chain, develop, lights, negative
from tests.editor.test_open_speed import WINDOWS, small_pass
from tests.picture.test_develop import WINDOW, W, made_up

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"
PRINT = lights.Print(2.0, 0.0, 1.0, 0.5)


def frame():
    """A dark half and a light half, each with a fine pattern of its own: densities 0.3 and 0.9."""
    d = np.full((240, 360, 3), 0.3, dtype=np.float32)
    d[:, 180:] = 0.9
    d[::8, :] += 0.03
    return d


def made(settings, d=None, **more):
    return chain.render_wide(frame() if d is None else d, chain.clean(settings), *PRINT, **more)


class Prints(unittest.TestCase):
    LIGHT, DARK = np.s_[20:220, 220:340], np.s_[20:220, 20:140]  # off the edge between the halves

    def test_highlights_part_what_is_light_and_leave_the_rest(self):
        plain, down = made({}), made({"highlights": -80})
        self.assertLess(down[self.LIGHT].mean(), plain[self.LIGHT].mean() - 0.05)
        self.assertGreater(np.ptp(down[self.LIGHT]), 1.5 * np.ptp(plain[self.LIGHT]))  # its pattern shows more than before: not a grey laid over it
        self.assertLess(np.abs(down - plain)[self.DARK].max(), 0.004)
        highs = made({"ranges": {"highs": {"brightness": -60}}})
        self.assertLess(np.ptp(highs[self.LIGHT]), np.ptp(plain[self.LIGHT]))  # what the Highs of the tones do there

    def test_shadows_lift_what_is_dark_and_leave_the_rest(self):
        plain, up = made({}), made({"shadows": 80})
        self.assertGreater(up[self.DARK].mean(), 1.5 * plain[self.DARK].mean())
        self.assertLess(np.abs(up - plain)[self.LIGHT].max(), 0.004)

    def test_the_colour_of_a_place_stays(self):
        d = frame()
        d[..., 1] += 0.02  # a faint green, as a print leaves in its whites
        plain, down = made({}, d)[self.LIGHT], made({"highlights": -100}, d)[self.LIGHT]
        self.assertLess(np.abs(down / down[..., 1:2] - plain / plain[..., 1:2]).max(), 0.01)

    def test_shadows_do_not_turn_a_strong_red_black(self):
        """Its green and blue lie below 0 in the wide print; counted as light taken away, they left it darker the more it was lifted."""
        d = np.empty((240, 360, 3), dtype=np.float32)
        d[:] = 0.75, 0.15, 0.15
        red = [float(made({"shadows": s, "saturation": 2.0}, d)[120, 180, 0]) for s in (0, 40, 100)]
        self.assertEqual(red, sorted(red))

    def test_at_zero_nothing_is_changed(self):
        d = frame()
        self.assertTrue(np.array_equal(made({}, d), made({}, d, base=np.zeros(d.shape[:2], dtype=np.float32))))

    def test_render_and_render_wide_agree(self):
        s = chain.clean({"highlights": -60, "shadows": 40, "contrast": 1.6})
        self.assertLess(np.abs(chain.render(frame(), s, *PRINT) - chain.render_wide(frame(), s, *PRINT)).max(), 1e-3)


class Maps(unittest.TestCase):
    def test_a_part_of_the_frame_has_the_map_of_the_whole(self):
        d = frame()
        guide = lights.of(lights.small(d, PRINT.exposure), PRINT)
        whole = lights.base(guide, d, (0, 0, 1, 1), PRINT)
        part = lights.base(guide, d[60:180, 90:270], (90 / 360, 60 / 240, 270 / 360, 180 / 240), PRINT)
        self.assertLess(np.abs(part - whole[60:180, 90:270]).max(), 1e-5)

    def test_the_rows_of_the_sensor_of_a_mirrored_pass(self):
        d = frame()
        d[:100] = 0.5
        guide = lights.of(d, PRINT, mirror=True)  # as the page has it
        self.assertLess(np.abs(lights.base(guide, d[::-1], (0, 0, 1, 1), PRINT, sensor=True)[::-1] - lights.base(guide, d, (0, 0, 1, 1), PRINT)).max(), 1e-5)

    def test_the_blocks_of_an_export_leave_no_seams(self):
        data, gains = made_up(smooth=False), np.ones((W, 3), dtype=np.float32)
        numbers = develop.measure([negative.window(data, *WINDOW)])
        s = {"highlights": -70, "shadows": 30}
        one, many = (develop.render_float(data, WINDOW, 3600, gains, numbers, 1, s, block=b) for b in (10000, 32))
        self.assertLess(np.abs(one - many).max(), 1e-4)
        self.assertGreater(np.abs(one - develop.render_float(data, WINDOW, 3600, gains, numbers, 1, {})).max(), 0.01)


class InTheEditor(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.scans = Path(self.tmp.name) / "scans"
        self.folder = self.scans / "film"
        self.folder.mkdir(parents=True)
        (self.folder / "pass.raw").write_bytes(small_pass())
        (self.folder / joins.CUT_FILE).write_text(json.dumps({"windows": WINDOWS}))
        for target, name, value in ((scanner, "SCANS", self.scans), (openscan, "AUTO_TURN", False), (openscan, "BACKGROUND", False)):
            p = mock.patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_highlights_are_the_same_on_the_page_and_in_the_file(self):
        scan = openscan.Scan(self.folder, True)  # the other side of the film: the rows of the sensor go the other way
        scan.load()
        self.assertIsNone(scan.error)
        scan.put_settings(1, {"highlights": -80})
        s, d = scan.look(scan.settings(1), 1), scan.density[1]
        self.assertIs(s.light, scan.light_map(1))
        self.assertTrue(s.light.mirror)
        words = scan.with_pass(lambda samples, data: develop.developed(data, scan.windows[0], scan.dpi, True, scan.gains, scan.numbers, 1, s))
        k = words.shape[0] // d.shape[0]
        h, w = (min(words.shape[i] // k, d.shape[i]) for i in (0, 1))
        file, page = words[: h * k, : w * k].reshape(h, k, w, k, 3).mean((1, 3)) / 65535, scan.render(1, d)
        self.assertLess(np.abs(file - page[:h, :w]).mean(), 0.004)  # 0.066 with the map laid the wrong way up (2026-12-31)
        self.assertGreater(np.abs(page - scan.render(1, d, {})).max(), 0.02)  # it does something here
        self.assertNotEqual(scan.frame_key(1, s), scan.frame_key(1, scan.look(chain.clean({}), 1)))


class ThePage(unittest.TestCase):
    def test_the_shader_has_the_same_numbers(self):
        shader, page = ((STATIC / "edit" / name).read_text(encoding="utf-8") for name in ("gl.js", "main.js"))

        def pair(name):
            return tuple(float(v) for v in re.search(name + r" = vec2\(([\d.]+), ([\d.]+)\)", shader).groups())

        self.assertEqual((pair("LIGHTS_AT"), pair("DARKS_AT")), (chain.LIGHTS_AT, chain.DARKS_AT))
        for name, text, value in (("CONTRAST", shader, chain.CONTRAST), ("RELIT_FLOOR", shader, chain.RELIT_FLOOR), ("LIGHTS_MOST", page, chain.LIGHTS_MOST), ("DARKS_MOST", page, chain.DARKS_MOST)):
            self.assertEqual(float(re.search(rf"\b{name} = ([\d.]+)", text).group(1)), value, name)


if __name__ == "__main__":
    unittest.main()
