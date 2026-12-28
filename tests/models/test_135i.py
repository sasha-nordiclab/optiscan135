"""The 135i's own sequences (cold start without a holder, the load of a holder pushed in afterwards, the quit) must
do, transfer for transfer and pause for pause, what the vendor's program did to an owner's 135i. The owner's
recordings are in recordings/ (the logs) and local/owners/ (with the image data, not in git): tests/helpers/owners.py."""

import re
import struct
import unittest
from pathlib import Path

from optiscan.plustek import models
from optiscan.plustek.chip import afe, init, motor_tables, session, shading
from optiscan.plustek.chip.sequence import START, Aborted, Bulk, Write
from optiscan.plustek.chip.tables import BASE_REGS
from optiscan.plustek.model135i import toggle
from optiscan.plustek.sequences import calibrate, load, quit, scan, start
from tests.helpers.owners import owner
from tests.helpers.trace_io import TraceIo, interrupts, load as load_trace

OWNER = owner("135i-schabert68")
RUN2 = OWNER / "run2/scanner-test-1436-20261218-191042"
OPEN1 = OWNER / "logs/usb-20261217-171429-open.log"     # power-on, no holder; holder pushed in; program closed
PLAIN1 = OWNER / "logs/usb-20261217-171531-plain.log"   # the scanner left initialised by OPEN1, the holder in
OPEN2 = RUN2 / "usb-20261218-184815-open.log"           # power-on, no holder; program closed
PLAIN2 = RUN2 / "usb-20261218-184854-plain.log"         # initialised, no holder; holder pushed in; a scan
LOW1 = OWNER / "logs/usb-20261217-180336-low.log"         # one scan at 1200
BUTTONS2 = RUN2 / "usb-20261218-190625-buttons.log"      # a scan at 1200, then one at 1800, by the buttons
INFRARED2 = RUN2 / "usb-20261218-185333-infrared.log"    # a scan with infrared lines in turn (Toggle), then the quit
WARM_WITH_HOLDER = (  # the scanner left by the program with the holder at the slot
    PLAIN1, OWNER / "logs/usb-20261217-180336-low.log", OWNER / "logs/usb-20261217-180701-buttons.log",
    RUN2 / "usb-20261218-185333-infrared.log", RUN2 / "usb-20261218-190103-low.log",
    RUN2 / "usb-20261218-190401-panorama.log", RUN2 / "usb-20261218-190625-buttons.log",
)
recorded = unittest.skipUnless(OPEN1.exists() and OPEN2.exists(), "the 135i owner's recordings are not here")
LAMP_OFF = ("OUT", 0x83, 0, bytes([0x03, 0x00]))
CLEAR_HALT = [("OUT", 0, ep, b"") for ep in (0x81, 0x02, 0x83)]


class Io135i(TraceIo):
    model = models.OF135I


def started(path: Path):
    io = Io135i(path)
    return io, start.cold_start(io, sleep=io.sleep, clock=io.clock)


def loaded(path: Path):
    io, _ = started(path)
    after_start = len(io.sent)
    io.seek(interrupts(path)[0])  # the push: with no holder at the start there is no byte before it
    io.sleep(load.PAUSE_AFTER_SIGNAL)
    result = load.load(io, sleep=io.sleep, clock=io.clock)
    return io, result, io.sent[after_start:]


def pauses_are_the_vendors(case, io, count, delta=0.006):
    ours = [(gap, pause) for gap, pause in io.pauses if pause]
    case.assertEqual(len(ours), count)
    for gap, pause in ours:
        case.assertAlmostEqual(pause, gap, delta=delta)
    for gap, pause in io.pauses:
        if not pause:
            case.assertLess(gap, 0.008)


class Profile(unittest.TestCase):
    def test_the_135_is_sent_what_it_always_was(self):
        profile = models.OF135.profile
        self.assertEqual(profile.base_regs, BASE_REGS)
        self.assertEqual(profile.reg13, 0x0F)
        self.assertEqual(profile.start_table, motor_tables.STARTUP_MOVE)

    def test_the_135i_differs_in_four_registers_and_the_table(self):
        profile = models.OF135I.profile
        differ = {reg: value for (reg, value), pair in zip(profile.base_regs, BASE_REGS) if (reg, value) != pair}
        self.assertEqual(differ, {0x35: 0xFB, 0x37: 0x15, 0x3B: 0x00, 0x3C: 0x00})
        self.assertEqual([reg for reg, _ in profile.base_regs], [reg for reg, _ in BASE_REGS])
        self.assertEqual(profile.reg13, 0x0D)
        self.assertEqual((profile.start_table[0], profile.start_table[-1], len(profile.start_table)), (58823, 800, 256))


class Cold:
    """A 135i that answers the reads before the first write and takes nothing."""
    model = models.OF135I

    def __init__(self, reg37=0x15, reg101=0x40, gpio=0x00):
        self.regs, self.gpio, self.sent = {0x37: reg37, 0x101: reg101, 0x31: 0xF7}, gpio, []

    def read_gpio(self, brequest=0xA0):
        return self.gpio

    def control_in(self, value, index, length, brequest=0xA0):
        return bytes([self.regs[(value & 0x100) | index >> 8], 0x55])

    def control_out(self, value, index, data, **_):
        self.sent.append((value, index, bytes(data)))


