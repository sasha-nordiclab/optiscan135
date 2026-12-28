"""The editor's whole round on an OpticFilm 135i: a real Station (app/scanning/scanner.py) with the driver it makes on Connect
(optiscan/plustek/model135i/driver135i.py) over the made-up scanner of tests/models/test_driver135i.py, and over the simulated one of
app/scanning/simulated.py. No real scanner is needed; what ran on one: docs/plan.md, item 3."""

import errno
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

from app.scanning import framesjob, scanner, simulated
from optiscan.film import frames
from optiscan.plustek import driver, models
from optiscan.plustek.chip import moves, session
from optiscan.plustek.model135i.driver135i import Driver135i
from optiscan.plustek.sequences import framescan
from tests.editor.test_scanner import wait
from tests.helpers.locked import locked
from tests.models.test_driver135i import DEEP, FIRST, SLOT, Unit

PREVIEW = {"dpi": 300, "exposure": 1, "mirror": False}


class Rounds(unittest.TestCase):
    steps = ""  # a usual build: what models.PROVEN lets through

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        for patch in (mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: self.steps}),
                      mock.patch.object(scanner, "LISTEN_SECONDS", 0.01)):
            patch.start()
            self.addCleanup(patch.stop)

    def station(self, io):
        def make(report):
            def told(event):
                if event["event"] != "data":
                    self.events.append((event["step"], event["event"]))
                report(event)

            d = driver.Driver(report=told, open_io=lambda: io, app_running=lambda: False, sleep=io.sleep, clock=io.clock)
            d.eject_button = True
            # the log of a strip left open stays open with it, and Windows would not remove its folder
            self.addCleanup(lambda: getattr(d, "_log", None) and d._log.close())
            return d

        self.events = []
        station = scanner.Station(make, self.folder)
        # its thread outlives the test: a holder left in the strip would be brought home when a later test makes that wait
        # short, by all such stations at once, and the step of the moves (moves.chosen) is one for the whole process
        self.addCleanup(setattr, station, "_strip_since", None)
        return station

    def does_as_told(self, io):
        """The person: once asked for the holder, takes it out of the slot if it stands there, and pushes it in."""
        if self.events[-1:] == [("load", "waiting")]:
            io.take() if io.holder else io.push()

    def connected(self, holder=None):
        """A station and its scanner with the holder loaded."""
        io = Unit(holder)
        station = self.station(io)
        io.hand = self.does_as_told
        station.prepare()
        self.said(wait(station), "Ready.")
        return io, station

    def until(self, true, seconds=20):
        end = time.time() + seconds
        while not true():
            self.assertLess(time.time(), end, "it did not come to it")
            time.sleep(0.005)

    def said(self, s, message):
        self.assertEqual((s["error"], s["message"]), (None, message))
        return s

    def preview(self, station):
        station.scan(PREVIEW)
        s = wait(station)
        self.assertIsNone(s["error"])
        return s

    def home(self, station):
        """The holder home from where a strip was left, as after ten minutes without a scan."""
        station._submit("home", station._strip_home)
        self.said(wait(station), "Holder home.")

    def stage(self, station):
        """The driver's word on the scanner, asked in the worker thread: that one looks at the buttons between jobs, and
        the driver refuses a call from another thread meanwhile (Busy)."""
        told = []
        station._submit("stage", lambda: told.append(station._driver.stage()["stage"]))
        self.assertIsNone(wait(station)["error"])
        return told[0]

    def frames(self, station, *numbers, exposure=1, name=None):
        name = name or Path(station.snapshot()["last_scan"]).name
        station.scan_frames({"name": name, "exposures": [exposure * (n in numbers) for n in range(1, 7)], "mirror": False})
        return wait(station)


