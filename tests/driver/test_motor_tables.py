"""The motor tables computed from the vendor config must be the ones the vendor
driver sent in the recordings."""

import unittest

from optiscan.plustek.chip import motor_tables as mt


class CurveGivesTheCapturedTables(unittest.TestCase):
    def test_startup_move(self):
        self.assertEqual(mt.curve_table(250, fast=True), mt.STARTUP_MOVE)

    def test_fast_table_after_scan_setup(self):
        self.assertEqual(mt.curve_table(400, fast=True), mt.FAST_AT_SCAN)

    def test_scan_table(self):
        self.assertEqual(mt.curve_table(400, fast=False, slowest_period=mt.SCAN_PERIOD), mt.SCAN)

    def test_both_fast_tables_are_one_ramp(self):
        # top speed 4800 half steps a second whatever the tick length
        self.assertEqual(10**9 // (250 * mt.STARTUP_MOVE[-1]), 4801)
        self.assertEqual(10**9 // (400 * mt.FAST_AT_SCAN[-1]), 4807)


if __name__ == "__main__":
    unittest.main()
