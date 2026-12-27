"""What a 135i is sent after the first scan of a session, or at a resolution the first two owners' Mac recordings do
not have, against the recordings that have it: a scan calibrated anew from the state a pass leaves
(session.later, `after_pass`), the load after an eject and the scan after it (load.Reload135i, `loaded_again`), whole
scans at 600 to 7200. The third owner's Mac and the first one's are held against ours transfer for transfer, as in
tests/models/test_135i.py; the second owner's programs on Windows ask and write a little otherwise (`ByWrites`)."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from optiscan.plustek import models
from optiscan.plustek.chip import motor_tables, session
from optiscan.plustek.chip.sequence import START, Aborted
from optiscan.plustek.model135i import of135i, toggle
from optiscan.plustek.sequences import framescan, load, quit, scan, start
from tests.driver.test_framescan import Model135i
from tests.helpers.locked import locked
from tests.helpers.owners import owner
from tests.helpers.trace_io import load as load_trace
from tests.models.test_135i import BLACK, BLACK_FF, BUTTONS2, DARK_LINES, LAMP_OFF, WHITE, WHITE_LINES, CodesIo, Io135i, recorded, requests
from tests.models.test_135i_units import LOGS as THIRD, ProgramPolls

third = unittest.skipUnless(THIRD, "the third 135i owner's recordings are not here")
SECOND = owner("135i-alfonscarpio")
SECOND2 = SECOND / "run2/scanner-test-1436-20261219-094245"
STOPPED = SECOND / "logs/usb-20261217-215104-plain.log"  # VueScan: a scan at 28.1 s where one was stopped before (e8)
EMPTY, CANCEL, PANORAMA2 = (SECOND2 / f"usb-20261219-{name}.log" for name in ("093954-empty", "094146-cancel", "093142-panorama"))
second = unittest.skipUnless(STOPPED.exists() and EMPTY.exists(), "the second 135i owner's recordings are not here")


class LaterIo(CodesIo, ProgramPolls):
    """The recording with the front-end codes let through, and without what only the third unit's program does: its
    polls, the red gain written once more after the white lines, one more read of reg 0x31 at the end of a pass."""

    def _next(self, *want):
        while True:
            at, item = self.pos, self.items[self.pos][1:]
            poll = item[:3] in (("IN", 0x8E, 0x3522), ("IN", 0x8E, 0x3222)) and want[:3] != item[:3]
            gain = item[:3] == ("OUT", 0x83, 0) and item[3][:4] == b"\x51\x02\x5d\x00" and (want[0] != "OUT" or len(want) > 3)
            pins = item[:3] == ("IN", 0x8E, 0x3122) and want == ("IN", 0x18E, 0x0022)
            if not (poll or gain or pins):
                return super()._next(*want)
            self.pos = at + 1


def narrow(m: session.Shape) -> session.Shape:
    """`m` for a line of 5184 pixels of the sensor instead of 5256: the third owner's program in its modes for slides and
    for black and white. The rest follows by the same arithmetic."""
    pixels = m.line_pixels * 5184 // 5256
    maxwd = int("".join(pair[4:] for line in m.pass_ for pair in line.split() if pair[:3] in ("029", "02a")), 16)
    lines = {**session._two("086", "087", 35 + 5184), **session._two("029", "02a", maxwd - (m.line_pixels - pixels) // (2 if pixels == 5184 else 4))}
    eight = (8 * pixels * 6 + 0x1FFF) // 0x2000
    return m._replace(
        line_pixels=pixels, cal_dark=session._with(m.cal_dark, {**lines, "02b": (pixels * 6 + 0x1FFF) // 0x2000}),
        cal_white=session._with(m.cal_white, {**lines, "02b": eight}),
        pass_=session._with(m.pass_, {**lines, "02b": scan.buffer_select(m.scan_table, scan.LPERIOD, pixels * 6)}))


def picture(m: session.Shape, both_lights: bool = False) -> list:
    """Image data for the shots of a calibration of the shape `m`."""
    def line(pixels, black, white):
        return b"".join(struct.pack("<HHH", *(black if i < 31 else white)) for i in range(pixels))

    n, lit = 2 if both_lights else 1, (30000,) * 3
    return [line(512, BLACK, lit) * n, line(512, BLACK_FF, lit) * n, line(m.cal_line_pixels, (0, 0, 0), WHITE) * n,
            line(512, BLACK, lit) * n, line(512, BLACK_FF, lit) * n,
            *(struct.pack("<HHH", *level) * (m.line_pixels * session.SHADING_LINES * n) for level in (DARK_LINES, WHITE_LINES))]


def at_scan(path, nth: int) -> LaterIo:
    """A recording at its scan `nth`, from the reads of reg 0x101 that come before the request."""
    io = LaterIo(path)
    at, seen = requests(io.items)[nth], 0
    while seen < sum(models.OF135I.profile.setup_reads[::2]):
        at -= 1
        seen += io.items[at][1:4] == ("IN", 0x18E, 0x0122)
    io.pos, io.now = at, io.items[at][0]
    return io


def scanned(path, nth: int, dpi: int = 3600, after_pass: bool = False, infrared: bool = False, narrower: bool = False):
    """The scan `nth` of a recording, whole."""
    io = at_scan(path, nth)
    got, lamp_on = [0], bool(io.items[io.pos][4][0] & 0x04)

    def sink(data):
        got[0] += len(data)

    if infrared:
        run = toggle.ToggleScan(io, sink, io.sleep, io.clock, lamp_on, after_pass)
    else:
        run = scan.Scan(io, sink, io.sleep, io.clock, lamp_on, dpi=dpi, after_pass=after_pass)
    if narrower:
        run.shape = narrow(run.shape)
        run.pass_line_bytes = run.shape.line_bytes
    io.image_data = picture(run.shape, infrared)
    return io, run.run(), got[0]


def statuses(result) -> list:
    return [v for _, v in result["status"]]


class Shapes(unittest.TestCase):
    """session.shape and session.later against the vendor's arithmetic, without a recording."""

    def registers(self, lines) -> dict:
        return dict(pair.split("=") for line in lines for pair in line.split())

    def test_every_resolution_by_the_arithmetic(self):
        for dpi in (600, 1200, 1800, 2400, 3600, 7200):
            with self.subTest(dpi=dpi):
                m = session.shape(models.OF135I, dpi)
                self.assertEqual(m.lines, session.pass_lines(7200) + 4 if dpi > 3600 else (36219 * dpi + 1800) // 3600)
                regs = self.registers(m.pass_)
                self.assertEqual(int(regs["0a5"], 16), scan.step_count(m.scan_table))
                self.assertEqual(int(regs["0ab"], 16), scan.step_count(m.scan_table))
                self.assertEqual(int(regs["025"] + regs["026"] + regs["027"], 16), m.lines)
                self.assertEqual(int(regs["02b"], 16), scan.buffer_select(m.scan_table, scan.LPERIOD, m.line_bytes))
                self.assertLessEqual(m.read_lines * m.line_bytes, 0x80000)
                self.assertEqual(int(regs["086"] + regs["087"], 16) - int(regs["083"] + regs["084"], 16), 5256 * (2 if dpi > 3600 else 1))
        self.assertEqual(session.shape(models.OF135I, 7200).lines, session.LINES_7200_135I)

    def test_a_later_scan_differs_in_the_order_and_in_the_buffer_of_the_still_shots(self):
        for dpi in (600, 1200, 1800, 2400, 3600, 7200):
            with self.subTest(dpi=dpi):
                first = session.shape(models.OF135I, dpi)
                again, reloaded = session.later(first), session.later(first, after_pass=False)
                a, b = self.registers(first.mode_table), self.registers(again.mode_table)
                self.assertEqual({k: v for k, v in a.items() if k not in b}, dict.fromkeys(("08a", "08b", "08c", "08d", "08e", "08f"), "00"))
                self.assertEqual(b, {k: v for k, v in a.items() if k in b})
                self.assertEqual((reloaded.mode_table, reloaded.cal_dark), (first.mode_table, again.cal_dark))
                for name, pixels in (("cal_short", 512), ("cal_line", first.cal_line_pixels), ("cal_dark", first.line_pixels)):
                    old, new = self.registers(getattr(first, name)), self.registers(getattr(again, name))
                    self.assertEqual({k for k in new if new[k] != old[k]}, {"02b"})
                    self.assertEqual(int(new["02b"], 16), -(-8 * pixels * 6 // 0x2000))
                self.assertEqual((again.cal_white, again.pass_), (first.cal_white, first.pass_))

    def test_the_135_has_no_later_scan(self):
        with self.assertRaises(ValueError):
            session.shape(models.OF135, 1200)


class ScansOfTheMacsProgram(unittest.TestCase):
    def ended(self, result, before):
        self.assertEqual(statuses(result)[0], before)
        self.assertEqual(statuses(result)[-1], 0xF8)

    @third
    def test_a_first_scan_of_the_third_unit(self):
        io, result, got = scanned(THIRD["plain"], 0)
        self.assertEqual(got, 36219 * 5256 * 6)
        self.ended(result, 0xD8)

    @third
    def test_a_first_scan_at_600(self):
        io, result, got = scanned(THIRD["ladder"], 0, 600)
        self.assertEqual(got, 6037 * 876 * 6)
        self.assertAlmostEqual(result["pass_seconds"], 22.6, delta=1)
        self.ended(result, 0xD8)

    @third
    def test_a_first_scan_with_both_rows(self):
        """7200: 4.6 GB in 541 s, eight lines a read."""
        io, result, got = scanned(THIRD["top"], 0, 7200)
        self.assertEqual(got, 72441 * 10512 * 6)
        self.assertAlmostEqual(result["pass_seconds"], 540.8, delta=0.5)
        self.assertEqual(len(result["dark"]), 10512 * 3)
        self.assertEqual({len(item[1]) for item in io.sent if item[0] == "BULKOUT"}, {512, 128000})  # a table of 10512 pixels
        self.ended(result, 0xD8)

    @third
    def test_later_scans_of_the_third_unit(self):
        for name, nth, dpi, seconds in (("ladder", 2, 1800, 67.6), ("ladder", 4, 2400, 90.1)):
            with self.subTest(dpi=dpi):
                io, result, got = scanned(THIRD[name], nth, dpi, after_pass=True)
                m = session.shape(models.OF135I, dpi)
                self.assertEqual(got, m.lines * m.line_bytes)
                self.assertAlmostEqual(result["pass_seconds"], seconds, delta=1)
                self.ended(result, 0xF8)

    @recorded
    def test_a_later_scan_of_the_first_unit(self):
        io, result, got = scanned(BUTTONS2, 1, 1800, after_pass=True)
        self.assertEqual(got, 18110 * 2628 * 6)
        self.assertEqual(io.sent.count(("OUT", *START)), 8)  # five shots, dark and white lines, the pass
        tables = [item[1] for item in io.sent if item[0] == "BULKOUT" and len(item[1]) == 512]
        self.assertEqual(tables[-3:], [motor_tables.pack(session.shape(models.OF135I, 1800).scan_table)] * 3)
        for gap, pause in io.pauses:
            if pause:
                self.assertAlmostEqual(pause, gap, delta=0.015 if pause < 0.5 else 0.9)  # polls come 11 to 23 ms apart
        self.ended(result, 0xF8)

    @third
    def test_a_later_scan_with_infrared(self):
        io, result, got = scanned(THIRD["bw"], 2, after_pass=True, infrared=True, narrower=True)
        self.assertEqual(got, (2 * 36219 - 40) * 5184 * 6)
        self.assertAlmostEqual(result["pass_seconds"], 270.3, delta=0.5)
        self.ended(result, 0xF8)


LAST = [("PAIR", reg) for reg in (0x32, 0x33, 0x36, 0x3A)]


class ByWrites:
    """A recording of a program on Windows, which pauses, polls and groups its registers otherwise than the Mac's: what is
    written must be written in the recorded order, register by register, and a read is answered with what the scanner
    said between the same two writes (or last before them). `differs`: (register, recorded, ours) -> bool for the values
    that are not ours; the codes of the front end follow from image data, which the logs do not have. `theirs`:
    (register, value) that only the recording has."""
    model = models.OF135I

    def __init__(self, path, at: float, differs, theirs=()):
        self.items, self.differs, self.sent, self.image_data = [], differs, [], []
        for item in load_trace(path):
            if item[0] < at:
                self.first = len(self.items)
            if item[1] == "OUT" and item[2] & 0xFF == 0x83:
                self.items += [(item[0], "PAIR", item[2] & 0x100 | reg, value) for reg, value in zip(item[4][::2], item[4][1::2])
                               if (reg, value) not in theirs]
            else:
                self.items.append(item)
        self.pos = self.first = self.first + 1  # behind the last write that was matched
        self.asked, self.now = {}, at

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def _write(self, *want):
        while self.items[self.pos][1] in ("IN", "BULKIN"):
            self.pos += 1
        if want[:2] in (("PAIR", 0x114), ("PAIR", 0x115)):
            return  # the Mac's register table has these two, the one of Windows not
        if want[:2] in LAST and self.items[self.pos][1:3] != want[:2]:  # at the table's end there, or in their places
            at = next(i for i in range(self.pos, self.pos + 120) if self.items[i][1:3] == want[:2])
            self.items.insert(self.pos, self.items.pop(at))
        t, *item = self.items[self.pos]
        if tuple(item) != want and not (item[0] == "PAIR" == want[0] and item[1] == want[1] and self.differs(*item[1:], want[2])):
            raise AssertionError(f"t={t:.3f}: driver writes {want}, recording has {tuple(item)}")
        self.pos, self.now = self.pos + 1, t

    def control_out(self, value, index, data, **allow):
        self.sent.append(("OUT", value, index, bytes(data)))
        if value & 0xFF == 0x83:
            for reg, v in zip(data[::2], data[1::2]):
                self._write("PAIR", value & 0x100 | reg, v)
        else:
            self._write("OUT", value, index, bytes(data))

    def bulk_out(self, data):
        self.sent.append(("BULKOUT", bytes(data)))
        self._write("BULKOUT", len(data))

    def bulk_in(self, length, timeout_ms=None):
        return self.image_data.pop(0) if self.image_data else bytes(length)

    def control_in(self, value, index, length, brequest=0xA0):
        want = ("IN", value, index)
        after = max(self.asked.get(want, 0), self.pos)
        for i in range(after, len(self.items)):
            if self.items[i][1] not in ("IN", "BULKIN"):
                break
            if self.items[i][1:4] == want:
                self.asked[want], self.now = i + 1, self.items[i][0]
                return self.items[i][4][:length]
        for i in range(min(after, len(self.items) - 1), self.first - 60, -1):
            if self.items[i][1:4] == want:
                return self.items[i][4][:length]
        raise AssertionError(f"t={self.now:.3f}: the recording never reads {want}")

    def read_gpio(self, brequest=0xA0):
        return self.control_in(0x8A, 0x26FE, 1)[0]


class Calibration(scan.Scan):
    """The scan up to its pass."""

    def _pass(self):
        return {}

    _return = _pass


def windows(reg, theirs, ours) -> bool:
    """How a program on Windows sets up the front end otherwise: the lamp off and on again where the Mac's writes it on
    twice, a buffer of 16 banks (its layout, and MAXWD that follows it), and the codes it worked out."""
    return (reg, theirs, ours) == (0x03, 0x20, 0x30) or 0xE0 <= reg <= 0xF8 or reg in (0x29, 0x2A, 0x5D, 0x5E)


@second
class LaterScansOnWindows(unittest.TestCase):
    """The second owner's logs, 2026-12-17 and 2026-12-19: where the scan starts from, the calibration that follows."""

    def calibrated(self, path, at, dpi=3600, **how):
        io = ByWrites(path, at, windows)
        run = Calibration(io, None, io.sleep, io.clock, dpi=dpi, after_pass=how.get("after_pass", False))
        run.loaded_again = how.get("loaded_again", False)
        io.image_data = picture(run.shape)
        return io, run.run()

    def test_after_a_stopped_pass(self):
        """VueScan from reg 0x101 = e8: the table and the buffers of a later scan, and "scan finished" set again by the
        front end's reset."""
        io, result = self.calibrated(STOPPED, 28.03, after_pass=True)
        self.assertEqual(statuses(result)[:2], [0xE8, 0xDC])

    def test_after_an_eject_and_a_new_load(self):
        for path, at, dpi in ((EMPTY, 15.0, 1200), (CANCEL, 11.8, 3600)):
            with self.subTest(path.name):
                io, result = self.calibrated(path, at, dpi, loaded_again=True)
                self.assertEqual(statuses(result)[0], 0xD8)


class WindowsIo(Io135i):
    """A recording of a program on Windows without its read of index 0x20 after every write; its register reads bring one
    byte more or less than ours. `idle`: a scan is asked for right behind the load, and the look at regs 0x31 and 0x100
    that ends a load otherwise is not there."""

    def __init__(self, path, idle=True):
        super().__init__(path)
        self.items = [item for item in self.items if item[1:4] != ("IN", 0x8E, 0x0020)]
        self.idle = idle

    def control_in(self, value, index, length, brequest=0xA0):
        answer = {(0x8E, 0x3122): b"\xf7\x55", (0x18E, 0x0022): b"\xf0\x55"}.get((value, index))
        if not self.idle and answer and self.items[self.pos][1:4] == ("IN", 0x18E, 0x0122):
            return answer
        return self._next("IN", value, index)[4][:length]


@second
class LoadsAfterAnEject(unittest.TestCase):
    whole = [0xF8, 0xD9, 0xD1, 0xF1, 0xF0, 0xD1, 0xD9, 0xD8]

    def test_the_recordings(self):
        """After a scan and its eject (QuickScan Plus), and after a stopped scan and its eject (QuickScan Plus and
        VueScan), where reg 0x101 has no "scan finished" bit. The tables are the scan clock's fast table (the .bulk files
        of the two whole ones)."""
        table = motor_tables.pack(session.shape(models.OF135I).fast_table)
        for path, at, cut in ((EMPTY, 6.21, False), (CANCEL, 5.82, False), (PANORAMA2, 7.49, True),
                              (SECOND / "logs/usb-20261217-221505-panorama.log", 92.2, True)):
            with self.subTest(path.name):
                io = WindowsIo(path, idle=path is not PANORAMA2)
                io.seek(at)
                result = load.load_135i(io, io.sleep, io.clock, reload=True).run()
                self.assertEqual(statuses(result), [v & ~0x10 for v in self.whole] if cut else self.whole)
                self.assertAlmostEqual(result["forward_seconds"], 1.61, delta=0.02)
                self.assertAlmostEqual(result["back_seconds"], 1.15, delta=0.03)
                self.assertLess(result["sensor_back_seconds"], load.SENSOR_BACK_LIMIT_SECONDS)
                self.assertEqual([item[1] for item in io.sent if item[0] == "BULKOUT"], [table] * 4)
                self.assertEqual(io.sent.count(("OUT", *START)), 2)

    def test_no_scan_before_is_the_ordinary_load(self):
        """The eject of a holder that was loaded and not scanned leaves reg 0x32 = 1f and 0x101 = f8, as a start with the
        holder at the slot: the warm load, on record from there three times (tests/models/test_135i.py)."""
        warm = dict(zip(load.AFTER_START_REGS, load.AFTER_WARM_START_135I))
        self.assertEqual(load.form_135i(tuple(warm.values())), {"warm": True, "again": False, "moved": False})


@second
class SwitchedOnWithAHolder(unittest.TestCase):
    def test_the_recording(self):
        """start.BringOut135i against VueScan's start of the second unit with the holder in its slot at power-on: what is
        written is written in the same order, the move is the same. That program puts 21 into reg 0x37 where ours writes
        back what it read, 0f into reg 0x13, switches the lamp register to 10 before 00; ours has the Mac's regs 0x114
        and 0x115."""
        path = SECOND / "logs/usb-20261217-230338-open.log"
        io = ByWrites(path, 35.27, lambda reg, theirs, ours: (reg, theirs, ours) in ((0x37, 0x21, 0x15), (0x13, 0x0F, 0x0D)), {(0x03, 0x10)})
        result = start.BringOut135i(io, io.sleep, io.clock).run()
        self.assertEqual((result["holder"], result["kind"], result["beyond_home"]), (True, "cold, holder", False))
        self.assertEqual(statuses(result), [0x48, 0xD8, 0xD9, 0xF9, 0xF8])
        self.assertAlmostEqual(result["move_seconds"], 1.6, delta=0.03)
        self.assertEqual([len(item[1]) for item in io.sent if item[0] == "BULKOUT"], [512] * 2)
        # what it leaves is the state a warm start leaves with the holder at the slot, and the program loads from it
        left = {item[2] & 0x100 | item[3] >> 8: item[4][0] for item in load_trace(path)
                if item[1] == "IN" and item[2] & 0xFF == 0x8E and item[3] & 0xFF == 0x22 and 36.9 < item[0] < 37.45}
        self.assertEqual((left[0x32], left[0x101]), (0x1F, 0xF8))

    def test_the_load_from_there(self):
        """Its rollers did not take the holder (a byte had come with no push): the same moves, up to that."""
        io = WindowsIo(SECOND / "logs/usb-20261217-230338-open.log")
        io.seek(37.49)
        run = load.load_135i(io, io.sleep, io.clock, warm=True)
        run.stop = lambda: None  # ours ends there; that program goes on with the way back
        with self.assertRaises(Aborted) as missed:
            run.run()
        self.assertIn("rollers did not take the holder", str(missed.exception))


class QuitsOnTheScansClock(unittest.TestCase):
    """Reg 0x32 after a scan depends on its resolution; the quit takes it as it is."""

    def quit(self, path, io, **how):
        last = max(i for i, item in enumerate(load_trace(path)) if item[1:] == LAMP_OFF)
        io = io(path, load_trace(path)[last - 1][0] - 0.01, lambda *_: False)
        result = quit.Quit135i(io, io.sleep, io.clock, after_scan=True, **how).run()
        return result, [data for way, value, _, data in (item for item in io.sent if item[0] == "OUT") if value == 0x83 and data[0] == 0x32]

    @third
    def test_after_a_scan_at_7200(self):
        result, wrote = self.quit(THIRD["top"], ByWrites)
        self.assertEqual((statuses(result), wrote), ([0xF8, 0xD9, 0xF9, 0xF8], [b"\x32\x15", b"\x32\x17"]))
        self.assertAlmostEqual(result["move_seconds"], 0.88, delta=0.02)

    @second
    def test_after_a_stopped_scan_at_600(self):
        path = SECOND / "run2/scanner-test-1436-20261219-083234/usb-20261219-082425-irpreview.log"
        result, wrote = self.quit(path, ByWrites, cut=True)
        self.assertEqual((statuses(result), wrote), ([0xE8, 0xC9, 0xE9, 0xE8], [b"\x32\x8d", b"\x32\x8f"]))
        self.assertAlmostEqual(result["move_seconds"], 0.88, delta=0.02)


class WhichLoad(unittest.TestCase):
    """load.form_135i: the load is chosen by the state read, or refused."""

    def form(self, base, period=None, **change):
        state = dict(zip(load.AFTER_START_REGS, base))
        return load.form_135i(tuple({**state, **{int(k[1:], 16): v for k, v in change.items()}}.values()), period)

    def test_forms(self):
        plain, warm, ejected = load.AFTER_START_135I, load.AFTER_WARM_START_135I, load.AFTER_EJECT_135I
        again = {"warm": False, "again": True, "moved": False}
        for base, change, form in (
            (plain, {}, {"warm": False, "again": False, "moved": False}),
            (plain, {"r32": 0x1F}, {"warm": False, "again": False, "moved": False}),   # the third unit
            (plain, {"r02": 0x1C}, {"warm": False, "again": False, "moved": True}),
            (warm, {}, {"warm": True, "again": False, "moved": False}),
            (warm, {"r02": 0x08}, again), (plain, {"r02": 0x08, "r32": 0x1F}, again),
            (ejected, {}, {"reload": True, "again": False}),
            (ejected, {"r101": 0xE8}, {"reload": True, "again": False}),
            (ejected, {"r31": 0xFE}, {"reload": True, "again": False}),                # the pins of a unit
            (ejected, {"r02": 0x08, "r101": 0xD8}, {"reload": True, "again": True}),
            (ejected, {"r02": 0x08, "r32": 0x97, "r101": 0xC8}, {"reload": True, "again": True}),
        ):
            with self.subTest(base=base, change=change):
                self.assertEqual(self.form(base, **change), form)

    def test_refusals(self):
        ejected = load.AFTER_EJECT_135I
        for base, change, words in (
            (ejected, {"r101": 0xF9}, "motor"), (ejected, {"r101": 0xD8}, "0x101 = d8"), (ejected, {"r101": 0xE0}, "0x101 = e0"),
            (ejected, {"r32": 0x9B}, "0x032 = 9b"), (ejected, {"r32": 0x97}, "0x032 = 97"), (ejected, {"r02": 0x1C}, "0x002 = 1c"),
            (ejected, {"r100": 0x70}, "0x100 = 70"), (ejected, {"r01": 0x00}, "0x001 = 00"),
            (load.AFTER_WARM_START_135I, {"r101": 0xE8}, "0x101 = e8"),
        ):
            with self.subTest(change=change), self.assertRaises(ValueError) as refused:
                self.form(base, **change)
            self.assertIn(words, str(refused.exception))

    def test_after_a_scan_at_7200_none(self):
        """It leaves reg 0x32 = 1f after its eject (15, 17, 1f: two recordings of the quit), as a session with no scan;
        the line period says which clock the moves would be made on."""
        self.assertTrue(self.form(load.AFTER_WARM_START_135I, period=0x7530)["warm"])
        with self.assertRaises(ValueError) as refused:
            self.form(load.AFTER_WARM_START_135I, period=0x36B0)
        self.assertIn("7200", str(refused.exception))


# states of a 135i as of135i.read_state has them (an owner's scanner, 2026-12-20 and 2026-12-21; e8 from the recordings)
IDLE = {"gpio": 0x00, "037": 0x35, "031": 0xF7, "100": 0xF0, "001": 0x22, "002": 0x18, "003": 0x00, "009": 0x00, "033": 0x0E,
        "07d": 0x00, "07e": 0x36, "07f": 0xB0}
AFTER_SCAN = {**IDLE, "002": 0x30, "032": 0x95, "101": 0xF8}
EJECTED = {**IDLE, "032": 0x9F, "101": 0xF8, "033": 0x8E}
RELOADED = {**IDLE, "002": 0x1C, "032": 0x95, "101": 0xD8}
STOPPED_TOO = {"101": 0xE8}  # the same after a scan that was stopped, but for this
STARTED = {**IDLE, "032": 0x1F, "101": 0xF8, "033": 0x8E, "07e": 0x75, "07f": 0x30}
LOADED = {**STARTED, "002": 0x1C, "032": 0x1D, "101": 0xD8, "033": 0x0E}


def allowed(steps: str) -> dict:
    return {models.TRIAL_VARIABLE: steps}


class Standing:
    """What of135i.Run asks of the transport besides the transfers of a step: the reads of the state, answered from `regs`,
    and the bytes of the interrupt endpoint (None: nothing came). Alone it refuses every write."""
    model = models.OF135I

    def __init__(self, regs, signals=(), io=None):
        self.regs, self.signals, self.io, self.step, self.now = regs, list(signals), io, None, 0.0

    def __getattr__(self, name):
        if self.__dict__.get("io") is None:
            raise AssertionError(f"nothing is to be sent here: {name}")
        return getattr(self.io, name)

    def read_reg(self, reg, brequest=0xA0):
        return self.regs["%03x" % reg]

    def read_gpio(self, brequest=0xA0):
        return self.regs["gpio"]

    def read_interrupt(self, timeout_ms):
        self.sleep(timeout_ms / 1000)
        return self.signals.pop(0) if self.signals else None

    def clock(self):
        return self.io.clock() if self.io else self.now

    def sleep(self, seconds):
        self.now += seconds
        if self.io:
            self.io.sleep(seconds)

    def join(self):
        pass

    def run(self, folder, steps: str) -> of135i.Run:
        self.said = []
        return of135i.Run(self, Path(folder), self.sleep, self.clock, self.said.append, allowed(steps))


class WhichSteps(unittest.TestCase):
    """What a request needs allowed (of135i.steps_needed), and that nothing is sent without it."""

    @locked
    def test_steps(self):
        for args, steps in ((("scan", "loaded"), ("scan",)), (("scan", "after scan"), ("scan", "again")), (("infrared", "scan stopped"), ("infrared", "again")),
                            (("scan", "loaded", 7200), ("scan", "ultra")), (("scan", "after scan", 7200), ("scan", "again", "ultra")),
                            (("frames", "after scan"), ("frames", "again")), (("preview", "after scan"), ("preview", "again")),
                            (("load", "ejected"), ("load", "reload")), (("load", "started, holder"), ("load",)), (("quit", "ejected"), ("quit",))):
            self.assertEqual(of135i.steps_needed(*args), steps)
            self.assertLessEqual(set(steps), set(models.STEPS))
        self.assertEqual(of135i.step_missing(models.OF135I, "scan", "after scan", 7200, allowed("scan,ultra")), "again")
        self.assertIsNone(of135i.step_missing(models.OF135I, "scan", "after scan", 7200, allowed("scan,ultra,again")))
        self.assertEqual(of135i.starts_from("scan", environ=allowed("scan")), ("loaded",))
        self.assertEqual(of135i.starts_from("scan", environ=allowed("scan,again")), ("loaded", "after scan", "scan stopped"))
        self.assertIn("ejected", of135i.starts_from("load", environ=allowed("load,reload")))
        self.assertNotIn("ejected", of135i.starts_from("load", environ=allowed("load,again")))
        self.assertEqual(of135i.starts_from("frames", environ=allowed("frames")), ("loaded",))

    @locked
    def test_refused_without_them(self):
        for regs, steps, ask, missing in (
            (AFTER_SCAN, "scan", lambda run: run.scan(1200), "again"), ({**AFTER_SCAN, **STOPPED_TOO}, "infrared", lambda run: run.scan(3600, infrared=True), "again"),
            (EJECTED, "load", lambda run: run.load(1), "reload"), (LOADED, "scan", lambda run: run.scan(7200), "ultra"),
        ):
            with self.subTest(missing), tempfile.TemporaryDirectory() as d:
                with self.assertRaises(of135i.Refused) as refused:
                    ask(Standing(regs).run(d, steps))
                self.assertIn(f"`{missing}` has not run", str(refused.exception))

    def test_resolutions(self):
        with tempfile.TemporaryDirectory() as d:
            for dpi in (300, 900, 4800):
                with self.assertRaises(of135i.Refused) as refused:
                    Standing(LOADED).run(d, "scan,ultra").scan(dpi)
                self.assertIn("600, 1200, 1800, 2400, 3600 or 7200", str(refused.exception))


class ThroughTheRun(unittest.TestCase):
    """of135i.Run: the state read decides which form is sent."""

    @second
    def test_loads_after_an_eject(self):
        for path, at, regs in ((EMPTY, 6.21, EJECTED), (SECOND / "logs/usb-20261217-221505-panorama.log", 92.2, {**EJECTED, **STOPPED_TOO})):
            with self.subTest(path.name), tempfile.TemporaryDirectory() as d:
                io = Standing(regs, [0x08, None, None, 0x08], WindowsIo(path))  # the first lay there: no push goes with it
                io.io.seek(at)
                r = io.run(d, "load,reload").load(5)
                self.assertEqual((r["stopped"], io.signals), (None, []))
                self.assertAlmostEqual(r["forward_seconds"], 1.61, delta=0.02)

    def test_a_load_by_a_byte_that_was_waiting_is_not_made(self):
        for regs in (STARTED, {**STARTED, "032": 0x07, "101": 0xD8}):
            with tempfile.TemporaryDirectory() as d:
                io = Standing(regs, [0x08])
                with self.assertRaises(of135i.Stopped) as stopped:
                    io.run(d, "load").load(2)
                self.assertIn("before any write: no insert signal", str(stopped.exception))
                self.assertIn("take", io.said[0])

    def test_after_7200_the_load_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            regs = {**EJECTED, "032": 0x1F}
            self.assertEqual(of135i.stage(regs), ("ejected", of135i.AFTER_7200))
            with self.assertRaises(of135i.Stopped) as stopped:
                Standing(regs).run(d, "load,reload").load(2)
            self.assertIn("7200", str(stopped.exception))

    @third
    def test_a_later_scan(self):
        with tempfile.TemporaryDirectory() as d:
            io = Standing(AFTER_SCAN, io=at_scan(THIRD["ladder"], 2))
            io.io.image_data = picture(session.shape(models.OF135I, 1800))
            r = io.run(d, "scan,again").scan(1800)
            self.assertEqual((r["stopped"], r["lines"], r["of_lines"]), (None, 18110, 18110))
            self.assertEqual((Path(d) / "pass.raw").stat().st_size, 18110 * 2628 * 6)
            self.assertEqual(json.loads((Path(d) / "pass.json").read_text())["line_pixels"], 2628)

    def test_the_calibration_that_fits_the_state(self):
        for regs, after_pass, again in ((LOADED, False, False), (AFTER_SCAN, True, False), ({**AFTER_SCAN, **STOPPED_TOO}, True, False),
                                        ({**AFTER_SCAN, "032": 0x15}, True, False), (RELOADED, False, True), ({**RELOADED, "032": 0x8D, "101": 0xC8}, False, True)):
            for infrared in (False, True):
                with self.subTest(regs=regs, infrared=infrared), tempfile.TemporaryDirectory() as d:
                    seen = []
                    with mock.patch.object(scan.Scan, "run", lambda run: seen.append(run) or {}):
                        Standing(regs).run(d, "scan,infrared,again").scan(3600, infrared=infrared)
                    self.assertEqual((seen[0].after_pass, seen[0].loaded_again), (after_pass, again))
                    self.assertEqual(isinstance(seen[0], toggle.ToggleScan), infrared)

    def test_a_calibration_that_was_given_up_is_not_gone_on_from(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(of135i.Stopped) as stopped:
                Standing({**AFTER_SCAN, "002": 0x78}).run(d, "scan,again").scan(1200)
            self.assertIn("before any write: reg 0x02 = 78", str(stopped.exception))
        self.assertEqual(of135i.stage({**RELOADED, "002": 0x00})[0], "other")
        with self.assertRaises(ValueError):
            of135i.calibration(EJECTED)

    def test_the_quit_and_the_eject_that_fit_the_state(self):
        plain = {"holder": True, "after_scan": False, "cut": False, "at_slot": False, "ejected": False, "loaded_again": False}
        cut = {"after_scan": True, "cut": True}
        for regs, how in ((LOADED, {}), (AFTER_SCAN, {"after_scan": True}), ({**AFTER_SCAN, **STOPPED_TOO}, cut),
                          (RELOADED, {"after_scan": True, "loaded_again": True}), ({**RELOADED, "101": 0xC8}, {**cut, "loaded_again": True}),
                          (STARTED, {"at_slot": True}), (EJECTED, {"ejected": True}), ({**EJECTED, **STOPPED_TOO}, {"ejected": True, "cut": True}),
                          ({**EJECTED, "031": 0xFF, "032": 0x9B, "100": 0x70, "101": 0xE0}, {"ejected": True, "cut": True, "holder": False})):
            for step in ("quit", "eject")[:1 if regs["033"] & 0x80 else 2]:
                with self.subTest(regs=regs, step=step), tempfile.TemporaryDirectory() as d:
                    seen = []
                    with mock.patch.object(quit.Quit135i, "run", lambda run: seen.append(run) or {}):
                        getattr(Standing(regs).run(d, step), step)()
                    self.assertEqual({k: getattr(seen[0], k) for k in plain}, {**plain, **how})
                    self.assertEqual(seen[0].to_standby, step == "quit")


class QuitsPutTogether(unittest.TestCase):
    """The quits no recording has, on a scanner that answers by the sensors: that they go through."""

    class Answers:
        model = models.OF135I

        def __init__(self, idle, reg32):
            self.now, self.idle, self.regs, self.until, self.sent = 0.0, idle, {0x31: 0xF7, 0x32: reg32}, None, []

        def clock(self):
            return self.now

        def sleep(self, seconds):
            self.now += seconds

        def control_in(self, value, index, length, brequest=0xA0):
            self.now += 0.001
            reg = (value & 0x100) | index >> 8
            if index == 0x0018:
                return b"\x02"  # a table taken
            if reg != 0x101:
                return bytes([self.regs.get(reg, 0), 0x55])[:length]
            if self.until is None:
                return bytes([self.idle, 0x55])[:length]
            return bytes([self.idle & ~0x20 | (0x01 if self.now < self.until else 0x20), 0x55])[:length]

        def control_out(self, value, index, data, **allow):
            self.sent.append((value, bytes(data)))
            if value & 0xFF == 0x83:
                self.regs.update({value & 0x100 | reg: v for reg, v in zip(data[::2], data[1::2])})
            if value & 0xFF == 0x83 and data[0] == 0x0F:
                self.until = self.now + 0.88

        def bulk_out(self, data):
            self.sent.append(("BULK", bytes(data)))

    def test_they_go_through(self):
        fast = motor_tables.pack(session.shape(models.OF135I).fast_table)
        for idle, reg32, how in ((0xD8, 0x95, {"after_scan": True, "loaded_again": True}), (0xC8, 0x95, {"after_scan": True, "loaded_again": True, "cut": True}),
                                 (0xD8, 0x8D, {"after_scan": True, "loaded_again": True, "standby": False}),
                                 (0xF8, 0x8D, {"after_scan": True, "standby": False}), (0xE8, 0x15, {"after_scan": True, "cut": True}),
                                 (0xE8, 0x9F, {"ejected": True, "cut": True}), (0xF8, 0x9F, {"ejected": True})):
            with self.subTest(idle=idle, reg32=reg32, how=how):
                io = self.Answers(idle, reg32)
                result = quit.Quit135i(io, io.sleep, io.clock, **how).run()
                tables = [data for value, data in io.sent if value == "BULK"]
                self.assertEqual(tables, [] if "ejected" in how else [fast] * 2)
                self.assertEqual(result["move_seconds"] is None, "ejected" in how)
                self.assertEqual(io.regs[0x31], 0x77 if how.get("standby", True) else 0xF7)


class OwnPassesLater(unittest.TestCase):
    """The 135's mechanics on a 135i (framescan.FramePasses): their calibration is the vendor's, so a second one in a
    session is its later scan's. On the made-up scanner of tests/driver/test_framescan.py."""

    class Scanner(Model135i):
        def control_in(self, value, index, length, brequest=0xA0):
            reply = super().control_in(value, index, length, brequest)
            pins = length == 2 and (value & 0x100 | index >> 8) == 0x31
            return bytes([reply[0] | 0x77, 0x55]) if pins else reply  # the low bits are inputs

        def control_out(self, value, index, data, **allow):
            super().control_out(value, index, data, **allow)
            if value == 0x83 and bytes(data[:2]) == b"\x0d\x05":  # before the first shot: reg 0x101 goes fc (ec) to dc
                self.feed_done = self.cut = False

    def test_a_second_run(self):
        passes = [{"first_line": 3338, "lines": 500, "exposure": 2}]
        for how in ("after_pass", "loaded_again"):
            with self.subTest(how):
                io, got = self.Scanner(), []
                first = framescan.FramePasses(io, lambda n, data: None, passes, io.sleep, io.clock)
                first.run()
                fresh, before = self.Scanner(), len(io.written)
                io.image_data = fresh.image_data
                io.passes.clear()
                if how == "loaded_again":
                    io.feed_done = False  # d8, as every load leaves it
                run = framescan.FramePasses(io, lambda n, data: got.append(len(data)), passes, io.sleep, io.clock, after_pass=how == "after_pass")
                run.loaded_again = how == "loaded_again"
                run.run()
                self.assertEqual(sum(got), 500 * 5256 * 6)
                self.assertEqual(run.shape, session.later(first.shape, run.after_pass))
                pairs = lambda lines: [tuple(int(v, 16) for v in pair.split("=")) for line in lines for pair in line.split()]
                table, wrote = pairs(run.shape.mode_table), io.written[before:]
                self.assertIn(table, [wrote[i:i + len(table)] for i in range(len(wrote))])


if __name__ == "__main__":
    unittest.main()
