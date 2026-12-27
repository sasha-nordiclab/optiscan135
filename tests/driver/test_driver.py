"""The driver of optiscan/plustek/driver.py: what it refuses, what it sends (the same as
the sequences it calls), what it reports, and how it is cancelled. The scan
runs against the model of test_framescan; nothing here touches a scanner."""

import contextlib
import io
import json
import os
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from optiscan import __main__ as cli, picture
from optiscan.core import behind
from optiscan.picture import wide
from optiscan.plustek import driver, models
from optiscan.plustek.chip import session
from optiscan.plustek.chip.sequence import emergency_stop
from optiscan.plustek.chip.usbio import ScannerNotFound
from optiscan.plustek.sequences import framescan, load, scan, widescan
from tests.driver.test_framescan import Model
from tests.driver.test_speedtest import front_end_data

OPTIONS = driver.ScanOptions(scan.HALF, scan.FLAT, 1, 300)  # the short pass, as `prescan` makes it


class ScanModel(Model):
    """The model of test_framescan in the state the holder load leaves, with
    what is sent to it kept."""

    def __init__(self):
        super().__init__(long_darks=())
        self.regs[0x33] = 0x0E
        self.sent = []
        self.reads = 0

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        self.sent.append(("OUT", value, index, bytes(data)))
        super().control_out(value, index, data, allow_motor_start, allow_scan_start)

    def bulk_out(self, data):
        self.sent.append(("BULKOUT", bytes(data)))
        super().bulk_out(data)

    def bulk_in(self, length, timeout_ms=None):
        self.reads += 1
        return super().bulk_in(length, timeout_ms)

    def join(self):
        pass

    def read_reg(self, reg, brequest=0x04):
        return self.control_in((reg & 0x100) | 0x8E, ((reg & 0xFF) << 8) | 0x22, 2)[0]


class Silent:
    """A scanner in a state no sequence starts from, which fails on any write."""

    def __init__(self, model=models.OF135, regs=None):
        self.model, self.regs, self.reads = model, regs or {}, 0

    def read_reg(self, reg, brequest=0x04):
        self.reads += 1
        return self.regs.get(reg, 0x55)

    def read_gpio(self, brequest=0x0C):
        self.reads += 1
        return 0x55

    def join(self):
        raise AssertionError("joined")

    def control_out(self, *a, **k):
        raise AssertionError("a write")

    bulk_out = open_like_vendor = control_out


def direct_scan(model):
    got = []
    scan.Scan(model, got.append, sleep=model.sleep, clock=model.clock, step_select=OPTIONS.step_select,
              levels=OPTIONS.levels, exposure=OPTIONS.exposure, dpi=OPTIONS.dpi).run()
    return model.sent


class Refusals(unittest.TestCase):
    def test_wrong_state_sends_nothing(self):
        for name, call in (("start", lambda d: d.start()), ("load", lambda d: d.load(0)),
                           ("scan", lambda d: d.scan(Path("unused"))), ("quit", lambda d: d.quit())):
            with self.subTest(name):
                silent = Silent()
                with self.assertRaises(driver.Refused) as raised:
                    call(driver.Driver.over(silent))
                self.assertEqual(raised.exception.kind, "state")
                self.assertTrue(str(raised.exception))
                self.assertGreater(silent.reads, 0)

    def test_a_model_that_is_not_written_to(self):
        for name, call in (("start", lambda d: d.start()), ("load", lambda d: d.load(0)),
                           ("scan", lambda d: d.scan(Path("unused"))), ("quit", lambda d: d.quit())):
            with self.subTest(name):
                silent = Silent(models.OF135I)
                with self.assertRaises(driver.Refused) as raised:
                    call(driver.Driver.over(silent))
                self.assertEqual(str(raised.exception), models.NOT_WRITABLE % models.OF135I.name)
                self.assertEqual(raised.exception.kind, "model")
                self.assertEqual(silent.reads, 0)

    def test_the_command_prints_what_it_printed(self):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.run_quit(Silent(regs={0x101: 0xD8}))
        self.assertEqual((code, out.getvalue()), (7, ""))
        self.assertTrue(err.getvalue().startswith("nothing sent: the scanner is not as a whole scan leaves it: "))
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cli.run_load(Waiting.Holder(), 0)
        self.assertEqual(code, 8)
        self.assertIn("push the holder in until it stops (waiting 0 s for the scanner's signal)", out.getvalue())
        self.assertTrue(err.getvalue().endswith("nothing sent: no insert signal came\n"))


class Stage(unittest.TestCase):
    def test_reads_only_and_names_the_state(self):
        silent = Silent()
        self.assertEqual(driver.Driver.over(silent).stage()["stage"], "other")  # a write would have raised
        self.assertGreater(silent.reads, 0)
        loaded = ScanModel()
        loaded.read_gpio = lambda brequest=0x0C: 0x00
        self.assertEqual(driver.Driver.over(loaded).stage()["stage"], "loaded")
        cold = {0x01: 0x00, 0x03: 0x8F, 0x101: 0x48}
        for regs, name in ((cold, "cold"), ({**cold, 0x101: 0x40}, "cold_no_holder")):
            scanner = Silent(regs=regs)
            scanner.read_gpio = lambda brequest=0x0C: 0x00
            self.assertEqual(driver.Driver.over(scanner).stage()["stage"], name)
        after_start = dict(zip(load.AFTER_START_REGS, load.AFTER_START))
        self.assertEqual(driver.Driver.over(Silent(regs=after_start)).stage()["stage"], "started")


