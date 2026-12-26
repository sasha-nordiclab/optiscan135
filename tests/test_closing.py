"""The application's shell (packaging/optiscan_app.py) without its window: the server set up as the checkout's, and the
window that is closed while the scanner works. pywebview is not needed: a stand-in takes its place."""
import importlib.util
import json
import os
import shutil
import sys
import tempfile
import unittest
import urllib.request
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest import mock

try:
    import numpy  # noqa: F401
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import scanner  # noqa: E402
import server  # noqa: E402


def shell():
    """The module of the application over a stand-in of pywebview."""
    webview, menu = ModuleType("webview"), ModuleType("webview.menu")
    webview.windows, webview.menu = [], menu
    menu.Menu = menu.MenuAction = menu.MenuSeparator = mock.Mock
    spec = importlib.util.spec_from_file_location("optiscan_app_shell", ROOT / "packaging" / "optiscan_app.py")
    app = importlib.util.module_from_spec(spec)
    path = list(sys.path)
    try:
        with mock.patch.dict(sys.modules, {"webview": webview, "webview.menu": menu}):
            spec.loader.exec_module(app)
    finally:
        sys.path[:] = path
    return app


class ScansFolder(unittest.TestCase):
    """Where the application keeps the scans: outside Documents, which iCloud Drive and OneDrive may keep (issue 31)."""

    def setUp(self):
        self.app = shell()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.new, self.former, self.settings = self.home / "OptiScan", self.home / "Documents" / "OptiScan", self.home / "support" / "settings.json"
        for patcher in (mock.patch.multiple(self.app, DEFAULT_SCANS=self.new, FORMER_SCANS=self.former, SETTINGS=self.settings),
                        mock.patch.dict(os.environ)):
            patcher.start()
            self.addCleanup(patcher.stop)
        os.environ.pop("OPTISCAN_SCANS", None)

    def used_before(self, **settings):
        (self.former / "20261201-100000").mkdir(parents=True)
        (self.former / scanner.PREFS_FILE).write_text('{"step": 5}')
        (self.former / scanner.CALIBRATION_FILE).write_text("{}")
        if settings:
            self.settings.parent.mkdir()
            self.settings.write_text(json.dumps(settings))

    def test_the_default_lies_in_no_folder_a_cloud_keeps(self):
        app = shell()
        self.assertEqual(app.DEFAULT_SCANS.parent, Path.home())

    def test_a_first_start(self):
        self.assertEqual(self.app.scans_folder(), self.new)
        self.assertTrue(self.new.is_dir())
        self.assertFalse(self.former.exists())
        self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": ""})

    def test_scans_in_the_former_default_stay_and_new_ones_go_to_the_new(self):
        for settings in ({}, {"scans": str(self.former)}):  # never chosen, or by the button Default
            with self.subTest(settings=settings):
                self.used_before(**settings)
                self.assertEqual(self.app.scans_folder(), self.new)
                self.assertTrue((self.former / "20261201-100000").is_dir())
                self.assertEqual(json.loads((self.new / scanner.PREFS_FILE).read_text()), {"step": 5})
                self.assertTrue((self.new / scanner.CALIBRATION_FILE).is_file())
                self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": str(self.former)})
                for folder in (self.former, self.new, self.settings.parent):
                    shutil.rmtree(folder)

    def test_the_former_folder_chosen_again_stays_chosen(self):
        self.used_before(scans=str(self.former), scans_before=str(self.former))
        self.assertEqual(self.app.scans_folder(), self.former)

    def test_a_folder_of_the_persons_own_stays_chosen(self):
        own = self.home / "disk" / "scans"
        self.used_before(scans=str(own))
        self.assertEqual(self.app.scans_folder(), own)
        self.assertFalse(self.new.exists())

    def unreadable(self, *names):
        """The files of these names in the former folder cannot be read, as when iCloud Drive keeps them and the Mac is offline."""
        copy, read = shutil.copy2, Path.read_bytes

        def refuse(path):
            if Path(path).parent == self.former and Path(path).name in names:
                raise TimeoutError(60, "Operation timed out")

        return mock.patch.multiple(server.shutil, copy2=lambda a, b: refuse(a) or copy(a, b)), mock.patch.object(Path, "read_bytes", lambda p: refuse(p) or read(p))

    def start(self, *unreadable):
        copy, read = self.unreadable(*unreadable)
        with copy, read, mock.patch("sys.stderr"):
            return self.app.scans_folder()

    def test_what_could_not_be_copied_is_noted_and_comes_with_a_later_start(self):
        """The move was written down as done, and the calibration and the choices were never asked for again (issue 40)."""
        self.used_before()
        both = [scanner.PREFS_FILE, scanner.CALIBRATION_FILE]
        for _ in range(2):  # the next start finds them as they were
            self.assertEqual(self.start(*both), self.new)
            self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": str(self.former), "not_carried": both})
            self.assertFalse((self.new / scanner.CALIBRATION_FILE).exists())
        self.assertEqual(self.start(scanner.PREFS_FILE), self.new)  # one of them can be read again
        self.assertTrue((self.new / scanner.CALIBRATION_FILE).is_file())
        self.assertEqual(json.loads(self.settings.read_text())["not_carried"], [scanner.PREFS_FILE])
        self.assertEqual(self.start(), self.new)
        self.assertEqual(json.loads((self.new / scanner.PREFS_FILE).read_text()), {"step": 5})
        self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": str(self.former)})

    def test_choices_that_come_late_do_not_undo_the_ones_made_since(self):
        self.used_before()
        (self.former / scanner.PREFS_FILE).write_text('{"step": 5, "look": "contrast"}')
        self.start(scanner.PREFS_FILE, scanner.CALIBRATION_FILE)
        (self.new / scanner.PREFS_FILE).write_text('{"step": 20}')
        (self.new / scanner.CALIBRATION_FILE).write_text('{"new": 1}')  # calibrated again meanwhile
        self.start()
        self.assertEqual(json.loads((self.new / scanner.PREFS_FILE).read_text()), {"step": 20, "look": "contrast"})
        self.assertEqual(json.loads((self.new / scanner.CALIBRATION_FILE).read_text()), {"new": 1})
        self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": str(self.former)})
        (self.new / scanner.PREFS_FILE).write_text('{}')  # all of them brought: a reset stays a reset
        self.start()
        self.assertEqual((self.new / scanner.PREFS_FILE).read_text(), "{}")

    def test_a_calibration_lost_in_a_move_made_before_comes_after_all(self):
        """0.3.0 to 0.3.3 noted nothing: what the new folder still lacks is copied at the next start."""
        self.used_before(scans_before=str(self.former))
        self.new.mkdir()
        (self.new / scanner.PREFS_FILE).write_text('{"step": 20}')
        self.assertEqual(self.start(), self.new)
        self.assertTrue((self.new / scanner.CALIBRATION_FILE).is_file())
        self.assertEqual(json.loads((self.new / scanner.PREFS_FILE).read_text()), {"step": 20})

    def test_broken_choices_and_a_former_folder_gone_are_not_waited_for(self):
        self.used_before()
        self.start(scanner.PREFS_FILE)
        (self.new / scanner.PREFS_FILE).write_text('{"step": 20}')
        (self.former / scanner.PREFS_FILE).write_text("{half")
        self.start()
        self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": str(self.former)})
        self.settings.write_text(json.dumps({"scans_before": str(self.former), "not_carried": [scanner.PREFS_FILE]}))
        shutil.rmtree(self.former)
        self.start()
        self.assertEqual(json.loads(self.settings.read_text()), {"scans_before": str(self.former)})

    def test_the_new_folder_cannot_be_made(self):
        self.used_before(scans=str(self.former))
        self.new.write_text("a file of that name")
        with mock.patch("sys.stderr"):
            self.assertEqual(self.app.scans_folder(), self.former)
        self.assertEqual(json.loads(self.settings.read_text()), {"scans": str(self.former)})