class Round(Rounds):
    def test_a_strip_and_the_next_one(self):
        """Connect, Preview, a frame, Preview again, a frame, Stop, a frame, Eject, the next holder."""
        io, station = self.connected()
        self.assertIsInstance(station._driver, Driver135i)
        self.assertEqual(self.events[:2] + self.events[-3:],
                         [("start", "begin"), ("start", "done"), ("load", "waiting"), ("load", "begin"), ("load", "done")])
        self.assertEqual([m[0] for m in io.log], ["in", "home"])
        s = self.preview(station)
        self.assertIn("the holder waits at the far end", s["message"])
        first = Path(s["last_scan"]).name

        s = self.frames(station, 5)
        self.assertIsNone(s["error"])
        self.assertEqual([f["number"] for f in json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]], [5])
        self.assertTrue(station._strip_open())
        self.assertEqual(io.calibrations, 1)

        io.log.clear()
        self.preview(station)                            # the holder home first, then a run of passes of its own
        self.assertEqual([(m[0], m[1]) for m in io.log], [("pass", round(io.passes[-2]["place"])), ("pass", 0)])
        self.assertEqual(io.calibrations, 2)
        s = self.frames(station, 6, 5, name=first)       # 6 and 5 on the way back
        self.assertIsNone(s["error"])
        done = json.loads((Path(s["last_scan"]) / "scan.json").read_text())
        self.assertEqual(([f["number"] for f in done["frames"]], done["of"]), ([5, 6], first))

        self.frames_stopped(io, station, 1)
        self.assertEqual(self.stage(station), "after_pass")
        s = self.frames(station, 1, name=first)          # from the home sensor
        self.assertIsNone(s["error"])
        self.assertEqual(io.calibrations, 3)

        station.eject()
        s = wait(station)
        self.assertEqual((s["error"], s["holder"], io.where()), (None, False, SLOT))
        self.assertEqual(self.events[-2:], [("quit", "begin"), ("quit", "done")])
        io.take()
        io.push()
        self.until(lambda: station.snapshot()["holder"])
        self.said(wait(station), "Ready.")
        self.preview(station)
        self.assertEqual(io.calibrations, 4)
        station.release(5)
        self.assertEqual((io.where(), station.snapshot()["holder"]), (SLOT, False))

    def frames_stopped(self, io, station, number):
        """A scan of frame `number` with Stop pressed at its first line."""
        def stop(io):
            io.at_pass = None
            station.cancel()

        io.at_pass = stop
        s = self.frames(station, number)
        self.assertEqual((s["error"], s["message"]), (None, "Stopped. The holder is inside: Preview or Scan again, or Eject."))
        self.assertEqual(io.status() & 0x09, 0x08)
        return s

    def test_every_pass_forward_when_the_person_says_so(self):
        """Settings, General, Passes of the frames: Forward only. The same frames as ever, and none on the way back."""
        colour = lambda s: [p for p in json.loads((Path(s["last_scan"]) / "passes.json").read_text())["passes"] if not p.get("crossing")]
        for order, back in (("both", True), ("forward", False)):
            (self.folder / scanner.PREFS_FILE).write_text(json.dumps({"passorder": order, "infrared_mode": "separate", "infrared_dpi": 1800}))
            io, station = self.connected()
            self.preview(station)
            s = self.frames(station, 5, 6)
            self.assertIsNone(s["error"])
            self.assertEqual([bool(p.get("reverse")) for p in colour(s)], [back, back], order)
            self.assertEqual([f["number"] for f in json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]], [5, 6])
            self.assertFalse(any(framesjob.NOT_FORWARD in line for line in s["log"]), s["log"])
            self.assertTrue(station._strip_open())
            self.home(station)

    def test_the_step_of_the_moves_is_the_persons(self):
        """Settings, General, Motor steps: the vendor's half steps, or eighth steps when the person chose them. Reg 0xa0
        says it before every pass, whatever an earlier job left there, and a change holds from the next job on."""
        before = moves.select, moves.percent, moves.written
        io, station = self.connected()
        for kept, fast in (({}, moves.HALF), ({"motorstep": "fine"}, moves.EIGHTH), ({"motorstep": "vendor"}, moves.HALF)):
            with self.subTest(kept):
                (self.folder / scanner.PREFS_FILE).write_text(json.dumps(kept))
                seen, held = [], io.at_pass
                io.at_pass = lambda io: seen.append((io.regs[0xA0] >> 3, io.regs[0xAE] << 8 | io.regs[0xAF]))
                self.preview(station)                    # the second and the third: home first, the strip is open
                self.assertIsNone(self.frames(station, 5)["error"])
                io.at_pass = held
                self.assertGreaterEqual(len(seen), 2)
                self.assertEqual(set(seen), {(fast, 1023 if fast == moves.EIGHTH else 255)})
        self.home(station)
        self.assertEqual(io.regs[0xA0], 0x09)
        self.assertEqual((moves.select, moves.percent, moves.written), before)

    def test_there_and_back_when_forward_only_does_not_fit(self):
        (self.folder / scanner.PREFS_FILE).write_text(json.dumps({"passorder": "forward"}))
        io, station = self.connected()
        self.preview(station)
        with mock.patch.object(framescan, "forward_fits", return_value=False):
            s = self.frames(station, 6)
        self.assertIsNone(s["error"])
        passes = json.loads((Path(s["last_scan"]) / "passes.json").read_text())["passes"]
        self.assertTrue(any(p.get("reverse") and not p.get("crossing") for p in passes))
        self.assertIn(framesjob.NOT_FORWARD, json.dumps(s, default=str))
        with mock.patch.object(framescan, "within_the_pass", return_value=False):  # past the end of the pass: the run would refuse it
            s = self.frames(station, 6)
        self.assertIsNone(s["error"])
        self.assertIn(framesjob.NOT_FORWARD, json.dumps(s, default=str))

    def test_the_frames_previewed_at_their_exposures(self):
        io, station = self.connected()
        name = Path(self.preview(station)["last_scan"]).name
        for at_home in (False, True):                    # from where the strip waits, and from the home sensor
            if at_home:
                self.home(station)
            with self.subTest(at_home=at_home):
                station.scan_frames({"name": name, "exposures": [0, 1, 0, 0, 0, 3], "mirror": False, "preview": True})
                s = wait(station)
                self.assertIsNone(s["error"])
                done = json.loads((Path(s["last_scan"]) / "scan.json").read_text())
                self.assertEqual((done["dpi"], [f["number"] for f in done["frames"] if "passes" in f]), (300, [2, 6]))
                made = json.loads((Path(s["last_scan"]) / "passes.json").read_text())["passes"]
                made = {p["frame"]: (p["exposure"], p.get("asked")) for p in made if not p.get("crossing")}
                self.assertEqual(made, {1: (1.5, 1), 2: (3, None)})     # 1 is faster than the holder goes at 300 dpi
                self.assertEqual({p["lperiod"] for p in io.passes if p["lines"] > framescan.HOME_LINES}, {20992, 42000})
                # the scan names the exposure made, not the one asked for, and the person is told
                self.assertEqual({f["number"]: (f["exposure"], f["passes"]) for f in done["frames"] if "passes" in f}, {2: (1.5, [1.5]), 6: (3, [3])})
                self.assertEqual((len(s["notes"]), done["notes"]), (1, s["notes"]))
                self.assertIn("keeps up from exposure 1.5 on", s["message"])

    def test_the_holder_brought_home_after_the_wait(self):
        io, station = self.connected()
        name = Path(self.preview(station)["last_scan"]).name
        with mock.patch.object(scanner, "STRIP_WAIT_SECONDS", 0):
            self.until(lambda: not station._strip_open())
        wait(station)
        self.assertEqual(io.status() & 0x09, 0x08)
        self.assertIsNone(self.frames(station, 1, name=name)["error"])

    def test_the_program_opened_again_with_the_holder_inside(self):
        io, station = self.connected()
        self.preview(station)
        self.home(station)
        station._driver.close()
        station = self.station(io)
        station.prepare()
        self.said(wait(station), "Ready.")
        self.preview(station)
        self.assertEqual(io.calibrations, 2)

    def test_eject_pressed_on_the_scanner_during_a_pass(self):
        for byte in sorted(driver.EJECT_BYTES):
            with self.subTest("%02x" % byte):
                io, station = self.connected()

                def press(io):
                    io.at_pass = None
                    io.bytes.append(byte)

                io.at_pass = press
                station.scan(PREVIEW)
                s = wait(station)
                self.assertEqual((s["error"], s["holder"], io.where()), (None, False, SLOT))
                self.assertTrue(50 <= io.stopped_at < 100, io.stopped_at)

    def test_with_the_infrared_light(self):
        from optiscan.picture import infrared

        (self.folder / scanner.PREFS_FILE).write_text(json.dumps({"infrared_mode": "separate", "infrared_dpi": 1800}))
        io, station = self.connected()
        self.preview(station)
        from app.scanning import framesjob
        with mock.patch.object(framesjob, "infrared_place", wraps=framesjob.infrared_place) as placed:
            s = self.frames(station, 6)
        self.assertEqual(placed.call_args.args[4], {1: False})  # one exposure on the way back, the infrared forward
        self.assertIsNone(s["error"])
        self.assertEqual([p["infrared"] for p in io.passes][-2:], [False, True])
        stored = infrared.stored(Path(s["last_scan"]), 5184, 36219)
        self.assertEqual(int(stored[33000, 2500]), 52000)


