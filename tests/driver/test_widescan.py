"""The whole pass at sensor speed 1 (optiscan/plustek/sequences/widescan.py) against the model of
the scanner of test_speedtest.py. It has run on the scanner since 2026-12-08; this shows what the
sequence sends and in which order, not that the scanner agrees. The pass is
cut to LINES lines (the real one is 36219 lines of 62208 bytes)."""

import contextlib
import io
import itertools
import json
import tempfile
import unittest
from pathlib import Path

from optiscan import __main__ as cli
from optiscan.core import tiff
from optiscan.picture import wide as wide_picture
from optiscan.plustek.chip import session
from optiscan.plustek.chip.sequence import Cancelled
from optiscan.plustek.sequences import framescan, scan, widescan
from optiscan.plustek.trials.speedtest import SPEED2_BACK
from tests.driver.test_speedtest import SPEED1, SPEED2, Speed1Model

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
        # there and back over a frame: forward, then backward from where it stopped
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

    def test_a_cancel_in_the_strip_preview_brings_the_holder_home(self):
        # The preview starts at the home sensor and stays ("home" and "stay"): once it has begun the holder is away,
        # and the short pass home after the cancel must not expect the loader bit.
        model = WideModel()

        def sink(number, data):
            raise Cancelled("cancel")

        run = widescan.WideFramePasses(model, sink, [framescan.strip_preview()], sleep=model.sleep, clock=model.clock,
                                       open_end=True)
        with self.assertRaises(Cancelled) as cancelled:
            run.run()
        self.assertEqual(str(cancelled.exception), "cancel")
        self.assertTrue(run.home)
        self.assertEqual(model.place, 0)


