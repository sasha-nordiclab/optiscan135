"""The speed test (optiscan/plustek/trials/speedtest.py) against the model of the scanner in
test_framescan.py, extended for sensor speed 1. It ran on the scanner 2026-12-08; this
shows what the sequence sends and in which order, not that the scanner agrees."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from optiscan import __main__ as cli
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import framescan, quit, scan
from optiscan.plustek.trials import speedtest
from tests.driver.test_afe import TRACES
from tests.driver.test_calibrate import line
from tests.driver.test_framescan import Model

LINES = 40
SPEED2 = {"018": 0x00, "052": 0x0F, "053": 0x02, "054": 0x05, "055": 0x08, "056": 0x0A, "057": 0x0D,
          "05a": 0x62, "05b": 0x22, "070": 0x00, "071": 0x01, "072": 0x01, "073": 0x02}
SPEED1 = {"018": 0x10, "052": 0x0A, "053": 0x0D, "054": 0x0F, "055": 0x02, "056": 0x05, "057": 0x08,
          "05a": 0x2A, "05b": 0x6A, "070": 0x0A, "071": 0x0B, "072": 0x0B, "073": 0x0C}


def front_end_data() -> list:
    t = next(iter(TRACES.values()))
    lit = (30000, 30000, 30000)
    return [line(512, t["black_unit"][0], lit), line(512, t["black_unit"][1], lit),
            line(10368, (0, 0, 0), t["white"]),
            line(512, t["black_gain"][0], lit), line(512, t["black_gain"][1], lit)]


class Speed1Model(Model):
    """Notes every register write in order, and the registers, the scan mode
    and the line length at the start of every pass."""

    def __init__(self, **more):
        super().__init__(long_darks=(), **more)
        self.image_data = front_end_data()
        self.log, self.at_pass, self.reg32_after_set_up = [], [], None

    def control_out(self, value, index, data, **allow):
        if value & 0xFF == 0x83:
            for reg, v in zip(data[0::2], data[1::2]):
                self.log.append(("w", reg | value & 0x100, v))
        elif value == 0x82:
            self.log.append(("table",))
        super().control_out(value, index, data, **allow)

    def start(self):
        before = len(self.passes)
        mode = self.regs[0x01]
        width = self.three(0x85) - self.three(0x82)
        super().start()
        self.log.append(("start", mode))
        if len(self.passes) > before:
            self.at_pass.append({"regs": dict(self.regs), "mode": mode, "bytes": self.data, "width": width,
                                 "log": len(self.log)})


def run_test(first_line=3338, lines=LINES):
    model = Speed1Model()
    got = {}

    def sink(number, data):
        got[number] = got.get(number, 0) + len(data)

    result = speedtest.SpeedTest(model, sink, first_line, lines, sleep=model.sleep, clock=model.clock).run()
    return model, result, got


class TheTwoPasses(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.result, cls.got = run_test()

    def test_the_lines_of_each_pass(self):
        self.assertEqual(self.got, {0: LINES * 62208, 1: LINES * 31104})
        self.assertEqual([p["bytes"] for p in self.model.at_pass], [LINES * 62208, LINES * 31104])
        self.assertEqual([p["width"] for p in self.model.at_pass], [10368, 5184])
        self.assertEqual([p["place"] for p in self.model.passes], [3338 * 2] * 2)  # the same lines
        self.assertEqual([p["lines"] for p in self.model.passes], [LINES] * 2)

    def test_registers_of_the_passes(self):
        wide, normal = (p["regs"] for p in self.model.at_pass)
        for p in self.model.at_pass:  # the pass registers carry 001=02, the scan mode 03 follows at the start
            self.assertEqual(p["regs"][0x01], 0x03)
        ones = [e[2] for e in self.model.log[:self.model.at_pass[0]["log"]] if e[:2] == ("w", 0x01)]
        self.assertEqual(ones[-2:], [0x02, 0x03])
        ones = [e[2] for e in self.model.log[self.model.at_pass[0]["log"]:self.model.at_pass[1]["log"]] if e[:2] == ("w", 0x01)]
        self.assertEqual(ones[-2:], [0x02, 0x03])
        self.assertEqual((wide[0x86], wide[0x87], wide[0x29], wide[0x2A]), (0x28, 0xA3, 0x3E, 0xB7))
        # reg 0x2b from the lines taken while the motor comes up to speed, for lines of 62208 bytes
        table = scan.scan_table(scan.DEFAULT_STEPS, 1, 3600)
        want = scan.buffer_select(table, wide_lperiod := self.model.passes[0]["lperiod"], 62208)
        self.assertEqual(wide[0x2B], want)
        self.assertEqual(wide_lperiod, 14000)
        self.assertEqual((normal[0x86], normal[0x87], normal[0x29], normal[0x2A]), (0x14, 0x63, 0x34, 0x97))
        self.assertEqual(normal[0x2B], scan.buffer_select(table, 14000, 31104))
        self.assertNotEqual(wide[0x2B], normal[0x2B])
        for reg, value in SPEED1.items():
            self.assertEqual(wide[int(reg, 16)], value)
        for reg, value in SPEED2.items():
            self.assertEqual(normal[int(reg, 16)], value)

    def test_both_passes_start_without_the_shading_table(self):
        self.assertEqual([p["mode"] for p in self.model.at_pass], [0x03, 0x03])
        self.assertFalse([e for e in self.model.log if e[0] == "start" and e[1] == 0x23])
        self.assertTrue(all(not s["shading"] for s in self.model.still))

    def test_between_the_passes_the_registers_of_speed_2_are_written(self):
        first, second = self.model.at_pass
        between = [e for e in self.model.log[first["log"]:second["log"]] if e[0] == "w"]
        writes = {}
        for _, reg, value in between:
            writes.setdefault(reg, []).append(value)
        for reg, value in SPEED2.items():
            self.assertEqual(writes[int(reg, 16)][-1], value, reg)
        self.assertEqual(sorted(writes[0x32])[-1] & 0x80, 0x80)
        self.assertEqual(writes[0x32][-1], 0x9D)
        # no register of the sensor speed written in between to the speed-1 value
        for reg, value in SPEED1.items():
            self.assertNotIn(value, writes[int(reg, 16)] if SPEED2[reg] != value else [], reg)
        # the line window of the pass is not touched before the second pass's own registers
        self.assertTrue(first["regs"][0x32] & 0x80 == 0)  # still speed 1 when the first pass starts
        self.assertEqual(second["regs"][0x32] & 0x80, 0x80)

    def test_the_set_up_has_speed_1_and_reg_0x32_as_calibrate_expects(self):
        t = [e for e in self.model.log if e[:2] == ("w", 0x32)]
        self.assertEqual([e[2] for e in t][:2], [0x1F, 0x1D])  # the table, then the run's own write
        self.assertEqual(t[-1][2], 0x9D)

    def test_no_shading_upload_and_no_dark_or_white_lines(self):
        self.assertEqual((self.model.tables, self.model.shading), (0, []))
        self.assertEqual([s for s in self.model.still if s["lines"] == session.SHADING_LINES], [])
        self.assertEqual(self.model.image_data, [])
        self.assertEqual(sorted(self.result["blocks"]), [])

    def test_the_run_ends_as_quit_wants_it(self):
        model = self.model
        self.assertEqual((model.regs[0x01], model.regs[0x32] & 0x80), (0x22, 0x80))
        state = [model.read_reg_for_test(reg) for reg in quit.AFTER_SCAN_REGS]
        # the model does not reproduce reg 0x31 (a real scan reads f7 after the table writes 80) nor reg 0x33
        state[quit.AFTER_SCAN_REGS.index(0x31)] = quit.REG31
        state[quit.AFTER_SCAN_REGS.index(0x33)] = 0x0E
        self.assertIsNone(quit.after_scan_problem(tuple(state)))

    def test_offsets_and_codes(self):
        self.assertEqual(len(self.result["pass_offsets"]), 3)
        self.assertEqual(len(self.result["gains"]), 3)
        self.assertEqual([p["sensor_speed"] for p in speedtest.passes()], [1, 2])


def read_reg_for_test(self, reg):
    return self.control_in(0x8E | (reg & 0x100), (reg & 0xFF) << 8 | 0x22, 2)[0]


Speed1Model.read_reg_for_test = read_reg_for_test


class OtherRunsAreUnchanged(unittest.TestCase):
    """The hooks leave their defaults for every other run: a FramePasses run
    and a plain Scan run are covered by test_framescan.py (what each pass
    sends, shading uploads, mode 23 through the shading flag of the model);
    here only the defaults themselves."""

    def test_defaults(self):
        self.assertEqual((scan.Scan.pass_mode, scan.Scan.pass_swap, scan.Scan.pass_line_bytes), (0x23, {}, session.LINE_BYTES))
        self.assertEqual(scan.buffer_select([100] * 300, 14000), scan.buffer_select([100] * 300, 14000, session.LINE_BYTES))

    def test_a_frame_pass_still_starts_with_the_shading_flag(self):
        model = Speed1Model()
        model.image_data = Model(long_darks=()).image_data
        framescan.FramePasses(model, lambda n, d: None, [{"first_line": 3338, "lines": 40, "exposure": 1}],
                              sleep=model.sleep, clock=model.clock).run()
        self.assertEqual([e[1] for e in model.log if e[0] == "start"][-1], 0x23)
        self.assertEqual(model.at_pass[0]["regs"][0x01], 0x23)


class Command(unittest.TestCase):
    def test_arguments(self):
        calls = []
        names = ("_vendor_app_running", "UsbIo", "run_speedtest", "run_quit")
        saved = {n: getattr(cli, n) for n in names}

        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_speedtest = lambda io, out, *a: calls.append(("speedtest", *a)) or 0
        cli.run_quit = lambda io: calls.append(("quit",)) or 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(["speedtest"])
                cli.main(["speedtest", "--keep", "--lines", "500", "--first-line", "4000"])
        finally:
            for n, f in saved.items():
                setattr(cli, n, f)
        self.assertEqual(calls, [("speedtest", speedtest.FIRST_LINE, speedtest.LINES), ("quit",),
                                 ("speedtest", 4000, 500)])


class RunSpeedtest(unittest.TestCase):
    def run_it(self, model):
        class Io:
            def __init__(self):
                self.m = model

            def __getattr__(self, name):
                return getattr(self.m, name)

            def read_reg(self, reg, brequest=0x04):
                return self.m.read_reg_for_test(reg)

            def join(self):
                pass

        with tempfile.TemporaryDirectory() as d:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()) as err:
                saved = speedtest.SpeedTest.__init__

                def init(self, io_, sink, first_line, lines, **more):
                    saved(self, io_, sink, first_line, lines, sleep=model.sleep, clock=model.clock, **more)

                speedtest.SpeedTest.__init__ = init
                try:
                    code = cli.run_speedtest(Io(), Path(d) / "x", 3338, LINES)
                finally:
                    speedtest.SpeedTest.__init__ = saved
            files = {p.name: p.stat().st_size for p in (Path(d) / "x").iterdir()} if (Path(d) / "x").exists() else {}
            meta = json.loads((Path(d) / "x" / "passes.json").read_text()) if "passes.json" in files else None
        return code, out.getvalue(), err.getvalue(), files, meta

    def test_a_good_run(self):
        model = Speed1Model()
        model.regs[0x32], model.regs[0x33] = 0x9D, 0x0E
        model.regs[0x02] = 0x1C
        model.regs[0x01] = 0x22
        code, out, err, files, meta = self.run_it(model)
        self.assertEqual((code, err), (0, ""))
        self.assertEqual((files["frame-1.raw"], files["frame-2.raw"]), (LINES * 62208, LINES * 31104))
        self.assertEqual(meta["line_pixels"], [10368, 5184])
        self.assertEqual([p["sensor_speed"] for p in meta["passes"]], [1, 2])
        self.assertEqual(len(meta["offsets"]), 3)
        self.assertIn("100 %", out)
        self.assertIn("next: python3 tools/trials/speedtest.py", out)
        self.assertIn("after:", out)

    def test_not_after_load(self):
        model = Speed1Model()
        model.regs[0x01] = 0x03
        code, _, err, files, _ = self.run_it(model)
        self.assertEqual((code, files), (7, {}))
        self.assertIn("nothing sent", err)


if __name__ == "__main__":
    unittest.main()
