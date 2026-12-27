"""The 135i from the command line (optiscan/plustek/model135i/of135i.py): the stage is told from reads alone, a step is sent only
when the build was made to try it and the state is one a recording starts from, and every transfer of a step lands
in a log of the usbtrace format. The replays use the owner's recordings (tests/helpers/owners.py)."""

import json
import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from optiscan.core import runlog
from optiscan.plustek import models
from optiscan.plustek.chip import usbio
from optiscan.plustek.model135i import of135i
from tests.helpers import trace_io
from tests.helpers.locked import locked
from tests.helpers.trace_io import interrupts
from tests.models.test_135i import BLACK, BLACK_FF, DARK_LINES, OPEN1, PLAIN1, WHITE, WHITE_LINES, CodesIo, recorded, requests

TRIAL = {models.TRIAL_VARIABLE: "start,load,scan,quit,eject"}
COLD = {"gpio": 0x00, "037": 0x15, "031": 0xFF, "032": 0x03, "100": 0x00, "101": 0x40}
STARTED = {**COLD, "101": 0xD0, "100": 0xF0}
LOADED = {"gpio": 0x00, "037": 0x15, "031": 0xF7, "032": 0x05, "100": 0xF0, "101": 0xD8}
AFTER_SCAN = {**LOADED, "037": 0x35, "032": 0x95, "101": 0xF8}
NEVER = {"001": 0x00, "033": 0x06}


class Stage(unittest.TestCase):
    def test_names(self):
        for state, name in (
            (COLD, "cold"), (STARTED, "started"), (LOADED, "loaded"), (AFTER_SCAN, "after scan"),
            ({**AFTER_SCAN, "101": 0xE8}, "scan stopped"),                # the vendor's cancel, three recordings
            ({**LOADED, "101": 0xDC}, "loaded"),                          # the lamp on
            ({**LOADED, "032": 0x1D}, "loaded"),                          # after the load that follows a warm start
            ({**AFTER_SCAN, "031": 0x77}, "warm, holder"),                # closed by the program, the holder at the slot
            ({**COLD, "037": 0x95, "031": 0x7F, "101": 0xD0}, "warm"),
            ({**LOADED, "031": 0xF7, "032": 0x1F, "101": 0xF8}, "started, holder"),
            ({**LOADED, "032": 0x1D, "033": 0x0E}, "loaded"),
            ({**COLD, "gpio": 0x01, "032": 0xC6, "100": 0xF0, "101": 0x48}, "cold, holder"),  # an owner's, 2026-12-20
            ({**LOADED, "032": 0x07, "101": 0xF8, "033": 0x8E}, "brought out"),
            # an owner's scanner, 2026-12-21
            ({**LOADED, "032": 0x1D, "033": 0x8E}, "not taken in"),
            ({**AFTER_SCAN, "031": 0x77, "032": 0x07, "101": 0xD8, "033": 0x8E}, "warm, holder"),  # taken out and put back
            ({**AFTER_SCAN, "031": 0x77, "032": 0x9F, "101": 0xE8, "033": 0x8E}, "warm, holder"),  # the quit after a stopped scan
            ({**AFTER_SCAN, "032": 0x9F, "101": 0xF8, "033": 0x8E}, "ejected"),
            ({**LOADED, "031": 0xFF, "032": 0x1B, "100": 0x70, "101": 0xF0, "033": 0x8E}, "started, holder out"),
            ({**LOADED, "032": 0x1F, "101": 0xF8, "033": 0x8E}, "started, holder"),                # after `out` as well
            ({**LOADED, "gpio": 0x01, "032": 0x07}, "started, holder in"),  # pushed in before the load was asked for
            # after a scan, by its resolution, and the eject and the load that follow (tests/models/test_135i_second.py)
            ({**AFTER_SCAN, "032": 0x8D}, "after scan"), ({**AFTER_SCAN, "032": 0x15}, "after scan"), ({**AFTER_SCAN, "032": 0x8D, "101": 0xE8}, "scan stopped"),
            ({**AFTER_SCAN, "032": 0x9F, "101": 0xE8, "033": 0x8E}, "ejected"),
            ({**AFTER_SCAN, "031": 0xFF, "032": 0x9B, "100": 0x70, "101": 0xE0, "033": 0x8E}, "ejected"),   # the holder taken out
            ({**LOADED, "032": 0x95, "033": 0x0E, "002": 0x1C}, "loaded"), ({**LOADED, "032": 0x8D, "101": 0xC8, "033": 0x0E, "002": 0x1C}, "loaded"),
            ({**LOADED, "032": 0x9D, "033": 0x8E}, "not taken in"), ({**LOADED, "032": 0x95, "101": 0xC8, "033": 0x8E}, "not taken in"),
            ({**LOADED, "032": 0x1F, "101": 0xF8, "033": 0x8E, "07d": 0x00, "07e": 0x75, "07f": 0x30}, "started, holder"),
            ({**LOADED, "032": 0x1F, "101": 0xF8, "033": 0x8E, "07d": 0x00, "07e": 0x36, "07f": 0xB0}, "ejected"),  # after a scan at 7200
            # never started since power-on (regs 0x01 and 0x33): a third unit reads d0 there where the others read 40
            ({**COLD, **NEVER, "037": 0x14, "032": 0xC2, "101": 0xD0}, "cold"),
            ({**COLD, **NEVER, "037": 0x14, "032": 0xC6, "101": 0x48}, "cold, holder"),
        ):
            self.assertEqual(of135i.stage(state)[0], name, state)

    def test_other(self):
        for state, words in (
            ({**LOADED, "101": 0xD9}, "motor is running"),
            ({**LOADED, "100": 0xF3}, "idle scanner"),
            ({**LOADED, "032": 0x9D}, "on no recording"),
            ({**AFTER_SCAN, "031": 0x75}, "not as the quit leaves"),  # 7f passes: bit 3 is a pin of the unit (UNIT_PINS)
            ({**COLD, "037": 0x21}, "on no recording"),
            ({**COLD, **NEVER, "100": 0xF0, "101": 0xD8}, "never started"),
        ):
            name, why = of135i.stage(state)
            self.assertEqual(name, "other", state)
            self.assertIn(words, why)


