"""The session command runs its steps in order and ends at the first that fails."""

import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from optiscan import __main__ as cli
from optiscan.plustek import models
from optiscan.plustek.sequences import scan


def session(codes: dict) -> tuple[int, list]:
    ran = []

    def step(name):
        def run():
            ran.append(name)
            return codes.get(name, 0)
        return name, run

    steps = [step(name) for name in ("start", "load", "scan", "quit")]
    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
        code = cli.run_session(None, Path("unused"), 1.0, steps)
    return code, ran


class Session(unittest.TestCase):
    def test_all_steps_in_order(self):
        self.assertEqual(session({}), (0, ["start", "load", "scan", "quit"]))

    def test_ends_at_the_first_failure(self):
        self.assertEqual(session({"load": 8}), (8, ["start", "load"]))
        self.assertEqual(session({"scan": 5}), (5, ["start", "load", "scan"]))

    def test_real_steps_are_the_four_commands(self):
        calls = []
        names = ("run_start", "run_load", "run_scan", "run_quit")
        saved = {name: getattr(cli, name) for name in names}
        try:
            for name in names:
                setattr(cli, name, lambda *a, name=name: calls.append((name, a)) or 0)
            with contextlib.redirect_stdout(io.StringIO()):
                code = cli.run_session("io", Path("out"), 7.0)
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        self.assertEqual(code, 0)
        self.assertEqual(calls, [
            ("run_start", ("io",)), ("run_load", ("io", 7.0)),
            ("run_scan", ("io", Path("out"), scan.DEFAULT_STEPS, scan.FLAT, 2, 3600)), ("run_quit", ("io",)),
        ])


class ScanAndEject(unittest.TestCase):
    def run_with(self, scan_code: int) -> tuple[int, list]:
        calls = []
        saved = cli.run_scan, cli.run_quit
        cli.run_scan = lambda *a: calls.append(("scan", a)) or scan_code
        cli.run_quit = lambda *a: calls.append(("quit", a)) or 0
        try:
            code = cli.run_scan_and_eject("io", Path("out"))
        finally:
            cli.run_scan, cli.run_quit = saved
        return code, calls

    def test_quit_follows_a_good_scan(self):
        self.assertEqual(self.run_with(0), (0, [("scan", ("io", Path("out"), scan.DEFAULT_STEPS, scan.FLAT, 2, 3600)), ("quit", ("io",))]))

    def test_nothing_follows_a_scan_that_failed(self):
        self.assertEqual(self.run_with(5), (5, [("scan", ("io", Path("out"), scan.DEFAULT_STEPS, scan.FLAT, 2, 3600))]))


class Flags(unittest.TestCase):
    """What the scan command asks for, without a scanner."""

    def asked(self, *argv):
        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        calls = []
        names = ("_vendor_app_running", "UsbIo", "run_scan", "run_scan_and_eject", "run_session")
        saved = {name: getattr(cli, name) for name in names}
        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_scan = lambda io, out, *a, **k: calls.append(("scan", *a, k)) or 0
        cli.run_scan_and_eject = lambda io, out, *a, **k: calls.append(("scan and eject", *a, k)) or 0
        cli.run_session = lambda io, out, wait, **k: calls.append(("session", k["step_select"], k["levels"], k["exposure"], k["dpi"],
                                                                   {key: k[key] for key in ("sensor_speed", "average") if k.get("sensor_speed") == 1})) or 0
        self.said = io.StringIO()
        try:
            with contextlib.redirect_stderr(io.StringIO()), contextlib.redirect_stdout(self.said):
                cli.main(list(argv))
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        return calls

    def test_defaults(self):
        self.assertEqual(self.asked("scan"), [("scan and eject", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {"sensor_speed": 1, "average": True})])
        self.assertEqual(self.asked("session"), [("session", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {"sensor_speed": 1, "average": True})])
        self.assertEqual(self.said.getvalue(), "")  # no fallback, no line

    def test_ultra_resolution_keeps_both_rows(self):
        self.assertEqual(self.asked("scan", "--ultra-resolution"),
                         [("scan and eject", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {"sensor_speed": 1, "average": False})])
        self.assertEqual(self.asked("session", "--ultra-resolution")[0][-1], {"sensor_speed": 1, "average": False})

    def test_speed_2_where_speed_1_cannot_run_with_one_line_saying_why(self):
        for argv, why in ((("--dpi", "300"), "--dpi below 3600"), (("--vendor-levels",), "--vendor-levels"),
                          (("--open-light",), "--open-light"), (("--after-pass",), "--after-pass without --plan")):
            calls = self.asked("scan", *argv)
            self.assertNotIn("sensor_speed", calls[0][-1], argv)
            lines = self.said.getvalue().splitlines()
            self.assertEqual(len(lines), 1, argv)
            self.assertIn(why, lines[0])
        self.assertEqual(self.asked("session", "--vendor-levels")[0][-1], {})
        self.assertEqual(self.asked("scan", "--sensor-speed", "2")[0][-1], {})
        self.assertEqual(self.said.getvalue(), "")  # asked for speed 2: nothing to explain

    def test_the_vendors_pass(self):
        self.assertEqual(self.asked("scan", "--half-steps", "--vendor-levels", "--keep"), [("scan", scan.HALF, None, 1, 3600, {})])
        self.assertEqual(self.asked("scan", "--exposure", "1"), [("scan and eject", scan.DEFAULT_STEPS, scan.FLAT, 1, 3600, {"sensor_speed": 1, "average": True})])

    def test_a_lower_resolution_is_made_in_half_steps(self):
        self.assertEqual(self.asked("scan", "--dpi", "300", "--exposure", "1"),
                         [("scan and eject", scan.HALF, scan.FLAT, 1, 300, {})])
        self.assertEqual(self.asked("session", "--dpi", "600"), [("session", scan.HALF, scan.FLAT, 2, 600, {})])
        with self.assertRaises(SystemExit):
            self.asked("scan", "--dpi", "500")

    def test_open_light_keeps_the_vendors_exposure(self):
        self.assertEqual(self.asked("scan", "--open-light"), [("scan and eject", scan.DEFAULT_STEPS, scan.OPEN_LIGHT, 1, 3600, {})])

    def test_longer_exposure_needs_the_default_levels(self):
        with self.assertRaises(SystemExit):
            self.asked("scan", "--vendor-levels", "--exposure", "2")


