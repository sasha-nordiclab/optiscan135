"""The whole pass at sensor speed 1 (optiscan/widescan.py) against the model of
the scanner of test_speedtest.py. Not run on the scanner: this shows what the
sequence sends and in which order, not that the scanner agrees. The pass is
cut to LINES lines (the real one is 36219 lines of 62208 bytes)."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from optiscan import __main__ as cli
from optiscan import framescan, scan, session, shading, tiff, widescan
from optiscan.picture import wide as wide_picture
from optiscan.sequence import Cancelled
from optiscan.speedtest import SPEED2_BACK
from test_speedtest import SPEED1, SPEED2, Speed1Model

LINES = 40
STILL_BYTES = 64 * 62208


class Short(widescan.WideScan):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.pass_lines = LINES


class WideModel(Speed1Model):
    """Also keeps the registers at the start of every scan without the motor."""

    def __init__(self):
        super().__init__()
        self.still_regs = []

    def start(self):
        before = len(self.still)
        regs = dict(self.regs)
        super().start()
        if len(self.still) > before:
            self.still_regs.append(regs)


def run_wide(exposure, dpi=3600, step_select=scan.QUARTER):
    model, got = WideModel(), {}

    def sink(data):
        got["bytes"] = got.get("bytes", 0) + len(data)

    run = Short(model, sink, sleep=model.sleep, clock=model.clock, levels=scan.FLAT, exposure=exposure,
                dpi=dpi, step_select=step_select)
    result = run.run()
    return model, run, result, got


def writes(model, reg, since=0, until=None):
    return [e[2] for e in model.log[since:until] if e[:2] == ("w", reg)]


class Exposure1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.wide, cls.result, cls.got = run_wide(1)

    def test_set_up_has_the_registers_of_speed_1(self):
        first = self.model.log.index(("start", 0x03))
        for reg, value in SPEED1.items():
            self.assertIn(value, writes(self.model, int(reg, 16), 0, first), reg)

    def test_every_start_is_mode_03_and_nothing_is_uploaded(self):
        starts = [e[1] for e in self.model.log if e[0] == "start"]
        self.assertTrue(starts)
        self.assertEqual(set(starts), {0x03})
        self.assertEqual((self.model.tables, self.model.shading), (0, []))
        self.assertEqual([s["shading"] for s in self.model.still], [False] * len(self.model.still))

    def test_the_still_scans(self):
        stills = self.model.still
        self.assertEqual([(s["lines"], s["width"], s["lperiod"], s["lamp"]) for s in stills[-2:]],
                         [(64, 10368, 14000, 0x20), (64, 10368, 14000, 0x30)])
        dark, white = self.model.still_regs[-2:]
        for regs in (dark, white):
            self.assertEqual(regs[0x02], 0x00)  # motor power off
            self.assertEqual((regs[0x86], regs[0x87], regs[0x29], regs[0x2A]), (0x28, 0xA3, 0x3E, 0xB7))
        self.assertEqual(sorted(self.result["blocks"]), ["dark lines", "white lines"])
        for name, data in self.result["blocks"].items():
            self.assertEqual(len(data), STILL_BYTES, name)
        self.assertEqual(self.wide.still_bytes, STILL_BYTES)
        self.assertEqual(sorted(self.result["still_seconds"], key=str), [1, "white"])
        self.assertEqual(len(self.result["dark_offsets"]), 3)

    def test_the_pass(self):
        p = self.model.at_pass[-1]
        self.assertEqual((p["mode"], p["width"], p["bytes"]), (0x03, 10368, LINES * 62208))
        self.assertEqual(self.got["bytes"], LINES * 62208)
        self.assertEqual(self.model.passes[-1]["lines"], LINES)
        regs = p["regs"]
        self.assertEqual((regs[0x86], regs[0x87], regs[0x29], regs[0x2A]), (0x28, 0xA3, 0x3E, 0xB7))
        table = scan.scan_table(scan.QUARTER, 1, 3600)
        self.assertEqual(regs[0x2B], scan.buffer_select(table, 14000, 62208))
        self.assertEqual(self.model.passes[-1]["lperiod"], 14000)
        self.assertEqual(self.model.three(0x25), LINES)
        for reg, value in SPEED1.items():
            self.assertEqual(regs[int(reg, 16)], value, reg)

    def test_the_registers_of_speed_2_are_back(self):
        m = self.model
        self.assertEqual(m.regs[0x32], 0x9D)
        self.assertEqual(writes(m, 0x32)[-1], 0x9D)
        for reg, value in SPEED2.items():
            self.assertEqual(m.regs[int(reg, 16)], value, reg)
        self.assertEqual(len(SPEED2_BACK), len(session.SPEED1) - 1)
        self.assertEqual(self.wide.sensor_speed, 2)

    def test_the_result_and_info(self):
        self.assertEqual(self.result["lines"], self.wide.lines)
        self.assertIn("still_seconds", self.result)
        self.assertIn("dark_offsets", self.result)
        info = widescan.info(self.wide)
        self.assertEqual((info["line_pixels"], info["dpi"], info["exposure"], info["still_lines"]), (10368, 3600, 1, 64))
        self.assertEqual((info["dark"], info["dark_white"], info["white"]), ("dark lines", "dark lines", "white lines"))
        self.assertEqual(len(info["targets"]), 3)


class Exposure2(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.wide, cls.result, cls.got = run_wide(2)

    def test_a_second_dark_block_at_the_line_period_of_the_pass(self):
        m = self.model
        stills = m.still[-3:]
        self.assertEqual([(s["lines"], s["lperiod"], s["lamp"]) for s in stills],
                         [(64, 14000, 0x20), (64, 28000, 0x20), (64, 14000, 0x30)])
        self.assertEqual(sorted(self.result["blocks"]), ["dark lines", "dark lines, exposure 2", "white lines"])
        for regs in m.still_regs[-3:]:
            self.assertEqual((regs[0x02], regs[0x86], regs[0x87], regs[0x29], regs[0x2A]), (0, 0x28, 0xA3, 0x3E, 0xB7))
        # 14000 is written again after the long block, before the white lines
        self.assertEqual(sorted(self.result["still_seconds"], key=str), [1, 2, "white"])
        # 14000 is put back after the long block: the white lines start with it
        lperiod = lambda regs: int.from_bytes(bytes(regs[r] for r in (0x7D, 0x7E, 0x7F)), "big")
        self.assertEqual([lperiod(r) for r in m.still_regs[-3:]], [14000, 28000, 14000])
        self.assertEqual(lperiod(m.regs), 28000)  # the pass's own, written after the white lines

    def test_the_pass(self):
        m = self.model
        self.assertEqual(m.passes[-1]["lperiod"], 28000)
        self.assertEqual(m.at_pass[-1]["bytes"], LINES * 62208)
        table = scan.scan_table(scan.QUARTER, 2, 3600)
        self.assertEqual(m.at_pass[-1]["regs"][0x2B], scan.buffer_select(table, 28000, 62208))
        self.assertEqual(m.regs[0x32], 0x9D)
        self.assertEqual(widescan.info(self.wide)["dark"], "dark lines, exposure 2")


class Dpi7200(unittest.TestCase):
    def test_quarter_steps_and_the_line_count(self):
        model, run, result, got = run_wide(1, dpi=7200)
        self.assertEqual(run.dpi, 7200)
        self.assertEqual(got["bytes"], LINES * 62208)
        self.assertEqual(model.at_pass[-1]["mode"], 0x03)
        self.assertEqual(widescan.info(run)["dpi"], 7200)


class Refusals(unittest.TestCase):
    def test_levels_none(self):
        with self.assertRaises(ValueError):
            widescan.WideScan(None, None, levels=None)

    def test_dpi(self):
        for dpi in (300, 1200, 1800):
            with self.subTest(dpi), self.assertRaises(ValueError):
                widescan.WideScan(None, None, levels=scan.FLAT, dpi=dpi)

    def test_dpi_7200_is_accepted(self):
        w = widescan.WideScan(None, None, levels=scan.FLAT, dpi=7200, step_select=scan.QUARTER)
        self.assertEqual((w.dpi, w.sensor_speed), (7200, 1))


PASSES = [{"first_line": 3338, "lines": 40, "exposure": 2}, {"first_line": 9000, "lines": 40, "exposure": 3}]


def run_frames(passes=PASSES):
    model, got = WideModel(), {}

    def sink(number, data):
        got[number] = got.get(number, 0) + len(data)

    run = widescan.WideFramePasses(model, sink, passes, sleep=model.sleep, clock=model.clock)
    return model, run, run.run(), got


class FramePasses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.wide, cls.result, cls.got = run_frames()

    def test_every_start_is_mode_03_and_nothing_is_uploaded(self):
        starts = [e[1] for e in self.model.log if e[0] == "start" and e[1] & 1]  # the others are the fast moves
        self.assertTrue(starts)
        self.assertEqual(set(starts), {0x03})
        self.assertEqual((self.model.tables, self.model.shading), (0, []))
        self.assertEqual([s["shading"] for s in self.model.still], [False] * len(self.model.still))

    def test_the_still_blocks(self):
        stills = self.model.still
        self.assertEqual([(s["lines"], s["width"], s["lperiod"], s["lamp"]) for s in stills[-4:]],
                         [(64, 10368, 14000, 0x20), (64, 10368, 28000, 0x20), (64, 10368, 42000, 0x20), (64, 10368, 14000, 0x30)])
        self.assertEqual(sorted(self.result["blocks"]),
                         ["dark lines", "dark lines, exposure 2", "dark lines, exposure 3", "white lines"])
        for name, data in self.result["blocks"].items():
            self.assertEqual(len(data), STILL_BYTES, name)
        self.assertEqual(sorted(self.result["still_seconds"], key=str), [1, 2, 3, "white"])

    def test_every_pass_has_its_width_line_period_and_lines(self):
        m = self.model
        self.assertEqual([p["width"] for p in m.at_pass], [10368, 10368])
        self.assertEqual([p["mode"] for p in m.at_pass], [0x03, 0x03])
        self.assertEqual([p["lperiod"] for p in m.passes], [28000, 42000])
        self.assertEqual([p["lines"] for p in m.passes], [40, 40])
        self.assertEqual(self.got, {0: 40 * 62208, 1: 40 * 62208})

    def test_a_fast_move_before_each_pass(self):
        m = self.model
        self.assertEqual(m.moves, [p["first_line"] * 2 - 510 for p in PASSES])
        self.assertEqual([p["place"] for p in m.passes], [p["first_line"] * 2 for p in PASSES])
        self.assertEqual((m.place, m.status()), (0, 0xF8))  # the chip brought the holder home

    def test_registers_of_speed_2_are_written_once_at_the_end(self):
        m = self.model
        self.assertEqual(writes(m, 0x32).count(0x9D), 1)
        self.assertEqual(writes(m, 0x32)[-1], 0x9D)
        last_start = max(i for i, e in enumerate(m.log) if e[0] == "start")
        self.assertEqual([i for i, e in enumerate(m.log) if e == ("w", 0x32, 0x9D)][0] > last_start, True)
        for reg, value in SPEED2.items():
            self.assertEqual(m.regs[int(reg, 16)], value, reg)
        self.assertEqual(self.wide.sensor_speed, 2)

    def test_the_result(self):
        self.assertEqual(len(self.result["passes"]), 2)
        for p in self.result["passes"]:
            self.assertEqual(sorted(p), ["move_seconds", "pass_seconds", "return_seconds"])
        self.assertIn("still_seconds", self.result)

    def test_info(self):
        info = widescan.info(self.wide)
        self.assertEqual(sorted(info["by_exposure"]), ["1", "2", "3"])
        base = self.wide.pixel_gain
        for n in (1, 2, 3):
            self.assertEqual(info["by_exposure"][str(n)]["targets"], [g // n for g in base])
            self.assertEqual(info["by_exposure"][str(n)]["dark"], widescan.dark_name(n))
        self.assertEqual(info["by_exposure"]["2"]["dark"], "dark lines, exposure 2")

    def test_info_of_a_scan_has_its_own_exposure_only(self):
        _, run, _, _ = run_wide(2)
        info = widescan.info(run)
        self.assertEqual(list(info["by_exposure"]), ["2"])
        self.assertEqual(info["by_exposure"]["2"], {"dark": info["dark"], "targets": info["targets"]})

    def test_pass_offsets(self):
        result = {"offsets": [10, 20, 30], "dac_diff": [0, 0, 0]}
        self.assertEqual(len(widescan.pass_offsets(result)), 3)


class FramePassesRefused(unittest.TestCase):
    def test_a_pass_backwards_is_taken_at_3600_only(self):
        # there and back over a frame (framescan.there_and_back): forward, then backward from where it stopped
        back = [dict(PASSES[0], stay=True), dict(PASSES[0], first_line=PASSES[0]["first_line"] + 40, reverse=True, here=True)]
        self.assertEqual(len(widescan.WideFramePasses(None, None, back).passes), 2)
        with self.assertRaises(ValueError):
            widescan.WideFramePasses(None, None, back, dpi=7200)

    def test_forward_chains_and_the_long_exposures_are_accepted(self):
        stay = dict(PASSES[0], stay=True)
        here = dict(PASSES[1], first_line=PASSES[0]["first_line"] + 20, here=True)
        widescan.WideFramePasses(None, None, [stay, here])
        widescan.WideFramePasses(None, None, [dict(PASSES[0], exposure=12)])


class Chain(unittest.TestCase):
    def test_a_chain_of_frames_runs_forward_without_a_return(self):
        passes = [dict(PASSES[0], stay=True), dict(PASSES[1], first_line=PASSES[0]["first_line"] + 20, here=True, exposure=12)]
        model, run, result, got = run_frames(passes)
        self.assertEqual(got, {0: 40 * 62208, 1: 40 * 62208})
        self.assertEqual(len(model.moves), 1)  # one fast move, the second pass begins where the first stopped
        self.assertEqual(model.regs[0x32], 0x9D)
        self.assertEqual(model.place, 0)
        self.assertEqual(sorted(widescan.info(run)["by_exposure"], key=int), ["1", "2", "12"])

    def test_a_cancel_in_a_pass_that_stays_ends_with_the_registers_of_speed_2(self):
        passes = [dict(PASSES[0], stay=True), dict(PASSES[1], first_line=PASSES[0]["first_line"] + 20, here=True)]
        model = WideModel()

        def sink(number, data):
            raise Cancelled("cancel")

        run = widescan.WideFramePasses(model, sink, passes, sleep=model.sleep, clock=model.clock)
        with self.assertRaises(Cancelled):
            run.run()
        self.assertTrue(run.home)
        self.assertEqual(writes(model, 0x32)[-1], 0x9D)  # 0x1d | 0x80
        for reg, value in SPEED2.items():
            self.assertEqual(model.regs[int(reg, 16)], value, reg)


class RunScanFrames(unittest.TestCase):
    """cli.run_scan_frames at sensor speed 1 on the model: the files, and the
    pass developed and cut as a picture."""

    def run_it(self, passes, **more):
        model = WideModel()
        model.regs.update({0x32: 0x9D, 0x33: 0x0E, 0x02: 0x1C, 0x01: 0x22})

        class Io:
            def __getattr__(self, name):
                return getattr(model, name)

            def read_reg(self, reg, brequest=0x04):
                return model.read_reg_for_test(reg)

            def join(self):
                pass

        def make(io_, sink, **more):
            return widescan.WideFramePasses(io_, sink, passes, sleep=model.sleep, clock=model.clock, **more)

        with tempfile.TemporaryDirectory() as d:
            out = Path(d) / "x"
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                code = cli.run_scan_frames(Io(), out, passes, make=make, sensor_speed=1, **more)
            files = {p.name: p.stat().st_size for p in out.iterdir()}
            meta = {n: json.loads((out / n).read_text()) for n in files if n.endswith(".json")}
            tiff_head = (out / "frame-1.tif").read_bytes()[:64] if "frame-1.tif" in files else b""
        return code, files, meta, tiff_head

    def test_files_of_a_wide_run(self):
        passes = [dict(p, pixels=[942, 4432]) for p in PASSES]
        code, files, meta, _ = self.run_it(passes)
        self.assertEqual(code, 0)
        for n in (1, 2):
            self.assertEqual(files["frame-%d-sensor.raw" % n], 40 * 62208)
            self.assertEqual(files["frame-%d.raw" % n], 40 * 62208)
            self.assertIn("frame-%d.json" % n, files)
            self.assertIn("frame-%d.tif" % n, files)
        self.assertNotIn("pass.raw", files)
        self.assertEqual(meta["passes.json"]["sensor_speed"], 1)
        self.assertEqual(meta["passes.json"]["passes"], passes)
        self.assertEqual(sorted(meta["sensor.json"]["by_exposure"]), ["1", "2", "3"])
        self.assertEqual(meta["frame-1.json"]["line_pixels"], 10368)
        self.assertEqual(meta["frame-1.json"]["lines"], 40)

    def test_averaged_frames_are_5184_pixels_and_the_sensor_files_go(self):
        passes = [dict(p, pixels=[942, 4432]) for p in PASSES]
        code, files, meta, _ = self.run_it(passes, average=True)
        self.assertEqual(code, 0)
        for n in (1, 2):
            self.assertNotIn("frame-%d-sensor.raw" % n, files)
            self.assertEqual(files["frame-%d.raw" % n], 40 * 5184 * 6)
            self.assertEqual(meta["frame-%d.json" % n]["line_pixels"], 5184)
            self.assertTrue(meta["frame-%d.json" % n]["averaged"])
        self.assertTrue(meta["passes.json"]["averaged"])

    def test_the_picture_is_as_large_as_a_normal_one(self):
        passes = [dict(p, pixels=[942, 4432]) for p in PASSES]
        code, files, meta, head = self.run_it(passes)
        width = 40 - 24  # less the 24 lines of the colour rows
        self.assertEqual(head, tiff.header(width, 3490, 3600)[:len(head)])
        self.assertEqual(files["frame-1.tif"], len(tiff.header(width, 3490, 3600)) + width * 3490 * 6)


if __name__ == "__main__":
    unittest.main()


class FramePassesAt7200(unittest.TestCase):
    """A scan frame by frame at 7200 lines per inch, both rows of the sensor: eighth steps, as the whole pass at 7200."""

    def test_a_chain_at_7200_runs_on_the_model(self):
        passes = [{"first_line": 3338, "lines": 80, "exposure": 2, "stay": True},
                  {"first_line": 3378, "lines": 80, "exposure": 2, "here": True}]
        model, got = WideModel(), {}
        run = widescan.WideFramePasses(model, lambda n, d: got.__setitem__(n, got.get(n, 0) + len(d)), passes,
                                       sleep=model.sleep, clock=model.clock, dpi=7200)
        self.assertEqual((run.dpi, run.step_select, run.sensor_speed), (7200, scan.EIGHTH, 1))
        run.run()
        self.assertEqual(got, {0: 80 * session.LINE_BYTES * 2, 1: 80 * session.LINE_BYTES * 2})
        self.assertEqual(widescan.info(run)["dpi"], 7200)

    def test_other_dpis_are_refused(self):
        with self.assertRaises(ValueError):
            widescan.WideFramePasses(None, None, PASSES, dpi=1800)

    def test_a_pass_past_the_end_is_refused_in_lines_of_7200(self):
        end = session.pass_lines(3600)
        widescan.WideFramePasses(None, None, [{"first_line": end - 100, "lines": 200, "exposure": 2}], dpi=7200)
        with self.assertRaises(ValueError):
            widescan.WideFramePasses(None, None, [{"first_line": end - 100, "lines": 202, "exposure": 2}], dpi=7200)


class StripWithoutIdleMoves(unittest.TestCase):
    """framescan.strip_preview and from_far_end: the preview from the home sensor leaves the holder away, the frames
    are passed from there with the same calibration. On the model only: nothing of it has run on the scanner."""

    PREVIEW = dict(framescan.strip_preview(), lines=40)

    def open_run(self):
        model, got = WideModel(), {}

        def sink(number, data):
            got[number] = got.get(number, 0) + len(data)

        run = widescan.WideFramePasses(model, sink, [self.PREVIEW], sleep=model.sleep, clock=model.clock, open_end=True)
        return model, run, run.run(), got

    def test_the_preview_starts_at_the_home_sensor_and_stays(self):
        model, run, result, got = self.open_run()
        self.assertEqual(got, {0: 40 * 62208})
        self.assertEqual(model.moves, [])  # no fast move
        self.assertEqual(model.passes[0]["place"], 0)
        self.assertGreater(model.place, 0)  # the holder is not brought home
        self.assertTrue(run.open)
        self.assertEqual(model.regs[0x32] & 0x80, 0)  # still the registers of sensor speed 1: the run is not finished
        self.assertIn("12", widescan.info(run)["by_exposure"])  # dark lines of the longest exposure, for those in between

    def test_the_frames_follow_from_there_and_the_holder_comes_home_once(self):
        model, run, result, got = self.open_run()
        here = 2000  # the model does not know where the lines of a pass lie
        frames_ = [{"first_line": here - 200, "lines": 40, "sweep": [2.9, 4.9], "number": 1},
                   {"first_line": here - 100, "lines": 40, "sweep": [2.9, 4.9], "number": 2}]
        passes = framescan.from_far_end(frames_, here)
        self.assertEqual([(p["frame"], bool(p.get("reverse"))) for p in passes], [(2, True), (1, True), (1, False), (2, False)])
        self.assertTrue(all(p.get("here") for p in passes))
        self.assertEqual([bool(p.get("stay")) for p in passes], [True, True, True, False])
        r = run.more(passes)
        self.assertEqual(len(r["passes"]), 4)
        self.assertEqual(model.moves, [])  # not one fast move in the whole strip
        self.assertEqual({n: got[n] for n in range(1, 5)}, {n: p["lines"] * 62208 for n, p in enumerate(passes, 1)})
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))  # home, the registers of speed 2 back
        self.assertFalse(run.open)

    def test_the_holder_can_be_brought_home_without_a_scan(self):
        model, run, result, got = self.open_run()
        run.home_now()
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))
        self.assertEqual(list(got), [0])  # the data of the short pass home is dropped
        self.assertFalse(run.open)

    def test_what_cannot_follow_is_refused(self):
        model, run, result, got = self.open_run()
        with self.assertRaises(ValueError):
            run.more([{"first_line": 3338, "lines": 40, "exposure": 2}])  # a fast move from the far end
        with self.assertRaises(ValueError):  # without open_end the last pass may not stay
            widescan.WideFramePasses(None, None, [self.PREVIEW])
        with self.assertRaises(ValueError):  # only the first pass starts at the home sensor
            widescan.WideFramePasses(None, None, [dict(PASSES[0]), dict(self.PREVIEW)], open_end=True)

    def test_when_not_every_frame_goes_on_the_holder_comes_home_first(self):
        frames_ = [{"first_line": 19666, "lines": 5100, "sweep": [2.8, 4.7], "number": 4},
                   {"first_line": 30406, "lines": 5088, "sweep": [2.9, 4.9, 10.8], "number": 6}]
        passes = framescan.from_far_end(frames_)
        self.assertEqual(passes[0]["first_line"], session.pass_lines(3600))  # from where the holder stands
        self.assertEqual(passes[0]["at_line"] + passes[0]["lines"], passes[0]["first_line"])
        self.assertEqual(passes[1]["first_line"], passes[0]["at_line"])  # the strip in between is passed whole
        third = [p for p in passes if p["pass_of_frame"] == 2]
        self.assertEqual([(p["frame"], bool(p.get("here"))) for p in third], [(2, False)])  # a move from home
        self.assertNotIn("stay", passes[3])  # the pass before it lets the chip bring the holder home


class DarkLinesBetween(unittest.TestCase):
    def test_an_exposure_without_dark_lines_lies_between_its_neighbours(self):
        by = {"1": {"dark": "d1", "targets": [300, 300, 300]}, "12": {"dark": "d12", "targets": [25, 25, 25]}}
        (lo, hi), targets = wide_picture.between(by, 6.5)
        self.assertEqual((lo[0], hi[0]), ("1", "12"))
        self.assertAlmostEqual(lo[1], 0.5)
        self.assertAlmostEqual(hi[1], 0.5)
        self.assertAlmostEqual(targets[0], 300 / 6.5)
        with self.assertRaises(KeyError):
            wide_picture.between({"1": by["1"]}, 3)
