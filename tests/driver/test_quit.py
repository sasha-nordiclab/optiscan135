"""The quit sequence must do, transfer for transfer and pause for pause, what
the vendor driver did at the end of the two recordings of a scan."""

import unittest
from pathlib import Path

from optiscan.plustek.chip import motor_tables, sequence, session
from optiscan.plustek.sequences import quit
from tests.driver.test_session import flatten
from tests.helpers.trace_io import TraceIo

CAPTURES = Path(__file__).resolve().parents[2] / "captures"
LOGS = ("2026-12-06-usbtrace-3600/usb.log", "2026-12-07-full-strip-3600/usb.log")
REG02_30 = ("OUT", 0x83, 0, bytes([0x02, 0x30]))
LAMP_OFF = ("OUT", 0x83, 0, bytes([0x03, 0x00]))


def run(log: str):
    io = TraceIo(CAPTURES / log)
    after_pass = max(i for i, item in enumerate(io.items) if item[1:] == REG02_30)
    first = next(i for i in range(after_pass, len(io.items)) if io.items[i][1:] == LAMP_OFF)
    io.seek(io.items[first][0])
    result = quit.quit(io, sleep=io.sleep, clock=io.clock)
    return io, result


class QuitMatchesRecordings(unittest.TestCase):
    def test_transfers(self):
        for log in LOGS:
            with self.subTest(log):
                io, result = run(log)
                self.assertEqual(io.sent, flatten(session.quit_move()))
                self.assertEqual([v for _, v in result["status"]], [0xF8, 0xD9, 0xF9, 0xF8])
                self.assertAlmostEqual(result["move_seconds"], quit.MOVE_SECONDS, delta=0.02)
                # all that is left in the recording: clear halt on the three endpoints
                left = io.items[io.pos:]
                self.assertEqual([item[1:] for item in left], [("OUT", 0, ep, b"") for ep in (0x81, 0x02, 0x83)])

    def test_pause_is_the_vendors(self):
        for log in LOGS:
            with self.subTest(log):
                io, _ = run(log)
                ((gap, pause),) = [(gap, pause) for gap, pause in io.pauses if pause]
                self.assertEqual(round(pause, 3), 0.011)
                self.assertAlmostEqual(pause, gap, delta=0.004)

    def test_one_motor_start_with_the_scan_table(self):
        io, _ = run(LOGS[0])
        self.assertEqual(io.sent.count(("OUT", *sequence.START)), 1)
        table = motor_tables.pack(motor_tables.FAST_AT_SCAN)
        self.assertEqual([item[1] for item in io.sent if item[0] == "BULKOUT"], [table] * 2)
        self.assertEqual(quit.STEPS, 0x000C12)