class FullScan(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.events, cls.chunks = ScanModel(), [], []
        cls.directory = tempfile.TemporaryDirectory()
        cls.out = Path(cls.directory.name)
        d = driver.Driver.over(cls.model, report=cls.events.append, sleep=cls.model.sleep, clock=cls.model.clock)
        cls.result = d.scan(cls.out, OPTIONS, cls.chunks.append)
        cls.expected = direct_scan(ScanModel())

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_sends_what_the_sequence_sends(self):
        self.assertEqual(self.model.sent, self.expected)

    def test_data_events_add_up(self):
        total = session.pass_lines(300) * session.LINE_BYTES
        data = [e for e in self.events if e["event"] == "data"]
        self.assertEqual(len(data), len(self.chunks))
        self.assertEqual([e["got"] for e in data], [sum(map(len, self.chunks[: i + 1])) for i in range(len(data))])
        self.assertEqual({e["total"] for e in data}, {total})
        self.assertEqual(data[-1]["got"], total)
        self.assertEqual([e["event"] for e in self.events if e["event"] != "data"], ["begin", "done"])
        self.assertEqual({e["step"] for e in self.events}, {"scan"})

    def test_the_files_and_the_result(self):
        total = session.pass_lines(300) * session.LINE_BYTES
        self.assertEqual((self.out / "pass.raw").stat().st_size, total)
        self.assertEqual(self.result["raw"], self.out / "pass.raw")
        self.assertEqual((self.result["lines"], self.result["of_lines"]), (session.pass_lines(300),) * 2)
        self.assertEqual(self.result["after"][0x101], 0xF8)  # feed finished, as after a pass
        self.assertTrue(list(self.out.glob("*.bin")))
        self.assertIn("gains", self.result)


class BadOptions(unittest.TestCase):
    def test_a_bad_combination_refuses_before_a_file_is_made(self):
        model = ScanModel()
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory) / "pass"
            with self.assertRaises(driver.Refused):
                driver.Driver.over(model).scan(out, driver.ScanOptions(scan.HALF, None, 2, 300))
            self.assertFalse(out.exists())  # no empty pass.raw left behind
        self.assertEqual(model.sent, [])


WIDE_LINES = 40


class WideScanModel(ScanModel):
    """The model with the lines of the front-end calibration at sensor speed 1."""

    def __init__(self):
        super().__init__()
        self.image_data = front_end_data()


class ShortWide(widescan.WideScan):
    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.pass_lines = WIDE_LINES


class WideScanThroughTheDriver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model = WideScanModel()
        cls.directory = tempfile.TemporaryDirectory()
        cls.out = Path(cls.directory.name)
        d = driver.Driver.over(cls.model, sleep=cls.model.sleep, clock=cls.model.clock)
        d._wide_class = ShortWide
        cls.options = driver.ScanOptions(scan.QUARTER, scan.FLAT, 1, 3600, False, 1)
        cls.result = d.scan(cls.out, cls.options)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_the_raw_file_and_the_result(self):
        self.assertEqual((self.out / "sensor.raw").stat().st_size, WIDE_LINES * 62208)
        self.assertFalse((self.out / "pass.raw").exists())
        self.assertEqual(self.result["raw"], self.out / "sensor.raw")
        self.assertEqual((self.result["line_bytes"], self.result["lines"]), (62208, WIDE_LINES))
        self.assertEqual(self.result["of_lines"], session.pass_lines(3600))

    def test_sensor_json(self):
        meta = json.loads((self.out / "sensor.json").read_text())
        keys = set(widescan.info(ShortWide(None, None, levels=scan.FLAT))) | {"lines"}
        self.assertEqual(set(meta), keys)
        self.assertEqual((meta["line_pixels"], meta["lines"], meta["dpi"], meta["still_lines"]), (10368, WIDE_LINES, 3600, 64))
        self.assertEqual(len(meta["targets"]), 3)
        for key in ("dark", "dark_white", "white"):
            path = self.out / wide.file_name(meta[key])
            self.assertTrue(path.exists(), path.name)
            self.assertEqual(path.stat().st_size, 64 * 62208)

    def test_develop_runs_on_the_directory(self):
        copy = Path(self.directory.name) / "copy"
        copy.mkdir()
        for p in self.out.iterdir():
            if p.is_file():
                (copy / p.name).write_bytes(p.read_bytes())
        path = wide.develop(copy, lambda s: None)
        self.assertEqual(path.stat().st_size, WIDE_LINES * 10368 * 6)
        self.assertTrue((copy / "pass.json").exists())


class WideRefusals(unittest.TestCase):
    def refused(self, **more):
        model = WideScanModel()
        options = driver.ScanOptions(**{"step_select": scan.QUARTER, "levels": scan.FLAT, "exposure": 1, "dpi": 3600,
                                        "sensor_speed": 1, **more})
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Refused):
            d.scan(Path(directory), options)
        self.assertEqual(model.sent, [])

    def test_levels_none(self):
        self.refused(levels=None)

    def test_dpi(self):
        self.refused(dpi=300, step_select=scan.HALF)

    def test_sensor_speed(self):
        self.refused(sensor_speed=3)


