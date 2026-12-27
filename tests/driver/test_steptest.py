"""The step trial is not a vendor sequence: these tests pin down what it sends
and that the two kinds of step differ only where they must."""

import unittest

from optiscan.plustek.chip import motor_tables, sequence
from optiscan.plustek.sequences import load
from optiscan.plustek.trials import steptest
from tests.driver.test_load import Model as LoadModel

STOP_FORWARD = sequence.emergency_stop(0x18)


class Model(LoadModel):
    """A scanner after the holder load, lamp off."""

    def __init__(self, forward=(0xD9, 0xD1, 0xF1, 0xF0), back=(0xD1, 0xD9, 0xD8)):
        super().__init__(forward, back)
        self.regs.update({0x32: 0x9D, 0xA0: 0x09, 0x02: 0x1C})
        self.tables: list[bytes] = []

    def bulk_out(self, data):
        self.tables.append(bytes(data))


def run(step_select, **how):
    model = Model(**how)
    result = steptest.step_test(model, step_select, sleep=model.sleep, clock=model.clock)
    return model, result


def reg_writes(model) -> list:
    return [tuple(op.data) for op in model.sent if op.value == 0x83]


class WhatIsSent(unittest.TestCase):
    def test_half_steps_change_only_table_and_count(self):
        model, _ = run(steptest.HALF)
        writes = reg_writes(model)
        self.assertEqual(writes[:3], [
            (0xA0, 0x09),
            (0x02, 0x18, 0xAE, 0x00, 0xAF, 0xFF, 0x3D, 0x00, 0x3E, 0x05, 0x3F, 0x0A),  # 1290
            (0x0F, 0x01),
        ])
        self.assertEqual(writes[3], (0xA0, 0x09))
        self.assertEqual(model.regs[0xA0], 0x09)

    def test_quarter_steps(self):
        model, _ = run(steptest.QUARTER)
        writes = reg_writes(model)
        self.assertEqual(writes[0], (0xA0, 0x11))
        self.assertEqual(writes[1][-6:], (0x3D, 0x00, 0x3E, 0x0C, 0x3F, 0x12))  # 3090
        self.assertEqual(writes[3], (0xA0, 0x09))  # half steps again before the move back
        self.assertEqual(model.regs[0xA0], 0x09)

    def test_move_back_is_the_load_move(self):
        loaded = LoadModel()
        load.load(loaded, sleep=loaded.sleep, clock=loaded.clock)
        second = len(loaded.sent) - 1 - loaded.sent[::-1].index(sequence.START)
        first = loaded.sent.index(sequence.START)
        back = loaded.sent[first + 1 : second + 1]
        for step_select in (steptest.HALF, steptest.QUARTER):
            model, _ = run(step_select)
            start = model.sent.index(sequence.Write(0x83, 0, bytes([0xA0, 0x09])), 1)
            self.assertEqual(model.sent[start + 1 :], back)
            self.assertEqual(model.tables[2:], [motor_tables.pack(motor_tables.STARTUP_MOVE)] * 2)

    def test_two_motor_starts_no_stop(self):
        model, result = run(steptest.QUARTER)
        self.assertEqual(model.sent.count(sequence.START), 2)
        self.assertNotIn(STOP_FORWARD[0], model.sent)
        self.assertEqual(result["status"][-1][1], 0xD8)


class Tables(unittest.TestCase):
    def test_same_speed_in_both(self):
        half, quarter = steptest.table(steptest.HALF), steptest.table(steptest.QUARTER)
        self.assertEqual(half[-1], 11200)    # 2.8 ms in 250 ns ticks, as the pass
        self.assertEqual(quarter[-1], 5600)
        self.assertEqual(steptest.feed_steps(steptest.HALF) + 510, 1800)
        self.assertEqual(steptest.feed_steps(steptest.QUARTER) + 510, 3600)
        for t in (half, quarter):
            self.assertEqual(len(t), 256)
            self.assertLess(max(t), 0x10000)
            self.assertEqual(list(t), sorted(t, reverse=True))

    def test_built_like_the_scan_table(self):
        # the same construction with the pass's clock gives the captured scan
        # table from the third entry on
        scan = motor_tables.curve_table(400, fast=False, slowest_period=7000)
        self.assertEqual(scan, motor_tables.SCAN)
        self.assertEqual(set(steptest.table(steptest.HALF)[3:]), {11200})

    def test_uploaded_tables(self):
        for step_select in (steptest.HALF, steptest.QUARTER):
            model, _ = run(step_select)
            self.assertEqual(model.tables[:2], [motor_tables.pack(steptest.table(step_select))] * 2)


class Faults(unittest.TestCase):
    def abort(self, **how):
        model = Model(**how)
        with self.assertRaises(sequence.Aborted) as raised:
            steptest.step_test(model, steptest.QUARTER, sleep=model.sleep, clock=model.clock)
        return model, str(raised.exception)

    def test_sensor_bit_still_set(self):
        model, why = self.abort(forward=(0xD9, 0xF9, 0xF8))
        self.assertIn("no move back", why)
        self.assertEqual(model.sent.count(sequence.START), 1)
        self.assertEqual(model.regs[0xA0], 0x09)

    def test_move_does_not_end(self):
        model, why = self.abort(forward=(0xD9,))
        self.assertIn("did not finish in 7.0 s", why)
        self.assertEqual(model.sent[-2:], STOP_FORWARD)
        self.assertEqual(model.sent.count(sequence.START), 1)

    def test_motor_never_starts(self):
        model, why = self.abort(forward=(0xD8,))
        self.assertIn("never came up", why)
        self.assertEqual(model.sent[-2:], STOP_FORWARD)

    def test_wrong_state_gets_no_write(self):
        model = Model()
        model.regs[0xA0] = 0x0A
        with self.assertRaises(sequence.Aborted):
            steptest.step_test(model, steptest.HALF, sleep=model.sleep, clock=model.clock)
        self.assertEqual(model.sent, [])

    def test_state_check(self):
        good = (0x22, 0x1C, 0x00, 0xF7, 0x9D, 0x0E, 0xF0)
        self.assertIsNone(steptest.after_load_problem(good, 0x00, 0xD8))
        self.assertIn("lamp off", steptest.after_load_problem(good, 0x30, 0xDC))
        self.assertIn("0x002 = 30", steptest.after_load_problem((0x22, 0x30, *good[2:]), 0x00, 0xD8))


if __name__ == "__main__":
    unittest.main()
