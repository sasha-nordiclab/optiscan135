"""The scan frame by frame against a model of the scanner. No recording has
such a scan; it has run on the scanner since 2026-12-07 (docs/protocol/passes.md).
The model answers as the recordings and the runs on the scanner did for the parts they share (status bits around a
scan with motor power off, a fast move, a pass, the return to the home
sensor), so this shows that the sequence hangs together, not that the scanner
agrees."""

import contextlib
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

from optiscan import __main__ as cli
from optiscan.core import tiff
from optiscan.plustek import models
from optiscan.plustek.chip import moves, session, shading
from optiscan.plustek.chip.sequence import Aborted
from optiscan.plustek.sequences import framescan, scan
from tests.driver.test_afe import TRACES
from tests.driver.test_calibrate import image_data
from tests.driver.test_scan import DARK, WHITE, block

PWR, EMPTY, FEED, SCANFSH, LOADER, LAMP, MOTOR = 0x80, 0x40, 0x20, 0x10, 0x08, 0x04, 0x01


DARK3, DARK8 = (512, 613, 622), (540, 641, 655)  # dark lines at the line periods of exposure 3 and 8


class Model:
    """Registers, the holder's place in half steps from the home sensor, and
    what reg 0x101 shows."""

    def __init__(self, comes_home: bool = True, long_darks=(DARK3, DARK8)):
        self.regs = {0x01: 0x22, 0x02: 0x1C, 0x03: 0x00, 0x31: 0xF7, 0x32: 0x9D, 0x100: 0xF0}
        self.place = 0
        self.feed_done = False
        self.motor_reads = 0
        self.data = 0          # bytes of a scan not yet read
        self.returning = 0
        self.comes_home = comes_home
        self.image_data = image_data(next(iter(TRACES.values()))) + [block(DARK), *map(block, long_darks), block(WHITE)]
        self.moves, self.passes, self.tables = [], [], 0
        self.still, self.shading, self.to_table = [], [], False  # scans with motor power off; shading tables sent
        self.now = 0.0

    def clock(self):
        self.now += 0.001
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def three(self, first):
        return int.from_bytes(bytes(self.regs.get(first + i, 0) for i in range(3)), "big")

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        if value == 0x82 and index == 1 and int.from_bytes(data[:4], "little") == shading.ADDRESS:
            self.tables += 1
            self.shading.append(b"")
        if value == 0x82:
            self.to_table = index == 1 and int.from_bytes(data[:4], "little") == shading.ADDRESS
        if value & 0xFF != 0x83:
            return
        for reg, v in zip(data[0::2], data[1::2]):
            reg |= value & 0x100
            if reg == 0x0F and v == 0x01:
                self.start()
            else:
                if reg == 0x01 and self.regs[0x01] & 0x01 and not v & 0x01 and self.data and self.regs[0x02] & 0x30 == 0x30:
                    self.data, self.returning = 0, 3    # a pass ended early with AGOHOME: the chip brings the holder home
                    self.cut = True                     # and "scan finished" stays clear, reg 0x33 reads 2e (the scanner, 2026-12-09)
                    self.regs[0x33] = self.regs.get(0x33, 0x0E) | 0x20
                elif reg == 0x01 and self.regs[0x01] & 0x01 and not v & 0x01 and self.data:
                    self.data, self.cut = 0, True       # ended early without AGOHOME: the motor stops where the holder is
                                                        # (Stop in such a pass has run on the scanner, 2026-12-13)
                self.regs[reg] = v

    cut = False

    def start(self):
        self.cut = False
        if self.regs[0x01] & 0x01:                      # a scan
            lines = self.three(0x25)
            width = self.three(0x85) - self.three(0x82)
            self.data = lines * width * 6
            if self.regs[0x02] & 0x10:                  # with motor power: a pass
                self.passes.append({"place": self.place, "lines": lines, "lperiod": self.three(0x7D)})
                self.place += lines * 2
                self.feed_done = False
            else:
                self.still.append({"lines": lines, "width": width, "lperiod": self.three(0x7D), "lamp": self.regs[0x03],
                                   "shading": bool(self.regs[0x01] & 0x20)})
        else:                                           # a fast move
            assert self.regs[0x02] == 0x18 and self.regs.get(0x09, 0) == 0
            self.moves.append(self.three(0x3D))
            self.place += self.three(0x3D) + 510
            self.motor_reads, self.feed_done = 2, True

    def status(self):
        s = PWR | (0 if self.cut else SCANFSH)
        s |= 0 if self.data else EMPTY
        s |= FEED if self.feed_done else 0
        s |= LOADER if self.place == 0 else 0
        s |= LAMP if self.regs[0x03] & 0x10 else 0
        if self.motor_reads:
            self.motor_reads -= 1
            s |= MOTOR
        return s

    def control_in(self, value, index, length, brequest=0xA0):
        if length == 1:
            return b"\x02" if index == 0x18 else b"\x00"
        reg = (value & 0x100) | (index >> 8)
        if reg == 0x101:
            return bytes([self.status(), 0x55])
        if reg == 0x100:
            if self.returning:
                self.returning -= 1
                if not self.returning:
                    self.place = 0 if self.comes_home else 600
                    self.feed_done = True
                return bytes([0xF1, 0x55])
            return bytes([0xF0, 0x55])
        if 0x102 <= reg <= 0x105:
            return bytes([5 if reg == 0x105 else 0, 0x55])
        return bytes([self.regs.get(reg, 0), 0x55])

    def bulk_out(self, data):
        if self.to_table:
            self.shading[-1] += bytes(data)

    def bulk_in(self, length, timeout_ms=None):
        self.read_ms = timeout_ms
        self.data -= length
        if self.data == 0 and self.regs[0x02] & 0x30 == 0x30 and self.regs[0x01] & 0x01:
            self.returning = 3                          # AGOHOME
        if self.image_data:
            data = self.image_data.pop(0)
            assert len(data) == length
            return data
        return bytes(length)


