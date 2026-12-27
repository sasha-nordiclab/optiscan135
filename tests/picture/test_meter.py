"""The measure of a prescan, on made-up data, and the start of a second scan."""

import struct
import unittest
import zlib
from array import array

from optiscan.film import frames, meter, preview
from optiscan.plustek.chip.sequence import Aborted
from optiscan.plustek.sequences import calibrate, scan

W = frames.WIDTH
LIT = [(288, 714), (736, 1161), (1184, 1609), (1632, 2056), (2080, 2503), (2526, 2950)]


def prescan(levels) -> memoryview:
    """A pass at 300 dpi: holder at 620, window n filled with levels[n]."""
    data = array("H", [620]) * (3019 * W * 3)
    a, b = frames.ACROSS
    for (first, last), level in zip(LIT, levels):
        for c, lag in enumerate(frames.shift(300)):
            for line in range(first + lag, last + lag):
                data[(line * W + a) * 3 + c : (line * W + b) * 3 + c : 3] = array("H", [level[c]]) * (b - a)
    return frames.words(data.tobytes())


class Exposure(unittest.TestCase):
    def test_share_of_the_converter(self):
        # open light reads the level of the table; the gain codes bring it to 3/4 of full scale
        self.assertAlmostEqual(meter.converter_share(scan.FLAT[1][0], 0, 1), 0.75)
        self.assertAlmostEqual(meter.converter_share(scan.FLAT[1][2] / 4, 2, 2), 0.375)
        self.assertAlmostEqual(meter.converter_share(scan.FLAT[1][1] / 4, 1, 4), 0.5)  # half of full scale above 2

    def test_longest_exposure_of_one_pass(self):
        self.assertEqual(meter.longest_exposure((49096, 22314, 12841)), 3)  # the strip of 2026-12-07: 0.72 at 2 and 3, 0.96 at 4
        self.assertEqual(meter.longest_exposure((40000, 40000, 40000)), 4)
        self.assertEqual(meter.longest_exposure((60000, 100, 100)), 3)  # 0.88 at 2 and at 3: the gain codes aim lower above 2
        self.assertEqual(meter.longest_exposure((100, 100, 65535)), 1)  # 0.91 at 2: above the headroom
        self.assertEqual(meter.longest_exposure((65535,) * 3), 1)

    def test_exposure_of_a_frame_on_its_own(self):
        # gain codes at half of full scale throughout: share = sample / table level x exposure / 2
        self.assertEqual(meter.frame_exposure((49096, 22314, 12841)), 3)
        self.assertEqual(meter.frame_exposure((30000, 14000, 8000)), 6)   # 0.88
        self.assertEqual(meter.frame_exposure((20000, 9000, 5000)), 8)
        self.assertEqual(meter.frame_exposure((65535,) * 3), 2)

    def test_lines_of_the_pass_that_counts(self):
        self.assertEqual(meter.to_3600(1234, 3600), 1234)
        # the windows of the recording, as frames.py expects them at 300 dpi, come back to their lines
        for (first, last), (a, b) in zip(frames.WINDOWS, frames._windows(300)):
            self.assertLess(abs(meter.to_3600(a, 300) - first), 7)
            self.assertLess(abs(meter.to_3600(b, 300) - last), 7)


