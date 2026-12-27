"""The whole scan must do, transfer for transfer, what the vendor driver did in
the two recordings, from the scan request to the holder being back."""

import struct
import unittest
from pathlib import Path

import usb.core

from optiscan.plustek.chip import afe, motor_tables, sequence, session, shading
from optiscan.plustek.sequences import load, scan, start
from tests.driver.test_afe import TRACES
from tests.driver.test_calibrate import RECORDINGS, image_data
from tests.driver.test_session import flatten
from tests.helpers.trace_io import TraceIo, interrupts

CAPTURES = Path(__file__).resolve().parents[2] / "captures"
DARK, WHITE = (500, 600, 610), (60000, 61000, 62000)


def block(level) -> bytes:
    return struct.pack("<HHH", *level) * session.LINE_PIXELS * session.SHADING_LINES


class QuarterIo(TraceIo):
    """The recording, with writes to reg 0xa0 let through: the vendor has none."""

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        if value == 0x83 and len(data) == 2 and data[0] == 0xA0:
            self.sent.append(("OUT", value, index, bytes(data)))
        else:
            super().control_out(value, index, data, allow_motor_start, allow_scan_start)


class OtherDataIo(QuarterIo):
    """The recording, with control writes let through whose data differs from
    the vendor's (same request, same length)."""

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        item = self.items[self.pos]
        if item[1:4] == ("OUT", value, index) and len(item[4]) == len(data) and item[4] != bytes(data):
            self._next("OUT", value, index)
            self.sent.append(("OUT", value, index, bytes(data)))
        else:
            super().control_out(value, index, data, allow_motor_start, allow_scan_start)


def run(name: str, step_select: int = scan.HALF, levels=None, exposure: int = 1):
    log, lamp_on = RECORDINGS[name]
    path = CAPTURES / log
    io = (OtherDataIo if levels else TraceIo if step_select == scan.HALF else QuarterIo)(path)
    start.cold_start(io, sleep=io.sleep, clock=io.clock)
    io.seek(interrupts(path)[1])
    io.sleep(load.PAUSE_AFTER_SIGNAL)
    load.load(io, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on)
    request = next(i for i in range(io.pos, len(io.items)) if io.items[i][1:4] == ("IN", 0x8E, 0))
    io.seek(io.items[request - 3][0])
    before = len(io.sent)
    io.image_data = image_data(TRACES[name]) + [block(DARK), block(WHITE)]
    got = [0]

    def sink(data):
        got[0] += len(data)

    run = scan.Scan(io, sink, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on, step_select=step_select,
                    levels=levels, exposure=exposure)
    run.dark_exposures = set()  # the recordings have the vendor's dark lines only; test_framescan has the others
    result = run.run()
    return io, result, io.sent[before:], got[0]