class WithInfrared(Rounds):
    """The infrared pass of its own, which a 135i makes when the person has said nothing (scanner.INFRARED_135I)."""

    def prefs(self, **said):
        (self.folder / scanner.PREFS_FILE).write_text(json.dumps(said))

    def scanned(self, station, *numbers, **options):
        """A scan of the frames `numbers` of the last preview: (the snapshot, scan.json)."""
        station.scan_frames({"name": self.name, "exposures": [int(n in numbers) for n in range(1, 7)], "mirror": False, **options})
        s = wait(station)
        self.assertIsNone(s["error"])
        return s, json.loads((Path(s["last_scan"]) / "scan.json").read_text())

    @staticmethod
    def infrared_dpi(s):
        """The lines per inch of the infrared pass of the last scan."""
        passes = json.loads((Path(s["last_scan"]) / "passes.json").read_text())["passes"]
        return next(p["dpi"] for p in passes if p.get("infrared"))

    def previewed(self, station):
        self.name = Path(self.preview(station)["last_scan"]).name

    def test_taken_unless_it_is_switched_off(self):
        io, station = self.connected()
        self.previewed(station)
        s, about = self.scanned(station, 5)
        self.assertEqual((io.passes[-1]["infrared"], self.infrared_dpi(s), s["notes"], "notes" in about), (True, 1800, [], False))
        self.assertTrue((Path(s["last_scan"]) / "infrared.raw").exists())
        self.prefs(infrared=False)
        s, about = self.scanned(station, 4)
        self.assertEqual((io.passes[-1]["infrared"], s["message"]), (False, "Scan done. The holder waits where it stopped for the next scan."))

    def test_switched_on_after_the_preview(self):
        """The run of the preview took no white lines of that light: the frames are scanned without it, and it is said why
        and what to do; after the next preview they have it."""
        self.prefs(infrared=False)
        io, station = self.connected()
        self.previewed(station)
        self.prefs()
        s, about = self.scanned(station, 6)
        self.assertEqual((s["notes"], about["notes"]), ([scanner.NO_WHITE], [scanner.NO_WHITE]))
        self.assertTrue(s["message"].startswith("Scan done.") and s["message"].endswith(scanner.NO_WHITE))
        self.assertFalse(any(p["infrared"] for p in io.passes))
        self.previewed(station)
        s, about = self.scanned(station, 6)
        self.assertEqual((s["notes"], io.passes[-1]["infrared"]), ([], True))

    def test_the_way_the_editor_has_not(self):
        self.prefs(infrared_mode="toggle")
        io, station = self.connected()
        self.previewed(station)
        s, about = self.scanned(station, 6)
        self.assertEqual((s["notes"], about["notes"]), ([scanner.NO_TOGGLE], [scanner.NO_TOGGLE]))
        self.assertFalse(any(p["infrared"] for p in io.passes))

    def test_at_half_resolution(self):
        from optiscan.picture import infrared

        io, station = self.connected()
        self.previewed(station)
        s, about = self.scanned(station, 6, half=True)
        self.assertEqual((about["dpi"], io.passes[-1]["infrared"], self.infrared_dpi(s)), (1800, True, 1800))
        stored = infrared.stored(Path(s["last_scan"]), 5184, session.pass_lines(1800))
        self.assertEqual(int(stored[16500, 2500]), 52000)

    def test_the_choice_stands_after_every_connect(self):
        io, station = self.connected()
        self.assertTrue(station._driver.infrared_separate)
        station._stale = True
        station.prepare()
        self.said(wait(station), "Ready.")
        self.assertTrue(io.closed and station._driver.infrared_separate)

    def test_the_pairs_of_infrared_lines_lie_on_those_of_the_picture(self):
        """halve_infrared: line y at 1800 dpi is the mean of what lies on lines 2y and 2y + 1 of the colour part, also
        where the infrared lies an odd number of lines late."""
        from app.scanning import framesjob

        lines = np.arange(100, 111, dtype="<u2")[:, None] * np.ones((1, 8), "<u2")
        path = self.folder / (framesjob.INFRARED_PART % 1)
        for late in (0, 3, -3):
            lines.astype("<u2").tofile(path)
            told = {1: late}
            framesjob.halve_infrared(self.folder, 2, 8, told)   # frame 2 has none
            got = np.fromfile(path, "<u2").reshape(-1, 8)[:, 0]
            at = np.clip(np.arange(12) + late, 0, 10) + 100
            self.assertEqual((list(got), told), ([int(np.rint((a + b) / 2)) for a, b in at.reshape(-1, 2)], {1: 0}))


