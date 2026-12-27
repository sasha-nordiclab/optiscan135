"""The Station (app/scanner.py) on every model: what its snapshot tells the page of the scanner that is connected, and the
rounds of an 8200i and an 8300i, whose holder is pushed by hand, on the simulated scanners (app/simulated.py). The rounds
of a 135i: test_station135i.py; those of a 135: test_scanner.py. No scanner and no USB."""

import errno
import functools
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np
import usb.core

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import joins  # noqa: E402
import scanner  # noqa: E402
import simulated  # noqa: E402
from optiscan import driver, driver8200i, editor8200i as e, frames, models, session  # noqa: E402
from test_scanner import wait  # noqa: E402
from locked import locked  # noqa: E402  (tests/locked.py)

BY_HAND = {"8200i": simulated.SimulatedDriver8200i, "8300i": simulated.SimulatedDriver8300i}


def film() -> np.ndarray:
    """A short strip of negative film, brighter in red than in blue, with something to tell its places by."""
    size, base = 24, np.array([24000, 11000, 5500])
    small = np.random.default_rng(3).uniform(0.35, 1, (600 // size, frames.WIDTH // size, 1)) * base
    return small.repeat(size, 0).repeat(size, 1).astype("<u2")


def on_both(test):
    """The test on a Station with each of the two models, connected."""
    @functools.wraps(test)
    def both(self):
        for key in BY_HAND:
            with self.subTest(key), tempfile.TemporaryDirectory() as folder:
                self.scans = Path(folder)
                station = self.station(key)
                station.prepare()
                s = wait(station)
                self.assertEqual((s["error"], s["message"], s["holder"]),
                                 (None, "Ready: push the holder to a frame, then Preview or Scan.", True))
                test(self, station, key)
    return both


class Models(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.stored = Path(folder.name) / "stored.raw"
        cls.stored.write_bytes(film().tobytes())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.scans = Path(folder.name)

    def station(self, key: str) -> scanner.Station:
        return scanner.Station(lambda report: BY_HAND[key](self.stored, report, 0.05), self.scans)

    def prefs(self, **said):
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps(said))

    def go(self, station, dpi=1200, exposure=1, **options) -> dict:
        self.assertTrue(station.frame({"dpi": dpi, "exposure": exposure, "mirror": False, **options}))
        return wait(station)

    def doc(self, s, name="scan.json") -> dict:
        return json.loads((Path(s["last_scan"]) / name).read_text())


class WhichScanner(Models):
    """What the snapshot tells of the scanner, and what stays when the connection does not."""

    def test_the_model_of_every_station(self):
        makers = {"135": simulated.SimulatedDriver, "135i": simulated.SimulatedDriver135i, **BY_HAND}
        for key, make in makers.items():
            with self.subTest(key):
                station = scanner.Station(lambda report: make(self.stored, report), self.scans)
                s = station.snapshot()
                self.assertEqual((s["key"], s["by_hand"], s["limits"], s["offers"], s["model"]), (None, False, {}, None, None))
                self.assertIs(joins.station_model(station), models.OF135)
                station.connect()
                s = wait(station)
                self.assertEqual((s["key"], s["by_hand"], s["connected"]), (key, key in models.BY_HAND, True))
                self.assertEqual(joins.station_model(station).key, key)
                self.assertEqual(station._driver.log_dir, self.scans / f"{key}-logs")
                self.assertEqual(s["limits"], {"dpis": [1800, 3600], "longest_exposure": 8, "whole_pass": False} if key == "135i" else {})
                if key in models.BY_HAND:
                    self.assertEqual((s["offers"]["model"], s["offers"]["dpis"]), (key, list(station._driver.frame_dpis)))
                    self.assertGreater(s["offers"]["seconds"]["7200"], s["offers"]["infrared_seconds"])
                json.dumps(s)

    def test_a_connection_lost_keeps_the_controls_of_the_scanner(self):
        """After a close the driver is a plain Driver again (Driver.close): it is still a scanner fed by hand to the page,
        until another one answers."""
        class Changing:
            """A driver that is of the model that answers, as Driver.connect makes it."""
            def __init__(self, stored, report):
                self.stored, self.report, self.now, self.next = stored, report, None, simulated.SimulatedDriver8300i

            def connect(self):
                if self.next is None:
                    raise scanner.ScannerNotFound("gone")
                self.now = self.next(self.stored, self.report)
                return self.now.connect()

            def close(self):
                self.now = None

            def __getattr__(self, name):
                if self.__dict__.get("now") is None:
                    raise AttributeError(name)
                return getattr(self.now, name)

        station = scanner.Station(lambda report: Changing(self.stored, report), self.scans)
        station.prepare()
        offers = wait(station)["offers"]
        station._driver.close()
        station._stale, station._driver.next = True, None
        station.connect()
        s = wait(station)
        self.assertEqual((s["error"]["kind"], s["connected"], s["by_hand"], s["key"], s["offers"]), ("not_found", False, True, "8300i", offers))
        self.assertIn("press its IntelliScan button", s["error"]["text"])   # it may be asleep
        self.assertEqual(self.go(station)["error"], {"kind": "refused", "text": "Not connected: press Connect."})
        station._driver.next = simulated.SimulatedDriver
        station.connect()
        s = wait(station)
        self.assertEqual((s["connected"], s["by_hand"], s["key"], s["offers"]), (True, False, "135", None))

    def test_every_line_of_the_log_goes_to_the_log_file(self):
        said = []
        station = scanner.Station(lambda report: simulated.SimulatedDriver(self.stored, report), self.scans)
        self.assertIsNone(station.note)
        station.note = said.append
        station.connect()
        wait(station)
        station._live(lambda: 1 / 0)
        station._problem(driver.Stopped("no data after 1 s", status=[("pass", 0xD9), ("pass", 0xF8)]))
        self.assertEqual([line[9:] for line in station.snapshot()["log"]], [line.removeprefix("stopped: ") for line in said])
        self.assertEqual(said[0], "Connected.")
        self.assertIn("The live picture is not complete", said[1])
        self.assertEqual(said[2], f"stopped: Stopped: no data after 1 s. {scanner.WAY_OUT}")
        self.assertEqual(said[3], "reg 0x101 last reads: d9 f8")

    @locked
    def test_a_step_that_may_not_be_sent_is_named_where_others_may(self):
        station = self.station("8200i")
        station.connect()
        wait(station)
        no = driver.Refused(models.STEP_REFUSED % (models.OF8200I.name, "8200i-home"), "model")
        for steps, said in (("", "Reading only: scanning with this model is not supported yet."), ("start,load", "Reading only"),
                            ("8200i-start,8200i-scan", "This is an OpticFilm 8200i Ai: `8200i-home` has not run on one yet")):
            with self.subTest(steps), mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: steps}):
                station._problem(no)
                self.assertTrue(station.snapshot()["error"]["text"].startswith(said))

    def test_a_disk_without_room(self):
        """Refused before a pass, stopped in one, or while the program writes: what happened, and what to do about it."""
        station = scanner.Station(lambda report: simulated.SimulatedDriver(self.stored, report), self.scans)
        station.connect()
        wait(station)
        full = OSError(errno.ENOSPC, "No space left on device", "/Volumes/X/pass.raw")
        away = driver.Stopped("cancelled; the disk is full", cancelled=True)
        away.__cause__ = driver.DiskFull("the disk is full")
        read = driver.NotDeveloped("rows")
        read.__cause__ = full
        for error in (driver.Refused("not enough room on the disk for this scan: it needs about 3.0 GB, 1.0 GB is free in /X", "disk"), away, full):
            station._problem(error)
            self.assertIn(f". {scanner.ROOM}", station.snapshot()["error"]["text"])
        station._problem(read)
        self.assertIn("Make room on the disk, then Preview or Scan again.", station.snapshot()["error"]["text"])
        station._problem(driver.Refused("cannot write /X/pass.raw: Permission denied", "disk"))
        self.assertEqual(station.snapshot()["error"]["text"], "Cannot write /X/pass.raw: Permission denied.")

    def test_the_lines_of_a_135i_make_a_calibration(self):
        """Its still lines are 5256 pixels wide; the first 5184 are those of a scan."""
        long_line = session.shape(models.OF135I).line_pixels
        rng = np.random.default_rng(1)
        dark, white = rng.integers(560, 640, (128, long_line, 3)), rng.integers(29000, 31000, (128, long_line, 3))
        white[:, 2000] = 12000          # a pixel that reads less light
        white[:, session.LINE_PIXELS:] = 0
        folder = self.scans / "20261222-000000"
        folder.mkdir()
        for name, lines in (("dark-lines.bin", dark), ("white-lines.bin", white)):
            (folder / name).write_bytes(lines.astype("<u2").tobytes())
        (folder / "pass.json").write_text(json.dumps({"table_level": list(scanner.scan_seq.flat(models.OF135I)[1])}))
        station = scanner.Station(lambda report: None, self.scans)
        doc = station.store_calibration(folder, folder.name)
        self.assertEqual((doc["model"], doc["width"], doc["dark_lines"]), ("135i", 5184, 128))
        self.assertIn(2000, [c["x"] for c in doc["columns"]])
        for name, lines in (("dark-lines.bin", dark), ("white-lines.bin", white)):  # a 135's, as before
            (folder / name).write_bytes(lines[:, :5184].astype("<u2").tobytes())
        (folder / "pass.json").unlink()
        self.assertEqual(station.store_calibration(folder, folder.name)["model"], "135")
        (folder / "dark-lines.bin").write_bytes(bytes(5000 * 6 * 2))
        with self.assertRaisesRegex(ValueError, "not lines of 5184 pixels"):
            station.store_calibration(folder, folder.name)