class Refusals(unittest.TestCase):
    def refused(self, io, words):
        with self.assertRaises(Aborted) as raised:
            start.cold_start(io, sleep=lambda s: None)
        self.assertIn("before any write", str(raised.exception))
        self.assertIn(words, str(raised.exception))
        self.assertEqual(io.sent, [])

    def test_holder_at_the_slot_at_power_on(self):
        self.refused(Cold(reg101=0x48), "`out` brings it")  # start.BringOut135i

    def test_states_on_no_recording(self):
        self.refused(Cold(reg101=0xD8), "on no recording")   # a holder loaded: a session is open
        self.refused(Cold(reg101=0xB0), "on no recording")   # f0 and e0 are: a holder taken out after it came out
        self.refused(Cold(reg37=0x21, reg101=0x40), "on no recording")  # the 135's value of reg 0x37
        self.refused(Cold(gpio=0x02), "on no recording")

    def test_kinds_of_start(self):
        self.assertEqual(start.start_kind_135i(0x00, 0x15, 0x40), "cold")
        self.assertEqual(start.start_kind_135i(0x00, 0x95, 0xD0), "warm")
        for reg37, reg101 in ((0x34, 0xF0), (0x74, 0xE0), (0x75, 0xF0)):  # a third unit and the second
            self.assertEqual(start.start_kind_135i(0x00, reg37, reg101), "warm")
        for reg37 in (0x15, 0x35, 0xB5):
            self.assertEqual(start.start_kind_135i(0x00, reg37, 0xF8), "warm, holder")

    def test_motor_running(self):
        self.refused(Cold(reg101=0x41), "motor is running")

    def test_load_only_as_recorded(self):
        for kwargs in ({"lamp_on": True}, {"after_eject": True}):  # the second is Reload135i, which wants f8 or e8 first
            io = Cold()
            with self.assertRaises(Aborted):
                load.load(io, **kwargs)
            self.assertEqual(io.sent, [])

    def test_state_checks(self):
        self.assertIsNone(load.after_start_problem_135i(load.AFTER_START_135I))
        self.assertIn("0x032 = 03", load.after_start_problem_135i((0x22, 0x78, 0, 0, 0xFF, 0x03, 0xF0, 0xD0)))
        self.assertIn("motor", load.after_start_problem_135i((*load.AFTER_START_135I[:-1], 0xD9)))


@recorded
class ColdStartMatchesRecordings(unittest.TestCase):
    def test_transfers_and_pauses(self):
        for path in (OPEN1, OPEN2):
            with self.subTest(path.name):
                io, result = started(path)
                self.assertIs(result["holder"], False)
                self.assertEqual([v for _, v in result["status"]], [0x40, 0xD0, 0xD8, 0xD0])
                self.assertNotIn(("OUT", *START), io.sent)
                self.assertFalse(any(kind == "BULKOUT" for kind, *_ in io.sent))
                self.assertGreater(io.items[io.pos][0] - io.clock(), 5)  # the program waits for a holder
                pauses_are_the_vendors(self, io, 3)

    def test_first_writes_are_the_profile(self):
        io, _ = started(OPEN1)
        sent = b"".join(data for kind, value, _, data in io.sent[:4] if value == 0x83)
        self.assertEqual(sent, bytes(b for pair in models.OF135I.profile.base_regs for b in pair))


@recorded
class WarmStartMatchesRecordings(unittest.TestCase):
    """The start of a scanner the program had closed on."""

    def test_with_the_holder_at_the_slot(self):
        table = motor_tables.pack(models.OF135I.profile.start_table)
        for path in WARM_WITH_HOLDER:
            with self.subTest(path.name):
                io, result = started(path)
                self.assertEqual((result["kind"], result["holder"]), ("warm, holder", True))
                self.assertEqual([v for _, v in result["status"]], [0xF8, 0xD8, 0xD9, 0xF9, 0xF8])
                self.assertAlmostEqual(result["move_seconds"], 1.6, delta=0.03)
                self.assertEqual(io.sent.count(("OUT", *START)), 1)
                self.assertEqual([item[1] for item in io.sent if item[0] == "BULKOUT"], [table, table])
                reg37 = io.items[1][4][0]
                self.assertIn(("OUT", 0x83, 0, bytes([0x37, reg37])),
                              [("OUT", 0x83, 0, item[3][i:i + 2]) for item in io.sent[:4] for i in range(0, len(item[3]), 2)])
                pauses_are_the_vendors(self, io, 4, delta=0.008)

    def test_with_no_holder(self):
        io, result = started(PLAIN2)
        self.assertEqual((result["kind"], result["holder"]), ("warm", False))
        self.assertEqual([v for _, v in result["status"]], [0xD0, 0xD8, 0xD0])
        self.assertNotIn(("OUT", *START), io.sent)
        pauses_are_the_vendors(self, io, 3, delta=0.012)