class Now:
    """Threads of the application run at once, so that a test sees what they did."""

    def __init__(self, target, daemon=None):
        self.start = target


class Shell(unittest.TestCase):
    def setUp(self):
        self.app = shell()
        self.window = mock.Mock()
        self.window.evaluate_js.return_value = True
        self.app.webview.windows = [self.window]
        self.station = SimpleNamespace(snapshot=lambda: {"busy": self.busy}, release=mock.Mock())
        self.busy = None
        for patcher in (mock.patch.object(server.Handler, "station", self.station, create=True), mock.patch.object(server.Handler, "scan", None),
                        mock.patch.object(self.app, "threading", SimpleNamespace(Thread=Now))):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_nothing_open_and_nothing_at_work_closes_at_once(self):
        self.assertTrue(self.app.on_closing())
        self.window.evaluate_js.assert_not_called()

    def test_a_holder_inside_comes_out_before_the_window_closes(self):
        now = {"busy": None, "connected": True, "holder": True, "by_hand": False}
        self.station.snapshot = lambda: now
        self.assertFalse(self.app.on_closing())
        self.station.release.assert_called_once()
        self.window.destroy.assert_called_once()
        self.assertIn("optiscanLeaving", self.window.evaluate_js.call_args[0][0])
        self.assertTrue(self.app.on_closing())
        for other in ({"connected": False}, {"holder": False}, {"by_hand": True}):
            self.app.Closing.allowed = self.app.Closing.finishing = False
            self.station.snapshot = lambda other=other: {**now, **other}
            self.assertTrue(self.app.on_closing(), other)
        self.station.release.assert_called_once()

    def test_the_scanner_at_work_holds_the_close_back_and_the_page_asks(self):
        for scan in (None, object()):
            server.Handler.scan, self.busy = scan, "scan"
            self.assertFalse(self.app.on_closing())
        self.assertEqual(self.window.evaluate_js.call_count, 2)
        self.window.destroy.assert_not_called()
        self.station.release.assert_not_called()

    def test_stop_and_close_brings_the_scanner_to_rest_and_then_closes(self):
        self.busy = "scan"
        seen = []
        self.station.release = lambda: seen.append(("release", self.window.destroy.called, self.app.on_closing()))
        self.app.Api().finish()
        self.assertEqual(seen, [("release", False, False)])  # the window stays meanwhile, also when closed again
        self.window.destroy.assert_called_once()
        self.assertTrue(self.app.on_closing())
        self.app.Api().finish()
        self.assertEqual(len(seen), 1)

    def test_an_export_holds_the_close_back_also_with_no_scan_open(self):
        """The program ends with its window: the frames not written yet were missing, without a word."""
        with mock.patch.object(server.exports, "_running", [Path("scan")]):
            self.assertFalse(self.app.on_closing())
        self.window.evaluate_js.assert_called_once()
        self.window.destroy.assert_not_called()
        with mock.patch.object(server.dust, "repairing", return_value=True):
            self.assertFalse(self.app.on_closing())

    def test_stop_and_close_waits_for_the_export(self):
        running, seen = [Path("scan")], []

        def sleep(seconds):
            seen.append(self.window.destroy.called)
            if len(seen) == 3:
                running.clear()

        with mock.patch.object(server.exports, "_running", running), mock.patch.object(self.app, "time", SimpleNamespace(sleep=sleep)):
            self.app.Api().finish()
        self.assertEqual(seen, [False] * 3)
        self.window.destroy.assert_called_once()

    def test_a_scanner_that_fails_on_the_way_does_not_keep_the_window(self):
        self.station.release = mock.Mock(side_effect=OSError("gone"))
        with mock.patch("sys.stderr"):
            self.app.Api().finish()
        self.window.destroy.assert_called_once()

    def test_a_page_that_cannot_ask_lets_the_window_close(self):
        self.busy = "scan"
        self.window.evaluate_js.side_effect = RuntimeError("no page")
        self.assertFalse(self.app.on_closing())
        self.window.destroy.assert_called_once()

    def test_a_scan_open_is_asked_about_as_before(self):
        server.Handler.scan = object()
        self.assertFalse(self.app.on_closing())
        self.window.evaluate_js.assert_called_once()


