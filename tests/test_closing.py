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
from optiscan import moves  # noqa: E402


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
        self.assertEqual((moves.select, moves.percent), (moves.DEFAULT, moves.FAST_PERCENT))

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        for patcher in (mock.patch.object(server.Handler, "station", None, create=True), mock.patch.multiple(moves, select=moves.select, percent=moves.percent),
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