class CancelInThePass(unittest.TestCase):
    def cancel_after_three_chunks(self, model):
        events = []
        d = driver.Driver.over(model, report=events.append, sleep=model.sleep, clock=model.clock)
        seen = {}

        def on_data(chunk):
            seen["chunks"] = seen.get("chunks", 0) + 1
            if seen["chunks"] == 3:
                seen.update(sent=len(model.sent), reads=model.reads, reg02=model.regs[0x02])
                d.cancel()

        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Stopped) as raised, \
                mock.patch.object(behind, "PATIENCE", 30):  # the model reads on at once, on a slow computer before the cancel
            d.scan(Path(directory), OPTIONS, on_data)
        e = raised.exception
        self.assertTrue(e.cancelled)
        self.assertEqual(seen["chunks"], 3)
        self.assertEqual(model.reads, seen["reads"])  # no more image data was asked for
        self.assertEqual(e.lines, 3 * session.READ_CHUNK // session.LINE_BYTES)
        self.assertEqual(e.of_lines, session.pass_lines(300))
        self.assertIsNotNone(e.after)
        self.assertEqual(events[-1]["event"], "stopped")
        return d, e, model.sent[seen["sent"]:], seen

    def test_the_scan_bit_is_cleared_and_the_chip_brings_the_holder_home(self):
        model = ScanModel()
        d, e, sent, seen = self.cancel_after_three_chunks(model)
        self.assertTrue(e.home)
        stop = [("OUT", t.value, t.index, bytes(t.data)) for t in emergency_stop(seen["reg02"])]
        self.assertFalse(any(t in sent for t in stop))  # the motor is left to the chip
        self.assertEqual(model.regs[0x01], 0x22)
        self.assertEqual(model.place, 0)
        self.assertEqual(model.read_reg(0x101), scan.STATUS_BACK_CUT)  # "scan finished" stays clear after a pass ended early

    def test_the_eject_button_of_the_scanner_ends_the_pass_as_a_cancel(self):
        model = ScanModel()
        looks = []

        def read_interrupt(timeout_ms):
            looks.append(timeout_ms)
            return 0x20 if len(looks) == 1 else 0x44 if len(looks) == 3 else None  # another button first: dropped

        model.read_interrupt = read_interrupt
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        d.eject_button = True
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(driver, "BUTTON_LOOK_SECONDS", 0), self.assertRaises(driver.Stopped) as raised:
            d.scan(Path(directory), OPTIONS)
        e = raised.exception
        self.assertTrue(e.cancelled and e.home)
        self.assertEqual(looks, [1, 1, 1])  # reads of one millisecond, and none after the press
        self.assertIn("Eject pressed", e.reason)
        self.assertEqual(model.read_reg(0x101), scan.STATUS_BACK_CUT)

    def test_without_the_flag_the_buttons_are_not_read(self):
        model = ScanModel()
        model.read_interrupt = lambda timeout_ms: self.fail("the interrupt endpoint was read")
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory:
            d.scan(Path(directory), OPTIONS)

    def test_a_holder_that_does_not_come_home_gets_the_motor_stop(self):
        model = ScanModel()
        model.comes_home = False
        d, e, sent, seen = self.cancel_after_three_chunks(model)
        self.assertFalse(e.home)
        self.assertIn("cancelled; holder coming back", e.reason)  # the motor has stopped away from the sensor

    def test_a_fault_is_not_a_cancel(self):
        model = ScanModel()
        model.comes_home = False
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Stopped) as raised:
            d.scan(Path(directory), OPTIONS)
        self.assertFalse(raised.exception.cancelled)
        self.assertIn("holder coming back", raised.exception.reason)


class Waiting(unittest.TestCase):
    class Holder(Silent):
        """No holder is pushed in; each read of the interrupt endpoint takes its 500 ms on a clock of its own."""

        def __init__(self, on_read=None):
            super().__init__(regs=dict(zip(load.AFTER_START_REGS, load.AFTER_START)))
            self.now, self.timeouts, self.on_read = 0.0, [], on_read

        def join(self):
            pass

        def read_interrupt(self, timeout_ms):
            self.timeouts.append(timeout_ms)
            self.now += timeout_ms / 1000
            if self.on_read:
                return self.on_read(self)
            return None

    def driver_for(self, holder, events=None):
        return driver.Driver.over(holder, report=events.append if events is not None else None,
                                  sleep=lambda s: None, clock=lambda: holder.now)

    def test_cancel_sends_nothing(self):
        events = []
        holder = self.Holder()
        d = self.driver_for(holder, events)
        holder.on_read = lambda h: d.cancel() if len(h.timeouts) == 3 else None
        with self.assertRaises(driver.Refused) as raised:
            d.load(1000)
        self.assertEqual(str(raised.exception), "cancelled before anything was sent")
        self.assertEqual(raised.exception.kind, "cancelled")
        self.assertEqual(holder.timeouts, [500] * 3)
        self.assertEqual(events, [{"step": "load", "event": "waiting", "seconds": 1000}])  # a write would have raised

    def test_the_slices_read_what_one_long_wait_reads(self):
        for signal_at in (None, 4):
            with self.subTest(signal_at=signal_at):
                reply = lambda h: load.INSERT_SIGNAL if len(h.timeouts) == signal_at else None
                whole, sliced = self.Holder(reply), self.Holder(reply)
                got_whole = load.wait_for_insert(whole, 3, clock=lambda: whole.now)
                got_sliced = self.driver_for(sliced)._wait_for_holder(3)
                self.assertEqual((got_sliced, sliced.timeouts), (got_whole, whole.timeouts))
        self.assertEqual(len(whole.timeouts), 4)

    def test_another_byte_stops_the_load(self):
        holder = self.Holder(lambda h: 0x20)
        with self.assertRaises(driver.Stopped) as raised:
            self.driver_for(holder).load(3)
        self.assertIsNone(raised.exception.status)
        self.assertFalse(raised.exception.cancelled)


