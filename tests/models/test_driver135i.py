"""The editor's driver for a 135i (optiscan/plustek/model135i/driver135i.py) on the model of tests/driver/test_framescan.py: the preview
that leaves the holder at the far end, the frames from there, the files as the editor reads them, the gate and the
log; and on `Unit`, a made-up 135i that is switched on, started, loaded and ejected as well."""

import json
import os
import struct
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from optiscan.film import frames
from optiscan.plustek import driver, models
from optiscan.plustek.chip import moves, session, usbio
from optiscan.plustek.model135i import driver135i, of135i, strip135i
from optiscan.plustek.model135i.driver135i import Driver135i, narrowed, widened
from optiscan.plustek.model8200i import editor8200i
from optiscan.plustek.sequences import framescan, scan
from tests.driver.test_framescan import Model135i
from tests.helpers.locked import locked

TRIAL = {models.TRIAL_VARIABLE: "preview,frames"}
FIRST = "start,load,eject,quit,preview,frames"  # the steps a build for an owner has had so far
ALL = FIRST + ",out,again,reload"


class Scanner(Model135i):
    step = None

    def __init__(self):
        super().__init__()
        self.regs.update({0x37: 0x15, 0x31: 0xF7})

    def control_out(self, value, index, data, **allow):
        if not models.step_allowed(self.model, self.step):  # as usbio.UsbIo refuses
            raise usbio.MotionRefused(models.STEP_REFUSED % (self.model.name, self.step))
        super().control_out(value, index, data, **allow)

    def read_reg(self, reg, brequest=0xA0):
        value = self.control_in(0x8E | (reg & 0x100), (reg & 0xFF) << 8 | 0x22, 2)[0]
        return value | 0x77 if reg == 0x31 else value  # the low bits are inputs: f7 with a holder inside, whatever is written

    def read_gpio(self, brequest=0xA0):
        return 0

    def read_interrupt(self, timeout_ms):
        return None

    def join(self):
        pass


class BothRows(Scanner):
    """The same scanner asked for both rows of the sensor: the shots of its calibration are twice as wide."""

    def __init__(self):
        from tests.models.test_135i import BLACK, BLACK_FF, DARK_LINES, WHITE_LINES

        super().__init__()
        lit, white = (30000,) * 3, (40000, 41000, 42000)
        line = lambda pixels, black, level: b"".join(struct.pack("<HHH", *(black if i < 31 else level)) for i in range(pixels))
        lines = lambda level: struct.pack("<HHH", *level) * (10512 * 128)
        self.image_data = [line(512, BLACK, lit), line(512, BLACK_FF, lit), line(10368, (0, 0, 0), white),
                           line(512, BLACK, lit), line(512, BLACK_FF, lit), lines(DARK_LINES)]
        self.darks, self.white = lines((520, 620, 630)), lines(WHITE_LINES)

    def bulk_in(self, length, timeout_ms=None):
        if not self.image_data and not self.passes and length == 10512 * 128 * 6:
            self.image_data = [self.white if self.regs[0x02] & 0x10 else self.darks]
        return super(Model135i, self).bulk_in(length, timeout_ms)


def made(folder, scanner=None):
    io = (scanner or Scanner)()
    d = Driver135i.over(io, sleep=io.sleep, clock=io.clock)
    d._adopt()
    d.log_dir = Path(folder) / "logs"
    return io, d


