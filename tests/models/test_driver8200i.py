"""The driver of the OpticFilm 8200i Ai (optiscan/plustek/model8200i/driver8200i.py) on a made-up scanner that keeps the registers, moves a
carriage in its own time and makes lines of light; and against an owner's recording, whose lines it is given (skipped where
the recordings are not). No real scanner is needed; what ran on one: docs/plan.md, 5.3."""

import array
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import usb.core

from optiscan.core import runlog
from optiscan.plustek import driver, models
from optiscan.plustek.chip import afe, shading, usbio
from optiscan.plustek.model135i.of135i import Refused, Stopped
from optiscan.plustek.model8200i import driver8200i as d, of8200i as m
from tests.helpers.locked import locked
from tests.helpers.owners import owner
from tests.models.test_of8200i import LINE, LOGS, joined, ours, recorded, scans

ALL = {models.TRIAL_VARIABLE: ",".join(d.STEP.values())}
REFERENCE, FRAME = 2300, 60


class FakeScanner:
    """Registers, a carriage (steps from home), a lamp, offsets and gains. Time passes when it is asked or waited for."""

    model = models.OF8200I

    def __init__(self, started=False):
        self.now, self.step, self.sent = 0.0, None, []
        self.regs = {r: 0 for r in range(0x200)}
        self.afe = {i: 0 for i in range(8)}
        self.at, self.run, self.bytes_due, self.signals, self.buffered = 0.0, None, 0, [], False
        self.no_signal = self.early = self.stuck = self.dead_lamp = self.no_home = False
        self.cut_after, self.gone_after = None, None    # bytes of the pass after which the data stops, the scanner goes
        self.furthest, self.passed, self.lamp = 0.0, 0, False
        self.sensor = 20    # steps from home at which the home sensor goes out
        self.scanning = False    # reg 0x100 bit 0: a scan of the chip's own that nobody ended
        if started:
            for op in m.power_on():
                self.control_out(op.value, op.index, op.data)
            self.sent.clear()

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self._pass(seconds)

    # the machine

    def _pass(self, seconds):
        self.now += seconds
        if not self.run:
            return
        kind, t0, start, end, speed = self.run
        travel = (self.now - t0) * speed
        if kind == "home":
            self.at = max(0.0, start - travel)
            if self.at < 1e-6 and not self.no_home:
                self.run = None
                self.signals.append((self.now, 0x04))
            return
        self.at = min(end, start + travel)
        if kind == "feed" and start < REFERENCE <= self.at and not self.no_signal and not self.told:
            self.told = True
            self.signals.append((self.now, 0x04))
        self.furthest = max(self.furthest, self.at)
        if self.at >= end and kind == "feed":
            self.run = None

    def _start(self):
        r = self.regs
        reg02, feed, scan = r[0x02], r[0x3D] << 16 | r[0x3E] << 8 | r[0x3F], r[0x01] & 1
        self.told = False
        if reg02 == 0x18:
            self.run = ("feed", self.now, self.at, self.at + feed, 2400.0 if feed == m.REFERENCE_FEED else 11500.0)
            if self.stuck and feed > 1:
                self.run = ("feed", self.now, self.at, self.at + feed, 1e-9)
            if self.early:
                self.signals.append((self.now + 0.1, 0x04))
        elif scan:
            self.lines = r[0x25] << 16 | r[0x26] << 8 | r[0x27]
            self.width = ((r[0x86] << 8 | r[0x87]) - (r[0x83] << 8 | r[0x84])) * (r[0x2C] << 8 | r[0x2D]) * 6 // 7200
            self.bytes_due = self.lines * self.width * 6
            if reg02 & 0x10:
                self.run = ("scan", self.now, self.at, self.at + 14400 * self.lines * 6 // ((r[0x2C] << 8 | r[0x2D]) * 6), 2500.0)
        else:
            raise AssertionError("reg 0x0f without a feed or a scan")

    def status(self):
        s = 0xD0 & ~0x40 | (0 if self.bytes_due else 0x40)
        return s | (0x08 if self.at < self.sensor else 0) | (0x04 if self.lamp else 0) | (0x01 if self.run else 0) | (0x20 if not self.run else 0)

    def _line(self):
        """One line of the light: full at code-dependent gain; black moves 30 counts a code."""
        out = array.array("H")
        light = self.lamp or self.regs[0x37] & 4
        for x in range(self.width):
            for c in range(3):
                black = 1400 + 30 * afe.register_offset(self.afe[5 + c])
                lit = 20000 * (1 + self.afe[2 + c] / 30) * (1 + x % 7 / 100) if light and not self.dead_lamp and x > 60 else 0
                out.append(max(0, min(65535, int(black + lit))))
        return out.tobytes()

    # the transport

    def open_like_vendor(self): pass
    def join(self): pass
    def close(self): pass

    def read_gpio(self, brequest=0): return 0

    def read_reg(self, reg, brequest=0):
        self._pass(0.002)
        if self.gone_after == "now":
            raise usb.core.USBError("gone")
        return {0x100: 0x31 if self.scanning else 0x30, 0x101: self.status()}.get(reg, self.regs[reg])

    def control_in(self, value, index, length, brequest=0):
        return b"\x02"

    def read_interrupt(self, timeout_ms):
        end = self.now + timeout_ms / 1000
        while True:
            if self.signals and self.signals[0][0] <= self.now:
                return self.signals.pop(0)[1]
            if self.now >= end:
                return None
            self._pass(0.01)

    def bulk_out(self, data):
        self.sent.append(("bulk", bytes(data)))

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        usbio.check_no_motion(value, data, allow_motor_start, allow_scan_start)
        self.sent.append((value, index, bytes(data)))
        self._pass(0.0005)
        if value == 0x8D:
            self.bytes_due = 0
        if value != 0x83:
            return
        pairs = list(zip(data[0::2], data[1::2]))
        before02 = self.regs[0x02]
        for reg, v in pairs:
            self.regs[reg] = v
        if pairs[0][0] == 0x51:
            self.afe[pairs[0][1]] = pairs[1][1] << 8 | pairs[2][1]
        if 0x03 in dict(pairs):
            self.lamp = bool(self.regs[0x03] & 0x10) and not self.regs[0x37] & 4
        if self.regs[0x02] == 0x78 and self.at >= self.sensor and not self.run:   # the start-up block: home by itself
            self.run = ("home", self.now, self.at, 0, 2400.0)
        if dict(pairs).get(0x0F) == 1:
            self._start()
        elif self.run and self.run[0] != "home" and before02 & 0x10 and not self.regs[0x02] & 0x10:
            self.run = None      # motor power off
        elif dict(pairs).get(0x01, 1) & 1 == 0 and self.run and self.run[0] == "scan" and self.regs[0x02] & 0x30 != 0x30:
            self.run = None
        elif dict(pairs).get(0x01, 1) & 1 == 0 and self.run and self.run[0] == "scan":
            self.run = ("home", self.now, self.at, 0, 12000.0)

    def bulk_in(self, length, timeout_ms=0):
        size = min(length, self.bytes_due)
        if self.regs[0x02] == 0x30:
            self.passed += size
            if self.gone_after is not None and self.passed > self.gone_after:
                self.gone_after = "now"
                raise usb.core.USBError("gone")
            if self.cut_after is not None and self.passed > self.cut_after:
                raise usb.core.USBTimeoutError("timeout")
        if not size:
            raise usb.core.USBTimeoutError("timeout")
        self._pass(0.0002)
        self.bytes_due -= size
        line = self._line()
        return (line * (size // len(line) + 1))[:size]


class Halts(FakeScanner):
    """One whose way home ends where the motor's power goes off, and a call `at_home_wait` made once while the chip brings
    the carriage home after a pass."""

    at_home_wait = None

    def control_out(self, value, index, data, **allow):
        super().control_out(value, index, data, **allow)
        if value == 0x83 and self.run and self.run[0] == "home" and 0x02 in data[0::2] and not self.regs[0x02] & 0x10:
            self.run = None

    def read_reg(self, reg, brequest=0):
        if self.at_home_wait and self.run and self.run[0] == "home" and self.at < 9000:
            call, self.at_home_wait = self.at_home_wait, None
            raise call
        return super().read_reg(reg, brequest)


class OnAMadeUpScanner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        whole, d.WINDOWS = d.WINDOWS, {**d.WINDOWS, 600: m.PREVIEW._replace(lines=FRAME)}
        self.addCleanup(setattr, d, "WINDOWS", whole)

    def drive(self, io):
        return d.Run(io, self.out, io.sleep, io.clock, ALL)

    def moves(self, io):
        return [op for op in io.sent if op[0] == 0x83 and op[2][:2] == b"\x0f\x01"]

    def test_start_moves_nothing(self):
        io = FakeScanner()
        self.assertEqual(d.stage(d.read_state(io))[0], "not started")
        self.assertEqual(self.drive(io).start()["stage_after"], "ready")
        self.assertEqual(self.moves(io), [])

    def test_the_one_step_may_take_it_off_the_home_sensor(self):
        """An owner's scanner, 2026-12-20, and 2 of the program's 22 recorded starts."""
        io = FakeScanner(started=True)
        io.sensor = 1
        r = self.drive(io).scan(600)
        self.assertEqual((r["lines"], r["stage_after"]), (FRAME, "ready"))
        self.assertFalse([s for what, s in r["status"] if what == m.LINES_END][0] & 0x08)

    def test_scans(self):
        for infrared in (False, True):
            with self.subTest(infrared=infrared):
                io = FakeScanner(started=True)
                r = self.drive(io).scan(600, infrared=infrared)
                self.assertEqual((r["lines"], r["stage_after"]), (FRAME, "ready"))
                self.assertEqual((self.out / "pass.raw").stat().st_size, FRAME * 864 * 6)
                self.assertFalse(io.lamp or io.regs[0x37] & 4)
                self.assertEqual(self.drive(io).scan(600)["lines"], FRAME)   # and the next one from there

    def test_two_exposures(self):
        io = FakeScanner(started=True)
        r = self.drive(io).scan(600, exposure=2)
        self.assertEqual((r["lines"], r["stage_after"]), (FRAME, "ready"))
        period = int.from_bytes(bytes(io.regs[x] for x in (0x7D, 0x7E, 0x7F)), "big")
        self.assertEqual(period, 2 * m.LINE_PERIOD)
        self.assertEqual(json.loads((self.out / "pass.json").read_text())["exposure"], 2)

    def test_an_exposure_between_the_whole_ones(self):
        io = FakeScanner(started=True)
        self.assertEqual(self.drive(io).scan(600, exposure=1.8)["stage_after"], "ready")
        period = int.from_bytes(bytes(io.regs[x] for x in (0x7D, 0x7E, 0x7F)), "big")
        self.assertEqual((period, period % 16), (25200, 0))

    def test_a_pass_in_eighth_steps_is_a_trial_of_its_own(self):
        io = FakeScanner(started=True)
        with self.assertRaises(Refused):
            d.Run(io, self.out, io.sleep, io.clock, self.only("8200i-scan")).scan(600, exposure=3.7, fine=True)
        for kwargs in ({"exposure": 1}, {"exposure": 3.7, "infrared": True}):
            with self.assertRaises(Refused):
                self.drive(io).scan(600, fine=True, **kwargs)
        self.assertEqual(io.sent, [])
        r = d.Run(io, self.out, io.sleep, io.clock, self.only("8200i-fine")).scan(600, exposure=3.7, fine=True)
        self.assertEqual((r["step"], r["lines"], r["stage_after"], io.regs[0xA0]), ("8200i-fine", FRAME, "ready", 0x13))
        self.assertTrue(json.loads((self.out / "pass.json").read_text())["fine"])
        self.assertEqual(self.drive(io).scan(600)["lines"], FRAME)   # the next one has the steps of the recordings again
        self.assertEqual(io.regs[0xA0], 0x12)

    def test_exposures_out_of_reach_are_refused(self):
        self.assertEqual([m.longest_exposure(d) for d in (600, 1200, 3600, 7200)], [8, 8, 8, 4.6])
        for dpi, window in d.WINDOWS.items():  # every step period fits a motor table
            self.assertLessEqual(max(m.scan_table(window, m.longest_exposure(dpi))), 0xFFFF)
        for kwargs in ({"exposure": 0.9}, {"exposure": 8.1}, {"exposure": True}, {"exposure": 2, "infrared": True}):
            with self.subTest(**kwargs):
                io = FakeScanner(started=True)
                with self.assertRaises(Refused):
                    self.drive(io).scan(600, **kwargs)
                self.assertEqual(io.sent, [])

    def test_the_white_lines_end_before_the_arithmetic(self):
        io, seen, real = FakeScanner(started=True), [], d.Measured.add

        def add(measured, data):
            seen.append((len(measured.blocks) + 1, io.regs[0x01] & 1, bool(io.run)))
            return real(measured, data)
        self.addCleanup(setattr, d.Measured, "add", real)
        d.Measured.add = add
        self.drive(io).scan(600)
        self.assertEqual(seen, [(n, 0, False) for n in range(1, 8)])

    @locked
    def test_refused_with_nothing_sent(self):
        away = FakeScanner(started=True)
        away.at = 500
        for io, environ in ((FakeScanner(), ALL), (away, ALL), (FakeScanner(started=True), {}),
                            (FakeScanner(started=True), {models.TRIAL_VARIABLE: "start,scan,infrared"})):
            with self.assertRaises(Refused):
                d.Run(io, self.out, io.sleep, io.clock, environ).scan(600)
            self.assertEqual(io.sent, [])

    def test_no_signal_at_the_reference(self):
        for trouble in ("no_signal", "early", "stuck"):
            with self.subTest(trouble):
                io = FakeScanner(started=True)
                setattr(io, trouble, True)
                with self.assertRaises(Stopped) as caught:
                    self.drive(io).scan(600)
                self.assertIn("04", str(caught.exception))
                self.assertIsNone(io.run)
                self.assertFalse(io.lamp)
                self.assertLess(io.furthest, 6000)
                self.assertFalse((self.out / "pass.raw").exists())

    def test_a_feed_that_does_not_end(self):
        io = FakeScanner(started=True)
        real = io._start

        def start():
            real()
            if io.run and io.run[0] == "feed" and io.run[3] - io.run[2] == m.PREVIEW.feed:
                io.run = (*io.run[:4], 1.0)
        io._start = start
        with self.assertRaises(Stopped) as caught:
            self.drive(io).scan(600)
        self.assertIn(m.FED, str(caught.exception))
        self.assertEqual(caught.exception.report["stage_after"], "away")
        self.assertIsNone(io.run)

    def test_no_light(self):
        io = FakeScanner(started=True)
        io.dead_lamp = True
        with self.assertRaises(Stopped):
            self.drive(io).scan(600)
        self.assertLessEqual(io.furthest, 1)

    def test_cancels(self):
        io = FakeScanner(started=True)
        r = self.drive(io).scan(600, stop_at=0.3)
        self.assertEqual((r["stage_after"], "cancelled" in r), ("ready", True))
        self.assertLess(r["lines"], FRAME)
        io = FakeScanner(started=True)
        r = self.drive(io).scan(600, cancelled=lambda: True)
        self.assertEqual((r["cancelled"], r["stage_after"], io.sent), ("cancelled before anything was sent", "ready", []))
        io, asked = FakeScanner(started=True), []
        r = self.drive(io).scan(600, cancelled=lambda: asked.append(1) or len(asked) > 1)   # pressed in the calibration
        self.assertEqual((r["cancelled"], r["stage_after"]), ("cancelled in the pass", "ready"))

    def test_the_data_stops(self):
        io = FakeScanner(started=True)
        io.cut_after = 100000
        with self.assertRaises(Stopped) as caught:
            self.drive(io).scan(600)
        self.assertIn("the data stopped", str(caught.exception))
        self.assertEqual(caught.exception.report["stage_after"], "ready")

    def test_the_scanner_goes(self):
        io = FakeScanner(started=True)
        io.gone_after = 100000
        with self.assertRaises(Stopped) as caught:
            self.drive(io).scan(600)
        self.assertIsNone(caught.exception.report["stage_after"])

    def test_the_carriage_does_not_come_home(self):
        io = FakeScanner(started=True)
        io.no_home = True
        with self.assertRaises(Stopped) as caught:
            self.drive(io).scan(600)
        self.assertIn(m.HOME, str(caught.exception))
        self.assertFalse(io.lamp)
        self.assertEqual(io.regs[0x02], 0x20)    # no motor power

    def only(self, *steps):
        return {models.TRIAL_VARIABLE: ",".join(steps)}

    @locked
    def test_started_again(self):
        """VueScan on Windows sends the block to a scanner it started before, at home (TestTheStart below)."""
        io = FakeScanner(started=True)
        self.assertEqual(d.start_step(d.read_state(io)), ("8200i-restart", ""))
        with self.assertRaises(Refused):
            d.Run(io, self.out, io.sleep, io.clock, self.only("8200i-start", "8200i-scan")).start()
        self.assertEqual(io.sent, [])
        r = d.Run(io, self.out, io.sleep, io.clock, self.only("8200i-restart")).start()
        self.assertEqual((r["step"], r["stage_after"], self.moves(io)), ("8200i-restart", "ready", []))
        self.assertEqual([op for op in io.sent if op[0] != "bulk"], [tuple(op) for op in ours(m.power_on())])

    @locked
    def test_home_from_where_a_pass_was_cut(self):
        io = FakeScanner(started=True)
        io.at = 14000
        self.assertEqual(d.start_step(d.read_state(io)), ("8200i-home", ""))
        with self.assertRaises(Refused):
            d.Run(io, self.out, io.sleep, io.clock, self.only("8200i-start", "8200i-restart")).start()
        self.assertEqual(io.sent, [])
        r = d.Run(io, self.out, io.sleep, io.clock, self.only("8200i-home")).start()
        self.assertEqual((r["step"], r["stage_after"], self.moves(io), io.at), ("8200i-home", "ready", [], 0))
        self.assertEqual([tuple(op) for op in ours(m.way_home() + m.power_on())], io.sent)
        self.assertEqual(self.drive(io).scan(600)["stage_after"], "ready")

    def test_a_carriage_on_its_way_is_waited_for(self):
        io = FakeScanner(started=True)
        io.at, io.run = 5000, ("home", io.now, 5000, 0, 2400.0)
        self.assertEqual(self.drive(io).start()["step"], "8200i-restart")

    def test_a_scan_that_nobody_ended(self):
        """The program was killed in a pass and the chip still scans: no recording ends that, so nothing is sent."""
        io = FakeScanner(started=True)
        io.at, io.run, io.scanning = 5000, ("scan", 0.0, 5000, 5000, 0.0), True
        with self.assertRaises(Refused) as caught:
            self.drive(io).start()
        self.assertIn("wait 30 s", str(caught.exception))
        self.assertEqual(io.sent, [])

    @locked
    def test_the_start_waits_for_the_carriage(self):
        io = FakeScanner()     # the carriage away, whatever the other registers say: the block would set it off, so it is the way home's step
        io.at = 6000
        self.assertEqual(d.stage(d.read_state(io))[0], "away")
        with self.assertRaises(Refused):
            d.Run(io, self.out, io.sleep, io.clock, {"OPTISCAN_TRIAL": "8200i-start"}).start()
        self.assertEqual((io.at, io.sent), (6000, []))
        r = self.drive(io).start()
        self.assertEqual((r["step"], r["stage_after"], io.at), ("8200i-home", "ready", 0))
        io = FakeScanner()
        io.at, io.no_home = 6000, True
        with self.assertRaises(Stopped) as caught:
            self.drive(io).start()
        self.assertIn(m.COMES_HOME, str(caught.exception))
        self.assertEqual(io.regs[0x02], 0x68)    # no motor power

    def test_the_way_home_is_not_broken_off(self):
        """Every line is read and the chip brings the carriage home by itself: Ctrl-C or one read that fails stops nothing."""
        for error in (KeyboardInterrupt(), usb.core.USBTimeoutError("one read")):
            with self.subTest(type(error).__name__):
                io = Halts(started=True)
                io.at_home_wait = error
                with self.assertRaises((Stopped, KeyboardInterrupt)):
                    self.drive(io).scan(600)
                self.assertEqual((io.at, d.stage(d.read_state(io))[0]), (0, "ready"))
                self.assertEqual((self.out / "pass.raw").stat().st_size, FRAME * 864 * 6)   # and its lines are kept
                io = Halts()
                io.at, io.at_home_wait = 6000, error.__class__("again")
                with self.assertRaises((Stopped, KeyboardInterrupt)):
                    self.drive(io).start()
                self.assertEqual(io.at, 0)
        io = Halts(started=True)     # one that does not come is stopped
        io.no_home = True
        with self.assertRaises(Stopped):
            self.drive(io).scan(600)
        self.assertEqual((io.run, io.regs[0x02] & 0x10), (None, 0))

    def test_the_infrared_light_goes_out_with_a_scan_that_stops(self):
        for how in ({"no_signal": True}, {"stuck": True}, {"cut_after": 3 * 864 * 6}):
            with self.subTest(how):
                io = FakeScanner(started=True)
                vars(io).update(how)
                with self.assertRaises(Stopped):
                    self.drive(io).scan(600, infrared=True)
                self.assertEqual(io.regs[0x37] & 0x04, 0)

    def test_a_scanner_another_program_left_lit(self):
        io = FakeScanner(started=True)
        io.regs[0x03], io.lamp = 0x30, True
        with self.assertRaises(Refused) as caught:
            self.drive(io).scan(600)
        self.assertIn("another program", str(caught.exception))
        self.assertEqual(io.sent, [])
        self.assertEqual(self.drive(io).start()["step"], "8200i-restart")
        self.assertEqual(self.drive(io).scan(600)["stage_after"], "ready")

    def test_what_is_on_no_recording(self):
        self.assertEqual([d.not_recorded(models.OF8200I, *asked) for asked in ((1200,), (3600, 2), (3600, 1, True), (3600, 1.8), (1200, 1, True), (1200, 4, True))],
                         ["", "", "", "exposure 1.8", "infrared at 1200 dpi", "infrared at 1200 dpi and exposure 4"])
        self.assertEqual([d.not_recorded(models.OF8200I, dpi, 2) for dpi in (600, 1200, 1800, 7200)],
                         ["exposure 2 at 600 dpi", "", "exposure 2 at 1800 dpi", "exposure 2 at 7200 dpi"])   # VueScan's ran at 1200 and 3600
        self.assertEqual([d.not_recorded(models.OF8300I, *asked) for asked in ((1200, 4), (3600, 1, True), (600,), (7200, 2))],
                         ["", "", "600 dpi", "7200 dpi and exposure 2"])
        io = FakeScanner(started=True)
        self.assertEqual(self.drive(io).scan(600, exposure=1.8)["not_recorded"], "exposure 1.8")
        self.assertEqual(d.windows(models.OF8200I)[1800], m.Window(1800, 410, 10370, 13528, 1720))
        self.assertIs(d.windows(models.OF8300I), m.OF8300I.windows)

    def test_a_stop_is_told_at_once(self):
        io, heard, asked = FakeScanner(started=True), [], []
        run = d.Run(io, self.out, io.sleep, io.clock, ALL, say=lambda text: heard.append((text, len(self.moves(io)))))
        r = run.scan(600, cancelled=lambda: asked.append(1) or len(asked) > 60)
        self.assertEqual((r["cancelled"], r["stage_after"]), ("cancelled in the pass", "ready"))
        self.assertEqual([text for text, _ in heard], [d.STOPPING])
        self.assertLess(heard[0][1], len(self.moves(io)))    # said while there were moves to come
        io, heard[:], got = FakeScanner(started=True), [], []
        run = d.Run(io, self.out, io.sleep, io.clock, ALL, say=heard.append)
        run.scan(600, progress=got.append, cancelled=lambda: bool(got))
        self.assertEqual(heard, [])                           # in the pass it ends at once

    def test_no_picture_stays_of_a_pass_that_did_not_end(self):
        for how in ("cancelled", "cut", "interrupted", "on purpose"):
            with self.subTest(how):
                io, got = FakeScanner(started=True), []

                def progress(part, how=how, got=got):
                    got.append(part)
                    if how == "interrupted":
                        raise KeyboardInterrupt
                io.cut_after = 100000 if how == "cut" else None
                run = self.drive(io)
                try:
                    run.scan(600, progress=progress, cancelled=(lambda: bool(got)) if how == "cancelled" else None, stop_at=0.3 if how == "on purpose" else None)
                except (Stopped, KeyboardInterrupt) as e:
                    self.assertEqual(isinstance(e, KeyboardInterrupt), how == "interrupted")
                self.assertEqual((self.out / "pass.raw").exists(), how == "on purpose")
                report = json.loads((self.out / "8200i-scan.json").read_text())
                self.assertEqual((report["stage_after"], bool(report["stopped"])), ("ready", how in ("cut", "interrupted")))

    def test_a_disk_with_no_room(self):
        io = FakeScanner(started=True)
        with mock.patch.object(driver.shutil, "disk_usage", return_value=mock.Mock(free=driver.ROOM_SPARE)), self.assertRaises(Refused) as caught:
            d.Run(io, self.out / "not" / "there", io.sleep, io.clock, ALL).scan(600)
        self.assertIn("room on the disk", str(caught.exception))
        self.assertEqual((io.sent, (self.out / "not").exists()), ([], False))

    def test_a_disk_that_fills(self):
        io, real, wrote = FakeScanner(started=True), d.written, []

        def written(f, data):
            wrote.append(len(data))
            if len(wrote) > 1:
                raise driver.DiskFull("cancelled; the disk is full (No space left on device)")
            real(f, data)
        io.bulk_in = lambda length, timeout_ms=0, made=io.bulk_in: made(min(length, 60000))
        with mock.patch.object(d, "written", written):
            r = self.drive(io).scan(600)
        self.assertEqual((r["disk_full"], r["stage_after"], io.at), (True, "ready", 0))
        self.assertFalse((self.out / "pass.raw").exists())
        self.assertTrue(json.loads((self.out / "8200i-scan.json").read_text())["disk_full"])

    def test_a_disk_that_takes_no_file_of_the_run(self):
        """The calibration lines, the log and the reports: none of them keeps the carriage from home."""
        full = OSError(28, "No space left on device")
        io = FakeScanner(started=True)
        with mock.patch.object(Path, "write_bytes", side_effect=full), mock.patch.object(Path, "write_text", side_effect=full):
            r = self.drive(io).scan(600)
        self.assertEqual((r["lines"], r["stage_after"]), (FRAME, "ready"))
        log = runlog.Logged(FakeScanner(), self.out / "x.log")
        real = log.log, log.bulk
        log.log = log.bulk = mock.Mock(write=mock.Mock(side_effect=full), tell=lambda: 0, close=mock.Mock(side_effect=full))
        log.read_reg(0x101)
        log.bulk_out(b"12")
        log.close()
        self.assertEqual(log.io.sent, [("bulk", b"12")])
        for f in real:
            f.close()

    def test_old_calibration_lines_go(self):
        logs = self.out / "8200i-logs"
        for n in range(10):
            folder = logs / f"20261220-00000{n}"
            folder.mkdir(parents=True)
            (folder / "lines-1.bin").write_bytes(b"1")
            if n != 1:
                (folder / "8200i-scan.json").write_text(json.dumps({"stopped": "no 04" if n == 2 else None}))
        io = FakeScanner(started=True)
        d.Run(io, logs / "20261221-000000", io.sleep, io.clock, ALL).scan(600)
        kept = sorted({p.parent.name for p in logs.glob("*/lines-*.bin")})
        self.assertEqual(kept, ["20261220-000001", "20261220-000002"] + [f"20261220-00000{n}" for n in range(5, 10)] + ["20261221-000000"])
        self.assertTrue((logs / "20261220-000000" / "8200i-scan.json").exists())
        self.assertEqual(len(list((logs / "20261221-000000").glob("lines-*.bin"))), 7)

    def test_only_its_driver_opens_it(self):
        self.assertNotIn(models.OF8200I.product_id, models.MODELS)
        self.assertNotEqual({s for s in models.STEPS if s.startswith("8200i")}, set())


def writes(path: Path) -> list:
    """[(time, transfer)] of a log, without the bulk data."""
    out = []
    for got in filter(None, map(LINE.match, path.read_text(errors="replace").splitlines())):
        if got[2] == "CTL" and got[3] == "OUT" and "rt=40" in got[4]:
            f = dict(part.partition("=")[::2] for part in got[4].split())
            out.append((float(got[1]), (int(f["val"], 16), int(f["idx"], 16), bytes.fromhex(f["data"]))))
    return out


class TestTheStart(unittest.TestCase):
    @recorded
    def test_every_open_on_windows(self):
        """The same block, but for two pieces of memory (0x82) that ours leaves out, to a scanner at home with its motor off."""
        block = [tuple(op) for op in ours(m.power_on())]
        for path in LOGS:
            with self.subTest(path.name):
                sent = [(t, op) for t, op in writes(path) if op[0] != 0x82]
                self.assertEqual([op for _, op in sent[: len(block)]], block)
                at = [got[4][-4:-2] for got in filter(None, map(LINE.match, path.read_text(errors="replace").splitlines()))
                      if "val=018e idx=0122" in got[4] and float(got[1]) <= sent[-1][0]]
                self.assertEqual(int(at[0], 16) & 0x09, 0x08)
        self.assertEqual(len(LOGS), 11)

    def test_the_way_home(self):
        """VueScan on the Mac, opened after it was cut off in a pass: the block, and then reads alone until 0x101 = f8, 6.0 s later."""
        path = owner("8200i-banenaa") / "vuescan-cut-20261221/files/usb-20261220-161058-plain.log"
        if not path.exists():
            self.skipTest("the recording is not here")
        sent, block = writes(path), [tuple(op) for op in ours(m.way_home())]
        self.assertEqual([op for _, op in sent[: len(block)]], block)
        self.assertLess(sent[len(block) - 1][0], 3.65)
        self.assertGreater(sent[len(block)][0], 9.765)


@recorded
class OnTheRecordedLines(unittest.TestCase):
    def test_its_windows_are_recorded_ones(self):
        seen = {s.window for p in LOGS for s in scans(p) if s.shots and s.whole}
        self.assertLessEqual(set(d.WINDOWS.values()), seen)

    def test_it_sends_what_the_program_sent(self):
        (path,) = [p for p in LOGS if p.name.endswith("-infrared.log")]
        for scan in scans(path, images=True)[:2]:
            with self.subTest(infrared=scan.infrared), tempfile.TemporaryDirectory() as tmp:
                io, shots = FakeScanner(started=True), [bytes(s[3]) for s in scan.shots]
                if not shots[0]:
                    self.skipTest("the image data of the recordings is not unpacked")
                made = io.bulk_in

                def bulk_in(length, timeout_ms=0, shots=shots, io=io, made=made):
                    if io.regs[0x02] == 0x30:
                        return made(length)
                    data, shots[0] = shots[0][:length], shots[0][length:]
                    if not shots[0]:
                        shots.pop(0)
                        io.bytes_due = 0
                    return data
                io.bulk_in = bulk_in
                d.Run(io, Path(tmp), io.sleep, io.clock, ALL).scan(600, infrared=scan.infrared)
                first = next(i for i, op in enumerate(io.sent) if op[0] == 0x83 and op[2] == m._w(m.SCAN_TABLE[0]).data)
                ours, theirs = joined(io.sent[first:]), joined(scan.ops)
                ours = ours[: -1]   # reg 0x37 at the end
                tables = [i for i, op in enumerate(theirs[: len(ours)]) if op[0] == "bulk" and theirs[i - 1][2][:4] == shading.ADDRESS.to_bytes(4, "little")]
                self.assertEqual(len(tables), 2)
                for i, (a, b) in enumerate(zip(ours, theirs)):
                    if i not in tables:
                        self.assertEqual(a, b, f"transfer {i}")
                for i in tables:    # the program smooths the dark levels
                    a, b = shading.unpack(ours[i][1]), shading.unpack(theirs[i][1])
                    self.assertEqual([g for _, g in a], [g for _, g in b])
                    self.assertLess(max(abs(x - y) for (x, _), (y, _) in zip(a, b)), 700)


if __name__ == "__main__":
    unittest.main()