class OneAtATime(unittest.TestCase):
    def test_busy(self):
        entered = threading.Event()

        class Holder(Waiting.Holder):
            def read_interrupt(self, timeout_ms):
                entered.set()
                time.sleep(0.01)
                return None

        d = driver.Driver.over(Holder())
        result = []

        def run():
            try:
                d.load(30)
            except driver.Refused as e:
                result.append(e)

        thread = threading.Thread(target=run)
        thread.start()
        try:
            self.assertTrue(entered.wait(5))
            for call in (d.status, d.start, d.quit, lambda: d.scan(Path("unused")), lambda: d.load(1)):
                with self.assertRaises(driver.Busy):
                    call()
        finally:
            d.cancel()
            thread.join(10)
        self.assertEqual([e.kind for e in result], ["cancelled"])
        with self.assertRaises(driver.Refused):  # free again; this one fails on the state, not on the lock
            d.quit()


class CancelKept(unittest.TestCase):
    def test_a_call_does_not_forget_a_cancel(self):
        d = driver.Driver.over(mock.Mock())
        d.cancel()
        with mock.patch.object(driver, "collect", return_value={}):
            d.status()
        self.assertTrue(d.cancelled)
        d.reset_cancel()
        self.assertFalse(d.cancelled)


class Connecting(unittest.TestCase):
    def test_the_vendor_program_runs(self):
        d = driver.Driver(open_io=lambda: self.fail("opened"), app_running=lambda: True)
        with self.assertRaises(driver.VendorAppRunning):
            d.connect()

    def test_no_scanner(self):
        def nothing():
            raise ScannerNotFound("no scanner on USB")

        with self.assertRaises(ScannerNotFound):
            driver.Driver(open_io=nothing, app_running=lambda: False).connect()

    def test_process_names(self):
        def ps(output):
            return mock.Mock(stdout=output)

        for output, want in (("launchd\nQuickScan Plus\n", True), ("/Applications/QUICKSCAN Plus.app/x\n", True),
                             ("quickscanhelper\n", True), ("launchd\nPython\n", False)):
            with self.subTest(output), mock.patch.object(driver.sys, "platform", "darwin"), \
                    mock.patch.object(driver.subprocess, "run", return_value=ps(output)):
                self.assertIs(driver.vendor_app_running(), want)
        with mock.patch.object(driver.subprocess, "run", side_effect=OSError):
            self.assertTrue(driver.vendor_app_running())  # fails closed: no process list, no leave to go on
        with mock.patch.object(driver.subprocess, "run", side_effect=driver.subprocess.CalledProcessError(1, "ps")):
            self.assertTrue(driver.vendor_app_running())
        with mock.patch.object(driver.subprocess, "run", return_value=ps("")):
            self.assertTrue(driver.vendor_app_running())  # a list without one program is no list
        with mock.patch.object(cli, "scan_app_running", return_value="VueScan"):  # the command line stops for the same programs as Connect
            self.assertEqual(cli._vendor_app_running(), "VueScan")

    def test_process_names_on_windows(self):
        rows = '"System Idle Process","0","Services","0","8 K"\n"%s","4242","Console","1","51,234 K"\n'
        for output, want in ((rows % "QuickScan Plus.exe", "QuickScan Plus"), (rows % "vuescan.exe", "VueScan"), (rows % "python.exe", ""),
                             ("INFO: No tasks are running which match the specified criteria.\n", "a scanning program"), ("", "a scanning program")):
            with self.subTest(output), mock.patch.object(driver.sys, "platform", "win32"), \
                    mock.patch.object(driver.subprocess, "run", return_value=mock.Mock(stdout=output)) as run:
                self.assertEqual(driver.scan_app_running(), want)
                self.assertEqual(run.call_args.args[0][0], "tasklist")
                self.assertEqual(run.call_args.kwargs["creationflags"], 0x08000000)  # no window of its own


if __name__ == "__main__":
    unittest.main()


class FramesModel(ScanModel):
    def __init__(self):
        Model.__init__(self)
        self.regs[0x33] = 0x0E
        self.sent, self.reads = [], 0


FRAME_PASSES = [{"first_line": 3338, "lines": 40, "exposure": 3}, {"first_line": 8714, "lines": 30, "exposure": 2}]