class Strip(unittest.TestCase):
    @locked
    def test_preview_stays_then_the_frames_on_the_way_back(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io, d = made(folder)
            self.assertEqual(d.stage()["stage"], "loaded")
            seen = []
            r = d.strip_preview(Path(folder) / "preview", on_data=lambda data: seen.append(len(data)))
            lines = session.pass_lines(300)
            self.assertEqual((r["away"], r["lines"], r["position"]), (True, lines, framescan.far_end()))
            self.assertEqual(Path(r["raw"]).stat().st_size, lines * session.LINE_BYTES)   # 5184 pixels a line
            self.assertEqual(sum(seen), lines * 2 * session.LINE_BYTES)                   # as two rows while it comes
            self.assertTrue(d.strip_open and d.strip_far)
            self.assertFalse(io.status() & 0x08)       # the holder is away from the home sensor
            self.assertEqual(io.passes[0]["lperiod"], 20992)
            self.assertEqual(io.step, None)            # nothing may be written between the calls
            self.assertEqual(io.regs[0x15], 0x80)      # the shutter bit cleared for the wait
            self.assertEqual(d.stage()["stage"], "other")
            said = json.loads((Path(folder) / "preview/pass.json").read_text())
            self.assertEqual(said["table_level"], list(scan.flat(models.OF135I)[1]))   # for app/scanning/scanner.py plan

            frame = {"first_line": d.strip_position, "lines": 5500, "exposure": 3, "here": True, "reverse": True}
            out = Path(folder) / "frames"
            r = d.strip_frames(out, [frame])
            self.assertEqual((r["lines"], r["of_lines"]), (5500, 5500))
            self.assertEqual((out / "frame-1.raw").stat().st_size, 5500 * session.LINE_BYTES)
            self.assertFalse((out / "frame-1-sensor.raw").exists())
            about = json.loads((out / "frame-1.json").read_text())
            self.assertEqual((about["line_pixels"], about["lines"], about["reverse"]), (5184, 5500, True))
            self.assertFalse(d.strip_open)
            self.assertTrue(io.status() & 0x08)        # the chip brought the holder home
            self.assertEqual([p["lperiod"] for p in io.passes], [20992, 42000])
            self.assertEqual(io.moves, [])             # no idle move
            log = next((Path(folder) / "logs").rglob("usb-*-preview.log")).read_text()
            self.assertIn("NOTE step preview", log)
            self.assertIn("NOTE step frames", log)     # the run of the strip is one log
            with self.assertRaises(driver.Refused) as refused:  # the holder home after a run: the next has a step of its own
                d.strip_preview(Path(folder) / "again")
            self.assertEqual((str(refused.exception), refused.exception.kind), (driver135i.ONE_RUN, "state"))

    def test_frames_from_the_home_sensor_and_the_holder_home_without_a_scan(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io, d = made(folder)
            out = Path(folder) / "frames"
            passes = [{"first_line": 3338, "lines": 5549, "exposure": 2, "stay": True}]
            r = d.scan_frames(out, passes, sensor_speed=1, stay=True)
            self.assertEqual((out / "frame-1.raw").stat().st_size, 5549 * session.LINE_BYTES)
            self.assertTrue(d.strip_open)
            self.assertEqual(io.moves, [3338 * 2 - 510])
            d.strip_home()
            self.assertFalse(d.strip_open)
            self.assertTrue(io.status() & 0x08)

    @locked
    def test_frames_at_7200_with_both_rows_of_the_sensor(self):
        passes = [{"first_line": 3338, "lines": 1200, "exposure": 1}, {"first_line": 8714, "lines": 1000, "exposure": 2}]
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: "frames," + driver135i.BOTH_ROWS_STEP}):
            io, d = made(folder, BothRows)
            self.assertEqual(d.limits(), {"dpis": [1800, 3600, 7200], "longest_exposure": 8, "whole_pass": False, "ultra_from_home": True})
            out = Path(folder) / "frames"
            for wrong in ({"dpi": 7200}, {"average": False}, {"dpi": 7200, "average": False, "stay": True}):  # averaged, at 3600, left open
                with self.assertRaises(driver.Refused) as refused:
                    d.scan_frames(out, passes, sensor_speed=1, **wrong)
                self.assertEqual(str(refused.exception), driver135i.NOT_BOTH_ROWS)
            self.assertEqual(io.written, [])
            r = d.scan_frames(out, passes, sensor_speed=1, average=False, dpi=7200)
            self.assertEqual((r["lines"], r["of_lines"], r["line_bytes"]), (2200, 2200, 2 * session.LINE_BYTES))
            for n, p in enumerate(passes, 1):
                self.assertEqual((out / f"frame-{n}.raw").stat().st_size, p["lines"] * 2 * session.LINE_BYTES)
                self.assertFalse((out / f"frame-{n}-sensor.raw").exists())
                self.assertEqual(json.loads((out / f"frame-{n}.json").read_text()),
                                 {"line_pixels": 10368, "lines": p["lines"], "row_distance": 4, "dpi": 7200})
            about = json.loads((out / "passes.json").read_text())
            self.assertEqual((about["dpi"], about["sensor_speed"], about["averaged"]), (7200, 1, False))
            # the vendor's line of 7200: both rows (regs 0x18 and 0x32), 10512 pixels, a line of two periods in the pass
            writes = lambda reg: [v for at, v in io.written if at == reg]
            self.assertEqual((writes(0x18), writes(0x1D)[-2:]), ([0x10], [0x01, 0x01]))
            self.assertEqual({s["width"] for s in io.still if s["lines"] == 128}, {10512})
            self.assertEqual([len(table) for table in io.shading], [128512] * 3)   # one table for both rows, per exposure
            # the line period is the exposure's; the holder goes half a line of 3600 a line, from a fast move each time
            self.assertEqual([(p["lines"], p["lperiod"]) for p in io.passes], [(1200, 14000), (1000, 28000)])
            self.assertEqual(io.moves, [3338 * 2 - 510, 8714 * 2 - 510])
            self.assertTrue(io.status() & 0x08)
            self.assertFalse(d.strip_open)
            self.assertIn("NOTE step frames", next((Path(folder) / "logs").rglob("usb-*-frames.log")).read_text())

    def test_the_rows_are_brought_to_the_same_line(self):
        self.assertNotIn(driver135i.BOTH_ROWS_STEP, models.PROVEN[models.OF135I.product_id])  # for a trial build only
        with tempfile.TemporaryDirectory() as folder:
            sensor = np.zeros((40, 2 * 5184, 3), "<u2")
            sensor[:, 0::2] = np.arange(40)[:, None, None] + 4   # the even pixels see a place 4 lines earlier
            sensor[:, 1::2] = np.arange(40)[:, None, None]
            source = Path(folder) / "frame-1-sensor.raw"
            source.write_bytes(sensor.tobytes())
            (Path(folder) / "passes.json").write_text(json.dumps({"dpi": 7200, "sensor_speed": 1, "averaged": False, "widened": True,
                                                                  "passes": [{"exposure": 1}], "whole": [1]}))
            self.assertEqual(driver.develop_whole(Path(folder)), [1])   # as after a run cut short
            lines = np.fromfile(Path(folder) / "frame-1.raw", "<u2").reshape(40, 2 * 5184, 3)
            self.assertTrue((lines[4:, 0::2] == lines[4:, 1::2]).all())
            self.assertFalse(source.exists())
            self.assertEqual(driver135i.both(bytes(10512 * 6 * 2), 10512), bytes(10368 * 6 * 2))

    @locked
    def test_nothing_without_the_trial_and_what_is_not_written(self):
        with tempfile.TemporaryDirectory() as folder:
            io, d = made(folder)
            for call in (lambda: d.strip_preview(Path(folder) / "p"), lambda: d.start(), lambda: d.quit(), lambda: d.eject(),
                         lambda: d.load(1), lambda: d.scan_frames(Path(folder) / "f", [{"first_line": 3338, "lines": 500, "exposure": 2}])):
                with self.assertRaises(driver.Refused) as refused:
                    call()
                self.assertEqual(refused.exception.kind, "model")
            with mock.patch.dict(os.environ, TRIAL):
                for call in (lambda: d.scan(Path(folder) / "s"), lambda: d.out_move(), lambda: d.load(1, after_eject=True),
                             lambda: d.strip_frames(Path(folder) / "f", [], average=False),
                             lambda: d.scan_frames(Path(folder) / "f", [{"first_line": 3338, "lines": 500, "exposure": 2}], dpi=7200),
                             # both rows at 7200: a step of its own, in no build but one made for its trial
                             lambda: d.scan_frames(Path(folder) / "f", [{"first_line": 3338, "lines": 500, "exposure": 2}], dpi=7200, average=False)):
                    with self.assertRaises(driver.Refused):
                        call()
            self.assertEqual(io.written, [])
            self.assertFalse(Path(folder, "p").exists())

    def test_the_driver_of_a_135i_is_made_on_connect(self):
        io = Scanner()
        d = driver.Driver(open_io=lambda: io, app_running=lambda: False)
        with mock.patch.object(driver, "collect", lambda io, rq: {}):
            d.connect()
        self.assertIsInstance(d, Driver135i)
        self.assertEqual(d.stage()["stage"], "loaded")

    def test_lines_widened_and_narrowed(self):
        line = np.arange(5256 * 3, dtype="<u2").reshape(1, 5256, 3)
        wide = np.frombuffer(widened(line.tobytes(), 5256), dtype="<u2").reshape(1, 10368, 3)
        self.assertTrue((wide[:, ::2] == line[:, :5184]).all() and (wide[:, 1::2] == line[:, :5184]).all())
        with tempfile.TemporaryDirectory() as folder:
            source = Path(folder) / "sensor.raw"
            source.write_bytes(wide.tobytes() * 3)
            path = narrowed(source, Path(folder) / "frame-1.raw", {"dpi": 3600})
            self.assertEqual(path.read_bytes(), line[:, :5184].tobytes() * 3)


class AStoppedScan(unittest.TestCase):
    """A whole scan of optiscan/plustek/model135i/of135i.py ended in its pass, on the model: as the vendor's program ends one
    (tests/models/test_135i.py, AStopInAPass). Ran on an owner's 135i 2026-12-21."""

    def scan(self, folder, **how):
        io = Scanner()
        run = of135i.Run(io, Path(folder), io.sleep, io.clock, say=lambda text: None, environ={models.TRIAL_VARIABLE: "scan,quit"})
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: "scan,quit"}):
            return io, run.scan(3600, **how)

    def test_ended_on_purpose(self):
        with tempfile.TemporaryDirectory() as folder:
            io, r = self.scan(folder, stop_at=0.25)
            self.assertEqual((r["cancelled"], r["stopped"]), ("ended on purpose", None))
            self.assertTrue(36219 / 4 <= r["lines"] < 36219 / 4 + 100)
            self.assertEqual((Path(folder) / "pass.raw").stat().st_size, r["lines"] * 5256 * 6)
            self.assertEqual(json.loads((Path(folder) / "pass.json").read_text())["lines"], r["lines"])
            self.assertEqual(json.loads((Path(folder) / "scan.json").read_text())["cancelled"], "ended on purpose")
            self.assertEqual(io.status() & 0x09, 0x08)   # home, the motor off

    def test_not_in_the_first_lines(self):
        with tempfile.TemporaryDirectory() as folder:
            _, r = self.scan(folder, cancelled=lambda: True)
            self.assertEqual(r["cancelled"], "ended at the person's wish")
            self.assertTrue(600 <= r["lines"] < 700)


class WithInfrared(Scanner):
    """The model with what it would give under the infrared light alone, and what each scan was lit by."""

    def start(self):
        before = len(self.passes), len(self.still)
        super().start()
        for made, n in ((self.passes, before[0]), (self.still, before[1])):
            for scan in made[n:]:
                scan.update(lamp=bool(self.regs[0x03] & 0x10), infrared=bool(self.regs[0x32] & 0x20))

    def bulk_in(self, length, timeout_ms=None):
        if not self.image_data and not self.passes and length == 5256 * 128 * 6 and self.regs[0x32] & 0x20:
            self.image_data = [struct.pack("<HHH", 45000, 36000, 42000) * (5256 * 128)]
        return super().bulk_in(length, timeout_ms)


# half steps from home: where the eject leaves a holder, where the home sensor goes out, a holder left deep inside
SLOT, EDGE, DEEP = -3090, 800, 9000
STEPS_A_SECOND = 4180                # 6690 in 1.60 s (docs/protocol.md)