@recorded
class LoadMatchesRecordings(unittest.TestCase):
    def test_moves(self):
        table = motor_tables.pack(models.OF135I.profile.start_table)
        for path, back in ((OPEN1, 1.146), (PLAIN2, 1.03)):
            with self.subTest(path.name):
                if path is PLAIN2:  # its start is the vendor's on an initialised scanner: only the load is replayed
                    io = Io135i(path)
                    io.seek(interrupts(path)[0])
                    io.sleep(load.PAUSE_AFTER_SIGNAL)
                    result = load.load(io, sleep=io.sleep, clock=io.clock)
                    sent = io.sent
                else:
                    io, result, sent = loaded(path)
                self.assertEqual([v for _, v in result["status"]], [0xD8, 0xD9, 0xD1, 0xF1, 0xF0, 0xD1, 0xD9, 0xD8])
                self.assertAlmostEqual(result["forward_seconds"], 1.605, delta=0.02)
                self.assertAlmostEqual(result["back_seconds"], back, delta=0.02)
                self.assertLess(result["sensor_back_seconds"], load.SENSOR_BACK_LIMIT_SECONDS)
                self.assertEqual(sent.count(("OUT", *START)), 2)
                self.assertEqual([item[1] for item in sent if item[0] == "BULKOUT"], [table] * 4)
                # what follows is the program's idle poll of regs 0x31, 0x100, 0x101
                self.assertGreater(io.items[io.pos][0] - io.clock(), 0.5)

    def test_after_a_warm_start(self):
        table = motor_tables.pack(models.OF135I.profile.start_table)
        for path in (PLAIN1, LOW1, RUN2 / "usb-20261218-190103-low.log"):
            with self.subTest(path.name):
                io, _ = started(path)
                after_start = len(io.sent)
                io.seek(interrupts(path)[0])
                io.sleep(load.PAUSE_AFTER_SIGNAL)
                result = load.load(io, sleep=io.sleep, clock=io.clock, warm=True)
                sent = io.sent[after_start:]
                self.assertEqual([v for _, v in result["status"]][-8:], [0xF8, 0xD9, 0xD1, 0xF1, 0xF0, 0xD1, 0xD9, 0xD8])
                self.assertAlmostEqual(result["forward_seconds"], 1.605, delta=0.02)
                self.assertEqual(sent.count(("OUT", *START)), 2)
                self.assertEqual([item[1] for item in sent if item[0] == "BULKOUT"], [table] * 4)
                self.assertEqual([len(item[3]) for item in sent if item[:3] == ("OUT", 0x83, 0) and len(item[3]) > 2], [38, 38])
                self.assertGreater(io.items[io.pos][0] - io.clock(), 0.5)  # the program idle

    def test_pauses(self):
        io = Io135i(OPEN1)
        io.seek(interrupts(OPEN1)[0])
        io.sleep(load.PAUSE_AFTER_SIGNAL)
        load.load(io, sleep=io.sleep, clock=io.clock)
        pauses_are_the_vendors(self, io, 3, delta=0.012)  # after the signal (the vendor: 509 ms) and after each move


@recorded
class QuitMatchesRecordings(unittest.TestCase):
    def at_close(self, path):
        io = Io135i(path)
        last = max(i for i, item in enumerate(io.items) if item[1:] == LAMP_OFF)
        io.seek(io.items[last - 1][0])
        return io

    def test_with_the_holder_loaded(self):
        io = self.at_close(OPEN1)
        result = quit.Quit135i(io, io.sleep, io.clock).run()
        self.assertEqual([v for _, v in result["status"]], [0xD8, 0xD9, 0xF9, 0xF8])
        self.assertAlmostEqual(result["move_seconds"], 0.877, delta=0.02)
        self.assertEqual(io.sent.count(("OUT", *START)), 1)
        self.assertEqual([item[1:] for item in io.items[io.pos:]], CLEAR_HALT)

    def test_with_no_holder(self):
        io = self.at_close(OPEN2)
        result = quit.Quit135i(io, io.sleep, io.clock, holder=False).run()
        self.assertIsNone(result["move_seconds"])
        self.assertEqual([v for _, v in result["status"]], [0xD0, 0xD8, 0xD0])
        self.assertNotIn(("OUT", *START), io.sent)
        self.assertEqual([item[1:] for item in io.items[io.pos:]], CLEAR_HALT)


_CTL = re.compile(r"t=\S+ CTL OUT rt=40 rq=a0 val=(\w+) idx=(\w+) len=\d+ ret=0 data=(\w*)")
_BULK = re.compile(r"t=\S+ BULK (IN|OUT) pipe=([12]) len=(\d+) ret=0")


def trace(path: Path) -> list[tuple]:
    """OUT transfers of a recording in order, the bulk payloads by their length (the owner's image data and tables
    are not kept with the logs) and the image reads added up. The flash requests are left out."""
    out: list[tuple] = []
    for line in path.read_text().splitlines():
        m = _CTL.match(line)
        if m:
            if int(m.group(1), 16) & 0xFF != 0x8B:
                out.append(("OUT", int(m.group(1), 16), int(m.group(2), 16), bytes.fromhex(m.group(3))))
            continue
        m = _BULK.match(line)
        if not m:
            continue
        kind, length = "BULK" + m.group(1), int(m.group(3))
        if kind == "BULKIN" and out[-1][0] == "BULKIN":
            out[-1] = (kind, out[-1][1] + length)
        else:
            out.append((kind, length))
    return out