class FrameByFrameThroughTheDriver(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.model, cls.events, cls.chunks = FramesModel(), [], []
        cls.directory = tempfile.TemporaryDirectory()
        cls.out = Path(cls.directory.name)
        d = driver.Driver.over(cls.model, report=cls.events.append, sleep=cls.model.sleep, clock=cls.model.clock)
        cls.result = d.scan_frames(cls.out, FRAME_PASSES, on_data=lambda number, data: cls.chunks.append((number, len(data))))
        cls.direct = FramesModel()
        framescan.scan_frames(cls.direct, lambda number, data: None, FRAME_PASSES, sleep=cls.direct.sleep, clock=cls.direct.clock)

    @classmethod
    def tearDownClass(cls):
        cls.directory.cleanup()

    def test_sends_what_the_sequence_sends(self):
        self.assertEqual(self.model.sent, self.direct.sent)

    def test_a_file_for_each_frame(self):
        sizes = [p["lines"] * session.LINE_BYTES for p in FRAME_PASSES]
        self.assertEqual([(self.out / f"frame-{n}.raw").stat().st_size for n in (1, 2)], sizes)
        self.assertEqual([sum(n for k, n in self.chunks if k == i) for i in (0, 1)], sizes)
        self.assertEqual((self.result["lines"], self.result["of_lines"]), (70, 70))
        self.assertEqual(json.loads((self.out / "passes.json").read_text())["passes"], FRAME_PASSES)
        self.assertEqual([e["event"] for e in self.events if e["event"] != "data"], ["begin", "done"])

    def test_a_cancel_in_a_pass_of_frames_brings_the_holder_home(self):
        # 2026-12-10 21:11: a cancel in a frame's pass ended in a TypeError (FramePasses._return took no `cut`) and
        # the motor stop, with the holder left in the middle of the frame
        model = FramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Stopped) as raised:
            d.scan_frames(Path(directory), FRAME_PASSES, on_data=lambda number, data: d.cancel())
        e = raised.exception
        self.assertTrue(e.cancelled and e.home, e.reason)
        self.assertEqual(model.place, 0)

    def test_a_cancel_in_a_pass_that_stays_brings_the_holder_home_by_a_short_pass(self):
        passes = [{**FRAME_PASSES[0], "stay": True}, {**FRAME_PASSES[1], "first_line": 3378, "here": True}]
        model = FramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Stopped) as raised:
            d.scan_frames(Path(directory), passes, on_data=lambda number, data: d.cancel())
        e = raised.exception
        self.assertTrue(e.cancelled and e.home, e.reason)
        self.assertEqual(model.place, 0)
        stop = [("OUT", t.value, t.index, bytes(t.data)) for t in emergency_stop(0x10)]
        self.assertFalse(any(t in model.sent for t in stop))  # no motor stop: the chip took the holder home

    def test_a_full_disk_ends_the_pass_as_a_cancel_does(self):
        """plan 5.4: a full disk mid-pass was an emergency stop with the holder inside, told as a USB error. Now the
        chip brings the holder home, as after a cancel, and the reason says the disk is full."""
        from unittest import mock

        class Full:
            def __init__(self, path, mode):
                self.f, self.n = open(path, mode), 0

            def write(self, data):
                self.n += 1
                if self.n > 2:
                    raise OSError(28, "No space left on device")
                return self.f.write(data)

            def __getattr__(self, name):
                return getattr(self.f, name)

        model = FramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Stopped) as raised, \
                mock.patch.object(driver, "open", Full, create=True):
            d.scan_frames(Path(directory), FRAME_PASSES)
        e = raised.exception
        self.assertTrue(e.cancelled and e.home, e.reason)
        self.assertIsInstance(e.__cause__, driver.DiskFull)
        self.assertIn("disk is full", e.reason)
        self.assertEqual(model.place, 0)
        stop = [("OUT", t.value, t.index, bytes(t.data)) for t in emergency_stop(0x10)]
        self.assertFalse(any(t in model.sent for t in stop))

    def test_too_little_room_sends_nothing(self):
        from unittest import mock
        model = FramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Refused) as raised, \
                mock.patch.object(driver.shutil, "disk_usage", lambda p: SimpleNamespace(free=10 * 2**20)):
            d.scan_frames(Path(directory), FRAME_PASSES)
        self.assertEqual(raised.exception.kind, "disk")
        self.assertIn("not enough room", str(raised.exception))
        self.assertEqual(model.sent, [])

    def test_a_plan_outside_the_pass_sends_nothing(self):
        model = FramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with self.assertRaises(driver.Refused):
            d.scan_frames(self.out / "no", [{"first_line": 3338, "lines": 99999, "exposure": 3}])
        self.assertEqual(model.sent, [])


class WideFramesModel(FramesModel):
    """The frame model with the lines of the front-end calibration at sensor speed 1."""

    def __init__(self):
        super().__init__()
        self.image_data = front_end_data()
        self.regs.update({0x32: 0x9D, 0x02: 0x1C, 0x01: 0x22})


