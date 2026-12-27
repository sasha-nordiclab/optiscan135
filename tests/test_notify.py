"""The system's notification when a scan or a dust repair that took a while has ended (desktop.notify, scanner.notify_end),
and the word on the page that the open scan is only a preview (Scan.only_preview). Never a real notification in the tests."""
import json
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import desktop
import dust
import openscan
import scanner
import test_dustexport as bed
import test_scanner as stations


class AtOnce:
    """threading.Thread without the thread."""

    def __init__(self, target, **_):
        self.start = target


class Shown(unittest.TestCase):
    def test_a_mac_gets_the_words_as_an_argument(self):
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False), mock.patch.object(desktop.threading, "Thread", AtOnce), \
                mock.patch.object(desktop.subprocess, "run") as run:
            desktop.notify('Scan done: "x" & more')
        command = run.call_args[0][0]
        self.assertEqual((command[0], command[-1]), ("osascript", 'Scan done: "x" & more'))
        self.assertFalse(any("more" in part for part in command[:-1]))  # nothing of the text is in the script

    def test_linux_needs_notify_send_and_windows_has_nothing(self):
        for windows, found, offered in ((False, "/usr/bin/notify-send", True), (False, None, False), (True, "x", False)):
            with self.subTest(windows=windows, found=found), mock.patch.multiple(desktop, MAC=False, WINDOWS=windows), \
                    mock.patch.object(desktop.shutil, "which", return_value=found), mock.patch.object(desktop.threading, "Thread", AtOnce), \
                    mock.patch.object(desktop.subprocess, "run") as run:
                self.assertEqual(desktop.notifies(), offered)
                desktop.notify("-x")
                self.assertEqual(run.called, offered)
                if offered:
                    self.assertEqual(run.call_args[0][0][-3:], ["--", desktop.NAME, "-x"])  # a text is never an option

    def test_nothing_is_raised(self):
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False), mock.patch.object(desktop.threading, "Thread", AtOnce), \
                mock.patch.object(desktop.subprocess, "run", side_effect=OSError):
            desktop.notify("x")


class Scans(stations.Base):
    def ended(self, after=0.0, chosen=True, stop=False, fail=False):
        """What was told of a scan on the simulation; the loads before it are never told."""
        station = self.simulated(seconds=2.0 if stop else 0.2)
        self.scans.mkdir(exist_ok=True)
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"notify": chosen}))
        with mock.patch.object(desktop, "NOTIFY_AFTER", after), mock.patch.object(desktop, "notify") as told:
            station.prepare()
            stations.wait(station)
            told.assert_not_called()
            if fail:
                station._driver.scan = mock.Mock(side_effect=RuntimeError("broken"))
            station.scan(stations.OPTS)
            if stop:
                station.cancel()
            message = stations.wait(station)
            station._submit("other", lambda: None)  # the worker is past the end of the scan when this one has run
            stations.wait(station)
        return [call.args[0] for call in told.call_args_list], message

    def test_a_scan_is_told_with_what_the_page_says(self):
        told, said = self.ended()
        self.assertEqual(told, [said["message"]])
        self.assertIn("done", told[0])

    def test_a_scan_that_failed_is_told_with_its_error(self):
        told, said = self.ended(fail=True)
        self.assertEqual(told, [said["error"]["text"]])

    def test_not_when_switched_off_quick_or_stopped(self):
        for case in ({"chosen": False}, {"after": 600.0}, {"stop": True}):
            with self.subTest(case):
                self.assertEqual(self.ended(**case)[0], [])


class Repairs(bed.Bed):
    def run_one(self, what="repair", queue=None, **patched):
        job = self.marks.job
        job.update({"what": what, "error": None, **dust.IDLE, **dust.ALONE, "queue": queue or [], "stop": False, "stopped": False})
        with mock.patch.multiple(self.marks, **patched), mock.patch.object(dust.scanner, "notify_end") as told, mock.patch("traceback.print_exc"):
            self.marks._run(what, 1)
        return told.call_args.args[2]

    def test_one_frame(self):
        self.assertEqual(self.run_one(repair=mock.Mock()), "Dust repair done: frame 1.")
        self.assertIn("no model", self.run_one(repair=mock.Mock(side_effect=dust.NotRepaired("no model"))))
        self.assertEqual(self.run_one(repair=mock.Mock(side_effect=dust.Stopped)), "")
        self.assertEqual(self.run_one("infrared", infrared_redo=mock.Mock()), "")

    def test_all_frames_are_told_once(self):
        def work(queue):
            self.marks.job.update({"repaired": [1, 2], "failed": [{"frame": 3, "why": "x"}]})
        self.assertEqual(self.run_one(queue=[1, 2, 3], repair_all=work), "Dust repair done: 2 frames. Not repaired: frame 3.")


class OnlyAPreview(unittest.TestCase):
    def test_which_scans_are_previews(self):
        for by_hand, dpi, listed, want in ((False, 300, [], True), (False, 300, [{}], True), (False, 3600, [], False), (False, 1800, [{}], False),
                                           (True, 1200, [], True), (True, 1200, [{}], False), (True, 3600, [{}], False)):
            with self.subTest(by_hand=by_hand, dpi=dpi, listed=listed):
                scan = SimpleNamespace(by_hand=by_hand, dpi=dpi, _listed=lambda listed=listed: listed)
                self.assertIs(openscan.Scan.only_preview.fget(scan), want)

    def test_the_dust_page_is_told(self):
        self.assertIn('"preview": scan.only_preview', (ROOT / "app" / "dust.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