class Dev:
    idVendor, idProduct, bcdDevice = 0x07B3, models.OF135I.product_id, 0x0100


class Unit(WithInfrared):
    """A whole made-up 135i, from the power switch on, for rounds longer than one run of passes: the holder in the
    person's hand, at the slot or inside, moved by every move and pass in the time it takes; the two sensors read by where
    it is; the calibration as often as it is asked for; film with six frames.

    What it answers is what the recordings and the owners' logs answer (optiscan/plustek/sequences/start.py, load.py, quit.py and scan.py
    say which): regs 0x31 and 0x37 with their pins (ff with no holder, f7; 15, 35), reg 0x32 with bit 2 as the sensor and bits 3 and 4 set
    once the motor has run with the loader's sensor, reg 0x101 with "feed finished" and "scan finished" as a move, a pass
    and the front end's reset leave them. The home sensor goes out only once the holder has gone EDGE from home. Where it
    has no word (a cancel of a backward pass on its way home) the holder stays where the motor stopped."""

    def __init__(self, holder=None, tells=True):
        super().__init__()
        self.regs = {0x01: 0x00, 0x02: 0x00, 0x03: 0x8F, 0x31: 0x88, 0x32: 0xC2, 0x33: 0x06, 0x37: 0x15, 0x100: 0xF0, 0x06: 0xF8}
        self.dev, self.on = Dev(), False       # `on`: a start has written its table since the switch
        self.holder, self.place = holder is not None, holder or 0
        self.tells = tells                     # a holder pushed in sends the byte 08
        self.bytes, self.hand = [], None       # what waits on the interrupt endpoint; what the person does while it is empty
        self.slips = 0                         # the loads to come whose rollers do not take the holder
        self.ran = 0                           # bits 3 and 4 of reg 0x32
        self.running = None                    # (from, to, begun, ends) of a move under way
        self.shots, self.darks_taken, self.calibrations, self.read_lines = 0, 0, 0, 0
        self.fails = None                      # (which pass from now, its line, the error a read there ends in)
        self.at_pass, self.stopped_at = None, None  # what the person does at the first line of a pass; the line the last was ended at
        self.closed, self.log = 0, []          # the moves and passes in order

    # the person

    def push(self, place=SLOT):
        assert self.place <= 0 or not self.holder, "a holder deep inside is not pushed in"
        self.holder, self.place = True, place
        if self.tells and self.on:
            self.bytes.append(0x08)

    def take(self):
        assert self.holder and self.place <= SLOT, "the holder is inside"
        self.holder, self.place = False, 0

    def switched(self, holder=None):
        """Off and on by the switch, whatever went before."""
        self.__init__(holder if holder is not None else self.place if self.holder else None, self.tells)

    # the transport

    def open_like_vendor(self):
        pass

    def close(self):
        self.closed += 1

    def read_gpio(self, brequest=0xA0):
        return 0x01 if self.bytes else 0x00

    def read_interrupt(self, timeout_ms):
        if not self.bytes and self.hand:
            self.hand(self)
        if self.bytes:
            return self.bytes.pop(0)
        time.sleep(0.0002)
        self.now += timeout_ms / 1000
        return None

    def read_reg(self, reg, brequest=0xA0):
        return self.control_in(0x8E | (reg & 0x100), (reg & 0xFF) << 8 | 0x22, 2)[0]

    def control_out(self, value, index, data, **allow):
        if not models.step_allowed(self.model, self.step):
            raise usbio.MotionRefused(models.STEP_REFUSED % (self.model.name, self.step))
        if value == 0x82:
            self.table_at = int.from_bytes(data[:4], "little") if index == 1 else None
        written = dict(zip(data[0::2], data[1::2])) if value == 0x83 else {}
        if 0x32 in written and written.get(0x33) == 0x8E:
            self.feed_done, self.cut = False, False  # the start's table: d8 after f8 and e8
        if 0x32 in written and written.get(0x33) == 0x0E:
            self.ran = 0x10                    # the scan-mode table: 9f written, 97 read; the start's: 1f written, 03 read
            self.shots, self.darks_taken = 0, 0
        for reg, v in written.items():
            if reg == 0x02 and not v & 0x10:
                self._halt(v)
            elif reg == 0x01 and not v & 0x01 and self.data:
                self.stopped_at = self.read_lines
            elif reg == 0x51 and not self.regs[0x02] & 0x10:
                self.feed_done, self.cut = False, False  # the front end's reset: dc after fc and ec
        super().control_out(value, index, data, **allow)
        self.on = self.on or self.regs[0x01] != 0

    def bulk_out(self, data):
        super().bulk_out(data)
        if self.table_at == session.TABLE_SCAN[0]:
            self.slowest = int.from_bytes(data[-2:], "little")

    # the motor

    def _halt(self, reg02):
        """The motor stop: power off in the middle of a move or a pass."""
        if self.running:
            self.place, self.running = self.where(), None
        if reg02 == 0x08:
            self.feed_done = False

    def where(self) -> float:
        if not self.running:
            return self.place
        begin, end, t0, t1 = self.running
        if self.now >= t1:
            self.place, self.running = end, None
            return end
        return begin + (end - begin) * (self.now - t0) / (t1 - t0)

    def start(self):
        r = self.regs
        assert not self.running, "a move begun while another runs"
        if r[0x01] & 0x01:
            self.cut = False
            lines, width = self.three(0x25), self.three(0x85) - self.three(0x82)
            self.data, self.read_lines = lines * width * 6, 0
            about = {"lines": lines, "lperiod": self.three(0x7D), "lamp": bool(r[0x03] & 0x10), "infrared": bool(r[0x32] & 0x20)}
            if r[0x02] & 0x10:
                select = r[0xA0] & 7
                self.each = self.three(0x7D) / self.slowest / (1 << select - 1) * (-1 if r[0x02] & 0x04 else 1)  # half steps a line
                self.passes.append({**about, "place": self.place, "reverse": self.each < 0, "home": bool(r[0x02] & 0x20)})
                self.log.append(("pass", round(self.place), lines, self.each))
                self.feed_done, self.begun = False, self.place
            else:
                self.still.append({**about, "lamp": bool(r[0x03] & 0x10), "width": width, "shading": bool(r[0x01] & 0x20)})
            return
        steps, begin = self.three(0x3D) / (1 << (r[0xA0] >> 3) - 1), self.place
        if r[0x02] & 0x04:                               # home, by its sensor
            end, name = 0, "home"
        elif r.get(0x09, 0) & 0x08:                      # out: the rollers let go of it at the slot
            end, name = max(min(SLOT, begin), begin - steps), "out"
        else:
            end, name = begin + steps + (510 if r[0x03] & 0x10 else 0), "in"
            if begin <= SLOT and self.slips:
                self.slips, end = self.slips - 1, begin
        self.moves.append(steps)
        self.log.append((name, round(begin), round(end)))
        self.feed_done = name != "home"
        self.running = (begin, end, self.now, self.now + max(0.2, (abs(end - begin) if name == "home" else steps) / STEPS_A_SECOND))
        if r[0x32] & 0x02:
            self.ran = 0x18
        elif name == "home" and r[0x32] & 0x80:
            self.ran = 0x10                              # 95 after the load behind a scan and its eject

    def sees(self):
        """The sensor selected by bit 1 of reg 0x32: the loader's, or the home sensor, which is set with no holder too."""
        place = self.where()                             # which ends a move that is over
        return self.holder if self.regs[0x32] & 0x02 else not self.holder or place <= EDGE

    def status(self):
        if not self.on:
            return 0x48 if self.holder else 0x40
        sees = self.sees()
        moving = bool(self.running) or bool(self.returning)
        return (0xC0 | (0 if self.cut else 0x10) | (0x20 if self.feed_done and not moving else 0) | (0x08 if sees else 0)
                | (0x04 if self.regs[0x03] & 0x10 else 0) | (0x01 if moving else 0)) & ~(0x40 if self.data else 0)

    def control_in(self, value, index, length, brequest=0xA0):
        reg = (value & 0x100) | (index >> 8)
        if length == 2:
            self.now += 0.0003
            if reg == 0x37:                              # 15 from power-on, 35 after a scan
                return bytes([self.regs[0x37] & 0xE0 | 0x15, 0x55])
            if reg == 0x31:
                return bytes([self.regs[0x31] & 0x80 | 0x77 | (0 if self.holder else 0x08), 0x55])
            if reg == 0x32:
                return bytes([self.regs[0x32] & ~0x1C | (0x04 if self.sees() else 0) | self.ran, 0x55])
            if reg == 0x100 and self.returning:
                self.returning -= 1
                if not self.returning:                   # home again; a pass ended before the sensor went out had no way to go
                    self.place, self.feed_done = 0, self.place > EDGE or not self.cut
                return bytes([0xF1, 0x55])
        return super().control_in(value, index, length, brequest)

    # the film

    def bulk_in(self, length, timeout_ms=None):
        from tests.models.test_135i import BLACK, BLACK_FF, DARK_LINES, WHITE_LINES

        if self.regs[0x02] & 0x10:
            return self._lines(length)
        pixels = length // 6
        if pixels <= 5184:
            self.shots += 1
            self.calibrations += self.shots == 1
            if pixels == 5184:
                level = np.full((pixels, 3), (40000, 41000, 42000))
            else:
                level = np.full((pixels, 3), 30000)
                level[:31] = (BLACK, BLACK_FF)[self.shots in (2, 5)]
        else:
            lit, infrared = self.regs[0x03] & 0x10, self.regs[0x32] & 0x20
            level = np.empty((pixels, 3))
            level[:] = (45000, 36000, 42000) if infrared else WHITE_LINES if lit else (520, 620, 630) if self.darks_taken else DARK_LINES
            self.darks_taken += not lit and not infrared
        self.data -= length
        return level.astype("<u2").tobytes()

    def _lines(self, length):
        n = length // (5256 * 6)
        if self.at_pass and not self.read_lines:
            self.at_pass(self)
        if self.fails and self.fails[0] == 1 and self.read_lines + n > self.fails[1]:
            e, self.fails = self.fails[2], None
            raise e
        at = (self.begun + self.each * np.arange(self.read_lines, self.read_lines + n)) / 2
        film = np.zeros(n, bool)
        for y0, y1 in frames.WINDOWS:
            film |= (at >= y0) & (at < y1)
        kinds = np.full((2, 5256, 3), 300, "<u2")        # the holder, and a frame in it
        kinds[1, slice(*frames.ACROSS)] = 52000 if self.regs[0x32] & 0x20 else (24000, 18000, 12000)
        self.read_lines, self.data = self.read_lines + n, self.data - length
        self.place = self.begun + self.each * self.read_lines
        if not self.data:
            self.fails = self.fails and (self.fails[0] - 1, *self.fails[1:])
            if self.regs[0x02] & 0x20:
                self.returning = 3
        return kinds[film.astype(int)].tobytes()