class FramesByHand(Models):
    @on_both
    def test_a_film(self, station, key):
        """Preview, a frame with the infrared of the preview, the entry of it, no word of the other model."""
        s = self.go(station, 600)
        self.assertEqual((s["message"], s["infrared_ready"]), ("Preview and infrared done: Scan this frame, or push the holder on.", True))
        self.assertEqual((self.doc(s)["model"], "frames" in self.doc(s)), (key, False))
        s = self.go(station, exposure="auto")
        self.assertIsNone(s["error"])
        entry = self.doc(s)["frames"][0]
        self.assertEqual((self.doc(s)["model"], entry["infrared_from"], entry["black"]), (key, "preview", station._driver.of.black))
        self.assertEqual(entry["passes"], [entry["exposure"]])
        self.assertNotIn("infrared", entry)
        self.assertGreater(entry["exposure"], 1)
        other = "8300i" if key == "8200i" else "8200i"
        self.assertNotIn(other, json.dumps(s))

    @on_both
    def test_the_corrections_of_the_preview_go_with_its_frame(self, station, key):
        for n in (1, 2, 3):
            preview = Path(self.go(station, 600)["last_scan"]) if n < 3 else None  # the third frame has no preview of its own
            if preview:
                (preview / "edit.json").write_text(json.dumps({"frames": {"1": {"rotation": 90 * n}}}))
                (preview / "turns.json").write_text('{"1": "hand"}')
            s = self.go(station, 3600)
        self.assertEqual(self.doc(s, "edit.json")["frames"], {"1": {"rotation": 90}, "2": {"rotation": 180}})
        self.assertEqual(self.doc(s, "turns.json"), {"1": "hand", "2": "hand"})
        preview = Path(self.go(station, 600)["last_scan"])
        (preview / "edit.json").write_text('{"frames": {"1": {"rotation": 270}}}')
        for ways in ({"return_value": False}, {"side_effect": ValueError}):  # pushed on after the preview; not to be told: the frame is kept
            with mock.patch.object(scanner.editor8200i, "stands", **ways):
                s = self.go(station, 3600)
            self.assertIsNone(s["error"])
        self.assertEqual((len(self.doc(s)["frames"]), sorted(self.doc(s, "edit.json")["frames"])), (5, ["1", "2"]))

    @on_both
    def test_what_the_model_cannot_do_is_refused_in_its_words(self, station, key):
        name = station._driver.name
        for options, said in (({"dpi": 2400}, "2400 dpi"), ({"dpi": 7200, "exposure": 4.5}, f"Exposure 4.5: an {name} scans from 1 to 4.3 at 7200 dpi."),
                              ({"dpi": "1200"}, "The resolution must be one of 600, 1200"), ({"dpi": None}, "The resolution must be one of"),
                              ({"dpi": 1800}, f"1800 dpi: an {name} scans at 600, 1200, 3600, 7200.")):
            if key == "8200i" and options.get("dpi") in (1800, 7200):
                self.assertIsNone(station._frame_problem(options))
                continue
            with self.subTest(**options):
                s = self.go(station, **{"exposure": 1, **options})
                self.assertEqual(s["error"]["kind"], "refused")
                self.assertIn(said, s["error"]["text"])
        strip = f"An {name} takes no strip: push the holder to a frame, then Preview or Scan."
        for ask in (lambda: station.scan({"dpi": 300, "exposure": 1}), station.calibrate,
                    lambda: station.scan_frames({"name": "x", "exposures": [1]})):
            ask()
            self.assertEqual(wait(station)["error"], {"kind": "refused", "text": strip})
        station.eject()
        self.assertIn("pull it out", wait(station)["error"]["text"])
        station.release(1)
        told = []  # asked in the worker thread, which looks at the buttons between jobs: from here it could be Busy
        station._submit("stage", lambda: told.append(station._driver.stage()["stage"]))
        self.assertEqual((wait(station)["error"], told), (None, ["ready"]))

    @on_both
    def test_the_first_pass_that_fails_leaves_nothing(self, station, key):
        drv = station._driver
        self.prefs(infrared=False)
        for how, said, holder, stale in (("stopped", "Stopped. Preview or Scan again.", True, False),
                                         ("disk", f"The disk is full: the scan stopped. {scanner.ROOM}", True, False),
                                         ("home", "The carriage is home: Scan this frame again.", True, False),
                                         ("away", e.CONNECT, None, False)):
            with self.subTest(how):
                drv.fail(how)
                s = self.go(station)
                self.assertTrue(s["message"].endswith(said), s["message"])
                self.assertEqual((s["error"] is None, s["holder"], station._stale, s["inside"]), (how == "stopped", holder, stale, False))
                self.assertNotIn("Eject", s["message"])
                self.assertIsNone(s["last_scan"])
        station.prepare()  # it brings the carriage home
        self.assertIs(wait(station)["holder"], True)
        self.assertIsNone(self.go(station)["error"])
        drv.comes_home = False                         # a build, or a model, without the way home
        drv.fail("away")
        s = self.go(station)
        self.assertTrue(s["error"]["text"].endswith(e.SWITCH), s["error"])
        self.assertTrue(station._stale)
        station.prepare()
        self.assertEqual(wait(station)["error"], {"kind": "refused", "text": e.AWAY})
        drv.switch()
        station.prepare()
        self.assertIsNone(wait(station)["error"])
        self.assertEqual(self.go(station)["last_frames"], 2)   # the film goes on

    @on_both
    def test_a_later_pass_that_fails_keeps_the_frame(self, station, key):
        drv = station._driver
        self.go(station)                                       # a frame with everything
        for infrared, how, error in ((True, "home", "stopped"), (True, "stopped", None), (True, "away", "stopped"), (False, "home", "stopped")):
            with self.subTest(how, infrared=infrared):
                real, asked = drv.frame, []

                def frame(dpi, exposure=1, progress=None, infrared=False, **more):
                    asked.append((exposure, infrared))
                    if len(asked) == 2 and not fails_infrared:
                        drv.fail(how)
                    return real(dpi, exposure, progress, infrared, **more)

                fails_infrared = infrared
                drv.frame = frame
                if infrared:
                    drv.fail(how, infrared=True)
                s = self.go(station, colours=not infrared)
                del drv.frame
                self.assertEqual(s["error"] and s["error"]["kind"], error)
                entry, count = self.doc(s)["frames"][-1], s["last_frames"]
                self.assertEqual((len(self.doc(s, "cut.json")["windows"]), len(self.doc(s)["frames"])), (count, count))
                self.assertEqual(entry["infrared"], "missing")
                self.assertEqual(entry["passes"], [1])
                self.assertNotIn("infrared_from", entry)
                self.assertIn(f"Frame {count} is kept at 1200 dpi, exposure 1, without ", s["message"])
                self.assertIn("infrared.", s["message"])
                self.assertEqual("the OptiScan pass" in s["message"], not infrared)
                if error:
                    self.assertEqual(s["error"]["text"], s["message"])
                self.assertEqual(asked[-1][1], infrared)       # nothing more was asked for after it
                out = Path(s["last_scan"])
                self.assertEqual((out / "infrared.raw").stat().st_size * 3, (out / "pass.raw").stat().st_size)
                if how == "away":
                    station.prepare()
                    wait(station)
        s = self.go(station)
        self.assertEqual((s["error"], self.doc(s)["frames"][-1]["infrared_from"]), (None, "scan"))

    @on_both
    def test_an_exposure_that_could_not_be_measured_anew(self, station, key):
        """The preview was of another frame: the first pass shows it, and the quick pass after it fails."""
        self.prefs(infrared=False)
        self.go(station, 600)
        station._advice = {**station._advice, "advised": 1}
        real, asked = station._driver.frame, []

        def frame(dpi, *a, **more):
            asked.append(dpi)
            if len(asked) == 2:
                station._driver.fail("home")
            return real(dpi, *a, **more)
        station._driver.frame = frame
        s = self.go(station, exposure="auto")
        self.assertEqual((asked, self.doc(s)["frames"][0]["passes"]), ([1200, 600], [1]))
        self.assertIn("is kept at 1200 dpi, exposure 1, without the exposure of its own.", s["error"]["text"])

    @on_both
    def test_a_disk_that_fills_while_the_frame_is_stored(self, station, key):
        real = open

        def full(path, mode="r", *a, **k):
            if Path(path).name == "pass.raw" and "a" in mode:
                raise OSError(errno.ENOSPC, "No space left on device", str(path))
            return real(path, mode, *a, **k)
        with mock.patch("builtins.open", full):
            s = self.go(station)
        self.assertTrue(s["error"]["text"].endswith(scanner.ROOM), s["error"])
        self.assertEqual((s["error"]["kind"], s["holder"], station._stale), ("disk", True, False))

    @on_both
    def test_a_connection_that_breaks_in_a_pass(self, station, key):
        def lost(*a, **k):
            raise usb.core.USBError("Input/Output Error", None, errno.EIO)
        station._driver.frame = lost
        s = self.go(station)
        self.assertEqual((s["error"]["kind"], s["holder"], s["inside"], station._stale, s["by_hand"]), ("usb", None, False, True, True))
        self.assertNotIn("Eject", s["error"]["text"])

    @on_both
    def test_what_the_program_keeps_with_the_film_stays(self, station, key):
        """scan.json has the base of the film and what the film is from the editor (app/openscan.py): the next frame leaves
        them, and a preview of the film begun is shown by the same base."""
        self.prefs(infrared=False)
        s = self.go(station)
        path = Path(s["last_scan"]) / "scan.json"
        base = {"low": [500.0, 400.0, 300.0], "high": [42000.0, 21000.0, 9000.0], "frames": [1], "exposure": 1.2}
        path.write_text(json.dumps({**json.loads(path.read_text()), "film": "colour", "base": base}))
        s = self.go(station)
        kept = self.doc(s)
        self.assertEqual((kept["film"], kept["base"], len(kept["frames"])), ("colour", base, 2))
        s = self.go(station, 600)
        preview = Path(s["last_scan"])
        self.assertNotEqual(preview, path.parent)
        self.assertEqual(self.doc(s)["base"]["frames"], [1, preview.name])
        self.assertEqual(json.loads(path.read_text())["base"], self.doc(s)["base"])
        station.new_strip()
        self.assertNotIn("base", self.doc(self.go(station, 600)))   # no film begun: the preview is measured on its own

    @on_both
    def test_the_picture_of_the_pass(self, station, key):
        """The rows the driver gives as they come are kept for the page: of a colour pass, until the next one begins."""
        drv, seen = station._driver, []
        real = drv.frame

        def frame(dpi, exposure=1, progress=None, infrared=False, live=None, say=None):
            self.assertEqual(live is None, infrared)

            def along(part):
                progress(part)
                seen.append((station.snapshot()["hand_picture"], *station.hand_rows()))
            return real(dpi, exposure, along, infrared, live=live, say=say)
        drv.frame = frame
        self.assertEqual((station.snapshot()["hand_picture"], station.hand_rows()[2].shape), (None, (0, 0, 3)))
        s = self.go(station, 600, mirror=True)
        about, rows = s["hand_picture"], station.hand_rows()[2]
        self.assertEqual((about["of_rows"], about["width"]), drv.live_shape(600))
        self.assertEqual((about["dpi"], about["exposure"], about["rows"], about["mirror"]), (600, 1, about["of_rows"], True))
        self.assertEqual(rows.shape, (about["rows"], about["width"], 3))
        self.assertGreater(int(np.median(rows[..., 0])), 1000)
        half = seen[9]
        self.assertTrue(0 < half[0]["rows"] < about["rows"])
        np.testing.assert_array_equal(half[3], rows[: half[0]["rows"]])
        picture, first, more = station.hand_rows(about["id"], 100)
        self.assertEqual((picture.id, first, len(more)), (about["id"], 100, about["rows"] - 100))
        self.assertEqual(station.hand_rows(1, 100)[1], 0)      # of a picture that is gone: the one there is, from its first row
        time.sleep(0.002)
        again = self.go(station)["hand_picture"]
        self.assertEqual((again["dpi"], again["id"] > about["id"]), (1200, True))
        station.new_strip()
        self.assertIsNone(station.snapshot()["hand_picture"])

    @on_both
    def test_a_stop_that_has_to_wait_says_so(self, station, key):
        drv, seen = station._driver, []
        real = drv.frame

        def frame(dpi, exposure=1, progress=None, infrared=False, live=None, say=None):
            def along(part):
                progress(part)
                if part == 0.5:
                    say(driver8200i.STOPPING)
                seen.append(station.snapshot())
            return real(dpi, exposure, along, infrared, live=live, say=say)
        drv.frame = frame
        self.prefs(infrared=False)
        self.go(station)
        texts = [s["activity"]["text"] for s in seen]
        self.assertEqual(texts[8], "Frame at 1200 dpi, exposure 1: 45 %")
        self.assertEqual(set(texts[9:]), {driver8200i.STOPPING})
        self.assertEqual(seen[9]["message"], driver8200i.STOPPING + ".")
        self.go(station, 600)
        self.assertEqual(seen[20]["activity"]["text"], "Preview of the frame: 5 %")   # that Stop is over

    @on_both
    def test_what_no_recording_has_is_told_once(self, station, key):
        drv = station._driver
        real = drv.frame
        drv.frame = lambda dpi, *a, **more: {**real(dpi, *a, **more), "not_recorded": f"{dpi} dpi" if dpi == 3600 else ""}
        self.prefs(infrared=False)
        s = self.go(station)
        self.assertEqual((s["notes"], "not_recorded" in self.doc(s)["frames"][0]), ([], False))
        s = self.go(station, 3600)
        note = f"No recording of an {drv.name} has this yet: 3600 dpi. Look at the picture closely."
        self.assertEqual((s["error"], s["notes"], self.doc(s)["frames"][0]["not_recorded"]), (None, [note], "3600 dpi"))
        self.assertTrue(s["message"].endswith(note))
        s = self.go(station, 3600)
        self.assertEqual((s["notes"], self.doc(s)["frames"][1]["not_recorded"]), ([], "3600 dpi"))

    @on_both
    def test_the_buttons_on_the_scanner(self, station, key):
        self.assertEqual(station.snapshot()["button"], {"serial": 0, "byte": None, "name": None})
        presses = [0x40, 0x08]
        station._driver.button = lambda timeout_ms=200: presses.pop(0) if presses else None
        for name, message in (("intelliscan", "Button: IntelliScan."), ("quickscan", "Button: QuickScan.")):
            station._heard = True
            station._listen()
            s = station.snapshot()
            self.assertEqual((s["button"]["name"], s["message"]), (name, message))
            self.assertNotIn("action", s["button"])  # what a press does is the page's: Settings, Scanner buttons


class TheModelOfAStation(unittest.TestCase):
    def test_what_says_it(self):
        for of, told in ((SimpleNamespace(), models.OF135), (SimpleNamespace(_driver=None), models.OF135),
                         (SimpleNamespace(_driver=mock.MagicMock()), models.OF135),
                         (SimpleNamespace(_driver=SimpleNamespace(io=SimpleNamespace(model=models.OF135I))), models.OF135I)):
            self.assertIs(joins.station_model(of), told)


if __name__ == "__main__":
    unittest.main()
