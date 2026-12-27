"""The cold start must do, transfer for transfer and pause for pause, what the
vendor driver did in four recordings."""

import unittest
from pathlib import Path

from optiscan.plustek.chip import motor_tables
from optiscan.plustek.chip.sequence import Aborted
from optiscan.plustek.chip.usbio import MotionRefused, check_no_motion
from optiscan.plustek.sequences import start
from tests.helpers.trace_io import TraceIo

CAPTURES = Path(__file__).resolve().parents[2] / "captures"
WITH_HOLDER = (
    "2026-12-06-usbtrace-3600/usb.log",
    "2026-12-07-full-strip-3600/usb.log",
    "2026-12-07-relaunch/1-holder.log",
)
NO_HOLDER = "2026-12-07-no-holder-start/usb.log"
RESTART_AFTER_HOLDER_REMOVED = "2026-12-07-relaunch/2-holder-removed.log"


def run(name: str):
    io = TraceIo(CAPTURES / name)
    return io, start.cold_start(io, sleep=io.sleep, clock=io.clock)


class ColdStartMatchesRecordings(unittest.TestCase):
    def test_with_holder(self):
        for name in WITH_HOLDER:
            with self.subTest(name):
                io, result = run(name)
                self.assertIs(result["holder"], True)
                self.assertAlmostEqual(result["move_seconds"], start.VENDOR_MOVE_SECONDS, delta=0.02)
                self.assertEqual([v for _, v in result["status"]], [0xD8, 0xD9, 0xF9, 0xF8, 0xD8])
                self.assertEqual(io.sent.count(("OUT", *start.START)), 1)
                # the next thing in the recording is not part of the start
                self.assertGreater(io.items[io.pos][0] - io.clock(), 0.4)

    def test_without_holder(self):
        io, result = run(NO_HOLDER)
        self.assertIs(result["holder"], False)
        self.assertIsNone(result["move_seconds"])
        self.assertEqual([v for _, v in result["status"]], [0xD0, 0xD8, 0xD0])
        self.assertNotIn(("OUT", *start.START), io.sent)
        self.assertFalse(any(kind == "BULKOUT" for kind, *_ in io.sent))
        self.assertGreater(io.items[io.pos][0] - io.clock(), 0.4)

    def test_pauses_are_the_vendors(self):
        for name in (*WITH_HOLDER, NO_HOLDER):
            with self.subTest(name):
                io, _ = run(name)
                ours = [(gap, pause) for gap, pause in io.pauses if pause]
                self.assertEqual(len(ours), 6 if name != NO_HOLDER else 5)
                for gap, pause in ours:
                    self.assertAlmostEqual(pause, gap, delta=0.004)
                # where we do not pause the vendor does not either (its status
                # polls during the move are up to 6 ms apart)
                for gap, pause in io.pauses:
                    if not pause:
                        self.assertLess(gap, 0.008)

    def test_motor_table_is_the_captured_one(self):
        table = motor_tables.pack(motor_tables.STARTUP_MOVE)
        folder = CAPTURES / "2026-12-06-usbtrace-3600/bulk-out"
        for name in ("out-00-t00001.051-512.bin", "out-01-t00001.053-512.bin"):
            self.assertEqual(table, (folder / name).read_bytes())
        io, _ = run(WITH_HOLDER[0])
        self.assertEqual([item[1] for item in io.sent if item[0] == "BULKOUT"], [table, table])

    def test_feed_length(self):
        self.assertEqual(start.FEED_STEPS, 0x001A22)