class CommandLine(unittest.TestCase):
    """The runs of the command line (optiscan/__main__.py) that end badly: where the holder is afterwards."""

    def quiet(self, run, *args, **more):
        said = io.StringIO()
        with contextlib.redirect_stdout(said), contextlib.redirect_stderr(said):
            return run(*args, **more), said.getvalue()

    def frames(self, out, opened=open):
        model = FramesModel()
        make = lambda io_, sink, **more: framescan.FramePasses(io_, sink, FRAME_PASSES, sleep=model.sleep, clock=model.clock, **more)
        with mock.patch.object(driver, "open", opened, create=True):
            return model, *self.quiet(cli.run_scan_frames, model, out, FRAME_PASSES, make=make)

    def test_a_full_disk_brings_the_holder_home(self):
        class Full:
            def __init__(self, path, mode):
                self.f, self.n = open(path, mode), 0

            def write(self, data):
                self.n += 1
                if self.n > 2:
                    raise OSError(28, "No space left on device")
                return self.f.write(data)

            def __getattr__(self, name):
                return getattr(self.f, name)

        with tempfile.TemporaryDirectory() as directory:
            model, code, said = self.frames(Path(directory), Full)
        self.assertEqual(code, 5)
        self.assertIn("the disk is full", said)
        self.assertIn("the holder is home", said)
        self.assertNotIn("switch the scanner off", said)
        self.assertEqual(model.place, 0)
        stop = [("OUT", t.value, t.index, bytes(t.data)) for t in emergency_stop(0x10)]
        self.assertFalse(any(t in model.sent for t in stop))

    def test_too_little_room_sends_nothing(self):
        with tempfile.TemporaryDirectory() as directory, \
                mock.patch.object(driver.shutil, "disk_usage", lambda p: SimpleNamespace(free=10 * 2**20)):
            model, code, said = self.frames(Path(directory) / "new" / "run")
            self.assertEqual(os.listdir(directory), [])
        self.assertEqual((code, model.sent), (7, []))
        self.assertIn("not enough room", said)

    def oneway(self, **patches):
        model, homes = WideFramesModel(), []
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        home = d.strip_home
        d.strip_home = lambda: homes.append(1) or home()
        short = dict(framescan.strip_preview(), lines=40)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short), \
                mock.patch.object(cli.Driver, "over", lambda io_: d), contextlib.ExitStack() as stack:
            for target, new in patches.items():
                stack.enter_context(mock.patch(target.replace("__", "."), new))
            code, said = self.quiet(cli.run_oneway, model, Path(directory) / "run", preview_only=True)
        return code, said, homes, d.strip_open, model

    def test_oneway_brings_the_holder_home_when_the_preview_is_not_put_together(self):
        def full(*args, **more):
            raise OSError(28, "No space left on device")

        code, said, homes, still, _ = self.oneway(optiscan__picture__wide__develop=full)
        self.assertEqual((code, len(homes), still), (6, 1, False))
        self.assertIn("No space left", said)
        self.assertIn("the holder is home", said)

    def test_oneway_asks_for_numpy_before_anything_is_sent(self):
        with mock.patch.dict(sys.modules, {"optiscan.picture.wide": None}), mock.patch.object(picture, "wide", None, create=True):
            del picture.wide
            code, said, homes, still, model = self.oneway()
            self.assertEqual((code, len(homes), still, model.sent), (7, 0, False, []))
            self.assertIn("numpy", said)
            code, said = self.quiet(cli.run_scan, model, Path("unused"), sensor_speed=1, average=True)
            self.assertEqual((code, model.sent), (7, []))
            with mock.patch.object(cli, "run_start", side_effect=AssertionError("started")):
                code, said = self.quiet(cli.run_session, model, Path("unused"), 0, sensor_speed=1, average=True)
            self.assertEqual((code, model.sent), (7, []))


