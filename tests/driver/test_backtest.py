"""The trial of a pass backwards (optiscan/plustek/trials/backtest.py) against the model of the
scanner in test_framescan.py. The model does not know the bit MTRREV: it
takes a pass with reg 0x02 = 34 as it takes one with 30 (the holder goes on
inwards, then home). It shows what the run sends and in what order, not
that the scanner agrees."""

import contextlib
import io
import unittest

from optiscan import __main__ as cli
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import framescan
from optiscan.plustek.trials import backtest
from tests.driver.test_framescan import DARK3, Model


class Logged(Model):
    """The model that notes every register write and table, and where the
    holder moves and passes begin."""

    def __init__(self):
        super().__init__(long_darks=(DARK3,))  # the dark lines of exposure 2
        self.log = []

    def control_out(self, value, index, data, **more):
        if value & 0xFF == 0x83:
            self.log += [("w", (value & 0x100) | reg, v) for reg, v in zip(data[0::2], data[1::2]) if (reg | (value & 0x100)) != 0x0F]
        super().control_out(value, index, data, **more)

    def bulk_out(self, data):
        self.log.append(("t", bytes(data)))
        super().bulk_out(data)

    def start(self):
        before = len(self.passes)
        super().start()
        if not self.regs[0x01] & 0x01:
            self.log.append(("move",))
        elif len(self.passes) > before:
            self.log.append(("pass", self.regs[0x02]))


def run(first_line=3338, lines=1600):
    model, got = Logged(), {}

    def sink(number, data):
        got[number] = got.get(number, 0) + len(data)

    result = backtest.BackTest(model, sink, first_line, lines, sleep=model.sleep, clock=model.clock).run()
    return model, result, got


def segments(log):
    """Per pass the log from its move to its start, the move's own part apart."""
    out, moves = [], [i for i, e in enumerate(log) if e[0] == "move"]
    for m in moves:
        p = next(i for i in range(m, len(log)) if log[i][0] == "pass")
        out.append((log[m + 1:p], m))
    return out


class PassBackwards(unittest.TestCase):
    def test_two_passes_over_the_same_lines_and_the_holder_home(self):
        model, result, got = run()
        self.assertEqual([p["place"] for p in model.passes], [3338 * 2, (3338 + 1600) * 2])
        self.assertEqual([p["lines"] for p in model.passes], [1600, 1600])
        self.assertEqual(got, {0: 1600 * session.LINE_BYTES, 1: 1600 * session.LINE_BYTES})
        self.assertEqual(model.moves, [3338 * 2 - 510, (3338 + 1600) * 2 - 510])
        self.assertEqual(model.tables, 3)  # dark, white, exposure 2 once for both passes
        self.assertEqual((model.place, model.status()), (0, 0xF8))
        self.assertEqual(sorted(result["dark_by_exposure"]), [1, 2])

    def test_the_passes_differ_in_the_feed_of_the_move_and_in_reg_02_alone(self):
        model, _, _ = run()
        (fwd, m0), (back, m1) = segments(model.log)
        passes = [e for e in model.log if e[0] == "pass"]
        self.assertEqual([e[1] for e in passes], [0x30, 0x34])
        self.assertEqual(len(fwd), len(back))
        differ = [(a, b) for a, b in zip(fwd, back) if a != b]
        self.assertEqual(differ, [(("w", 0x02, 0x30), ("w", 0x02, 0x34))])
        # the move: only the feed length differs (FEEDL is reg 0x3d to 0x3f); the second also
        # carries the writes after the first return, which the first has after its calibration
        feed = lambda log, m: [e for e in log[:m] if e[0] == "w" and e[1] in (0x3D, 0x3E, 0x3F)][-3:]
        self.assertEqual([v for _, _, v in feed(model.log, m0)], list((3338 * 2 - 510).to_bytes(3, "big")))
        self.assertEqual([v for _, _, v in feed(model.log, m1)], list(((3338 + 1600) * 2 - 510).to_bytes(3, "big")))

    def test_reg_02_is_written_back_to_30_after_the_backward_pass(self):
        model, _, _ = run()
        after = model.log[max(i for i, e in enumerate(model.log) if e[0] == "pass"):]
        writes = [e for e in after if e[0] == "w" and e[1] == 0x02]
        self.assertEqual(writes[0], ("w", 0x02, 0x30))
        self.assertEqual(model.regs[0x02], 0x30)

    def test_the_hook_is_off_afterwards_and_in_the_forward_pass(self):
        model = Logged()
        run_ = backtest.BackTest(model, lambda n, d: None, sleep=model.sleep, clock=model.clock)
        self.assertFalse(run_.motor_reverse)
        run_.run()
        self.assertFalse(run_.motor_reverse)

    def test_the_bound(self):
        end = session.pass_lines(3600)
        backtest.BackTest(None, None, end - 2 * 1600, 1600)
        for first, lines in ((end - 2 * 1600 + 1, 1600), (3338, 0), (3338, 20000), (100, 500)):
            with self.assertRaises(ValueError):
                backtest.BackTest(None, None, first, lines)

    def test_a_holder_that_does_not_come_home_ends_the_run(self):
        model = Logged()
        model.comes_home = False
        with self.assertRaises(framescan.Aborted) as e:
            backtest.BackTest(model, lambda n, d: None, sleep=model.sleep, clock=model.clock).run()
        self.assertIn("not at the home sensor", str(e.exception))