class TheHolder(Rounds):
    """What the person is asked to do with the holder, and what follows."""

    def test_asked_for(self):
        io, station = Unit(), None
        station, asked, go = self.station(io), threading.Event(), threading.Event()

        def hand(io):
            if self.events[-1:] == [("load", "waiting")]:
                asked.set()
                go.wait(20)
                io.bytes.append(0x40) if not io.holder and 0x40 not in seen else io.push()
                seen.append(0x40)                        # a button first: it is no push

        seen, io.hand = [], hand
        station.prepare()
        self.assertTrue(asked.wait(20))
        s = station.snapshot()
        self.assertEqual((s["busy"], s["activity"]["stage"], s["message"]), ("prepare", "loading", "Push the holder in until it stops (120 s)."))
        self.assertEqual(s["activity"]["text"], "Push the holder in until it stops (120 s)")
        self.assertEqual(io.log, [])
        go.set()
        self.said(wait(station), "Ready.")

    def test_not_pushed_in_and_cancelled(self):
        io = Unit()
        station = self.station(io)
        station.prepare()
        s = wait(station)
        self.assertEqual(s["error"], {"kind": "refused", "text": "No holder pushed in. Press Connect again."})
        io.hand = lambda io: self.events[-1:] == [("load", "waiting")] and station.cancel()
        station.prepare()
        self.said(wait(station), "Cancelled.")
        io.hand = self.does_as_told
        station.prepare()
        self.said(wait(station), "Ready.")

    def test_at_the_slot_when_the_scanner_was_switched_on(self):
        io, station = self.connected(SLOT)                # Connect: out by an inch, taken out and pushed in
        self.assertEqual([m[0] for m in io.log], ["out", "in", "home"])
        io = Unit(SLOT)                                   # and Eject
        station = self.station(io)
        station.eject()
        self.said(wait(station), "Holder out. Connect loads it again.")
        io.hand = self.does_as_told
        station.prepare()
        self.said(wait(station), "Ready.")

    def test_deep_inside_when_the_scanner_was_switched_on(self):
        io = Unit(DEEP)
        station = self.station(io)
        station.prepare()
        s = wait(station)
        self.assertIn("press Eject until it is out", s["error"]["text"])
        self.out_by_inches(io, station)

    def out_by_inches(self, io, station):
        """Eject pressed until the holder can be taken out, then Connect."""
        for _ in range(4):
            if io.where() <= SLOT:
                break
            station.eject()
            self.assertIsNone(wait(station)["error"])
        self.assertEqual(io.where(), SLOT)
        io.take()
        station.eject()
        self.said(wait(station), "Holder out. Connect loads it again.")
        self.assertFalse(station._inside)
        io.hand = self.does_as_told
        station.prepare()
        self.said(wait(station), "Ready.")

    def test_the_rollers_miss(self):
        io = Unit()
        io.slips, station = 1, self.station(io)
        io.hand = self.does_as_told
        station.prepare()
        self.assertIn("press Connect again", wait(station)["error"]["text"])
        station.prepare()
        self.said(wait(station), "Ready.")

    def test_a_scanner_that_sends_no_byte_for_a_holder(self):
        io, station = self.connected()
        io.tells = False
        station.eject()
        wait(station)
        io.take()
        time.sleep(0.1)                                    # the station looks at the sensor between jobs
        io.push()
        self.until(lambda: station.snapshot()["holder"])
        self.said(wait(station), "Ready.")

    def test_the_text_says_to_take_it_out_first(self):
        io = Unit(SLOT)
        station, shown = self.station(io), []
        io.hand = lambda io: self.events[-1:] == [("load", "waiting")] and shown.append(station.snapshot()["message"])
        station.prepare()
        wait(station)
        self.assertIn("take it out and push it in again", shown[0])