class StateCheck(unittest.TestCase):
    def test_after_scan(self):
        self.assertIsNone(quit.after_scan_problem(quit.AFTER_SCAN))

    def test_after_load_is_refused(self):
        state = (0x22, 0x1C, 0x00, 0x00, 0xF7, 0x9D, 0x0E, 0xF0, 0xD8)
        self.assertIn("0x002 = 1c", quit.after_scan_problem(state))

    def test_what_a_cancelled_pass_leaves_is_taken(self):
        cut = {0x33: 0x2E, 0x101: 0xE8}  # the scanner, 2026-12-09: a pass cancelled after 336 lines, the holder back home
        both = tuple(cut.get(reg, v) for reg, v in zip(quit.AFTER_SCAN_REGS, quit.AFTER_SCAN))
        self.assertIsNone(quit.after_scan_problem(both))
        for reg in cut:  # and either alone
            self.assertIsNone(quit.after_scan_problem(tuple(cut[reg] if r == reg else v for r, v in zip(quit.AFTER_SCAN_REGS, quit.AFTER_SCAN))))
        self.assertIn("0x101", quit.after_scan_problem((*quit.AFTER_SCAN[:-1], 0xD8)))  # anything else is still refused

    def test_a_pass_cancelled_in_its_first_lines_is_taken(self):
        # the scanner, 2026-12-10 00:04: cancelled after 16 lines, the holder still on the home sensor, no feed made
        self.assertIsNone(quit.after_scan_problem((*quit.AFTER_SCAN[:-1], 0xC8)))
        self.assertIn("motor", quit.after_scan_problem((*quit.AFTER_SCAN[:-1], 0xC9)))

    def test_after_load(self):
        # the vendor's eject button moves the holder out right after the load too; the quit's check alone refuses it
        state = (0x22, 0x1C, 0x00, 0x00, 0xF7, 0x9D, 0x0E, 0xF0, 0xD8)  # read on the scanner 2026-12-10 23:17
        self.assertIsNone(quit.after_load_problem(state))
        self.assertIn("0x101", quit.after_load_problem((*state[:-1], 0xF8)))
        self.assertIn("motor", quit.after_load_problem((*state[:-1], 0xD9)))
        self.assertIn("0x003", quit.after_load_problem((0x22, 0x1C, 0x30, *state[3:])))  # the lamp on (calibrate): no

    def test_a_held_eject_button_is_let_through(self):
        # reg 0x31 reads b3 while the Eject button of the scanner is held (2026-12-10); the editor ejects on its byte
        held = tuple(0xB3 if reg == 0x31 else v for reg, v in zip(quit.AFTER_SCAN_REGS, quit.AFTER_SCAN))
        self.assertIsNone(quit.after_scan_problem(held))
        self.assertIsNone(quit.after_load_problem(tuple(0xB3 if reg == 0x31 else v for reg, v in zip(quit.AFTER_SCAN_REGS, quit.AFTER_LOAD))))
        self.assertIn("0x031", quit.after_scan_problem(tuple(0x33 if reg == 0x31 else v for reg, v in zip(quit.AFTER_SCAN_REGS, quit.AFTER_SCAN))))

    def test_running_motor_is_refused(self):
        state = (*quit.AFTER_SCAN[:-1], 0xF9)
        self.assertIn("motor", quit.after_scan_problem(state))


class Model:
    """A scanner after a scan whose status register follows a script once the
    motor is started, the last value repeating."""

    def __init__(self, script):
        self.script, self.started = list(script), False
        self.regs = {0x31: 0xF7, 0x32: 0x9D}
        self.sent: list[sequence.Write] = []
        self.now = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        self.sent.append(sequence.Write(value, index, bytes(data)))
        if value == 0x83:
            for reg, v in zip(data[0::2], data[1::2]):
                self.regs[reg] = v
            self.started = self.started or bytes(data) == sequence.START.data

    def control_in(self, value, index, length, brequest=0xA0):
        if (value, index) == (0x8E, 0x0018):
            return b"\x02"
        reg = (value & 0x100) | (index >> 8)
        self.now += 0.002
        if reg == 0x101:
            if not self.started:
                return bytes([getattr(self, "idle", 0xF8), 0x55])
            v = self.script.pop(0) if len(self.script) > 1 else self.script[0]
            return bytes([v, 0x55])
        return bytes([self.regs[reg], 0x55])

    def bulk_out(self, data):
        pass


