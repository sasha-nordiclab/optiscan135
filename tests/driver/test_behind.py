"""The lines of a pass written behind the reading (optiscan/core/behind.py, Driver._recorded; docs/protocol.md, "An infrared pass
read too slowly"): the reading goes on while a write stands still, and everything else is as if each piece were written before
the next is read. On the models of test_driver.py and test_driver135i.py; none of it has run on a scanner."""

import errno
import os
import re
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from optiscan.core import behind, runlog
from optiscan.plustek import driver, models
from optiscan.plustek.chip import session
from optiscan.plustek.chip.sequence import emergency_stop
from optiscan.plustek.sequences import widescan
from tests.driver.test_driver import WideFramesModel
from tests.models.test_driver135i import ALL, WithInfrared, made

PASSES = [{"first_line": 3338, "lines": 160, "exposure": 3}, {"first_line": 8714, "lines": 80, "exposure": 2}]  # 20 and 10 reads
SIZES = [p["lines"] * widescan.LINE_BYTES for p in PASSES]
WAIT = 5.0  # seconds a write waits for reads that never come


class Watched:
    """A model that keeps every transfer in order, and numbers the pieces of the passes in their data."""

    def __init__(self):
        super().__init__()
        self.ops, self.taken, self.at_read = [], 0, {}

    def control_out(self, value, index, data, **allow):
        self.ops.append(("out", value, index, bytes(data)))
        super().control_out(value, index, data, **allow)

    def control_in(self, value, index, length, brequest=0xA0):
        self.ops.append(("in", value, index, length))
        return super().control_in(value, index, length, brequest)

    def bulk_out(self, data):
        self.ops.append(("bulk out", bytes(data)))
        super().bulk_out(data)

    def read_interrupt(self, timeout_ms):
        self.ops.append(("interrupt", timeout_ms))

    def bulk_in(self, length, timeout_ms=None):
        self.ops.append(("bulk in", length))
        data = super().bulk_in(length, timeout_ms)
        if not self.passes:  # the calibration
            return data
        time.sleep(0.001)
        self.taken += 1
        if self.taken in self.at_read:
            self.at_read[self.taken]()
        return bytes([self.taken]) * length


class Wide(Watched, WideFramesModel):
    pass


class Unit135i(Watched, WithInfrared):
    pass


def slow_files(before):
    """`open` for the driver: `before(n)` is called ahead of the n-th write (from 1) of all its files; `done`: how many have ended."""
    count, done = [0], [0]

    class File:
        def __init__(self, path, mode, **more):
            self.f = open(path, mode, **more)

        def write(self, data):
            count[0] += 1
            before(count[0])
            n = self.f.write(data)
            done[0] += 1
            return n

        def __getattr__(self, name):
            return getattr(self.f, name)

    File.count, File.done = count, done
    return File