class Stopping(Rounds):
    def texts(self, station) -> list:
        """What the activity says from now on, (stage, text)."""
        shown, real = [], station._stage

        def stage(*a, **more):
            real(*a, **more)
            now = station.snapshot()["activity"]
            shown.append((now["stage"], now["text"]))
        station._stage = stage
        return shown

    def test_a_pass_on_its_way_home_is_not_ended(self):
        """A preview backward from the far end ends at the home sensor: Stop is answered there, and until then it is said."""
        io, station = self.connected()
        self.preview(station)
        shown = self.texts(station)
        asked = []

        def stop(io):
            if io.passes[-1]["reverse"]:
                io.at_pass = None
                station.cancel()
                asked.append(station.snapshot()["stopping"])

        io.at_pass = stop
        station.scan(PREVIEW)
        s = wait(station)
        self.assertEqual((s["error"], s["message"], s["stopping"]), (None, "Stopped. The holder is inside: Preview or Scan again, or Eject.", False))
        self.assertEqual(asked, [True])
        self.assertIn(("pass", scanner.HOME_FIRST), shown)
        self.assertEqual({text for stage, text in shown[shown.index(("pass", scanner.HOME_FIRST)):] if stage == "pass"}, {scanner.HOME_FIRST})
        self.assertIsNone(self.preview(station)["error"])
        self.assertNotEqual(shown[-1][1], scanner.HOME_FIRST)       # that Stop is over


