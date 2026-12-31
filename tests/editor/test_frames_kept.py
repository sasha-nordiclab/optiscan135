"""What is kept when work would be lost: the frames read whole before a chain of frames was cut short
(optiscan/plustek/driver.py, app/scanning/scanner.py), and the Cut windows and dust marks of the frames that stay when frames are
added to a scan of the same film (app/scanning/scanner.py). A simulated driver and the driver over a model: no scanner."""

import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from app.scanning import joins
from optiscan.core import behind
from optiscan.plustek import driver
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import framescan, widescan
from tests.driver.test_driver import FRAME_PASSES, WideFramesModel
from tests.editor.test_scanner import Base, wait


class TheDriverTellsOfWholePasses(unittest.TestCase):
    def stopped_in_pass(self, number: int, out: Path, **more):
        """A run of FRAME_PASSES at sensor speed 1 cancelled at the first data of pass `number` (from 0)."""
        model = WideFramesModel()
        before = sum(p["lines"] for p in FRAME_PASSES[:number]) * widescan.LINE_BYTES
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock,
                               report=lambda e: e.get("event") == "data" and e["got"] > before and d.cancel())
        with self.assertRaises(driver.Stopped) as raised, mock.patch.object(behind, "PATIENCE", 30):  # cancelled before the next read
            d.scan_frames(out, FRAME_PASSES, sensor_speed=1, **more)
        return model, raised.exception

    def test_a_stop_in_the_second_pass_leaves_the_first_to_be_developed(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            _, e = self.stopped_in_pass(1, out)
            self.assertTrue(e.cancelled)
            about = json.loads((out / "passes.json").read_text())
            self.assertEqual((about["whole"], about["stopped"], about["passes"]), ([1], True, FRAME_PASSES))
            self.assertEqual((about["sensor_speed"], about["averaged"]), (1, True))
            self.assertFalse((out / "frame-1.raw").exists())  # the driver develops nothing before it raises
            self.assertEqual(driver.develop_whole(out), [1])
            self.assertEqual((out / "frame-1.raw").stat().st_size, FRAME_PASSES[0]["lines"] * session.LINE_BYTES)
            self.assertFalse((out / "frame-1-sensor.raw").exists())
            self.assertFalse((out / "frame-2.raw").exists())  # the pass that was being read

    def test_a_stop_in_the_first_pass_has_no_whole_pass(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            self.stopped_in_pass(0, out)
            self.assertEqual(json.loads((out / "passes.json").read_text())["whole"], [])
            self.assertEqual(driver.develop_whole(out), [])

    def test_the_stop_sends_what_it_sent_before(self):
        # the record is files only: the transfers of a cancelled run are those of the sequence itself
        with tempfile.TemporaryDirectory() as directory:
            model, _ = self.stopped_in_pass(1, Path(directory))
            direct = WideFramesModel()
            run = widescan.WideFramePasses(direct, None, FRAME_PASSES, sleep=direct.sleep, clock=direct.clock)
            got = [0]

            def sink(number, data):
                got[0] += len(data)
                if got[0] > FRAME_PASSES[0]["lines"] * widescan.LINE_BYTES:
                    raise driver.Cancelled("cancelled")

            run.frame_sink = sink
            with self.assertRaises(driver.Aborted):
                run.run()
            self.assertEqual(model.sent, direct.sent)

    def test_a_failure_in_a_pass_is_told_of_too(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            model = WideFramesModel()
            before = FRAME_PASSES[0]["lines"] * widescan.LINE_BYTES

            def fail(e):
                if e.get("event") == "data" and e["got"] > before:
                    raise OSError("disk full")

            d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock, report=fail)
            with self.assertRaises(OSError):
                d.scan_frames(out, FRAME_PASSES, sensor_speed=1)
            self.assertEqual(json.loads((out / "passes.json").read_text())["whole"], [1])
            self.assertEqual(driver.develop_whole(out), [1])
            self.assertTrue((out / "frame-1.raw").exists())

    def test_a_whole_run_has_no_such_record(self):
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            model = WideFramesModel()
            driver.Driver.over(model, sleep=model.sleep, clock=model.clock).scan_frames(out, FRAME_PASSES, sensor_speed=1)
            about = json.loads((out / "passes.json").read_text())
            self.assertNotIn("whole", about)
            self.assertNotIn("stopped", about)
            self.assertEqual(driver.develop_whole(out), [])

    def test_a_run_that_is_killed_has_noted_the_passes_read_whole(self):
        # nothing of the driver runs after the kill: a process of its own that ends at once in the second pass
        code = """if True:
            import os, sys, time
            from pathlib import Path
            sys.path[:0] = sys.argv[2:]
            from optiscan.plustek import driver
            from optiscan.plustek.sequences import widescan
            from tests.driver.test_driver import FRAME_PASSES, WideFramesModel
            model, before = WideFramesModel(), FRAME_PASSES[0]["lines"] * widescan.LINE_BYTES
            def report(e):
                if e.get("event") == "data" and e["got"] > before:
                    time.sleep(1)  # the thread that writes the record
                    os._exit(9)
            driver.Driver.over(model, sleep=model.sleep, clock=model.clock, report=report).scan_frames(Path(sys.argv[1]), FRAME_PASSES, sensor_speed=1)
            """
        with tempfile.TemporaryDirectory() as directory:
            out = Path(directory)
            ended = subprocess.run([sys.executable, "-c", code, directory, str(Path(__file__).resolve().parents[2])], capture_output=True, text=True)
            self.assertEqual(ended.returncode, 9, ended.stderr)
            about = json.loads((out / "passes.json").read_text())
            self.assertEqual((about["whole"], about["running"], about["passes"]), ([1], True, FRAME_PASSES))
            self.assertEqual(driver.develop_whole(out), [1])
            self.assertEqual((out / "frame-1.raw").stat().st_size, FRAME_PASSES[0]["lines"] * session.LINE_BYTES)

    def test_a_record_that_cannot_be_written_stops_no_scan(self):
        with tempfile.TemporaryDirectory() as directory:
            out, model = Path(directory), WideFramesModel()
            with mock.patch.object(driver.Noting, "_write", side_effect=OSError("disk full")), mock.patch.object(driver, "calibration_files", wraps=driver.calibration_files) as files:
                driver.Driver.over(model, sleep=model.sleep, clock=model.clock).scan_frames(out, FRAME_PASSES, sensor_speed=1)
                self.assertTrue(files.called)
            self.assertNotIn("running", json.loads((out / "passes.json").read_text()))

    def test_nothing_is_raised_when_the_record_cannot_be_written(self):
        run = SimpleNamespace(lines={}, blocks={})
        driver.Driver._note_whole(None, Path("/nonexistent/folder"), run, FRAME_PASSES, [Path("/nonexistent/a")], 6, {"dpi": 3600})


class WholeFrames(unittest.TestCase):
    """A frame is kept only with every one of its passes, wherever in the chain they lie."""

    PASSES = [{"frame": 2, "pass_of_frame": -1, "crossing": True, "lines": 2, "exposure": 1},
              {"frame": 2, "pass_of_frame": 0, "lines": 3, "exposure": 2},
              {"frame": 1, "pass_of_frame": 0, "lines": 3, "exposure": 2},
              {"frame": 1, "pass_of_frame": 1, "lines": 3, "exposure": 4, "reverse": True},
              {"frame": 2, "pass_of_frame": 1, "lines": 3, "exposure": 4},
              {"frame": 3, "pass_of_frame": 0, "lines": 3, "exposure": 2}]
    CHOSEN = [{"number": 4}, {"number": 5}, {"number": 6}]

    def folder(self, directory, whole):
        out = Path(directory)
        for n in range(1, len(self.PASSES) + 1):
            (out / f"frame-{n}.raw").write_bytes(bytes([n]))
            (out / f"frame-{n}.json").write_text(str(n))
        (out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": self.PASSES, "whole": whole, "stopped": True, "sensor_speed": 1}))
        return out

    def test_the_frame_with_a_pass_missing_is_dropped(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.folder(directory, [1, 2, 3, 4])  # stopped in the second pass of frame 2
            passes, chosen = joins.whole_frames(out, self.PASSES, self.CHOSEN)
            self.assertEqual(chosen, [{"number": 4}])
            self.assertEqual([(p["frame"], p["pass_of_frame"]) for p in passes], [(1, 0), (1, 1)])
            self.assertTrue(passes[1]["reverse"])
            self.assertEqual(sorted(f.name for f in out.glob("frame-*")), ["frame-1.json", "frame-1.raw", "frame-2.json", "frame-2.raw"])
            self.assertEqual([(out / f"frame-{n}.raw").read_bytes() for n in (1, 2)], [bytes([3]), bytes([4])])
            about = json.loads((out / "passes.json").read_text())
            self.assertEqual(about["passes"], passes)
            self.assertNotIn("whole", about)

    def test_frames_spread_over_the_chain_keep_their_order(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.folder(directory, [1, 2, 3, 4, 5])  # stopped in the pass of frame 3
            passes, chosen = joins.whole_frames(out, self.PASSES, self.CHOSEN)
            self.assertEqual(chosen, [{"number": 4}, {"number": 5}])
            self.assertEqual([(p["frame"], p["pass_of_frame"]) for p in passes], [(2, 0), (1, 0), (1, 1), (2, 1)])
            self.assertEqual([(out / f"frame-{n}.raw").read_bytes() for n in (1, 2, 3, 4)], [bytes([n]) for n in (2, 3, 4, 5)])
            self.assertFalse((out / "frame-5.raw").exists() or (out / "frame-6.raw").exists())

    def test_no_whole_frame_touches_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.folder(directory, [1, 2, 3])
            before = sorted(f.name for f in out.iterdir())
            self.assertIsNone(joins.whole_frames(out, self.PASSES, self.CHOSEN))
            self.assertEqual(sorted(f.name for f in out.iterdir()), before)

    def test_a_run_that_was_not_cut_short_is_left_alone(self):
        with tempfile.TemporaryDirectory() as directory:
            out = self.folder(directory, [1, 2, 3, 4, 5])
            (out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": self.PASSES}))
            self.assertIsNone(joins.whole_frames(out, self.PASSES, self.CHOSEN))
            self.assertIsNone(joins.whole_frames(out / "none", self.PASSES, self.CHOSEN))

    def test_the_numbers_as_the_page_says_them(self):
        self.assertEqual(joins.frames_text([1, 2, 3, 4]), "Frames 1-4")
        self.assertEqual(joins.frames_text([5, 6], False), "5 and 6")
        self.assertEqual(joins.frames_text([3]), "Frame 3")
        self.assertEqual(joins.frames_text([1, 2, 4, 5, 6, 9]), "Frames 1, 2, 4-6 and 9")


class Chain(Base):
    """A chain of frames in the editor cut short, over the simulated driver."""

    FRAMES = [{"number": 1, "first_line": 100, "lines": 50, "window": [110, 140, 900, 4400], "advised": 3, "seconds": 1, "sweep": [3, 6], "pixels": [900, 4400]},
              {"number": 2, "first_line": 200, "lines": 60, "window": [210, 250, 900, 4400], "advised": 2, "seconds": 1, "sweep": [2], "pixels": [900, 4400]},
              {"number": 3, "first_line": 300, "lines": 40, "window": [310, 330, 900, 4400], "advised": 3, "seconds": 1, "sweep": [3, 6, 12], "pixels": [900, 4400]}]

    def setUp(self):
        super().setUp()
        patcher = mock.patch.multiple(framescan, LEAST_FIRST_LINE=0, FAR_END_EARLY=0, CROSS_LEAST=24)
        patcher.start()
        self.addCleanup(patcher.stop)

    def station(self):
        station = self.simulated()
        station.plan = lambda folder: {"name": "preview", "frames": self.FRAMES}
        for button in (station.connect, station.start, station.load):
            button(); wait(station)
        return station

    def stop_in(self, station, frame: int, pass_of_frame: int = 0, eject: bool = False) -> list:
        """Stop (or Eject) at the first data of the given pass of the chain the station makes next; the passes as made."""
        made, sim = [], station._driver
        frames_, emit = sim.scan_frames, sim._emit

        def spy(out, passes, **more):
            made.append(passes)
            return frames_(out, passes, **more)

        def watch(step, event, **more):
            emit(step, event, **more)
            if event == "data" and made:
                passes = made[-1]
                at = next(i for i, p in enumerate(passes) if not p.get("crossing") and (p["frame"], p["pass_of_frame"]) == (frame, pass_of_frame))
                if more["got"] > sum(p["lines"] for p in passes[:at]) * 2 * session.LINE_BYTES and not sim.cancelled:
                    station.cancel(eject=eject)

        sim.scan_frames, sim._emit = spy, watch
        return made

    def test_a_computer_that_falls_asleep_stops_the_chain_and_keeps_its_frames(self):
        station = self.station()
        station.falls_asleep()  # nothing at work: nothing is stopped
        self.assertNotIn("goes to sleep", " ".join(station.snapshot()["log"]))
        sim = station._driver
        emit, slept = sim._emit, threading.Event()

        def watch(step, event, **more):
            emit(step, event, **more)
            if event == "data" and more["got"] > (50 + 50) * 2 * session.LINE_BYTES and not slept.is_set():
                slept.set()
                sleeper.start()
                while not sim.cancelled:
                    time.sleep(0.01)

        sleeper = threading.Thread(target=station.falls_asleep)
        sim._emit = watch
        station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False})
        wait(station)
        sleeper.join(5)
        self.assertTrue(slept.is_set() and not sleeper.is_alive())
        self.assertIn("goes to sleep", " ".join(station.snapshot()["log"]))

    def test_an_eject_pressed_before_the_computer_falls_asleep_still_brings_the_holder_out(self):
        station = self.station()
        self.stop_in(station, 2, eject=True)
        cancel, sleepers = station._driver.cancel, []

        def then_asleep():
            cancel()
            if not sleepers:
                sleepers.append(threading.Thread(target=station.falls_asleep))
                sleepers[0].start()

        station._driver.cancel = then_asleep
        station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False})
        s = wait(station)
        sleepers[0].join(5)
        self.assertIn("goes to sleep", " ".join(s["log"]))
        self.assertIn("Cancelled. Holder out.", s["message"])
        self.assertEqual((s["holder"], station._driver.state), (False, "out"))

    def test_the_sleep_does_not_wait_for_a_join(self):
        station = self.station()
        with station._lock:
            station._busy, station._activity = "scan", {"stage": "joining"}
        began = time.monotonic()
        station.falls_asleep(5)
        self.assertLess(time.monotonic() - began, 2)
        with station._lock:
            station._busy = station._activity = None

    def test_stop_keeps_the_frames_read_whole(self):
        station = self.station()
        self.stop_in(station, 3)
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False}))
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertIn("Stopped. The holder is inside", s["message"])
        self.assertIn("Frames 1 and 2 kept, 3 not scanned.", s["message"])
        self.assertEqual((s["holder"], station._driver.state), (True, "scanned"))  # the holder as after any Stop
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([f["number"] for f in about["frames"]], [1, 2])
        self.assertEqual(json.loads((out / "cut.json").read_text())["windows"], [self.FRAMES[0]["window"], self.FRAMES[1]["window"]])
        with open(out / "pass.raw", "rb") as f:
            for first, lines in ((100, 50), (200, 60)):
                f.seek(first * size)
                self.assertEqual(f.read(lines * size), self.data[first : first + lines].tobytes())
            f.seek(300 * size)
            self.assertEqual(f.read(40 * size), bytes(40 * size))  # the frame that was being read
        self.assertFalse(list(out.glob("frame-*")))
        self.assertTrue(any("kept" in line for line in s["log"]))

    def test_eject_keeps_them_too_and_the_holder_comes_out(self):
        station = self.station()
        self.stop_in(station, 2, eject=True)
        station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False})
        s = wait(station)
        self.assertIn("Cancelled. Holder out.", s["message"])
        self.assertIn("Frame 1 kept, 2 and 3 not scanned.", s["message"])
        self.assertEqual((s["holder"], station._driver.state), (False, "out"))
        self.assertEqual([f["number"] for f in json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]], [1])

    def test_a_frame_short_of_a_pass_is_not_kept(self):
        # frame 1 by two passes (OptiScan): stopped in its second one, nothing of the chain is whole
        station = self.station()
        made = self.stop_in(station, 1, 1)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 3, "colours": True}, {"exposure": 2}, {"exposure": 0}], "mirror": False})
        s = wait(station)
        self.assertEqual(sum(1 for p in made[0] if p["frame"] == 1 and not p.get("crossing")), 2)
        self.assertEqual(s["message"], "Stopped. The holder is inside: Preview or Scan again, or Eject.")
        self.assertIsNone(s["last_scan"])
        self.assertFalse(list(self.scans.glob("*/scan.json")))

    def test_a_frame_of_two_passes_read_whole_is_kept_joined(self):
        station = self.station()
        made = self.stop_in(station, 2)
        station.scan_frames({"name": "preview", "frames": [{"exposure": 3, "colours": True}, {"exposure": 2}, {"exposure": 0}], "mirror": False})
        s = wait(station)
        mine = [i for i, p in enumerate(made[0]) if p["frame"] == 1 and not p.get("crossing")]
        if max(mine) > min(i for i, p in enumerate(made[0]) if p["frame"] == 2 and not p.get("crossing")):
            self.skipTest("the plan reads frame 2 before the last pass of frame 1")
        self.assertIn("Frame 1 kept, 2 not scanned.", s["message"])
        told = json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]
        self.assertEqual([(f["number"], f["passes"]) for f in told], [(1, [3, 6])])
        self.assertIn("joined", told[0])  # the join of its passes ran, as in a whole chain

    def test_a_stop_before_the_first_frame_is_as_before(self):
        station = self.station()
        self.stop_in(station, 1)
        station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False})
        s = wait(station)
        self.assertEqual(s["message"], "Stopped. The holder is inside: Preview or Scan again, or Eject.")
        self.assertIsNone(s["last_scan"])

    def test_a_whole_chain_says_what_it_said(self):
        station = self.station()
        station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False})
        s = wait(station)
        self.assertIsNone(s["error"])
        self.assertTrue(s["message"].startswith("Scan done."))
        self.assertNotIn("kept", s["message"])
        self.assertNotIn("stopped", json.loads((Path(s["last_scan"]) / "passes.json").read_text()))

    # ---- frames added to a scan of the same film ----
    def test_added_frames_leave_the_cut_and_the_dust_of_the_others(self):
        station = self.station()
        station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False})
        s = wait(station)
        self.assertIsNone(s["error"])
        first = Path(s["last_scan"])
        mine, third = [112, 138, 950, 4300], [308, 332, 900, 4400]  # set by hand in the Cut tab
        (first / "cut.json").write_text(json.dumps({"windows": [mine, third]}))
        (first / "edit.json").write_text(json.dumps({"frames": {"1": {"exposure": 0.5}, "2": {"exposure": -0.5}}}))
        (first / "OptiScan data" / "dust-marks").mkdir(parents=True)
        record = lambda window, r: {"size": [10, 10], "mirror": False, "rotation": 0, "window": window, "marks": [{"kind": "dust", "r": r, "points": [[1, 2]]}]}  # noqa: E731
        (first / "OptiScan data" / "dust-marks" / "marks.json").write_text(json.dumps({"frames": {"1": record(mine, 6), "2": record(third, 7)}}))
        np.save(first / "OptiScan data" / "dust-marks" / "frame-1.npy", np.zeros((2, 2, 3), "<u2"))
        # frame 2 is added, frame 3 scanned again
        station.scan_frames({"name": "preview", "exposures": [0, 2, 2], "mirror": False})
        s = wait(station)
        self.assertIsNone(s["error"])
        out = Path(s["last_scan"])
        self.assertNotEqual(out, first)
        about = json.loads((out / "scan.json").read_text())
        self.assertEqual([f["number"] for f in about["frames"]], [1, 2, 3])
        windows = json.loads((out / "cut.json").read_text())["windows"]
        self.assertEqual(windows, [mine, self.FRAMES[1]["window"], self.FRAMES[2]["window"]])  # the frame that stays as it was cut
        self.assertEqual(about["frames"][0]["window"], mine)
        self.assertEqual(json.loads((out / "edit.json").read_text())["frames"], {"1": {"exposure": 0.5}, "3": {"exposure": -0.5}})
        marks = json.loads((out / "OptiScan data" / "dust-marks" / "marks.json").read_text())["frames"]
        self.assertEqual(list(marks), ["1"])  # of the frame that stays; frame 3 has other pixels now
        self.assertEqual((marks["1"]["window"], marks["1"]["marks"][0]["r"]), (mine, 6))
        self.assertEqual([f.name for f in (out / "OptiScan data" / "dust-marks").iterdir()], ["marks.json"])  # developed frames are made anew
        self.assertTrue((first / "OptiScan data" / "dust-marks" / "marks.json").exists())  # nothing is taken from the earlier scan


