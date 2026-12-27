"""The holder load must do, transfer for transfer and pause for pause, what the
vendor driver did in the two recordings of a scan."""

import unittest
from pathlib import Path

from optiscan.plustek.chip import motor_tables, sequence
from optiscan.plustek.chip.usbio import check_no_motion
from optiscan.plustek.sequences import load, start
from tests.helpers.trace_io import TraceIo, interrupts

CAPTURES = Path(__file__).resolve().parents[2] / "captures"
FIRST = "2026-12-06-usbtrace-3600/usb.log"
SECOND = "2026-12-07-full-strip-3600/usb.log"  # the lamp goes on with the load
STOP_FORWARD = sequence.emergency_stop(0x18)
STOP_BACK = sequence.emergency_stop(0x1C)


def run(name: str, lamp_on: bool):
    path = CAPTURES / name
    io = TraceIo(path)
    start.cold_start(io, sleep=io.sleep, clock=io.clock)
    after_start = len(io.sent)
    io.seek(interrupts(path)[1])  # the first byte comes at start, the second is the push
    io.sleep(load.PAUSE_AFTER_SIGNAL)
    result = load.load(io, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on)
    return io, result, io.sent[after_start:]


class LoadMatchesRecordings(unittest.TestCase):
    def test_first_recording(self):
        io, result, sent = run(FIRST, lamp_on=False)
        self.assertEqual([v for _, v in result["status"]], [0xD8, 0xD9, 0xD1, 0xF1, 0xF0, 0xD1, 0xD9, 0xD8])
        self.assertEqual(sent.count(("OUT", *sequence.START)), 2)
        self.assertEqual(len([item for item in sent if item[0] == "OUT"]), 1 + 1 + 2 + 1 + 1 + 2 + 1 + 4)
        self.assertAlmostEqual(result["forward_seconds"], load.FORWARD_SECONDS, delta=0.02)
        self.assertAlmostEqual(result["back_seconds"], load.BACK_SECONDS, delta=0.02)
        self.assertAlmostEqual(result["sensor_back_seconds"], 1.00, delta=0.02)
        # the next thing in the recording is not part of the load
        self.assertGreater(io.items[io.pos][0] - io.clock(), 1.0)

    def test_second_recording(self):
        io, result, sent = run(SECOND, lamp_on=True)
        self.assertEqual([v for _, v in result["status"]], [0xD8, 0xDD, 0xD5, 0xF5, 0xF4, 0xD5, 0xDD, 0xDC])
        self.assertEqual(sent.count(("OUT", *sequence.START)), 2)
        self.assertGreater(io.items[io.pos][0] - io.clock(), 1.0)

    def test_pauses_are_the_vendors(self):
        for name, lamp_on in ((FIRST, False), (SECOND, True)):
            with self.subTest(name):
                io, _, _ = run(name, lamp_on)
                ours = [(gap, pause) for gap, pause in io.pauses if pause][-3:]
                self.assertEqual([round(pause, 3) for _, pause in ours], [0.5, 0.011, 0.011])
                for gap, pause in ours:
                    self.assertAlmostEqual(pause, gap, delta=0.004)

    def test_tables_are_the_captured_ones(self):
        table = motor_tables.pack(motor_tables.STARTUP_MOVE)
        folder = CAPTURES / "2026-12-06-usbtrace-3600/bulk-out"
        for n in (2, 3, 4, 5):
            (path,) = folder.glob(f"out-{n:02d}-*.bin")
            self.assertEqual(table, path.read_bytes())
        _, _, sent = run(FIRST, lamp_on=False)
        self.assertEqual([item[1] for item in sent if item[0] == "BULKOUT"], [table] * 4)

    def test_step_counts(self):
        self.assertEqual(load.FORWARD_STEPS, 0x001A22)
        self.assertEqual(load.BACK_STEPS, 0x011742)