def flatten(ops) -> list[tuple]:
    out: list[tuple] = []
    for op in ops:
        if isinstance(op, Write):
            out.append(("OUT", op.value, op.index, op.data))
        elif isinstance(op, Bulk):
            out.append(("BULKOUT", len(op.data)))
        elif isinstance(op, session.BulkIn) and out[-1][0] == "BULKIN":
            out[-1] = ("BULKIN", out[-1][1] + op.length)
        elif isinstance(op, session.BulkIn):
            out.append(("BULKIN", op.length))
    return out


def measured(theirs: list[tuple], dpi: int = 3600) -> session.Calibration:
    """The front-end codes the vendor's driver worked out in a recording, by their place among its front-end
    writes; tables of the 135i's length in place of the ones it uploaded."""
    codes = []
    for item in theirs:
        if item[0] == "OUT" and item[1] == 0x83 and len(item[3]) == 6 and item[3][0] == init.REG_AFE_ADDR:
            codes.append(item[3][3] << 8 | item[3][5])
    codes = codes[len(init.AFE_REGS):]  # after the reset of the front end
    table = shading.pack([(1, shading.UNITY_GAIN)] * (session.shape(models.OF135I, dpi).line_pixels * 3))[0]
    return session.Calibration(tuple(codes[9:12]), tuple(codes[15:18]), tuple(codes[24:27]), tuple(codes[27:30]),
                               tuple(codes[30:33]), table, table)


class EjectIo(Io135i):
    """The recording, with the register line of the move let through: the recorded one carries `EXPB` of a scan
    made earlier in that session."""

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        item = self.items[self.pos]
        if value == 0x83 and len(data) == 38 and item[1:4] == ("OUT", value, index) and len(item[4]) == 38:
            self.differ = {data[i]: (data[i + 1], item[4][i + 1]) for i in range(0, 38, 2) if data[i:i + 2] != item[4][i:i + 2]}
            self.same_registers = bytes(data[0::2]) == item[4][0::2]
            self._next("OUT", value, index)
            self.sent.append(("OUT", value, index, bytes(data)))
        else:
            super().control_out(value, index, data, allow_motor_start, allow_scan_start)


@recorded
class EjectMatchesTheRecording(unittest.TestCase):
    def test_the_button(self):
        path = OWNER / "logs/usb-20261217-180701-buttons.log"
        io = EjectIo(path)
        io.seek(interrupts(path)[5])  # the sixth byte of the recording: the Eject button, a holder loaded
        io.sleep(load.PAUSE_AFTER_SIGNAL)
        result = quit.Quit135i(io, io.sleep, io.clock, standby=False).run()
        self.assertEqual([v for _, v in result["status"]], [0xDC, 0xDD, 0xFD, 0xFC])
        self.assertAlmostEqual(result["move_seconds"], 0.88, delta=0.02)
        self.assertTrue(io.same_registers)
        self.assertEqual(io.differ, {0x91: (0x00, 0x2A), 0x92: (0x00, 0xF8)})
        self.assertNotIn(("OUT", 0x83, 0, bytes([0x03, 0x00])), io.sent)
        self.assertFalse(any(item[:3] == ("OUT", 0x83, 0) and item[3][0] == 0x31 for item in io.sent))
        self.assertGreater(io.items[io.pos][0] - io.clock(), 5)  # the program waits for the next holder
        pauses_are_the_vendors(self, io, 2, delta=0.012)

    def test_never_without_a_holder(self):
        with self.assertRaises(ValueError):
            quit.Quit135i(Cold(), standby=False, holder=False)


class CodesIo(Io135i):
    """The recording, with the front-end codes let through: they follow from the image data, which the owner's
    logs do not have."""

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        item = self.items[self.pos]
        if (value == 0x83 and len(data) == 6 and data[0] == init.REG_AFE_ADDR and item[1:4] == ("OUT", value, index)
                and len(item[4]) == 6 and item[4][:2] == bytes(data[:2])):
            self._next("OUT", value, index)
            self.sent.append(("OUT", value, index, bytes(data)))
        else:
            super().control_out(value, index, data, allow_motor_start, allow_scan_start)


BLACK, BLACK_FF, WHITE = (300, 310, 320), (9000, 9100, 9200), (40000, 41000, 42000)
DARK_LINES, WHITE_LINES = (500, 600, 610), (50000, 51000, 52000)


def requests(items) -> list:
    """Where the scans of a recording are requested: the end of access that the lamp follows."""
    return [i for i, item in enumerate(items) if item[1:] == ("OUT", 0x8C, 0x10, b"\x0d")
            and ("OUT", 0x83, 0, b"\x03\x30") in [later[1:] for later in items[i:i + 5]]]


