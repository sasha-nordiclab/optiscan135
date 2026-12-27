"""Driver.stage() on every state it tells apart (cold, cold_no_holder, started, loaded, after_pass, ejected, other)
and at its edges: reads only, what "why" holds, the button bits, a motor that runs, a driver not connected, a
call already running. The scanner is a table of registers that fails on any write."""

import unittest

from optiscan.plustek import driver, models
from optiscan.plustek.sequences import calibrate, load

AFTER_LOAD = dict(zip(calibrate.AFTER_LOAD_REGS, calibrate.AFTER_LOAD))
AFTER_PASS = dict(zip(calibrate.AFTER_LOAD_REGS, calibrate.AFTER_PASS))
AFTER_START = dict(zip(load.AFTER_START_REGS, load.AFTER_START))
AFTER_EJECT = dict(zip(load.AFTER_START_REGS, load.AFTER_EJECT))
COLD = {0x01: 0x00, 0x03: 0x8F, 0x101: 0x48}


class Table:
    """Registers and the gpio as given (0x55 for any register not named: no state of ours); fails on any write."""

    def __init__(self, regs, gpio=0x00, model=models.OF135):
        self.regs, self.gpio, self.model, self.reads = dict(regs), gpio, model, []

    def read_reg(self, reg, brequest=0x04):
        self.reads.append(reg)
        return self.regs.get(reg, 0x55)

    def read_gpio(self, brequest=0x0C):
        self.reads.append("gpio")
        return self.gpio

    def control_out(self, *a, **k):
        raise AssertionError("a write")

    bulk_out = open_like_vendor = control_out


def stage(regs, gpio=0x00, **kw):
    return driver.Driver.over(Table(regs, gpio, **kw)).stage()


class States(unittest.TestCase):
    def test_cold_with_and_without_a_holder(self):
        self.assertEqual(stage(COLD)["stage"], "cold")
        self.assertEqual(stage({**COLD, 0x101: 0x40})["stage"], "cold_no_holder")
        self.assertEqual(stage(COLD, gpio=0x01)["stage"], "cold")                # a byte waiting on the interrupt endpoint
        got = stage(COLD)
        self.assertEqual(got["why"], {"cold": None})                              # nothing else was asked

    def test_started(self):
        got = stage(AFTER_START)
        self.assertEqual(got["stage"], "started")
        self.assertIsNone(got["why"]["started"])
        self.assertIn("power-on state", got["why"]["cold"])
        self.assertEqual(set(got["why"]), {"cold", "started"})

    def test_started_with_a_button_held(self):
        from optiscan.plustek.sequences.start import BUTTON_BITS
        held = {**AFTER_START, 0x31: AFTER_START[0x31] & ~BUTTON_BITS}
        self.assertEqual(stage(held)["stage"], "started")
        self.assertNotEqual(stage({**AFTER_START, 0x31: 0x00})["stage"], "started")      # other bits are not buttons

    def test_loaded(self):
        for reg03, status in ((0x00, calibrate.STATUS_IDLE), (0x30, calibrate.STATUS_IDLE | calibrate.LAMP)):
            with self.subTest(lamp=bool(reg03)):
                got = stage({**AFTER_LOAD, 0x03: reg03, 0x101: status})
                self.assertEqual(got["stage"], "loaded")
                self.assertIsNone(got["why"]["loaded"])
                self.assertIn("after a pass it is", got["why"]["after_pass"])
                self.assertEqual(set(got["why"]), {"cold", "started", "loaded", "after_pass"})

    def test_after_a_pass(self):
        regs = {**AFTER_PASS, 0x03: calibrate.AFTER_PASS_REG03, 0x101: calibrate.STATUS_IDLE | calibrate.FEEDFSH}
        got = stage(regs)
        self.assertEqual(got["stage"], "after_pass")
        self.assertIsNone(got["why"]["after_pass"])
        self.assertIsNotNone(got["why"]["loaded"])                                # not the state the load leaves

    def test_ejected_with_the_holder_out_and_in(self):
        for holder in (False, True):
            with self.subTest(holder=holder):
                status = load.AFTER_EJECT[-1] if holder else load.AFTER_EJECT[-1] & ~load.LOADER
                got = stage({**AFTER_EJECT, 0x101: status})
                self.assertEqual(got["stage"], "ejected")
                self.assertIsNone(got["why"]["ejected"])
                self.assertEqual(set(got["why"]), {"cold", "started", "loaded", "after_pass", "ejected"})

    def test_other(self):
        for name, regs in (("unknown registers", {}), ("motor running", {**AFTER_START, 0x101: 0xD9}),
                           ("a pass that left 0x03 as the load does", {**AFTER_PASS, 0x03: 0x00, 0x101: 0xF8}),
                           ("eject state, wrong 0x02", {**AFTER_EJECT, 0x02: 0x19})):
            with self.subTest(name):
                got = stage(regs)
                self.assertEqual(got["stage"], "other")
                self.assertEqual(set(got["why"]), {"cold", "started", "loaded", "after_pass", "ejected"})
                self.assertTrue(all(why for why in got["why"].values()), got["why"])    # a reason for each

    def test_the_motor_running_is_named_where_the_checks_look_at_it(self):
        got = stage({**AFTER_START, 0x101: load.AFTER_START[-1] | 0x01})
        self.assertIn("motor is running", got["why"]["cold"])
        self.assertIn("motor is running", got["why"]["started"])

    def test_the_cold_state_needs_the_registers_and_not_the_gpio_alone(self):
        for regs, gpio in ((COLD, 0x02), ({**COLD, 0x01: 0x22}, 0), ({**COLD, 0x03: 0x00}, 0), ({**COLD, 0x101: 0x49}, 0)):
            with self.subTest(regs=regs, gpio=gpio):
                self.assertNotIn(stage(regs, gpio)["stage"], ("cold", "cold_no_holder"))