class Refusals(unittest.TestCase):
    def test_initialised_scanner_gets_no_write(self):
        # the vendor application restarted after the holder was pulled out
        io = TraceIo(CAPTURES / RESTART_AFTER_HOLDER_REMOVED)
        with self.assertRaises(Aborted) as raised:
            start.cold_start(io, sleep=io.sleep, clock=io.clock)
        self.assertIn("before any write", str(raised.exception))
        self.assertEqual(io.sent, [])

    def test_only_the_start_needs_the_motor_permit(self):
        io, _ = run(WITH_HOLDER[0])  # TraceIo passes every write through the guard
        with self.assertRaises(MotionRefused):
            check_no_motion(start.START.value, start.START.data)
        for op in start.emergency_stop(0x18):
            check_no_motion(op.value, op.data)

    def test_permit_does_not_cover_scan_or_flash(self):
        with self.assertRaises(MotionRefused):
            check_no_motion(0x83, bytes([0x01, 0x23]), allow_motor_start=True)
        with self.assertRaises(MotionRefused):
            check_no_motion(0x8B, b"\x01", allow_motor_start=True)


class Model:
    """A scanner with a holder in, answering as in the recordings, whose status
    register can be made to misbehave."""

    def __init__(self, status_after_init=0xD8, after_start=(0xD9, 0xD9, 0xF9, 0xF8), beyond_home=False):
        self.beyond_home = beyond_home  # the holder is deeper in than the home sensor
        self.regs = {0x03: 0x8F, 0x31: 0x80, 0x32: 0x1F}
        self.status_after_init, self.after_start = status_after_init, list(after_start)
        self.started = False
        self.sent: list[start.Write] = []
        self.now = 0.0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def read_gpio(self, brequest):
        return 0x00

    def bulk_out(self, data):
        pass

    def control_out(self, value, index, data, allow_motor_start=False):
        check_no_motion(value, data, allow_motor_start)
        self.sent.append(start.Write(value, index, bytes(data)))
        if value == 0x83:
            self.regs.update(zip(data[0::2], data[1::2]))
            self.started = self.started or self.regs.get(0x0F) == 0x01

    def control_in(self, value, index, length, brequest):
        self.now += 0.002
        if index in (0x0000, 0x0018):
            return bytes([0x00 if index == 0 else 0x02])
        reg = (value & 0x100) | (index >> 8)
        if reg == 0x101:
            if not self.started:
                if self.beyond_home and not self.regs[0x32] & 0x02:  # home sensor selected
                    return bytes([self.status_after_init & ~0x08, 0x55])
                return bytes([self.status_after_init, 0x55])
            return bytes([self.after_start.pop(0) if len(self.after_start) > 1 else self.after_start[0], 0x55])
        if reg == 0x31:
            return bytes([self.regs[0x31] & 0x80 | 0x77, 0x55])
        if reg == 0x32:
            sensor = 0x00 if self.beyond_home and not self.started and not self.regs[0x32] & 0x02 else 0x04
            return bytes([self.regs[0x32] & 0x03 | 0x98 | sensor, 0x55])
        return bytes([self.regs[reg], 0x55])


class Aborts(unittest.TestCase):
    STOP = start.emergency_stop(0x18)  # reg 0x02 is 18 during the start-up move

    def run_model(self, **how):
        model = Model(**how)
        with self.assertRaises(Aborted) as raised:
            start.cold_start(model, sleep=model.sleep, clock=model.clock)
        return model, str(raised.exception)

    def test_model_runs_clean_when_nothing_is_wrong(self):
        model = Model(after_start=(0xD9, 0xD9, 0xF9, 0xF8, 0xD8))
        result = start.cold_start(model, sleep=model.sleep, clock=model.clock)
        self.assertIs(result["holder"], True)
        self.assertEqual(model.sent.count(start.START), 1)
        self.assertNotIn(self.STOP[0], model.sent)

    def test_motor_running_after_the_registers(self):
        # what the scanner did on 2026-12-07: status f1 after the first pass
        model, why = self.run_model(status_after_init=0xF1)
        self.assertIn("first register pass", why)
        self.assertEqual(model.sent[-2:], start.emergency_stop(0x78))  # 78 from the base table
        self.assertNotIn(start.START, model.sent)
        self.assertEqual(len(model.sent), 20 + 2)  # the first pass, then only the stop

    def test_motor_bit_never_comes_up(self):
        model, why = self.run_model(after_start=(0xD8,))
        self.assertIn("never came up", why)
        self.assertEqual(model.sent[-3:], [start.START, *self.STOP])

    def test_move_does_not_finish(self):
        model, why = self.run_model(after_start=(0xD9,))
        self.assertIn("did not finish", why)
        self.assertEqual(model.sent[-3:], [start.START, *self.STOP])
        self.assertLess(model.now, 4.0)

    def test_motor_stops_short(self):
        model, why = self.run_model(after_start=(0xD9, 0xD8))
        self.assertIn("before the feed was finished", why)
        self.assertEqual(model.sent[-3:], [start.START, *self.STOP])


