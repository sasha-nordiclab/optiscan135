"""The speed trial of the idle moves is not a vendor sequence: these tests pin down that it is the two moves of the
holder load with nothing changed but the table of the first."""

import unittest

from optiscan.plustek.chip import motor_tables, moves, sequence
from optiscan.plustek.sequences import load
from optiscan.plustek.trials import movetest
from tests.driver.test_load import Model as LoadModel
from tests.driver.test_steptest import Model


class WhatIsSent(unittest.TestCase):
    def moves_of(self, percent):
        model = Model()
        result = movetest.move_test(model, percent, sleep=model.sleep, clock=model.clock)
        return model, result

    def test_at_the_vendors_speed_it_is_the_load(self):
        model, result = self.moves_of(80)
        ref = LoadModel()
        load.load(ref, sleep=ref.sleep, clock=ref.clock)
        writes = lambda m: [tuple(op.data) for op in m.sent if op.value == 0x83]
        mine, theirs = writes(model), writes(ref)
        at = theirs.index(mine[0])
        self.assertEqual(mine, theirs[at : at + len(mine)])  # every register write of the two load moves, in order
        self.assertEqual(model.tables, [motor_tables.pack(motor_tables.STARTUP_MOVE)] * 4)
        self.assertEqual(model.sent.count(sequence.START), 2)
        self.assertEqual(result["status"][-1][1], 0xD8)

    def test_faster_changes_only_the_first_table(self):
        slow, _ = self.moves_of(80)
        fast, result = self.moves_of(160)
        self.assertEqual([op for op in fast.sent], [op for op in slow.sent])
        self.assertEqual(fast.tables[2:], slow.tables[2:])  # the move back at the usual speed
        self.assertNotEqual(fast.tables[0], slow.tables[0])
        periods = movetest.table(160)
        self.assertEqual(periods[-1], movetest.table(80)[-1] // 2)  # twice the top speed
        self.assertLess(result["planned_seconds"], movetest.planned_seconds(80))

    def test_planned_time_of_the_vendors_move(self):
        # 6690 half steps at 4800 a second and two ramps of 255: about 1.6 s, as the load's forward move takes
        self.assertAlmostEqual(movetest.planned_seconds(80), 1.6, delta=0.15)

    def test_in_eighth_steps(self):
        moves.select = moves.EIGHTH
        try:
            self.assertEqual(len(movetest.table(100)), 1024)
            self.assertAlmostEqual(movetest.planned_seconds(80), 1.6, delta=0.15)  # the same move in finer steps
        finally:
            moves.select = moves.HALF

    def test_limits(self):
        for percent in (49, 251):
            with self.assertRaises(ValueError):
                movetest.MoveTest(None, percent)

    def test_wrong_state_gets_no_write(self):
        model = Model()
        model.regs[0xA0] = 0x0A
        with self.assertRaises(sequence.Aborted):
            movetest.move_test(model, 100, sleep=model.sleep, clock=model.clock)
        self.assertEqual(model.sent, [])

    def test_a_move_that_does_not_leave_the_sensor(self):
        model = Model(forward=(0xD9, 0xF9, 0xF8))
        with self.assertRaises(sequence.Aborted) as raised:
            movetest.move_test(model, 150, sleep=model.sleep, clock=model.clock)
        self.assertIn("reg 0x101 is f8", str(raised.exception))
        self.assertEqual(model.sent.count(sequence.START), 1)