class Reads(unittest.TestCase):
    def test_nothing_is_written_in_any_state(self):
        for regs in (COLD, AFTER_START, AFTER_LOAD, AFTER_PASS, AFTER_EJECT, {}):
            stage(regs)                                                           # Table fails on a write

    def test_a_state_stops_the_reading_where_it_is_found(self):
        cold = Table(COLD)
        driver.Driver.over(cold).stage()
        self.assertEqual(sorted(map(str, cold.reads)), sorted(map(str, [0x01, 0x03, 0x101, "gpio"])))
        started = Table(AFTER_START)
        driver.Driver.over(started).stage()
        self.assertEqual(len(started.reads), 4 + len(load.AFTER_START_REGS))

    def test_a_model_that_is_not_written_to_can_be_read(self):
        self.assertEqual(stage(COLD, model=models.OF135I)["stage"], "cold")


class Calling(unittest.TestCase):
    def test_not_connected(self):
        with self.assertRaises(driver.Refused) as raised:
            driver.Driver().stage()
        self.assertEqual(raised.exception.kind, "state")

    def test_the_driver_is_free_again_after_a_call_and_after_an_error(self):
        d = driver.Driver.over(Table(COLD))
        d.stage()
        d.stage()                                                                 # the lock was let go
        broken = driver.Driver.over(Table(COLD))
        broken.io.read_reg = lambda *a, **k: (_ for _ in ()).throw(OSError("unplugged"))
        for _ in range(2):
            with self.assertRaises(OSError):
                broken.stage()                                                    # not Busy the second time: the lock was let go
        broken.io = Table(COLD)
        self.assertEqual(broken.stage()["stage"], "cold")

    def test_another_call_is_running(self):
        d = driver.Driver.over(Table(COLD))
        self.assertTrue(d._lock.acquire(blocking=False))
        try:
            with self.assertRaises(driver.Busy):
                d.stage()
        finally:
            d._lock.release()
        self.assertEqual(d.stage()["stage"], "cold")


if __name__ == "__main__":
    unittest.main()
