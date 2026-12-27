"""The scan of an OpticFilm 8300i (optiscan/plustek/model8200i/of8200i.py, `OF8300I`) against the numbers of an owner's logs (tests/models/of8300i.json:
registers, front-end codes and motor tables at every motor start, the start-up block, levels; no picture data), and its
driver (optiscan/plustek/model8200i/driver8200i.py) on the made-up scanner of test_driver8200i. The logs are not in the repository: the one test that reads
them is skipped where they are not. No real scanner is needed; what ran on one: docs/plan.md, 5.3."""

import argparse
import json
import re
import struct
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import usb.core

from optiscan.plustek import models
from optiscan.plustek.chip import shading
from optiscan.plustek.chip.sequence import START, Bulk
from optiscan.plustek.model135i.of135i import Refused, Stopped
from optiscan.plustek.model8200i import driver8200i as d, of8200i as m
from tests.helpers.locked import locked
from tests.models.test_driver8200i import FakeScanner

OF = m.OF8300I
SAID = json.loads((Path(__file__).parent / "of8300i.json").read_text())
LOGS = Path(__file__).resolve().parents[2] / "local/owners/8300i-frivility/optiscan-8300i-data-20261220-231948"
ALL = {models.TRIAL_VARIABLE: "8300i-start,8300i-scan,8300i-infrared"}
MOTOR = (0x1000C000, 0x10010000, 0x10000000, 0x10004000, 0x10008000)
LINES = 40


def registers(text: str) -> dict:
    return {int(pair[:3], 16): int(pair[4:], 16) for pair in text.split()}


