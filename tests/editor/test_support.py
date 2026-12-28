"""The log, the report of a problem, the look for a newer release and the links of app/system/support.py, without a network."""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from app.system import support
from optiscan.core import runlog
from optiscan.plustek import models

ROOT = Path(__file__).resolve().parents[2]


def release(tag="v9.9.9", url=None, body="notes"):
    return {"tag_name": tag, "html_url": url or f"https://github.com/{support.REPO}/releases/tag/{tag}", "body": body}


class NumbersTests(unittest.TestCase):
    def test_numbers(self):
        self.assertEqual(support.numbers("v0.10.2"), (0, 10, 2))
        self.assertGreater(support.numbers("0.10.2"), support.numbers("0.9"))
        self.assertEqual(support.numbers("1.2.0rc1"), (1, 2, 0))
        self.assertEqual(support.numbers("V1.0"), (1, 0))
        self.assertEqual(support.numbers("junk"), ())


class CheckUpdateTests(unittest.TestCase):
    def setUp(self):
        support._checked = None
        self.addCleanup(setattr, support, "_checked", None)

    def test_newer_same_older(self):
        got = support.check_update(True, fetch=lambda u: release("v0.2.0"), current="0.1.0")
        self.assertTrue(got["newer"])
        self.assertEqual((got["current"], got["latest"]), ("0.1.0", "0.2.0"))
        self.assertFalse(support.check_update(True, fetch=lambda u: release("v0.1.0"), current="0.1.0")["newer"])
        self.assertFalse(support.check_update(True, fetch=lambda u: release("v0.0.9"), current="0.1.0")["newer"])

    def test_asks_the_latest_release_url(self):
        fetch = mock.Mock(return_value=release())
        support.check_update(True, fetch=fetch, current="0.1.0")
        fetch.assert_called_once_with(support.LATEST)

    def test_error_is_said_not_raised(self):
        def boom(url):
            raise OSError("no network")
        got = support.check_update(True, fetch=boom, current="0.1.0")
        self.assertEqual(set(got), {"current", "error"})
        self.assertIn("no network", got["error"])

    def test_foreign_release_link_is_replaced(self):
        got = support.check_update(True, fetch=lambda u: release(url="https://evil.example/x"), current="0.1.0")
        self.assertEqual(got["url"], support.LINKS["releases"])
        got = support.check_update(True, fetch=lambda u: release(url=f"https://github.com/{support.REPO}-evil/x"), current="0.1.0")
        self.assertEqual(got["url"], support.LINKS["releases"])
        own = f"https://github.com/{support.REPO}/releases/tag/v9"
        self.assertEqual(support.check_update(True, fetch=lambda u: release(url=own), current="0.1.0")["url"], own)

    def test_cache(self):
        fetch = mock.Mock(return_value=release())
        support.check_update(fetch=fetch, current="0.1.0")
        support.check_update(fetch=fetch, current="0.1.0")
        self.assertEqual(fetch.call_count, 1)
        support.check_update(True, fetch=fetch, current="0.1.0")
        self.assertEqual(fetch.call_count, 2)


class LinkTests(unittest.TestCase):
    def setUp(self):
        support._checked = None
        self.addCleanup(setattr, support, "_checked", None)

    def test_unknown_opens_nothing(self):
        with mock.patch("webbrowser.open") as op:
            self.assertFalse(support.open_link("nope"))
            self.assertFalse(support.open_link(""))
        op.assert_not_called()

    def test_support(self):
        with mock.patch("webbrowser.open") as op:
            self.assertTrue(support.open_link("support"))
        op.assert_called_once_with("https://ko-fi.com/nordiclab")

    def test_the_guide_is_the_file_the_repository_has(self):
        with mock.patch("webbrowser.open") as op:
            self.assertTrue(support.open_link("guide"))
        url = op.call_args.args[0]
        self.assertTrue((Path(__file__).resolve().parents[2] / url.split("/blob/main/")[1]).is_file(), url)

    def test_release_uses_the_last_check(self):
        with mock.patch("webbrowser.open") as op:
            support.open_link("release")
            support._checked = {"url": "https://github.com/x/y/"}
            support.open_link("release")
        self.assertEqual([c.args[0] for c in op.call_args_list], [support.LINKS["releases"], "https://github.com/x/y/"])


class LogAndReportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name) / "logs"
        saved = (sys.stdout, sys.stderr, sys.excepthook, threading.excepthook)

        def restore():
            sys.stdout, sys.stderr, sys.excepthook, threading.excepthook = saved
        self.addCleanup(restore)

    def test_report(self):
        self.folder.mkdir()
        home = str(Path.home())
        (self.folder / support.LOG_NAME).write_text(f"opened {home}/Documents/x\n")
        path = support.report({"state": "ready", "n": 3}, folder=self.folder)
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
            self.assertIn("report.txt", names)
            self.assertIn(support.LOG_NAME, names)
            log = z.read(support.LOG_NAME).decode()
            text = z.read("report.txt").decode()
        self.assertNotIn(home, log)
        self.assertIn("~/Documents/x", log)
        self.assertEqual(json.loads(text.split("Scanner:\n", 1)[1]), {"state": "ready", "n": 3})

    def test_report_without_log_or_state(self):
        path = support.report(None, folder=self.folder)
        with zipfile.ZipFile(path) as z:
            self.assertEqual(z.namelist(), ["report.txt"])
            self.assertIn("not asked", z.read("report.txt").decode())

    def test_start_log(self):
        path = support.start_log(self.folder)
        self.assertEqual(path, self.folder / support.LOG_NAME)
        print("hello log")
        text = path.read_text()
        self.assertIn(f"OptiScan 135 {support.__version__}", text)
        self.assertIn("hello log", text)

    def test_log_is_rotated(self):
        self.folder.mkdir()
        (self.folder / support.LOG_NAME).write_text("x" * 100)
        with mock.patch.object(support, "LOG_LIMIT", 10):
            path = support.start_log(self.folder)
        self.assertEqual((self.folder / (support.LOG_NAME + ".1")).read_text(), "x" * 100)
        self.assertNotIn("xxxx", path.read_text())

    def test_start_log_unwritable(self):
        blocker = Path(self.tmp.name) / "file"
        blocker.write_text("")
        self.assertIsNone(support.start_log(blocker / "sub"))

    def test_what_the_person_was_told_is_in_the_log(self):
        path = support.start_log(self.folder)
        support.note("Stopped.\nPush the holder in")
        support.note("x" * 9000)
        lines = path.read_text().splitlines()[-2:]
        self.assertRegex(lines[0], r"^\d\d:\d\d:\d\d Stopped\. Push the holder in$")
        self.assertLessEqual(len(lines[1]), support.NOTE_MOST + 9)
        with mock.patch.object(sys, "stdout", None):
            support.note("nobody to tell")   # nothing is raised into the station's work

    def test_the_report_says_which_code_ran(self):
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: "8200i-start,load,nonsense"}), \
                mock.patch.object(runlog, "commit", lambda: "0123abc"):
            text = support.system_text()
        self.assertIn(f"OptiScan 135 {support.__version__} (from source, commit 0123abc)", text)
        self.assertIn("trial steps: 8200i-start, load\n", text)
        self.assertNotIn("trial", support.system_text())