class HolderBeyondTheHomeSensor(unittest.TestCase):
    """2026-12-07: a pass was cut short with the power button and the holder
    stayed deeper in than the load leaves it. The home sensor then reads clear
    (reg 0x101 = d0, reg 0x32 = 99). The vendor does not look at that read."""

    def test_start_goes_on_and_makes_the_same_move(self):
        usual = Model(after_start=(0xD9, 0xD9, 0xF9, 0xF8, 0xD8))
        start.cold_start(usual, sleep=usual.sleep, clock=usual.clock)
        deep = Model(after_start=(0xD9, 0xD9, 0xF9, 0xF8, 0xD8), beyond_home=True)
        result = start.cold_start(deep, sleep=deep.sleep, clock=deep.clock)
        self.assertIs(result["beyond_home"], True)
        self.assertIs(result["holder"], True)
        self.assertEqual(deep.sent.count(start.START), 1)
        # the same transfers but the one that selects the loader sensor again:
        # reg 0x32 read 99 instead of 9d, and is written back with bit 1 set
        differ = [(a, b) for a, b in zip(usual.sent, deep.sent) if a != b]
        self.assertEqual(differ, [(start.Write(0x83, 0, bytes([0x32, 0x9F])), start.Write(0x83, 0, bytes([0x32, 0x9B])))])
        self.assertEqual(len(usual.sent), len(deep.sent))

    def test_usual_start_says_so(self):
        model = Model(after_start=(0xD9, 0xD9, 0xF9, 0xF8, 0xD8))
        self.assertIs(start.cold_start(model, sleep=model.sleep, clock=model.clock)["beyond_home"], False)

    def test_without_a_holder_the_read_must_be_set(self):
        io, result = run(NO_HOLDER)
        self.assertIs(result["beyond_home"], False)


class ColdState(unittest.TestCase):
    def test_power_on_states(self):
        self.assertIsNone(start.cold_state_problem(0x00, 0x00, 0x8F, 0x48))  # holder at the slot
        self.assertIsNone(start.cold_state_problem(0x00, 0x00, 0x8F, 0x40))  # no holder
        self.assertIsNone(start.cold_state_problem(0x01, 0x00, 0x8F, 0x48))  # an interrupt byte waits
        self.assertIn("power-on", start.cold_state_problem(0x02, 0x00, 0x8F, 0x48))

    def test_initialised_states_are_refused(self):
        for state in (
            (0x01, 0x22, 0x00, 0xD0),  # 2026-12-07, after our init, holder pulled out
            (0x00, 0x22, 0x00, 0xF0),  # after a vendor session, holder pulled out
            (0x00, 0x22, 0x00, 0xF8),  # after a vendor session, holder in
            (0x01, 0x22, 0x00, 0xD8),  # after our init
        ):
            self.assertIn("power-on", start.cold_state_problem(*state))

    def test_running_motor_is_refused(self):
        self.assertIn("motor is running", start.cold_state_problem(0x01, 0x22, 0x00, 0xF1))


if __name__ == "__main__":
    unittest.main()