def run_sweeps(exposures=(2, 2, 2, 2), first_line=3338, lines=1600):
    model, got = Logged(), {}

    def sink(number, data):
        got[number] = got.get(number, 0) + len(data)

    result = backtest.BackTest(model, sink, first_line, lines, exposures=exposures, sleep=model.sleep, clock=model.clock).run()
    return model, result, got


class Sweeps(unittest.TestCase):
    def test_four_passes_one_move_and_the_holder_home(self):
        model, result, got = run_sweeps()
        self.assertEqual([e[1] for e in model.log if e[0] == "pass"], [0x10, 0x14, 0x10, 0x34])
        self.assertEqual(len(model.moves), 1)
        self.assertEqual(got, {n: 1600 * session.LINE_BYTES for n in range(4)})
        self.assertEqual((model.place, model.status()), (0, 0xF8))
        self.assertEqual(model.regs[0x02], 0x30)
        self.assertEqual([("stop_seconds" in d, "return_seconds" in d) for d in result["passes"]],
                         [(True, False)] * 3 + [(False, True)])
        self.assertTrue(all(d["status_after"] & 0x09 == 0 for d in result["passes"][:3]))

    def test_003_30_is_written_before_each_pass_that_starts_where_the_one_before_stopped(self):
        model, _, _ = run_sweeps()
        starts = [i for i, e in enumerate(model.log) if e[0] == "pass"]
        for i in starts[1:]:
            lamp = [e for e in model.log[:i] if e[0] == "w" and e[1] == 0x03]
            self.assertEqual(lamp[-1], ("w", 0x03, 0x30))
            self.assertIn(("w", 0x03, 0x20), [e for e in model.log[:i] if e[0] == "w" and e[1] == 0x03][:-1])

    def test_the_plan(self):
        plan = backtest.sweeps((2, 3, 2), 3338, 1600)
        self.assertEqual(plan, [
            {"first_line": 3338, "lines": 1600, "exposure": 2, "stay": True},
            {"first_line": 4938, "lines": 1600, "exposure": 3, "reverse": True, "here": True, "stay": True},
            {"first_line": 3338, "lines": 1600, "exposure": 2, "here": True}])

    def test_a_status_with_the_motor_or_loader_bit_ends_the_run(self):
        for bit, text in ((0x01, "motor bit"), (0x08, "loader bit")):
            model = Logged()
            status = model.status
            model.status = lambda status=status, bit=bit: status() | bit if model.passes and not model.moves[1:] and model.regs[0x02] == 0x10 else status()
            with self.assertRaises(framescan.Aborted) as e:
                backtest.BackTest(model, lambda n, d: None, exposures=(2, 2), sleep=model.sleep, clock=model.clock).run()
            self.assertIn(text, str(e.exception))