class WideFramesThroughTheDriver(unittest.TestCase):
    def run_it(self, directory, **more):
        model, chunks = WideFramesModel(), []
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        result = d.scan_frames(Path(directory), FRAME_PASSES, on_data=lambda number, data: chunks.append(number), sensor_speed=1, **more)
        return model, result, chunks

    def test_averaged_frames_of_5184_pixels_and_no_sensor_files(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            model, result, chunks = self.run_it(out)
            for n, p in enumerate(FRAME_PASSES, 1):
                self.assertEqual((out / f"frame-{n}.raw").stat().st_size, p["lines"] * 5184 * 6)
                self.assertEqual(json.loads((out / f"frame-{n}.json").read_text())["line_pixels"], 5184)
                self.assertTrue(json.loads((out / f"frame-{n}.json").read_text())["averaged"])
                self.assertFalse((out / f"frame-{n}-sensor.raw").exists())
            meta = json.loads((out / "passes.json").read_text())
            self.assertEqual((meta["sensor_speed"], meta["averaged"]), (1, True))
            self.assertEqual(json.loads((out / "sensor.json").read_text())["line_pixels"], 10368)
            self.assertEqual((result["lines"], result["line_bytes"]), (70, widescan.LINE_BYTES))
            self.assertEqual(chunks, [])  # no on_data at speed 1

    def test_not_averaged_keeps_10368_and_the_sensor_files(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.run_it(out, average=False)
            for n, p in enumerate(FRAME_PASSES, 1):
                self.assertEqual((out / f"frame-{n}.raw").stat().st_size, p["lines"] * 10368 * 6)
                self.assertEqual((out / f"frame-{n}-sensor.raw").stat().st_size, p["lines"] * 10368 * 6)
                self.assertNotIn("averaged", json.loads((out / f"frame-{n}.json").read_text()))
            self.assertFalse(json.loads((out / "passes.json").read_text())["averaged"])

    def test_the_room_asked_for_is_what_is_written(self):
        for average, share in ((True, 1.5), (False, 2)):
            asked = []
            with tempfile.TemporaryDirectory() as directory, mock.patch.object(driver, "room_problem", lambda out, need: asked.append(need)):
                self.run_it(directory, average=average)
            self.assertEqual(asked, [70 * widescan.LINE_BYTES * share])

    def test_a_chain_runs_at_speed_1(self):
        passes = [{**FRAME_PASSES[0], "stay": True}, {**FRAME_PASSES[1], "first_line": 3378, "here": True}]
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory:
            d.scan_frames(Path(directory), passes, sensor_speed=1)
            self.assertTrue((Path(directory) / "frame-2.raw").exists())
        self.assertEqual(model.regs[0x32], 0x9D)

    def test_a_strip_without_idle_moves(self):
        # the preview from the home sensor, the holder left at the far end, the frames from there (framescan.from_far_end)
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        frames_ = [{"first_line": 1800, "lines": 40, "sweep": [2.9, 4.9], "number": 1}]
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            out = Path(directory)
            with self.assertRaises(driver.Refused):
                d.strip_frames(out / "frames", framescan.from_far_end(frames_, 2000))  # no preview yet
            r = d.strip_preview(out / "preview")
            self.assertTrue(d.strip_open)
            self.assertEqual((out / "preview" / "pass.raw").stat().st_size, 40 * 5184 * 6)  # as a prescan gives it
            self.assertEqual(json.loads((out / "preview" / "pass.json").read_text())["dpi"], 300)
            self.assertFalse((out / "preview" / "sensor.raw").exists())
            self.assertEqual((out / "preview" / "white-line.bin").stat().st_size, 5184 * 6)
            with self.assertRaises(driver.Refused):
                d.quit()  # nothing else starts while the holder is away
            passes = framescan.from_far_end(frames_, 2000)
            s = d.strip_frames(out / "frames", passes)
            self.assertFalse(d.strip_open)
            for n, p in enumerate(passes, 1):  # exposures 2.9 and 4.9 have no dark lines of their own
                self.assertEqual((out / "frames" / f"frame-{n}.raw").stat().st_size, p["lines"] * 5184 * 6)
            self.assertTrue(json.loads((out / "frames" / "passes.json").read_text())["from_far_end"])
            self.assertTrue(json.loads((out / "frames" / "frame-1.json").read_text())["reverse"])
        self.assertEqual(model.regs[0x32], 0x9D)
        self.assertEqual(model.moves, [])

    def test_a_second_preview_runs_backward_from_the_far_end(self):
        from unittest import mock

        from optiscan.plustek.chip import session
        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        back = {**framescan.strip_preview_back(), "first_line": 2000, "lines": 20, "at_line": 1760}
        self.assertTrue(back["reverse"] and back["here"] and "stay" not in back)
        whole = framescan.strip_preview_back()
        self.assertEqual(whole["first_line"], session.pass_lines(3600))
        self.assertGreaterEqual(whole["at_line"], framescan.LEAST_FIRST_LINE)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short), \
                mock.patch.object(framescan, "strip_preview_back", lambda: back):
            out, got = Path(directory), []
            first = d.strip_preview(out / "one")
            self.assertTrue(first["away"] and d.strip_open)
            second = d.strip_preview(out / "two", on_data=got.append)
            self.assertFalse(second["away"] or d.strip_open)  # the chip brought the holder home
            self.assertEqual(sum(map(len, got)), 20 * 10368 * 6)
            about = json.loads((out / "two" / "pass.json").read_text())
            self.assertEqual((about["lines"], about["lines_scanned"], about["first_line"]), (3019, 20, round((1760 + framescan.PREVIEW_EARLY) / 12)))
            self.assertEqual((out / "two" / "pass.raw").stat().st_size, 3019 * 5184 * 6)  # a whole preview, as a prescan gives it
            with self.assertRaises(driver.Refused):
                d.strip_home()
        self.assertEqual(model.moves, [])

    def test_the_frames_previewed_backward_from_the_far_end(self):
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        frames_ = [{"window": [1200, 1500, 0, 5184], "sweep": [2.9], "number": 1},
                   {"window": [1550, 1900, 0, 5184], "sweep": [3.4], "number": 2}]
        with mock.patch.object(framescan, "preview_span", lambda w: (w[0] // 12, -(-w[1] // 12))):  # no margins
            passes = framescan.preview_weave(frames_, 2100)
        self.assertTrue(all(p["dpi"] == 300 and p["reverse"] for p in passes))
        self.assertEqual(passes[0]["first_line"], 2100)
        self.assertEqual(passes[1]["first_line"], passes[0]["first_line"] - 12 * passes[0]["lines"])
        self.assertNotIn("stay", passes[-1])
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            out = Path(directory)
            d.strip_preview(out / "preview")
            d.strip_frames(out / "frames", passes)
            self.assertFalse(d.strip_open)
            for n, p in enumerate(passes, 1):
                self.assertEqual((out / "frames" / f"frame-{n}.raw").stat().st_size, p["lines"] * 5184 * 6)
                self.assertEqual(json.loads((out / "frames" / f"frame-{n}.json").read_text())["dpi"], 300)
            self.assertEqual(json.loads((out / "frames" / "passes.json").read_text())["dpi"], 300)
        self.assertEqual(model.moves, [])

    def test_a_strip_stays_open_where_the_frames_left_the_holder(self):
        # framescan.from_where with `stay`: the holder waits where the last pass stopped, the next frames go on from
        # there with the same calibration, a whole preview backward is refused until the holder is home
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            out = Path(directory)
            d.strip_preview(out / "preview")
            self.assertTrue(d.strip_far)
            self.assertEqual(d.strip_position, 480)
            frame = {"first_line": 1500, "lines": 600, "sweep": [2.9], "number": 3}
            passes = framescan.from_where([frame], d.strip_position, stay=True)
            self.assertTrue(passes[0]["crossing"])
            d.strip_frames(out / "one", passes)
            self.assertTrue(d.strip_open and not d.strip_far)
            self.assertEqual(d.strip_position, passes[-1]["at_line"] + passes[-1]["lines"])
            about = json.loads((out / "one" / "passes.json").read_text())
            self.assertEqual(about["dpi"], 3600)  # the frames' dpi, not the crossing's
            self.assertEqual(json.loads((out / "one" / "frame-1.json").read_text())["dpi"], 300)
            with self.assertRaises(driver.Refused):
                d.strip_preview(out / "again")  # not from the far end
            before = {"first_line": 500, "lines": 400, "sweep": [3], "number": 1}
            d.strip_frames(out / "two", framescan.from_where([before], d.strip_position))
            self.assertFalse(d.strip_open)  # the last pass had the chip bring the holder home
            self.assertIsNone(d.strip_position)
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))
        self.assertEqual(model.moves, [])

    def test_the_frames_of_an_open_strip_are_noted_while_the_run_goes_on(self):
        # what a program that is killed leaves (tests/editor/test_frames_kept.py has the kill, of the chain from home)
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        model, seen = WideFramesModel(), []
        short = dict(framescan.strip_preview(), lines=40)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            out = Path(directory)

            def report(e):
                file = out / "one" / "passes.json"
                if e.get("event") == "data" and not seen:
                    end = time.monotonic() + 0.3
                    while time.monotonic() < end and not seen:
                        if file.exists() and json.loads(file.read_text()).get("whole"):
                            seen.append(json.loads(file.read_text()))
                        time.sleep(0.02)

            d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock, report=report)
            d.strip_preview(out / "preview")
            passes = framescan.from_where([{"first_line": 1500, "lines": 600, "sweep": [2.9, 3], "number": 3}], d.strip_position, stay=True)
            d.strip_frames(out / "one", passes)
        self.assertTrue(seen and seen[0]["running"] and seen[0]["whole"])

    def test_a_strip_can_be_given_up_and_the_holder_comes_home(self):
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            d.strip_preview(Path(directory))
            d.strip_home()
        self.assertFalse(d.strip_open)
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))

    def test_a_usb_error_or_a_new_connection_gives_the_strip_up(self):
        # the holder's place is no longer known: the next job reads the state instead of going on from the strip
        from unittest import mock

        from optiscan.plustek.chip import sequence
        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        frame = {"first_line": 1500, "lines": 600, "sweep": [2.9], "number": 3}
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            out = Path(directory)
            d.strip_preview(out / "preview")
            with mock.patch.object(d._strip[0], "more", side_effect=sequence.UsbFailed("gone")), \
                    self.assertRaises(sequence.UsbFailed):
                d.strip_frames(out / "frames", framescan.from_where([frame], d.strip_position, stay=True))
            self.assertFalse(d.strip_open)
            model = WideFramesModel()
            d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
            d.strip_preview(out / "again")
            self.assertTrue(d.strip_open)
            d.close()
            self.assertFalse(d.strip_open)

    def test_frames_from_the_home_sensor_leave_the_strip_open(self):
        # framescan.from_where from the home sensor with `stay`: one calibration, one fast move, the holder waits
        # where the last pass stopped and the next frames go on from there
        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        frame = {"first_line": 1500, "lines": 600, "sweep": [2.9], "number": 2}
        passes = framescan.from_where([frame], None, stay=True)
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            with self.assertRaises(driver.Refused):
                d.scan_frames(out / "no", passes, stay=True)  # a run left open needs both rows of the sensor
            d.scan_frames(out / "one", passes, sensor_speed=1, stay=True)
            self.assertTrue(d.strip_open)
            self.assertEqual(d.strip_position, passes[-1]["first_line"] + passes[-1]["lines"])
            self.assertEqual(len(model.moves), 1)
            with self.assertRaises(driver.Refused):
                d.scan_frames(out / "two", passes, sensor_speed=1)  # nothing starts at the home sensor meanwhile
            before = {"first_line": 500, "lines": 400, "sweep": [3], "number": 1}
            d.strip_frames(out / "three", framescan.from_where([before], d.strip_position))
            self.assertFalse(d.strip_open)
        self.assertEqual((model.place, model.regs[0x32]), (0, 0x9D))
        self.assertEqual(len(model.moves), 1)

    def test_strip_home_reads_the_holder_state_before_any_write(self):
        from unittest import mock

        from optiscan.plustek.chip import sequence
        from optiscan.plustek.sequences import framescan
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        short = dict(framescan.strip_preview(), lines=40)
        with tempfile.TemporaryDirectory() as directory, mock.patch.object(framescan, "strip_preview", lambda: short):
            d.strip_preview(Path(directory))
        sent, read = len(model.sent), model.read_reg
        model.read_reg = lambda reg, brequest=0x04: read(reg, brequest) | (sequence.MOTORENB if reg == 0x101 else 0)
        with self.assertRaises(driver.Refused):
            d.strip_home()
        self.assertEqual(len(model.sent), sent)
        self.assertFalse(d.strip_open)  # the next job reads the state afresh

    def test_speed_1_at_300_dpi_is_refused_before_anything_is_sent(self):
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(driver.Refused):
            d.scan_frames(Path(directory), FRAME_PASSES, dpi=300, sensor_speed=1)
        self.assertEqual(model.sent, [])

    def test_it_builds_the_wide_class(self):
        model = WideFramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        made = []
        d._wide_frames_class = lambda *a, **k: made.append(1) or widescan.WideFramePasses(*a, **k)
        with tempfile.TemporaryDirectory() as directory:
            d.scan_frames(Path(directory), FRAME_PASSES, sensor_speed=1)
        self.assertEqual(made, [1])
