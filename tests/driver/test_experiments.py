"""The two trials of gain codes and exposure (optiscan/plustek/trials/sweep.py,
optiscan/plustek/trials/frametest.py) against the model of the scanner in test_framescan.py.
Both have run on the scanner (2026-12-07; 2026-12-11 and 2026-12-09 again); this shows that the sequences hang
together and what they send, not that the scanner agrees."""

import contextlib
import io
import unittest

from optiscan import __main__ as cli
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import scan
from optiscan.plustek.trials import frametest, sweep
from tests.driver.test_afe import TRACES
from tests.driver.test_calibrate import image_data
from tests.driver.test_framescan import DARK3, DARK8, Model
from tests.driver.test_scan import DARK, WHITE, block

FRONT_END = image_data(next(iter(TRACES.values())))


class OpenLightSweep(unittest.TestCase):
    def run_sweep(self, gain_sets, periods):
        model = Model(long_darks=())
        model.image_data = []
        for _ in gain_sets:
            model.image_data += FRONT_END + [block(DARK)] * len(periods) + [block(WHITE)] * len(periods)
        return model, sweep.sweep(model, gain_sets, periods, sleep=model.sleep, clock=model.clock)

    def test_with_the_slot_empty_no_load_and_nothing_moves(self):
        model = Model(long_darks=())
        model.place = -1                                  # no holder: the loader bit stays clear
        model.regs.update({0x02: 0x78, 0x31: 0xFF, 0x32: 0x9B, 0x33: 0x8E})
        model.image_data = FRONT_END + [block(DARK)] + [block(WHITE)]
        run = sweep.Sweep(model, [(0, 0, 0)], [100], sleep=model.sleep, clock=model.clock)
        run.no_holder = True
        result = run.run()
        self.assertEqual((model.moves, model.passes, model.tables), ([], [], 0))
        self.assertEqual(model.image_data, [])
        self.assertEqual(model.regs[0x33], 0x0E)          # the load's last writes stood in for it
        self.assertEqual((model.regs[0x03], model.regs[0x02]), (0x20, 0x00))
        self.assertEqual(sorted(result["blocks"]), sorted(sweep.block_name((0, 0, 0), 100, lit) for lit in (False, True)))

    def test_the_slot_empty_state_is_checked(self):
        from optiscan.plustek.sequences import calibrate
        self.assertIsNone(calibrate.no_holder_problem((0x22, 0x78, 0x00, 0xFF, 0x9B), 0x00, 0xD0))
        self.assertIsNone(calibrate.no_holder_problem((0x22, 0x78, 0x00, 0xFF, 0x9B), 0x30, 0xD4))
        self.assertIn("0x101", calibrate.no_holder_problem((0x22, 0x78, 0x00, 0xFF, 0x9B), 0x00, 0xD8))
        self.assertIn("0x002", calibrate.no_holder_problem((0x22, 0x1C, 0x00, 0xF7, 0x9D), 0x00, 0xD0))

    def test_every_block_at_its_line_period_and_nothing_moves(self):
        model, result = self.run_sweep([(0, 0, 0), (27, 12, 22)], [100, 150, 250])
        full = [(s["lperiod"], s["lamp"], s["shading"]) for s in model.still if s["lines"] == session.SHADING_LINES]
        one_round = [(t, 0x20, False) for t in (14000, 21000, 35000)] + [(t, 0x30, False) for t in (14000, 21000, 35000)]
        self.assertEqual(full, one_round * 2)
        self.assertEqual((model.moves, model.passes, model.tables), ([], [], 0))
        self.assertEqual(model.image_data, [])                           # every scan was read
        self.assertEqual((model.three(0x7D), model.regs[0x03], model.regs[0x02]), (14000, 0x20, 0x00))
        self.assertEqual([r["gains"] for r in result["rounds"]], [[0, 0, 0], [27, 12, 22]])
        self.assertEqual(sorted(result["blocks"]), sorted(
            sweep.block_name(g, p, lit) for g in ((0, 0, 0), (27, 12, 22)) for p in (100, 150, 250) for lit in (False, True)))
        self.assertEqual(model.read_ms, 5000 + 128 * 35000 * 400 // 1_000_000)  # the longest block gets its time

    def test_what_is_refused(self):
        for gains, periods in (([(0, 0, 64)], [100]), ([(0, 0)], [100]), ([(0, 0, 0)], [90]), ([], [100]), ([(0, 0, 0)], [])):
            with self.assertRaises(ValueError):
                sweep.Sweep(None, gains, periods)


class PassesOverOneFrame(unittest.TestCase):
    def test_same_lines_each_pass_with_its_exposure_at_unit_gain(self):
        model = Model(long_darks=(DARK3, DARK8))  # here the darks of exposure 2 and 4
        got = {}

        def sink(number, data):
            got[number] = got.get(number, 0) + len(data)

        run = frametest.FrameTest(model, sink, (2, 2, 4), sleep=model.sleep, clock=model.clock)
        result = run.run()
        self.assertEqual(result["gains"], [0, 0, 0])
        self.assertEqual([p["place"] for p in model.passes], [frametest.FIRST_LINE * 2] * 3)
        self.assertEqual([p["lines"] for p in model.passes], [frametest.LINES] * 3)
        self.assertEqual([p["lperiod"] for p in model.passes], [28000, 28000, 56000])
        self.assertEqual(got, {n: frametest.LINES * session.LINE_BYTES for n in range(3)})
        self.assertEqual(sorted(result["dark_by_exposure"]), [1, 2, 4])
        self.assertEqual(model.tables, 4)  # dark, white, exposure 2 (once for both passes), exposure 4
        self.assertEqual((model.place, model.status()), (0, 0xF8))

    def test_exposures(self):
        self.assertEqual(set(scan.scan_table(scan.QUARTER, 12)), {42000})  # a quarter step every 16.8 ms
        frametest.FrameTest(None, None, (12, 16))
        with self.assertRaises(ValueError):
            frametest.FrameTest(None, None, (17,))
        with self.assertRaises(ValueError):
            frametest.FrameTest(None, None, gains=(0, 0, 70))
        self.assertAlmostEqual(frametest.seconds(), 48 * 1600 * 0.0056)


class Commands(unittest.TestCase):
    def asked(self, *argv):
        class Io:
            open = classmethod(lambda cls, *models: cls())
            close = lambda self: None

        calls = []
        names = ("_vendor_app_running", "UsbIo", "run_sweep", "run_frametest", "run_quit")
        saved = {name: getattr(cli, name) for name in names}
        cli._vendor_app_running, cli.UsbIo = (lambda: False), Io
        cli.run_sweep = lambda io, out, *a: calls.append(("sweep", *a)) or 0
        cli.run_frametest = lambda io, out, *a: calls.append(("frametest", *a)) or 0
        cli.run_quit = lambda io: calls.append(("quit",)) or 0
        try:
            with contextlib.redirect_stderr(io.StringIO()):
                cli.main(list(argv))
        finally:
            for name, f in saved.items():
                setattr(cli, name, f)
        return calls

    def test_sweep(self):
        self.assertEqual(self.asked("sweep"), [("sweep", sweep.GAINS, sweep.PERIODS, False)])
        self.assertEqual(self.asked("sweep", "--gains", "0,0,0", "--gains", "10,5,8", "--periods", "100,300"),
                         [("sweep", [(0, 0, 0), (10, 5, 8)], (100, 300), False)])
        self.assertEqual(self.asked("sweep", "--no-holder"), [("sweep", sweep.GAINS, sweep.PERIODS, True)])

    def test_frametest_brings_the_holder_out_unless_told_to_keep_it(self):
        default = ("frametest", frametest.DEFAULT, frametest.FIRST_LINE, frametest.LINES, (0, 0, 0), False)
        self.assertEqual(self.asked("frametest"), [default, ("quit",)])
        self.assertEqual(self.asked("frametest", "--keep", "--exposures", "4,4", "--lines", "5549"),
                         [("frametest", (4, 4), frametest.FIRST_LINE, 5549, (0, 0, 0), False)])