PASSES = [
    {"first_line": 3338, "lines": 5549, "exposure": 3},
    {"first_line": 8714, "lines": 5537, "exposure": 3},
    {"first_line": 14090, "lines": 5525, "exposure": 8},
]


def run(passes=PASSES, **model):
    io = Model(**model)
    got = {}

    def sink(number, data):
        got[number] = got.get(number, 0) + len(data)

    result = framescan.scan_frames(io, sink, passes, sleep=io.sleep, clock=io.clock)
    return io, result, got


class FrameByFrame(unittest.TestCase):
    def test_feed_length(self):
        self.assertEqual(framescan.feed_steps(3600), 6690)  # one inch: the load's forward move
        with self.assertRaises(ValueError):
            framescan.feed_steps(200)

    def test_every_frame_gets_its_move_its_lines_and_its_exposure(self):
        io, result, got = run()
        self.assertEqual(io.moves, [p["first_line"] * 2 - 510 for p in PASSES])
        # each pass begins where its first line lies, and the holder is home in between
        self.assertEqual([p["place"] for p in io.passes], [p["first_line"] * 2 for p in PASSES])
        self.assertEqual([p["lines"] for p in io.passes], [p["lines"] for p in PASSES])
        self.assertEqual([p["lperiod"] for p in io.passes], [42000, 42000, 112000])
        self.assertEqual(got, {n: p["lines"] * session.LINE_BYTES for n, p in enumerate(PASSES)})
        self.assertEqual(len(result["passes"]), 3)
        # shading table: after the dark lines, after the white lines, for exposure 3, for exposure 8
        self.assertEqual(io.tables, 4)
        self.assertEqual((io.place, io.status()), (0, 0xF8))  # as a whole scan leaves it: quit can follow
        self.assertEqual(io.regs[0xA0], 0x09)
        self.assertEqual(result["gains"], scan.afe.gain_codes(result["white"], (0x8000,) * 3))

    def test_dark_lines_at_the_line_period_of_every_exposure(self):
        io, result, _ = run()
        full = [s for s in io.still if s["lines"] == session.SHADING_LINES]
        self.assertEqual([(s["lperiod"], s["lamp"], s["shading"]) for s in full],
                         [(14000, 0x20, False), (42000, 0x20, False), (112000, 0x20, False), (14000, 0x30, True)])
        self.assertEqual(sorted(result["dark_seconds"]), [3, 8])
        self.assertEqual(sorted(result["blocks"]), ["dark lines", "dark lines, exposure 3", "dark lines, exposure 8",
                                                    "white lines"])
        # the white lines come back with the vendor's dark table applied; each pass gets the dark of its exposure
        tables = [shading.unpack(t) for t in io.shading]
        self.assertEqual([t[300:303] for t in tables[:2]],
                         [[(d, 0x4000) for d in DARK], [(d, g * 0x4000 // w) for d, g, w in zip(DARK, scan.FLAT[1], WHITE)]])
        for table, dark, exposure in zip(tables[2:], (DARK3, DARK8), (3, 8)):
            self.assertEqual(table[300:303],
                             [(d, g // exposure * 0x4000 // w) for d, g, w in zip(dark, scan.FLAT[1], WHITE)])

    def test_a_whole_scan_takes_the_dark_lines_of_its_exposure(self):
        io = Model(long_darks=(DARK3,))
        result = scan.scan(io, lambda data: None, sleep=io.sleep, clock=io.clock, step_select=scan.QUARTER,
                           levels=scan.FLAT, exposure=3)
        self.assertEqual([s["lperiod"] for s in io.still if s["lines"] == session.SHADING_LINES], [14000, 42000, 14000])
        self.assertEqual(shading.unpack(io.shading[-1])[300:303],
                         [(d, g // 3 * 0x4000 // w) for d, g, w in zip(DARK3, scan.FLAT[1], WHITE)])
        self.assertEqual(io.passes[0]["lperiod"], 42000)
        self.assertEqual(result["dark"][300:303], list(DARK))

    def test_a_scan_at_the_vendors_exposure_takes_no_other_dark_lines(self):
        io = Model(long_darks=())
        result = scan.scan(io, lambda data: None, sleep=io.sleep, clock=io.clock, levels=scan.FLAT)
        self.assertEqual(result["dark_seconds"], {})
        self.assertEqual(len([s for s in io.still if s["lines"] == session.SHADING_LINES]), 2)

    def test_a_holder_that_does_not_come_home_ends_the_run(self):
        with self.assertRaises(Aborted) as e:
            run(comes_home=False)
        self.assertIn("not at the home sensor", str(e.exception))

    def test_passes_must_lie_within_the_holder(self):
        for bad in ({"first_line": 100, "lines": 500, "exposure": 2}, {"first_line": 33000, "lines": 5000, "exposure": 2},
                    {"first_line": 5000, "lines": 5000, "exposure": 9}):
            with self.assertRaises(ValueError):
                framescan.FramePasses(None, None, [bad])


class Preview(unittest.TestCase):
    """The frames by quick passes at 300 dpi: not the vendor's; run on the scanner since 2026-12-10 (docs/protocol.md)."""

    FRAMES = [{"window": [3648, 8760, 939, 4430], "pixels": [919, 4450], "sweep": [3, 8]},
              {"window": [9012, 14124, 944, 4431], "pixels": [924, 4451], "sweep": [3]}]

    def test_the_passes_of_a_preview(self):
        passes = framescan.preview_sweeps(self.FRAMES)
        self.assertEqual([(p["frame"], p["pass_of_frame"], p["exposure"]) for p in passes], [(1, 0, 3), (1, 1, 8), (2, 0, 3)])
        # the window's lines at 300 dpi and 32 around them, from the same line of the preview for every pass of a frame
        self.assertEqual([(p["at_line"], p["lines"]) for p in passes], [(272, 490), (272, 490), (719, 490)])
        # the move goes 5 to 6 lines of the preview further than 12 x row, a little more for a longer exposure (measured)
        self.assertEqual(passes[0]["first_line"], framescan.preview_start(272, 3))
        self.assertGreater(passes[1]["first_line"], passes[0]["first_line"])
        self.assertEqual([framescan.preview_start(272, e) - 272 * 12 for e in (3.3, 5.5, 12)], [63, 66, 75])
        self.assertEqual(passes[0]["window_pixels"], [919, 4450])

    def test_every_pass_is_a_quick_one_over_its_frame(self):
        passes = framescan.preview_sweeps(self.FRAMES)
        io = Model()
        got = {}

        def sink(number, data):
            got[number] = got.get(number, 0) + len(data)

        result = framescan.scan_frames(io, sink, passes, sleep=io.sleep, clock=io.clock, dpi=300)
        self.assertEqual(io.moves, [p["first_line"] * 2 - 510 for p in passes])
        self.assertEqual([p["lines"] for p in io.passes], [490, 490, 490])
        self.assertEqual([p["lperiod"] for p in io.passes], [42000, 112000, 42000])
        self.assertEqual(got, {n: 490 * session.LINE_BYTES for n in range(3)})
        self.assertEqual(len(result["passes"]), 3)
        self.assertEqual((io.place, io.status()), (0, 0xF8))  # quit can follow
        self.assertEqual(io.regs[0xA0] & 0x07, 0x01)  # the pass in half steps, as every pass below 3600 dpi

    def test_only_300_and_3600(self):
        with self.assertRaises(ValueError):
            framescan.FramePasses(None, None, [{"first_line": 3338, "lines": 40, "exposure": 1}], dpi=600)
        with self.assertRaises(ValueError):  # a pass of 3600-dpi length does not fit the holder at 300 dpi
            framescan.FramePasses(None, None, [{"first_line": 3338, "lines": 5549, "exposure": 1}], dpi=300)


class Starts(Model):
    """The model noting reg 0x02 of every pass and the moves in between."""

    def __init__(self, **more):
        super().__init__(**more)
        self.reg02, self.order = [], []

    def start(self):
        before, moves = len(self.passes), len(self.moves)
        super().start()
        if len(self.passes) > before:
            self.reg02.append(self.regs[0x02])
            self.order.append("pass")
        elif len(self.moves) > moves:
            self.order.append("move")


FRAMES = [{"first_line": 3338, "lines": 300, "sweep": [3, 4, 8], "pixels": [10, 200]},
          {"first_line": 8714, "lines": 300, "sweep": [2, 6]}]


class PerChannel(unittest.TestCase):
    def run_frames(self, frames=FRAMES):
        io = Starts(long_darks=(DARK3,) * len({e for f in frames for e in f["sweep"]} - {1}))
        got = {}

        def sink(number, data):
            got[number] = got.get(number, 0) + len(data)

        passes = framescan.frame_sweeps(frames)
        result = framescan.ChannelPasses(io, sink, passes, sleep=io.sleep, clock=io.clock).run()
        return io, result, got, passes

    def test_groups_of_passes_per_frame(self):
        io, result, got, passes = self.run_frames()
        self.assertEqual(io.reg02, [0x10, 0x14, 0x30, 0x10, 0x34])
        # a fast move only before the first pass of each frame
        self.assertEqual(io.order, ["move", "pass", "pass", "pass", "move", "pass", "pass"])
        self.assertEqual(io.moves, [3338 * 2 - 510, 8714 * 2 - 510])
        self.assertEqual(got, {n: 300 * session.LINE_BYTES for n in range(5)})
        self.assertEqual(len(result["passes"]), 5)
        # dark, white, then the table for 3, 4, 8, 2, 6 (each change of exposure)
        self.assertEqual(io.tables, 7)
        self.assertEqual([p["lperiod"] for p in io.passes], [42000, 56000, 112000, 28000, 84000])
        self.assertEqual((io.place, io.status()), (0, 0xF8))
        self.assertEqual(io.regs[0x02], 0x30)

    def test_frame_sweeps_shape(self):
        passes = framescan.frame_sweeps(FRAMES)
        self.assertEqual([(p["frame"], p["pass_of_frame"], p["exposure"]) for p in passes],
                         [(1, 0, 3), (1, 1, 4), (1, 2, 8), (2, 0, 2), (2, 1, 6)])
        self.assertEqual([bool(p.get("reverse")) for p in passes], [False, True, False, False, True])
        self.assertEqual([p.get("window_pixels") for p in passes], [[10, 200]] * 3 + [None] * 2)
        self.assertFalse(any("pixels" in p for p in passes))
        self.assertEqual(passes[1]["first_line"], 3638)
        one = framescan.frame_sweeps([{"first_line": 3338, "lines": 300, "sweep": [3]}])
        self.assertEqual(one, [{"first_line": 3338, "lines": 300, "exposure": 3, "frame": 1, "pass_of_frame": 0}])
        with self.assertRaises(ValueError):
            framescan.frame_sweeps([{"first_line": 3338, "lines": 300, "sweep": []}])

    def test_sweep_seconds(self):
        self.assertAlmostEqual(framescan.sweep_seconds(framescan.frame_sweeps(FRAMES)), (3 + 4 + 8 + 2 + 6) * 300 * 0.0056)

    def test_exposure_12_only_in_channel_passes(self):
        passes = framescan.frame_sweeps([{"first_line": 3338, "lines": 300, "sweep": [4, 12]}])
        framescan.ChannelPasses(None, None, passes)
        with self.assertRaises(ValueError):
            framescan.FramePasses(None, None, passes)

    def test_bound_of_a_backward_pass(self):
        end = session.pass_lines(3600)
        base = {"lines": 500, "exposure": 2, "reverse": True, "here": True}
        prior = {"first_line": 3338, "lines": 500, "exposure": 2, "stay": True}
        make = lambda **p: framescan.FramePasses(None, None, [prior, {**base, **p}])
        make(first_line=end)                                   # ends at the last line of a whole pass
        make(first_line=framescan.LEAST_FIRST_LINE + 500)      # reaches the first allowed line
        for bad in (end + 1, framescan.LEAST_FIRST_LINE + 499):
            with self.assertRaises(ValueError):
                make(first_line=bad)
        with self.assertRaises(ValueError):                    # forward passes keep their bound
            framescan.FramePasses(None, None, [{"first_line": end - 499, "lines": 500, "exposure": 2}])

    def test_the_last_frame_of_the_holder_can_be_swept(self):
        end = session.pass_lines(3600)
        frames = [{"first_line": end - 300, "lines": 300, "sweep": [2, 3]}]
        io, _, got, passes = self.run_frames(frames)
        self.assertEqual(passes[1]["first_line"], end)
        self.assertEqual(io.reg02, [0x10, 0x34])
        self.assertEqual(got, {0: 300 * session.LINE_BYTES, 1: 300 * session.LINE_BYTES})
        self.assertEqual((io.place, io.status()), (0, 0xF8))


class Plan(unittest.TestCase):
    def test_passes_of_a_prescan(self):
        plan = {"frames": [{"pass": dict(p, pixels=[900, 4400])} for p in PASSES]}
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "prescan.json").write_text(json.dumps(plan))
            self.assertEqual([p["exposure"] for p in cli.plan_passes(Path(d))], [3, 3, 8])
            passes = cli.plan_passes(Path(d) / "prescan.json", [2, 6, 4])
            self.assertEqual([(p["first_line"], p["exposure"]) for p in passes], [(3338, 2), (8714, 6), (14090, 4)])
            with self.assertRaises(ValueError):
                cli.plan_passes(Path(d), [2, 6])

    def test_picture_of_one_frames_pass(self):
        with tempfile.TemporaryDirectory() as d:
            raw, out = Path(d) / "frame-1.raw", Path(d) / "frame-1.tif"
            raw.write_bytes(bytes(40 * session.LINE_BYTES))
            with contextlib.redirect_stdout(io.StringIO()):
                cli.frame_tiff(raw, out, {"first_line": 3338, "pixels": [900, 910]})
            self.assertEqual(out.stat().st_size - 16 * 10 * 6, len(tiff.header(16, 10, 3600)))  # 40 lines less the 24 of the colour rows


if __name__ == "__main__":
    unittest.main()


class ExposureInBetween(unittest.TestCase):
    def test_a_pass_at_two_and_a_half(self):
        passes = [{"first_line": 3338, "lines": 400, "exposure": 2.5}, {"first_line": 3338, "lines": 400, "exposure": 3}]
        io, result, got = run(passes)
        self.assertEqual(got, {0: 400 * session.LINE_BYTES, 1: 400 * session.LINE_BYTES})
        self.assertEqual(sorted(result["dark_by_exposure"]), [1, 2.5, 3])



class Model135i(Model):
    """The same holder and chip with a 135i's line (5256 pixels) and what its calibration reads."""

    def __init__(self, **model):
        from tests.models.test_135i import BLACK, BLACK_FF, DARK_LINES, WHITE_LINES

        super().__init__(**model)
        self.model = models.OF135I
        self.regs.update({0x32: 0x05, 0x06: 0xF8})
        lit, white = (30000,) * 3, (40000, 41000, 42000)
        line = lambda pixels, black, level: b"".join(struct.pack("<HHH", *(black if i < 31 else level)) for i in range(pixels))
        lines = lambda level: struct.pack("<HHH", *level) * (5256 * 128)
        self.image_data = [line(512, BLACK, lit), line(512, BLACK_FF, lit), line(5184, (0, 0, 0), white),
                           line(512, BLACK, lit), line(512, BLACK_FF, lit), lines(DARK_LINES)]
        self.darks, self.white = lines((520, 620, 630)), lines(WHITE_LINES)
        self.written = []

    def control_out(self, value, index, data, **allow):
        if value & 0xFF == 0x83:
            self.written += [(reg | value & 0x100, v) for reg, v in zip(data[0::2], data[1::2])]
        super().control_out(value, index, data, **allow)

    def control_in(self, value, index, length, brequest=0xA0):
        reply = super().control_in(value, index, length, brequest)
        if length == 2 and (value & 0x100) | (index >> 8) == 0x32:
            return bytes([reply[0] & ~0x08, 0x55])  # bit 3 reads clear on a 135i (97 where the 135 reads 9f)
        return reply

    def bulk_in(self, length, timeout_ms=None):
        if not self.image_data and not self.passes and length == 5256 * 128 * 6:
            # after the vendor's dark lines: the dark lines of every longer exposure, then the white lines (lamp
            # on, the motor in reg 0x02)
            self.image_data = [self.white if self.regs[0x02] & 0x10 else self.darks]
        return super().bulk_in(length, timeout_ms)


class OnA135i(unittest.TestCase):
    """The 135's passes and moves with a 135i's numbers (optiscan/plustek/sequences/scan.py, `own`). Such passes ran on an
    owner's 135i on 2026-12-21 and 22."""

    PASSES = [{"first_line": 0, "lines": 3018, "exposure": 1.5, "dpi": 300, "home": True, "stay": True},
              {"first_line": 30000, "lines": 5500, "exposure": 3, "here": True, "reverse": True, "stay": True},
              {"first_line": 24400, "lines": 5500, "exposure": 2, "here": True, "reverse": True}]

    def run_passes(self, passes, **options):
        io, got = Model135i(), {}

        def sink(number, data):
            got[number] = got.get(number, 0) + len(data)

        run = framescan.FramePasses(io, sink, passes, sleep=io.sleep, clock=io.clock, **options)
        return io, run, run.run(), got

    def test_a_preview_that_stays_and_frames_on_the_way_back(self):
        saved = moves.select
        moves.select = moves.EIGHTH
        try:
            io, run, result, got = self.run_passes(self.PASSES)
        finally:
            moves.select = saved
        line = 5256 * 6
        self.assertEqual(got, {0: 3018 * line, 1: 5500 * line, 2: 5500 * line})
        self.assertEqual([p["lines"] for p in io.passes], [3018, 5500, 5500])
        self.assertEqual([p["lperiod"] for p in io.passes], [20992, 42000, 28000])  # 1.5: the nearest period of whole steps
        self.assertEqual(io.moves, [])  # no idle move: the preview from the home sensor, the frames from where it stopped
        self.assertEqual(io.status() & 0x08, 0x08)  # the last pass had AGOHOME: the holder is home
        writes = lambda reg: [v for r, v in io.written if r == reg]
        self.assertEqual(writes(0x02)[-4:-1], [0x10, 0x14, 0x34])   # forward and stay, backward and stay, backward and home
        # reg 0x15: set by the scan-mode table, cleared by the vendor's writes after the pass that came home
        self.assertEqual(writes(0x15), [0x90, 0x80])
        # regs 0x90-0x92 keep their share of the line: 11000 of 14000 ticks
        self.assertIn((0x91, 33000 >> 8), io.written)
        self.assertIn((0x92, 22000 & 0xFF), io.written)
        self.assertEqual(io.regs[0xA0], 0x09)  # the vendor's again: its quit move is reckoned in half steps
        self.assertIn((0xA0, 0x1B), io.written)  # the passes at 3600 in eighth steps, the chip's return too
        # the dark lines of the longer exposures are a 135i's own: 5256 pixels, its registers
        self.assertEqual({s["width"] for s in io.still if s["lines"] == 128}, {5256})
        self.assertEqual(writes(0x03)[-1], 0x00)  # the lamp off as the vendor's program leaves it

    def test_the_shutter_bit_while_the_run_waits(self):
        io, run, result, got = self.run_passes(self.PASSES[:1], open_end=True)
        writes = lambda reg: [v for r, v in io.written if r == reg]
        self.assertTrue(run.open)
        self.assertEqual(writes(0x15), [0x90, 0x80])
        run.more([{**self.PASSES[2], "first_line": 30000, "exposure": 1.5}])  # dark lines are taken for the first plan's exposures
        self.assertEqual(writes(0x15), [0x90, 0x80, 0x90, 0x80])
        self.assertFalse(run.open)

    def test_what_a_135i_is_not_sent(self):
        io = Model135i()
        for passes, options in (
            ([{"first_line": 0, "lines": 3018, "exposure": 1, "dpi": 300, "home": True}], {}),  # faster than its curve goes
            ([{"first_line": 3338, "lines": 500, "exposure": 2}], {"dpi": 7200}),               # both rows: the driver's run only
        ):
            with self.assertRaises(ValueError):
                framescan.FramePasses(io, None, passes, **options)
        self.assertEqual(framescan.preview_exposure(models.OF135I), 1.5)
        self.assertEqual(io.written, [])

    def test_the_holder_moves_as_on_the_135(self):
        # step periods in time: exposure 1.5 on a 135i is the 135's exposure 1 at 300 dpi, within a tick
        ours = scan.scan_table(scan.HALF, 1.5, 300, session.shape(models.OF135I))
        theirs = scan.scan_table(scan.HALF, 1, 300)
        self.assertAlmostEqual(ours[-1] * 266, theirs[-1] * 400, delta=1000)
        eighth = scan.scan_table(scan.EIGHTH, 3, 3600, session.shape(models.OF135I))
        self.assertEqual(eighth[-1], 42000 // 8)
