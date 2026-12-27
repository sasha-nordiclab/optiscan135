"""Trials that go beyond the vendor's settings: 7200 lines per inch along the
holder and the register set for sensor speed 1. No recording has either."""

import contextlib
import io
import struct
import unittest
from array import array

from optiscan import __main__ as cli
from optiscan.film import frames
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import calibrate, scan

W = frames.WIDTH


class TwiceTheLines(unittest.TestCase):
    def test_line_count(self):
        self.assertEqual(session.pass_lines(7200), 72437)  # 72000 + 48 + 1 + 388
        self.assertEqual(session.MOST_LINES, 72437)
        self.assertEqual(frames.dpi_of(array("H", bytes(8))), 3600)
        self.assertEqual(frames.shift(7200), (48, 24, 0))

    def test_the_holder_moves_as_in_the_pass_with_twice_the_exposure(self):
        table = scan.scan_table(scan.QUARTER, 1, 7200)
        self.assertEqual(table, scan.scan_table(scan.QUARTER, 2, 3600))  # run on the scanner 2026-12-07
        registers = " ".join(scan.pass_registers(table, 1, 7200))
        self.assertIn("07d=00 07e=36 07f=b0", registers)   # the vendor's line period
        self.assertIn("025=01 026=1a 027=f5", registers)   # 72437 lines
        self.assertIn("0a4=00 0a5=02", registers)
        self.assertIn("02b=08", registers)

    def test_quarter_steps_only(self):
        with self.assertRaises(ValueError):
            scan.Scan(None, None, levels=scan.FLAT, dpi=7200)
        run = scan.Scan(None, None, step_select=scan.QUARTER, levels=scan.FLAT, dpi=7200)
        self.assertEqual(run.pass_lines, 72437)

    def test_a_picture_averages_two_lines(self):
        data = array("H", bytes(60 * W * 6))
        for line in range(60):
            base = (line * W + 7) * 3
            data[base : base + 3] = array("H", [line * 100, line * 100 + 1, line * 100 + 2])
        got = [struct.unpack("<6H", r) for r in frames.rows(frames.words(data.tobytes()), 2, 6, 7, 8, 7200)]
        # lines 2..5 make two pixels; red from 48 lines on, green from 24
        self.assertEqual(got, [(5050, 2651, 252, 5250, 2851, 452)])