class Chip:
    """The registers, codes and motor tables a list of transfers leaves, noted at each start of the motor."""

    def __init__(self):
        self.regs, self.codes, self.tables, self.starts, self.wrote, self.at = {0x37: 0xC0}, {}, {}, [], {}, None
        self.code = {0x51: 0, 0x5D: 0, 0x5E: 0}

    def control(self, value: int, data: bytes) -> None:
        if value == 0x82:
            self.at = int.from_bytes(data[:4], "little")
        elif value & 0xFF == 0x83:
            for reg, v in zip(data[::2], data[1::2]):
                reg |= value & 0x100
                if reg in self.code:
                    self.code[reg] = v
                    if reg == 0x5E:
                        self.codes[self.code[0x51]] = self.code[0x5D] << 8 | v
                elif reg == 0x0F and v:
                    self.starts.append((dict(self.regs), dict(self.codes), dict(self.tables)))
                else:
                    self.regs[reg] = v
                    self.wrote.setdefault(reg, set()).add(v)

    def bulk(self, data: bytes) -> None:
        if self.at in MOTOR:
            self.tables[self.at] = struct.unpack("<%dH" % (len(data) // 2), data)

    def send(self, ops) -> "Chip":
        for op in ops:
            if isinstance(op, m.Change):
                self.regs[op.reg] = self.regs[op.reg] & ~op.off | op.on
            elif isinstance(op, Bulk):
                self.bulk(op.data)
            elif hasattr(op, "value"):
                self.control(op.value, op.data)
        return self


def calibration(scan: dict, window: m.Window) -> m.Calibration:
    """The codes the owner's program worked out, from what it wrote."""
    cal, codes = d.first_calibration(window, scan["infrared"])._replace(pass_gains=None), [s["codes"] for s in scan["starts"]]
    if len(codes) < 10:
        return cal
    return cal._replace(pre_offsets=codes[2][5:], gains=codes[3][2:5], dark_offsets=codes[5][5:], white_offsets=codes[6][5:])


def said(ops) -> list:
    """Transfers as the fixture has them, neighbouring register writes put together: the logs and VueScan cut them differently."""
    out = []
    for op in ops:
        if isinstance(op, str):
            pass
        elif isinstance(op, Bulk):
            op = "curve %d" % struct.unpack("<H", op.data[-2:]) if len(op.data) == 512 else "bulk " + op.data.hex()
        elif hasattr(op, "value"):
            op = "%02x %04x %04x %s" % (OF.requests[0 if op.value & 0xFF in (0x82, 0x83) else 1], op.value, op.index, op.data.hex())
        else:
            continue
        if out and op.startswith("04 0083") and out[-1].startswith("04 0083"):
            out[-1] += op[13:]
        else:
            out.append(op)
    return out


class AgainstTheLogs(unittest.TestCase):
    def test_every_motor_start(self):
        """Registers, codes and tables of every scan on record. Ours is kept in one place: the infrared pass goes through
        the chip's shading (reg 0x01 = 23), as VueScan's on an 8200i; the logs have 03 and flatten the lines afterwards."""
        self.assertEqual({(s["dpi"], s["exposure"], s["infrared"]) for s in SAID["scans"]},
                         {(1200, 1, False), (3600, 1, False), (1200, 1, True), (3600, 1, True), (3600, 4, False), (1200, 4, False)})
        for scan in SAID["scans"]:
            window = m.placed(OF.windows[scan["dpi"]], scan["exposure"], OF)
            ours = Chip().send(m.scan(window, calibration(scan, window), scan["exposure"], scan["infrared"], OF)).starts
            self.assertEqual(len(ours), 10)
            theirs = {}
            for start, (regs, codes, tables) in zip(scan["starts"], ours[-len(scan["starts"]):]):
                with self.subTest(scan["log"], infrared=scan["infrared"], start=start["what"]):
                    theirs.update(registers(start["changed"]))
                    want = dict(theirs)
                    self.assertEqual(regs.pop(0x37) & 0x04, want.pop(0x37) & 0x04)  # the other bits are the chip's own
                    if scan["infrared"] and start["what"] == "the pass":
                        self.assertEqual((regs.pop(0x01), want.pop(0x01)), (0x23, 0x03))
                    self.assertEqual({k: v for k, v in regs.items() if want.get(k) != v}, {})
                    self.assertEqual({k: v for k, v in want.items() if regs.get(k) != v}, {})
                    if len(scan["starts"]) == 10:
                        self.assertEqual([codes[i] for i in range(8)], start["codes"])
                    self.assertEqual({"%08x" % at: list(curve) for at, curve in tables.items()},
                                     {at: SAID["curves"][str(last)] for at, last in start["tables"].items()})

    def test_the_start(self):
        ours = said(m.power_on(OF))
        self.assertEqual(ours[-1], "04 0083 0000 03100300")  # the lamp off: the logs leave it on, every scan of ours begins with it
        self.assertEqual(ours[:-1], said(SAID["start"][:-1]))
        self.assertEqual(SAID["start"][-1], "04 0083 0000 0330")

    def test_the_start_again_before_a_scan(self):
        ours, theirs = said(m.set_up(True, OF)), said(SAID["again"])
        self.assertEqual(ours[: len(theirs) - 1], theirs[:-1])
        self.assertEqual(ours[len(theirs) - 1][: len(theirs[-1])], theirs[-1])

    def test_no_value_the_scanner_was_never_sent(self):
        """Reg 0x03 = 10 and 00 are the end of a pass in the logs, reg 0x37 is written back as it reads."""
        chip = Chip()
        logs = {(s["dpi"], s["infrared"], s["exposure"]) for s in SAID["scans"]}
        self.assertEqual(OF.recorded - logs, {(1200, False, 2)})  # our own pass, on an owner's scanner
        for dpi, infrared, exposure in sorted(logs):
            window = m.placed(OF.windows[dpi], exposure, OF)
            chip.send(m.power_on(OF) + m.scan(window, d.first_calibration(window, infrared)._replace(pass_gains=None), exposure, infrared, OF)
                      + m.pass_end(infrared, stopped=True, of=OF))
        known = {int(reg, 16): {int(v, 16) for v in values.split()} for reg, values in SAID["written"].items()}
        self.assertEqual({"%03x" % reg: sorted(values - known.get(reg, set())) for reg, values in chip.wrote.items()
                          if values - known.get(reg, set())}, {})

    def test_the_codes_come_out_near_theirs(self):
        """From the same lines. Their program has rules of its own; ours are VueScan's, as on the 8200i."""
        for scan in SAID["scans"]:
            if "levels" not in scan:
                continue
            flat, levels, codes = lambda level: [tuple(level)] * 64, scan["levels"], [s["codes"] for s in scan["starts"]]
            signed = lambda registers_: [m.afe.register_offset(v) for v in registers_]  # noqa: E731
            with self.subTest(scan["log"], infrared=scan["infrared"]):
                offsets, spans = m.zero_offsets(*map(flat, levels["black"]))
                self.assertGreater(min(spans), 2000)
                for ours, theirs in zip(offsets, signed(codes[2][5:])):
                    self.assertAlmostEqual(ours, theirs, delta=5)
                for ours, theirs in zip(m.gain_codes(flat(levels["white"])), codes[3][2:5]):
                    self.assertAlmostEqual(ours, theirs, delta=3)
                if not scan["infrared"]:
                    dark, _ = m.film_offsets(*m.zero_offsets(*map(flat, levels["black with the gains"])))
                    for ours, theirs in zip(dark, signed(codes[5][5:])):
                        self.assertAlmostEqual(ours, theirs, delta=3)

    @unittest.skipUnless(LOGS.exists(), "the 8300i owner's logs are not here")
    def test_the_numbers_are_the_logs(self):
        for scan in SAID["scans"]:
            chip, times = Chip(), []
            log = LOGS / (scan["log"] + ".log")
            with open(str(log) + ".bulk", "rb") as raw:
                for text in log.read_text().splitlines():
                    got = re.match(r"t=([\d.]+) (CTL|BULK) OUT (.*)", text)
                    if not got:
                        continue
                    f = dict(re.findall(r"(\w+)=(\S*)", got[3]))
                    if got[2] == "CTL":
                        chip.control(int(f["val"], 16), bytes.fromhex(f["data"]))
                        times += [round(float(got[1]), 3)] * (len(chip.starts) - len(times))
                    elif chip.at in MOTOR:
                        raw.seek(int(f["off"]))
                        chip.bulk(raw.read(int(f["len"])))
            theirs = {}
            for start in scan["starts"]:
                regs, codes, tables = chip.starts[times.index(start["t"])]
                theirs.update(registers(start["changed"]))
                self.assertEqual({k: v for k, v in regs.items() if theirs.get(k, v) != v}, {}, (scan["log"], start["what"]))
                self.assertEqual({at: list(c) for at, c in tables.items()}, {at: SAID["curves"][str(c[-1])] for at, c in tables.items()})


class ItsOwnRules(unittest.TestCase):
    def test_windows_of_the_other_resolutions(self):
        """600 and 7200 ran in no log: reg 0x2b, the ramp and the feed by the rules of 1200 and 3600."""
        got = {}
        for dpi, window in OF.windows.items():
            window = m.placed(window, 1, OF)
            starts = Chip().send(m.scan(window, d.first_calibration(window, False)._replace(pass_gains=None), 1, False, OF)).starts
            got[dpi] = window.feed, starts[6][0][0x2B], starts[9][0][0x2B], starts[9][0][0xA5], starts[9][0][0x1D]
        self.assertEqual(got, {600: (13040, 0x03, 0x06, 0x59, 0x80),
                               1200: (13112, 0x06, 0x07, 0x12, 0x80), 3600: (13126, 0x10, 0x10, 0x03, 0x80), 7200: (13128, 0x26, 0x1F, 0x02, 0x81)})

    def test_every_exposure_stays_inside_the_travel(self):
        self.assertEqual([m.longest_exposure(dpi, OF) for dpi in OF.windows], [8, 8, 8, 4.3])
        for dpi, window in OF.windows.items():
            for exposure in (1, 1.3, 1.8, 2, 4, m.longest_exposure(dpi, OF)):
                m.check(m.placed(window, exposure, OF), exposure, OF)
                self.assertLessEqual(max(m.scan_table(window, exposure, OF)), 0xFFFF)
                self.assertEqual(m.line_period(exposure, OF) % OF.period_step, 0)

    def test_the_pass_is_read_by_whole_lines(self):
        for dpi, window in OF.windows.items():
            reads = [op.length for op in m.image_pass(window, 1, False, OF) if isinstance(op, m.BulkIn)]
            self.assertEqual(sum(reads), window.lines * window.line_bytes)
            self.assertEqual({n % window.line_bytes for n in reads}, {0})
            self.assertLessEqual(max(reads), 61440 if dpi < 7200 else window.line_bytes)
        self.assertEqual([op.length for op in m.image_pass(OF.windows[1200], 1, False, OF) if isinstance(op, m.BulkIn)], [51840] * 241 + [41472])

    def test_the_set_up_heads_every_scan(self):
        """A line after a pass without it left this owner's chip hanging (12-standing.log, reg 0x101 = c9)."""
        for of in m.PROFILES.values():
            for dpi, window in of.windows.items():
                for infrared in (False, True):
                    head = m.set_up(infrared, of)
                    ops = m.scan(window, d.first_calibration(window, infrared), 1, infrared, of)
                    self.assertEqual(ops[: len(head)], head)
                    self.assertGreater(len(head), 25)

    def test_nothing_moves_before_the_white_lines(self):
        window = OF.windows[1200]
        starts = Chip().send(m.scan(window, d.first_calibration(window, False)._replace(pass_gains=None), 1, False, OF)).starts
        self.assertEqual([regs[0x02] for regs, _, _ in starts], [0] * 6 + [0x30, 0x18, 0x18, 0x30])

    def test_shading_tables_are_sent_as_long_as_announced(self):
        for dpi, sizes in ((1200, [21064]), (3600, [61440, 1752])):  # 04-1200.log 1.9 s, 09-3600.log 2.616 s
            ops = m._upload(shading.pack([(0, 0x2000)] * OF.windows[dpi].pixels * 3)[0], OF)
            self.assertEqual([len(op.data) for op in ops if isinstance(op, Bulk)], sizes)
            self.assertEqual(int.from_bytes(ops[0].data[4:], "little"), sum(sizes))


class Fake8300i(FakeScanner):
    """The 8300i: a tick and requests of its own, the reference's 04 in the control read, reads it may not answer."""

    model = models.OF8300I

    def __init__(self, started=False, says="control", answers=True):
        super().__init__()
        self.says, self.answers, self.hangs, self.requests, self.asked = says, answers, False, set(), []
        if started:
            sender = d.Sender(self, self.sleep, self.clock)
            for op in m.power_on(OF):
                sender.send(op)
            self.sent.clear()
            self.asked.clear()

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False, brequest=0xA0):
        self.requests.add((value & 0xFF, brequest))
        super().control_out(value, index, data, allow_motor_start, allow_scan_start)

    def _start(self):
        super()._start()
        if self.hangs and not self.regs[0x02]:
            self.run, self.bytes_due = ("hang", self.now, self.at, self.at, 0.0), 0

    def status(self):
        return super().status() & ~(0x20 if self.run and self.run[0] == "hang" else 0)

    def read_reg(self, reg, brequest=0):
        self.requests.add((0x8E, brequest))
        return super().read_reg(reg, brequest)

    def read_gpio(self, brequest=0):
        if not self.answers:
            raise usb.core.USBError("pipe")
        return 0x37

    def read_interrupt(self, timeout_ms):
        if self.says == "interrupt":
            return super().read_interrupt(timeout_ms)
        self._pass(timeout_ms / 1000)

    def control_in(self, value, index, length, brequest=0):
        self._pass(0.0005)
        self.asked.append((self.now, index, len(self.sent)))
        if index == 0x18 and not self.answers:
            raise usb.core.USBError("pipe")
        if index != 0x21 or self.says != "control" or not self.signals or self.signals[0][0] > self.now:
            return b"\x00"
        self.signals = [s for s in self.signals if s[0] > self.now]   # it holds one byte: two ways home, one 04 (07-1200-infrared.log 12.906 s)
        return b"\x04"


class OnAMadeUpScanner(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        short = {dpi: w._replace(lines=LINES) for dpi, w in OF.windows.items()}
        self.enterContext(mock.patch.dict(OF.windows, short))

    def drive(self, io, environ=ALL, **more):
        return d.Run(io, self.out, io.sleep, io.clock, environ, **more)

    def test_start(self):
        for answers in (True, False):
            io = Fake8300i(answers=answers)
            if answers:
                io.dev = mock.Mock(bcdDevice=0x100, serial_number="20990101")   # any version will do
            self.assertEqual(d.start_step(d.read_state(io)), ("8300i-start", ""))
            r = self.drive(io).start()
            self.assertEqual((r["step"], r["stage_after"]), ("8300i-start", "ready"))
            self.assertNotIn(bytes(START.data), [op[2] for op in io.sent if op[0] == 0x83])
            self.assertEqual("gpio" in r["before"], answers)
            self.assertIn("firmware 0100 20990101" if answers else "firmware not read", (self.out / r["log"]).read_text())
            self.assertLessEqual(io.requests, {(0x82, 4), (0x83, 4), (0x8C, 0x0C), (0x8E, 4)})
            with self.assertRaises(Refused):   # started: there is no recorded start for it
                self.drive(io).start()

    def test_scans(self):
        io = Fake8300i(started=True)
        for infrared, exposure, dpi in ((False, 1, 1200), (True, 1, 1200), (False, 4, 1200), (False, 1, 3600)):
            with self.subTest(infrared=infrared, exposure=exposure, dpi=dpi):
                r = self.drive(io).scan(dpi, infrared, exposure=exposure)
                self.assertEqual((r["step"], r["lines"], r["stage_after"]), ("8300i-infrared" if infrared else "8300i-scan", LINES, "ready"))
                line = OF.windows[dpi].line_bytes
                self.assertEqual((self.out / "pass.raw").stat().st_size, LINES * line)
                self.assertEqual((self.out / "lines-7.bin").stat().st_size, 128 * line)   # the white lines, with the pass's reg 0x02
                said_ = json.loads((self.out / "pass.json").read_text())
                self.assertEqual((said_["model"], said_["blocks"], said_["pass_gains"]), ("OpticFilm 8300i", 7, None))
                self.assertEqual(r["not_recorded"], "")
                self.assertFalse(io.lamp or io.regs[0x37] & 4)
        self.assertLessEqual(io.requests, {(0x82, 4), (0x83, 4), (0x8C, 0x0C), (0x8E, 4)})   # and never 8d

    def test_reads_it_was_never_asked_are_not_judged(self):
        io = Fake8300i(started=True, answers=False)
        self.assertEqual(self.drive(io).scan(1200)["stage_after"], "ready")
        self.assertEqual([index for _, index, _ in io.asked].count(0x18), 3)   # the state before, one upload and no more, the state after

    def test_the_reference_by_either_way(self):
        for says in ("control", "interrupt"):
            with self.subTest(says):
                io = Fake8300i(started=True, says=says)   # the carriage's way home from the white lines left a 04 to take off first
                self.assertEqual(self.drive(io).scan(1200)["stage_after"], "ready")
        io = Fake8300i(started=True)
        self.drive(io).scan(1200)
        start = [i for i, op in enumerate(io.sent) if op[0] == 0x83 and op[2] == bytes(START.data)][7]
        self.assertEqual([n for _, index, n in io.asked if index == 0x21][0], start)   # one read right before the start

    def test_no_reference(self):
        for says, early in (("nothing", False), ("control", True), ("interrupt", True)):
            with self.subTest(says, early=early):
                io = Fake8300i(started=True, says=says)
                io.early = early
                with self.assertRaises(Stopped) as caught:
                    self.drive(io).scan(1200)
                self.assertIn("too early" if early else "no 04", str(caught.exception))
                self.assertIsNone(io.run)
                self.assertFalse(io.lamp)
                self.assertFalse((self.out / "pass.raw").exists())

    def test_a_stop_falls_between_two_requests(self):
        io, seen = Fake8300i(started=True), []
        r = self.drive(io).scan(3600, progress=seen.append, cancelled=lambda: len(seen) > 4)
        self.assertEqual((r["cancelled"], r["lines"], r["stage_after"]), ("cancelled in the pass", 5, "ready"))
        self.assertFalse((self.out / "pass.raw").exists())
        self.assertNotIn(0x8D, {op[0] for op in io.sent})
        self.assertEqual(self.drive(io).scan(1200)["stage_after"], "ready")

    def test_a_chip_that_hangs(self):
        io = Fake8300i(started=True)
        io.hangs = True
        with self.assertRaises(Stopped) as caught:
            self.drive(io).scan(1200)
        self.assertIn("wait 30 s", str(caught.exception))
        self.assertEqual(caught.exception.report["stage_after"], "moving")
        before = len(io.sent)
        with self.assertRaises(Refused) as refused:
            self.drive(io).start()
        self.assertIn("wait 30 s", str(refused.exception))
        self.assertEqual(len(io.sent), before)

    def test_away_from_home_it_is_switched_off(self):
        """No log shows a way home, and the 8200i's is not sent to it."""
        io = Fake8300i(started=True)
        io.at = 500
        self.assertEqual(d.stage(d.read_state(io))[0], "away")
        step, why = d.start_step(d.read_state(io))
        self.assertIsNone(step)
        self.assertIn("wait 30 s", why)

    @locked
    def test_only_with_its_own_trial(self):
        for environ in ({}, {models.TRIAL_VARIABLE: "8200i-start,8200i-scan,8200i-restart,8200i-home,start,scan"}):
            for work in (lambda run: run.start(), lambda run: run.scan(1200)):
                for io in (Fake8300i(), Fake8300i(started=True)):
                    with self.assertRaises(Refused):
                        work(self.drive(io, environ))
                    self.assertEqual(io.sent, [])

    def test_the_command_line(self):
        io, text = Fake8300i(), []

        def command(cmd, **args):
            text.clear()
            return d.command(io, argparse.Namespace(cmd=cmd, **args), text.append, io.sleep, io.clock)
        with mock.patch.dict("os.environ", ALL):
            self.assertEqual(command("stage"), 0)
            self.assertIn("`start` would send 8300i-start", text)
            given = {"out": self.out}
            self.assertEqual(d.command(io, argparse.Namespace(cmd="scan", dpi=1200, given=given), text.append, io.sleep, io.clock), 7)
            self.assertEqual(command("eject"), 7)
            with mock.patch.object(d, "Path", lambda *a: self.out):
                self.assertEqual(command("start"), 0)
            self.assertEqual(command("scan", dpi=1200, given={**given, "plan": "x"}), 7)
            self.assertIn("--plan", text[0])
            self.assertEqual(command("scan", dpi=1200, given={**given, "exposure": 1.8}), 0)
            self.assertEqual(text[0], "on no recording of an OpticFilm 8300i: exposure 1.8")
            self.assertIn("pass: 100 %", text)


if __name__ == "__main__":
    unittest.main()
