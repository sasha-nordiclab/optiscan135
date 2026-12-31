"""The scanner side of the application (app/scanning/scanner.py) over a simulated
driver and a recording one. No scanner and no USB; passes are written under a
temporary directory."""

import errno
import itertools
import json
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import usb.core

from app.scanning import joins, livepicture, scanner, simulated
from optiscan.film import frames
from optiscan.plustek import driver, models
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import framescan
from tests.helpers.locked import locked

LINES = 400
OPTS = {"dpi": 300, "exposure": 1, "mirror": False}


def write_pass(path: Path) -> np.ndarray:
    data = np.random.default_rng(1).integers(0, 65536, (LINES, frames.WIDTH, 3), dtype="<u2")
    path.write_bytes(data.tobytes())
    return data


def wait(station, timeout=180.0):  # how long a job may take on a busy machine; it ends when the job does
    end = time.time() + timeout
    while station.snapshot()["busy"] and time.time() < end:
        time.sleep(0.01)
    assert not station.snapshot()["busy"], "job did not end"
    return station.snapshot()


class Recording:
    """Records which method is called; every one succeeds."""

    def __init__(self, report=None):
        self.calls, self.io = [], None

    def connect(self):
        self.calls.append("connect")
        return {"usb": {"model": "Fake"}}

    def status(self):
        self.calls.append("status")
        return {"usb": {"model": "Fake"}}

    def start(self): self.calls.append("start"); return {}
    def load(self, s): self.calls.append("load"); return {}
    def quit(self): self.calls.append("quit"); return {}
    def eject(self): self.calls.append("eject"); return {}
    def cancel(self): self.calls.append("cancel")
    def close(self): self.calls.append("close")

    def scan(self, out, options, on_data=None):
        self.calls.append("scan")
        out.mkdir(parents=True)
        (out / "pass.raw").write_bytes(b"")
        return {"lines": 0}


def leave_no_station(case) -> None:
    """Every station made in this test stops waiting when it ends. Its thread outlives the test: a holder left in the strip
    was brought home ten minutes later, which on a slow machine is in the middle of another test of the process, and the
    step of the moves (moves.chosen) is one for the whole process."""
    made = scanner.Station.__init__

    def init(station, *args, **kwargs):
        made(station, *args, **kwargs)
        case.addCleanup(setattr, station, "_waiting", lambda: False)

    patch = mock.patch.object(scanner.Station, "__init__", init)
    patch.start()
    case.addCleanup(patch.stop)


class Base(unittest.TestCase):
    def setUp(self):
        leave_no_station(self)
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.data = write_pass(self.dir / "stored.raw")
        self.scans = self.dir / "scans"

    def tearDown(self):
        self.tmp.cleanup()

    def simulated(self, seconds=0.5, load=0.05):
        return scanner.Station(lambda report: simulated.SimulatedDriver(self.dir / "stored.raw", report, seconds, load), self.scans)


class Order(Base):
    def test_each_job_calls_exactly_one_method(self):
        made, fake = [], Recording()
        station = scanner.Station(lambda report: made.append(1) or fake, self.scans)
        self.assertEqual(station.snapshot()["status"], None)
        self.assertEqual(made, [])  # nothing made before Connect
        made = [fake]
        steps = [("connect", station.connect, ["connect"]), ("start", station.start, ["start", "status"]),
                 ("load", station.load, ["load", "status"]), ("scan", lambda: station.scan(OPTS), ["scan", "status"]),
                 ("eject", station.eject, ["eject", "status"])]
        for name, button, calls in steps:
            made[0].calls.clear()
            self.assertTrue(button())
            wait(station)
            self.assertEqual(made[0].calls, calls, name)

    def test_simulated_order_and_wrong_order(self):
        station = self.simulated()
        station.connect(); self.assertTrue(wait(station)["connected"])
        station.load(); s = wait(station)
        self.assertEqual(s["error"]["kind"], "refused")
        self.assertTrue(s["error"]["text"])
        for button in (station.start, station.load):
            button(); self.assertIsNone(wait(station)["error"])
        station.scan(OPTS); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertTrue(Path(s["last_scan"], "pass.raw").is_file())
        self.assertEqual(s["pass"]["got"], LINES)
        station.start(); self.assertEqual(wait(station)["error"]["kind"], "refused")
        station.eject(); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("loaded by itself", s["message"])  # the vendor's eject: no standby, no switching off and on
        self.assertIs(s["holder"], False)

    def test_connect_runs_start_and_load_in_a_row(self):
        station = self.simulated()
        self.assertTrue(station.prepare()); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertEqual(s["status"]["simulated_state"], "loaded")
        self.assertEqual((s["message"], s["holder"]), ("Ready.", True))
        station.prepare(); s = wait(station)  # again: the holder is in, nothing moves
        self.assertEqual((s["error"], s["status"]["simulated_state"]), (None, "loaded"))
        for _ in range(2):  # a second pass starts from where the first left the scanner
            station.scan(OPTS); s = wait(station)
            self.assertIsNone(s["error"])
        station.eject(); wait(station)
        station.prepare(); s = wait(station)  # the simulation takes the new connection for a power cycle
        self.assertEqual((s["error"], s["status"]["simulated_state"]), (None, "loaded"))

    def test_an_earlier_scan_open_keeps_the_frames_of_the_strip_inside(self):
        from optiscan.film import meter
        from optiscan.plustek.chip import session
        station, now = scanner.Station(lambda report: None, self.scans), time.time()
        before, preview = self.scans / "20261201-100000", self.scans / "20261224-100000"
        for folder, made, dpi in ((before, now - 86400, 3600), (preview, now, meter.PRESCAN_DPI)):
            folder.mkdir(parents=True)
            with open(folder / "pass.raw", "wb") as f:
                f.truncate(session.pass_lines(dpi) * session.LINE_BYTES)
            os.utime(folder / "pass.raw", (made, made))
        station._loaded_at, station._holder = now - 60, True
        self.assertIn("press Preview", station.plan(before)["error"])  # no preview of this strip yet
        raw = preview / "pass.raw"
        key = (str(preview), raw.stat().st_mtime_ns, scanner.holder_choice(self.scans), station._longest(scanner.model_of(preview)))
        station._plan = (key, {"name": preview.name, "frames": [{"number": 1}]})
        self.assertEqual(station.plan(before), {"name": preview.name, "frames": [{"number": 1}], "kept": True})
        station._holder = False
        self.assertIn("error", station.plan(before))

    def test_an_eject_drops_the_preview_and_a_new_strip_forgets_the_scan(self):
        station = self.simulated()
        station.prepare(); wait(station)
        station.scan({**OPTS, "dpi": 300}); s = wait(station)
        self.assertEqual(s["folder"], s["last_scan"])  # where the files of the pass went
        self.assertTrue(s["folder_text"])
        kept = ("key", {"name": "preview", "frames": [{"number": 1}]})
        with station._lock:
            station._plan, station._scanned, loaded_at = kept, {3600: [1, 2]}, station._loaded_at
        station.eject(); wait(station)
        self.assertEqual(station._plan, None)  # the preview and its frames are dropped at once
        self.assertGreater(station._loaded_at, loaded_at)
        self.assertEqual(station.snapshot()["scanned"], {"3600": [1, 2]})  # the scanned strip stays
        station.prepare(); s = wait(station)
        self.assertEqual((s["error"], s["holder"]), (None, True))
        self.assertIsNone(station._plan)  # a load asks for a new preview
        self.assertFalse(hasattr(station, "same_film"))
        station.scan({**OPTS, "dpi": 300}); wait(station)
        with station._lock:
            station._plan = kept
        self.assertGreater(len(station.strip_rows(0)[1]), 0)
        self.assertTrue(station.new_strip())
        s = station.snapshot()
        self.assertEqual((station._plan, s["pass"], s["folder"], len(station.strip_rows(0)[1]), s["scanned"]), (None, None, None, 0, {}))
        self.assertIn("New strip", s["message"])
        station.scan({**OPTS, "dpi": 300})
        self.assertFalse(station.new_strip())  # not while a job runs
        wait(station)

    def test_a_scan_says_its_film_and_belongs_to_the_scanner_until_the_holder_is_out(self):
        station = self.simulated()
        prefs = Path(station.scans) / scanner.PREFS_FILE
        station.prepare(); wait(station)
        prefs.parent.mkdir(exist_ok=True)
        prefs.write_text(json.dumps({"film": "bw"}))
        self.assertFalse(station.in_scanner("20200101-000000"))
        station.scan({**OPTS, "dpi": 300}); out = Path(wait(station)["last_scan"])
        self.assertEqual(json.loads((out / "scan.json").read_text())["film"], "bw")
        self.assertTrue(station.in_scanner(out.name))
        self.assertFalse(station.in_scanner("20200101-000000"))
        station.eject(); wait(station)
        self.assertFalse(station.in_scanner(out.name))  # another film may come next

    def test_a_holder_loaded_without_an_eject_is_another_film(self):
        """The scanner switched off and on with the strip changed: Film chosen for it recoloured the open scan (issue 42)."""
        station = self.simulated()
        station.prepare(); wait(station)
        station.scan({**OPTS, "dpi": 300}); out = Path(wait(station)["last_scan"])
        self.assertTrue(station.in_scanner(out.name))
        station._loaded()
        self.assertFalse(station.in_scanner(out.name))

    def test_a_scanner_switched_off_and_on_has_no_holder_loaded(self):
        """The holder at the slot was not pushed in after the new Connect: closing the program moved it out twelve times."""
        station = self.simulated()
        station.prepare(); wait(station)
        self.assertIs(station.snapshot()["holder"], True)
        driver = station._driver
        station._broken(usb.core.USBError("no such device", errno=errno.ENODEV))  # switched off while nothing ran
        driver.state = "cold"
        with mock.patch.object(driver, "load", side_effect=scanner.Refused("no holder was pushed in", "no_signal")), \
                mock.patch.object(driver, "out_move", wraps=driver.out_move) as out:
            station.prepare(); s = wait(station)
            self.assertEqual((s["message"], s["holder"]), ("No holder pushed in. Press Connect again.", None))
            station.release()
            out.assert_not_called()

    def test_after_the_eject_the_holder_pushed_in_is_loaded_without_a_start(self):
        station = self.simulated(load=0.3)
        station.prepare(); wait(station)
        station.scan(OPTS); wait(station)
        loads = station.snapshot()["loads"]
        station.eject(); s = wait(station)
        self.assertEqual((s["error"], s["holder"], s["status"]["simulated_state"]), (None, False, "out"))
        for _ in range(100):  # the simulation pushes the holder in 0.3 s later: byte 08, the load follows by itself
            if station.snapshot()["holder"] is True:
                break
            time.sleep(0.05)
        s = wait(station)
        self.assertEqual((s["error"], s["holder"], s["loads"], s["status"]["simulated_state"]), (None, True, loads + 1, "loaded"))
        self.assertTrue(any("Holder pushed in" in line for line in s["log"]))
        station.scan(OPTS); self.assertIsNone(wait(station)["error"])  # and the next pass runs from there

    def test_eject_right_after_connect(self):
        station = self.simulated(load=0.3)
        station.prepare(); wait(station)
        station.eject(); s = wait(station)  # no pass made: as the vendor's eject button
        self.assertEqual((s["error"], s["holder"], s["status"]["simulated_state"]), (None, False, "out"))
        for _ in range(100):
            if station.snapshot()["holder"] is True:
                break
            time.sleep(0.05)
        self.assertEqual(wait(station)["status"]["simulated_state"], "loaded")

    def test_connect_after_the_eject_waits_for_the_holder_and_loads_it(self):
        station = self.simulated(load=0.3)
        station.prepare(); wait(station)
        station.scan(OPTS); wait(station)
        driver = station._driver
        station._ejected = False  # the listening left out: Connect alone
        station.eject(); wait(station)
        station._ejected = False
        self.assertEqual(driver.stage()["stage"], "ejected")
        station.prepare(); s = wait(station)
        self.assertEqual((s["error"], s["holder"], s["status"]["simulated_state"]), (None, True, "loaded"))

    def test_connect_opens_the_scanner_anew_after_a_usb_error(self):
        class Gone(Recording):
            fail = True

            def connect(self):
                self.calls.append("connect")
                if self.fail:
                    raise OSError(19, "No such device (it may have been disconnected)")
                return {"usb": {"model": "Fake"}}

            def close(self):
                self.calls.append("close")
                raise OSError(19, "No such device")  # the handle of a scanner that was switched off

        fake = Gone()
        station = scanner.Station(lambda report: fake, self.scans)
        station.connect(); s = wait(station)
        self.assertEqual((s["connected"], s["error"]["kind"]), (False, "usb"))
        fake.fail = False
        fake.io = object()
        station.connect(); s = wait(station)
        self.assertEqual(fake.calls, ["connect", "close", "connect"])
        self.assertIsNone(fake.io)
        self.assertEqual((s["connected"], s["error"]), (True, None))

    @locked
    def test_a_model_that_is_only_read_says_so_and_stays_connected_with_its_name(self):
        """An OpticFilm 135i answers `status` and nothing is written to it (optiscan/plustek/models.py): the page keeps the
        connection and the name of the scanner (its label hangs on "model" of the snapshot alone), and says why."""
        class ReadOnly(simulated.SimulatedDriver):
            MODEL = models.OF135I.name

            def start(self):
                raise driver.Refused(models.NOT_WRITABLE % models.OF135I.name, "model")

            load_or_start = prepare = start

        station = scanner.Station(lambda report: ReadOnly(self.dir / "stored.raw", report, 0.5, 0.05), self.scans)
        self.assertIsNone(station.snapshot()["model"])  # no scanner answered yet: no label
        station.connect(); s = wait(station)
        self.assertEqual((s["connected"], s["model"], s["error"]), (True, "OpticFilm 135i", None))
        station.start(); s = wait(station)
        self.assertEqual(s["error"], {"kind": "refused", "text": "Reading only: scanning with this model is not supported yet."})
        self.assertEqual((s["connected"], s["model"]), (True, "OpticFilm 135i"))

    def test_buttons_on_the_scanner_are_heard_only_with_a_holder_loaded(self):
        station = self.simulated()
        station.connect(); wait(station)
        driver = station._driver
        driver.presses = [0x44]
        time.sleep(0.6)
        self.assertEqual((driver.presses, station.snapshot()["button"]["serial"]), ([0x44], 0))  # no holder in: not read
        driver.presses = []
        station.prepare(); wait(station)
        driver.presses = [0x44, 0x08]   # waiting from before the listening began: dropped
        time.sleep(0.8)
        self.assertEqual((driver.presses, station.snapshot()["button"]["serial"]), ([], 0))
        for byte, name in ((0x40, "negative"), (0x20, "positive"), (0x04, "custom"), (0x44, "eject"), (0x10, None)):
            before = station.snapshot()["button"]["serial"]
            driver.presses = [byte]
            time.sleep(0.6)
            b = station.snapshot()["button"]
            self.assertEqual((b["serial"], b["byte"], b["name"]), (before + 1, byte, name))
        station.scan(OPTS); wait(station)
        driver.presses = [0x44]   # pressed during the pass: dropped
        time.sleep(0.8)
        self.assertEqual((driver.presses, station.snapshot()["button"]["serial"]), ([], b["serial"]))
        driver.load_seconds = 30  # the holder stays out while the buttons are pressed
        station.eject(); self.assertIsNone(wait(station)["error"])
        serial = station.snapshot()["button"]["serial"]
        driver.presses = [0x40]
        time.sleep(0.6)
        # the holder is out: the station listens for the holder pushed in, a press is read and dropped
        self.assertEqual((driver.presses, station.snapshot()["button"]["serial"], station.snapshot()["holder"]), ([], serial, False))
        driver.presses = [0x08]
        for _ in range(100):
            if station.snapshot()["holder"] is True:
                break
            time.sleep(0.05)
        s = wait(station)
        self.assertEqual((s["holder"], s["error"], s["status"]["simulated_state"]), (True, None, "loaded"))

    def test_connect_calls_the_driver_in_order(self):
        class Staged(Recording):
            stages = ["cold"]

            def stage(self):
                self.calls.append("stage")
                return {"stage": self.stages[0], "why": {}}

        for stage, calls in (("cold", ["connect", "stage", "start", "status", "load", "status"]),
                             ("started", ["connect", "stage", "load", "status"]),
                             ("cold_no_holder", ["connect", "stage"]), ("loaded", ["connect", "stage"]),
                             ("after_pass", ["connect", "stage"]), ("other", ["connect", "stage"])):
            fake = Staged()
            fake.stages = [stage]
            station = scanner.Station(lambda report: fake, self.scans)
            station.prepare(); s = wait(station)
            self.assertEqual(fake.calls, calls, stage)
            self.assertEqual(s["error"] is not None, stage in ("cold_no_holder", "other"), stage)

    def test_snapshot_touches_no_driver(self):
        made = []
        station = scanner.Station(lambda report: made.append(1), self.scans)
        station.snapshot(); station.strip_rows(0)
        self.assertEqual((made, station.snapshot()["connected"]), ([], False))

    def test_real_driver_opens_no_usb_when_made(self):
        def no_usb():
            raise AssertionError("USB opened")
        station = scanner.Station(lambda report: driver.Driver(report=report, open_io=no_usb), self.scans)
        self.assertIsInstance(station._driver_for_job(), driver.Driver)
        station.snapshot()