class LongExposure(unittest.TestCase):
    """A pass with twice the line period is the pass with the same levels but
    for the registers the vendor driver derives from the line period, the scan
    table and the level of the shading table."""

    def test_vendor_arithmetic_gives_the_vendors_pass(self):
        self.assertEqual(scan.step_count(motor_tables.SCAN), 3)             # reg 0xa5 and 0xab in the recordings
        self.assertEqual(scan.buffer_select(motor_tables.SCAN, 14000), 0x10)  # reg 0x2b
        self.assertEqual(scan.scan_table(scan.HALF, 1), motor_tables.SCAN)

    def test_tables_and_registers(self):
        table = scan.scan_table(scan.QUARTER, 2)
        self.assertEqual(table[:3], (15151, 7000, 7000))  # 2.8 ms a quarter step: four in a line of 28000 ticks
        self.assertEqual(set(table[1:]), {7000})
        first, second = scan.pass_registers(table, 2)
        self.assertIn("07d=00 07e=6d 07f=60", first)      # 28000
        self.assertIn("0a4=00 0a5=02", first)
        self.assertIn("0aa=00 0ab=02", first)
        self.assertIn("02b=04", second)
        self.assertEqual([len(a) for a in (first, second)], [len(a) for a in session.PASS])
        self.assertEqual(scan.scan_table(scan.HALF, 3)[:3], (30487, 21000, 21000))

    def test_differs_only_in_what_follows_from_the_line_period(self):
        name = next(iter(TRACES))
        _, _, flat, _ = run(name, scan.QUARTER, scan.FLAT)
        _, result, long, got = run(name, scan.QUARTER, scan.FLAT, exposure=2)
        self.assertEqual(got, 36219 * 31104)
        self.assertEqual(len(long), len(flat))
        differ = [(a, b) for a, b in zip(flat, long) if a != b]
        table = scan.scan_table(scan.QUARTER, 2)
        registers = [(a, b) for a, b in zip(flatten(session._w(t) for t in session.PASS),
                                           flatten(session._w(t) for t in scan.pass_registers(table, 2)))]
        tables = [("BULKOUT", motor_tables.pack(scan.scan_table(scan.QUARTER))), ("BULKOUT", motor_tables.pack(table))]
        shading_tables = [d for d in differ if d[0][0] == "BULKOUT" and d != tuple(tables)]
        self.assertEqual([d for d in differ if d not in shading_tables],
                         [tuple(tables)] * len(session.TABLE_SCAN) + registers)
        self.assertEqual(len(shading_tables), 2)
        entries = shading.unpack(shading_tables[0][1][1])
        self.assertEqual([g for _, g in entries[300:303]], [t // 2 * 0x4000 // w for t, w in zip(scan.FLAT[1], WHITE)])

    def test_needs_levels_below_full_scale(self):
        with self.assertRaises(ValueError):
            scan.Scan(None, None, exposure=2)
        with self.assertRaises(ValueError):
            scan.Scan(None, None, levels=scan.FLAT, exposure=9)
        self.assertEqual(scan.Scan(None, None, levels=scan.FLAT, exposure=3).line_gain, (0x8000,) * 3)


class OtherResolution(unittest.TestCase):
    """A pass at a lower resolution along the holder: the vendor driver's
    arithmetic (CAsic::SetSTEPNO, SetBUFSEL, CScan::SetScanBuf). No recording
    has one."""

    def test_line_count(self):
        self.assertEqual(session.pass_lines(3600), session.SCAN_LINES)  # LINCNT of both recordings
        self.assertEqual([session.pass_lines(d) for d in (300, 600, 900, 1200, 1800)], [3019, 6037, 9055, 12073, 18110])
        with self.assertRaises(ValueError):
            session.pass_lines(500)

    def test_the_vendors_resolution_is_the_recorded_pass(self):
        self.assertEqual(scan.scan_table(scan.HALF, 1, 3600), motor_tables.SCAN)
        self.assertEqual(scan.pass_registers(motor_tables.SCAN, 1, 3600), session.PASS)

    def test_tables_and_registers_at_300(self):
        table = scan.scan_table(scan.HALF, 1, 300)
        self.assertEqual(table[:3], motor_tables.SCAN[:2] + (6172,))  # the same curve, cut off later
        self.assertEqual(table[139:141], (583, 583))                 # 14000 * 300 / 7200: 24 half steps a line
        self.assertGreater(table[138], 583)
        self.assertEqual(scan.step_count(table), 140)
        first, second = scan.pass_registers(table, 1, 300)
        self.assertIn("07d=00 07e=36 07f=b0", first)   # the line period stays
        self.assertIn("0a4=00 0a5=8c", first)
        self.assertIn("0aa=00 0ab=8c", first)
        self.assertIn("02b=39", second)
        self.assertTrue(second.endswith("025=00 026=0b 027=cb"))  # 3019 lines
        # the holder goes as far as at 3600 dpi, within a line
        self.assertAlmostEqual(3019 * 24 / 72438, 1, places=2)

    def test_longer_exposure_slows_the_holder_at_any_resolution(self):
        self.assertEqual(scan.scan_table(scan.HALF, 2, 300)[-1], 1166)

    def test_half_steps_only(self):
        with self.assertRaises(ValueError):
            scan.Scan(None, None, step_select=scan.QUARTER, dpi=300)
        self.assertEqual(scan.Scan(None, None, dpi=300).pass_lines, 3019)

    def test_ramp_lag(self):
        self.assertAlmostEqual(scan.ramp_lag(3600), 1.8, places=1)
        self.assertAlmostEqual(scan.ramp_lag(300), 8.3, places=1)


class OpenLight(unittest.TestCase):
    """The pass for an empty holder is the vendor's scan but for the gain
    codes, the black level of the pass and the gains of the shading table."""

    def test_differs_only_in_gain_codes_and_shading_gains(self):
        name = next(iter(TRACES))
        _, vendor_result, vendor, _ = run(name)
        _, result, ours, got = run(name, levels=scan.OPEN_LIGHT)
        self.assertEqual(got, 36219 * 31104)
        self.assertEqual(len(ours), len(vendor))
        differ = [(v, o) for v, o in zip(vendor, ours) if v != o]
        codes = lambda gains: session._afe(2, gains)
        gain_writes = list(zip(flatten(codes(vendor_result["gains"])), flatten(codes(result["gains"]))))
        tables = [(v, o) for v, o in differ if v[0] == "BULKOUT"]
        offset_writes = list(zip(flatten(session._afe(5, map(afe.offset_register, vendor_result["scan_offsets"]))),
                                 flatten(session._afe(5, map(afe.offset_register, result["scan_offsets"])))))
        self.assertEqual([d for d in differ if d not in tables],
                         [d for d in gain_writes + offset_writes if d[0] != d[1]])
        self.assertEqual(len(tables), 2)  # the two bulk writes of the last shading table
        # white 30990, 41294, 34843 at unit gain: at most 3/4 of full scale after the gain
        white = TRACES[name]["white"]
        self.assertEqual(result["gains"], [afe.gain_code(0xC000 / w) for w in white])
        for w, code, vendor_code in zip(white, result["gains"], vendor_result["gains"]):
            self.assertLessEqual(w * afe.code_gain(code), 0xC000)
            self.assertLess(code, vendor_code)
        # the white lines of the test read 60000, 61000, 62000: the table brings them to 0xc000
        entries = shading.unpack(tables[0][1][1])
        self.assertEqual([g for _, g in entries[300:303]], [0xC000 * 0x4000 // w for w in WHITE])

    def test_our_levels_leave_the_black_level_of_the_dark_lines(self):
        name = next(iter(TRACES))
        _, vendor, _, _ = run(name)
        _, ours, _, _ = run(name, levels=scan.FLAT)
        self.assertNotEqual(vendor["scan_offsets"], vendor["dark_offsets"])
        self.assertEqual(ours["scan_offsets"], ours["dark_offsets"])

    def test_flat_has_the_gain_codes_of_open_light_and_the_vendors_table(self):
        name = next(iter(TRACES))
        _, _, vendor, _ = run(name)
        _, open_result, open_light, _ = run(name, levels=scan.OPEN_LIGHT)
        _, result, flat, _ = run(name, levels=scan.FLAT)
        self.assertEqual(result["gains"], open_result["gains"])
        tables = [o for v, o in zip(vendor, flat) if v != o and v[0] == "BULKOUT"]
        self.assertEqual(scan.FLAT[1], (0x19000, 0x19000, 0x1A400))
        entries = shading.unpack(tables[0][1])
        self.assertEqual([g for _, g in entries[300:303]], [t * 0x4000 // w for t, w in zip(scan.FLAT[1], WHITE)])
        self.assertEqual([item for item in flat if item[0] == "OUT"], [item for item in open_light if item[0] == "OUT"])


class QuarterSteps(unittest.TestCase):
    """The quarter-step pass is the vendor's scan but for reg 0xa0 and the
    scan table."""

    def test_differs_only_in_step_select_and_scan_table(self):
        name = next(iter(TRACES))
        _, _, half, _ = run(name)
        _, _, quarter, got = run(name, scan.QUARTER)
        self.assertEqual(got, 36219 * 31104)
        a0 = [item for item in quarter if item[0] == "OUT" and item[1] == 0x83 and item[3][:1] == b"\xa0"]
        self.assertEqual([item[3] for item in a0], [b"\xa0\x0a", b"\xa0\x09"])
        self.assertIs(quarter[-1], a0[1])  # half steps again once the holder is back
        rest = [item for item in quarter if item not in a0]
        self.assertEqual(len(rest), len(half))
        differ = [(h, q) for h, q in zip(half, rest) if h != q]
        vendor, ours = motor_tables.pack(motor_tables.SCAN), motor_tables.pack(scan.scan_table(scan.QUARTER))
        self.assertEqual(differ, [(("BULKOUT", vendor), ("BULKOUT", ours))] * len(session.TABLE_SCAN))
        # the step select is written before any table goes out for the pass
        first_table = next(i for i, item in enumerate(quarter) if item == ("BULKOUT", motor_tables.pack(motor_tables.FAST_AT_SCAN)))
        self.assertLess(quarter.index(a0[0]), first_table)

    def test_scan_table(self):
        self.assertEqual(scan.scan_table(scan.HALF), motor_tables.SCAN)
        quarter = scan.scan_table(scan.QUARTER)
        self.assertEqual(set(quarter[2:]), {3500})  # 1.4 ms: four steps in a line of 14000 ticks
        self.assertEqual(quarter.index(3500), motor_tables.SCAN.index(7000))  # so STEPNO stays 3


class MatchesRecordings(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runs = {name: run(name) for name in TRACES}

    def test_transfers(self):
        for name, t in TRACES.items():
            with self.subTest(name):
                io, result, sent, got = self.runs[name]
                self.assertEqual(result["dark_offsets"], t["dark"])
                self.assertEqual(result["scan_offsets"], t["scan"])
                self.assertEqual(got, 36219 * 31104)
                reg = lambda v: v if v >= 0 else 0x100 | -v
                dark = shading.dark_entries(list(DARK) * session.LINE_PIXELS)
                final = shading.final_entries(list(DARK) * session.LINE_PIXELS, list(WHITE) * session.LINE_PIXELS)
                cal = session.Calibration(
                    tuple(map(reg, t["coarse"])), tuple(t["gains"]), tuple(map(reg, t["zero"])),
                    tuple(t["dark"]), tuple(t["scan"]), shading.pack(dark)[0], shading.pack(final)[0],
                )
                ops = session.scan_setup() + session.calibrate_front_end(cal)
                ops += session.calibrate_shading(cal) + session.scan_pass()
                want = [op for op in flatten(ops) if op[0] != "BULKIN"]
                self.assertEqual(len(sent), len(want))
                self.assertEqual(sent, want)

    def test_times(self):
        for name in TRACES:
            with self.subTest(name):
                io, result, _, _ = self.runs[name]
                self.assertAlmostEqual(result["pass_seconds"], 203, delta=3)
                self.assertAlmostEqual(result["return_seconds"], 15.4, delta=0.2)
                self.assertEqual(result["status"][-1][1], 0xF8)

    def test_pauses_are_the_vendors(self):
        # in the first recording the application was busy after the pass and
        # the driver's polls came late; the second shows the driver's own pauses
        io = self.runs["2026-12-07 full strip"][0]
        ours = [(gap, pause) for gap, pause in io.pauses if pause][-7:]
        self.assertEqual([round(p, 3) for _, p in ours], [0.3, 0.012, 0.012, 0.1, 0.014, 0.013, 0.52])
        for gap, pause in ours:
            self.assertAlmostEqual(pause, gap, delta=0.006)

    def test_motor_runs_only_in_the_pass(self):
        io, result, sent, _ = self.runs["2026-12-07 full strip"]
        starts = [i for i, op in enumerate(sent) if op == ("OUT", *sequence.START)]
        self.assertEqual(len(starts), 8)
        reg02 = None
        at_start = []
        for i, op in enumerate(sent):
            if op[0] == "OUT" and op[1] == 0x83:
                pairs = dict(zip(op[3][0::2], op[3][1::2]))
                reg02 = pairs.get(0x02, reg02)
            if i in starts:
                at_start.append(reg02)
        self.assertEqual(at_start, [0x00] * 7 + [0x30])


class EdgeCases(unittest.TestCase):
    def test_samples_of_an_odd_length_is_refused(self):
        with self.assertRaises(ValueError):
            scan.samples(b"\x00" * 7)
        self.assertEqual(scan.samples(b""), [])


class UsbFailure(unittest.TestCase):
    class Io:
        def control_in(self, *args, **kwargs):
            return b""

        def control_out(self, *args, **kwargs):
            self.sent = getattr(self, "sent", 0) + 1
            raise usb.core.USBError("pipe error")

        def bulk_out(self, data):
            pass

    def test_a_usb_error_names_the_step_and_sends_nothing_more(self):
        class Steps(sequence.Sequence):
            def steps(self):
                self.where = "the lamp"
                self.write((0x03, 0x30))

        io = self.Io()
        with self.assertRaises(sequence.UsbFailed) as raised:
            Steps(io).run()
        self.assertIn("the lamp", str(raised.exception))
        self.assertIsInstance(raised.exception, usb.core.USBError)
        self.assertEqual(io.sent, 1)  # the failed transfer only: no motor stop, no retry

    def test_an_empty_reply_to_the_upload_check_aborts(self):
        run = sequence.Sequence(self.Io())
        run.io.control_out = lambda *a, **k: None
        with self.assertRaises(sequence.Aborted):
            run.upload(0x1000C000, b"\x00\x00")


if __name__ == "__main__":
    unittest.main()


class ExposureInBetween(unittest.TestCase):
    """An exposure that is not a whole number (scan.exposure_ticks): not the vendor's."""

    def test_whole_exposures_keep_their_line_periods(self):
        for n in scan.EXPOSURES:
            self.assertEqual(scan.exposure_ticks(n), scan.LPERIOD * n)
            self.assertEqual(scan.divided(scan.FLAT[1], n), tuple(g // n for g in scan.FLAT[1]))

    def test_the_holder_moves_a_whole_line_per_line(self):
        for exposure in (1.1, 2.5, 3.3333, 4.2, 7.9):
            ticks = scan.exposure_ticks(exposure)
            self.assertLess(abs(ticks / scan.LPERIOD - exposure), scan.PERIOD_STEP / scan.LPERIOD)
            for select, dpi in ((scan.HALF, 3600), (2, 3600), (3, 3600), (2, 7200), (3, 7200)):
                table = scan.scan_table(select, exposure, dpi)
                per_line = (scan.MOTOR_DPI << select) // dpi  # steps of the motor for a line
                self.assertEqual(table[-1] * per_line, ticks, (exposure, select, dpi))

    def test_the_registers_of_the_pass(self):
        table = scan.scan_table(3, 2.5)
        registers = " ".join(scan.pass_registers(table, 2.5))
        self.assertIn("07d=%02x 07e=%02x 07f=%02x" % tuple((35008).to_bytes(3, "big")), registers)

    def test_what_is_refused(self):
        for bad in (0.5, 8.5, "2", True, None):
            self.assertFalse(scan.exposure_allowed(bad), bad)
        self.assertTrue(scan.exposure_allowed(12, (1, 12)))
