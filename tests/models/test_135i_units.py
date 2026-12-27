"""A 135i whose pins read otherwise than the first owner's (optiscan/plustek/chip/sequence.py, UNIT_PINS): reg 0x37 = 14 from
power-on, reg 0x31 = fe with and without a holder (a third owner's unit, 2026-12-20). Its sequences must still be the
recorded ones, and what is not on record must still be refused before any write. The recordings are in
recordings/ (tests/helpers/owners.py)."""

import unittest

from optiscan.plustek.chip.sequence import START, Aborted, same_unit, unit_variants
from optiscan.plustek.model135i import of135i
from optiscan.plustek.sequences import load, quit, start
from tests.helpers.owners import owner
from tests.helpers.trace_io import TraceIo
from tests.models.test_135i import LAMP_OFF, Io135i

THIRD = owner("135i-jlwilliamsomaha") / "run1/scanner-test-1436-20261220-173421"
LOGS = {p.name.split("-")[-1][:-4]: p for p in THIRD.glob("usb-*.log")}
recorded = unittest.skipUnless(LOGS, "the third 135i owner's recordings are not here")


class ProgramPolls(Io135i):
    """The recording with what the vendor's program on that Mac adds and our driver never sends left out: its poll
    of regs 0x35 and 0x32 every 0.9 s, the write 0x35 = bb that starts it, and its read of reg 0x32 among the idle
    reads (docs/protocol.md, "Pins that differ from one 135i to another")."""

    def _next(self, *want):
        while self.pos < len(self.items):
            item = self.items[self.pos][1:]
            poll = item[0] == "IN" and item[1] == 0x8E and item[2] in (0x3522, 0x3222) and want[:3] != item[:3]
            if not (poll or item[:4] == ("OUT", 0x83, 0, b"\x35\xbb")):
                break
            self.pos += 1
        return TraceIo._next(self, *want)


def started(name: str):
    io = ProgramPolls(LOGS[name])
    return io, start.cold_start(io, sleep=io.sleep, clock=io.clock)


class Pins(unittest.TestCase):
    def test_what_differs_from_unit_to_unit(self):
        self.assertEqual(unit_variants(0x31, 0xF7), (0xF6, 0xF7, 0xFE, 0xFF))
        self.assertEqual(unit_variants(0x37, 0x15), (0x14, 0x15))
        self.assertEqual(unit_variants(0x32, 0x07), (0x07,))
        self.assertTrue(same_unit(0x31, 0x7E, 0x77))
        self.assertFalse(same_unit(0x31, 0xB3, 0xF7))  # a button held: not a pin of the unit
        self.assertFalse(same_unit(0x31, 0x7E, 0xFE))  # the standby bit

    def test_the_kinds_of_start(self):
        self.assertEqual(start.start_kind_135i(0x00, 0x14, 0x40), "cold")
        self.assertEqual(start.start_kind_135i(0x00, 0x14, 0xD0), "warm")
        self.assertEqual(start.start_kind_135i(0x00, 0xB4, 0xF8), "warm, holder")
        # the holder taken out after it came out (f0, e0), and bit 6 of reg 0x37 kept after scans (74)
        for reg37, reg101 in ((0x34, 0xF0), (0x74, 0xD0), (0x74, 0xE0)):
            self.assertEqual(start.start_kind_135i(0x00, reg37, reg101), "warm")
        for reg37, reg101 in ((0x16, 0x40), (0x34, 0xB0)):  # bit 1 of reg 0x37; reg 0x101 on no recording
            with self.assertRaises(ValueError):
                start.start_kind_135i(0x00, reg37, reg101)

    def test_stages(self):
        base = {"gpio": 0x00, "100": 0xF0, "001": 0, "002": 0, "003": 0, "009": 0, "033": 0x0E}
        for state, name in (
            ({**base, "037": 0x14, "031": 0x7E, "032": 0x03, "101": 0x40}, "cold"),
            ({**base, "037": 0x34, "031": 0x7E, "032": 0x03, "101": 0xD0}, "warm"),
            ({**base, "037": 0x34, "031": 0x7E, "032": 0x1B, "101": 0xF0}, "warm"),
            ({**base, "037": 0x14, "031": 0xFE, "032": 0x03, "101": 0xD0}, "started"),
            ({**base, "037": 0x34, "031": 0xFE, "032": 0x43, "101": 0xD0}, "started"),  # what its program polls
            ({**base, "037": 0x34, "031": 0xFE, "032": 0x5B, "101": 0xD0}, "started"),
            ({**base, "037": 0x14, "031": 0xFE, "032": 0x07, "101": 0xD8}, "started, holder in"),
            ({**base, "037": 0x34, "031": 0xFE, "032": 0x1F, "101": 0xD8}, "started, holder in"),
            ({**base, "037": 0x14, "031": 0xFE, "032": 0x05, "101": 0xD8}, "loaded"),
        ):
            with self.subTest(name):
                self.assertEqual(of135i.stage(state)[0], name, state)
        self.assertEqual(of135i.stage({**base, "037": 0x14, "031": 0xBE, "032": 0x05, "101": 0xD8})[0], "other")


