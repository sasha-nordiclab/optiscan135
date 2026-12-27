"""What the editor does when something fails in the middle of its work (app/scanner.py, optiscan/driver.py): the USB,
the disk, the memory or the program itself. Whatever fails, the person is told how the holder comes out when it was
left on its way, a pass that was read is not lost, and a fault of the live picture never reaches the motor."""
import errno
import json
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    import numpy as np
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

import usb.core

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import framesjob  # noqa: E402
import joins  # noqa: E402
import scanner  # noqa: E402
import test_scanner  # noqa: E402
from optiscan import driver, driver135i, sequence, session  # noqa: E402
from optiscan.usbio import ProtocolError  # noqa: E402
from test_driver import FRAME_PASSES, FramesModel, WideFramesModel  # noqa: E402
from test_scanner import OPTS, wait  # noqa: E402

LOST = "USB error at 'pass': [Errno 60] Operation timed out"


def until(true, seconds=20.0) -> bool:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if true():
            return True
        time.sleep(0.01)
    return False


class WhatFailed(unittest.TestCase):
    def test_the_connection_the_disk_the_memory_and_the_program_are_told_apart(self):
        full = OSError(errno.ENOSPC, "No space left on device", "/Volumes/X/pass.raw")
        for e, said in ((sequence.UsbFailed(LOST), ("usb", LOST)),
                        (usb.core.USBTimeoutError("Operation timed out", -7, 60), ("usb", "USB error: Operation timed out")),
                        (ProtocolError("reg 01 reads 00"), ("usb", "USB error: reg 01 reads 00")),
                        (OSError(errno.ENODEV, "No such device"), ("usb", "USB error: [Errno %d] No such device" % errno.ENODEV)),
                        (full, ("disk", "Disk error: No space left on device: /Volumes/X/pass.raw")),
                        (OSError(errno.EIO, "Input/output error"), ("disk", "Disk error: Input/output error")),
                        (MemoryError("Unable to allocate 1.2 GiB"), ("memory", "Not enough memory: Unable to allocate 1.2 GiB")),
                        (MemoryError(), ("memory", "Not enough memory")),
                        (ValueError("no"), ("fault", "Program error: ValueError: no"))):
            self.assertEqual(scanner.fault(e), said)