class SecondScan(unittest.TestCase):
    """A scan from the state a pass leaves is asked for by name only."""

    def asked(self, *argv):
        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        calls = []
        names = ("_vendor_app_running", "UsbIo", "run_scan", "run_quit", "run_meter")
        saved = {name: getattr(cli, name) for name in names}
        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_scan = lambda io, out, *a, **k: calls.append(("scan", *a, k)) or 0
        cli.run_quit = lambda io: calls.append(("quit",)) or 0
        cli.run_meter = lambda raw, out=None: calls.append(("meter", raw.name, out is not None)) or 0
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cli.main(list(argv))
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        return calls

    def test_scan_after_a_pass(self):
        self.assertEqual(self.asked("scan", "--after-pass", "--exposure", "3"),
                         [("scan", scan.DEFAULT_STEPS, scan.FLAT, 3, 3600, {"after_pass": True}), ("quit",)])  # speed 1 not run after a pass: speed 2
        self.assertEqual(self.asked("scan", "--keep"), [("scan", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {"sensor_speed": 1, "average": True})])

    def test_scan_at_sensor_speed_1_is_asked_for_by_name_and_only_where_it_goes(self):
        self.assertEqual(self.asked("scan", "--sensor-speed", "1", "--exposure", "2"),
                         [("scan", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {"sensor_speed": 1, "average": True}), ("quit",)])
        self.assertEqual(self.asked("scan", "--sensor-speed", "1", "--ultra-resolution"),
                         [("scan", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {"sensor_speed": 1, "average": False}), ("quit",)])
        self.assertEqual(self.asked("scan", "--sensor-speed", "2"), [("scan", scan.DEFAULT_STEPS, scan.FLAT, 2, 3600, {}), ("quit",)])

    def test_prescan_is_a_quick_pass_that_keeps_the_holder_and_measures(self):
        quick = ("scan", scan.HALF, scan.FLAT, 1, 300)
        self.assertEqual(self.asked("prescan"), [(*quick, {"after_pass": False}), ("meter", "pass.raw", True)])
        self.assertEqual(self.asked("prescan", "--after-pass")[0], (*quick, {"after_pass": True}))