class Model:
    """A scanner after the cold start, holder in, whose status register follows
    a script once the motor is started: one list of values per move, the last
    value of a list repeating."""

    def __init__(self, forward=(0xD9, 0xD1, 0xF1, 0xF0), back=(0xD1, 0xD9, 0xD8), poll_seconds=0.002):
        self.scripts = [list(forward), list(back)]
        self.script: list[int] = []
        self.idle = 0xD8
        self.regs = {0x31: 0xF7, 0x32: 0x9F, 0x100: 0xF0}
        self.sent: list[sequence.Write] = []
        self.now, self.poll_seconds = 0.0, poll_seconds

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def bulk_out(self, data):
        pass

    def control_out(self, value, index, data, allow_motor_start=False):
        check_no_motion(value, data, allow_motor_start)
        op = sequence.Write(value, index, bytes(data))
        self.sent.append(op)
        if value == 0x83:
            self.regs.update(zip(data[0::2], data[1::2]))
        if op == sequence.START:
            self.script = self.scripts.pop(0)

    def control_in(self, value, index, length, brequest):
        self.now += self.poll_seconds
        if index == 0x0018:
            return b"\x02"
        reg = (value & 0x100) | (index >> 8)
        if reg != 0x101:
            return bytes([self.regs[reg], 0x55])
        if self.script:
            self.idle = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        return bytes([self.idle, 0x55])


class AfterEject(unittest.TestCase):
    def test_the_state_the_eject_leaves(self):
        regs = dict(zip(load.AFTER_START_REGS, load.AFTER_EJECT))
        state = lambda **change: tuple({**regs, **{int(k[1:], 16): v for k, v in change.items()}}[r] for r in load.AFTER_START_REGS)
        self.assertIsNone(load.after_eject_problem(state()))
        self.assertIsNone(load.after_eject_problem(state(x101=0xF0), False))  # the holder out
        self.assertIsNone(load.after_eject_problem(state(x101=0xF0), None))
        self.assertIn("0x101", load.after_eject_problem(state(x101=0xF0)))  # the holder must be in to load
        self.assertIsNone(load.after_eject_problem(state(x31=0xB3)))  # Eject held
        self.assertIn("0x031", load.after_eject_problem(state(x31=0x77)))  # the quit's standby: off and on first
        self.assertIn("0x002", load.after_eject_problem(state(x02=0x30)))  # a pass, not an eject
        self.assertIsNotNone(load.after_start_problem(state()))  # and the cold start's check still refuses it

    def test_the_way_back_has_longer_after_the_eject(self):
        cold, after = load.Load(Model()), load.Load(Model(), after_eject=True)
        self.assertEqual((cold.sensor_back_limit, cold.back_limit), (1.25, 1.6))
        self.assertEqual((after.sensor_back_limit, after.back_limit), (2.5, 3.0))

    def test_a_holder_deeper_in_comes_home_after_the_eject(self):
        deep = (0xD1,) * 800 + (0xD9, 0xD8)  # the sensor bit back after about 1.6 s
        model = Model(back=deep)
        with self.assertRaises(sequence.Aborted):
            load.load(model, sleep=model.sleep, clock=model.clock)
        model = Model(back=deep)
        result = load.load(model, sleep=model.sleep, clock=model.clock, after_eject=True)
        self.assertGreater(result["sensor_back_seconds"], 1.25)

    def test_the_load_runs_from_there(self):
        model = Model()
        model.idle = 0xF8  # the feed-finished bit of the eject's move
        result = load.load(model, sleep=model.sleep, clock=model.clock, after_eject=True)
        self.assertEqual(model.sent.count(sequence.START), 2)
        self.assertEqual(result["status"][-1][1], 0xD8)
        model = Model()
        model.idle = 0xF8
        with self.assertRaises(sequence.Aborted):  # the cold start's load does not start from there
            load.load(model, sleep=model.sleep, clock=model.clock)