class AFault(Rounds):
    def test_a_usb_error_in_a_frame(self):
        io, station = self.connected()
        self.preview(station)
        io.fails = (2, 3000, usb.core.USBError("Input/Output Error", None, errno.EIO))  # in the second pass from now
        s = self.frames(station, 6, 5)
        self.assertEqual(s["error"]["kind"], "usb")
        self.assertIn(scanner.WAY_OUT, s["error"]["text"])
        self.assertIn("Frame 6 kept", s["error"]["text"])
        self.assertTrue(s["holder"] and station._inside and station._stale)
        self.assertNotIn(("scan", "develop"), self.events[self.events.index(("scan", "done")) + 1:])
        self.assertTrue((Path(s["last_scan"]) / "pass.raw").exists())

        io.switched()                                      # the way out that is told: off, on, then Eject
        station.eject()
        self.assertIn("Still inside?", wait(station)["message"])
        self.assertTrue(station._inside)
        while io.where() > SLOT:
            station.eject()
            self.assertIsNone(wait(station)["error"])
        io.take()
        station.eject()
        self.said(wait(station), "Holder out. Connect loads it again.")
        io.hand = self.does_as_told
        station.prepare()
        self.said(wait(station), "Ready.")


class AFaultInAnEarlierBuild(Rounds):
    steps = FIRST

    @locked
    def test_the_way_out_without_the_step_that_brings_a_holder_out(self):
        """Off and on, such a build leaves a holder where it is: the advice says who gets it out."""
        io, station = self.connected()
        self.preview(station)
        io.fails = (1, 3000, usb.core.USBError("Input/Output Error", None, errno.EIO))
        s = self.frames(station, 6)
        self.assertIn(scanner.WAY_OUT_BY_HAND, s["error"]["text"])
        self.assertNotIn(scanner.WAY_OUT, s["error"]["text"])
        self.assertTrue(s["inside"])


class WithTheFirstSteps(Rounds):
    """A build that is not allowed "again", "reload" and "out" says what to do instead, and that works."""

    steps = FIRST

    @locked
    def test_the_way_round(self):
        io, station = self.connected()
        self.preview(station)
        self.home(station)
        station.scan(PREVIEW)
        s = wait(station)
        self.assertIn("Eject, press Connect, then push the holder in again", s["error"]["text"])
        self.assertEqual(io.calibrations, 1)
        station.eject()
        self.assertIsNone(wait(station)["error"])
        io.take()
        io.push()
        self.until(lambda: station.snapshot()["error"])
        s = wait(station)
        self.assertIn("press Connect, then push it in", s["error"]["text"])
        io.take()
        station.prepare()
        self.said(wait(station), "Ready.")
        self.preview(station)
        self.assertEqual(io.calibrations, 2)

    @locked
    def test_a_holder_in_it_when_it_was_switched_on(self):
        io = Unit(SLOT)
        station = self.station(io)
        for press in (station.prepare, station.eject):
            press()
            self.assertIn("take it out if it stands at the slot", wait(station)["error"]["text"])
        self.assertEqual(io.log, [])

    @locked
    def test_what_is_said_after_the_eject(self):
        io, station = self.connected()
        self.preview(station)
        station.eject()
        self.assertEqual(wait(station)["message"], "Holder out. Press Connect, then push the holder in.")
        sent = len(io.log)
        station.eject()                                    # pressed once more: it is out, and nothing is sent
        self.said(wait(station), "Holder out. Press Connect, then push the holder in.")
        self.assertEqual(len(io.log), sent)