class Measure(unittest.TestCase):
    def test_frames_of_a_prescan(self):
        levels = [(48000, 22000, 13000)] * 5 + [(30000, 14000, 8000)]
        result = meter.measure(prescan(levels))
        self.assertEqual(result["dpi"], 300)
        self.assertEqual(result["base"], [48000, 22000, 13000])
        self.assertEqual([f["lines"] for f in result["frames"]], LIT)
        self.assertEqual([f["peak"] for f in result["frames"]], levels)
        self.assertEqual([f["dense"] for f in result["frames"]], levels)
        self.assertEqual([f["exposure"] for f in result["frames"]], [3] * 5 + [6])
        self.assertEqual(result["exposure"], 3)
        # five windows are clear film all over and are measured whole; the sixth has a picture
        self.assertEqual([f["clear_lines"] for f in result["frames"]], [1.0] * 5 + [0.0])
        self.assertEqual([f["frame_exposure"] for f in result["frames"]], [3] * 5 + [6])
        self.assertEqual(result["frames"][5]["cut_off"], {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 6: 0.0, 8: 1.0})
        first = result["frames"][0]["pass"]
        self.assertEqual(first["exposure"], 3)
        self.assertEqual(first["pixels"], (frames.ACROSS[0] - 20, frames.ACROSS[1] + 20))
        a, b = meter.to_3600(288, 300), meter.to_3600(714, 300)
        self.assertEqual((first["first_line"], first["lines"]), (a - 200, b - a + 400 + 25))
        said = []
        meter.report(result, said.append)
        self.assertIn("exposures 3, 3, 3, 3, 3, 6", " ".join(said))

    def test_clear_film_between_frames_is_left_out(self):
        s = prescan([(30000, 14000, 8000)] * 6)
        data = array("H", s.tobytes())
        a, b = frames.ACROSS
        for c, lag in enumerate(frames.shift(300)):       # a gap of clear film across the first window
            for line in range(500 + lag, 530 + lag):
                data[(line * W + a) * 3 + c : (line * W + b) * 3 + c : 3] = array("H", [(48000, 22000, 13000)[c]]) * (b - a)
        f = meter.measure(frames.words(data.tobytes()))["frames"][0]
        self.assertEqual(f["peak"], (48000, 22000, 13000))
        self.assertEqual(f["picture_peak"], (30000, 14000, 8000))
        self.assertGreater(f["clear_lines"], 0.05)
        self.assertEqual((f["exposure"], f["frame_exposure"]), (3, 6))

    def test_no_window(self):
        result = meter.measure(frames.words(bytes(100 * W * 6)))
        self.assertEqual((result["frames"], result["exposure"]), ([], None))