def scanned(path: Path, dpi: int = 3600, nth: int = -1):
    """The whole scan of a recording from the first read of its request, with image data of our own."""
    pixels = session.shape(models.OF135I, dpi).line_pixels

    def line(pixels, black, white):
        return b"".join(struct.pack("<HHH", *(black if i < 31 else white)) for i in range(pixels))

    def block(level):
        return struct.pack("<HHH", *level) * (pixels * session.SHADING_LINES)

    io = CodesIo(path)
    request = requests(io.items)[nth]
    io.seek(io.items[request - 6][0])
    lit = (30000,) * 3
    io.image_data = [line(512, BLACK, lit), line(512, BLACK_FF, lit), line(5184, (0, 0, 0), WHITE),
                     line(512, BLACK, lit), line(512, BLACK_FF, lit), block(DARK_LINES), block(WHITE_LINES)]
    got = [0]

    def sink(data):
        got[0] += len(data)

    lamp_on = io.items[request - 6][4][0] == 0xDC  # the lamp left on by what the program did before
    result = scan.Scan(io, sink, sleep=io.sleep, clock=io.clock, dpi=dpi, lamp_on=lamp_on).run()
    return io, result, got[0]


class ScanMatchesRecordings(unittest.TestCase):
    """calibrate.FrontEnd and scan.Scan for a 135i: every transfer of the vendor's scan, reads included, from the
    request to the holder back at home, and then the quit."""

    def test_only_the_vendors_scan(self):
        io = Cold()
        # with the vendor's levels only its own scan; a pass of our own (tests/driver/test_framescan.py) takes ours
        for options in ({"step_select": scan.EIGHTH}, {"dpi": 300}, {"dpi": 900}, {"exposure": 2}, {"dpi": 7200, "step_select": scan.EIGHTH}):
            with self.assertRaises(ValueError):
                scan.Scan(io, None, **options)
        # above 3600 a pass of our own is made on the vendor's line of both rows
        ours = scan.Scan(io, None, levels=scan.flat(models.OF135I), dpi=7200, step_select=scan.EIGHTH)
        self.assertEqual((ours.own, ours.shape.line_pixels, ours.shape.line_periods), (True, 10512, 2))
        self.assertTrue(scan.Scan(io, None, levels=scan.flat(models.OF135I), step_select=scan.EIGHTH, exposure=2).own)
        self.assertFalse(scan.Scan(io, None).own)
        with self.assertRaises(ValueError):
            calibrate.FrontEnd(io, sensor_speed=1)
        self.assertEqual(scan.Scan(io, None).pixel_gain, (0x14000, 0x14800, 0x15600))
        self.assertEqual(scan.Scan(io, None).line_gain, (0xD600,) * 3)

    def test_our_arithmetic_gives_the_vendors_pass_at_7200(self):
        # a line of two line periods: the half-step table and the registers of the vendor's whole scan, to the byte
        shape, plain = session.shape(models.OF135I, 7200), session.shape(models.OF135I)
        table = scan.scan_table(scan.HALF, 1, 7200, shape)
        self.assertEqual(table, shape.scan_table)
        self.assertEqual(scan.pass_registers(table, 1, 7200, shape.lines, shape.line_bytes, shape.pass_, shape.channel_ticks), shape.pass_)
        self.assertEqual(scan.scan_table(scan.EIGHTH, 1, 7200, shape)[-1], 7000)  # a quarter of it in eighth steps
        self.assertEqual((plain.line_periods, scan.scan_table(scan.HALF, 1, 3600, plain)), (1, plain.scan_table))

    @recorded
    def test_whole_scans(self):
        for path in (PLAIN1, PLAIN2):
            with self.subTest(path.name):
                io, result, got = scanned(path)
                self.assertEqual(got, 36219 * 5256 * 6)
                self.assertEqual(result["gains"], afe.gain_codes(WHITE, calibrate.LINEGAIN_135I))
                self.assertEqual(len(result["dark"]), 5256 * 3)
                self.assertAlmostEqual(result["return_seconds"], 15.3, delta=0.5)  # from the last data
                self.assertEqual(result["status"][-1][1], 0xF8)
                self.assertEqual(io.sent.count(("OUT", *START)), 8)  # five shots, dark and white lines, the pass
                tables = [item[1] for item in io.sent if item[0] == "BULKOUT" and len(item[1]) == 512]
                m = session.shape(models.OF135I)
                self.assertEqual(tables[-5:], [motor_tables.pack(m.fast_table)] * 2 + [motor_tables.pack(m.scan_table)] * 3)
                final = shading.unpack(b"".join(item[1] for item in io.sent if item[0] == "BULKOUT" and len(item[1]) != 512)[-64000:])
                self.assertEqual(final[300:303], [(d, t * 0x4000 // w) for d, w, t in zip(DARK_LINES, WHITE_LINES, shading.PIXELGAIN_135I)])
                # what is left is the program idle: regs 0x31, 0x100, 0x101 read until the quit
                rest = io.items[io.pos:]
                idle = next(i for i, item in enumerate(rest) if item[1] != "IN")
                self.assertEqual(rest[idle][1:], LAMP_OFF)
                self.assertEqual({item[2:4] for item in rest[:idle]}, {(0x8E, 0x3122), (0x18E, 0x0022), (0x18E, 0x0122)})
                # our pauses are the vendor's, but where its program was busy with its own work
                for gap, pause in io.pauses:
                    if pause:
                        self.assertAlmostEqual(pause, gap, delta=0.015 if pause < 0.5 else 0.9)  # polls come 11 to 23 ms apart

    @recorded
    def test_whole_scans_at_1200(self):
        m = session.shape(models.OF135I, 1200)
        self.assertEqual((m.line_pixels, m.lines, m.read_lines), (1752, 12073, 49))
        self.assertEqual(scan.step_count(m.scan_table), 0x23)                       # regs 0xa5 and 0xab of the pass
        self.assertEqual(scan.buffer_select(m.scan_table, 14000, m.line_bytes), 0x14)  # reg 0x2b
        for path, nth in ((LOW1, 0), (BUTTONS2, 0)):
            with self.subTest(path.name):
                io, result, got = scanned(path, 1200, nth)
                self.assertEqual(got, 12073 * 1752 * 6)
                self.assertEqual(len(result["dark"]), 1752 * 3)
                self.assertAlmostEqual(result["pass_seconds"], 45.0, delta=0.5)
                self.assertEqual(result["status"][-1][1], 0xF8)
                tables = [item[1] for item in io.sent if item[0] == "BULKOUT" and len(item[1]) == 512]
                self.assertEqual(tables[-3:], [motor_tables.pack(m.scan_table)] * 3)
                for gap, pause in io.pauses:
                    if pause:
                        self.assertAlmostEqual(pause, gap, delta=0.015 if pause < 0.5 else 0.9)  # polls come 11 to 23 ms apart

    @recorded
    def test_the_scan_with_infrared(self):
        """optiscan/plustek/model135i/toggle.py against the one recording of the vendor's program that has it: every transfer from
        the request to the holder home, then the quit as after a plain scan."""
        m = session.shape(models.OF135I, toggle=True)
        self.assertEqual((m.lines, m.line_pixels), (2 * 36219 - 40, 5256))
        self.assertEqual(scan.step_count(m.scan_table), 0x03)                          # regs 0xa5 and 0xab of the pass
        self.assertEqual(scan.buffer_select(m.scan_table, 14000, m.line_bytes), 0x1B)  # reg 0x2b
        with self.assertRaises(ValueError):
            session.shape(models.OF135I, 1200, toggle=True)
        with self.assertRaises(ValueError):
            session.shape(models.OF135, toggle=True)

        def line(pixels, black, white):
            return b"".join(struct.pack("<HHH", *(black if i < 31 else white)) for i in range(pixels))

        def lines(infrared, colour):  # 256 lines in turn, the infrared one first
            return (struct.pack("<HHH", *infrared) * 5256 + struct.pack("<HHH", *colour) * 5256) * 128

        io = CodesIo(INFRARED2)
        request = requests(io.items)[-1]
        io.seek(io.items[request - 6][0])
        dim, lit, dark_ir, white_ir = (20000,) * 3, (30000,) * 3, (400, 410, 420), (30000, 31000, 32000)
        io.image_data = [line(512, BLACK, dim) + line(512, BLACK, lit), line(512, BLACK_FF, dim) + line(512, BLACK_FF, lit),
                         line(5184, (0, 0, 0), dim) + line(5184, (0, 0, 0), WHITE),
                         line(512, BLACK, dim) + line(512, BLACK, lit), line(512, BLACK_FF, dim) + line(512, BLACK_FF, lit),
                         lines(dark_ir, DARK_LINES), lines(white_ir, WHITE_LINES)]
        got = [0]

        def sink(data):
            got[0] += len(data)

        result = toggle.ToggleScan(io, sink, sleep=io.sleep, clock=io.clock, lamp_on=io.items[request - 6][4][0] == 0xDC).run()
        self.assertEqual(got[0], (2 * 36219 - 40) * 5256 * 6)
        self.assertAlmostEqual(result["pass_seconds"], 270.3, delta=0.5)
        self.assertAlmostEqual(result["return_seconds"], 15.4, delta=0.5)
        self.assertEqual(result["status"][-1][1], 0xF8)
        self.assertEqual(result["gains"], afe.gain_codes(WHITE, calibrate.LINEGAIN_135I))  # the brighter line of the shot
        tables = [item[1] for item in io.sent if item[0] == "BULKOUT" and len(item[1]) == 64000]
        self.assertEqual(len(tables), 4)  # a dark and a final table for each light
        infrared, colour = shading.unpack(tables[2]), shading.unpack(tables[3])
        self.assertEqual(infrared[300:303], [(d, shading.gain(w, 0xF000)) for d, w in zip(dark_ir, white_ir)])
        self.assertEqual(colour[300:303], [(d, shading.gain(w, 0x16000)) for d, w in zip(DARK_LINES, WHITE_LINES)])
        for gap, pause in io.pauses:
            if pause:
                self.assertAlmostEqual(pause, gap, delta=0.015 if pause < 0.5 else 0.9)  # polls come 11 to 23 ms apart
        # the quit that follows is the one after a plain scan
        io = Io135i(INFRARED2)
        last = max(i for i, item in enumerate(io.items) if item[1:] == LAMP_OFF)
        io.seek(io.items[last - 1][0])
        result = quit.Quit135i(io, io.sleep, io.clock, after_scan=True).run()
        self.assertEqual([v for _, v in result["status"]], [0xF8, 0xD9, 0xF9, 0xF8])

    @recorded
    def test_the_session_table_at_1200(self):
        for path, nth in ((LOW1, 0), (BUTTONS2, 0)):
            with self.subTest(path.name):
                theirs = trace(path)
                at = requests([(0, *item) for item in theirs])
                theirs = theirs[at[nth]:at[nth + 1] if nth + 1 < len(at) else None]
                ours = flatten(session.after_load(measured(theirs, 1200), models.OF135I, 1200))
                for i, (a, b) in enumerate(zip(ours, theirs)):
                    if a != b:
                        self.fail(f"transfer {i} differs:\n ours   {str(a)[:300]}\n theirs {str(b)[:300]}")
                self.assertGreater(len(theirs), 400)

    @recorded
    def test_quit_after_the_scan(self):
        for path in (PLAIN1, PLAIN2):
            with self.subTest(path.name):
                io = Io135i(path)
                last = max(i for i, item in enumerate(io.items) if item[1:] == LAMP_OFF)
                io.seek(io.items[last - 1][0])
                result = quit.Quit135i(io, io.sleep, io.clock, after_scan=True).run()
                self.assertEqual([v for _, v in result["status"]], [0xF8, 0xD9, 0xF9, 0xF8])
                self.assertAlmostEqual(result["move_seconds"], 0.88, delta=0.02)
                self.assertEqual([item[1:] for item in io.items[io.pos:]], CLEAR_HALT)
                pauses_are_the_vendors(self, io, 2, delta=0.012)


OWNER2 = owner("135i-alfonscarpio")
STOPPED = sorted(OWNER2.glob("logs/usb-*-cancel.log")) + sorted(OWNER2.glob("run2/*/usb-*-cancel.log"))


class Answers:
    """Answers as a recording of QuickScan on Windows read, by the time that has passed: that program asks and writes
    in another order than the Mac's, so the transfers cannot be held against each other one by one."""
    model = models.OF135I

    def __init__(self, items):
        self.reads, self.sent, self.now = [item for item in items if item[1] == "IN"], [], items[0][0]

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def control_in(self, value, index, length, brequest=0xA0):
        self.now += 0.0004
        same = [item for item in self.reads if item[2:4] == (value, index)]
        return ([item for item in same if item[0] <= self.now] or same[:1])[-1][4]

    def control_out(self, value, index, data, **allow):
        self.now += 0.0004
        self.sent.append(("OUT", value, index, bytes(data)))

    def bulk_out(self, data):
        self.sent.append(("BULKOUT", len(data)))


def written(sent) -> list:
    """Single (register, value) pairs, and the other requests as they are."""
    out = []
    for item in sent:
        if item[0] == "OUT" and item[1] & 0xFF == 0x83:
            out += [(item[1] & 0x100 | reg, value) for reg, value in zip(item[3][0::2], item[3][1::2])]
        else:
            out.append(item)
    return out


@unittest.skipUnless(STOPPED, "the second 135i owner's recordings are not here")
class AStopInAPass(unittest.TestCase):
    def halves(self, path):
        """From the end of the read to the close of the program, and from there (empty when it was not closed)."""
        items = load_trace(path)
        end = max(i for i, item in enumerate(items) if item[1:] == ("OUT", 0x8D, 0, b"\0"))
        close = next((i for i in range(end + 60, len(items)) if items[i][1:] == LAMP_OFF), len(items))
        return items[end:close], items[close:]

    def test_the_holder_comes_home_and_the_registers_end_as_recorded(self):
        for path in STOPPED:
            with self.subTest(path.name):
                theirs, _ = self.halves(path)
                io = Answers(theirs)
                run = scan.Scan(io, None, io.sleep, io.clock)
                run._cancelled_home()
                self.assertTrue(run.home)
                self.assertEqual([v for _, v in run.status], [0xA5, 0x81, 0xE8])
                ours = dict(pair for pair in written(io.sent) if len(pair) == 2)
                wrote = written(item[1:] for item in theirs if item[1] == "OUT" and item[0] < theirs[0][0] + 0.1)
                self.assertEqual(ours, {reg: value for reg, value in (pair for pair in wrote if len(pair) == 2)
                                        if reg not in (0x32, 0x19)})   # read and written back, and the infrared light off

    def test_the_quit_after_it_is_the_recorded_one(self):
        closed = [second for _, second in map(self.halves, STOPPED) if second]
        self.assertEqual(len(closed), 2)
        for theirs in closed:
            io = Answers(theirs)
            result = quit.Quit135i(io, io.sleep, io.clock, after_scan=True, cut=True).run()
            self.assertEqual([v for _, v in result["status"]], [0xE8, 0xC9, 0xE9, 0xE8])
            ours = written(io.sent)
            self.assertEqual(ours[-2:], [(0x09, 0x00), (0x31, 0x77)])
            self.assertEqual(ours[:-1], written(item[1:] for item in theirs if item[1] in ("OUT", "BULKOUT"))[:len(ours) - 1])

    def test_a_whole_scan_does_not_end_like_that(self):
        with self.assertRaises(ValueError):
            quit.Quit135i(None, cut=True)


class Session(unittest.TestCase):
    def test_the_135s_tables_are_untouched(self):
        m = session.shape(models.OF135)
        self.assertEqual((m.mode_table, m.clock_block, m.pass_), (session.SCAN_MODE_TABLE, session.CLOCK_BLOCK, session.PASS))
        self.assertEqual(session.buffer_layout(8), session.CLOCK_BLOCK)
        self.assertEqual((m.fast_table, m.scan_table), (motor_tables.FAST_AT_SCAN, motor_tables.SCAN))

    def test_maxwd_follows_the_buffers(self):
        # CAsic::SetMAXWD: four line buffers less one, and half the pixels of the window
        m = session.shape(models.OF135I)
        seg = (16384 - 168) // 6
        for lines, pixels in ((m.cal_short, 512), (m.cal_line, 5184), (m.cal_dark, 5256), (m.pass_, 5256)):
            regs = dict(pair.split("=") for line in lines for pair in line.split())
            self.assertEqual(int(regs["029"] + regs["02a"], 16), 4 * seg - 1 + pixels // 2)
            self.assertEqual(int(regs["086"] + regs["087"], 16) - int(regs["083"] + regs["084"], 16), pixels)

    def test_tables(self):
        m = session.shape(models.OF135I)
        self.assertEqual((m.fast_table[0], m.fast_table[-1]), (55285, 751))
        self.assertEqual((m.scan_table[0], m.scan_table[-1]), (54484, 7000))

    @recorded
    def test_whole_sessions_at_3600(self):
        for path in (PLAIN1, PLAIN2):
            with self.subTest(path.name):
                theirs = trace(path)
                first = max(i for i, item in enumerate(theirs) if item == ("OUT", 0x8C, 0x10, b"\x0d"))
                theirs = theirs[first:]
                ours = flatten(session.after_load(measured(theirs), models.OF135I))
                for i, (a, b) in enumerate(zip(ours, theirs)):
                    if a != b:
                        self.fail(f"transfer {i} differs:\n ours   {str(a)[:300]}\n theirs {str(b)[:300]}")
                self.assertEqual(len(ours), len(theirs))
                pass_start = max(i for i, item in enumerate(ours) if item == ("OUT", *START)) - 1  # the last is the quit's
                at_pass = max(i for i, item in enumerate(ours[:pass_start]) if item == ("OUT", *START))
                self.assertEqual(sum(item[1] for item in ours[at_pass:] if item[0] == "BULKIN"), 36219 * 5256 * 6)


LOCK3 = (owner("135i-alfonscarpio") / "run2/scanner-test-1436-20261219-083234"
         / "usb-20261219-082822-lock.log")  # VueScan: a frame at 1200, then again with three times the exposure


@unittest.skipUnless(LOCK3.with_name(LOCK3.name + ".bulk").exists(), "the second 135i owner's bulk data of 2026-12-19 is not here")
class ALongerExposureOnRecord(unittest.TestCase):
    """The only pass of a 135i on record with a line period other than the vendor's: what VueScan sent for it is
    what scan.pass_registers and scan.scan_table make for exposure 3."""

    def passes(self):
        """Registers and the last uploaded table as they stood at each start of a pass of 1695 lines."""
        text, bulk = LOCK3.read_text(), LOCK3.with_name(LOCK3.name + ".bulk").read_bytes()
        regs, tables, out = {}, [], []
        for line in text.splitlines():
            if m := re.search(r"BULK OUT pipe=2 len=512 ret=0 off=(\d+)", line):
                tables.append(struct.unpack("<256H", bulk[int(m[1]):int(m[1]) + 512]))
            elif m := re.search(r"CTL OUT rt=40 rq=04 val=0083 idx=0000 len=\d+ ret=0 data=(\w+)", line):
                data = bytes.fromhex(m[1])
                for reg, value in zip(data[::2], data[1::2]):
                    regs[reg] = value
                    if reg == 0x0F and value and regs.get(0x01, 0) & 0x01 and (regs.get(0x26), regs.get(0x27)) == (0x06, 0x9F):
                        out.append((dict(regs), tables[-1]))
        return out

    def test_three_times_the_line_period(self):
        shape = session.SHAPES_BY_DPI[(models.OF135I.product_id, 1200)]
        (usual, usual_table), (longer, longer_table) = self.passes()[-2:]
        for exposure, regs, table in ((1, usual, usual_table), (3, longer, longer_table)):
            with self.subTest(exposure=exposure):
                ours = scan.scan_table(scan.HALF, exposure, 1200, shape)
                lperiod = scan.exposure_ticks(exposure)
                self.assertEqual(table, tuple(ours))
                self.assertEqual(bytes(regs[r] for r in (0x7D, 0x7E, 0x7F)), lperiod.to_bytes(3, "big"))
                self.assertEqual("090=%02x 091=%02x 092=%02x" % (regs[0x90], regs[0x91], regs[0x92]),
                                 scan.channel_period(shape.channel_ticks, lperiod))
                self.assertEqual((regs[0xA5], regs[0xAB]), (scan.step_count(ours),) * 2)
                self.assertEqual(regs[0x2B], scan.buffer_select(ours, lperiod, 1138 * 6))  # VueScan's window of 1138
        differ = {r for r in usual.keys() | longer.keys() if usual.get(r) != longer.get(r)}
        self.assertEqual(differ, {0x2B, 0x51, 0x5E, 0x7E, 0x7F, 0x91, 0x92, 0xA5, 0xAB})  # 0x51, 0x5e: the AFE's port


if __name__ == "__main__":
    unittest.main()