class Simulated(Rounds):
    """The scanner played by files (app/scanning/simulated.py, SimulatedDriver135i): what the page is looked at with."""

    steps = ""                                             # nothing is sent, so nothing has to be allowed

    @staticmethod
    def stored(path, dpi, *numbers):
        """A pass of the strip at `dpi`, film in the frames `numbers` with one dark speck in the middle of each, every
        colour at the line its sensor sees it."""
        a = np.memmap(path, "<u2", "w+", shape=(session.pass_lines(dpi), 5184, 3))
        for n in numbers:
            y0, y1 = (y * dpi // 3600 for y in frames.WINDOWS[n - 1])
            for c, late in enumerate(frames.shift(dpi)):
                a[y0 + late:y1 + late, slice(*frames.ACROSS), c] = (24000, 18000, 12000)[c]
                a[(y0 + y1) // 2 + late: (y0 + y1) // 2 + late + 120, 2440:2560, c] = 5000
        a.flush()
        return path

    def test_a_round_with_infrared(self):
        from optiscan.picture import infrared

        (self.folder / "scans").mkdir()
        (self.folder / "scans" / scanner.PREFS_FILE).write_text(json.dumps({"infrared_mode": "separate", "infrared_dpi": 1800}))
        whole, preview = self.stored(self.folder / "whole.raw", 3600, 6), self.stored(self.folder / "preview.raw", 300, 1, 2, 3, 4, 5, 6)
        station = scanner.Station(lambda report: simulated.SimulatedDriver135i(whole, report, 0.1, 0.2, preview), self.folder / "scans")
        station.prepare()
        self.said(wait(station), "Ready.")
        self.assertTrue(scanner.infrared_choice(self.folder, station.snapshot()["model"])["offered"])
        self.assertIn("Preview done", self.preview(station)["message"])
        s = self.frames(station, 6)
        self.assertIsNone(s["error"])
        y0, y1 = frames.WINDOWS[5]
        stored = infrared.stored(Path(s["last_scan"]), 5184, 36219)
        self.assertEqual(int(stored[y0 + 1000, 2500]), 52000)
        picture = np.memmap(Path(s["last_scan"]) / "pass.raw", "<u2", "r").reshape(-1, 5184, 3)[:, 2500, :]
        of_infrared = np.flatnonzero(stored[:, 2500] == 20000)
        for c, late in enumerate(frames.shift()):          # the speck lies where the picture has it, but for the lines of
            # tests/models/test_driver135i.py, test_the_infrared_on_the_lines_of_the_picture
            speck = np.flatnonzero(picture[y0 + 500:y1 - 500, c] == 5000) + y0 + 500 - late
            self.assertLessEqual(abs(int(speck.mean()) - int(of_infrared.mean())), 13)
        station.eject()
        self.assertIsNone(wait(station)["error"])
        self.until(lambda: station.snapshot()["holder"])   # the next one, pushed in a moment later
        self.said(wait(station), "Ready.")

    def test_a_frame_at_7200_in_a_build_for_its_trial(self):
        """Ultra on a 135i (the step "ultra-frames"): the page is offered 7200, and the holder that waits at the far end
        after the preview comes home first, the frames being a run of their own from the home sensor."""
        whole, preview = self.stored(self.folder / "whole.raw", 3600, 6), self.stored(self.folder / "preview.raw", 300, 1, 2, 3, 4, 5, 6)
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: "ultra-frames"}):
            station = scanner.Station(lambda report: simulated.SimulatedDriver135i(whole, report, 0.1, 0.2, preview), self.folder / "scans")
            station.prepare()
            self.said(wait(station), "Ready.")
            self.assertEqual(station.snapshot()["limits"]["dpis"], [1800, 3600, 7200])
            name = Path(self.preview(station)["last_scan"]).name
            self.assertTrue(station._driver.strip_open)
            station.scan_frames({"name": name, "exposures": [0, 0, 0, 0, 0, 1], "mirror": False, "ultra": True})
            s = wait(station)
            self.assertIsNone(s["error"])
            self.assertIn("ultra resolution", s["message"])
            self.assertFalse(station._driver.strip_open)   # home, and nothing left open
            about = json.loads((Path(s["last_scan"]) / "pass.json").read_text())
            self.assertEqual((about["line_pixels"], about["dpi"]), (10368, 7200))

    def test_it_refuses_what_the_driver_refuses(self):
        d = simulated.SimulatedDriver135i(self.stored(self.folder / "whole.raw", 300, 1), seconds=0.01, load_seconds=0.01)
        d.connect()
        d.start()
        told = []
        d._report = lambda e: told.append(e.get("text"))
        d.load(1)
        self.assertEqual(told[0], "Push the holder in until it stops")
        p = {"first_line": 300, "at_line": 300, "lines": 20, "exposure": 1}
        for call in (lambda: d.scan(self.folder / "s"), lambda: d.scan_frames(self.folder / "f", [p], dpi=7200, sensor_speed=1),
                     lambda: d.scan_frames(self.folder / "f", [{**p, "infrared": True, "dpi": 1800}], sensor_speed=1)):
            with self.assertRaises(driver.Refused):
                call()
        passes = [{**p, "exposure": 12}]
        self.assertEqual(len(d.scan_frames(self.folder / "f", passes, sensor_speed=1)["notes"]), 1)
        self.assertEqual(passes[0]["exposure"], 8)
        self.assertEqual(d.limits(), {"dpis": [1800, 3600], "longest_exposure": 8, "whole_pass": False})