class InThePass(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out, self.read_on = Path(tmp.name) / "out", []

    def driver(self, io, **more):
        d = driver.Driver.over(io, sleep=io.sleep, clock=io.clock, **more)
        d.eject_button = True
        self.d = d
        return d

    def until_read(self, io, number):
        """Holds up a write until the model has given piece `number`: before there was a thread it never came."""
        end = time.monotonic() + WAIT
        while io.taken < number and time.monotonic() < end:
            time.sleep(0.001)
        self.read_on.append(io.taken >= number)

    def caught_up(self, wrote, most=WAIT):
        """Holds up a read until `wrote()`: the disk of the computer that runs the tests has pauses of its own, and a pause
        made here must not begin with the pass read to its end already."""
        end = time.monotonic() + most
        while not wrote() and time.monotonic() < end:
            time.sleep(0.001)

    def scan(self, io, before=lambda n: None, files=None, passes=PASSES, on_data=None, **more):
        """A run over `io`, the files kept as the scanner's lines (what follows the passes is not of interest here)."""
        d = self.driver(io, **more)
        files = files or slow_files(before)
        try:
            with mock.patch.object(driver, "open", files, create=True), mock.patch.object(d, "_develop_frames", lambda *a: None):
                return d.scan_frames(self.out, [dict(p) for p in passes], sensor_speed=1), files.count[0]
        finally:
            self.assertFalse([t for t in threading.enumerate() if t.name == "lines of a pass"])

    def kept(self, n=1):
        return (self.out / f"frame-{n}-sensor.raw").read_bytes()

    def pieces(self, first, last):
        return b"".join(bytes([n]) * session.READ_CHUNK for n in range(first, last + 1))

    def stopped(self, *args, **more):
        with self.assertRaises(driver.Stopped) as raised:
            self.scan(*args, **more)
        self.assertEqual(self.read_on, [True] * len(self.read_on))
        self.assertTrue(self.read_on)
        return raised.exception

    def test_a_disk_that_stands_still_does_not_hold_up_the_reading(self):
        plain, io, during = Wide(), Wide(), []
        self.scan(plain)
        want = self.kept(1), self.kept(2)

        def stall(n):
            if n in (4, 23):
                had = io.taken
                time.sleep(0.5)
                during.append(io.taken - had)

        files = slow_files(stall)
        io.at_read = {n: lambda n=n: self.caught_up(lambda: files.done[0] >= n - 1) for n in (4, 23)}
        result, _ = self.scan(io, files=files)
        self.assertTrue(len(during) == 2 and min(during) >= 3, during)
        self.assertEqual((self.kept(1), self.kept(2)), want)
        self.assertEqual(want, (self.pieces(1, 20), self.pieces(21, 30)))
        self.assertEqual(result["lines"], 240)
        self.assertEqual(io.ops, plain.ops)  # every transfer, the reads of the button among them, in its order

    def test_a_135i_whose_log_stands_still_too(self):
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: ALL}):
            logs, ops, during = [], [], []
            for stalls in (False, True):
                _, d = made(self.out / str(stalls))
                d.io = io = Unit135i()
                d._sleep, d._clock = io.sleep, io.clock

                def stall(first, io=io):
                    """Once, at a write in the middle of a pass, `first` of the pieces of both passes read."""
                    left = [stalls]

                    def before(n):
                        if left[0] and first <= io.taken < first + 12 and (first == 3 or files.done[0] >= 24):  # the log only once the lines are caught up with
                            left[0], had = False, io.taken
                            time.sleep(0.5)
                            during.append(io.taken - had)
                    return slow_files(before)

                files = stall(3)
                io.at_read = {n: lambda n=n, files=files: self.caught_up(lambda: files.done[0] >= n - 1) for n in (3, 25)}
                d.infrared_separate = True
                passes = [{**PASSES[0], "lines": 320, "stay": True}, {"first_line": 3658, "lines": 320, "dpi": 1800, "exposure": 1, "infrared": True, "here": True}]
                with mock.patch.object(driver, "open", files, create=True), mock.patch.object(runlog, "open", stall(25), create=True):
                    r = d.scan_frames(self.out / str(stalls), passes, sensor_speed=1)
                self.assertEqual(r["lines"], 640)
                text = next((self.out / str(stalls) / "logs").rglob("usb-*.log")).read_text()
                times = [float(t) for t in re.findall(r"^t=(\S+)", text, re.M)]
                self.assertEqual(times, sorted(times))
                logs.append([line.split(" ", 1)[1] for line in text.splitlines() if "written by" not in line])
                ops.append(io.ops)
        self.assertTrue(len(during) == 2 and min(during) >= 3, during)  # the lines of the first pass, the log in the second
        self.assertEqual(logs[0], logs[1])  # the log has every transfer in its order
        self.assertEqual(ops[0], ops[1])

    def test_a_disk_that_fills_behind_the_reading(self):
        io, wrote = Wide(), []
        io.at_read = {9: lambda: (self.caught_up(lambda: len(wrote) >= 4), time.sleep(0.3))}  # the failure comes before the tenth

        def full(n):
            wrote.append(n)
            if n == 4:
                self.until_read(io, 9)
                raise OSError(errno.ENOSPC, "No space left on device")

        e = self.stopped(io, full)
        self.assertTrue(e.cancelled and e.home, e.reason)
        self.assertIsInstance(e.__cause__, driver.DiskFull)
        self.assertEqual((wrote, self.kept(), e.lines), ([1, 2, 3, 4], self.pieces(1, 3), 24))  # nothing after the piece that failed
        self.assertLess(io.taken, 20)
        self.assertEqual((io.place, len(io.passes)), (0, 1))
        stop = [("out", t.value, t.index, bytes(t.data)) for t in emergency_stop(0x30)]
        self.assertFalse(any(t in io.ops for t in stop))

    def test_a_disk_that_fills_with_the_last_lines_of_a_pass_ends_that_pass(self):
        io = Wide()

        def full(n):
            if n == 18:
                self.until_read(io, 20)
                raise OSError(errno.ENOSPC, "No space left on device")

        e = self.stopped(io, full)
        self.assertIsInstance(e.__cause__, driver.DiskFull)
        self.assertEqual((io.taken, len(io.passes), io.place), (20, 1, 0))  # the next one was not begun

    def test_stop_while_the_disk_stands_still(self):
        for button in (False, True):
            with self.subTest(button=button):
                io = Wide()
                self.read_on.clear()
                if button:
                    look = io.read_interrupt
                    io.read_interrupt = lambda ms: look(ms) or (0x44 if io.taken >= 9 else None)
                    io.at_read = {9: lambda: io.sleep(1)}  # time for the next look at the button
                else:
                    io.at_read = {9: lambda: self.d.cancel()}
                e = self.stopped(io, lambda n: n == 4 and self.until_read(io, 9))
                self.assertTrue(e.cancelled and e.home, e.reason)
                self.assertEqual(e.reason, driver.EJECT_PRESSED if button else "cancelled")
                self.assertEqual(io.taken, 9)  # nothing more was asked for
                self.assertEqual((self.kept(), e.lines), (self.pieces(1, 9), 72))  # and what had come is in the file

    def test_what_is_told_of_is_in_the_file_and_an_exception_of_on_data_reaches_the_caller(self):
        io, told = Wide(), []
        d = self.driver(io)

        class Odd(Exception):
            pass

        def on_data(data):
            told.append(data[0])
            self.assertGreaterEqual((self.out / "sensor.raw").stat().st_size, len(told) * session.READ_CHUNK)
            if len(told) == 4:
                self.until_read(io, 9)
                raise Odd("made up")

        with self.assertRaises(Odd), mock.patch.object(driver.framescan, "strip_preview", lambda: {**PASSES[0], "stay": True}):
            d.strip_preview(self.out, on_data=on_data)
        self.assertEqual((told, self.read_on), ([1, 2, 3, 4], [True]))
        self.assertFalse(d.strip_open)
        self.assertFalse([t for t in threading.enumerate() if t.name == "lines of a pass"])
        stop = [("out", t.value, t.index, bytes(t.data)) for t in emergency_stop(0x10)]
        self.assertTrue(all(t in io.ops for t in stop))  # the motor stop, as for any fault

    def test_no_more_than_the_room_waits(self):
        io, most = Wide(), []

        def stall(n):
            if n == 3:
                self.until_read(io, 7)  # the third, the three that wait behind it, and one in the hand of the reading
                time.sleep(0.2)
            most.append(io.taken - n)

        with mock.patch.object(behind, "ROOM", 4 * session.READ_CHUNK):
            self.scan(io, stall)
        self.assertEqual((self.read_on, max(most)), ([True], 4))
        self.assertEqual(self.kept(1), self.pieces(1, 20))


class Alone(unittest.TestCase):
    def test_while_it_keeps_up_a_piece_is_done_with_before_the_next(self):
        done = []
        with mock.patch.object(behind, "PATIENCE", WAIT):
            b = behind.Behind(lambda number, data: (time.sleep(0.02), done.append(number)))
            for n in range(5):
                b.put(n, b"x")
                self.assertEqual(done, list(range(n + 1)))
            b.close()

    def test_a_failure_after_the_last_piece_was_put_is_not_lost(self):
        go = threading.Event()

        def do(number, data):
            go.wait(WAIT)
            raise ValueError(number)

        b = behind.Behind(do)
        b.put(1, b"x")
        b.put(2, b"x")
        go.set()
        b.close()
        self.assertEqual(b.unsaid.args, (1,))


if __name__ == "__main__":
    unittest.main()