class Faults(unittest.TestCase):
    def stops(self, model) -> list:
        stop = sequence.emergency_stop(0x18)
        return [i for i in range(len(model.sent)) if model.sent[i : i + len(stop)] == stop]

    def test_good_run_sends_no_stop(self):
        model = Model((0xD9, 0xF9, 0xF8))
        quit.quit(model, sleep=model.sleep, clock=model.clock)
        self.assertEqual(self.stops(model), [])
        self.assertEqual(model.regs[0x31], 0x77)

    def test_the_eject_leaves_the_standby_alone(self):
        # the vendor's eject button: the quit's move, no standby, so the next holder can be loaded (load.after_eject_problem)
        model, standby = Model((0xD9, 0xF9, 0xF8)), Model((0xD9, 0xF9, 0xF8))
        quit.eject(model, sleep=model.sleep, clock=model.clock)
        quit.quit(standby, sleep=standby.sleep, clock=standby.clock)
        self.assertEqual(model.regs[0x31], 0xF7)
        self.assertEqual(self.stops(model), [])
        self.assertNotIn(0x31, [d.data[0] for d in model.sent if d.value == 0x83])
        rest = [d for d in standby.sent if not (d.value == 0x83 and d.data[0] == 0x31)]
        self.assertEqual(model.sent, rest)  # the same transfers but for the two writes of 0x31

    def test_the_eject_while_the_button_is_held(self):
        model = Model((0xD9, 0xF9, 0xF8))
        model.regs[0x31] = 0xB3
        quit.eject(model, sleep=model.sleep, clock=model.clock)
        self.assertEqual((self.stops(model), model.regs[0x31]), ([], 0xB3))

    def driver(self, model):
        from optiscan.plustek import driver
        model.read_reg = lambda reg, brequest: model.control_in((reg & 0x100) | 0x8E, (reg & 0xFF) << 8, 2, brequest)[0]
        model.join = lambda: None
        return driver.Driver.over(model, sleep=model.sleep, clock=model.clock)

    def test_the_driver_ejects_after_the_load_but_does_not_quit_from_there(self):
        from optiscan.plustek import driver
        for standby in (True, False):
            model = Model((0xD9, 0xF9, 0xF8))
            model.idle = 0xD8
            model.regs.update({0x01: 0x22, 0x02: 0x1C, 0x03: 0x00, 0x09: 0x00, 0x33: 0x0E, 0x100: 0xF0})
            d = self.driver(model)
            if standby:  # the standby quit from the state the load leaves is in no recording
                with self.assertRaises(driver.Refused):
                    d.quit()
                self.assertEqual(model.sent, [])
            else:
                d.eject()
                self.assertEqual((self.stops(model), model.regs[0x31]), ([], 0xF7))

    def test_the_standby_quit_waits_for_the_button(self):
        from optiscan.plustek import driver
        model = Model((0xD9, 0xF9, 0xF8))
        model.regs.update({0x01: 0x22, 0x02: 0x30, 0x03: 0x20, 0x09: 0x00, 0x31: 0xB3, 0x33: 0x0E, 0x100: 0xF0})
        with self.assertRaises(driver.Refused):
            self.driver(model).quit()
        self.assertEqual(model.sent, [])

    def test_the_eject_right_after_the_load(self):
        model = Model((0xD9, 0xF9, 0xF8))
        model.idle = 0xD8
        model.regs.update({0x02: 0x1C, 0x03: 0x00})
        quit.eject(model, sleep=model.sleep, clock=model.clock, after_load=True)
        self.assertEqual((self.stops(model), model.regs[0x31]), ([], 0xF7))
        model = Model((0xD9, 0xF9, 0xF8))
        model.idle = 0xD8
        with self.assertRaises(sequence.Aborted):  # the scan's eject does not take that status
            quit.eject(model, sleep=model.sleep, clock=model.clock)

    def test_motor_that_never_starts(self):
        model = Model((0xF8,))
        with self.assertRaises(sequence.Aborted):
            quit.quit(model, sleep=model.sleep, clock=model.clock)
        self.assertEqual(len(self.stops(model)), 1)

    def test_move_that_does_not_end(self):
        model = Model((0xD9,))
        with self.assertRaises(sequence.Aborted):
            quit.quit(model, sleep=model.sleep, clock=model.clock)
        self.assertEqual(len(self.stops(model)), 1)
        self.assertLess(model.now, quit.TIME_LIMIT_SECONDS + 0.1)

    def test_sensor_bit_dropping(self):
        model = Model((0xD9, 0xD1))
        with self.assertRaises(sequence.Aborted):
            quit.quit(model, sleep=model.sleep, clock=model.clock)
        self.assertEqual(len(self.stops(model)), 1)


if __name__ == "__main__":
    unittest.main()