class SensorSpeedOne(unittest.TestCase):
    def test_register_set(self):
        table = " ".join(session.swapped(session.SCAN_MODE_TABLE, session.SPEED1))
        vendor = " ".join(session.SCAN_MODE_TABLE)
        changed = {a.split("=")[0]: b.split("=")[1] for a, b in zip(vendor.split(), table.split()) if a != b}
        self.assertEqual(changed, {
            "018": "10", "032": "1f", "05a": "2a", "05b": "6a",
            "052": "0a", "053": "0d", "054": "0f", "055": "02", "056": "05", "057": "08",
            "070": "0a", "071": "0b", "072": "0b", "073": "0c",
        })

    def test_white_line_of_twice_the_pixels(self):
        line = " ".join(session.swapped(session.CAL_LINE, session.SPEED1_LINE))
        self.assertIn("082=00 083=00 084=23 085=00 086=28 087=a3", line)  # pixels 35 to 10403
        self.assertIn("028=00 029=3e 02a=b7 02b=08", line)                # MAXWD 10368 / 2 + 10871, two lines' worth of buffer
        self.assertEqual(session.SPEED1_LINE_PIXELS * 6, 62208)
        # the same arithmetic gives the vendor's values for its own line
        self.assertEqual(5184 // 2 + 10871, 0x3497)
        self.assertEqual(512 // 2 + 10871, 0x2B77)

    def test_a_changed_table_is_noticed(self):
        with self.assertRaises(RuntimeError):
            session.swapped(("001=02",), {"018=00": "018=10"})

    def test_speeds(self):
        self.assertEqual(calibrate.FrontEnd(None).sensor_speed, 2)
        with self.assertRaises(ValueError):
            calibrate.FrontEnd(None, sensor_speed=4)


class Flags(unittest.TestCase):
    def asked(self, *argv):
        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        calls = []
        names = ("_vendor_app_running", "UsbIo", "run_scan_and_eject", "run_calibrate")
        saved = {name: getattr(cli, name) for name in names}
        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_scan_and_eject = lambda io, out, *a, **k: calls.append(("scan", *a)) or 0
        cli.run_calibrate = lambda io, out, speed, tg=None, no_holder=False: calls.append(("calibrate", out.name[-7:], speed, *([tg] if tg else []))) or 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(list(argv))
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        return calls

    def test_7200_is_made_in_quarter_steps(self):
        self.assertEqual(self.asked("scan", "--dpi", "7200", "--exposure", "1"), [("scan", scan.DEFAULT_STEPS, scan.FLAT, 1, 7200)])
        with self.assertRaises(SystemExit):
            self.asked("scan", "--dpi", "7200", "--half-steps")

    def test_sensor_speed_is_asked_for_by_name(self):
        self.assertEqual(self.asked("calibrate", "--sensor-speed", "1"), [("calibrate", "-speed1", 1)])
        self.assertEqual(self.asked("calibrate")[0][2], 2)

    def test_exposure_per_colour_is_asked_for_by_name(self):
        self.assertEqual(self.asked("calibrate", "--channel-exposure", "100,50,100")[0][2:], (2, (100, 50, 100)))
        with self.assertRaises(SystemExit):
            self.asked("calibrate", "--channel-exposure", "100,0,100")


class ExposurePerColour(unittest.TestCase):
    def test_registers(self):
        # CAsic::AdjustTG: a colour is exposed for the line period less its register, none below MinTG
        self.assertEqual(calibrate.exposure_registers((100, 100, 100)), (5504, 5504, 5504))
        self.assertEqual(calibrate.exposure_registers((100, 50, 25)), (5504, 9752, 11876))
        self.assertEqual(calibrate.exposure_lines((5504, 9752, 11876)),
                         ("08a=00 08b=2e 08c=64 08d=00 08e=26 08f=18 090=00 091=15 092=80", "017=4c"))  # blue first
        self.assertFalse(calibrate.in_readout(5504))
        self.assertTrue(calibrate.in_readout(9752))
        self.assertEqual(calibrate.EXPOSURE_OFF[0], "017=0c")
        self.assertIn("017=0c", " ".join(session.SCAN_MODE_TABLE))
        self.assertIn("07d=00 07e=36 07f=b0", " ".join(session.SCAN_MODE_TABLE))  # 14000
        with self.assertRaises(ValueError):
            calibrate.exposure_registers((100, 101, 100))

    def test_one_more_white_line_and_everything_put_back(self):
        from tests.driver import test_calibrate as t
        name = "2026-12-07 full strip"
        _, plain, sent = t.run(name)
        io, trial, more = t.run(name, channel_exposure=(100, 50, 25))
        self.assertEqual(more, sent)  # around the trial, the vendor's transfers and nothing else
        self.assertEqual((trial["gains"], trial["offsets"]), (plain["gains"], plain["offsets"]))
        self.assertEqual(trial["exposure_registers"], (5504, 9752, 11876))
        self.assertEqual(len(trial["exposure_sections"]), calibrate.SECTIONS)
        for part in trial["exposure_sections"]:
            for ratio in part:
                self.assertAlmostEqual(ratio, 0.6, places=3)
        self.assertEqual(trial["exposure_ratio"], trial["exposure_sections"][-1])
        self.assertEqual(len(trial["lines"]), len(plain["lines"]) + 1)
        added = [op[3] for op in io.extra if op[1] == 0x83]
        self.assertEqual(added[0], bytes.fromhex("8a008b2e8c648d008e268f18900091159280"))  # blue's register first
        self.assertEqual(added[1], bytes.fromhex("174c"))
        self.assertEqual(added[-2], bytes.fromhex("170c"))
        self.assertEqual(added[-1], bytes(b for r in range(0x8A, 0x93) for b in (r, 0)))
        self.assertEqual(sum(op == ("OUT", *t.sequence.START) for op in io.extra), 1)
        self.assertIn(bytes.fromhex("0102"), added)  # the scan bit is taken back before the registers are

if __name__ == "__main__":
    unittest.main()