class Scanning(Base):
    def test_live_rows_are_the_subsampling_of_the_file(self):
        station = self.simulated()
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        station.scan(OPTS); s = wait(station)
        k = livepicture.strip_step(300)
        first, rows = station.strip_rows(0)
        expected = self.data[::k, ::livepicture.STRIP_PIXELS]
        self.assertEqual((first, rows.shape), (0, expected.shape))
        self.assertTrue((rows == expected).all())
        self.assertEqual(s["pass"]["rows"], len(expected))
        first, tail = station.strip_rows(5)
        self.assertTrue(first == 5 and (tail == expected[5:]).all())
        self.assertEqual(Path(s["last_scan"], "pass.raw").read_bytes(), self.data.tobytes())
        self.assertEqual(__import__("json").loads(Path(s["last_scan"], "scan.json").read_text())["dpi"], 300)

    def test_wide_pass_gives_strip_rows_of_the_same_width_and_is_developed(self):
        """A normal pass (sensor speed 1): lines of 62208 bytes, progress in lines, the rows brought together and averaged
        before the scan is offered, sensor.raw removed."""
        self.wide_pass(ultra=False)

    def test_ultra_pass_keeps_both_rows_and_the_sensor_file(self):
        self.wide_pass(ultra=True)

    def wide_pass(self, ultra):
        import optiscan.picture.wide as wide
        n, seen, order = 40, {}, []
        data = np.random.default_rng(2).integers(0, 65536, (n, 2 * frames.WIDTH, 3), dtype="<u2")

        class Wide(Recording):
            def __init__(self, report):
                super().__init__()
                self.report = report

            def scan(self, out, options, on_data=None):
                seen["options"] = options
                out.mkdir(parents=True)
                (out / "sensor.raw").write_bytes(data.tobytes())
                self.report({"step": "scan", "event": "begin", "total": n * 2 * session.LINE_BYTES})
                for i in range(0, n, 10):  # chunks that cut lines in two
                    chunk = data[i : i + 10].tobytes()
                    on_data(chunk[:1000]); on_data(chunk[1000:])
                    self.report({"step": "scan", "event": "data", "got": (i + 10) * 2 * session.LINE_BYTES, "total": n * 2 * session.LINE_BYTES})
                order.append("scanned")
                return {"lines": n}

        def develop(directory, report=print, average=False):
            order.append("developed")
            seen["average"] = average
            (directory / "pass.raw").write_bytes(b"x")
            return directory / "pass.raw"

        saved, wide.develop = wide.develop, develop
        try:
            station = scanner.Station(Wide, self.scans)
            for button in (station.connect, station.start, station.load):
                button(); wait(station)
            station.scan({"dpi": 3600, "exposure": 2, "mirror": False, **({"ultra": True} if ultra else {})}); s = wait(station)
        finally:
            wide.develop = saved
        self.assertEqual((seen["options"].sensor_speed, order, seen["average"]), (1, ["scanned", "developed"], not ultra))
        self.assertEqual(Path(s["last_scan"], "sensor.raw").exists(), ultra)
        self.assertEqual(s["pass"]["line_pixels"], 2 * frames.WIDTH if ultra else frames.WIDTH)
        self.assertIsNone(s["error"])
        self.assertEqual((s["pass"]["got"], s["pass"]["total"]), (n, n))
        k = livepicture.strip_step(3600)
        first, rows = station.strip_rows(0)
        self.assertEqual(rows.shape, (len(range(0, n, k)), livepicture.STRIP_WIDTH, 3))
        pair = (data[0, :: 2 * livepicture.STRIP_PIXELS].astype(int) + data[0, 1 :: 2 * livepicture.STRIP_PIXELS]) // 2
        self.assertTrue((rows[0] == pair).all())
        about = __import__("json").loads(Path(s["last_scan"], "scan.json").read_text())
        self.assertEqual((about["sensor_speed"], about["averaged"]), (1, not ultra))

    def test_wide_pass_options(self):
        station = scanner.Station(lambda report: Recording(), self.scans)
        station.connect(); wait(station)
        for bad in ({"dpi": 300, "exposure": 1, "ultra": True}, {"dpi": 1800, "exposure": 1, "ultra": True}, {"dpi": 3600, "exposure": 2, "ultra": 1}):
            station.scan(bad)
            self.assertEqual(station.snapshot()["error"]["kind"], "refused", bad)
        self.assertEqual(scanner.Station._check({"dpi": 7200, "exposure": 2, "ultra": True}), (7200, 2, False, 1, True, False))
        self.assertEqual(scanner.Station._check({"dpi": 3600, "exposure": 2})[3:], (1, False, False))  # normal: both rows, averaged
        self.assertEqual(scanner.Station._check({"dpi": 3600, "exposure": 2, "half": True})[3:], (1, False, True))
        self.assertEqual(scanner.Station._check({"dpi": 1800, "exposure": 1})[3:], (2, False, False))  # below 3600: one row
        self.assertEqual(scanner.Station._check({"dpi": 300, "exposure": 1})[3:], (2, False, False))  # the preview
        for bad in ({"dpi": 7200, "exposure": 2, "half": True}, {"dpi": 1800, "exposure": 1, "half": True},
                    {"dpi": 3600, "exposure": 2, "half": True, "ultra": True}, {"dpi": 3600, "exposure": 2, "half": 1}):
            with self.assertRaises(ValueError, msg=bad):
                scanner.Station._check(bad)

    def test_simulation_makes_the_normal_and_the_ultra_pass(self):
        import json
        station = self.simulated()
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        station.scan({"dpi": 3600, "exposure": 2, "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        out = Path(s["last_scan"])
        self.assertEqual(Path(out, "pass.raw").read_bytes(), self.data.tobytes())
        self.assertFalse((out / "sensor.raw").exists())
        self.assertEqual(json.loads((out / "pass.json").read_text())["line_pixels"], frames.WIDTH)
        self.assertEqual((s["pass"]["got"], s["pass"]["total"]), (LINES, LINES))
        time.sleep(1.1)  # another folder
        station.scan({"dpi": 3600, "exposure": 2, "mirror": False, "ultra": True}); s = wait(station)
        self.assertIsNone(s["error"])
        out = Path(s["last_scan"])
        wide = np.fromfile(out / "pass.raw", dtype="<u2").reshape(LINES, 2 * frames.WIDTH, 3)
        self.assertTrue((wide[:, 0::2] == self.data).all() and (wide[:, 1::2] == self.data).all())
        self.assertEqual(json.loads((out / "pass.json").read_text())["line_pixels"], 2 * frames.WIDTH)
        self.assertEqual(json.loads((out / "scan.json").read_text())["averaged"], False)
        station.scan(OPTS); self.assertIsNone(wait(station)["error"])  # the holder is still loaded

    def test_simulation_makes_the_half_resolution_pass(self):
        import json
        station = self.simulated()
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        station.scan({"dpi": 3600, "exposure": 2, "mirror": False, "half": True}); s = wait(station)
        self.assertIsNone(s["error"])
        out = Path(s["last_scan"])
        half = np.fromfile(out / "pass.raw", dtype="<u2").reshape(-1, frames.WIDTH, 3)
        self.assertEqual(len(half), session.pass_lines(1800))
        pairs = self.data[: LINES // 2 * 2].astype(np.float64).reshape(LINES // 2, 2, frames.WIDTH, 3).mean(1)
        self.assertTrue((np.abs(half[: LINES // 2] - pairs) <= 0.5).all())
        self.assertEqual(json.loads((out / "scan.json").read_text())["dpi"], 1800)
        self.assertEqual(frames.dpi_of(np.memmap(out / "pass.raw", dtype="<u2", mode="r")), 1800)

    def test_stop_keeps_the_holder_in(self):
        """Stop (of the Preview or Scan button): the pass ends, the holder is home and inside, the next pass runs."""
        station = self.simulated(seconds=30)
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        station.scan(OPTS)
        end = time.time() + 5
        while station.snapshot()["pass"] is None or not station.snapshot()["pass"]["got"]:
            self.assertLess(time.time(), end); time.sleep(0.01)
        station.cancel()
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("Stopped. The holder is inside", s["message"])
        self.assertEqual(station._driver.state, "scanned")
        self.assertFalse(station._ejected)
        self.assertTrue(s["holder"])
        station._driver.seconds = 0.05
        self.assertTrue(station.scan(OPTS))
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIsNotNone(s["last_scan"])

    def test_cancel_during_scan(self):
        station = self.simulated(seconds=30)
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        station.scan(OPTS)
        end = time.time() + 5
        while station.snapshot()["pass"] is None or not station.snapshot()["pass"]["got"]:
            self.assertLess(time.time(), end); time.sleep(0.01)
        station.cancel(eject=True)  # the Eject button during a pass
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("Cancelled. Holder out", s["message"])
        self.assertEqual(station._driver.state, "out")  # the eject, not the quit's standby: the next holder is loaded by itself
        self.assertTrue(station._ejected)
        self.assertIsNone(s["last_scan"])

    def test_no_status_read_after_stopped(self):
        station = self.simulated(seconds=30)
        reads = []
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        sim = station._driver
        orig = sim.status
        sim.status = lambda *a: reads.append(1) or orig(*a)
        station.scan(OPTS)
        while not station.snapshot()["pass"] or not station.snapshot()["pass"]["got"]:
            time.sleep(0.01)
        station.cancel(); wait(station)
        self.assertEqual(reads, [])

    def test_second_job_while_one_runs_is_busy(self):
        station = self.simulated(seconds=30)
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        self.assertTrue(station.scan(OPTS))
        self.assertFalse(station.eject())
        self.assertFalse(station.scan(OPTS))
        self.assertEqual(station.snapshot()["busy"], "scan")
        while not (station.snapshot()["pass"] or {}).get("got"):
            time.sleep(0.01)
        station.cancel(); wait(station)

    def test_options_are_validated(self):
        recorder = []
        station = scanner.Station(lambda report: recorder.append(Recording()) or recorder[0], self.scans)
        station.connect(); wait(station)
        recorder[0].calls.clear()
        for bad in ({"dpi": 300, "exposure": 2}, {"dpi": 600, "exposure": 1}, {"dpi": 3600, "exposure": 4},
                    {"dpi": 3600, "exposure": 2, "mirror": "yes"}, {}):
            station.scan(bad)
            s = station.snapshot()
            self.assertEqual(s["error"]["kind"], "refused", bad)
            self.assertIsNone(s["busy"])
        self.assertEqual(recorder[0].calls, [])
        self.assertFalse(self.scans.exists())

    def test_cancel_while_loading_sends_nothing(self):
        station = self.simulated(load=5)
        for button in (station.connect, station.start):
            button(); wait(station)
        station.load()
        time.sleep(0.1)
        station.cancel()
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("Cancelled", s["message"])


class CancelKept(Base):
    def test_cancel_before_the_first_driver_call_stops_the_job(self):
        gate = threading.Event()

        class Late(Recording):
            cancelled = False
            slow = False

            def connect(self):
                if self.slow:
                    gate.wait(5)  # the Cancel comes while the job is still before its first real call
                return super().connect()

            def stage(self): self.calls.append("stage"); return {"stage": "started"}
            def cancel(self): self.cancelled = True
            def reset_cancel(self): self.cancelled = False

        made = []
        station = scanner.Station(lambda report: made.append(Late()) or made[0], self.scans)
        station.connect(); wait(station)
        made[0].slow = True
        made[0].calls.clear()
        self.assertTrue(station.prepare())
        time.sleep(0.1)
        station.cancel()
        gate.set()
        s = wait(station)
        self.assertEqual(made[0].calls[:1], ["connect"])
        self.assertNotIn("stage", made[0].calls)  # prepare stopped before its next step
        self.assertNotIn("start", made[0].calls)
        self.assertNotIn("load", made[0].calls)
        self.assertEqual(s["message"], "Cancelled.")

    def test_a_cancel_of_an_earlier_job_does_not_stop_the_next(self):
        station = self.simulated(seconds=30)
        station.connect(); wait(station)
        station._driver.cancel()
        station.start(); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertEqual(station._driver.state, "started")

    def test_a_cancelled_pass_that_ends_at_home_still_ejects(self):
        class Strict(simulated.SimulatedDriver):
            def eject(self):
                if self._cancel.is_set():
                    raise driver.Refused("cancelled")
                return super().eject()

        station = scanner.Station(lambda report: Strict(self.dir / "stored.raw", report, 30, 0.05), self.scans)
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        station.scan(OPTS)
        while not (station.snapshot()["pass"] or {}).get("got"):
            time.sleep(0.01)
        station.cancel(eject=True)
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("Holder out", s["message"])
        self.assertEqual(station._driver.state, "out")


if __name__ == "__main__":
    unittest.main()


class Frames(Base):
    """A station with three frames of a preview. No tests of its own: other files build on it (a class with tests that
    is inherited runs them again)."""

    FRAMES = [{"number": 1, "first_line": 100, "lines": 50, "window": [110, 140, 900, 4400], "advised": 3, "seconds": 1, "sweep": [3, 6], "pixels": [900, 4400]},
              {"number": 2, "first_line": 200, "lines": 60, "window": [210, 250, 900, 4400], "advised": 2, "seconds": 1, "sweep": [2], "pixels": [900, 4400]},
              {"number": 3, "first_line": 300, "lines": 40, "window": [310, 330, 900, 4400], "advised": 3, "seconds": 1, "sweep": [3, 6, 12], "pixels": [900, 4400]}]

    def setUp(self):
        """The holder of these tests is 400 lines long: passes may begin at line 0, a pass from the far end is not
        sent early, and a stretch of 24 lines is crossed at 300 dpi."""
        super().setUp()
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        patcher = mock.patch.multiple(framescan, LEAST_FIRST_LINE=0, FAR_END_EARLY=0, CROSS_LEAST=24)
        patcher.start()
        self.addCleanup(patcher.stop)

    def station(self):
        station = self.simulated()
        station.plan = lambda folder: {"name": "preview", "frames": self.FRAMES}
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        return station

    def previewed(self):
        """A station whose preview left the holder at the far end (line 380 of the stored pass)."""
        station = self.station()
        station._driver.far_position = 380
        station.scan(OPTS); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("far end", s["message"])
        self.assertEqual(station._driver.strip_position, 380)
        self.assertTrue(station._driver.strip_open)
        return station

    def spied(self, station) -> list:
        """The passes of every strip_frames call of the station's driver, as they are made."""
        calls, frames_ = [], station._driver.strip_frames
        station._driver.strip_frames = lambda out, passes, **more: calls.append(passes) or frames_(out, passes, **more)
        return calls


class FrameByFrame(Frames):
    def test_the_frames_land_at_their_lines_of_one_pass(self):
        station = self.station()
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": True}))
        s = wait(station)
        self.assertIsNone(s["error"])
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        self.assertEqual((out / "pass.raw").stat().st_size, session.pass_lines(3600) * size)
        with open(out / "pass.raw", "rb") as f:
            for first, lines in ((100, 50), (300, 40)):
                f.seek(first * size)
                self.assertEqual(f.read(lines * size), self.data[first : first + lines].tobytes())
            f.seek(200 * size)
            self.assertEqual(f.read(60 * size), bytes(60 * size))  # the frame left out
        json = __import__("json")
        self.assertEqual(json.loads((out / "cut.json").read_text())["windows"], [self.FRAMES[0]["window"], self.FRAMES[2]["window"]])
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual(about["film"], "colour")
        self.assertEqual((about["dpi"], about["mirror"], about["frames"]), (3600, True, [{"number": 1, "exposure": 3, "passes": [3], "window": [110, 140, 900, 4400]},
                                                                                {"number": 3, "exposure": 2, "passes": [2], "window": [310, 330, 900, 4400]}]))
        self.assertFalse(list(out.glob("frame-*.raw")))
        k = livepicture.strip_step(3600)
        first, rows = station.strip_rows(0)
        self.assertTrue((rows[: -(-100 // k)] == 0).all())
        self.assertTrue((rows[-(-100 // k)] == self.data[-(-100 // k) * k, :: livepicture.STRIP_PIXELS]).all())

    def test_after_a_preview_the_frames_are_scanned_from_the_far_end(self):
        json = __import__("json")
        station = self.previewed()
        calls = self.spied(station)
        self.assertTrue(station.scan_frames({"name": "preview", "frames": [{"exposure": 3, "colours": True}, {"exposure": 0}, {"exposure": 2}], "mirror": False}))
        s = wait(station)
        self.assertIsNone(s["error"])
        passes = calls[0]
        self.assertTrue(passes[0]["reverse"] and passes[0]["here"])  # backward from where the preview stopped
        self.assertEqual(passes[0]["first_line"], 380)
        self.assertTrue(passes[0]["crossing"])  # the way from the far end to the last frame, quickly
        self.assertEqual([p["frame"] for p in passes if p["pass_of_frame"] == 0], [2, 1])  # the last frame first
        self.assertTrue(all(p.get("here") for p in passes))  # not one move from the home sensor
        self.assertEqual([p["frame"] for p in passes if p.get("crossing")], [2, 1])  # frame 2 of the film left out: crossed
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        with open(out / "pass.raw", "rb") as f:  # every frame the right way round at its lines, the backward ones too
            for first, lines in ((100, 50), (300, 40)):
                f.seek(first * size)
                self.assertEqual(f.read(lines * size), self.data[first : first + lines].tobytes())
            f.seek(200 * size)
            self.assertEqual(f.read(60 * size), bytes(60 * size))  # the frame left out: what the crossing gave is dropped
        self.assertFalse(list(out.glob("frame-*.raw")))
        told = json.loads((out / "scan.json").read_text())["frames"]
        self.assertEqual([f["number"] for f in told], [1, 3])
        # the frame of two passes: each colour measured in its own pass, for Scan quality; the frame of one has none
        self.assertEqual(len(told[0]["fill"]["channels"]), 3)
        self.assertTrue(set(told[0]["fill"]["each"]) <= {3, 6})
        self.assertNotIn("fill", told[1])
        # the holder waits where the last pass stopped (the end of frame 1's pass forward), for the next scan
        self.assertTrue(station._driver.strip_open)
        self.assertEqual(station._driver.state, "away")
        self.assertEqual(station._driver.strip_position, passes[-1]["at_line"] + passes[-1]["lines"])
        self.assertIsNotNone(station._strip_since)
        self.assertIn("waits", s["message"])

    def test_one_frame_after_another_goes_on_from_where_the_holder_stands(self):
        # the author, 2026-12-12: the Scan button of one frame scanned the strip from the far end on, and the holder
        # came home after it, so the next frame began at the home sensor again
        station = self.previewed()
        calls = self.spied(station)
        one = lambda n: [{"exposure": 3 if k == n else 0} for k in (1, 2, 3)]
        station.scan_frames({"name": "preview", "frames": one(1), "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        first = calls[-1]
        self.assertEqual([(bool(p.get("crossing")), bool(p.get("reverse"))) for p in first], [(True, True), (False, True)])
        frame = first[-1]
        self.assertLess(frame["first_line"], 160)  # frame 1's own lines (100 to 150), no more
        self.assertTrue(station._driver.strip_open)
        here = station._driver.strip_position
        self.assertEqual(here, frame["at_line"])
        station.scan_frames({"name": "preview", "frames": one(3), "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertFalse(any("Holder home" in line for line in s["log"]), s["log"])  # no way home in between
        second = calls[-1]
        self.assertEqual(second[0]["first_line"], here)  # from where the holder stood, forward to frame 3
        self.assertEqual([(bool(p.get("crossing")), bool(p.get("reverse"))) for p in second], [(True, False), (False, False)])
        self.assertTrue(all(p.get("here") for p in second))
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        with open(out / "pass.raw", "rb") as f:  # frame 3 new, frame 1 kept from the scan before
            for first_line, lines in ((100, 50), (300, 40)):
                f.seek(first_line * size)
                self.assertEqual(f.read(lines * size), self.data[first_line : first_line + lines].tobytes())
        self.assertTrue(station._driver.strip_open)
        # Eject: the holder home first, then out
        station.eject(); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertTrue(any("Holder home" in line for line in s["log"]), s["log"])
        self.assertFalse(station._driver.strip_open)
        self.assertEqual(station._driver.state, "out")

    def test_a_whole_preview_after_a_scan_of_frames_starts_at_the_home_sensor(self):
        station = self.previewed()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertTrue(station._driver.strip_open and not station._driver.strip_far)
        station.scan(OPTS); s = wait(station)  # the holder stands among the frames: no backward preview from there
        self.assertIsNone(s["error"])
        self.assertTrue(any("Holder home" in line for line in s["log"]), s["log"])
        self.assertIn("far end", s["message"])
        self.assertTrue(station._driver.strip_far)

    def test_a_holder_left_after_a_scan_goes_home_in_time_and_on_closing(self):
        station = self.previewed()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); wait(station)
        self.assertTrue(station._driver.strip_open)
        station.settle(5)
        self.assertFalse(station._driver.strip_open)
        self.assertEqual(station._driver.state, "scanned")
        station.scan(OPTS); wait(station)
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); wait(station)
        self.assertTrue(station._driver.strip_open)
        station._strip_since = time.monotonic() - scanner.STRIP_WAIT_SECONDS - 1
        end = time.time() + 5
        while station._driver.strip_open and time.time() < end:
            time.sleep(0.05)
        wait(station)
        self.assertFalse(station._driver.strip_open)

    def test_eject_after_the_last_pass_still_brings_the_holder_out(self):
        # Eject pressed during the join, when no pass reads: nothing stops, and once the job is done the holder comes out
        station = self.previewed()
        frames_ = station._driver.strip_frames

        def then_eject(out, passes, **more):
            r = frames_(out, passes, **more)
            station.cancel(eject=True)
            return r

        station._driver.strip_frames = then_eject
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertFalse(station._driver.strip_open)
        self.assertEqual(station._driver.state, "out")
        self.assertTrue(any("Holder home" in line for line in s["log"]), s["log"])

    def test_closing_during_a_job_waits_for_it_and_brings_the_holder_home(self):
        station = self.previewed()
        frames_ = station._driver.strip_frames
        station._driver.strip_frames = lambda out, passes, **more: time.sleep(0.3) or frames_(out, passes, **more)
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}))
        station.settle(5)
        self.assertIsNone(station.snapshot()["busy"])
        self.assertFalse(station._driver.strip_open)

    def test_closing_brings_the_holder_out_all_the_way(self):
        # the program closes: the holder goes home, then out (the author, 2026-12-13: not left inside)
        station = self.previewed()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); wait(station)
        self.assertTrue(station._driver.strip_open)
        station.release(5)
        s = station.snapshot()
        self.assertIsNone(s["busy"])
        self.assertFalse(station._driver.strip_open)
        self.assertEqual(station._driver.state, "out")
        self.assertFalse(s["holder"])
        station.release(5)  # nothing left inside: nothing is sent
        self.assertEqual(station._driver.state, "out")

    def test_ultra_resolution_goes_on_from_where_the_holder_stands(self):
        # the author's scan 20261212-234532: frame 6 in ultra resolution with three exposures after a preview went home,
        # was calibrated again, and every pass came out from the home sensor and went back to it
        json = __import__("json")
        station = self.previewed()
        calls = self.spied(station)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 0}, {"exposure": 0}, {"exposure": 3, "colours": True}],
                             "mirror": False, "ultra": True}); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertFalse(any("Holder home" in line for line in s["log"]), s["log"])
        passes = calls[0]
        self.assertTrue(all(p.get("here") for p in passes))  # not one move from the home sensor
        scanned = [p for p in passes if not p.get("crossing")]
        self.assertEqual([p["exposure"] for p in scanned], [3, 6, 12])
        self.assertTrue(all(p["dpi"] == 7200 and not p.get("reverse") for p in scanned))  # forward only at 7200
        self.assertTrue(all(p["dpi"] == 300 and p["reverse"] for p in passes if p.get("crossing")))  # back by crossings
        self.assertEqual(scanned[0]["window_pixels"], [1800, 8800])  # the pixels of lines of 10368
        self.assertTrue(station._driver.strip_open)  # the holder waits at the end of the frame
        out = Path(s["last_scan"])
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([f["number"] for f in about["frames"]], [3])
        self.assertEqual(json.loads((out / "pass.json").read_text())["line_pixels"], 2 * frames.WIDTH)

    def test_eject_after_a_preview_brings_the_holder_home_first(self):
        station = self.previewed()
        station.eject(); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertFalse(station._driver.strip_open)
        self.assertEqual(station._driver.state, "out")
        self.assertTrue(any("Holder home" in line for line in s["log"]), s["log"])

    def test_a_second_preview_runs_backward_and_leaves_the_holder_home(self):
        station = self.previewed()
        before = (Path(station.snapshot()["last_scan"]) / "pass.raw").read_bytes()
        station.scan(OPTS); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("holder is home", s["message"])
        self.assertFalse(station._driver.strip_open)
        self.assertFalse(any("Holder home" in line for line in s["log"]), s["log"])  # no way home before it
        self.assertEqual((Path(s["last_scan"]) / "pass.raw").read_bytes(), before)  # the same strip, the right way round
        self.assertEqual(s["pass"]["rows"], s["pass"]["of_rows"])
        station.scan(OPTS); s = wait(station)  # and the third forward again
        self.assertIn("far end", s["message"])

    def test_a_preview_of_the_frames_runs_backward_from_the_far_end(self):
        station = self.previewed()
        calls = []
        frames_ = station._driver.strip_frames
        station._driver.strip_frames = lambda out, passes, **more: calls.append(passes) or frames_(out, passes, **more)
        station._driver.strip_position = None  # the far end of a whole pass: the preview's margins need the room
        from unittest import mock

        from optiscan.plustek.sequences import framescan
        # the frames of this test are a few lines long: their windows taken as lines of the preview, to be apart
        with mock.patch.object(framescan, "preview_span", lambda window: (window[0], window[1])):
            self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False, "preview": True}))
            s = wait(station)
        self.assertIsNone(s["error"])
        passes = calls[0]
        self.assertTrue(all(p["dpi"] == 300 and p["reverse"] and p["here"] for p in passes))
        self.assertTrue(passes[0]["crossing"])  # the way from the far end to the last frame, quickly
        self.assertEqual([p["frame"] for p in passes if not p.get("crossing")], [2, 1])  # the last frame first
        self.assertIn("stay", passes[-1])  # the holder waits where it stopped: the scan goes on from there
        self.assertFalse(any("Holder home" in line for line in s["log"]), s["log"])  # no way home before it
        self.assertTrue(station._driver.strip_open)
        self.assertEqual(station._driver.state, "away")
        self.assertTrue((Path(s["last_scan"]) / "pass.raw").exists())
        # the scan of the frames follows from there, with no way home and no calibration
        station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertFalse(any("Holder home" in line for line in s["log"]), s["log"])
        self.assertEqual(len(calls), 2)
        self.assertEqual(calls[1][0]["first_line"], passes[-1]["first_line"] - 12 * passes[-1]["lines"])

    def test_a_preview_of_frames_beyond_the_holder_goes_on_from_where_it_stands(self):
        # 2026-12-13: before, frame 3 beyond the holder sent it home, and the preview began there with a calibration
        station = self.previewed()
        calls = self.spied(station)
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); wait(station)
        self.assertTrue(station._driver.strip_open)
        here = station._driver.strip_position
        from unittest import mock
        with mock.patch.object(framescan, "preview_span", lambda window: (window[0] // 12, -(-window[1] // 12))):
            station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False, "preview": True}); s = wait(station)
        self.assertIsNone(s["error"])
        self.assertFalse(any("Holder home" in line for line in s["log"]), s["log"])
        self.assertEqual(len(calls), 2)  # the preview of the frames in the same strip
        passes = calls[1]
        self.assertTrue(passes[0]["crossing"] and not passes[0].get("reverse") and passes[0]["first_line"] == here)
        self.assertEqual([p["frame"] for p in passes if not p.get("crossing")], [2, 1])  # then backward, the last first
        self.assertTrue(station._driver.strip_open)

    def test_a_holder_left_waiting_too_long_goes_home(self):
        station = self.previewed()
        station._strip_since = time.monotonic() - scanner.STRIP_WAIT_SECONDS - 1
        end = time.time() + 5
        while station._driver.strip_open and time.time() < end:
            time.sleep(0.05)
        wait(station)
        self.assertFalse(station._driver.strip_open)
        self.assertEqual(station._driver.state, "scanned")

    def test_frames_next_to_each_other_go_in_one_run_without_a_gap(self):
        station = self.station()
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 2, 3], "mirror": False}))
        s = wait(station)
        self.assertIsNone(s["error"])
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        with open(out / "pass.raw", "rb") as f:  # from the first frame to the last, the bars between them too
            f.seek(100 * size)
            self.assertEqual(f.read(240 * size), self.data[100:340].tobytes())
        self.assertEqual(s["pass"]["total"], 240)

    def test_a_frame_scanned_again_replaces_only_itself_and_the_settings_stay(self):
        json = __import__("json")
        station = self.station()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}); first = Path(wait(station)["last_scan"])
        (first / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 90}, "2": {"rotation": 180}}}))  # frames 1 and 3 of the film
        (first / "turns.json").write_text(json.dumps({"2": "hand"}))
        time.sleep(1.1)
        station.scan_frames({"name": "preview", "exposures": [0, 4, 0], "mirror": False})
        s = wait(station); second = Path(s["last_scan"])
        self.assertEqual(s["scanned"], {"3600": [1, 2, 3]})
        time.sleep(1.1)  # frame 3 again: only its place in the scan is new, frames 1 and 2 stay as they are
        station.scan_frames({"name": "preview", "exposures": [0, 0, 5], "mirror": False})
        s = wait(station); out = Path(s["last_scan"])
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([(f["number"], f.get("kept", False)) for f in about["frames"]], [(1, True), (2, True), (3, False)])
        self.assertEqual([f["exposure"] for f in about["frames"]], [3, 4, 5])
        self.assertEqual(json.loads((out / "cut.json").read_text())["windows"], [f["window"] for f in about["frames"]])
        before, after = (np.fromfile(d / "pass.raw", dtype="<u2").reshape(-1, session.LINE_PIXELS, 3) for d in (second, out))
        for at, lines in ((100, 50), (200, 60)):  # frames 1 and 2 untouched
            self.assertTrue((before[at : at + lines] == after[at : at + lines]).all())
        # the settings of frames 1 and 3 (places 1 and 2 in the first scan) now lie at places 1 and 3, the turn of frame 3 too
        self.assertEqual(json.loads((out / "edit.json").read_text())["frames"], {"1": {"rotation": 90}, "3": {"rotation": 180}})
        self.assertEqual(json.loads((out / "turns.json").read_text()), {"3": "hand"})

    def test_the_corrections_made_on_a_preview_go_to_the_first_scan_of_a_frame(self):
        json = __import__("json")
        station, preview = self.station(), self.scans / "preview"
        preview.mkdir(parents=True, exist_ok=True)
        (preview / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 90}, "2": {"contrast": 2.0}, "3": {"rotation": 180, "brightness": 5.0}}}))
        (preview / "turns.json").write_text(json.dumps({"1": "auto", "3": "hand"}))
        (preview / "OptiScan data" / "dust-marks").mkdir(parents=True)
        (preview / "OptiScan data" / "dust-marks" / "marks.json").write_text(json.dumps({"frames": {"1": {"marks": [{"r": 3, "points": [[1, 1]]}]}}}))
        station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}); first = Path(wait(station)["last_scan"])
        kept = lambda d, name: json.loads((d / name).read_text())  # noqa: E731
        self.assertEqual(kept(first, "edit.json")["frames"], {"1": {"rotation": 90}, "2": {"rotation": 180, "brightness": 5.0}})  # by the film's numbers: 1 and 3
        self.assertEqual(kept(first, "turns.json"), {"1": "auto", "2": "hand"})
        self.assertFalse((first / "OptiScan data" / "dust-marks").exists())  # those are of the pixels of the preview
        # frame 1 corrected in the scan and scanned again keeps that; frame 2, new to the scan, has the preview's
        (first / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 270}, "2": {"rotation": 180}}}))
        time.sleep(1.1)
        station.scan_frames({"name": "preview", "exposures": [4, 4, 0], "mirror": False}); out = Path(wait(station)["last_scan"])
        self.assertEqual(kept(out, "edit.json")["frames"], {"1": {"rotation": 270}, "2": {"contrast": 2.0}, "3": {"rotation": 180}})

    def test_the_frames_of_a_preview_are_known_by_where_they_lie(self):
        """The Cut table of the preview: frame 1 taken out, so that its second frame is the third of the film; one put in."""
        json = __import__("json")
        a, b, out = self.scans / "a", self.scans / "b", self.scans / "out"
        for d in (a, b, out):
            d.mkdir(parents=True)
        spans = {1: (0, 100), 2: (110, 210), 3: (220, 320)}
        (a / "edit.json").write_text(json.dumps({"frames": {"1": {"contrast": 2}, "2": {"contrast": 3}, "3": {"contrast": 4}}}))
        (a / "cut.json").write_text(json.dumps({"windows": [[112, 205, 0, 9], [221, 322, 0, 9], [330, 400, 0, 9]]}))
        (b / "edit.json").write_text(json.dumps({"frames": {"1": {"contrast": 7}, "2": {"contrast": 8}}}))
        joins.carry_from_preview([a, b], spans, out, [1, 2, 3], {1, 2, 3})
        self.assertEqual(json.loads((out / "edit.json").read_text())["frames"], {"1": {"contrast": 7}, "2": {"contrast": 2}, "3": {"contrast": 3}})
        self.assertFalse((out / "turns.json").exists())
        for text in ("[]", "{", '{"frames": 3}', '{"frames": {"1": 3, "x": {}}}'):  # someone else's file, or a broken one
            (a / "edit.json").write_text(text)
            joins.carry_from_preview([a], spans, out, [1], {1})
        joins.carry_from_preview([self.scans / "gone"], spans, out, [1], {1})
        self.assertEqual(json.loads((out / "edit.json").read_text())["frames"]["1"], {"contrast": 7})

    def test_the_frames_of_a_slide_preview_are_those_the_editor_found(self):
        json = __import__("json")
        a, out = self.scans / "a", self.scans / "out"
        for d in (a, out):
            d.mkdir(parents=True)
        spans = {1: (0, 100), 2: (110, 210), 3: (220, 320)}  # of the plan; the editor took the first two for one picture
        edits = {"frames": {"1": {"contrast": 1.5}, "2": {"contrast": 3}}}
        (a / "scan.json").write_text('{"film": "positive"}')
        (a / "edit.json").write_text(json.dumps(edits))
        joins.carry_from_preview([a], spans, out, [1, 2, 3], {1, 2, 3})
        self.assertFalse((out / "edit.json").exists())  # nobody knows of what frames they are
        (a / "edit.json").write_text(json.dumps({**edits, "windows": [[0, 210, 0, 9], [220, 320, 0, 9]]}))
        joins.carry_from_preview([a], spans, out, [1, 2, 3], {1, 2, 3})
        self.assertEqual(json.loads((out / "edit.json").read_text())["frames"]["3"], {"contrast": 3})

    def test_a_turn_stays_upright_when_the_scan_has_the_other_side(self):
        json = __import__("json")
        a, out = self.scans / "a", self.scans / "out"
        for d, mirror in ((a, False), (out, True)):
            d.mkdir(parents=True)
            (d / "scan.json").write_text(json.dumps({"mirror": mirror}))
        (a / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 180, "contrast": 2}, "2": {"rotation": 90}, "3": {"contrast": 3}, "4": {"contrast": 4}, "5": {"rotation": 180}}}))
        (a / "turns.json").write_text(json.dumps({"1": "auto", "2": "hand", "3": "auto"}))
        joins.carry_from_preview([a], {n: (n * 100, n * 100 + 90) for n in range(1, 6)}, out, [1, 2, 3, 4, 5], {1, 2, 3, 4, 5})
        want = {"1": {"rotation": 0, "contrast": 2}, "2": {"rotation": 90}, "3": {"rotation": 180, "contrast": 3}, "4": {"contrast": 4}, "5": {"rotation": 0}}  # 5: turned before there were records
        self.assertEqual(json.loads((out / "edit.json").read_text())["frames"], want)

    def test_after_an_eject_frames_of_a_new_preview_add_to_the_strip_scanned(self):
        json = __import__("json")
        station = self.station()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}); first = Path(wait(station)["last_scan"])
        station.eject(); wait(station)
        self.assertEqual(station.snapshot()["scanned"], {"3600": [1]})
        station.prepare(); wait(station)
        (self.scans / "preview").mkdir(parents=True, exist_ok=True)  # the preview the strip began from is on the disk
        station.plan = lambda folder: {"name": "preview-again", "frames": self.FRAMES}
        time.sleep(1.1)
        station.scan_frames({"name": "preview-again", "exposures": [0, 0, 2], "mirror": False}); s = wait(station)
        self.assertIsNone(s["error"])
        about = json.loads((Path(s["last_scan"]) / "scan.json").read_text())
        self.assertEqual([(f["number"], f.get("kept", False)) for f in about["frames"]], [(1, True), (3, False)])
        self.assertEqual(about["of"], "preview")
        self.assertEqual(s["scanned"], {"3600": [1, 3]})

    def test_the_strip_follows_a_pass_at_sensor_speed_1_and_is_made_again_at_its_end(self):
        station = self.station()
        seen = []
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False})
        end = time.time() + 30
        while station.snapshot()["busy"] and time.time() < end:
            seen.append(len(station.strip_rows(0)[1]))
            time.sleep(0.05)
        s = station.snapshot()
        self.assertIsNone(s["error"])
        self.assertTrue(any(0 < n < seen[-1] for n in seen[:-1]) or any(n > 0 for n in seen[:-1]), seen[-5:])  # rows came while it ran
        self.assertGreater(len(station.strip_rows(0)[1]), 0)  # (the simulated sensor has no shading: nothing differs to be redrawn)

    def test_frames_scanned_later_add_to_the_ones_before(self):
        station = self.station()
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False}))
        s = wait(station)
        self.assertIsNone(s["error"])
        first = Path(s["last_scan"])
        time.sleep(1.1)  # another folder
        self.assertTrue(station.scan_frames({"name": "preview", "frames": [{"exposure": 0}, {"exposure": 0}, {"exposure": 2.5, "colours": True}], "mirror": False}))
        s = wait(station, 60)
        self.assertIsNone(s["error"])
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        self.assertNotEqual(out, first)
        with open(out / "pass.raw", "rb") as f:
            for at, lines in ((100, 50), (300, 40)):  # frame 1 from the scan before, frame 3 from this one
                f.seek(at * size)
                got = np.frombuffer(f.read(lines * size), dtype="<u2").astype(int)
                self.assertLessEqual(np.abs(got - self.data[at : at + lines].reshape(-1)).max(), 1)
            f.seek(200 * size)
            self.assertEqual(f.read(60 * size), bytes(60 * size))  # never scanned
        json = __import__("json")
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([(f["number"], f.get("kept", False), f["passes"]) for f in about["frames"]], [(1, True, [3]), (3, False, [2.5, 6, 12])])
        self.assertEqual(json.loads((out / "cut.json").read_text())["windows"], [self.FRAMES[0]["window"], self.FRAMES[2]["window"]])
        self.assertEqual(about["of"], "preview")
        self.assertEqual([f["window"] for f in about["frames"]], [self.FRAMES[0]["window"], self.FRAMES[2]["window"]])  # film_numbers reads them

    def test_wrong_choices_send_nothing(self):
        station = self.station()
        for exposures in ([3, 3], [3, 3, 9], [0, 0, 0], "3", [3, 0.5, 3], [3, True, 3]):
            station.scan_frames({"name": "preview", "exposures": exposures, "mirror": False})
            s = wait(station)
            self.assertEqual(s["error"]["kind"], "refused")
            self.assertIsNone(s["last_scan"])

    def test_a_folder_that_is_no_preview_has_no_plan(self):
        self.assertIn("error", self.simulated().plan(self.dir))

    def test_a_135is_preview_is_planned_on_its_own_shading_level(self):
        """pass.json of a 135i's preview has its table level (optiscan/plustek/model135i/driver135i.py): the same samples are more of the
        light there, and the exposures advised shorter (meter.channel_limits)."""
        import json

        from optiscan.film import meter
        from optiscan.plustek import models
        from optiscan.plustek.sequences import scan
        film = np.random.default_rng(3).integers(8000, 30000, (session.pass_lines(meter.PRESCAN_DPI), session.LINE_PIXELS, 3))
        made = {}
        for name, level in (("of135", None), ("of135i", scan.flat(models.OF135I)[1])):
            folder = self.dir / name
            folder.mkdir()
            film.astype("<u2").tofile(folder / "pass.raw")
            if level:
                (folder / "pass.json").write_text(json.dumps({"line_pixels": session.LINE_PIXELS, "dpi": 300, "table_level": list(level)}))
            made[name] = [f["advised"] for f in self.simulated().plan(folder)["frames"]]
        self.assertEqual(len(made["of135"]), 6)
        for a, b in zip(made["of135"], made["of135i"]):
            self.assertAlmostEqual(b / a, 0.82, delta=0.04)

    def test_a_frame_with_passes_of_its_own_for_green_and_blue(self):
        station = self.station()
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 3.3}], "mirror": False})
        s = wait(station, 60)
        self.assertIsNone(s["error"])
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        about = __import__("json").loads((out / "scan.json").read_text())
        self.assertEqual([f["passes"] for f in about["frames"]], [[2.5, 6], [3.3]])
        passes = framescan.from_where([dict(self.FRAMES[0], sweep=[2.5, 6]), dict(self.FRAMES[2], sweep=[3.3])], None, stay=True)
        self.assertEqual(s["pass"]["total"], sum(p["lines"] for p in passes))  # lines of all passes, the crossing too
        with open(out / "pass.raw", "rb") as f:  # the simulation gives both passes the same lines: the join is those lines
            f.seek(100 * size)
            got = np.frombuffer(f.read(50 * size), dtype="<u2").astype(int)
        self.assertLessEqual(np.abs(got - self.data[100:150].reshape(-1)).max(), 1)
        self.assertFalse(list(out.glob("frame-*.raw")) + list(out.glob("part-*.raw")))

    def asked(self, station):
        """The keyword arguments each scan_frames call of the driver gets."""
        calls, original = [], station._driver.scan_frames
        station._driver.scan_frames = lambda *args, **kw: calls.append(kw) or original(*args, **kw)
        return calls

    def test_the_driver_is_asked_for_both_rows_averaged_or_not(self):
        station = self.station()
        calls = self.asked(station)
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False})
        s = wait(station)
        self.assertIsNone(s["error"])
        about = __import__("json").loads((Path(s["last_scan"]) / "scan.json").read_text())
        self.assertEqual((calls[0]["sensor_speed"], calls[0]["average"], about["sensor_speed"], about["averaged"]), (1, True, 1, True))
        self.assertEqual(Path(s["last_scan"], "pass.raw").stat().st_size, session.pass_lines(3600) * session.LINE_BYTES)
        time.sleep(1.1)
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False, "ultra": True})
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertEqual((calls[1]["sensor_speed"], calls[1]["average"]), (1, False))
        time.sleep(1.1)
        station.settle(5)  # the holder waited where the scans left it: home
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False, "preview": True, "ultra": True})
        self.assertIsNone(wait(station, 60)["error"])
        self.assertNotIn("sensor_speed", calls[2])  # the preview from the home sensor reads one row at 300 dpi

    def test_ultra_frames_do_not_land_on_normal_ones_and_add_to_earlier_ultra_ones(self):
        json, size = __import__("json"), session.LINE_PIXELS * 2 * 6  # ultra: 10368 pixels a line, 7200 lines an inch
        station = self.station()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False})  # normal
        normal = Path(wait(station)["last_scan"])
        time.sleep(1.1)
        station.scan_frames({"name": "preview", "exposures": [0, 2, 0], "mirror": False, "ultra": True})
        s = wait(station)
        self.assertIsNone(s["error"])
        first = Path(s["last_scan"])
        self.assertNotEqual(first, normal)
        self.assertEqual(first.joinpath("pass.raw").stat().st_size, session.pass_lines(7200) * size)
        self.assertEqual(json.loads((first / "scan.json").read_text())["dpi"], 7200)
        self.assertIn("new ultra scan", s["message"])
        with open(first / "pass.raw", "rb") as f:
            f.seek(200 * size)
            self.assertEqual(f.read(100 * size), bytes(100 * size))  # frame 1 of the normal scan is not there
        self.assertEqual([f["number"] for f in json.loads((first / "scan.json").read_text())["frames"]], [2])
        time.sleep(1.1)
        station.scan_frames({"name": "preview", "exposures": [0, 0, 2], "mirror": False, "ultra": True})
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("added to the earlier ultra", s["message"])
        out = Path(s["last_scan"])
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([(f["number"], f.get("kept", False)) for f in about["frames"]], [(2, True), (3, False)])
        wide = np.memmap(out / "pass.raw", dtype="<u2", mode="r").reshape(-1, 2 * frames.WIDTH, 3)
        for at, lines in ((200, 60), (300, 40)):  # lines of the stored pass, each twice at 7200
            want = np.repeat(self.data[at : at + lines], 2, axis=0)
            self.assertTrue((wide[2 * at : 2 * (at + lines), 0::2] == want).all())
            self.assertTrue((wide[2 * at : 2 * (at + lines), 1::2] == want).all())
        windows = json.loads((out / "cut.json").read_text())["windows"]
        self.assertEqual([w[2:] for w in windows], [[1800, 8800], [1800, 8800]])  # pixels of 10368
        plan = station.plan(self.scans / "preview")["frames"]
        self.assertEqual([w[:2] for w in windows], [[2 * v for v in f["window"][:2]] for f in plan[1:]])  # lines of 7200
        time.sleep(1.1)  # a normal scan goes back on the last normal one, not on the ultra ones
        station.scan_frames({"name": "preview", "exposures": [0, 0, 2], "mirror": False})
        out = Path(wait(station)["last_scan"])
        self.assertEqual(out.joinpath("pass.raw").stat().st_size, session.pass_lines(3600) * session.LINE_BYTES)
        self.assertEqual([(f["number"], f.get("kept", False)) for f in json.loads((out / "scan.json").read_text())["frames"]], [(1, True), (3, False)])

    def test_half_frames_are_made_into_1800_dpi_and_add_to_earlier_half_ones(self):
        json = __import__("json")
        station = self.station()
        station.scan_frames({"name": "preview", "exposures": [0, 2, 0], "mirror": False, "half": True})
        s = wait(station)
        self.assertIsNone(s["error"])
        first = Path(s["last_scan"])
        self.assertIn("new half resolution", s["message"])
        self.assertEqual(first.joinpath("pass.raw").stat().st_size, session.pass_lines(1800) * session.LINE_BYTES)
        about = json.loads((first / "scan.json").read_text())
        self.assertEqual((about["dpi"], about["halved"]), (1800, True))
        time.sleep(1.1)
        station.scan_frames({"name": "preview", "exposures": [0, 0, 2], "mirror": False, "half": True})
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("added to the earlier half", s["message"])
        out = Path(s["last_scan"])
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([(f["number"], f.get("kept", False)) for f in about["frames"]], [(2, True), (3, False)])
        windows = json.loads((out / "cut.json").read_text())["windows"]
        plan = station.plan(self.scans / "preview")["frames"]
        self.assertEqual([w[:2] for w in windows], [[f["window"][0] // 2, -(-f["window"][1] // 2)] for f in plan[1:]])
        half = np.memmap(out / "pass.raw", dtype="<u2", mode="r").reshape(-1, frames.WIDTH, 3)
        at = windows[1][0] + 5  # inside frame 3: the pairs of lines of the pass averaged
        line = self.data[2 * at : 2 * at + 2].astype(np.float64).mean(0)
        self.assertTrue((np.abs(half[at] - line) <= 0.5).all())
        time.sleep(1.1)  # a normal scan does not land on the half ones
        station.scan_frames({"name": "preview", "exposures": [0, 0, 2], "mirror": False})
        out = Path(wait(station)["last_scan"])
        self.assertEqual(out.joinpath("pass.raw").stat().st_size, session.pass_lines(3600) * session.LINE_BYTES)
        station.scan_frames({"name": "preview", "exposures": [0, 0, 2], "mirror": False, "half": True, "ultra": True})
        self.assertEqual(wait(station)["error"]["kind"], "refused")

    def test_ultra_frames_take_optiscan_passes(self):
        """Ultra resolution frame by frame joins the extra passes of OptiScan as 3600 does, at 7200 lines of 10368."""
        station = self.station()
        calls = self.asked(station)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 0}], "mirror": False, "ultra": True})
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertEqual((calls[0]["dpi"] if "dpi" in calls[0] else None, calls[0]["average"]), (7200, False))
        out = Path(s["last_scan"])
        self.assertEqual(out.joinpath("pass.raw").stat().st_size, session.pass_lines(7200) * session.LINE_PIXELS * 2 * 6)
        frame = __import__("json").loads((out / "scan.json").read_text())["frames"][0]
        self.assertGreater(len(frame["passes"]), 1)

    def test_the_progress_of_a_frames_job_at_speed_1_comes_from_the_counts(self):
        station = self.station()
        seen = []
        original = station._stage
        station._stage = lambda stage, text, **more: (seen.append((stage, text)), original(stage, text, **more))[1]
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 3.3}], "mirror": False})
        s = wait(station, 60)
        self.assertIsNone(s["error"])
        passes = framescan.from_where([dict(self.FRAMES[0], sweep=[2.5, 6]), dict(self.FRAMES[2], sweep=[3.3])], None, stay=True)
        lines = sum(p["lines"] for p in passes)
        self.assertEqual((s["pass"]["got"], s["pass"]["total"]), (lines, lines))  # lines of all passes, counted in sensor bytes
        texts = [t for st, t in seen]
        self.assertIn("Frame 1 of 2: pass 2 of 2 at exposure 6", texts)
        self.assertIn("Joining the rows of the sensor", texts)
        self.assertGreater(len(station.strip_rows(0)[1]), 0)  # the strip is made from the pass at the end