class Aborts(unittest.TestCase):
    def run_model(self, **how):
        model = Model(**how)
        with self.assertRaises(sequence.Aborted) as raised:
            load.load(model, sleep=model.sleep, clock=model.clock)
        return model, str(raised.exception)

    def test_model_runs_clean_when_nothing_is_wrong(self):
        model = Model()
        result = load.load(model, sleep=model.sleep, clock=model.clock)
        self.assertEqual(model.sent.count(sequence.START), 2)
        self.assertNotIn(STOP_FORWARD[0], model.sent)
        self.assertEqual(result["status"][-1][1], 0xD8)

    def test_sensor_bit_still_set_after_the_forward_move(self):
        model, why = self.run_model(forward=(0xD9, 0xF9, 0xF8))
        self.assertIn("load, forward", why)
        self.assertEqual(model.sent.count(sequence.START), 1)  # no second move
        self.assertEqual(model.sent[-2:], STOP_FORWARD)

    def test_sensor_bit_does_not_come_back(self):
        model, why = self.run_model(back=(0xD1,))
        self.assertIn("not back after 1.25 s", why)
        self.assertEqual(model.sent[-3:], [sequence.START, *STOP_BACK])
        self.assertLess(model.now - 1.7, 1.30)  # stopped 1.25 s into the second move

    def test_motor_keeps_running_past_the_sensor(self):
        model, why = self.run_model(back=(0xD1, 0xD9))
        self.assertIn("did not finish in 1.6 s", why)
        self.assertEqual(model.sent[-3:], [sequence.START, *STOP_BACK])

    def test_back_move_runs_out_its_count(self):
        model, why = self.run_model(back=(0xD1, 0xF1, 0xF0))
        self.assertIn("load, back", why)
        self.assertEqual(model.sent[-2:], STOP_BACK)

    def test_wrong_state_gets_no_write(self):
        model = Model()
        model.idle = 0xD0  # holder gone
        with self.assertRaises(sequence.Aborted) as raised:
            load.load(model, sleep=model.sleep, clock=model.clock)
        self.assertIn("before any write", str(raised.exception))
        self.assertEqual(model.sent, [])


class Insert(unittest.TestCase):
    class Endpoint:
        def __init__(self, *replies):
            self.replies, self.now = list(replies), 0.0

        def read_interrupt(self, timeout_ms):
            self.now += timeout_ms / 1000
            return self.replies.pop(0) if self.replies else None

    def test_signal(self):
        ep = self.Endpoint(None, None, 0x08)
        self.assertTrue(load.wait_for_insert(ep, 10, clock=lambda: ep.now))

    def test_nothing_comes(self):
        ep = self.Endpoint()
        self.assertFalse(load.wait_for_insert(ep, 3, clock=lambda: ep.now))
        self.assertAlmostEqual(ep.now, 3.0)

    def test_another_byte(self):
        ep = self.Endpoint(0x20)
        with self.assertRaises(sequence.Aborted):
            load.wait_for_insert(ep, 3, clock=lambda: ep.now)


class AfterStart(unittest.TestCase):
    def test_state_read_on_the_scanner(self):
        self.assertIsNone(load.after_start_problem((0x22, 0x58, 0x00, 0x00, 0xF7, 0x9F, 0xF0, 0xD8)))

    def test_other_states(self):
        cold = (0x00, 0x00, 0x8F, 0x00, 0xFF, 0x86, 0xF0, 0x48)
        self.assertIn("0x001 = 00 (want 22)", load.after_start_problem(cold))
        no_holder = (0x22, 0x78, 0x00, 0x00, 0xFF, 0x9B, 0x70, 0xD0)
        self.assertIn("0x101 = d0", load.after_start_problem(no_holder))
        self.assertIn("motor is running", load.after_start_problem((0x22, 0x58, 0, 0, 0xF7, 0x9F, 0xF0, 0xD9)))


if __name__ == "__main__":
    unittest.main()
