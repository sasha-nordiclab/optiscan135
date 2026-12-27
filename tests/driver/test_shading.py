"""Shading table layout, checked against the two uploads of the first trace."""

import unittest
from pathlib import Path

from optiscan.plustek.chip import shading

OUT = Path(__file__).resolve().parents[2] / "captures/2026-12-06-usbtrace-3600/bulk-out"
SAMPLES = 5184 * 3


def upload(first: str, second: str) -> bytes:
    return (OUT / first).read_bytes() + (OUT / second).read_bytes()


class ShadingTable(unittest.TestCase):
    def setUp(self):
        self.dark_only = upload("out-06-t00039.648-62976.bin", "out-07-t00039.648-512.bin")
        self.final = upload("out-08-t00040.627-62976.bin", "out-09-t00040.627-512.bin")

    def test_one_entry_per_sample(self):
        self.assertEqual(len(shading.unpack(self.dark_only)), SAMPLES)
        self.assertEqual(len(shading.unpack(self.final)), SAMPLES)

    def test_first_upload_has_unity_gain(self):
        self.assertEqual({g for _, g in shading.unpack(self.dark_only)}, {shading.UNITY_GAIN})

    def test_both_uploads_have_the_same_dark(self):
        a, b = shading.unpack(self.dark_only), shading.unpack(self.final)
        self.assertEqual([d for d, _ in a], [d for d, _ in b])

    def test_covered_pixels_get_the_largest_gain(self):
        gains = [g for _, g in shading.unpack(self.final)]
        self.assertEqual(set(gains[: 31 * 3]), {0xFFFF})
        self.assertLess(max(gains[31 * 3 + 3 :]), 0xFFFF)

    def test_pack_restores_the_data_bytes(self):
        wire, announced = shading.pack(shading.unpack(self.final))
        self.assertEqual(announced, 0xF6D8)  # the length in the vendor's 0x82 descriptor
        self.assertEqual(len(wire), len(self.final))
        for i in range(0, len(wire), 512):
            self.assertEqual(wire[i : i + 504], self.final[i : i + 504])

    def test_gain_formula(self):
        self.assertEqual(shading.gain(65012, 0x14000), 20645)
        self.assertEqual(shading.gain(0, 0x14000), 0xFFFF)
        self.assertEqual(shading.gain(300, 0x14000), 0xFFFF)

    def test_level_drops_16_values_at_each_end(self):
        # sample 0: 96 values of 100 between 16 low and 16 high outliers
        # sample 1: 0..127, of which 16..111 are kept: mean 63.5, rounded down
        lines = [(0 if i < 16 else 60000 if i >= 112 else 100, i) for i in range(128)]
        self.assertEqual(shading.level(lines[::-1]), [100, 63])
        with self.assertRaises(ValueError):
            shading.level(lines[:32])

    def test_tables_from_levels(self):
        dark, white = [10, 20, 30, 40], [65012, 0, 65012, 65012]
        self.assertEqual(shading.dark_entries(dark), [(d, 0x4000) for d in dark])
        final = shading.final_entries(dark, white)
        self.assertEqual(final, [(10, 20645), (20, 0xFFFF), (30, 0x15000 * 0x4000 // 65012), (40, 20645)])


if __name__ == "__main__":
    unittest.main()