class InTheEditor(test_scanner.Frames):
    def simulated(self, seconds=0.1, load=0.01):  # nothing here looks at how far a pass is
        return super().simulated(seconds, load)

    def one(self, station) -> dict:
        self.assertTrue(station.scan_frames({"name": "preview", "exposures": [3, 0, 2], "mirror": False}))
        return wait(station)

    def failing(self, station, error, begun=True):
        """The next pass of the station's driver ends in `error`, after it began or before anything was sent."""
        sim = station._driver

        def frames_(out, passes, **more):
            if begun:
                sim._emit("scan", "begin", total=1)
                sim.strip_open = False  # as Driver._strip_part: where the holder stands is no longer known
            raise error

        sim.strip_frames = frames_

    def test_the_usb_lost_in_a_pass_tells_the_way_out(self):
        station = self.previewed()
        self.failing(station, sequence.UsbFailed(LOST))
        station._driver.status = mock.Mock(side_effect=usb.core.USBError("gone"))
        s = self.one(station)
        self.assertEqual(s["error"], {"kind": "usb", "text": f"{LOST}. {scanner.WAY_OUT}"})
        self.assertEqual(s["message"], s["error"]["text"])  # not hidden by a status that could not be read either
        self.assertTrue(station._inside and station._holder and station._stale)

    def test_a_fault_of_the_program_in_a_pass_is_no_usb_error_and_tells_the_way_out_too(self):
        station = self.previewed()
        self.failing(station, ValueError("no"))
        with mock.patch("traceback.print_exception") as told:
            s = self.one(station)
        self.assertEqual(s["error"], {"kind": "fault", "text": f"Program error: ValueError: no. {scanner.WAY_OUT}"})
        self.assertTrue(station._inside and told.called)

    def test_a_fault_before_anything_was_sent_leaves_the_holder_where_it_is_known_to_be(self):
        station = self.previewed()
        self.failing(station, MemoryError(), begun=False)
        s = self.one(station)
        self.assertEqual(s["error"], {"kind": "memory", "text": "Not enough memory."})
        self.assertFalse(station._inside or station._stale)
        self.assertTrue(station._driver.strip_open)
        self.assertIsNotNone(station._strip_since)  # and it is brought home in time

    def test_the_usb_lost_while_the_holder_waits_in_the_strip(self):
        station = self.previewed()
        station._driver.button = mock.Mock(side_effect=usb.core.USBError("No such device"))
        self.assertTrue(until(lambda: station.snapshot()["error"]))
        self.assertEqual(station.snapshot()["error"]["text"], f"USB error: No such device. {scanner.WAY_OUT}")
        self.assertTrue(station._inside and station._stale)

    def test_the_way_home_that_fails_leaves_the_holder_inside(self):
        station = self.previewed()
        station._driver.strip_home = mock.Mock(side_effect=sequence.UsbFailed(LOST))
        station.eject(); s = wait(station)
        self.assertIn(scanner.WAY_OUT, s["error"]["text"])
        self.assertTrue(station._inside)

    def not_developed(self, station):
        """strip_frames reads every pass and then fails to join the rows, as Driver._developed leaves it."""
        frames_ = station._driver.strip_frames

        def fails(out, passes, **more):
            frames_(out, passes, **more)
            about = json.loads((out / "passes.json").read_text())
            (out / "passes.json").write_text(json.dumps({**about, "whole": list(range(1, len(passes) + 1))}))
            raise driver.NotDeveloped("no") from MemoryError("no room for the array")

        station._driver.strip_frames = fails

    def test_passes_whose_rows_were_not_joined_are_joined_after_all(self):
        station = self.previewed()
        self.not_developed(station)
        s = self.one(station)
        self.assertIsNone(s["error"])
        self.assertIn("Scan done.", s["message"])
        out, size = Path(s["last_scan"]), session.LINE_BYTES
        self.assertEqual([f["number"] for f in json.loads((out / "scan.json").read_text())["frames"]], [1, 3])
        with open(out / "pass.raw", "rb") as f:
            for first, lines in ((100, 50), (300, 40)):
                f.seek(first * size)
                self.assertEqual(f.read(lines * size), self.data[first : first + lines].tobytes())
        self.assertTrue(station._driver.strip_open)
        self.assertFalse(station._stale or station._inside)

    def test_not_joined_the_second_time_either_the_place_of_the_holder_is_kept(self):
        station = self.previewed()
        self.not_developed(station)
        with mock.patch.object(joins, "develop_whole", side_effect=MemoryError("no room for the array")):
            s = self.one(station)
        self.assertEqual(s["error"]["kind"], "develop")
        self.assertIn("Not enough memory: no room for the array.", s["error"]["text"])
        self.assertTrue(station._driver.strip_open and station._strip_since)
        self.assertFalse(station._stale or station._inside)
        station.prepare(); s = wait(station)
        self.assertEqual(s["message"], "Ready: the holder waits inside for the scan.")

    def test_a_preview_not_joined_still_has_the_holder_brought_home_in_time(self):
        station = self.station()
        preview = station._driver.strip_preview

        def fails(out, *a, **k):
            preview(out, *a, **k)
            raise driver.NotDeveloped("no") from OSError(errno.EIO, "Input/output error")

        station._driver.strip_preview = fails
        station.scan(OPTS); s = wait(station)
        self.assertEqual((s["error"]["kind"], station._driver.strip_open), ("develop", True))
        self.assertIsNotNone(station._strip_since)

    def test_a_scan_not_written_to_its_end_is_not_what_the_next_frames_are_laid_over(self):
        station = self.station()
        real = scanner.atomic.write

        def full(path, text):
            if Path(path).name == "scan.json":
                raise OSError(errno.ENOSPC, "No space left on device")
            real(path, text)

        with mock.patch.object(scanner.atomic, "write", full):
            self.assertIn("No space left", self.one(station)["error"]["text"])
        self.assertEqual((station._previewed, station._strip_root), ({}, None))
        s = self.one(station)
        self.assertIsNone(s["error"])
        self.assertEqual([str(p) for p in station._previewed.values()], [s["last_scan"]])
        self.assertEqual(station._strip_root, "preview")

    def test_a_live_picture_that_fails_does_not_touch_the_pass(self):
        good = self.previewed()
        done = self.one(good)
        for broken in ("_over", "_on_data", "_stage"):
            station = self.previewed()
            real = getattr(station, broken)
            passing = lambda *a, **k: (_ for _ in ()).throw(ValueError("no")) if station._moving else real(*a, **k)
            with mock.patch.object(station, broken, passing), mock.patch("traceback.print_exc"):
                s = self.one(station)
            self.assertIsNone(s["error"], broken)
            self.assertEqual((Path(s["last_scan"]) / "pass.raw").read_bytes(), (Path(done["last_scan"]) / "pass.raw").read_bytes())
            self.assertLessEqual(sum("live picture is not complete" in line for line in s["log"]), 1)
        self.assertEqual(sum("live picture is not complete" in line for line in s["log"]), 1)

    def test_closing_waits_for_a_join_longer_than_for_the_scanner(self):
        station = self.previewed()
        join = framesjob.join_passes
        with mock.patch.object(framesjob, "join_passes", lambda *a, **k: time.sleep(2.5) or join(*a, **k)):
            station.scan_frames({"name": "preview", "exposures": [3, 0, 0], "mirror": False})
            self.assertTrue(until(lambda: (station.snapshot()["activity"] or {}).get("stage") == "joining"))
            station.release(1.0)
        s = station.snapshot()
        self.assertEqual((s["busy"], s["error"], s["holder"], station._driver.state), (None, None, False, "out"))
        self.assertTrue((Path(s["last_scan"]) / "scan.json").exists())

    def test_closing_in_a_chain_keeps_the_frames_read_whole(self):
        station = self.station()  # from the home sensor: frame 1 first
        sim, second, made = station._driver, threading.Event(), []
        emit, frames_ = sim._emit, sim.scan_frames

        def watch(step, event, **more):
            emit(step, event, **more)
            if event == "data" and made and not second.is_set():
                upto = next(i for i, p in enumerate(made[0]) if p["frame"] == 2 and not p.get("crossing"))
                if more["got"] > sum(p["lines"] for p in made[0][:upto]) * 2 * session.LINE_BYTES:
                    second.set()  # the pass of frame 2 is being read
                    until(lambda: sim.cancelled)

        sim._emit = watch
        sim.scan_frames = lambda out, passes, **more: made.append(passes) or frames_(out, passes, **more)
        station.scan_frames({"name": "preview", "exposures": [3, 2, 2], "mirror": False})
        self.assertTrue(second.wait(20))
        station.release(10)
        s = station.snapshot()
        self.assertEqual((s["busy"], s["holder"]), (None, False))
        self.assertEqual([f["number"] for f in json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]], [1])

    def test_a_scanner_that_does_not_answer_is_not_waited_for_without_end(self):
        station = self.simulated()
        station._busy = "scan"
        self.assertFalse(station._idle(0.2))
        station._stage("joining", "Putting the frames together")
        threading.Timer(0.6, lambda: setattr(station, "_busy", None)).start()
        self.assertTrue(station._idle(0.2))

    def test_the_computer_is_kept_awake_while_the_scanner_works_or_the_holder_waits(self):
        station, asked = self.station(), []
        station.awake = asked.append
        station.connect(); wait(station)
        self.assertEqual(asked[:2], [True, False])
        station._driver.far_position = 380
        station.scan(OPTS); wait(station)
        self.assertTrue(asked[-1] and station._driver.strip_open)  # it waits for the next Scan: asleep, nobody would bring it home
        station.eject(); wait(station)
        self.assertFalse(asked[-1])

    def test_a_system_that_refuses_to_stay_awake_stops_no_job(self):
        station = self.simulated()
        station.awake = mock.Mock(side_effect=OSError("no caffeinate"))
        with mock.patch("sys.stderr"):
            station.connect(); s = wait(station)
            time.sleep(3 * scanner.LISTEN_SECONDS)
        self.assertEqual(station.awake.call_count, 2)  # not asked again and again while nothing changes
        self.assertTrue(s["connected"])
        self.assertIsNone(s["error"])