class AHolderFoundByReading(unittest.TestCase):
    """The third unit sent no interrupt byte for a holder pushed in: load.wait_for_insert reads reg 0x101 instead."""

    class Io:
        def __init__(self, statuses):
            self.statuses = list(statuses)

        def read_interrupt(self, timeout):
            return None

        def read_reg(self, reg, request):
            return self.statuses.pop(0) if len(self.statuses) > 1 else self.statuses[0]

    def test_found(self):
        clock = iter(range(100)).__next__
        self.assertTrue(load.wait_for_insert(self.Io([0xD0, 0xD0, 0xD8]), 30, clock, found=load.holder_at_slot))

    def test_never_without_asking(self):
        clock = iter(range(100)).__next__
        self.assertFalse(load.wait_for_insert(self.Io([0xD8]), 10, clock))

    def test_not_while_the_motor_runs(self):
        clock = iter(range(100)).__next__
        self.assertFalse(load.wait_for_insert(self.Io([0xD9]), 10, clock, found=load.holder_at_slot))

    def test_taken_out_and_put_back_where_the_start_left_a_holder(self):
        for statuses, found in (([0xF8, 0xF0, 0xF0, 0xF8], True), ([0xF8], False), ([0xF8, 0xF0], False), ([0xF8, 0xF0, 0xF9], False)):
            with self.subTest(statuses):
                clock = iter(range(100)).__next__
                self.assertEqual(load.wait_for_insert(self.Io(statuses), 20, clock, found=load.HolderPutBack()), found)


class QuitsFromEveryStage(unittest.TestCase):
    """Quit135i on a made-up scanner that keeps its registers, from the values of reg 0x32 the starts and the loads leave
    (GitHub issue 23)."""

    class Io:
        def __init__(self, reg32, reg101):
            self.regs = {0x32: reg32, 0x101: reg101, 0x31: 0xFE, 0x100: 0xF0}
            self.holder, self.lamp, self.wrote32 = bool(reg101 & 0x08), reg101 & 0x04, []

        def read_reg(self, reg, request=None):
            if reg == 0x101:  # the home sensor reads as set once the other one is selected (bit 1 of reg 0x32 clear)
                base = 0xD8 if self.holder or not self.regs[0x32] & 0x02 else 0xD0
                return base | self.regs[0x101] & 0x20 | self.lamp
            return self.regs[reg]

        def control_out(self, request, value, data):
            pass

        def bulk_out(self, data):
            pass

        def control_in(self, request, value, length, index):
            return b"\x02"

    def quit(self, reg32, reg101, **how):
        io = self.Io(reg32, reg101)

        class Quit(quit.Quit135i):
            def write(self, *pairs):
                for reg, value in pairs:
                    io.regs[reg] = value
                    # selecting the sensor sets bit 2 and clears it, as the recordings read it back
                    if reg == 0x32:
                        io.wrote32.append(value)
                        if not io.holder:
                            io.regs[reg] = value & ~0x04 if value & 0x02 else value | 0x04

            def read(self, reg):
                return io.read_reg(reg)

            def run_motor(self, limit, watch=None):
                io.regs[0x101] |= 0x20
                return 0xF8, 0.88

        result = Quit(io, lambda s: None, lambda: 0.0, **how).run()
        return io, result

    def test_with_no_holder(self):
        for reg32, wrote in ((0x03, [0x01, 0x07]), (0x1B, [0x19, 0x1F]), (0x43, [0x41, 0x47]), (0x5B, [0x59, 0x5F])):
            with self.subTest("%02x" % reg32):
                io, result = self.quit(reg32, 0xD0, holder=False)
                self.assertEqual(io.wrote32, wrote)  # the bits kept; 41 and 47 are the ones the third unit's program wrote
                self.assertIsNone(result["move_seconds"])
                self.assertEqual(io.regs[0x31], 0x7E)

    def test_with_a_holder_loaded(self):
        for reg32 in (0x05, 0x1D):
            for standby in (True, False):
                with self.subTest("%02x" % reg32, standby=standby):
                    io, result = self.quit(reg32, 0xD8, standby=standby)
                    self.assertEqual(io.wrote32, [reg32, reg32 | 0x02])
                    self.assertEqual(io.regs[0x31], 0x7E if standby else 0xFE)

    def test_other_values_are_still_refused(self):
        for reg32, reg101, how in ((0x0B, 0xD0, {"holder": False}), (0x0D, 0xD8, {}), (0x45, 0xD8, {})):
            with self.subTest("%02x" % reg32), self.assertRaises(Aborted):
                self.quit(reg32, reg101, **how)