class Checks(unittest.TestCase):
    base = {"first_line": 3338, "lines": 100, "exposure": 2}

    def make(self, *passes):
        return framescan.FramePasses(None, None, [{**self.base, **p} for p in passes])

    def test_the_rules(self):
        self.make({"stay": True}, {"here": True, "reverse": True})
        self.make({"stay": True}, {"here": True})  # on in the same direction, as framescan.from_where chains them
        for plan in (
            [{"here": True}],                                                  # first pass is "here"
            [{}, {"here": True, "reverse": True}],                             # "here" after a pass that goes home
            [{"stay": True}, {}],                                              # "stay" not followed by "here"
            [{"stay": True}],                                                  # last pass stays
            [{"stay": True}, {"here": True, "stay": True}],                    # last pass stays
        ):
            with self.assertRaises(ValueError, msg=plan):
                self.make(*plan)

    def test_fewer_than_two_exposures(self):
        with self.assertRaises(ValueError):
            backtest.BackTest(None, None, exposures=(2,))

    def test_the_bound_holds_for_sweeps(self):
        with self.assertRaises(ValueError):
            backtest.BackTest(None, None, 100, 20000, exposures=(2, 2))


class Pause(unittest.TestCase):
    def test_once_per_here_pass_and_no_writes_during_it(self):
        model = Logged()
        run_ = backtest.BackTest(model, lambda n, d: None, exposures=(2, 2, 2, 2), sleep=model.sleep, clock=model.clock, pause=5.0)
        slept, log_at = [], []
        sleep = model.sleep
        def watch(seconds):
            if seconds == 5.0:
                slept.append(seconds)
                log_at.append(len(model.log))
            sleep(seconds)
            if seconds == 5.0:
                log_at.append(len(model.log))
        run_.sleep = watch
        result = run_.run()
        self.assertEqual(len(slept), 3)
        self.assertEqual(log_at[0::2], log_at[1::2])
        self.assertEqual(["pause_seconds" in d for d in result["passes"]], [False, True, True, True])

    def test_only_the_pause_of_a_turn_by_default(self):
        from optiscan.plustek.sequences import framescan
        _, result, _ = run_sweeps()
        self.assertEqual({d["pause_seconds"] for d in result["passes"] if "pause_seconds" in d}, {framescan.TURN_PAUSE})

    def test_bad_values(self):
        for bad in (-1, 61):
            with self.assertRaises(ValueError):
                backtest.BackTest(None, None, exposures=(2, 2), pause=bad)

    def test_the_command(self):
        c = Command()
        calls = c.asked("backtest", "--sweeps", "2,2", "--pause", "3", "--keep")
        self.assertEqual(calls[0][-1], ("pause", 3.0))
        with self.assertRaises(SystemExit):
            c.asked("backtest", "--pause", "3")


class Command(unittest.TestCase):
    def asked(self, *argv):
        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        calls, names = [], ("_vendor_app_running", "UsbIo", "run_backtest", "run_quit")
        saved = {name: getattr(cli, name) for name in names}
        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_backtest = lambda io, out, *a, **k: calls.append(("backtest", *a, *k.items())) or 0
        cli.run_quit = lambda io: calls.append(("quit",)) or 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(list(argv))
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        return calls

    def test_the_holder_comes_out_unless_told_to_keep_it(self):
        default = ("backtest", backtest.FIRST_LINE, backtest.LINES, backtest.EXPOSURE, False)
        self.assertEqual(self.asked("backtest"), [default, ("quit",)])
        self.assertEqual(self.asked("backtest", "--keep", "--lines", "800", "--exposure", "3"),
                         [("backtest", backtest.FIRST_LINE, 800, 3, False)])
        self.assertEqual(self.asked("backtest", "--sweeps", "2,2,2,2", "--keep"),
                         [("backtest", backtest.FIRST_LINE, backtest.LINES, backtest.EXPOSURE, False, (2, 2, 2, 2))])


if __name__ == "__main__":
    unittest.main()