class StepLogTests(unittest.TestCase):
    """The logs of the steps sent to a 135i, 8200i or 8300i in the zip of a report."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder, self.scans = Path(self.tmp.name) / "logs", Path(self.tmp.name) / "scans"
        self.at = 1_700_000_000

    def put(self, name, data=b"x"):
        """A file of the scans folder, each newer than the one before."""
        path = self.scans / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        self.at += 60
        os.utime(path, (self.at, self.at))
        return name

    def report(self, state=None):
        with zipfile.ZipFile(support.report(state, folder=self.folder, scans=self.scans)) as z:
            return {name: z.read(name) for name in z.namelist()}

    def test_the_logs_go_and_no_picture_does(self):
        wanted = [self.put("135i-logs/20261221-180000/usb-20261221-180000-load.log"), self.put("8300i-logs/a-start/8300i-start.json", "{}"),
                  self.put("8200i-logs/b-frame/pass.json", "{}"), self.put("8200i-logs/b-frame/lines-7.bin", bytes(range(256)))]
        for name in ("8200i-logs/b-frame/pass.raw", "8200i-logs/b-frame/small-colour.raw", "8200i-logs/b-frame/infrared.raw", "8200i-logs/b-frame/frame.tif",
                     "8200i-logs/b-frame/usb-1.log.bulk", "8200i-logs/b-frame/pass.bin", "20261221-190000/scan.json", "20261221-190000/pass.raw", "editor.json"):
            self.put(name)
        held = self.report()
        self.assertEqual(set(held), {"report.txt", *wanted})
        self.assertEqual(held["8200i-logs/b-frame/lines-7.bin"], bytes(range(256)))

    def test_the_person_reads_first_what_goes(self):
        self.folder.mkdir()
        (self.folder / support.LOG_NAME).write_text("a run\n")
        self.put("8200i-logs/b-frame/pass.json", "{}")
        self.put("8200i-logs/c-frame/usb-1.log", "NOTE\n")
        said = support.contents(self.scans, self.folder)
        held = self.report({"state": "ready"})
        self.assertEqual(said["files"], list(held))
        self.assertEqual(said["bytes"], 7)
        self.assertIn("8200i-logs: 2 files of 2 steps", said["text"])
        self.assertNotIn("135i-logs", said["text"])
        text = held["report.txt"].decode()
        self.assertIn(said["text"], text)
        self.assertEqual(json.loads(text.split("Scanner:\n", 1)[1]), {"state": "ready"})

    def test_the_newest_go_and_the_rest_is_counted(self):
        names = [self.put(f"8200i-logs/{i}/usb-{i}.log", b"y" * 100) for i in range(5)]
        lines = [self.put(f"8200i-logs/{i}/lines-7.bin", b"z" * 100) for i in range(5)]
        with mock.patch.object(support, "TEXTS_MOST", 250), mock.patch.object(support, "LINES_MOST", 100):
            held = self.report()
        self.assertEqual([name for name in held if name != "report.txt"], [lines[4], names[4], names[3]])
        self.assertIn("7 more files of these logs stay out", held["report.txt"].decode())

    def test_a_scans_folder_without_logs_and_none_at_all(self):
        self.assertEqual(support.step_logs(self.scans), ({}, 0))
        self.assertEqual(support.contents(None, self.folder)["files"], ["report.txt"])

    @unittest.skipIf(sys.platform == "win32", "making a link needs a right of its own there")
    def test_a_link_is_not_followed(self):
        self.put("8200i-logs/a/usb-1.log")
        (self.scans / "8200i-logs" / "a" / "other.log").symlink_to(Path(__file__))
        self.assertEqual(list(support.step_logs(self.scans)[0]), ["8200i-logs/a/usb-1.log"])

    def test_the_persons_name_is_taken_out(self):
        for home, texts in {
            Path("/Users/anna.b"): {"/Users/anna.b/x": "~/x", "/Volumes/anna.b/x and anna.b": "/Volumes/user/x and anna.b", "/Volumes/annaxb": "/Volumes/annaxb",
                                    "/Volumes/anna.b2": "/Volumes/anna.b2"},
            Path("/Users/\u0410\u043d\u043d\u0430"): {json.dumps({"p": "/Users/\u0410\u043d\u043d\u0430/x"}): '{"p": "~/x"}',
                                                       json.dumps("/Volumes/\u0410\u043d\u043d\u0430/x"): '"/Volumes/user/x"'},
            Path("/"): {"/usr/lib": "/usr/lib"},
        }.items():
            with mock.patch.object(support.Path, "home", return_value=home):
                for text, clean in texts.items():
                    self.assertEqual(support.private(text), clean)
        name = self.put("135i-logs/a/usb-1.log", f"NOTE failed: {Path.home()}/x")
        self.assertEqual(self.report()[name], b"NOTE failed: ~/x")


class PageErrorTests(unittest.TestCase):
    def setUp(self):
        for name, value in (("_page_times", support.deque(maxlen=support.PAGE_ERRORS)), ("_page_dropped", 0)):
            patch = mock.patch.object(support, name, value)
            patch.start()
            self.addCleanup(patch.stop)
        self.out = io.StringIO()

    def tell(self, now=1000.0, **said):
        with mock.patch.object(sys, "stdout", self.out), mock.patch.object(support.time, "monotonic", lambda: now):
            return support.page_error(said)

    def test_an_error_with_its_stack(self):
        self.assertTrue(self.tell(message="x is not\na function", where="scanner.js:12:3", stack="TypeError\n\n  at draw (scanner.js:12)"))
        lines = [line[9:] for line in self.out.getvalue().splitlines()]
        self.assertEqual(lines, ["page error: x is not a function (scanner.js:12:3)", "page error: TypeError", "page error: at draw (scanner.js:12)"])

    def test_lengths_are_capped_and_anything_is_taken(self):
        self.tell(message="m" * 10_000, stack="s" * 10_000, where=["a", 1])
        self.assertLess(len(self.out.getvalue()), 2 * support.PAGE_MESSAGE + support.PAGE_STACK + 200)
        self.assertTrue(self.tell())
        self.assertIn("no message", self.out.getvalue())

    def test_a_page_that_fails_all_the_time_does_not_fill_the_log(self):
        self.assertEqual([self.tell(message=str(i)) for i in range(support.PAGE_ERRORS + 5)], [True] * support.PAGE_ERRORS + [False] * 5)
        self.assertEqual(len(self.out.getvalue().splitlines()), support.PAGE_ERRORS)
        self.assertTrue(self.tell(1000.0 + support.PAGE_SECONDS, message="later"))
        self.assertIn("later; 5 more were not written", self.out.getvalue())


if __name__ == "__main__":
    unittest.main()