class OutMoveAgain(unittest.TestCase):
    """The start-up move again from the state the cold start leaves (start.OutMove): for a holder that the start
    brought an inch out of a place deeper than the home sensor."""

    def model(self, reg31=0xF7, statuses=(0xD8, 0xD9, 0xD9, 0xF9, 0xF8, 0xD8)):
        m = Model(after_start=statuses)
        m.started = True
        m.regs.update({0x01: 0x22, 0x02: 0x58, 0x03: 0x00, 0x09: 0x00, 0x31: 0xF7, 0x32: 0x9F, 0x100: 0xF0})
        plain = m.control_in

        def control_in(value, index, length, brequest):
            if (value & 0x100) | (index >> 8) == 0x31:
                m.now += 0.002
                return bytes([reg31, 0x55])
            return plain(value, index, length, brequest)

        m.control_in = control_in
        return m

    def test_the_same_move_as_the_start_and_the_start_state_after_it(self):
        usual = Model(after_start=(0xD9, 0xD9, 0xF9, 0xF8, 0xD8))
        start.cold_start(usual, sleep=usual.sleep, clock=usual.clock)
        m = self.model()
        r = start.out_move(m, sleep=m.sleep, clock=m.clock)
        self.assertEqual(m.sent.count(start.START), 1)
        self.assertEqual((r["holder"], r["held"]), (True, False))
        # the move's writes are those of the start-up move, from reg 0x09 = 08 to 09 = 00
        def move(sent):
            a = sent.index(start.Write(0x83, 0, bytes([0x09, 0x08])))
            b = sent.index(start.Write(0x83, 0, bytes([0x09, 0x00])), a)
            return sent[a:b + 1]
        self.assertEqual(move(m.sent), move(usual.sent))
        self.assertEqual({reg: m.regs[reg] for reg, _ in start.IDLE_MOTOR_REGS}, dict(start.IDLE_MOTOR_REGS))

    def test_a_held_button_is_let_through_and_said(self):
        m = self.model(reg31=0xB3)
        self.assertIs(start.out_move(m, sleep=m.sleep, clock=m.clock)["held"], True)

    def test_from_any_other_state_nothing_is_written(self):
        m = self.model()
        m.regs[0x02] = 0x30  # after a pass
        with self.assertRaises(Aborted) as raised:
            start.out_move(m, sleep=m.sleep, clock=m.clock)
        self.assertIn("before any write", str(raised.exception))
        self.assertEqual(m.sent, [])

    def test_the_button_bits(self):
        self.assertTrue(start.held(0xB3))
        self.assertFalse(start.held(0xF7))
        self.assertIsNone(start.after_start_problem((0x22, 0x58, 0x00, 0x00, 0xB3, 0x9F, 0xF0, 0xD8)))
        self.assertIsNotNone(start.after_start_problem((0x22, 0x58, 0x00, 0x00, 0xA3, 0x9F, 0xF0, 0xD8)))

    def test_the_driver_moves_again_while_the_button_is_held(self):
        from optiscan.plustek import driver
        one = (0xD8, 0xD9, 0xD9, 0xF9, 0xF8, 0xD8)
        m = self.model(statuses=one + one + (0xD8,))
        reads = iter([0xF7, 0xB3, 0xB3, 0xF7])
        plain = m.control_in

        def control_in(value, index, length, brequest):
            if (value & 0x100) | (index >> 8) == 0x31:
                return bytes([next(reads), 0x55])
            return plain(value, index, length, brequest)

        m.control_in = control_in
        m.read_reg = lambda reg, brequest: plain((reg & 0x100) | 0x8E, ((reg & 0xFF) << 8) | 0x22, 2, brequest)[0]
        m.read_interrupt = lambda timeout_ms: None
        d = driver.Driver.over(m, sleep=m.sleep, clock=m.clock)
        r = d.out_move()
        self.assertEqual(r["moves"], 2)
        self.assertEqual(m.sent.count(start.START), 2)
