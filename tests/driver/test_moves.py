"""The step size of the fast holder moves (optiscan/plustek/chip/moves.py): the vendor's half
steps leave every sequence as recorded, eighth steps change the step select,
the ramp, the feed length and the table, and nothing else. No recording has an
eighth-step move; these tests pin down what is sent against a model."""

import contextlib
import io
import tempfile
import unittest
from pathlib import Path

from optiscan import __main__ as cli
from optiscan.plustek.chip import motor_tables, moves, sequence
from optiscan.plustek.sequences import load, quit, scan, start
from tests.driver.test_framescan import PASSES, Model as ScanModel
from tests.driver.test_load import Model as LoadModel
from tests.driver.test_quit import Model as QuitModel
from tests.driver.test_start import Model as StartModel


def select(testcase: unittest.TestCase, value: int) -> None:
    moves.select = value
    testcase.addCleanup(setattr, moves, "select", moves.HALF)


def reg_pairs(model) -> list:
    """Every (register, value) written, in order; the motor start as ('start', 0)."""
    pairs = []
    for op in model.sent:
        if op == sequence.START:
            pairs.append(("start", 0))
        elif op.value == 0x83:
            pairs.extend(zip(op.data[0::2], op.data[1::2]))
    return pairs


def recording(base):
    """A model class that keeps the tables sent to the scanner."""

    class Recording(base):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.tables: list[bytes] = []

        def bulk_out(self, data):
            self.tables.append(bytes(data))
            super().bulk_out(data)

    return Recording


def flat(written) -> list:
    """(register, value) pairs of the 0x83 writes in (value, data) tuples."""
    return [(d[k], d[k + 1]) for v, d in written if v == 0x83 for k in range(0, len(d), 2)]


class Sink:
    def __init__(self):
        self.got = []

    def write(self, *pairs):
        self.got.extend(pairs)


def feed_of(pairs) -> int:
    """The feed length last written (0x3d..0x3f) in `pairs`."""
    got = {reg: value for reg, value in pairs if reg in (0x3D, 0x3E, 0x3F)}
    return got[0x3D] << 16 | got[0x3E] << 8 | got[0x3F]


class Chosen(unittest.TestCase):
    """moves.chosen: the editor's choice, for the time of a job."""

    def test_the_step_is_written_in_half_steps_too_and_only_within(self):
        before = moves.select, moves.percent, moves.written
        for fine, reg, percent in ((False, 0x09, moves.VENDOR_PERCENT), (True, 0x19, moves.FAST_PERCENT)):
            sink = Sink()
            with self.assertRaises(KeyError), moves.chosen(fine):
                self.assertEqual(moves.percent, percent)
                moves.prepare(sink)
                raise KeyError
            self.assertEqual(sink.got, [(0xA0, reg)])
            self.assertEqual((moves.select, moves.percent, moves.written), before)
        sink = Sink()
        moves.prepare(sink)      # the replays of the recordings: nothing the vendor does not write
        self.assertEqual(sink.got, [])


class HalfSteps(unittest.TestCase):
    def test_the_vendors_values(self):
        self.assertEqual(moves.select, moves.HALF)
        self.assertEqual(moves.table(250), motor_tables.pack(motor_tables.STARTUP_MOVE))
        self.assertEqual(moves.table(400), motor_tables.pack(motor_tables.FAST_AT_SCAN))
        self.assertEqual(moves.ramp(), ((0xAE, 0), (0xAF, 0xFF)))
        self.assertEqual(moves.feed(6690), ((0x3D, 0), (0x3E, 0x1A), (0x3F, 0x22)))
        self.assertEqual(moves.feed_steps(6690), 6690)
        self.assertEqual(moves.reg_a0(), 0x09)
        self.assertEqual(moves.reg_a0(3), 0x0B)

    def test_prepare_writes_nothing(self):
        sink = Sink()
        moves.prepare(sink)
        self.assertEqual(sink.got, [])