class ForThePage(Rounds):
    def test_what_it_can_be_asked_for(self):
        _, station = self.connected()
        self.assertEqual(station.snapshot()["limits"], {"dpis": [1800, 3600], "longest_exposure": 8, "whole_pass": False})
        name = Path(self.preview(station)["last_scan"]).name
        passes = len(station._driver.io.passes)
        for ask, said in ((lambda: station.scan({"dpi": 3600, "exposure": 1}), "An OpticFilm 135i makes no pass over the whole holder"),
                          (lambda: station.scan({"dpi": 7200, "exposure": 1, "ultra": True}), "makes no pass over the whole holder"),
                          (station.calibrate, "calibrate from an open scan instead"),
                          (lambda: station.scan_frames({"name": name, "exposures": [1] * 6, "ultra": True}),
                           "An OpticFilm 135i makes no scan at 7200 dpi: choose 1800 or 3600."),
                          (lambda: station.scan_frames({"name": name, "exposures": [9] * 6}), "a number from 1 to 8")):
            ask()
            s = wait(station)
            self.assertEqual(s["error"]["kind"], "refused")
            self.assertIn(said, s["error"]["text"])
        self.assertEqual(len(station._driver.io.passes), passes)

    def test_no_exposure_above_its_longest_is_planned(self):
        """The plan of a preview: by the model that made it, and by the scanner that is to scan (Driver.limits)."""
        from optiscan.film import meter

        _, station = self.connected()
        folder = Path(self.preview(station)["last_scan"])
        long = {"exposure": 2, "limits": [2, 5, 11.5], "sweep": [2, 5, 11.5]}
        with mock.patch.object(meter, "frame_plan", return_value=long):
            plan = station.plan(folder)
            self.assertEqual(plan["longest_exposure"], 8)
            self.assertEqual({(f["advised"], tuple(f["limits"]), tuple(f["sweep"])) for f in plan["frames"]}, {(2, (2, 5, 8), (2, 5, 8))})
            self.assertEqual(plan["not_measured"], ["well"])
            f = plan["frames"][0]
            self.assertEqual(f["seconds"], round(f["lines"] * meter.seconds_per_line(models.OF135I), 1))
            station._connected, station._plan = False, None         # a stored preview of a 135i
            self.assertEqual(station.plan(folder)["frames"][0]["sweep"], [2, 5, 8])

    def test_the_preview_is_reckoned_by_its_own_numbers(self):
        """The fill of the live picture, and the exposure the pass was made with."""
        from optiscan.picture import fill

        _, station = self.connected()
        s = self.preview(station)
        self.assertEqual(json.loads((Path(s["last_scan"]) / "scan.json").read_text())["exposure"], 1.5)
        self.assertEqual((s["pass"]["exposure"], station._hist_exposure), (1.5, 1.5))
        self.assertIsNot(station._hist.scale, fill.OF135)
        self.assertNotEqual(station._hist.scale.open_unit, fill.OF135.open_unit)   # its own white line, on the disk by then

    @locked
    def test_a_step_this_build_may_not_send(self):
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: FIRST.replace(",frames", "")}):
            _, station = self.connected()
            self.preview(station)
            s = self.frames(station, 6)
        self.assertTrue(s["error"]["text"].startswith("This is an OpticFilm 135i: `frames` has not run on one yet"), s["error"])

    def test_the_buttons_of_the_third_unit(self):
        io, station = self.connected()
        self.until(lambda: station._heard)                 # what waited from before is dropped first
        io.bytes.append(0x28)
        self.until(lambda: station.snapshot()["button"]["byte"] == 0x28)
        self.assertEqual(station.snapshot()["button"]["name"], "custom")


if __name__ == "__main__":
    unittest.main()