class Activity(Base):
    """What the page shows of the job under way (snapshot "activity") and the rows a later pass of a frame rewrites."""

    FRAMES, station = FrameByFrame.FRAMES, FrameByFrame.station

    def setUp(self):
        """The short holder of FrameByFrame's frames."""
        super().setUp()
        from unittest import mock
        patcher = mock.patch.multiple(framescan, LEAST_FIRST_LINE=0, FAR_END_EARLY=0, CROSS_LEAST=24)
        patcher.start()
        self.addCleanup(patcher.stop)

    def recorded(self, station):
        seen = []
        original = station._stage
        station._stage = lambda stage, text, **more: (seen.append((stage, text, more)), original(stage, text, **more))[1]
        return seen

    def test_the_stages_of_a_frames_job_and_null_when_done(self):
        station = self.station()
        self.assertIsNone(station.snapshot()["activity"])
        seen = self.recorded(station)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 3.3}], "mirror": False})
        polled = set()
        end = time.time() + 60
        while station.snapshot()["busy"] and time.time() < end:
            a = station.snapshot()["activity"]
            if a:
                polled.add(a["stage"])
                self.assertEqual(set(a), {"stage", "text", "frame", "frame_index", "frames_total", "pass_of_frame", "passes_of_frame",
                                          "exposure", "seconds"})
            time.sleep(0.005)
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIsNone(s["activity"])
        stages = [x[0] for x in seen]
        self.assertEqual(stages[0], "calibrating")
        self.assertEqual(stages[-1], "joining")
        passes = [(m["frame"], m["frame_index"], m["frames_total"], m["pass_of_frame"], m["passes_of_frame"], m["exposure"])
                  for st, _, m in seen if st == "pass"]
        self.assertEqual(sorted(set(passes)), [(1, 1, 2, 1, 2, 2.5), (1, 1, 2, 2, 2, 6), (3, 2, 2, 1, 1, 3.3)])
        self.assertIn("Frame 1 of 2: pass 2 of 2 at exposure 6", [t for st, t, _ in seen if st == "pass"])
        self.assertIn("moving", stages)  # the crossing to frame 3; the holder then waits there (no way home)
        self.assertNotIn("returning", stages)
        self.assertLess(stages.index("calibrating"), stages.index("pass"))
        self.assertIn("pass", polled)

    def test_the_stages_of_the_other_jobs(self):
        station = self.simulated()
        seen = self.recorded(station)
        station.prepare()
        wait(station)
        station.scan(OPTS)
        s = wait(station)
        self.assertIsNone(s["activity"])
        stages = [k for k, _ in itertools.groupby(x[0] for x in seen)]
        self.assertEqual(stages, ["connecting", "starting", "loading", "calibrating", "pass"])  # the stored pass is short of a whole one: no "returning"
        station.eject()
        wait(station)
        self.assertEqual(seen[-1][0], "ejecting")

    def test_a_driver_that_says_move_and_return_is_believed(self):
        station = self.simulated()
        seen = self.recorded(station)
        station._report({"step": "scan", "event": "move"})
        self.assertEqual(station.snapshot()["activity"]["stage"], "moving")
        station._report({"step": "scan", "event": "return"})
        self.assertEqual([x[0] for x in seen], ["moving", "returning"])

    def lines(self, values):
        return np.stack([np.full((frames.WIDTH, 3), v, dtype="<u2") for v in values]).tobytes()

    def test_strip_changes_is_one_span_after_a_revision(self):
        station = self.simulated()
        station._rows = [np.full((livepicture.STRIP_WIDTH, 3), 7000, dtype="<u2") for _ in range(10)]
        station._fine = [np.full((livepicture.FINE_WIDTH, 3), 7000, dtype="<u2") for _ in range(40)]
        station._revision, station._changes = 2, {"coarse": [(1, 2, 4), (2, 6, 8)], "fine": [(1, 8, 16), (2, 24, 32)]}
        revision, first, rows = station.strip_changes(0)
        self.assertEqual((revision, first, rows.shape), (2, 2, (6, livepicture.STRIP_WIDTH, 3)))
        revision, first, rows = station.strip_changes(1)
        self.assertEqual((revision, first, rows.shape), (2, 6, (2, livepicture.STRIP_WIDTH, 3)))
        revision, first, rows = station.strip_changes(1, True)
        self.assertEqual((revision, first, rows.shape), (2, 24, (8, livepicture.FINE_WIDTH, 3)))
        revision, _, rows = station.strip_changes(2)
        self.assertEqual((revision, len(rows)), (2, 0))
        self.assertEqual(station.strip_view(0)[2], 2)

    def test_a_later_pass_of_a_frame_is_shown_over_the_first(self):
        # every pass of a frame is shown by itself while it runs, as the sensor gave it; not scaled by the exposures,
        # which turned the live picture red (2026-12-10)
        station = self.station()
        station.scan_frames({"name": "preview", "frames": [{"exposure": 2.5, "colours": True}, {"exposure": 0}, {"exposure": 0}], "mirror": False})
        s = wait(station, 60)
        self.assertGreater(s["pass"]["revision"], 0)
        _, first, rows = station.strip_changes(0, True)
        self.assertGreater(len(rows), 0)
        self.assertLess(first, len(station._fine))
        self.assertGreaterEqual(s["pass"]["at_fine"], 0)

    def test_a_later_pass_is_placed_where_its_picture_lies(self):
        # a later pass of a frame lies some lines off the first; the live picture puts it where its picture matches
        # (the author, 2026-12-13: the blue pass of OptiScan stood beside the frame)
        rng = np.random.default_rng(1)
        base = [rng.integers(1000, 60000, (livepicture.FINE_WIDTH, 3)).astype("<u2") for _ in range(400)]
        for shift in (-9, 0, 7):
            numbers = list(range(150, 210))
            held = [(numbers, [(base[n + shift] // 2).astype("<u2") for n in numbers], [], [])]  # another exposure: half the light
            align = {"held": held, "colour": 2, "reach": 30}
            self.assertEqual(livepicture.place_shift(align, base), shift)
        noise = [(numbers, [rng.integers(1000, 60000, (livepicture.FINE_WIDTH, 3)).astype("<u2") for _ in numbers], [], [])]
        self.assertEqual(livepicture.place_shift({"held": noise, "colour": 1, "reach": 30}, base), 0)  # nothing matches: as planned


class StoppedInside(Base):
    """After a pass that stopped with the holder inside: Connect starts nothing, Eject on a scanner switched off and on
    is the cold start (an inch outwards), again while the holder was deeper than the home sensor."""

    def test_eject_by_the_cold_start(self):
        class Fake(Recording):
            now, deep = "after_pass", [True, False]

            def stage(self): return {"stage": self.now}
            def start(self): self.calls.append("start"); return {"holder": True, "beyond_home": self.deep.pop(0)}

            def scan(self, out, options, on_data=None):
                raise driver.Stopped("pass: no data after 1 s")

        fake = Fake()
        station = scanner.Station(lambda report: fake, self.scans)
        station.connect(); wait(station)
        station.scan(OPTS)
        s = wait(station)
        self.assertEqual((s["error"]["kind"], s["holder"]), ("stopped", True))
        fake.now = "cold"  # switched off and on
        station.prepare()
        s = wait(station)
        self.assertIn("Press Eject", s["error"]["text"])
        self.assertNotIn("start", fake.calls)
        station.eject()
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("came out by an inch", s["message"])
        self.assertIn("Eject again", s["message"])
        self.assertEqual(s["holder"], True)
        station.eject()
        s = wait(station)
        self.assertEqual((s["error"], s["holder"], fake.calls.count("start")), (None, False, 2))
        self.assertNotIn("quit", fake.calls)
        fake.now = "started"
        station.prepare()
        self.assertIn("load", wait(station) and fake.calls)

    def test_eject_before_connect_connects(self):
        # the program just opened, Connect not pressed: Eject opens the scanner itself and makes the cold start's move
        class Fake(Recording):
            def stage(self): return {"stage": "cold"}
            def start(self): self.calls.append("start"); return {"holder": True, "beyond_home": True}

        fake = Fake()
        station = scanner.Station(lambda report: fake, self.scans)
        station.eject()
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertEqual(fake.calls.count("start"), 1)
        self.assertIn("came out by an inch", s["message"])

    def test_eject_after_the_start_moves_out_again(self):
        class Fake(Recording):
            now, out = "started", [{"holder": True, "held": True, "moves": 3}, {"holder": False, "held": False, "moves": 1}]

            def stage(self): return {"stage": self.now}
            def out_move(self): self.calls.append("out"); return self.out.pop(0)

        fake = Fake()
        station = scanner.Station(lambda report: fake, self.scans)
        station.connect(); wait(station)
        station.eject()
        s = wait(station)
        self.assertEqual((s["error"], s["holder"]), (None, True))
        self.assertIn("Moved out by 3 inches", s["message"])
        station.eject()
        s = wait(station)
        self.assertEqual((s["error"], s["holder"], fake.calls.count("out")), (None, False, 2))
        self.assertNotIn("quit", fake.calls)


class JoinedWidth(unittest.TestCase):
    """A pass.raw joined from frames says its line width in pass.json: frames.pass_width takes 5184 without it, and an
    ultra-resolution pass of 10368 pixels was read as twice its lines (on the scanner, 2026-12-11)."""

    def test_join_frames_writes_the_width(self):
        for width in (frames.WIDTH, 2 * frames.WIDTH):
            with tempfile.TemporaryDirectory() as d:
                out = Path(d)
                np.zeros((4, width, 3), "<u2").tofile(out / "part-1.raw")
                joins.join_frames(out, [{"first_line": 10, "window": [0, 1, 0, 1]}], width=width)
                self.assertEqual(frames.pass_width(out / "pass.raw"), width)
                self.assertEqual((out / "pass.raw").stat().st_size, session.pass_lines(frames.DPI) * width * 6)

    def test_a_frame_reaching_past_the_end_is_cut_there(self):
        """A frame at the far end, laid where its picture is: the lines past the last of the pass are left out."""
        with tempfile.TemporaryDirectory() as d:
            out, whole = Path(d), session.pass_lines(frames.DPI)
            np.full((6, frames.WIDTH, 3), 7, "<u2").tofile(out / "part-1.raw")
            joins.join_frames(out, [{"first_line": whole - 4, "window": [0, 1, 0, 1]}])
            self.assertEqual((out / "pass.raw").stat().st_size, whole * frames.WIDTH * 6)
            got = np.memmap(out / "pass.raw", dtype="<u2", mode="r").reshape(whole, frames.WIDTH, 3)
            self.assertTrue((got[whole - 4:] == 7).all() and not got[whole - 5].any())
            del got  # mapped: Windows would not remove the folder


class Placement(unittest.TestCase):
    """Where a frame scanned in a strip lies: its picture matched in the preview (late_by_preview, preview_place) or in
    the pass before (late_lines). The places within a line of the preview were compared a line over and told as
    another lateness before 2026-12-13 (the author's scan 20261213-001225 read -129 for -114)."""

    SCALE = frames.DPI // 300
    PIXELS = 200  # a narrow line: late_by_preview takes the width from the preview

    def film(self, lines: int, smooth: bool = False) -> np.ndarray:
        """Lines x PIXELS x 3 of 3600 dpi: noise, or (`smooth`) waves slow along the holder."""
        if smooth:
            y, x = np.mgrid[0:lines, 0:self.PIXELS]
            green = 30000 + 20000 * np.sin(2 * np.pi * (y / 4000 + x / 50))
        else:
            green = np.random.default_rng(5).integers(1000, 60000, (lines, self.PIXELS))
        return np.repeat(green[:, :, None], 3, axis=2).astype("<u2")

    def preview_of(self, film: np.ndarray) -> np.ndarray:
        n = len(film) // self.SCALE
        return film[: n * self.SCALE].reshape(n, self.SCALE, self.PIXELS, 3).mean(axis=1).astype("<u2")

    def test_the_lateness_to_the_line(self):
        film = self.film(8400)
        preview = self.preview_of(film)
        at = 2405
        for late in (-114, 5, 77, 0):
            part = film[at - late : at - late + 1800]  # line i of the part shows line at + i - late of the film
            self.assertEqual(joins.late_by_preview(part, preview, at), late)

    def test_ultra_is_thinned_to_3600_first(self):
        film = self.film(8400)
        preview = self.preview_of(film)
        at, late = 2405, -101
        part = film[at - late : at - late + 1800]
        wide = np.repeat(np.repeat(part, 2, axis=0), 2, axis=1)  # 7200 lines, 10368 pixels of a line of 5184
        self.assertEqual(joins.late_by_preview(wide, preview, at, per=2), late)
        f = {"first_line": 2 * at, "window": [0, 1, 0, 1]}
        self.assertEqual(joins.preview_place(wide, preview, f, ultra=True), 2 * (at - late))

    def test_the_place_is_in_the_lines_of_the_cut(self):
        """The plan puts the cut 98 lines before 12 x the preview's window: a part sent to first_line (of the cut's
        lines) is looked for 98 lines later in the preview, and laid where its picture lies in the cut's lines."""
        film = self.film(8400)
        preview = self.preview_of(film)
        at, late, off = 2405, -16, -98
        part = film[at - off - late : at - off - late + 1800]
        f = {"first_line": at, "window": [3000, 4000, 0, 1], "cut": [3000 + off, 4000 + off, 0, 1]}
        self.assertEqual(joins.preview_place(part, preview, f), at - late)
        self.assertEqual(joins.preview_place(self.film(1800)[::-1].copy(), preview, f), at)  # nothing matches: where it was sent

    def test_a_match_at_the_end_of_the_reach_is_no_place(self):
        film = self.film(8400, smooth=True)
        preview = self.preview_of(film)
        at = 2405
        part = film[at - 480 : at - 480 + 2400]  # 480 lines late, past the reach of 384
        self.assertEqual(joins.late_by_preview(part, preview, at), 0)
        self.assertEqual(joins.late_by_preview(part, preview, at, reach=45), 480)
        before = film[:6000]
        part = film[at - 40 : at - 40 + 600]
        self.assertEqual(joins.late_lines(part, before, at), 0)  # reach 24
        self.assertEqual(joins.late_lines(part, before, at, reach=48), 40)

    def test_frames_placed_by_the_preview_are_not_moved_against_the_pass_before(self):
        whole = session.pass_lines(300)
        film = self.film(whole)
        with tempfile.TemporaryDirectory() as d:
            base, out = Path(d, "base"), Path(d, "out")
            base.mkdir(); out.mkdir()
            np.zeros((whole, frames.WIDTH, 3), "<u2").tofile(base / "pass.raw")
            data = np.memmap(base / "pass.raw", dtype="<u2", mode="r+").reshape(whole, frames.WIDTH, 3)
            data[:, 1100 : 1100 + self.PIXELS] = film  # among the pixels late_lines compares
            data.flush(); del data
            part = np.zeros((300, frames.WIDTH, 3), "<u2")
            part[:, 1100 : 1100 + self.PIXELS] = film[1000 - 10 : 1300 - 10]  # 10 lines late against the pass before
            for placed, late in ((False, 10), (True, 0)):
                part.tofile(out / "part-1.raw")
                got = joins.join_preview(out, [{"first_line": 1000}], base, [[0, 1, 0, 1]], placed=placed)
                self.assertEqual(got, [late])

    def test_a_join_that_fails_leaves_no_pass_that_looks_whole(self):
        whole = session.pass_lines(300)
        with tempfile.TemporaryDirectory() as d:
            base, out = Path(d, "base"), Path(d, "out")
            base.mkdir(); out.mkdir()
            np.zeros((whole, frames.WIDTH, 3), "<u2").tofile(base / "pass.raw")
            np.ones((30, frames.WIDTH, 3), "<u2").tofile(out / "part-1.raw")
            with self.assertRaises(OSError):  # the second frame has no file
                joins.join_preview(out, [{"first_line": 100}, {"first_line": 200}], base, [], placed=True)
            self.assertEqual([p.name for p in out.iterdir()], ["part-1.raw"])
            np.full((whole, frames.WIDTH), 7, "<u2").tofile(base / joins.infrared.FILE)
            for n in (1, 2):
                np.ones((30, frames.WIDTH), "<u2").tofile(out / (joins.INFRARED_PART % n))
            with mock.patch.object(joins.np, "clip", side_effect=OSError("disk full")), self.assertRaises(OSError):
                joins.join_infrared(out, base, [100, 200], {}, 300)
            self.assertFalse((out / joins.infrared.FILE).exists())
            self.assertTrue((out / (joins.INFRARED_PART % 1)).exists())
            self.assertTrue(joins.join_infrared(out, base, [100, 200], {}, 300))
            made = np.fromfile(out / joins.infrared.FILE, "<u2").reshape(whole, -1)
            self.assertEqual([int(made[y, 0]) for y in (99, 100, 129, 130, 200)], [7, 1, 1, 7, 1])


class HandCut(unittest.TestCase):
    """cut.json of a scan of a scanner fed by hand: how each window came to be goes on with the next frame (Station._add_frame)."""

    def test_the_next_frame_keeps_how_the_ones_before_were_cut(self):
        with tempfile.TemporaryDirectory() as d:
            station = scanner.Station(scans=Path(d))
            station._driver = mock.Mock(key="8200i")
            add = lambda: station._add_frame(1200, np.zeros((10, 8, 3), "<u2"), [1, 9, 0, 8], None, {"exposure": 1, "passes": [1]}, {}, False)  # noqa: E731
            out, count = add()
            station._film[1200] = out
            cut = lambda: json.loads((out / "cut.json").read_text())  # noqa: E731
            first, second, third = [1, 9, 0, 8], [11, 19, 0, 8], [21, 29, 0, 8]
            self.assertEqual((count, cut()), (1, {"windows": [first]}))  # as scan.json lists it: whole (openscan.Scan._ways)
            (out / "cut.json").write_text(json.dumps({"windows": [[2, 8, 0, 8]], "how": ["hand"], "removed": 1}))
            add()
            self.assertEqual(cut(), {"windows": [[2, 8, 0, 8], second], "how": ["hand", "whole"], "removed": 1})
            (out / "cut.json").write_text(json.dumps({"windows": [first, second]}))  # by a version that did not write it
            add()
            self.assertEqual(cut(), {"windows": [first, second, third]})