class FullAtFlush:
    """A file whose disk is full: what the buffer still took is refused at the flush, and again when it is closed."""

    def __init__(self, path, mode):
        self.f, self.n = open(path, mode), 0

    def write(self, data):
        self.n += 1
        return self.f.write(data)

    def flush(self):
        if self.n > 2:
            raise OSError(errno.ENOSPC, "No space left on device")
        self.f.flush()

    def close(self):
        self.f.close()
        if self.n > 2:
            raise OSError(errno.ENOSPC, "No space left on device")


class InTheDriver(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)

    def test_a_disk_found_full_at_the_flush_ends_the_pass_as_a_cancel_does(self):
        model = FramesModel()
        d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
        with self.assertRaises(driver.Stopped) as raised, mock.patch.object(driver, "open", FullAtFlush, create=True):
            d.scan_frames(self.out, FRAME_PASSES)
        e = raised.exception
        self.assertTrue(e.cancelled and e.home, e.reason)
        self.assertIsInstance(e.__cause__, driver.DiskFull)
        self.assertEqual(model.place, 0)

    def test_a_disk_still_full_after_the_pass_does_not_hide_that_the_holder_is_home(self):
        # the still lines are written after the pass, to the same full disk: their refusal is not what ended it
        refused = OSError(errno.ENOSPC, "No space left on device")
        for wide in (False, True):
            model = WideFramesModel() if wide else FramesModel()
            d = driver.Driver.over(model, sleep=model.sleep, clock=model.clock)
            with self.assertRaises(driver.Stopped) as raised, mock.patch.object(driver, "open", FullAtFlush, create=True), \
                    mock.patch.object(Path, "write_bytes", side_effect=refused), mock.patch("sys.stderr"):
                d.scan_frames(self.out, FRAME_PASSES, sensor_speed=1 if wide else 2)
            self.assertTrue(raised.exception.cancelled and raised.exception.home, raised.exception.reason)
            self.assertIsInstance(raised.exception.__cause__, driver.DiskFull)

    def test_rows_that_cannot_be_joined_leave_the_passes_to_be_joined_later(self):
        from optiscan.picture import wide
        whole, later = self.out / "whole", self.out / "later"
        model = WideFramesModel()
        driver.Driver.over(model, sleep=model.sleep, clock=model.clock).scan_frames(whole, FRAME_PASSES, sensor_speed=1)
        model, corrected, blocks = WideFramesModel(), wide.corrected, []

        def no_room(*a, **k):
            blocks.append(1)
            if len(blocks) == 2:  # half-way in a file
                raise MemoryError("no room for the array")
            return corrected(*a, **k)

        with mock.patch.object(wide, "CHUNK", 8), mock.patch.object(wide, "corrected", no_room), self.assertRaises(driver.NotDeveloped) as raised:
            driver.Driver.over(model, sleep=model.sleep, clock=model.clock).scan_frames(later, FRAME_PASSES, sensor_speed=1)
        self.assertIsInstance(raised.exception.__cause__, MemoryError)
        del raised  # its traceback holds the sensor file mapped, which Windows would then not remove; the application keeps no such error
        self.assertFalse((later / "frame-1.raw").exists())  # no half of a frame that would pass for a whole one
        self.assertEqual(json.loads((later / "passes.json").read_text())["whole"], [1, 2])
        self.assertEqual(driver.develop_whole(later), [1, 2])
        for n in (1, 2):
            self.assertEqual((later / f"frame-{n}.raw").read_bytes(), (whole / f"frame-{n}.raw").read_bytes())
        self.assertFalse(list(later.glob("*-sensor.raw")) or list(later.glob("*.tmp")))
        self.assertNotIn("whole", json.loads((whole / "passes.json").read_text()))

    def test_a_135i_joins_its_own_kind_of_lines_later(self):
        # its lines are kept as wide as both rows of a 135 without being that: not wide.develop's to join
        passes = [{"lines": 3, "exposure": 2}, {"lines": 2, "exposure": 2, "reverse": True}]
        lines = [np.arange(p["lines"] * 5184 * 3, dtype="<u2").reshape(-1, 5184, 3) for p in passes]
        captured = [self.out / f"frame-{n}-sensor.raw" for n in (1, 2)]
        for path, data in zip(captured, lines):
            path.write_bytes(np.repeat(data, 2, axis=1).tobytes())
        d, narrowed = driver135i.Driver135i(), driver135i.narrowed
        fails = lambda source, path, about: narrowed(source, path, about) if source == captured[0] else (_ for _ in ()).throw(MemoryError())
        with mock.patch.object(driver135i, "narrowed", fails), self.assertRaises(driver.NotDeveloped):
            d._developed(self.out, SimpleNamespace(run_dpi=3600), passes, captured, [self.out / f"frame-{n}.raw" for n in (1, 2)], True,
                         {"dpi": 3600, "passes": passes, "sensor_speed": 1, "averaged": True})
        self.assertFalse((self.out / "frame-2.raw").exists())
        self.assertEqual(driver.develop_whole(self.out), [1, 2])
        for n, data in enumerate(lines, 1):
            self.assertEqual((self.out / f"frame-{n}.raw").read_bytes(), data.tobytes())
        self.assertTrue(json.loads((self.out / "frame-2.json").read_text())["reverse"])
        self.assertFalse(any(path.exists() for path in captured))


if __name__ == "__main__":
    unittest.main()