class PerChannel(unittest.TestCase):
    def parse(self, *argv):
        err = io.StringIO()
        saved = cli._vendor_app_running
        cli._vendor_app_running = lambda: True  # stop after the parser: nothing may reach a scanner
        try:
            with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
                try:
                    code = cli.main(list(argv))
                except SystemExit as e:
                    return "error", err.getvalue()
        finally:
            cli._vendor_app_running = saved
        return code, err.getvalue()

    def test_the_programs_that_hold_the_scanner(self):
        for name in ("VueScan", "SilverFast", "QuickScan Plus"):
            err = io.StringIO()
            with mock.patch.object(cli, "scan_app_running", return_value=name), contextlib.redirect_stderr(err), \
                    mock.patch.object(cli.UsbIo, "open", side_effect=AssertionError("opened")):
                self.assertEqual(cli.main(["load"]), 3)
            self.assertEqual(err.getvalue(), f"{name} is running; quit it first.\n")

    def test_no_infrared_on_a_135(self):
        """A normal scan of seven minutes was made, without a word of the infrared asked for."""
        for command in ("scan", "session"):
            err = io.StringIO()
            args = cli._parser().parse_args([command, "--infrared"])
            cli._check(args, cli._parser())
            with contextlib.redirect_stderr(err):
                self.assertEqual(cli._command(mock.Mock(model=models.OF135, spec=["model"]), args), 7)
            self.assertIn("no infrared light", err.getvalue())

    def test_parser_errors(self):
        for argv in (("--per-channel",), ("--channel-exposures", "2,3,4"),
                     ("--plan", "x", "--channel-exposures", "2,3,4"),
                     ("--plan", "x", "--per-channel", "--exposures", "3,3"),
                     ("--plan", "x", "--per-channel", "--channel-exposures", "2,3"),
                     ("--plan", "x", "--per-channel", "--channel-exposures", "2,5,4"),
                     ("--plan", "x", "--per-channel", "--channel-exposures", "a,b,c")):
            self.assertEqual(self.parse("scan", *argv)[0], "error", argv)
        self.assertEqual(self.parse("scan", "--plan", "x", "--per-channel", "--channel-exposures", "2,12,4")[0], 3)
        for argv in (["--plan", "x", "--repeat", "3"], ["--plan", "x", "--ultra", "--repeat", "9"], ["--ultra"], ["--plan", "x", "--ultra", "--per-channel"], ["--plan", "x", "--ultra", "--exposures", "3,3"]):
            self.assertEqual(self.parse("scan", *argv)[0], "error", argv)

    def test_sensor_speed_1_goes_with_3600_and_7200_and_the_plain_scan_only(self):
        for argv in (["--dpi", "300"], ["--dpi", "1800"], ["--vendor-levels"], ["--open-light"], ["--after-pass"],
                     ["--plan", "x", "--vendor-levels"], ["--plan", "x", "--open-light"],
                     ["--ultra-resolution", "--plan", "x", "--ultra"], ["--ultra-resolution", "--plan", "x", "--per-channel"],
                     ["--ultra-resolution", "--dpi", "300"], ["--ultra-resolution", "--vendor-levels"],
                     ["--ultra-resolution", "--open-light"], ["--ultra-resolution", "--after-pass"]):
            self.assertEqual(self.parse("scan", "--sensor-speed", "1", *argv)[0], "error", argv)
        for argv in (["--dpi", "3600"], ["--dpi", "7200"], ["--strip"], ["--mirror"], ["--plan", "x"], ["--plan", "x", "--after-pass"],
                     ["--plan", "x", "--ultra"], ["--plan", "x", "--per-channel"], ["--ultra-resolution", "--plan", "x"]):
            self.assertEqual(self.parse("scan", "--sensor-speed", "1", *argv)[0], 3, argv)  # past the parser: QuickScan check

    def test_ultra_resolution_does_not_go_with_speed_2(self):
        self.assertEqual(self.parse("scan", "--ultra-resolution", "--sensor-speed", "2")[0], "error")
        self.assertEqual(self.parse("session", "--ultra-resolution", "--dpi", "600")[0], "error")
        self.assertEqual(self.parse("session", "--ultra-resolution", "--vendor-levels")[0], "error")

    def plan(self, d, sweep=True):
        frames = [{"pass": {"first_line": 3338, "lines": 300, "pixels": [10, 200], **({"sweep": [3, 4], "channel_exposures": [3, 4, 12]} if sweep else {})}},
                  {"pass": {"first_line": 8714, "lines": 300, "pixels": [10, 200], **({"sweep": [2], "channel_exposures": [2, 2, 2]} if sweep else {})}}]
        (Path(d) / "prescan.json").write_text(json.dumps({"frames": frames}))
        return Path(d)

    def test_plan_sweeps(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.plan(d)
            passes = cli.plan_sweeps(path)
            self.assertEqual([(p["frame"], p["pass_of_frame"], p["exposure"]) for p in passes], [(1, 0, 3), (1, 1, 4), (2, 0, 2)])
            self.assertEqual(passes[0]["window_pixels"], [10, 200])
            self.assertEqual(cli.plan_sweeps(path / "prescan.json"), passes)
            over = cli.plan_sweeps(path, [6, 2, 6])
            self.assertEqual([p["exposure"] for p in over], [2, 6, 2, 6])
            self.assertEqual([(p["frame"], p["exposure"]) for p in cli.plan_sweeps(path, only=[2])], [(2, 2)])
            with self.assertRaises(ValueError):
                cli.plan_sweeps(path, only=[3])
            ultra = cli.plan_sweeps(path, ultra=True)
            self.assertEqual([(p["frame"], p["pass_of_frame"], p["exposure"]) for p in ultra], [(1, 0, 3), (1, 1, 12), (2, 0, 2), (2, 1, 2)])
            self.assertFalse(any(k in p for p in ultra for k in ("reverse", "stay", "here")))
            self.assertEqual([p["first_line"] for p in ultra], [3338, 3338, 8714, 8714])
            self.assertEqual([p["exposure"] for p in cli.plan_sweeps(path, [4, 6, 8], [1], ultra=True)], [4, 8])
            again = cli.plan_sweeps(path, only=[1], ultra=True, repeat=5)
            self.assertEqual([(p["pass_of_frame"], p["exposure"], p["first_line"]) for p in again], [(n, 3, 3338) for n in range(5)])

    def test_a_plan_without_sweep(self):
        with tempfile.TemporaryDirectory() as d:
            path = self.plan(d, sweep=False)
            with self.assertRaises(ValueError) as e:
                cli.plan_sweeps(path)
            self.assertIn("optiscan meter", str(e.exception))
            self.assertIn(d, str(e.exception))
            self.assertEqual(len(cli.plan_sweeps(path, [2, 3, 3])), 4)


class PlanAtSensorSpeed1(unittest.TestCase):
    """scan --plan --sensor-speed 1 reaches the frame by frame scan, with the keyword only there."""

    def asked(self, plan, *argv):
        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        calls = []
        names = ("_vendor_app_running", "UsbIo", "run_scan_frames", "run_scan_frames_and_eject")
        saved = {name: getattr(cli, name) for name in names}
        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_scan_frames = lambda io, out, passes, *a, **k: calls.append(("frames", [p["exposure"] for p in passes], *a, k)) or 0
        cli.run_scan_frames_and_eject = lambda io, out, passes, *a, **k: calls.append(("frames and eject", [p["exposure"] for p in passes], *a, k)) or 0
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                cli.main(["scan", "--plan", str(plan), *argv])
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        return calls

    def test_the_call(self):
        with tempfile.TemporaryDirectory() as d:
            frames = [{"pass": {"first_line": 3338, "lines": 300, "exposure": e, "pixels": [10, 200]}} for e in (3, 4)]
            (Path(d) / "prescan.json").write_text(json.dumps({"frames": frames}))
            self.assertEqual(self.asked(d, "--sensor-speed", "1"), [("frames and eject", [3, 4], False, {"mirror": False, "sensor_speed": 1, "average": True})])
            self.assertEqual(self.asked(d, "--keep", "--after-pass"),
                             [("frames", [3, 4], True, {"mirror": False, "sensor_speed": 1, "average": True})])  # the default
            self.assertEqual(self.asked(d, "--ultra-resolution", "--keep"),
                             [("frames", [3, 4], False, {"mirror": False, "sensor_speed": 1, "average": False})])
            self.assertEqual(self.asked(d, "--sensor-speed", "1", "--exposures", "2,6")[0][1], [2, 6])
            # speed 2 only when asked for: the vendor's one row
            self.assertEqual(self.asked(d, "--sensor-speed", "2"), [("frames and eject", [3, 4], False, {"mirror": False})])
            self.assertEqual(self.asked(d, "--sensor-speed", "2", "--keep"), [("frames", [3, 4], False, {"mirror": False})])

    def test_after_pass_without_a_plan_is_refused_at_speed_1_and_says_so(self):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), self.assertRaises(SystemExit):
            cli.main(["scan", "--sensor-speed", "1", "--after-pass"])
        self.assertIn("not been run", err.getvalue())


class BadInput(unittest.TestCase):
    def run_main(self, *argv):
        err = io.StringIO()
        with contextlib.redirect_stderr(err), contextlib.redirect_stdout(io.StringIO()):
            try:
                code = cli.main(list(argv))
            except SystemExit as e:
                code = e.code
        return code, err.getvalue()

    def test_a_mistyped_exposure_list_is_a_usage_error(self):
        code, text = self.run_main("scan", "--plan", "x", "--exposures", "3,x,6")
        self.assertEqual(code, 2)
        self.assertIn("--exposures", text)

    def test_ctrl_c_prints_one_line_and_sends_nothing(self):
        def interrupted(argv=None):
            raise KeyboardInterrupt

        saved = cli._main
        cli._main = interrupted
        try:
            code, text = self.run_main()
        finally:
            cli._main = saved
        self.assertEqual(code, 130)
        self.assertEqual(text.count("\n"), 1)
        self.assertIn("switch it off", text)


if __name__ == "__main__":
    unittest.main()
