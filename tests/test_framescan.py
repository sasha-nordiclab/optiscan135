"""The scan frame by frame against a model of the scanner. No recording has
such a scan and none has been run: the model answers as the recordings and
the runs on the scanner did for the parts they share (status bits around a
scan with motor power off, a fast move, a pass, the return to the home
sensor), so this shows that the sequence hangs together, not that the scanner
agrees."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from optiscan import __main__ as cli
from optiscan import framescan, scan, session, shading, tiff
from optiscan.sequence import Aborted
from test_afe import TRACES
from test_calibrate import image_data
from test_scan import DARK, WHITE, block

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
                                                        # (a guess: no cancel in such a pass has run on the scanner)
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
    """The frames by quick passes at 300 dpi: not the vendor's; run once on the scanner (docs/protocol.md)."""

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

    def test_groups_of_there_and_back_passes(self):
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



class ThereAndBack(unittest.TestCase):
    """framescan.there_and_back: the later passes of the frames of a run back and forth, the holder home only at the end."""

    FRAMES = [{"number": 2, "first_line": 9000, "lines": 5500, "sweep": [3, 6, 8]},
              {"number": 3, "first_line": 14600, "lines": 5500, "sweep": [2, 4, 8]},
              {"number": 5, "first_line": 26000, "lines": 5500, "sweep": [2, 5]}]

    @staticmethod
    def said(p):
        return (p["frame"], p["pass_of_frame"], p["exposure"], p["first_line"], p["at_line"], p["lines"],
                "".join(k[0] for k in ("reverse", "here", "stay") if p.get(k)))

    def test_a_run_goes_forward_back_and_forward_and_home_once(self):
        passes = framescan.there_and_back(self.FRAMES)
        self.assertEqual([self.said(p) for p in passes], [
            (1, 0, 3, 9000, 9000, 5550, "s"), (2, 0, 2, 14550, 14550, 5550, "hs"),      # forward over frames 2 and 3
            (2, 1, 4, 20100, 14550, 5550, "rhs"), (1, 1, 6, 14550, 9000, 5550, "rhs"),  # back from the far end
            (1, 2, 8, 9000, 9000, 5550, "hs"), (2, 2, 8, 14550, 14550, 5550, "h"),      # forward again, then home
            (3, 0, 2, 26000, 26000, 5500, "s"), (3, 1, 5, 31500, 26000, 5500, "rh")])   # frame 5 alone: there and back
        framescan.FramePasses(None, None, passes)  # the order the driver takes: every "here" after a "stay", home at the end

    def test_a_frame_without_the_next_exposure_sends_the_holder_home(self):
        frames = [dict(self.FRAMES[0]), dict(self.FRAMES[1], sweep=[2])]
        passes = framescan.there_and_back(frames)
        self.assertEqual([self.said(p) for p in passes], [
            (1, 0, 3, 9000, 9000, 5550, "s"), (2, 0, 2, 14550, 14550, 5550, "h"),  # home after the run
            (1, 1, 6, 9000, 9000, 5500, "s"), (1, 2, 8, 14500, 9000, 5500, "rh")])  # frame 2 alone: forward after a move, then back
        self.assertEqual(framescan.there_and_back([dict(f, sweep=f["sweep"][:1]) for f in self.FRAMES]),
                         framescan.chain_sweeps([dict(f, sweep=f["sweep"][:1]) for f in self.FRAMES]))  # no OptiScan: the chain as it was