class Gate(unittest.TestCase):
    @locked
    def test_steps_of_a_model(self):
        self.assertTrue(models.step_allowed(models.OF135, None, {}))
        self.assertFalse(models.step_allowed(models.OF135I, None, TRIAL))
        self.assertFalse(models.step_allowed(models.OF135I, "start", {}))
        self.assertTrue(models.step_allowed(models.OF135I, "start", {models.TRIAL_VARIABLE: "start"}))
        self.assertFalse(models.step_allowed(models.OF135I, "load", {models.TRIAL_VARIABLE: "start"}))
        self.assertEqual(models.trial_steps({models.TRIAL_VARIABLE: " start, flash ,"}), {"start"})

    @locked
    def test_the_transport_refuses(self):
        io = usbio.UsbIo(SimpleNamespace(idProduct=models.OF135I.product_id, idVendor=models.VENDOR_ID))
        for step in (None, "start"):
            io.step = step
            with self.assertRaises(usbio.MotionRefused):
                io.control_out(0x83, 0, bytes([0x03, 0x00]))
            with self.assertRaises(usbio.MotionRefused):
                io.bulk_out(bytes(512))

    @locked
    def test_no_step_without_the_trial(self):
        io = SimpleNamespace(model=models.OF135I)
        with tempfile.TemporaryDirectory() as d:
            run = of135i.Run(io, Path(d) / "run", environ={})
            for step in (run.start, lambda: run.load(1), run.scan, run.eject, run.quit):
                with self.assertRaises(of135i.Refused):
                    step()
            self.assertFalse((Path(d) / "run").exists())

    def test_no_scan_at_a_resolution_not_on_record(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(of135i.Refused):
                of135i.Run(SimpleNamespace(model=models.OF135I), Path(d), environ=TRIAL).scan(900)


class StageIo(CodesIo):
    """A recording, plus what the transport has beyond it: the reads of the state (answered from `regs`, they are
    not the vendor's), the interrupt endpoint (the byte of the recording, at its time) and the opening calls."""

    def __init__(self, path, regs):
        super().__init__(path)
        self.regs, self.path, self.state_gpio, self.signals = dict(regs), path, 1, list(interrupts(path))
        self.waiting = [None]  # what lies unread on the endpoint before the person pushes the holder in

    def read_reg(self, reg, brequest=0xA0):
        return self.regs.get("%03x" % reg, 0)

    def read_gpio(self, brequest=0xA0):
        if self.state_gpio:
            self.state_gpio -= 1
            return self.regs["gpio"]
        return super().read_gpio(brequest)

    def read_interrupt(self, timeout_ms):
        if self.waiting:
            return self.waiting.pop(0)
        self.seek(self.signals.pop(0))
        return 0x08

    def open_like_vendor(self):
        pass

    join = open_like_vendor


def outs(items):
    return [item[1:] for item in items if item[1] != "IN"]


@recorded
class StepsOnRecordings(unittest.TestCase):
    def test_start_and_load_are_logged_as_the_recording_has_them(self):
        with tempfile.TemporaryDirectory() as d:
            io = StageIo(OPEN1, COLD)
            run = of135i.Run(io, Path(d), io.sleep, io.clock, say=lambda text: None, environ=TRIAL)
            r = run.start()
            self.assertEqual((r["kind"], r["stopped"]), ("cold", None))
            io.regs.update(STARTED)
            io.state_gpio = 1
            # after the push the load reads the state the start left with a holder at the slot
            io.regs.update({"001": 0x22, "002": 0x78, "031": 0xF7, "032": 0x07, "101": 0xD8})
            io.regs.update({"032": 0x03, "101": 0xD0})  # what `stage` reads before the push

            def pushed(timeout_ms, read=io.read_interrupt):
                if not io.waiting:
                    io.regs.update({"032": 0x07, "101": 0xD8})
                return read(timeout_ms)

            io.read_interrupt = pushed
            r = run.load(5)
            self.assertIsNone(r["stopped"])
            self.assertAlmostEqual(r["forward_seconds"], 1.6, delta=0.02)
            logs = sorted(Path(d).glob("usb-*.log"), key=lambda p: p.name.split("-")[-1])  # by step: the second may change between them
            self.assertEqual([p.name.split("-")[-1] for p in logs], ["load.log", "start.log"])
            logged = outs(trace_io.load(logs[1])) + outs(trace_io.load(logs[0]))
            recorded_items = trace_io.load(OPEN1)
            quit_at = max(i for i, item in enumerate(recorded_items) if item[1:] == ("OUT", 0x83, 0, bytes([0x03, 0x00])))
            self.assertEqual(logged, outs(recorded_items[:quit_at - 1]))
            report = json.loads((Path(d) / "load.json").read_text())
            self.assertEqual((report["step"], report["model"], report["before"]["101"]), ("load", "OpticFilm 135i", 0xD0))
            self.assertIn("NOTE step load", logs[0].read_text())
            self.assertEqual(len(Path(str(logs[0]) + ".bulk").read_bytes()), 4 * 512)  # the tables of the two moves

    def test_a_step_that_fails_on_usb_closes_its_gate_and_says_so(self):
        """A USB error inside a step (not one of ours that stops it): the log is closed, the step's report is written,
        and io.step is cleared, so no later write passes the gate under that step's name."""
        with tempfile.TemporaryDirectory() as d:
            io = StageIo(OPEN1, COLD)
            run = of135i.Run(io, Path(d), io.sleep, io.clock, say=lambda text: None, environ=TRIAL)

            def make(logged, name):
                self.assertEqual(io.step, "start")
                raise OSError("the cable came out")

            with self.assertRaises(OSError):
                run._run("start", ("cold",), make)
            self.assertIsNone(getattr(io, "step", None))
            report = json.loads((Path(d) / "start.json").read_text())
            self.assertIn("cable", report["stopped"])
            self.assertIn("failed: OSError", next(Path(d).glob("usb-*-start.log")).read_text())

    def test_the_holder_pushed_in_before_the_load_is_asked_for(self):
        """An owner's scanner, 2026-12-19: the holder went in between the start and the load. The stage is read with
        the holder at the slot, and the signal waits on the endpoint: the rollers did not take the holder by it in 5 of 13
        loads, so it is let go, the person is asked to push the holder in again, and the load is the recording's."""
        with tempfile.TemporaryDirectory() as d:
            io = StageIo(OPEN1, COLD)
            said = []
            run = of135i.Run(io, Path(d), io.sleep, io.clock, say=said.append, environ=TRIAL)
            run.start()
            io.waiting = [0x08, None]
            io.regs.update({**STARTED, "gpio": 0x01, "001": 0x22, "002": 0x78, "031": 0xF7, "032": 0x07, "101": 0xD8})
            io.state_gpio = 1
            self.assertEqual(of135i.stage(io.regs)[0], "started, holder in")
            r = run.load(5)
            self.assertIsNone(r["stopped"])
            self.assertEqual(io.waiting, [])
            self.assertIn("take the holder out and push it in again", said[-1])
            logs = sorted(Path(d).glob("usb-*.log"), key=lambda p: p.name.split("-")[-1])  # by step: the second may change between them
            logged = outs(trace_io.load(logs[1])) + outs(trace_io.load(logs[0]))
            recorded_items = trace_io.load(OPEN1)
            quit_at = max(i for i, item in enumerate(recorded_items) if item[1:] == ("OUT", 0x83, 0, bytes([0x03, 0x00])))
            self.assertEqual(logged, outs(recorded_items[:quit_at - 1]))
            self.assertEqual(json.loads((Path(d) / "load.json").read_text())["before"]["101"], 0xD8)

    def test_a_state_no_recording_starts_from_sends_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            io = StageIo(OPEN1, LOADED)
            run = of135i.Run(io, Path(d), io.sleep, io.clock, say=lambda text: None, environ=TRIAL)
            with self.assertRaises(of135i.Refused) as raised:
                run.start()
            self.assertIn('reads as "loaded"', str(raised.exception))
            self.assertEqual(io.sent, [])

    def test_scan_writes_the_pass_and_its_log(self):
        with tempfile.TemporaryDirectory() as d:
            io = StageIo(PLAIN1, {**LOADED, "032": 0x1D})
            request = requests(io.items)[-1]
            io.seek(io.items[request - 6][0])
            lit = (30000,) * 3
            line = lambda pixels, black, white: b"".join(struct.pack("<HHH", *(black if i < 31 else white)) for i in range(pixels))
            block = lambda level: struct.pack("<HHH", *level) * (5256 * 128)
            io.image_data = [line(512, BLACK, lit), line(512, BLACK_FF, lit), line(5184, (0, 0, 0), WHITE),
                             line(512, BLACK, lit), line(512, BLACK_FF, lit), block(DARK_LINES), block(WHITE_LINES)]
            run = of135i.Run(io, Path(d), io.sleep, io.clock, say=lambda text: None, environ=TRIAL)
            r = run.scan(3600)
            self.assertEqual((r["lines"], r["of_lines"], r["stopped"]), (36219, 36219, None))
            self.assertEqual((Path(d) / "pass.raw").stat().st_size, 36219 * 5256 * 6)
            self.assertEqual(json.loads((Path(d) / "pass.json").read_text())["line_pixels"], 5256)
            self.assertTrue((Path(d) / "white-lines.bin").exists())
            log = trace_io.load(next(Path(d).glob("usb-*-scan.log")))
            self.assertEqual(sum(item[2] for item in log if item[1] == "BULKIN"), 36219 * 5256 * 6 + 2 * 128 * 5256 * 6 + 4 * 3072 + 31104)


class WhiteLinesEnd(unittest.TestCase):
    """scan.Scan._white_lines_end, which the scan with infrared uses too: the chip may still be at it (an owner's 135i)."""

    def end(self, reads, statuses):
        from optiscan.plustek.sequences import scan
        now = [0.0]

        def read(reg):
            now[0] += 0.001
            left = reads if reg == 0x100 else statuses
            return left.pop(0) if len(left) > 1 else left[0]
        scan.Scan._white_lines_end(SimpleNamespace(read=read, clock=lambda: now[0], lit=0xDC))

    def test_it_waits(self):
        self.end([0xF0], [0xDC])
        self.end([0xF1] * 40 + [0xF0], [0xDD, 0xDD, 0xDC])

    def test_it_gives_up(self):
        for reads, statuses in (([0xF1], [0xDC]), ([0xF0], [0xDD]), ([0x70], [0xDC]), ([0xF0], [0xD4])):
            with self.assertRaises(of135i.Aborted):
                self.end(list(reads), list(statuses))


class Left:
    """A made-up 135i just switched on with a holder left inside it, `deep` steps past the home sensor."""

    model = models.OF135I

    def __init__(self, deep=0):
        self.now, self.deep, self.step, self.sent, self.motor_until, self.feeds = 0.0, deep, None, [], None, 0
        self.regs = {0x01: 0x00, 0x03: 0x8F, 0x31: 0xFF, 0x32: 0xC6, 0x33: 0x06, 0x37: 0x15, 0x100: 0xF0}
        self.up = self.fed = self.stuck = False

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def open_like_vendor(self): pass
    join = open_like_vendor

    def read_gpio(self, brequest=0): return 0x01

    def read_reg(self, reg, brequest=0):
        self.now += 0.0003
        if reg == 0x101:
            if not self.up:
                return 0x48
            running = self.motor_until is not None and (self.stuck or self.now < self.motor_until)
            if self.motor_until is not None and not running:
                self.motor_until, self.fed = None, True
                self.deep -= 6690
            home = not self.regs[0x32] & 0x02
            seen = self.deep <= 0 if home else True
            return 0xD0 | (0x08 if seen else 0) | (0x01 if running else 0) | (0x20 if self.fed else 0)
        if reg == 0x32 and self.up:
            return self.regs[reg] & ~0x04 | (0x04 if self.deep <= 0 or self.regs[reg] & 0x02 else 0)
        return self.regs.get(reg, 0)

    def control_in(self, value, index, length, brequest=0):
        self.now += 0.0003
        if value & 0xFF == 0x8E and index & 0xFF == 0x22:
            return bytes([self.read_reg((index >> 8) | (value & 0x100)), 0x55])[:length]
        return b"\x02" if index == 0x0018 else b"\x00"

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        self.sent.append((value, index, bytes(data)))
        if value not in (0x83, 0x183):
            return
        for reg, v in zip(data[::2], data[1::2]):
            if reg == 0x0F:
                assert allow_motor_start
                self.feeds, self.motor_until, self.fed = self.feeds + 1, self.now + 1.6, False
            elif value == 0x83:
                self.regs[reg] = v & 0x07 if reg == 0x32 else 0xF7 if reg == 0x31 and v & 0x80 else v
                self.up = self.up or reg == 0x01

    def bulk_out(self, data):
        self.sent.append(("BULK", len(data)))


class BringOut(unittest.TestCase):
    """start.BringOut135i on a made-up scanner; against the one recording of it: tests/models/test_135i_second.py."""

    def drive(self, io, d):
        return of135i.Run(io, Path(d), io.sleep, io.clock, say=lambda text: None, environ={models.TRIAL_VARIABLE: "out"}).out_()

    def test_an_inch_at_a_time(self):
        for deep in (0, 9000):
            with self.subTest(deep=deep), tempfile.TemporaryDirectory() as d:
                io = Left(deep)
                r = self.drive(io, d)
                self.assertEqual((r["stage_after"], r["beyond_home"], io.feeds), ("brought out", deep > 0, 1))
                first = len(io.sent)
                r = self.drive(io, d)
                self.assertEqual((r["stage_after"], io.feeds), ("brought out", 2))  # reads on in the owner's 1f: "started, holder"
                self.assertLess(len(io.sent) - first, 20)   # the move alone, no start-up table again

    def test_its_writes_are_the_recorded_starts(self):
        """The registers up to the sensors are the start from power-on's, the move is the one of the warm start."""
        with tempfile.TemporaryDirectory() as d:
            io = Left()
            self.drive(io, d)
            feed = [data for value, _, data in (s for s in io.sent if s[0] == 0x83) if data[:2] == b"\x02\x18"]
            self.assertEqual(feed, [bytes([0x02, 0x18, 0xAE, 0x00, 0xAF, 0xFF, 0x3D, 0x00, 0x3E, 0x1A, 0x3F, 0x22])])

    def test_a_motor_that_does_not_end_is_stopped(self):
        with tempfile.TemporaryDirectory() as d:
            io = Left()
            io.stuck = True
            with self.assertRaises(of135i.Stopped):
                self.drive(io, d)
            self.assertEqual(io.regs[0x02] & 0x10, 0)   # no motor power
            self.assertLess(io.now, 6)

    def test_sends_nothing_from_elsewhere(self):
        for change in ({0x101: 0x40}, {0x37: 0x35}):
            with tempfile.TemporaryDirectory() as d:
                io, real = Left(), Left.read_reg
                io.read_reg = lambda reg, rq=0: change.get(reg, real(io, reg))
                with self.assertRaises(of135i.Refused):
                    self.drive(io, d)
                self.assertEqual(io.sent, [])


class Slot(Left):
    """A made-up started 135i with a holder at its slot. `slips`: how many loads the rollers do not take it."""

    def __init__(self, slips=0, **regs):
        super().__init__()
        self.slips, self.inside, self.away, self.up = slips, False, False, True
        self.regs = {0x01: 0x22, 0x02: 0x18, 0x03: 0x00, 0x09: 0x00, 0x31: 0xF7, 0x32: 0x1F, 0x33: 0x8E, 0x37: 0x15, 0x100: 0xF0,
                     **{int(k[1:], 16): v for k, v in regs.items()}}
        self.fed, self.low, self.kept = True, 0x10, 0x18  # reg 0x32's bits 3 and 4: set once the motor has run
        self.seen = []       # reg 0x101 by the loader's sensor, for a holder being moved by hand

    def read_interrupt(self, timeout_ms): return 0x08

    def read_reg(self, reg, brequest=0):
        self.now += 0.0003
        if reg != 0x101:
            return self.regs.get(reg, 0)
        running = self.motor_until is not None and self.now < self.motor_until
        if self.motor_until is not None and not running:
            self.motor_until = None
            self.fed = self.regs[0x02] == 0x18
        home = not self.regs[0x32] & 0x02
        by_hand = self.seen.pop(0) if self.seen and not home else None
        seen = not self.away or running and self.regs[0x02] == 0x1C if by_hand is None else by_hand
        return 0xC0 | self.low | (0x08 if seen else 0) | (0x01 if running else 0) | (0x20 if self.fed else 0)

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        self.sent.append((value, index, bytes(data)))
        if value != 0x83:
            return
        for reg, v in zip(data[::2], data[1::2]):
            if reg == 0x0F:
                assert allow_motor_start
                self.feeds, self.motor_until, self.fed = self.feeds + 1, self.now + 1.0, False
                if self.regs[0x02] == 0x18:
                    if self.slips:
                        self.slips -= 1
                    else:
                        self.away = True
                else:
                    self.away = False
            else:
                self.regs[reg] = v & 0x07 | self.kept if reg == 0x32 else (0xF7 if v & 0x80 else 0x77) if reg == 0x31 else v
                if reg == 0x02 and not v & 0x10:  # the motor stop
                    self.fed = False


class RollersMiss(unittest.TestCase):
    """What an owner's 135i showed on 2026-12-21, on made-up scanners: a load asked for again has not run on a real one."""

    def run_(self, io, d, steps="load,quit,start"):
        return of135i.Run(io, Path(d), io.sleep, io.clock, say=lambda text: None, environ={models.TRIAL_VARIABLE: steps})

    def test_a_holder_not_taken_is_loaded_again(self):
        with tempfile.TemporaryDirectory() as d:
            io = Slot(slips=2)
            for _ in range(2):
                with self.assertRaises(of135i.Stopped) as e:
                    self.run_(io, d).load(1)
                self.assertIn("rollers did not take", str(e.exception))
                self.assertEqual(e.exception.report["stage_after"], "not taken in")
                self.assertEqual((io.regs[0x02], io.regs[0x32]), (0x08, 0x1D))     # as the owner's logs have it
            r = self.run_(io, d).load(1)
            self.assertEqual((r["stage_after"], io.feeds), ("loaded", 4))          # two that slipped, in and back

    def test_after_a_scan_as_well(self):
        """The load after a scan and its eject (load.Reload135i), whole or stopped: the rollers miss once."""
        for low, before, after in ((0x10, 0xF8, 0xD8), (0x00, 0xE8, 0xC8)):
            with self.subTest(low=low), tempfile.TemporaryDirectory() as d:
                io = Slot(slips=1, r32=0x9F, r7d=0x00, r7e=0x36, r7f=0xB0)
                io.low, io.kept = low, 0x98
                self.assertEqual(of135i.stage(of135i.read_state(io))[0], "ejected")
                with self.assertRaises(of135i.Stopped) as e:
                    self.run_(io, d, "load,reload").load(1)
                self.assertIn("rollers did not take", str(e.exception))
                self.assertEqual(e.exception.report["stage_after"], "not taken in")
                send = io.control_out
                def moves(value, index, data, **allow):                            # bit 3 reads clear behind a load that went through
                    if value == 0x83 and 0x0F in data[::2] and io.away:
                        io.kept = 0x90
                        io.regs[0x32] = io.regs[0x32] & ~0x08
                    send(value, index, data, **allow)
                io.control_out = moves
                r = self.run_(io, d, "load,reload").load(1)
                self.assertEqual((r["stage_after"], io.feeds), ("loaded", 3))
                self.assertEqual((io.read_reg(0x32), io.read_reg(0x101)), (0x95, after))
                self.assertTrue(of135i.loaded_again(of135i.read_state(io)))
                self.assertEqual(io.regs[0x7E] << 8 | io.regs[0x7F], 14000)

    def test_a_wait_that_runs_out_after_a_load_that_missed(self):
        """After a scan and its eject: the loader's sensor is selected, nobody pushes; the next load starts from there."""
        for low in (0x10, 0x00):
            with self.subTest(low=low), tempfile.TemporaryDirectory() as d:
                io = Slot(slips=1, r32=0x9F, r7d=0x00, r7e=0x36, r7f=0xB0)
                io.low, io.kept = low, 0x98
                with self.assertRaises(of135i.Stopped):
                    self.run_(io, d, "load,reload").load(1)
                for _ in range(2):
                    with self.assertRaises(of135i.Stopped) as e:
                        self.run_(io, d, "load,reload").load(1, wait=lambda io, seconds, found=None: False)
                    self.assertIn("no insert signal", str(e.exception))
                    self.assertEqual((e.exception.report["stage_after"], io.regs[0x32] & 0x02), ("not taken in", 0x02))
                out = {**of135i.read_state(io), "032": io.regs[0x32] & ~0x04, "101": io.read_reg(0x101) & ~0x08}  # and with the holder taken out
                self.assertEqual(of135i.stage(out)[0], "not taken in")
                r = self.run_(io, d, "load,reload").load(1)
                self.assertEqual(io.feeds, 3)
                self.assertEqual(r["stopped"], None)

    def test_a_start_puts_the_line_period_back(self):
        """By it the state after a scan at 7200 dpi and its eject is told from a start's (load.on_scan_clock)."""
        regs = dict(models.OF135I.profile.base_regs)
        self.assertEqual((regs[0x7D], regs[0x7E], regs[0x7F]), (0x00, 0x75, 0x30))

    def test_a_holder_still_being_pushed_is_waited_for(self):
        with tempfile.TemporaryDirectory() as d:
            io = Slot()
            read, waiting = io.read_reg, [20]
            def moved(reg, rq=0):                                                 # 32 = 1b, 100 = 70, 101 = f0 for a moment
                if reg == 0x101 and waiting[0] and io.now > 0.4:
                    waiting[0] -= 1
                    return 0xF0
                return read(reg, rq)
            io.read_reg = moved
            self.assertEqual(self.run_(io, d).load(1)["stage_after"], "loaded")
            self.assertEqual(waiting[0], 0)

    def test_a_holder_taken_out_before_the_load_is_waited_for(self):
        with tempfile.TemporaryDirectory() as d:
            io = Slot(r31=0xFF, r32=0x1B, r100=0x70)
            out = [6]
            read = io.read_reg
            def moved(reg, rq=0):
                if reg == 0x101 and out[0]:
                    out[0] -= 1
                    if not out[0]:
                        io.regs.update({0x31: 0xF7, 0x32: 0x1F, 0x100: 0xF0})
                    return 0xF0
                return read(reg, rq)
            io.read_reg = moved
            self.assertEqual(self.run_(io, d).load(1)["stage_after"], "loaded")

    def test_the_tester_starts_each_step_where_the_driver_does(self):
        from tools.tester import drive
        for step, stages in of135i.STARTS_FROM.items():
            self.assertEqual(drive.STARTS_FROM[step], stages, step)
            self.assertLessEqual(set(stages), set(drive.STAGES))

    def test_the_quit_after_an_eject_moves_nothing(self):
        for out in (False, True):
            with self.subTest(out=out), tempfile.TemporaryDirectory() as d:
                io = Slot(r32=0x9B if out else 0x9F, r31=0xF7)
                io.away = out
                if out:                                                           # the home sensor's bit is set with none
                    io.read_reg = lambda reg, rq=0, read=io.read_reg: 0xF8 if reg == 0x101 and not io.regs[0x32] & 2 else read(reg, rq)
                self.assertEqual(of135i.stage(of135i.read_state(io))[0], "ejected")
                r = self.run_(io, d).quit()
                self.assertEqual((io.feeds, io.regs[0x31], r["stage_after"]), (0, 0x77, "warm" if out else "warm, holder"))

    def test_the_start_from_the_two_new_states(self):
        """Closed after a stopped scan (e8), and a holder put back into a closed scanner (d8)."""
        for low, fed, reg32 in ((0x00, True, 0x9F), (0x10, False, 0x07)):
            with self.subTest(reg32=reg32), tempfile.TemporaryDirectory() as d:
                io = Slot(r31=0x77, r32=reg32)
                io.low, io.fed, io.kept = low, fed, reg32 & 0x18
                send = io.control_out
                def table(value, index, data, **allow):                            # the start's table clears what the session left
                    send(value, index, data, **allow)
                    if value == 0x83 and 0x01 in data[::2]:
                        io.low, io.fed = 0x10, False
                io.control_out = table
                io.slips = 1                                                       # the start-up move goes outwards: nothing is taken in
                r = self.run_(io, d).start()
                self.assertEqual((r["kind"], io.feeds), ("warm, holder", 1))

    def test_an_open_session_is_not_started(self):
        with self.assertRaises(ValueError):
            of135i.start_seq.start_kind_135i(0, 0x15, 0xD8, 0xF7)
        with self.assertRaises(ValueError):
            of135i.start_seq.start_kind_135i(0, 0x15, 0xD8)


class CommandLine(unittest.TestCase):
    def io(self, regs):
        return SimpleNamespace(model=models.OF135I, read_gpio=lambda rq: regs["gpio"], read_reg=lambda reg, rq: regs.get("%03x" % reg, 0))

    def test_stage_only_reads(self):
        said = []
        self.assertEqual(of135i.command(self.io(LOADED), SimpleNamespace(cmd="stage"), say=said.append), 0)
        self.assertEqual(said[-1], "stage: loaded")

    @locked
    def test_what_is_not_written_and_what_is_not_tried(self):
        said = []
        self.assertEqual(of135i.command(self.io(LOADED), SimpleNamespace(cmd="prescan"), say=said.append), 7)
        self.assertIn("not written for an OpticFilm 135i", said[-1])
        with tempfile.TemporaryDirectory() as d:  # no trial named in the environment: nothing is sent
            for cmd in ("start", "load", "scan", "eject", "quit", "session"):
                said.clear()
                self.assertEqual(of135i.command(self.io(LOADED), SimpleNamespace(cmd=cmd, out=Path(d) / "run"), say=said.append), 7)
                self.assertIn("has not run on one yet", said[0])
            self.assertFalse((Path(d) / "run").exists())


class Log(unittest.TestCase):
    def test_lines_read_back_as_a_recording(self):
        class Io:
            model = models.OF135I
            step = None

            def control_in(self, value, index, length, brequest=0xA0):
                return b"\xd8\x55"

            def read_gpio(self, brequest=0x0C):
                return 0

            def read_interrupt(self, timeout_ms):
                return 0x08

            def control_out(self, value, index, data, **allow):
                if data == b"\x0f\x01" and not allow.get("allow_motor_start"):
                    raise usbio.MotionRefused("no")

            def bulk_out(self, data):
                pass

            def bulk_in(self, length, *timeout):
                return bytes(length)

        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "run.log"
            io = runlog.Logged(Io(), path, clock=iter(range(100)).__next__)
            io.step = "start"
            io.read_gpio(0xA0)
            io.control_in(0x18E, 0x0122, 2)
            io.control_out(0x83, 0, bytes([0x03, 0x00]))
            io.bulk_out(bytes(512))
            io.bulk_in(3072)
            io.read_interrupt(500)
            with self.assertRaises(usbio.MotionRefused):
                io.control_out(0x83, 0, bytes([0x0F, 0x01]))
            io.close()
            self.assertEqual([item[1:] for item in trace_io.load(path)], [
                ("IN", 0x8A, 0x26FE, b"\x00"), ("IN", 0x18E, 0x0122, b"\xd8\x55"), ("OUT", 0x83, 0, b"\x03\x00"),
                ("BULKOUT", 512), ("BULKIN", 3072)])
            self.assertEqual(len(interrupts(path)), 1)
            text = path.read_text()
            self.assertIn("NOTE failed: write val=0083 idx=0000 data=0f01: MotionRefused", text)
            self.assertNotIn("data=0f01\n", text.replace("NOTE failed: write val=0083 idx=0000 data=0f01", ""))


if __name__ == "__main__":
    unittest.main()