@recorded
class TheThirdUnitsRecordings(unittest.TestCase):
    def test_starts(self):
        plain, home, holder = [0xD0, 0xD8, 0xD0], [0xD0, 0xD9, 0xD8, 0xD0], [0xF8, 0xD8, 0xD9, 0xF9, 0xF8]
        for name, kind, status in (("open", "warm", plain), ("plain", "warm", plain),
                                   ("infrared", "warm, holder", holder), ("low", "warm, holder", holder),
                                   # the holder taken out after it came out: reg 0x101 = f0 (e0 for buttons)
                                   ("top", "warm", [0xF0] + plain), ("bw", "warm", [0xF0] + plain),
                                   ("slides", "warm", [0xF0] + plain), ("ladder", "warm", [0xF0] + plain),
                                   ("empty", "warm", [0xF0] + plain),
                                   # a scan stopped before: back to the home sensor first
                                   ("cancel", "warm", [0xF0] + home), ("buttons", "warm", [0xE0] + home)):
            with self.subTest(name):
                io, result = started(name)
                self.assertEqual(result["kind"], kind)
                self.assertEqual([v for _, v in result["status"]], status)
                if kind == "warm, holder":
                    self.assertAlmostEqual(result["move_seconds"], 1.6, delta=0.03)
                if status[-3:] == home[-3:]:
                    self.assertAlmostEqual(result["move_seconds"], 0.23, delta=0.02)

    def test_loads(self):
        # the program found the holder by its poll of reg 0x32 (no interrupt byte came) and loaded 0.5 s later
        for name, found in (("plain", 59.6225), ("top", 18.2255), ("bw", 36.2085), ("slides", 40.7163),
                            ("ladder", 29.0187), ("empty", 29.0449), ("cancel", 52.6714), ("buttons", 17.5668)):
            with self.subTest(name):
                io = ProgramPolls(LOGS[name])
                io.seek(found + 0.5 - load.PAUSE_AFTER_SIGNAL - 0.05)
                io.sleep(load.PAUSE_AFTER_SIGNAL)
                result = load.Load135i(io, io.sleep, io.clock, moved=name in ("cancel", "buttons")).run()
                self.assertEqual([v for _, v in result["status"]], [0xD8, 0xD9, 0xD1, 0xF1, 0xF0, 0xD1, 0xD9, 0xD8])
                self.assertAlmostEqual(result["forward_seconds"], 1.60, delta=0.02)
                self.assertEqual(io.sent.count(("OUT", *START)), 2)

    def test_what_the_load_reads_after_these_starts(self):
        regs = load.AFTER_START_REGS
        state = dict(zip(regs, load.AFTER_START_135I))
        for change in ({0x32: 0x1F}, {0x02: 0x1C}, {0x31: 0xF6}):
            with self.subTest(change):
                self.assertIsNone(load.after_start_problem_135i(tuple({**state, **change}[r] for r in regs)))
        self.assertIsNotNone(load.after_start_problem_135i(tuple({**state, 0x02: 0x18}[r] for r in regs)))

    def test_quits(self):
        for name, cut in (("plain", False), ("infrared", False), ("empty", False), ("cancel", True)):
            with self.subTest(name):
                io = ProgramPolls(LOGS[name])
                last = max(i for i, item in enumerate(io.items) if item[1:] == LAMP_OFF)
                io.seek(io.items[last - 1][0])
                result = quit.Quit135i(io, io.sleep, io.clock, after_scan=True, cut=cut).run()
                self.assertAlmostEqual(result["move_seconds"], 0.88, delta=0.02)
                written = [item[3] for item in io.sent if item[:3] == ("OUT", 0x83, 0) and item[3][:1] == b"\x31"]
                self.assertEqual(written, [b"\x31\x7e"] * 2)  # the standby written as the unit reads it (the first unit: 77)

    def test_the_quit_with_nothing_loaded(self):
        # with no holder ("open", reg 0x32 = 43), and with the holder the start-up move left at the slot ("irpreview")
        first = owner("135i-schabert68") / "run2/scanner-test-1436-20261218-191042/usb-20261218-190401-panorama.log"
        for path, how, wrote in ((LOGS["open"], {"holder": False}, [b"\x32\x41", b"\x32\x47"]),
                                 (LOGS["irpreview"], {"at_slot": True}, [b"\x32\x1d", b"\x32\x1f"]),
                                 (first, {"at_slot": True}, [b"\x32\x1d", b"\x32\x1f"])):
            with self.subTest(path.name):
                io = ProgramPolls(path)
                last = max(i for i, item in enumerate(io.items) if item[1:] == LAMP_OFF)
                io.seek(io.items[last - 1][0])
                result = quit.Quit135i(io, io.sleep, io.clock, **how).run()
                self.assertEqual([item[3] for item in io.sent if item[:3] == ("OUT", 0x83, 0) and item[3][:1] == b"\x32"], wrote)
                if "at_slot" in how:
                    self.assertAlmostEqual(result["move_seconds"], 0.88, delta=0.02)


if __name__ == "__main__":
    unittest.main()