class Halved(unittest.TestCase):
    def test_a_pass_is_halved_in_place_and_whole_or_not_at_all(self):
        from unittest import mock

        import numpy as np

        from optiscan.picture import wide
        data = np.arange(5 * 4 * 3, dtype="<u2").reshape(5, 4, 3)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "pass.raw"
            data.tofile(path)
            with mock.patch.object(wide.np, "rint", side_effect=OSError(28, "No space left on device")), self.assertRaises(OSError):
                wide.halve(path, 4)
            self.assertEqual([p.name for p in Path(d).iterdir()], ["pass.raw"])  # nothing half made beside it
            self.assertEqual(path.read_bytes(), data.tobytes())
            self.assertEqual(wide.halve(path, 4, 4), 4)
            got = np.fromfile(path, "<u2").reshape(4, 4, 3)
            self.assertEqual([p.name for p in Path(d).iterdir()], ["pass.raw"])
        self.assertEqual(got[0].tolist(), np.rint((data[0] + data[1]) / 2).astype(int).tolist())
        self.assertEqual((got[2].tolist(), got[3].any()), (data[4].tolist(), False))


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

    def test_the_rows_of_a_backward_pass_are_joined_the_other_way(self):
        """`scan --plan --per-channel`: the exposures of a frame there and back (framescan.frame_sweeps)."""
        passes = framescan.frame_sweeps([{"first_line": 3338, "lines": 40, "sweep": [2, 3, 4]}])
        self.assertEqual([bool(p.get("reverse")) for p in passes], [False, True, False])
        code, files, meta, _ = self.run_it(passes, average=True)
        self.assertEqual(code, 0)
        self.assertEqual([meta["frame-%d.json" % n]["row_distance"] for n in (1, 2, 3)], [2, -2, 2])
        self.assertEqual([meta["frame-%d.json" % n].get("reverse", False) for n in (1, 2, 3)], [False, True, False])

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
    are passed from there with the same calibration. On the model; `oneway` ran so on the scanner 2026-12-12."""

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

    def check_chain(self, passes, position):
        """Every pass starts where the one before stopped, from `position`; returns where the last one stopped."""
        where = position
        for p in passes:
            self.assertTrue(p.get("here"))
            self.assertEqual(p["first_line"], where)
            span = p["lines"] * 3600 // p.get("dpi", 3600)
            where = p["first_line"] - span if p.get("reverse") else p["first_line"] + span
            low = where if p.get("reverse") else p["first_line"]
            self.assertGreaterEqual(low, framescan.LEAST_FIRST_LINE)
            self.assertLessEqual(low + span, session.pass_lines(3600))
        return where

    def test_what_is_not_scanned_is_crossed_quickly_and_the_holder_never_comes_home_in_between(self):
        # frames 4 and 6 only: the way from the far end and frame 5 crossed at 300 dpi, the further exposures of
        # frame 4 and frame 6 back and forth from where the holder stands, home only after the last pass
        frames_ = [{"first_line": 19666, "lines": 5100, "sweep": [2.8, 4.7], "number": 4},
                   {"first_line": 30406, "lines": 5088, "sweep": [2.9, 4.9, 10.8], "number": 6}]
        end = session.pass_lines(3600)
        passes = framescan.from_far_end(frames_)
        self.check_chain(passes, end)
        # run by run (2026-12-13): frame 6's three exposures back and forth, then across frame 5 to frame 4 and its
        # two; the holder no longer crosses back over frame 5 for frame 6's further exposures
        self.assertEqual([(p["frame"], p["pass_of_frame"], bool(p.get("reverse"))) for p in passes],
                         [(2, -1, True), (2, 0, True), (2, 1, False), (2, 2, True), (1, -1, True), (1, 0, True), (1, 1, False)])
        crossings = [p for p in passes if p.get("crossing")]
        self.assertTrue(all(p["dpi"] == 300 and p["exposure"] == 1 for p in crossings))
        self.assertEqual([bool(p.get("stay")) for p in passes], [True] * (len(passes) - 1) + [False])
        for k, f in enumerate(frames_, 1):  # every pass of a frame over the same lines: its own and no more
            mine = [p for p in passes if p["frame"] == k and not p.get("crossing")]
            self.assertEqual([p["exposure"] for p in mine], f["sweep"])
            self.assertEqual(len({(p["at_line"], p["lines"]) for p in mine}), 1)
            self.check_covered(passes, mine, f)
        self.assertNotIn("stay", passes[-1])  # the chip brings the holder home after the last
        self.assertIn("stay", framescan.from_far_end(frames_, stay=True)[-1])  # or it stays for the next scan

    def check_covered(self, passes, mine, f, before=()):
        """The picture of every pass of `mine` (the passes of frame `f`) has the frame's lines, and little more."""
        ahead = {id(p): a for p, a in zip(passes, framescan.ahead_of(passes, before))}
        first, last = zip(*((p["at_line"] + ahead[id(p)], p["at_line"] + p["lines"] + ahead[id(p)]) for p in mine))
        self.assertLessEqual(max(first), f["first_line"])
        self.assertGreaterEqual(min(last), f["first_line"] + f["lines"])
        self.assertGreater(min(first), f["first_line"] - framescan.TURN_SLACK - 24)
        self.assertLess(max(last), f["first_line"] + f["lines"] + framescan.TURN_SLACK + 24)

    def test_where_the_pictures_lie_is_what_the_scanners_showed(self):
        """An owner's 135i on 2026-12-21 (its own passes) and the 135 on 2026-12-13, to 15 lines."""
        pass_ = lambda reverse, dpi=3600, exposure=1: {"reverse": reverse, "dpi": dpi, "exposure": exposure}
        frames_ = [pass_(True, 300, 1.5), pass_(True, exposure=2), pass_(True, 300, 1.5), pass_(True), pass_(False, exposure=2)]
        for got, measured in zip(framescan.ahead_of(frames_)[1::1], (118, None, -2, -102)):
            if measured is not None:
                self.assertLess(abs(got - measured), 15)
        six = [pass_(True)] * 6
        self.assertEqual(set(framescan.ahead_of(six)), {framescan.FAR_END_EARLY})                      # measured 227
        self.assertLess(abs(framescan.ahead_of([pass_(False, 300), pass_(False)], [{}, *six])[-1] - 242), 15)

    STRIP = [{"number": n, "first_line": a - 118, "lines": 5350, "cut": [a, a + 5110, 900, 4400], "pixels": [900, 4400]}
             for n, a in enumerate((3565, 8929, 14300, 19665, 25030, 30400), 1)]

    def test_forward_only(self):
        """The person's choice (Settings, General): no pass of a frame backward, the holder back empty, and by where the
        holder really stands every pass of a frame over the same lines of the film."""
        end = framescan.far_end()
        for sweeps, infrared in (([[2]] * 6, None), ([[2, 4]] * 6, 1800), ([[1, 2, 4]] * 6, 1800),
                                 ([[2], [2], [2, 4], [2, 4], [2, 4], [1]], 1800)):
            chosen = [{**f, "sweep": s} for f, s in zip(self.STRIP, sweeps)]
            for pick in (chosen, chosen[5:], [chosen[0], chosen[2], chosen[5]]):
                plan = framescan.from_where(pick, end, True, infrared, forward=True)
                self.assertTrue(framescan.forward_fits(plan, pick))
                mine = [p for p in plan if p["pass_of_frame"] >= 0 or p.get("infrared")]
                self.assertFalse(any(p.get("reverse") for p in mine))
                at = min(end, session.pass_lines(3600))
                for p, ahead in zip(plan, framescan.ahead_of(plan)):  # one after the other, no way in between
                    self.assertEqual(p["first_line"], at)
                    at += p["lines"] * (3600 // p.get("dpi", 3600)) * (-1 if p.get("reverse") else 1)
                    if p in mine:
                        self.assertLess(abs(p["first_line"] + ahead - p["at_line"]), 30)
                for k, f in enumerate(pick, 1):
                    self.assertEqual([p["exposure"] for p in mine if p["frame"] == k and not p.get("infrared")], f["sweep"])
                    self.assertEqual(sum(1 for p in mine if p["frame"] == k and p.get("infrared")), 1 if infrared else 0)
                    self.assertEqual(len({p["at_line"] for p in mine if p["frame"] == k}), 1)

    def test_forward_only_scan_after_scan(self):
        """Every scan of an open strip begins with a crossing back: the count drifts from the place, "at_line" does not."""
        before, at, chosen = [{"preview": True}], framescan.far_end(), [{**f, "sweep": [2]} for f in self.STRIP]
        for _ in range(4):
            plan = framescan.from_where(chosen, at, True, 1800, before, True)
            self.assertTrue(framescan.forward_fits(plan, chosen, before))
            before += plan
            at = plan[-1]["first_line"] + plan[-1]["lines"] * 2

    def test_a_forward_plan_past_the_end_of_the_pass(self):
        """Every way back moves the later passes along: with several exposures the last ones may leave the whole pass, which
        the run refuses (FramePasses._checked). within_the_pass says so before, for the plan there and back to take its place."""
        end, seen = session.pass_lines(3600), set()
        for sweeps in itertools.product(([1], [1, 2], [1, 2, 4]), repeat=6):
            chosen = [{**f, "sweep": s} for f, s in zip(self.STRIP, sweeps)]
            for start in (None, framescan.far_end()):
                plan = framescan.from_where(chosen, start, True, None, forward=True)
                ends = [p["first_line"] + (0 if p.get("reverse") else p["lines"] * (3600 // p.get("dpi", 3600))) for p in plan]
                self.assertEqual(framescan.within_the_pass(plan), max(ends) <= end)
                seen.add((start is None, framescan.within_the_pass(plan)))
                self.assertTrue(framescan.within_the_pass(framescan.from_where(chosen, start, True)))
        self.assertEqual(len(seen), 4)  # both kinds, from home and from the far end

    def test_a_forward_plan_that_does_not_fit(self):
        chosen = [{**f, "sweep": [2]} for f in self.STRIP]
        plan = framescan.from_where(chosen, framescan.far_end(), True, None, forward=True)
        self.assertTrue(framescan.forward_fits(plan, chosen))
        late = [{**p, "first_line": p["first_line"] + 300} for p in plan]
        self.assertFalse(framescan.forward_fits(late, chosen))                                  # off its place
        self.assertTrue(framescan.forward_fits(late, chosen, [{"exposure": 1}]))                # no preview: nothing is reckoned
        cut = [{**f, "cut": [f["cut"][0] - 400, *f["cut"][1:]]} for f in chosen]
        self.assertFalse(framescan.forward_fits(plan, cut))                                     # its picture not whole

    def test_a_frame_scanned_after_others_is_covered(self):
        """Row by row, each scan of its own in the open run: every crossing and turn before it counts."""
        end, spans = session.pass_lines(3600), {2: 8787, 5: 24916, 6: 30278, 1: 3415}
        run, where = [{"preview": True, "dpi": 300, "exposure": 1.5, "lines": 3019}], end
        for number, sweep in ((5, [2]), (2, [1, 2]), (6, [3]), (1, [1, 2, 4]), (5, [1])):
            f = {"first_line": spans[number], "lines": 5300, "sweep": sweep, "number": number}
            plan = framescan.from_where([f], where, stay=True, before=run)
            self.check_chain(plan, where)
            if number not in (1, 6):  # at the ends of the strip a pass has no more lines to give
                self.check_covered(plan, [p for p in plan if p["pass_of_frame"] >= 0], f, run)
            last = plan[-1]
            where = last["at_line"] + (0 if last.get("reverse") else last["lines"])
            run += plan

    def test_a_run_that_began_without_a_preview_is_planned_as_before(self):
        f = {"first_line": 24700, "lines": 5500, "sweep": [3], "number": 5}
        plan = framescan.from_where([f], 10000, stay=True, before=[{"exposure": 1, "lines": 5500}])
        self.assertLess(abs(plan[-1]["at_line"] - (f["first_line"] - framescan.FAR_END_EARLY)), 12)

    def test_one_frame_from_the_far_end_is_passed_over_its_own_lines_only(self):
        # the author, 2026-12-12: the Scan button of one frame scanned from the far end down to the frame, and every
        # further exposure from the frame up to the far end and back (a pass of 11640 lines for frame 5)
        frame5 = {"first_line": 24700, "lines": 5500, "sweep": [3, 5, 11], "number": 5}
        end = session.pass_lines(3600)
        passes = framescan.from_where([frame5], end, stay=True)
        where = self.check_chain(passes, end)
        self.assertTrue(passes[0]["crossing"] and passes[0]["reverse"] and passes[0]["dpi"] == 300)
        self.assertEqual([(p["pass_of_frame"], bool(p.get("reverse"))) for p in passes[1:]], [(0, True), (1, False), (2, True)])
        self.assertEqual(len({p["lines"] for p in passes[1:]}), 1)
        self.check_covered(passes, passes[1:], frame5)
        self.assertTrue(all("stay" in p for p in passes))
        self.assertEqual(where, passes[1]["at_line"])  # the holder waits at the near end of the frame
        # the next frame on either side goes on from there: forward to frame 6, or backward to frame 1
        frame6 = {"first_line": 30068, "lines": 5500, "sweep": [2.9], "number": 6}
        frame1 = {"first_line": 3040, "lines": 5500, "sweep": [2.9], "number": 1}
        on = framescan.from_where([frame6], where, stay=True)
        self.check_chain(on, where)
        self.assertEqual([(bool(p.get("crossing")), bool(p.get("reverse"))) for p in on], [(True, False), (False, False)])
        back = framescan.from_where([frame1], where, stay=True)
        self.check_chain(back, where)
        self.assertEqual([(bool(p.get("crossing")), bool(p.get("reverse"))) for p in back], [(True, True), (False, True)])
        # a short way to the frame is scanned with it rather than crossed
        near = framescan.from_where([frame5], passes[1]["first_line"] + 120)
        self.assertEqual(len(near), 3)
        self.assertEqual(near[0]["first_line"], passes[1]["first_line"] + 120)
        # a holder among the frames goes to the nearer end of them first
        among = framescan.from_where([frame1, frame6], 20000)
        self.check_chain(among, 20000)
        self.assertEqual([(p["frame"], bool(p.get("crossing")), bool(p.get("reverse"))) for p in among], [(2, True, False), (2, False, True), (1, True, True), (1, False, True)])

    def test_ultra_resolution_runs_forward_and_goes_back_by_crossings(self):
        frame6 = {"first_line": 30068, "lines": 5500, "sweep": [3, 5, 11], "number": 6, "pixels": [200, 10000]}
        end = session.pass_lines(3600)
        for position in (end, None):  # from the far end in the strip, from the home sensor in a run of its own
            passes = framescan.ultra_weave([frame6], position, stay=position is not None)
            scanned = [p for p in passes if not p.get("crossing")]
            self.assertEqual([p["exposure"] for p in scanned], [3, 5, 11])
            self.assertTrue(all(p["dpi"] == 7200 and not p.get("reverse") for p in scanned))
            self.assertEqual(len({(p["first_line"], p["lines"], p["at_line"]) for p in scanned}), 1)  # the same lines each time
            self.assertEqual(scanned[0]["at_line"], 2 * scanned[0]["first_line"])
            self.assertTrue(all(p["dpi"] == 300 and p["reverse"] and p["exposure"] == 1 for p in passes if p.get("crossing")))
            self.assertEqual(["here" in p for p in passes], [position is not None] + [True] * (len(passes) - 1))
            if position is not None:
                self.check_chain(passes, position)
            self.assertEqual("stay" in passes[-1], position is not None)
        self.assertEqual(passes[0]["first_line"], frame6["first_line"])  # the fast move to the frame
        # passes at 7200 are allowed in the strip's run of 3600 with both rows, not in a run of one row
        model, run, result, got = self.open_run()
        passes = framescan.ultra_weave([{**frame6, "first_line": 1000, "lines": 400}], run.position, stay=True)
        run.more(passes)
        self.assertTrue(run.open)
        self.assertEqual(model.moves, [])
        self.assertEqual({n: got[n] for n in range(1, len(passes) + 1)}, {n: p["lines"] * 62208 for n, p in enumerate(passes, 1)})
        self.assertEqual(run.position, passes[-1]["first_line"] + passes[-1]["lines"] // 2)  # the end of the frame
        run.home_now()
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))
        with self.assertRaises(ValueError):
            framescan.FramePasses(None, None, [{"first_line": 1000, "lines": 80, "exposure": 2, "dpi": 7200}])

    def test_the_holder_stays_and_the_next_scan_goes_on_from_there(self):
        model, run, result, got = self.open_run()
        here = run.position
        self.assertEqual(here, 40 * 12)
        frame = {"first_line": 1500, "lines": 600, "sweep": [2.9, 4.9], "number": 2}
        passes = framescan.from_where([frame], here, stay=True)
        self.assertTrue(passes[0]["crossing"] and not passes[0].get("reverse"))  # forward over what lies before the frame
        run.more(passes)
        self.assertTrue(run.open)  # the holder waits where the last pass stopped
        self.assertEqual(run.position, passes[-1]["at_line"])
        self.assertEqual(model.regs[0x32] & 0x80, 0)  # the run is not finished: still the registers of sensor speed 1
        before = {"first_line": 600, "lines": 300, "sweep": [3], "number": 1}
        more = framescan.from_where([before], run.position, stay=True)
        run.more(more)
        self.assertTrue(run.open)
        self.assertEqual(model.moves, [])  # not one fast move
        run.home_now()
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))
        self.assertFalse(run.open)
        self.assertIsNone(run.position)

    def test_frames_whose_margins_overlap_and_a_last_one_past_the_far_end(self):
        # the plan of a preview: each window with its margins, so neighbours overlap and the sixth ends past the pass
        frames_ = [{"first_line": 24600, "lines": 6000, "sweep": [3], "number": 5},
                   {"first_line": 30300, "lines": 6000, "sweep": [3], "number": 6}]
        passes = framescan.from_far_end(frames_)
        self.assertEqual([p["frame"] for p in passes], [2, 1])
        self.assertEqual(passes[0]["first_line"], session.pass_lines(3600))
        self.assertEqual(passes[1]["first_line"], passes[0]["at_line"])  # they meet half way between the frames
        self.assertTrue(0 <= (30600 + 30300) // 2 - framescan.FAR_END_EARLY - passes[0]["at_line"] < 12)  # on whole lines of 300 dpi
        with self.assertRaises(ValueError):
            framescan.from_far_end(frames_[::-1])


    def test_a_preview_weaves_the_exposures_back_and_forth(self):
        frames_ = [{"window": [2000 + 6000 * i, 7000 + 6000 * i, 0, 5184], "sweep": sweep, "number": i + 1}
                   for i, sweep in enumerate([[3, 6], [3], [3, 6, 11], [3, 6]])]
        for position in (None, session.pass_lines(3600)):
            passes = framescan.preview_weave(frames_, position)
            self.assertEqual(["here" in p for p in passes], [position is not None] + [True] * (len(passes) - 1))
            self.assertEqual(["stay" in p for p in passes], [True] * (len(passes) - 1) + [False])  # home only after the last
            self.assertTrue(all(p["dpi"] == 300 for p in passes))
            where = None
            for p in passes:  # each pass starts where the one before stopped
                if where is not None:
                    self.assertEqual(p["first_line"], where)
                where = p["first_line"] - 12 * p["lines"] if p.get("reverse") else ((p["first_line"] if "here" in p else 12 * p["at_line"]) + 12 * p["lines"])
            real = [p for p in passes if not p.get("crossing")]
            for k, f in enumerate(frames_, 1):
                mine = [p for p in real if p["frame"] == k]
                self.assertEqual([p["exposure"] for p in mine], f["sweep"])
                self.assertEqual([p["pass_of_frame"] for p in mine], list(range(len(f["sweep"]))))
                self.assertEqual(len({(p["at_line"], p["lines"]) for p in mine}), 1)  # the same lines every time
            self.assertTrue(all(p["exposure"] == 1 and p["pass_of_frame"] == -1 for p in passes if p.get("crossing")))
            # run by run (frames next to each other with as many exposures, 2026-12-13): each run's exposures back
            # and forth where the holder meets it; a run is crossed again only to get past it after an even number
            order = [(p["frame"], p["pass_of_frame"], bool(p.get("reverse"))) for p in passes]
            self.assertEqual(order, [(1, 0, False), (1, 1, True), (1, -1, False), (2, 0, False), (3, 0, False), (3, 1, True),
                                     (3, 2, False), (4, 0, False), (4, 1, True)] if position is None else
                             [(4, -1, True), (4, 0, True), (4, 1, False), (4, -1, True), (3, 0, True), (3, 1, False),
                              (3, 2, True), (2, 0, True), (1, 0, True), (1, 1, False)])
        self.assertTrue(passes[0]["crossing"] and passes[0]["reverse"])  # from the far end to the last frame

    def test_a_preview_of_frames_beyond_the_holder_goes_forward_past_them_first(self):
        # the holder among the frames after a scan: no way home, a crossing forward past the last frame, then backward
        frames_ = [{"window": [2000 + 6000 * i, 7000 + 6000 * i, 0, 5184], "sweep": [3], "number": i + 1} for i in range(4)]
        here = 14000
        passes = framescan.preview_weave(frames_, here, stay=True)
        self.assertTrue(passes[0]["crossing"] and not passes[0].get("reverse") and passes[0]["first_line"] == here)
        reach = here + 12 * passes[0]["lines"]
        self.assertEqual(passes[1]["first_line"], reach)  # the last frame's stretch begins where the crossing stopped
        self.assertGreaterEqual(reach + framescan.FAR_END_EARLY, framescan.preview_span(frames_[-1]["window"])[1] * 12)
        self.assertEqual([p["frame"] for p in passes[1:]], [4, 3, 2, 1])
        self.assertTrue(all(p.get("reverse") and p.get("here") and p.get("stay") for p in passes[1:]))

    def test_frames_from_the_home_sensor_by_one_fast_move(self):
        # 2026-12-13: from the home sensor the plan of from_where after one fast move, and the holder stays at the end
        frames_ = [{"first_line": 3350, "lines": 5537, "sweep": [3], "number": 1},
                   {"first_line": 19460, "lines": 5537, "sweep": [2.9, 4.9], "number": 4}]
        passes = framescan.from_where(frames_, None, stay=True)
        self.assertNotIn("here", passes[0])  # the fast move to frame 1's stretch
        self.assertEqual(passes[0]["first_line"], frames_[0]["first_line"] - framescan.FAR_END_EARLY)
        self.assertTrue(all(p.get("here") for p in passes[1:]))
        self.assertEqual([(p["frame"], p["pass_of_frame"], bool(p.get("reverse"))) for p in passes],
                         [(1, 0, False), (2, -1, False), (2, 0, False), (2, 1, True)])  # frames 2 and 3 crossed
        self.check_chain(passes[1:], passes[0]["first_line"] + passes[0]["lines"])
        self.assertTrue(all(p.get("stay") for p in passes))
        run = framescan.FramePasses(None, None, passes, open_end=True)  # a run that may be left open
        self.assertEqual(run.passes, passes)

    def test_a_holder_a_little_way_into_the_next_frame_goes_on_without_turning(self):
        # the ▶ of the next row: the holder stopped at the end of the frame before, inside this frame's stretch but
        # before its cut; before 2026-12-13 a crossing of 15 lines back and two turns
        frame = {"first_line": 8714, "lines": 5537, "sweep": [3], "number": 2, "cut": [8914, 14026, 0, 5184]}
        here = 8787
        passes = framescan.from_where([frame], here, stay=True)
        self.assertEqual(len(passes), 1)
        self.assertEqual((passes[0]["first_line"], bool(passes[0].get("reverse"))), (here, False))
        too_far = framescan.from_where([frame], frame["cut"][0] - 10, stay=True)  # past the cut's start: back first
        self.assertTrue(too_far[0]["crossing"] and too_far[0]["reverse"])
        ultra = framescan.ultra_weave([frame], here, stay=True)
        self.assertEqual((len(ultra), ultra[0]["first_line"]), (1, here))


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