class EighthSteps(unittest.TestCase):
    def setUp(self):
        select(self, moves.EIGHTH)

    def test_table_follows_the_vendors_ramp(self):
        for tick, captured, last in ((250, motor_tables.STARTUP_MOVE, 208), (400, motor_tables.FAST_AT_SCAN, 130)):
            with self.subTest(tick):
                packed = moves.table(tick)
                self.assertEqual(len(packed), 2048)
                eighth = motor_tables.curve_table(tick, fast=True, step_select=3, entries=1024)
                self.assertEqual(len(eighth), 1024)
                self.assertEqual(packed, motor_tables.pack(eighth))
                self.assertEqual(eighth[-1], last)
                # the same ramp in time: a quarter of the period per entry, four entries per vendor entry
                for i in range(400, 1021, 4):
                    self.assertAlmostEqual(eighth[i] * 4 / captured[i // 4], 1, delta=0.015, msg=i)
                self.assertAlmostEqual(sum(eighth) / sum(captured), 1, delta=0.05)

    def test_ramp_and_feed(self):
        self.assertEqual(moves.ramp(), ((0xAE, 0x03), (0xAF, 0xFF)))
        self.assertEqual(moves.feed_steps(6690), 26754)
        self.assertEqual(moves.feed_steps(3090), 12354)
        self.assertEqual(moves.feed_steps(71490), 285954)
        self.assertEqual(moves.feed(6690), ((0x3D, 0), (0x3E, 0x68), (0x3F, 0x82)))
        self.assertEqual(moves.reg_a0(), 0x19)
        self.assertEqual(moves.reg_a0(3), 0x1B)

    def test_prepare_writes_reg_a0(self):
        sink = Sink()
        moves.prepare(sink)
        self.assertEqual(sink.got, [(0xA0, 0x19)])


def check_move(testcase, pairs, steps, table, tables):
    """Each motor start in `pairs` has 0xa0 = 19, 0xae/0xaf = 03/ff and the feed
    length of the eighth-step move before it, and its tables went up."""
    starts = [i for i, p in enumerate(pairs) if p[0] == "start"]
    testcase.assertEqual(len(starts), len(steps))
    last = 0
    for at, want in zip(starts, steps):
        part = pairs[last:at]
        testcase.assertIn((0xA0, 0x19), part)
        testcase.assertLess(part.index((0xA0, 0x19)), part.index((0x02, 0x1C if (0x02, 0x1C) in part else 0x18)))
        testcase.assertIn((0xAE, 0x03), part)
        testcase.assertIn((0xAF, 0xFF), part)
        testcase.assertEqual(feed_of(part), want)
        last = at
    testcase.assertTrue(tables)
    testcase.assertEqual(set(tables), {table})
    testcase.assertEqual(len(table), 2048)


class Sequences(unittest.TestCase):
    def setUp(self):
        select(self, moves.EIGHTH)

    def test_cold_start(self):
        model = recording(StartModel)(after_start=(0xD9, 0xD9, 0xF9, 0xF8, 0xD8))
        start.cold_start(model, sleep=model.sleep, clock=model.clock)
        check_move(self, reg_pairs(model), [moves.feed_steps(start.FEED_STEPS)], moves.table(250), model.tables)

    def test_load(self):
        model = recording(LoadModel)()
        load.load(model, sleep=model.sleep, clock=model.clock)
        pairs = reg_pairs(model)
        check_move(self, pairs, [moves.feed_steps(load.FORWARD_STEPS), moves.feed_steps(load.BACK_STEPS)],
                   moves.table(250), model.tables)
        self.assertEqual(pairs.count((0xA0, 0x19)), 2)
        self.assertNotIn((0xA0, 0x09), pairs)

    def test_load_with_the_lamp_on_keeps_eighth_steps(self):
        model = recording(LoadModel)(forward=(0xD9, 0xD1, 0xF1, 0xF4), back=(0xD1, 0xD9, 0xDC))
        with contextlib.suppress(sequence.Aborted):  # the model's reg 0x31 differs after the load; the moves are done
            load.load(model, sleep=model.sleep, clock=model.clock, lamp_on=True)
        pairs = reg_pairs(model)
        first = pairs.index(("start", 0))
        self.assertEqual([v for r, v in pairs[:first] if r == 0xA0][-1], 0x19)

    def test_quit(self):
        model = recording(QuitModel)((0xD9, 0xF9, 0xF8))
        quit.quit(model, sleep=model.sleep, clock=model.clock)
        check_move(self, reg_pairs(model), [moves.feed_steps(quit.STEPS)], moves.table(400), model.tables)

    def test_half_steps_write_no_reg_a0(self):
        moves.select = moves.HALF
        for model, run in (
            (LoadModel(), lambda m: load.load(m, sleep=m.sleep, clock=m.clock)),
            (QuitModel((0xD9, 0xF9, 0xF8)), lambda m: quit.quit(m, sleep=m.sleep, clock=m.clock)),
        ):
            run(model)
            self.assertNotIn(0xA0, [r for r, _ in reg_pairs(model)])


class ScanAndFrames(unittest.TestCase):
    def setUp(self):
        select(self, moves.EIGHTH)

    def test_frame_moves(self):
        from tests.driver.test_framescan import run
        written = []
        control_out = ScanModel.control_out

        def spy(model, value, index, data, **kwargs):
            written.append((value, bytes(data)))
            return control_out(model, value, index, data, **kwargs)

        ScanModel.control_out = spy
        self.addCleanup(setattr, ScanModel, "control_out", control_out)
        io, _, _ = run()
        pairs = flat(written)
        self.assertEqual(pairs.count((0xA0, 0x19)), 2 * len(PASSES))  # before each move and after each pass
        made = [i for i, p in enumerate(pairs) if p == (0x02, 0x18)]
        self.assertEqual(len(made), len(PASSES))
        for i in made:
            self.assertEqual(pairs[i - 1], (0xA0, 0x19))
            self.assertEqual(pairs[i + 1:i + 3], [(0xAE, 0x03), (0xAF, 0xFF)])
        self.assertEqual(io.regs[0xA0], 0x19)

    def test_pass_and_return_at_eighth_steps(self):
        io = ScanModel(long_darks=())
        written = []
        control_out = io.control_out

        def spy(value, index, data, **kwargs):
            written.append((value, bytes(data)))
            return control_out(value, index, data, **kwargs)

        io.control_out = spy
        scan.scan(io, lambda data: None, sleep=io.sleep, clock=io.clock, step_select=scan.EIGHTH, levels=scan.FLAT)
        pairs = flat(written)
        self.assertEqual(pairs.count((0xA0, 0x1B)), 1)
        first = pairs.index((0xA0, 0x1B))
        self.assertIn(((0xAE, 0x03), (0xAF, 0xFF)), [(pairs[i], pairs[i + 1]) for i in range(first, len(pairs) - 1)])
        self.assertIn((0xA0, 0x19), pairs[first:])  # after the return
        self.assertEqual(io.regs[0xA0], 0x19)


class ShortestMove(unittest.TestCase):
    def test_framescan_ramp_is_the_vendor_one(self):
        from optiscan.plustek.sequences import framescan
        self.assertEqual(framescan.RAMP_STEPS, moves.VENDOR_RAMP)

    def test_shortest_frame_move_keeps_both_ramps(self):
        from optiscan.plustek.sequences import framescan
        for value in (moves.HALF, moves.EIGHTH):
            select(self, value)
            steps = moves.feed_steps(framescan.feed_steps(framescan.LEAST_FIRST_LINE))
            self.assertEqual(steps, 2)  # two steps of feed between the ramps, in either step


class CommandLine(unittest.TestCase):
    def test_main_restores_half_steps(self):
        moves.select = moves.EIGHTH
        self.addCleanup(setattr, moves, "select", moves.HALF)
        with tempfile.TemporaryDirectory() as tmp, contextlib.redirect_stdout(io.StringIO()), \
                contextlib.redirect_stderr(io.StringIO()):
            with self.assertRaises(BaseException):
                cli.main(["frames", str(Path(tmp) / "missing.raw")])
        self.assertEqual(moves.select, moves.HALF)

    def test_flag_chooses_the_step(self):
        seen = []
        saved = cli.run_frames
        self.addCleanup(setattr, cli, "run_frames", saved)
        cli.run_frames = lambda *a, **k: seen.append(moves.select) or 0
        cli.main(["frames", "x.raw"])
        self.assertEqual(seen, [moves.EIGHTH])
        self.assertEqual(moves.select, moves.HALF)


if __name__ == "__main__":
    unittest.main()