class Preview(unittest.TestCase):
    def test_tone(self):
        t = preview.table(48000, 3000)
        self.assertEqual((t[48000], t[60000], t[3000], t[1000]), (0, 0, 255, 255))  # film base black, densest place white
        self.assertTrue(all(t[v] >= t[v + 1] for v in range(1, 65535)))

    def test_picture_of_a_prescan(self):
        s = prescan([(48000, 22000, 13000)] * 5 + [(30000, 14000, 8000)])
        width, height, rows = preview.picture(s, meter.measure(s))
        self.assertEqual(height, (frames.ACROSS[1] - frames.ACROSS[0]) // 12)
        self.assertEqual(width, sum(b - a for a, b in LIT) + 5 * preview.GAP)
        self.assertEqual(bytes(rows[5][:3]), b"\x00\x00\x00")       # clear film
        self.assertEqual(bytes(rows[5][-3:]), b"\xff\xff\xff")      # the densest place of the strip
        data = preview.png(width, height, rows)
        self.assertEqual(data[:8], b"\x89PNG\r\n\x1a\n")
        self.assertEqual(struct.unpack(">LL", data[16:24]), (width, height))
        self.assertEqual(len(zlib.decompress(data[data.index(b"IDAT") + 4 : -16])), height * (width * 3 + 1))


class PerChannel(unittest.TestCase):
    def test_channel_exposures(self):
        level = scan.FLAT[1]
        peak = (level[0] * 0.48, level[1] * 0.22, level[2] * 0.12)
        self.assertEqual(meter.channel_exposures(peak), (3, 4, 8))
        self.assertEqual(meter.channel_exposures(tuple(v * 2 for v in level)), (1, 1, 1))  # twice open light: nothing fits, 1

    def test_open_light_of_a_brighter_lamp_shortens_that_colour(self):
        level = scan.FLAT[1]
        peak = (level[0] * 0.48, level[1] * 0.22, level[2] * 0.111)
        self.assertEqual(meter.channel_exposures(peak)[2], 12)
        brighter = (meter.OPEN_UNIT[0], meter.OPEN_UNIT[1], 40500)  # blue LEDs added, 2026-12-11
        self.assertEqual(meter.channel_exposures(peak, brighter), (3, 4, 8))
        self.assertLess(meter.channel_limits(peak, open_unit=brighter)[2], meter.channel_limits(peak)[2])

    def test_a_lower_shading_level_shortens_the_limits(self):
        """A 135i's shading table brings open light 22 to 25 % lower than the 135's: the same sample is that much more
        of the light, and its exposure that much shorter. With the 135's level the first 135i owner's strip got 4.8
        for red, where 3.9 keeps its thinnest place below HEADROOM (2026-12-21)."""
        from optiscan.plustek import models
        peak, light = (37790, 16941, 10237), (20096, 27599, 25067)   # the owner's preview, frame 1, and his white line
        self.assertEqual(meter.frame_plan(peak, 8, light)["limits"], [4.8, 9.8, 12])
        own = meter.frame_plan(peak, 8, light, scan.flat(models.OF135I)[1])
        self.assertEqual(own["exposure"], 3.9)
        self.assertEqual(meter.frame_plan(peak, 8, light, scan.FLAT[1]), meter.frame_plan(peak, 8, light))

    def test_every_figure_of_a_135is_frame_is_on_its_own_level(self):
        """Not only frame_plan: the exposure of a frame on its own, the converter's share, the balance and the
        exposures per colour measure() gives are on the level the pass was made with (the review of 2026-12-22)."""
        from optiscan.plustek import models
        peak, level = (37790, 16941, 10237), scan.flat(models.OF135I)[1]
        self.assertLess(meter.converter_share(peak[0], 0, 4, level), meter.converter_share(peak[0], 0, 4) * 1.3)
        self.assertGreater(meter.converter_share(peak[0], 0, 4, level), meter.converter_share(peak[0], 0, 4))
        self.assertLessEqual(meter.frame_exposure(peak, level), meter.frame_exposure(peak))
        self.assertLessEqual(meter.channel_exposures(peak, meter.OPEN_UNIT, level), meter.channel_exposures(peak))
        self.assertEqual(meter.channel_balance(peak, scan.FLAT[1]), meter.channel_balance(peak))
        self.assertGreater(meter.channel_balance(peak, level)["share"][0], meter.channel_balance(peak)["share"][0])

    def test_open_light_from_a_white_line(self):
        import os
        import tempfile
        factory = [round(u / k) for u, k in zip(meter.OPEN_UNIT, meter.WHITE_LINE_SCALE)]
        line = array("H", [0, 0, 0] * 100 + factory * 5000 + [0, 0, 0] * 84)
        with tempfile.TemporaryDirectory() as d:
            path = os.path.join(d, meter.WHITE_LINE)
            with open(path, "wb") as f:
                f.write(line.tobytes())
            light = meter.open_light(path, (200, 4000))
            want = [meter.HEADROOM * u for u in meter.OPEN_UNIT]   # an even line: its level, under the well itself
            self.assertTrue(all(abs(a - b) <= 2 for a, b in zip(light, want)))
            hump = array("H", line)
            for i in range(2000, 2100):
                hump[3 * i + 2] = factory[2] * 3 // 2               # blue half as bright again over 100 pixels
            with open(path, "wb") as f:
                f.write(hump.tobytes())
            self.assertGreater(meter.open_light(path, (200, 4000))[2], 1.45 * want[2])  # the hump sets blue's
            self.assertIsNone(meter.open_light(os.path.join(d, "none.bin")))
            self.assertIsNone(meter.open_light(path, (10, 20)))  # too few pixels

    def test_sweep_exposures(self):
        self.assertEqual(meter.sweep_exposures((8, 3, 8)), [3, 8])
        self.assertEqual(meter.sweep_exposures((4, 4, 4)), [4])

    def test_measure_puts_both_in_the_pass(self):
        s = prescan([(48000, 22000, 13000)] * 5 + [(30000, 14000, 8000)])
        result = meter.measure(s)
        for f in result["frames"]:
            self.assertEqual(f["pass"]["channel_exposures"], list(f["channel_exposures"]))
            self.assertEqual(f["pass"]["sweep"], sorted(set(f["channel_exposures"])))
        said = []
        meter.report(result, said.append)
        self.assertIn("--per-channel", " ".join(said))


class AfterPass(unittest.TestCase):
    STATE = (0x22, 0x30, 0x00, 0xF7, 0x9D, 0x0E, 0xF0)  # read on the scanner after a whole scan, 2026-12-07

    def test_state_a_pass_leaves(self):
        self.assertIsNone(calibrate.after_pass_problem(self.STATE, 0x20, 0xF8))
        self.assertIsNotNone(calibrate.after_load_problem(self.STATE, 0x20, 0xF8))
        self.assertIn("0x101", calibrate.after_pass_problem(self.STATE, 0x20, 0xD8))
        self.assertIn("0x03", calibrate.after_pass_problem(self.STATE, 0x00, 0xF8))
        after_load = (0x22, 0x1C, 0x00, 0xF7, 0x9D, 0x0E, 0xF0)
        self.assertIn("0x002", calibrate.after_pass_problem(after_load, 0x20, 0xF8))

    def test_state_a_pass_ended_early_leaves(self):
        """Read on the scanner 2026-12-09 and 2026-12-10: reg 0x33 = 2e, reg 0x101 = e8, or c8 when the holder had not left."""
        cut = (0x22, 0x30, 0x00, 0xF7, 0x9D, 0x2E, 0xF0)
        for status in (0xE8, 0xC8, 0xF8):
            self.assertIsNone(calibrate.after_pass_problem(cut, 0x20, status))
        self.assertIsNone(calibrate.after_pass_problem(self.STATE, 0x20, 0xE8))
        self.assertIn("0x101", calibrate.after_pass_problem(cut, 0x20, 0xE0))  # no holder at the home sensor
        self.assertIn("0x033", calibrate.after_pass_problem((*cut[:5], 0x3E, 0xF0), 0x20, 0xE8))

    def test_feed_finished_bit_may_stay_in_a_second_scan_only(self):
        class Io:
            def __init__(self, status):
                self.status = status

            def control_in(self, *a):
                return bytes([self.status, 0x55])

        second = calibrate.FrontEnd(Io(0xFC), after_pass=True)
        self.assertEqual(second.expect(0x101, 0xDC), 0xFC)
        self.assertEqual(calibrate.FrontEnd(Io(0xDC), after_pass=True).expect(0x101, 0xDC), 0xDC)
        with self.assertRaises(Aborted):
            calibrate.FrontEnd(Io(0xFC)).expect(0x101, 0xDC)
        with self.assertRaises(Aborted):
            second.expect(0x101, 0xD8)   # the lamp bit is still checked
        second.io.status = 0xF0
        with self.assertRaises(Aborted):
            second.expect(0x100, 0xD0)   # other registers as before


class Balance(unittest.TestCase):
    def test_the_colour_with_the_least_light_sets_the_others(self):
        level = scan.FLAT[1]
        b = meter.channel_balance((level[0] * 0.48, level[1] * 0.24, level[2] * 0.12))
        self.assertEqual(b["share"], (0.48, 0.24, 0.12))
        self.assertEqual(b["percent"], (25, 50, 100))
        self.assertEqual(b["gain"], (1.0, 2.0, 4.0))


if __name__ == "__main__":
    unittest.main()


class BetweenTheWholeExposures(unittest.TestCase):
    def test_the_plan_of_a_frame(self):
        plan = meter.frame_plan((47865, 21444, 12362))
        self.assertEqual(plan["exposure"], min(plan["limits"]))
        self.assertEqual(plan["sweep"][0], plan["exposure"])
        self.assertTrue(all(b >= meter.APART * a for a, b in zip(plan["sweep"], plan["sweep"][1:])))
        self.assertTrue(all(1 <= e <= 12 and round(e * 10) == e * 10 for e in plan["limits"]))
        self.assertLessEqual(meter.frame_plan((100, 100, 100), most=8)["exposure"], 8)