class ChainForward(unittest.TestCase):
    """framescan.chain_sweeps: frames next to each other in one go forward, no return between them."""

    FRAMES = [{"number": 1, "first_line": 3338, "lines": 5549, "sweep": [3]},
              {"number": 2, "first_line": 8714, "lines": 5537, "sweep": [3, 8]},
              {"number": 3, "first_line": 14090, "lines": 5525, "sweep": [2]},
              {"number": 5, "first_line": 24842, "lines": 5500, "sweep": [3]}]

    def test_the_shape(self):
        passes = framescan.chain_sweeps(self.FRAMES)
        chain = [p for p in passes if p["pass_of_frame"] == 0]
        self.assertEqual([(p.get("here", False), p.get("stay", False)) for p in chain],
                         [(False, True), (True, True), (True, False), (False, False)])  # frame 4 left out: a run of its own
        for a, b in zip(chain[:2], chain[1:3]):  # no gap and no overlap within the run
            self.assertEqual(a["at_line"] + a["lines"], b["at_line"])
        self.assertEqual(chain[0]["at_line"], 3338)
        self.assertEqual(chain[2]["at_line"] + chain[2]["lines"], 14090 + 5525)
        self.assertEqual((chain[3]["at_line"], chain[3]["lines"]), (24842, 5500))
        extra = passes[len(chain):]
        self.assertEqual([(p["frame"], p["pass_of_frame"], p["exposure"], p["at_line"], p["lines"]) for p in extra],
                         [(2, 1, 8, chain[1]["at_line"], chain[1]["lines"])])
        self.assertNotIn("here", extra[0])
        self.assertNotIn("stay", extra[0])

    def test_the_second_exposures_of_frames_next_to_each_other_go_in_one_run_too(self):
        frames = [{**f, "sweep": [3, 6]} for f in self.FRAMES[:3]]
        passes = framescan.chain_sweeps(frames)
        second = [p for p in passes if p["pass_of_frame"] == 1]
        self.assertEqual([(p.get("here", False), p.get("stay", False)) for p in second], [(False, True), (True, True), (True, False)])
        first = [p for p in passes if p["pass_of_frame"] == 0]
        self.assertEqual([(p["at_line"], p["lines"]) for p in second], [(p["at_line"], p["lines"]) for p in first])

    def test_on_the_model_one_move_for_the_run_and_home_at_the_end(self):
        passes = framescan.chain_sweeps(self.FRAMES[:3])
        io, result, got = run(passes)
        self.assertEqual(len(io.moves), 2)  # to the first frame, and for the extra pass of frame 2
        self.assertEqual([p["lines"] for p in io.passes], [p["lines"] for p in passes])
        self.assertEqual([p["place"] for p in io.passes[1:3]], [io.passes[0]["place"] + 2 * passes[0]["lines"],
                                                                io.passes[0]["place"] + 2 * (passes[0]["lines"] + passes[1]["lines"])])
        self.assertEqual((io.place, io.status() & 0xF8), (0, 0xF8))
        self.assertEqual(got, {n: p["lines"] * session.LINE_BYTES for n, p in enumerate(passes)})

    def test_a_preview_in_one_go(self):
        frames = [{"number": n, "window": [w, w + 5112, 940, 4430], "sweep": [3.3]} for n, w in enumerate((3648, 9012, 14388), 1)]
        passes = framescan.chain_sweeps(frames, framescan.PREVIEW_DPI)
        self.assertEqual([p.get("here", False) for p in passes], [False, True, True])
        self.assertEqual(passes[0]["first_line"], framescan.preview_start(passes[0]["at_line"], 3.3))
        io = Model()
        bulk_in = io.bulk_in
        io.bulk_in = lambda length, timeout_ms=None: bulk_in(length, timeout_ms) if io.image_data and len(io.image_data[0]) == length else (io.image_data.clear(), bulk_in(length, timeout_ms))[1]
        framescan.scan_frames(io, lambda n, d: None, passes, sleep=io.sleep, clock=io.clock, dpi=300)
        self.assertEqual(len(io.moves), 1)
        self.assertEqual((io.place, io.status() & 0xF8), (0, 0xF8))


class ChainAt7200(unittest.TestCase):
    """chain_sweeps at 7200: the frames' lines at 7200, each move to a whole line of 3600."""

    def test_moves_go_to_lines_of_3600_and_the_chain_runs_on(self):
        frames = [{"number": 1, "first_line": 6677, "lines": 11098, "sweep": [3]},
                  {"number": 2, "first_line": 17428, "lines": 11074, "sweep": [3, 8]}]
        passes = framescan.chain_sweeps(frames, 7200)
        first, second, extra = passes[0], passes[1], passes[2]
        self.assertEqual((first["first_line"], first["at_line"]), (3338, 6676))
        self.assertTrue(first["stay"] and second["here"])
        self.assertEqual(second["first_line"], second["at_line"] // 2)
        self.assertEqual(first["at_line"] + first["lines"], second["at_line"])  # no gap between the frames
        self.assertEqual((extra["pass_of_frame"], extra["first_line"], extra["at_line"] % 2), (1, extra["at_line"] // 2, 0))
        framescan.FramePasses(None, None, passes, dpi=7200)  # within the whole pass