class OnAWholeUnit(unittest.TestCase):
    """The driver as Connect makes it, over `Unit`; the same through the editor's Station: tests/editor/test_station135i.py."""

    steps = ALL

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.allow(self.steps)

    def allow(self, steps):
        patch = mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: steps})
        patch.start()
        self.addCleanup(patch.stop)

    def connected(self, holder=None, loaded=True):
        io, self.events = Unit(holder), []
        d = driver.Driver(report=lambda e: e["event"] == "data" or self.events.append(e), open_io=lambda: io, app_running=lambda: False,
                          sleep=io.sleep, clock=io.clock)
        d.connect()
        d.log_dir, d.eject_button = self.folder / "logs", True
        if loaded:
            d.start()
            self.load(io, d)
        return io, d

    def load(self, io, d, **how):
        io.push() if not io.holder else None
        d.load(5, signalled=True, **how)
        self.assertEqual(d.stage()["stage"], "loaded")

    def refused(self, call, text, kind="state"):
        with self.assertRaises(driver.Refused) as e:
            call()
        self.assertEqual((e.exception.kind, str(e.exception)), (kind, text) if text else (kind, str(e.exception)))

    def shots(self, io):
        """Reg 0x2b of the white line of every calibration so far: reckoned for one line in the first scan of a session, for
        eight in every later one (session.later)."""
        tables = [i for i, (reg, _) in enumerate(io.written) if reg == 0x32 and (0x33, 0x0E) in io.written[i:i + 3]]
        return [[v for reg, v in io.written[i:] if reg == 0x2B][1] for i in tables]

    @locked
    def test_the_stages(self):
        io, d = self.connected(loaded=False)
        at = lambda: (d.stage()["stage"], d.stage()["holder"], d.stage()["why"]["135i"])
        self.assertEqual(at(), ("cold", False, "cold"))
        d.start()
        self.assertEqual(at(), ("started", False, "started"))
        io.push()
        self.assertEqual(at(), ("started", True, "started, holder in"))
        self.load(io, d)
        self.assertEqual(at(), ("loaded", True, "loaded"))
        d.eject()                                          # no scan was made: the load follows without a step of its own
        self.assertEqual(at(), ("started", True, "started, holder"))
        self.load(io, d, after_eject=True)
        d.scan_frames(self.folder / "f", [{"first_line": 3338, "lines": 700, "exposure": 2}], sensor_speed=1)
        self.assertEqual(at(), ("after_pass", True, "after scan"))
        d.eject()
        self.assertEqual(at(), ("ejected", True, "ejected"))
        io.take()
        self.assertEqual(at(), ("ejected", False, "ejected"))
        self.allow(FIRST)                                  # where that load may not be sent, Connect closes and starts
        self.assertEqual(at(), ("cold", False, "ejected"))
        self.refused(lambda: d.load(1), driver135i.PRESS_CONNECT)
        self.refused(d.eject, "The holder is out already")
        self.assertEqual(d.start()["holder"], False)
        self.assertEqual(at(), ("started", False, "started"))

    def test_every_run_after_the_first_is_calibrated_as_a_later_one(self):
        io, d = self.connected()
        short = [{"first_line": 3338, "lines": 700, "exposure": 2}]
        d.scan_frames(self.folder / "1", short, sensor_speed=1)
        d.scan_frames(self.folder / "2", short, sensor_speed=1)
        d.eject()
        self.load(io, d, after_eject=True)
        d.scan_frames(self.folder / "3", short, sensor_speed=1)
        d.eject()
        d.start()
        self.load(io, d)
        d.scan_frames(self.folder / "4", short, sensor_speed=1)
        self.assertEqual((io.calibrations, self.shots(io)), (4, [4, 31, 31, 4]))

    def test_a_cancel_in_the_first_lines_waits_for_the_holder_to_leave_the_sensor(self):
        io, d = self.connected()
        first = {"first_line": 3338, "exposure": 2}
        for number, (least, call) in enumerate((
                (50, lambda out: d.strip_preview(out)),
                (600, lambda out: d.scan_frames(out, [{**first, "lines": 5400}], sensor_speed=1)),
                (50, lambda out: d.scan_frames(out, [{**first, "lines": 450}], dpi=300)))):
            with self.subTest(number):
                io.at_pass = lambda io: (d.cancel(), setattr(io, "at_pass", None))
                with self.assertRaises(driver.Stopped) as e:
                    call(self.folder / str(number))
                d.reset_cancel()
                self.assertTrue(e.exception.cancelled and e.exception.home)
                self.assertTrue(least <= io.stopped_at < least + 40, io.stopped_at)
                self.assertEqual(d.stage()["stage"], "after_pass")

    def test_a_cancel_on_the_way_home_is_taken_up_there(self):
        """A backward pass that ends at the home sensor: ended early the motor would stop with the holder in its middle
        (framescan._cancelled_away)."""
        io, d = self.connected()
        for wish, reason in ((d.cancel, "cancelled"), (lambda: io.bytes.append(0x48), driver.EJECT_PRESSED)):
            with self.subTest(reason):
                d.strip_preview(self.folder / reason / "1")
                io.at_pass, io.stopped_at = lambda io: (wish(), setattr(io, "at_pass", None)), None
                with self.assertRaises(driver.Stopped) as e:
                    d.strip_preview(self.folder / reason / "2")
                d.reset_cancel()
                self.assertEqual((str(e.exception.reason), e.exception.cancelled, e.exception.home, io.stopped_at), (reason, True, True, None))
                self.assertEqual((d.strip_open, d.stage()["stage"], io.where()), (False, "after_pass", 0))

    def test_an_error_in_a_pass_is_not_told_of_as_its_end(self):
        io, d = self.connected()
        d.strip_preview(self.folder / "preview")
        self.events.clear()
        passes = framescan.from_where([{"first_line": y, "lines": 5400, "sweep": [1]} for y in (24900, 30200)], d.strip_position)
        io.fails = (2, 2000, OSError("the cable"))
        with self.assertRaises(OSError):
            d.strip_frames(self.folder / "frames", passes)
        self.assertEqual([e["event"] for e in self.events], ["begin"])
        self.assertEqual((self.folder / "frames/frame-1.raw").stat().st_size, passes[0]["lines"] * session.LINE_BYTES)
        self.assertFalse(d.strip_open)

    def test_the_exposures(self):
        io, d = self.connected()
        passes = [{"first_line": 3338, "lines": 700, "exposure": 12}]
        r = d.scan_frames(self.folder / "f", passes, sensor_speed=1)
        self.assertEqual(r["notes"], ["Exposure 12 is more than this scanner is asked for: 8, its longest, is taken."])
        self.assertEqual((passes[0]["exposure"], passes[0]["asked"], io.passes[-1]["lperiod"]), (8, 12, 112000))
        self.assertEqual(json.loads((self.folder / "f/passes.json").read_text())["passes"], passes)
        for dpi, asked, made in ((300, 1, 1.5), (300, 1.29, 1.5), (300, 1.3, 1.3), (300, 2.5, 2.5), (3600, 1, 1), (3600, 1.7, 1.7)):
            with self.subTest(dpi=dpi, asked=asked):
                passes = [{"first_line": 3338, "lines": 700 * dpi // 3600, "exposure": asked}]
                r = d.scan_frames(self.folder / f"{dpi}-{asked}", passes, **({"dpi": 300} if dpi == 300 else {"sensor_speed": 1}))
                self.assertEqual((passes[0]["exposure"], r["notes"]), (made, [driver135i.FASTER % 1.5] if asked != made else []))
        for wrong in (0.5, 13, True, "2"):
            self.refused(lambda: d.scan_frames(self.folder / "g", [{"first_line": 3338, "lines": 700, "exposure": wrong}], sensor_speed=1), None)

    def test_the_frames_at_300_from_the_home_sensor_come_as_they_are_read(self):
        io, d = self.connected()
        seen = []
        r = d.scan_frames(self.folder / "f", [{"first_line": 3338, "lines": 400, "exposure": 2}], dpi=300,
                          on_data=lambda number, data: seen.append((number, bytes(data))))
        self.assertEqual({n for n, _ in seen}, {0})
        self.assertEqual(b"".join(data for _, data in seen), (self.folder / "f/frame-1.raw").read_bytes())
        self.assertEqual((r["lines"], (self.folder / "f/frame-1.raw").stat().st_size), (400, 400 * session.LINE_BYTES))
        line = np.fromfile(self.folder / "f/frame-1.raw", "<u2").reshape(400, 5184, 3)[200]
        self.assertEqual([line[x].tolist() for x in (900, 2000, 5000)], [[300] * 3, [24000, 18000, 12000], [300] * 3])

    @locked
    def test_a_holder_it_was_switched_on_with(self):
        for holder, deep in ((SLOT, False), (DEEP, True)):
            with self.subTest(holder=holder):
                io, d = self.connected(holder, loaded=False)
                self.assertEqual((d.stage()["stage"], d.stage()["holder"]), ("cold", True))
                r = d.start()
                self.assertEqual((r["holder"], r["beyond_home"], io.log[-1][0]), (True, deep, "out"))
                if deep:
                    self.refused(lambda: d.load(1), driver135i.DEEP)
                r = d.out_move()
                self.assertEqual((r["holder"], r["moves"], len(io.log)), (True, 1, 2))
                io.take()
                self.assertEqual(d.out_move(), {"holder": False, "held": False, "moves": 0})
                self.assertEqual(len(io.log), 2)
                self.load(io, d)
        self.allow(FIRST)
        io, d = self.connected(SLOT, loaded=False)
        for call in (d.start, d.out_move):
            self.refused(call, driver135i.LEFT_INSIDE)
        self.assertEqual(io.written, [])

    def test_states_no_load_starts_from(self):
        io, d = self.connected()
        d.eject()
        written = len(io.written)
        for stage, text in ((("ejected", of135i.AFTER_7200), driver135i.PRESS_CONNECT), (("brought out", ""), driver135i.BROUGHT_OUT)):
            with mock.patch.object(of135i, "stage", lambda state: stage):
                self.refused(lambda: d.load(1), text)
                self.assertNotEqual(d.stage()["stage"], "ejected")
        self.assertEqual(len(io.written), written)

    def test_what_is_asked_of_the_person(self):
        io, d = self.connected(loaded=False)
        d.start()
        self.events.clear()
        self.refused(lambda: d.load(3), "no insert signal came", "no_signal")
        waiting = [e for e in self.events if e["event"] == "waiting"]
        self.assertEqual([(e["step"], e["seconds"], e["text"]) for e in waiting], [("load", 3, "Push the holder in until it stops")])
        io.push()                                          # before it was asked for: no push is heard of
        io.bytes.clear()
        d.cancel()
        self.refused(lambda: d.load(3), "cancelled", "cancelled")
        self.assertEqual(self.events[-2]["text"], "Take the holder out and push it in again until it stops")
        self.assertEqual(io.log, [])

    def test_a_holder_pushed_in_is_told_once(self):
        for tells in (True, False):
            with self.subTest(tells=tells):
                io, d = self.connected()
                d.eject()
                io.tells = tells
                self.assertIsNone(d.button())
                io.take()
                self.assertIsNone(d.button())
                io.push()
                self.assertEqual([d.button(), d.button()], [0x08, None])
                io.bytes.append(0x44)
                self.assertEqual(d.button(), 0x44)

    def test_another_model_on_the_same_cable(self):
        ios = [Unit(), mock.Mock(model=models.OF135), mock.Mock(model=models.OF8200I), Unit()]
        frames_class, wide = mock.Mock(), mock.Mock()
        d = driver.Driver(open_io=lambda: ios.pop(0), app_running=lambda: False)
        d._frames_class, d._wide_frames_class = frames_class, wide
        kinds, limits = [], []
        with mock.patch.object(driver, "collect", lambda io, rq: {}), mock.patch.object(editor8200i.Driver8200i, "status", lambda self: {}):
            while ios:
                self.assertIs(type(d), driver.Driver)
                d.connect()
                kinds.append(type(d).__name__)
                limits.append(d.limits())
                if kinds[-1] == "Driver135i":
                    d.infrared_separate = True
                    self.assertIsNot(d._frames_class, frames_class)
                d.close()
                self.assertEqual((d._frames_class, d._wide_frames_class, hasattr(d, "infrared_separate")), (frames_class, wide, False))
        self.assertEqual(kinds, ["Driver135i", "Driver", "Driver8200i", "Driver135i"])
        self.assertEqual(limits[0], {"dpis": [1800, 3600], "longest_exposure": 8, "whole_pass": False})
        self.assertEqual(limits[1], {"dpis": [1800, 3600, 7200], "longest_exposure": 12, "whole_pass": True})
        self.assertEqual(limits[2], {})
        json.dumps(limits)


class AnInfraredPassOfItsOwn(unittest.TestCase):
    def strip(self, folder, separate=True):
        io = WithInfrared()
        d = Driver135i.over(io, sleep=io.sleep, clock=io.clock)
        d._adopt()
        d.log_dir, d.infrared_separate = Path(folder) / "logs", separate
        return io, d

    def test_backward_over_the_strip_at_1200_after_the_preview(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io, d = self.strip(folder)
            d.strip_preview(Path(folder) / "preview")
            lit = [s for s in io.still if s["infrared"]]
            self.assertEqual([(s["lamp"], s["lines"], s["lperiod"], s["shading"]) for s in lit], [(False, 128, 14000, False)])
            self.assertFalse(io.regs[0x32] & 0x20)                    # the light is off again for the white lines
            self.assertEqual((io.passes[0]["lamp"], io.passes[0]["infrared"]), (True, False))
            tables = io.tables

            lines = (d.strip_position - framescan.LEAST_FIRST_LINE) // 3
            whole = {"first_line": d.strip_position, "lines": lines, "exposure": 1, "here": True, "reverse": True,
                     "infrared": True, "dpi": 1200}
            out = Path(folder) / "infrared"
            r = d.strip_frames(out, [whole])
            self.assertEqual(r["lines"], lines)
            made = io.passes[-1]
            self.assertEqual((made["lamp"], made["infrared"], made["lines"], made["lperiod"]), (False, True, lines, 14000))
            self.assertEqual(io.tables, tables + 1)                    # the table of the infrared light
            self.assertEqual((io.regs[0x32] & 0x20, io.regs[0x03] & 0x10), (0, 0))
            self.assertTrue(io.status() & 0x08)                        # the chip brought the holder home
            self.assertEqual((out / "frame-1.raw").stat().st_size, lines * session.LINE_BYTES)
            about = json.loads((out / "frame-1.json").read_text())
            self.assertEqual((about["infrared"], about["dpi"], about["reverse"], about["lines"]), (True, 1200, True, lines))
            # a third of the lines of 3600 at the same line period: a third of the time
            self.assertAlmostEqual(lines * 14000 * 266e-9, 44.6, delta=0.5)

    def test_the_colour_after_it_gets_its_own_table_again(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io, d = self.strip(folder)
            d.strip_preview(Path(folder) / "preview")
            at = d.strip_position
            infrared = {"first_line": at, "lines": 600, "exposure": 1, "here": True, "reverse": True, "infrared": True,
                        "dpi": 600, "stay": True}
            d.strip_frames(Path(folder) / "a", [infrared])
            tables = io.tables
            colour = {"first_line": at - 3600, "lines": 5500, "exposure": 2, "here": True, "reverse": True}
            d.strip_frames(Path(folder) / "b", [colour])
            self.assertEqual(io.tables, tables + 1)
            self.assertEqual([(p["lamp"], p["infrared"]) for p in io.passes], [(True, False), (False, True), (True, False)])

    def test_refused(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io, d = self.strip(folder, separate=False)   # calibrated without the infrared light
            d.strip_preview(Path(folder) / "preview")
            self.assertEqual([s for s in io.still if s["infrared"]], [])
            base = {"first_line": d.strip_position, "lines": 600, "exposure": 1, "here": True, "reverse": True, "infrared": True}
            with self.assertRaises(driver.Refused) as refused:
                d.strip_frames(Path(folder) / "a", [{**base, "dpi": 1200}])
            self.assertIn("without the infrared light", str(refused.exception))
            d.close()  # the log of the open strip: Windows would not remove its folder
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io, d = self.strip(folder)
            d.strip_preview(Path(folder) / "preview")
            with self.assertRaises(driver.Refused):
                d.strip_frames(Path(folder) / "a", [{**base, "dpi": 300}])   # not a resolution of an infrared pass
            d.close()
        from tests.driver.test_framescan import Model
        with self.assertRaises(ValueError) as no_light:   # the 135
            framescan.FramePasses(Model(), None, [{"first_line": 3338, "lines": 500, "exposure": 1, "infrared": True, "dpi": 1200}])
        self.assertIn("no infrared light", str(no_light.exception))


class RoundsOfTheTester(unittest.TestCase):
    """optiscan/plustek/model135i/strip135i.py: a round of the editor's passes as one command."""

    def round_(self, folder, name, io=None, **how):
        io = io or (WithInfrared() if name == "infrared" else Scanner())
        with mock.patch.dict(os.environ, TRIAL):
            return io, strip135i.run(io, name, Path(folder) / "out", sleep=io.sleep, clock=io.clock, **how)

    def test_every_round_ends_where_the_quit_starts(self):
        for name in strip135i.ROUNDS:
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                before, parts = (moves.select, moves.percent), []
                io, r = self.round_(folder, name, on_part=parts.append)
                self.assertIn(r["stage_after"], of135i.SCANNED)
                self.assertIn(r["stage_after"], of135i.STARTS_FROM["quit"])
                self.assertEqual(io.status() & 0x09, 0x08)     # home, the motor off
                self.assertEqual((moves.select, moves.percent), before)
                self.assertEqual(parts, sorted(parts))
                self.assertIsNone(io.step)
                self.assertEqual(r["cancelled"], "ended on purpose" if name == "cancel" else "")
                self.assertEqual(json.loads((Path(folder) / "out/strip.json").read_text())["stopped"], None)
                self.assertEqual(len(list((Path(folder) / "out").glob("usb-*.log"))), 1)

    def test_the_passes(self):
        with tempfile.TemporaryDirectory() as folder:
            _, r = self.round_(folder, "frames")
            made = [(p["exposure"], p.get("reverse", False)) for p in r["passes"] if not p.get("crossing")]
            self.assertEqual(made, [(2, True), (1, True), (2, False)])
            for p, (y0, y1) in zip([p for p in r["passes"] if not p.get("crossing")], [frames.WINDOWS[n][:2] for n in (4, 1, 1)]):
                self.assertTrue(p["at_line"] < y0 and p["at_line"] + p["lines"] + framescan.FAR_END_EARLY > y1)
            self.assertNotIn("stay", r["passes"][-1])          # the chip brings the holder home
        for name, order in (("six", [(6, 1, True), (5, 1, True), (4, 1, True), (3, 1, True), (2, 1, True), (1, 1, True)]),
                            ("sweeps", [(5, 1, True), (5, 2, False), (5, 4, True), (2, 1, True)])):
            with self.subTest(name), tempfile.TemporaryDirectory() as folder:
                _, r = self.round_(folder, name)
                numbers = [n for n, _ in strip135i.SWEEPS[name]]
                made = [p for p in r["passes"] if not p.get("crossing")]
                self.assertEqual([(numbers[p["frame"] - 1], p["exposure"], p.get("reverse", False)) for p in made], order)
                files = sorted(p.name for p in (Path(folder) / "out/frames").glob("frame-*.raw") if not p.name.endswith("-sensor.raw"))
                self.assertEqual(len(files), len(r["passes"]), files)   # the crossings too
        with tempfile.TemporaryDirectory() as folder:
            _, r = self.round_(folder, "infrared")
            self.assertEqual([p["dpi"] for p in r["passes"] if p.get("infrared")], [1800])

    def test_stopped_by_the_person_among_the_frames(self):
        with tempfile.TemporaryDirectory() as folder:
            seen = []
            io, r = self.round_(folder, "frames", on_part=seen.append, cancelled=lambda: seen[-1] > 0.6)
            self.assertEqual(r["cancelled"], "ended at the person's wish")
            self.assertEqual(io.status() & 0x09, 0x08)

    @locked
    def test_nothing_from_elsewhere_or_without_the_trial(self):
        with tempfile.TemporaryDirectory() as folder:
            io = Scanner()
            with self.assertRaises(driver.Refused):
                strip135i.run(io, "preview", Path(folder) / "out", sleep=io.sleep, clock=io.clock)
            io.regs[0x32] = 0x44
            with self.assertRaises(driver.Refused):
                self.round_(folder, "preview", io)
            self.assertEqual(io.written, [])

    def test_an_error_is_in_the_file_too(self):
        with tempfile.TemporaryDirectory() as folder:
            io, bulk_in = Scanner(), Scanner.bulk_in

            def gone(length, timeout_ms=None):
                if io.passes:
                    raise OSError(5, "Input/Output Error")
                return bulk_in(io, length, timeout_ms)

            io.bulk_in = gone
            with self.assertRaises(OSError):
                self.round_(folder, "preview", io)
            self.assertIn("Input/Output Error", json.loads((Path(folder) / "out/strip.json").read_text())["stopped"])

    def test_a_plan_that_is_refused_brings_the_holder_home(self):
        with tempfile.TemporaryDirectory() as folder, mock.patch.object(strip135i, "plan", side_effect=ValueError("no such frame")):
            io = Scanner()
            with self.assertRaises(ValueError):
                self.round_(folder, "frames", io)
            self.assertEqual(io.status() & 0x09, 0x08)


class InfraredInTheEditorsScan(unittest.TestCase):
    """What app/scanning/scanner.py does with a 135i's infrared pass of its own: the plan, and the lines laid as infrared.raw."""

    FRAMES = [{"window": [20000, 25000, 939, 4430], "first_line": 19800, "lines": 5400, "sweep": [2], "number": 4},
              {"window": [25300, 30300, 939, 4430], "first_line": 25150, "lines": 5400, "sweep": [2], "number": 5}]

    def test_the_plan_has_one_infrared_pass_a_frame_after_the_colour(self):
        plan = framescan.from_where(self.FRAMES, framescan.far_end(), stay=True, infrared=1200)
        kinds = [("infrared" if p.get("infrared") else "crossing" if p.get("crossing") else "colour", p["frame"], bool(p.get("reverse")))
                 for p in plan]
        self.assertEqual(kinds[-4:], [("colour", 2, True), ("colour", 1, True), ("infrared", 1, False), ("infrared", 2, False)])
        colour = {p["frame"]: p for p in plan if p["pass_of_frame"] == 0}
        for p in plan:
            if p.get("infrared"):
                self.assertEqual((p["lines"] * 3, p["at_line"], p["dpi"], p["exposure"], p["pass_of_frame"], p["crossing"]),
                                 (colour[p["frame"]]["lines"], colour[p["frame"]]["at_line"], 1200, 1, -1, True))
        self.assertEqual([p for p in framescan.from_where(self.FRAMES, framescan.far_end(), stay=True) if p.get("infrared")], [])
        with self.assertRaises(ValueError):
            framescan.from_where(self.FRAMES, framescan.far_end(), infrared=700)

    def test_the_run_of_that_plan_and_the_file(self):
        from app.scanning import joins
        from optiscan.picture import infrared

        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
            io = WithInfrared()
            d = Driver135i.over(io, sleep=io.sleep, clock=io.clock)
            d._adopt()
            d.log_dir, d.infrared_separate = Path(folder) / "logs", True
            d.strip_preview(Path(folder) / "preview")
            self.assertTrue(d.strip_infrared)
            plan = framescan.from_where(self.FRAMES[:1], d.strip_position, stay=True, infrared=1200)
            out = Path(folder) / "frames"
            d.strip_frames(out, plan)
            self.assertEqual([(p["lamp"], p["infrared"]) for p in io.passes[-2:]], [(True, False), (False, True)])
            n = next(i for i, p in enumerate(plan, 1) if p.get("infrared"))
            self.assertEqual((out / f"frame-{n}.raw").stat().st_size, plan[n - 1]["lines"] * session.LINE_BYTES)

            joins.infrared_parts(out, plan, 5184)
            part = out / (joins.INFRARED_PART % 1)
            lines = plan[n - 1]["lines"] * 3
            self.assertEqual(part.stat().st_size, lines * 5184 * 2)      # on the lines of the colour part
            np.full((lines, 5184), 7, "<u2").tofile(part)                 # the model's passes are empty: lines to tell by
            self.assertTrue(joins.join_infrared(out, None, [19000], {1: 0}))
            self.assertFalse(part.exists())
            whole = session.pass_lines(3600)
            stored = infrared.stored(out, 5184, whole)
            self.assertEqual(stored.shape, (whole, 5184))
            self.assertEqual((int(stored[18999].max()), int(stored[19000 + lines].max())), (0, 0))
            self.assertTrue((stored[19000:19000 + lines] == 7).all())
            self.assertFalse(joins.join_infrared(out, None, [19000], {}))  # no part left: nothing is written
            del stored  # mapped, and the log of the strip left open: Windows would not remove the folder
            d.close()

    def test_lines_of_a_pass_put_on_the_picture(self):
        from optiscan.picture import infrared

        film = np.full((3000, 64), 52000, np.uint16)
        film[:360], film[2760:] = 900, 900                               # the holder's bars, as the infrared pass has them
        film[1500:1512, 30] = 20000                                      # a speck
        sent = np.zeros((1000, 64, 3), np.uint16)                        # at 1200: red 8 lines after blue, green 4
        for c, s in enumerate((8, 4, 0)):
            sent[s:, :, c] = film[::3][:1000 - s]
        one = infrared.of_pass(sent, (8, 4, 0), 3)
        self.assertEqual(one.shape, (3000, 64))
        self.assertTrue((one[1500:1512, 30] == 20000).all() and one[1497, 30] == 52000)
        self.assertTrue((infrared.of_pass(sent[::-1], (8, 4, 0), 3, backward=True) == one).all())
        colour = np.full((3000, 64, 3), 20000, np.uint16)
        colour[:300], colour[2700:] = 300, 300                           # the same bars 60 lines earlier in the colour
        self.assertEqual(infrared.along_shift(one, colour), 60)
        self.assertEqual(infrared.along_shift(one[400:2600], colour[400:2600]), 0)   # no bar in sight: left where it is

    def test_a_dense_picture_is_not_taken_for_the_holder(self):
        """Between two frames the film is clear, and a dense picture reads at a third of that and less: such lines were taken
        for holder, and the infrared of an owner's frames lay 20 to 400 lines off (issue 28, the test is its finder's)."""
        from optiscan.picture import infrared

        one = np.full((3000, 64), 33000, np.uint16)                      # the infrared goes through the picture
        one[:360], one[2760:] = 250, 250
        colour = np.full((3000, 64, 3), 3200, np.uint16)                 # a dense frame
        colour[300:340], colour[2660:2700] = 10800, 10800                # clear film beside it
        colour[1200:1500] = 2500                                         # its densest lines
        colour[:300], colour[2700:] = 20, 20                             # the bars, 60 lines earlier than in the infrared
        self.assertEqual(infrared.along_shift(one, colour), 60)
        far = np.roll(one, 400, axis=0)                                  # farther off than is looked for: not believed
        self.assertEqual(infrared.along_shift(far, colour), 0)

    def test_the_infrared_on_the_lines_of_the_picture(self):
        """A colour part has its colours on the lines their sensors saw them, 24, 12 and 0 late (frames.SHIFT); of_pass has
        put the infrared on the last of these. The same strip in both: nothing is to be moved."""
        from optiscan.picture import infrared

        film = np.full((3000, 64), 52000, np.uint16)
        film[:360], film[2760:] = 900, 900
        sent = np.zeros((3000, 64, 3), np.uint16)
        for c, s in enumerate(frames.SHIFT):
            sent[s:, :, c] = film[:3000 - s]
        self.assertEqual(infrared.along_shift(infrared.of_pass(sent, frames.SHIFT), sent, green=frames.SHIFT[1]), 0)

    @locked
    def test_from_the_command_line(self):
        from optiscan.plustek.model135i import of135i

        for dpi in (1800, 400):  # the least and a usual one of those the command offers
            with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
                io, said, out = WithInfrared(), [], Path(folder) / "run"
                self.assertEqual(of135i.infrared_pass(io, out, dpi, said.append, io.sleep, io.clock), 0)
                self.assertEqual([(p["lamp"], p["infrared"]) for p in io.passes], [(True, False), (False, True)])
                self.assertTrue(io.status() & 0x08)                        # home again
                about = json.loads((out / "infrared.json").read_text())
                self.assertEqual((about["dpi"], about["line_pixels"]), (dpi, 5184))
                self.assertEqual((out / "infrared.raw").stat().st_size, about["lines"] * 5184 * 2)
                self.assertEqual(io.passes[-1]["lines"], about["lines"])
                self.assertIn("infrared: done", said[-2])
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {"OPTISCAN_TRIAL": ""}):
            io, said = WithInfrared(), []                              # no trial named: nothing is sent
            self.assertEqual(of135i.infrared_pass(io, Path(folder) / "run", 1800, said.append, io.sleep, io.clock), 7)
            self.assertEqual(io.passes, [])

    def loaded(self, folder) -> tuple:
        from optiscan.plustek.model135i import of135i

        io = Unit()
        run = of135i.Run(io, Path(folder), io.sleep, io.clock, say=lambda text: None)
        run.start()
        io.push()
        run.load(5, wait=lambda *a, **k: True)
        return io, run

    def test_the_command_brings_the_holder_home_whatever_happens(self):
        """Room for the preview only: nothing is sent. The room gone after the preview, or a fault while it is developed:
        the holder does not stay at the far end, where nobody would send for it."""
        from optiscan.plustek.model135i import of135i

        room, asked = driver.room_problem, []

        def after_the_first(folder, need, free=None):
            asked.append(need)
            return room(folder, need, free=lambda path: 1.6e9 if len(asked) > 2 else 1e13)

        for how, patched, code in (("no room", {"room_problem": lambda *a, **k: room(*a[:2], free=lambda path: 1.6e9)}, 7),
                                   ("room gone", {"room_problem": after_the_first}, 5)):
            with self.subTest(how), tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: ALL}):
                io, run = self.loaded(folder)
                moves, said = len(io.passes), []
                with mock.patch.multiple(driver, **patched):
                    self.assertEqual(of135i.infrared_pass(io, Path(folder) / "run", 1800, said.append, io.sleep, io.clock), code)
                self.assertIn("room on the disk", said[-1])
                self.assertEqual(said[-1].startswith("nothing sent"), code == 7)
                self.assertEqual(len(io.passes) == moves, code == 7)
                self.assertEqual(of135i.stage(of135i.read_state(io))[0], "loaded" if code == 7 else "after scan")
                self.assertIsNone(io.step)
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: ALL}):
            io, run = self.loaded(folder)
            with mock.patch.object(Driver135i, "_develop_preview", side_effect=OSError("the disk")), self.assertRaises(Exception):
                of135i.infrared_pass(io, Path(folder) / "run", 1800, lambda text: None, io.sleep, io.clock)
            self.assertEqual(of135i.stage(of135i.read_state(io))[0], "after scan")

    def test_a_full_disk_ends_the_vendors_scan_as_a_stop_does(self):
        from optiscan.plustek.model135i import of135i

        for at in (0, 0.4):
            with self.subTest(at), tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: ALL + ",scan"}):
                io, run = self.loaded(folder)
                kept, write = [0], driver.written

                def written(f, data):
                    if kept[0] >= at * 36219 * 5256 * 6:
                        raise driver.DiskFull("cancelled; the disk is full (made up)")
                    kept[0] += len(data)
                    f.seek(len(data) - 1, 1)  # a hole: no gigabyte is written
                    write(f, b"\0")

                with mock.patch.object(driver, "written", written):
                    r = run.scan(3600)
                self.assertTrue(r["disk_full"])
                self.assertIn("disk is full", r["cancelled"])
                self.assertEqual(r["lines"], kept[0] // (5256 * 6))
                self.assertLess(r["lines"], r["of_lines"])
                self.assertEqual(r["stage_after"], "scan stopped")  # home, and it can be ejected
        with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: ALL + ",scan"}):
            io, run = self.loaded(folder)
            passes = len(io.passes)
            with mock.patch.object(driver, "room_problem", lambda *a: "not enough room on the disk"), self.assertRaises(of135i.Refused):
                run.scan(3600)
            self.assertEqual(len(io.passes), passes)

    def test_a_chip_that_keeps_the_lamp_bit_with_the_lamp_off(self):
        class LampBitStays(WithInfrared):
            def status(self):
                return super().status() | (0x04 if self.regs[0x32] & 0x20 and self.place != 0 else 0)  # with the infrared light on, away from home

        for model, bit in ((WithInfrared, 0), (LampBitStays, 0x04)):
            with tempfile.TemporaryDirectory() as folder, mock.patch.dict(os.environ, TRIAL):
                io = model()
                d = Driver135i.over(io, sleep=io.sleep, clock=io.clock)
                d._adopt()
                d.log_dir, d.infrared_separate = Path(folder) / "logs", True
                d.strip_preview(Path(folder) / "preview")
                whole = {"first_line": d.strip_position, "lines": 600, "exposure": 1, "here": True, "reverse": True,
                         "infrared": True, "dpi": 1800}
                r = d.strip_frames(Path(folder) / "infrared", [whole])
                self.assertEqual(r["passes"][-1]["status_lamp_off"] & 0x04, bit)

    def test_moved_across_by_the_edges_of_the_holders_window(self):
        from optiscan.picture import infrared

        x = np.arange(1024, dtype=np.float64)

        def picture(left, right, film):                                  # an edge two pixels wide at `left` and `right`
            line = film * np.clip((x - left) / 2 + 0.5, 0, 1) * np.clip((right - x) / 2 + 0.5, 0, 1) + 300
            return np.repeat(line[None], 1600, 0)

        ir = picture(200.0, 800.0, 52000).astype(np.uint16)
        ir[700:760] = 300                                                # a bar of the holder: not read
        colour = np.repeat(picture(199.4, 801.6, 20000)[:, :, None], 3, 2).astype(np.uint16)
        shifts = infrared.across_shifts(ir, colour)
        self.assertAlmostEqual(shifts[0][1], -0.6, delta=0.1)
        self.assertAlmostEqual(shifts[1][1], 1.6, delta=0.1)
        after = infrared.across_shifts(infrared.moved_across(ir, shifts), colour)
        self.assertLess(max(abs(after[0][1]), abs(after[1][1])), 0.1)
        self.assertIsNone(infrared.across_shifts(ir[:, 300:700], colour[:, 300:700]))   # no edge in sight: nothing moved
        self.assertIs(infrared.moved_across(ir, None), ir)

    def test_the_editor_moves_the_part_and_keeps_what_it_found(self):
        from app.scanning import joins

        x = np.arange(5184, dtype=np.float64)
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            for name, left, right, film, depth in ((joins.INFRARED_PART % 1, 980.0, 4394.0, 52000, 1), ("part-1.raw", 979.4, 4395.6, 20000, 3)):
                line = film * np.clip((x - left) / 2 + 0.5, 0, 1) * np.clip((right - x) / 2 + 0.5, 0, 1) + 300
                np.repeat(np.repeat(line[None], 1200, 0)[:, :, None], depth, 2).astype("<u2").tofile(out / name)
            seen = joins.infrared_across(out, 1, 5184, {1: 0})
            self.assertAlmostEqual(seen[1]["shifts"][1][1], 1.6, delta=0.1)
            self.assertEqual(json.loads((out / "infrared.json").read_text())["frames"]["1"]["late"], 0)
            again = joins.infrared_across(out, 1, 5184, {1: 0})[1]["shifts"]   # the part was rewritten: it lies on the colour now
            self.assertLess(abs(again[1][1]), 0.1)


if __name__ == "__main__":
    unittest.main()
