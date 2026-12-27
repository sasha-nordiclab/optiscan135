"""Front-end codes from levels, checked against the vendor's two scan traces.

The levels are the calibration reads of each trace reduced the way the driver
reduces them (afe.black_level, afe.white_level); the expected codes are what
the driver then wrote to the front end. The image data is not in git.
"""

import unittest

from optiscan.plustek.chip import afe

LINEGAIN = [0x14000] * 3
LINEDARK = 0x300
PIXELDARK = 0x200

class Edges(unittest.TestCase):
    def test_no_gain_is_the_lowest_code(self):
        self.assertEqual(afe.gain_code(0), 0)
        self.assertEqual(afe.gain_code(0.5), 0)


TRACES = {
    "2026-12-07 full strip": dict(
        black_unit=([2544, 2642, 2583], [5112, 5117, 5068]),
        coarse=[3, -7, -4],
        white=[30990, 41294, 34843],
        gains=[47, 37, 43],
        black_gain=([6766, 5016, 5885], [13593, 10076, 11875]),
        zero=[3, 3, 4],
        dark=[17, 22, 20],
        scan=[26, 34, 30],
    ),
    "2026-12-06 one frame": dict(
        black_unit=([2448, 2438, 2401], [5143, 5141, 5116]),
        coarse=[13, 14, 16],
        white=[31325, 41796, 35064],
        gains=[46, 37, 43],
        black_gain=([6617, 5048, 5904], [13238, 10135, 11940]),
        zero=[2, 2, 4],
        dark=[16, 21, 20],
        scan=[25, 33, 30],
    ),
}


class Codes(unittest.TestCase):
    def test_vendor_codes_follow_from_the_levels(self):
        for name, t in TRACES.items():
            with self.subTest(name):
                coarse, _ = afe.zero_offsets(*t["black_unit"])
                self.assertEqual(coarse, t["coarse"])
                self.assertEqual(afe.gain_codes(t["white"], LINEGAIN), t["gains"])
                zero, diffs = afe.zero_offsets(*t["black_gain"])
                self.assertEqual(zero, t["zero"])
                dark = [afe.adjust_offset(o, LINEDARK, d) for o, d in zip(zero, diffs)]
                self.assertEqual(dark, t["dark"])
                scan = [afe.adjust_offset(o, PIXELDARK, d) for o, d in zip(dark, diffs)]
                self.assertEqual(scan, t["scan"])

    def test_gain_code_round_trip(self):
        self.assertEqual(afe.code_gain(0), 1.0)
        self.assertAlmostEqual(afe.code_gain(63), 6.0)
        for code in range(64):
            self.assertEqual(afe.gain_code(afe.code_gain(code) + 1e-9), code)
        self.assertEqual(afe.gain_code(0.5), 0)
        self.assertEqual(afe.gain_code(100), 63)

    def test_offset_register_keeps_the_sign_in_bit_8(self):
        self.assertEqual(afe.offset_register(-7), 0x107)  # as written in the trace
        self.assertEqual(afe.offset_register(26), 0x01A)
        for v in (-255, -1, 0, 1, 255):
            self.assertEqual(afe.register_offset(afe.offset_register(v)), v)

    def test_offset_is_clamped(self):
        self.assertEqual(afe.adjust_offset(250, 1000, 100), 255)
        self.assertEqual(afe.adjust_offset(-250, -1000, 100), -255)
        self.assertEqual(afe.adjust_offset(0, 5, 0), 255)  # a zero difference counts as 1

    def test_levels_of_a_line(self):
        line = [(0, 0, 0)] * 4 + [(10, 20, 31)] * 17 + [(100, 200, 300)] * 3 + [(400, 400, 400)] * 2
        self.assertEqual(afe.black_level(line), [10, 20, 31])
        # blocks of four from pixel 0; the last, short block is averaged over its own length
        self.assertEqual(afe.white_level(line), [400, 400, 400])
        self.assertEqual(afe.white_level(line[:24]), [77, 155, 232])


if __name__ == "__main__":
    unittest.main()