class Carried(unittest.TestCase):
    def test_marks_follow_the_film_number(self):
        with tempfile.TemporaryDirectory() as directory:
            base, out = Path(directory) / "a", Path(directory) / "b"
            (base / "OptiScan data" / "dust-marks").mkdir(parents=True)
            out.mkdir()
            (base / "OptiScan data" / "dust-marks" / "marks.json").write_text(json.dumps(
                {"frames": {"1": {"marks": ["two"]}, "2": {"marks": ["four"]}, "3": {"marks": ["five"]}, "9": {"marks": ["none"]}},
                 "aside": [{"frame": 1, "marks": ["old"]}]}))
            joins.carry_settings(base, out, [2, 4, 5], [1, 2, 3, 4, 5], {4})
            self.assertEqual(json.loads((out / "OptiScan data" / "dust-marks" / "marks.json").read_text()),
                             {"frames": {"2": {"marks": ["two"]}, "5": {"marks": ["five"]}}})

    def test_marks_of_the_window_of_a_frame_scanned_again_stay_behind(self):
        # a frame was taken out on the Cut table: the numbers of marks.json are not the scan's, the window tells
        with tempfile.TemporaryDirectory() as directory:
            base, out = Path(directory) / "a", Path(directory) / "b"
            (base / "OptiScan data" / "dust-marks").mkdir(parents=True)
            out.mkdir()
            w1, w2, w3 = [1, 2, 3, 4], [5, 6, 7, 8], [9, 10, 11, 12]
            (base / "OptiScan data" / "dust-marks" / "marks.json").write_text(json.dumps(
                {"frames": {"1": {"window": w1, "marks": ["one"]}, "2": {"window": w3, "marks": ["three"]}}}))
            (out / "cut.json").write_text(json.dumps({"windows": [w1, w2, w3]}))
            joins.carry_settings(base, out, [1, 2, 3], [1, 2, 3], {3})  # frame 3 scanned again
            self.assertEqual(json.loads((out / "OptiScan data" / "dust-marks" / "marks.json").read_text()),
                             {"frames": {"1": {"window": w1, "marks": ["one"]}}})

    def test_no_marks_no_folder(self):
        with tempfile.TemporaryDirectory() as directory:
            base, out = Path(directory) / "a", Path(directory) / "b"
            base.mkdir(); out.mkdir()
            (base / "edit.json").write_text(json.dumps({"frames": {"1": {"exposure": 1}}}))
            joins.carry_settings(base, out, [2], [1, 2])
            self.assertEqual(json.loads((out / "edit.json").read_text()), {"frames": {"2": {"exposure": 1}}})
            self.assertFalse((out / "OptiScan data" / "dust-marks").exists())
            (base / "OptiScan data" / "dust-marks").mkdir(parents=True)
            (base / "OptiScan data" / "dust-marks" / "marks.json").write_text("not json")
            joins.carry_settings(base, out, [2], [1, 2])
            self.assertFalse((out / "OptiScan data" / "dust-marks").exists())

    def test_cut_windows_only_when_they_are_the_scan_s_frames(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory)
            before = {"frames": [{"number": 2, "window": [1, 2, 3, 4]}, {"number": 5, "window": [5, 6, 7, 8]}]}
            self.assertEqual(joins.cut_windows(base, before), {})
            (base / "cut.json").write_text(json.dumps({"windows": [[10, 20, 30, 40], [50, 60, 70, 80]]}))
            self.assertEqual(joins.cut_windows(base, before), {2: [10, 20, 30, 40], 5: [50, 60, 70, 80]})
            (base / "cut.json").write_text(json.dumps({"windows": [[10, 20, 30, 40]]}))  # a frame taken out on the Cut table
            self.assertEqual(joins.cut_windows(base, before), {})


if __name__ == "__main__":
    unittest.main()