class OneSetUp(unittest.TestCase):
    """What the application and the checkout share (server.editor): the application lacked the longer queue of
    connections and the head start on a scan whose last line is in until 2026-12-22."""

    def check(self, httpd):
        self.addCleanup(httpd.server_close)
        station = server.Handler.station
        self.assertEqual(httpd.request_queue_size, 128)
        self.assertIs(station.on_lines_in, server.lines_in)
        self.assertIsNotNone(station.awake)

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patcher in (mock.patch.object(server.Handler, "station", None, create=True),
                        mock.patch.multiple(server, SETTINGS_FILE=server.SETTINGS_FILE, DEFAULT_SCANS=server.DEFAULT_SCANS), mock.patch.object(scanner, "SCANS", scanner.SCANS),
                        mock.patch.object(scanner, "SCANS", scanner.SCANS)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_application(self):
        app = shell()
        with mock.patch.object(app, "scans_folder", lambda: Path(self.tmp.name)):
            httpd, url = app.serve()
        self.addCleanup(httpd.shutdown)
        self.check(httpd)
        self.assertIn(b"OptiScan", urllib.request.urlopen(url).read())
        self.assertEqual(server.Handler.station.scans, Path(self.tmp.name))

    def test_the_checkout(self):
        with mock.patch.object(server.Server, "serve_forever", side_effect=KeyboardInterrupt), mock.patch("builtins.print"), \
                mock.patch.object(server, "editor", side_effect=server.editor) as made:
            self.assertEqual(server.main(["--port", "0", "--scans", self.tmp.name]), 0)
        made.assert_called_once()
        self.check(server.editor(scanner.Station(scans=Path(self.tmp.name))))


if __name__ == "__main__":
    unittest.main()
