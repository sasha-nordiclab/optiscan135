"""The first lines of a step's log (optiscan/core/runlog.py): which driver wrote it, of which commit, and when."""
import re
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import optiscan
from optiscan.core import runlog
from optiscan.plustek import models

ROOT = Path(__file__).resolve().parents[2]
SHA = "0123456789abcdef0123456789abcdef01234567"


class Io:
    model, step = models.OF8200I, None

    def read_reg(self, reg, brequest=4):
        raise OSError(5, "\u0423\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432\u043e \U0001f50c")   # a system that speaks its own language


class HeaderTests(unittest.TestCase):
    def test_a_log_says_who_wrote_it_and_when(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(runlog, "commit", lambda: "0123456"):
            log = runlog.Logged(Io(), Path(d) / "usb-1.log")
            with self.assertRaises(OSError):
                log.read_reg(1)
            log.close()
            lines = (Path(d) / "usb-1.log").read_text(encoding="utf-8").splitlines()
        self.assertIn("NOTE log opened for the OpticFilm 8200i Ai", lines[0])
        by = re.fullmatch(r"t=\S+ NOTE written by OptiScan (\S+), commit 0123456, (\S+)", lines[1])
        self.assertEqual(by[1], optiscan.__version__)
        when = datetime.fromisoformat(by[2])
        self.assertIsNotNone(when.utcoffset())   # this computer's clock, and how far it is from everybody's
        self.assertLess(abs((datetime.now().astimezone() - when).total_seconds()), 60)
        self.assertIn("\u0423\u0441\u0442\u0440\u043e\u0439\u0441\u0442\u0432\u043e", lines[2])

    def test_the_same_for_a_report(self):
        with mock.patch.object(runlog, "commit", lambda: ""):
            by = runlog.written_by()
            self.assertNotIn("commit", runlog.written_text())
        self.assertEqual((set(by), by["optiscan"], by["commit"]), ({"optiscan", "commit", "time"}, optiscan.__version__, ""))


class CommitTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.git = Path(self.tmp.name) / ".git"
        runlog.commit.cache_clear()
        self.addCleanup(runlog.commit.cache_clear)

    def put(self, name, text):
        path = self.git / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    def test_a_branch_a_packed_one_and_none(self):
        self.put("HEAD", "ref: refs/heads/main\n")
        self.put("packed-refs", "# pack-refs\n")
        self.assertEqual(runlog._head(self.git), "")
        self.put("packed-refs", f"# pack-refs\n{SHA} refs/heads/main\n")
        self.assertEqual(runlog._head(self.git), SHA)
        self.put("refs/heads/main", SHA[::-1] + "\n")
        self.assertEqual(runlog._head(self.git), SHA[::-1])
        self.put("HEAD", SHA + "\n")
        self.assertEqual(runlog._head(self.git), SHA)

    def test_a_worktree(self):
        self.put("refs/heads/side", SHA + "\n")
        self.put("worktrees/w/HEAD", "ref: refs/heads/side\n")
        self.put("worktrees/w/commondir", "../..\n")
        link = Path(self.tmp.name) / "w" / ".git"
        link.parent.mkdir()
        link.write_text(f"gitdir: {self.git / 'worktrees' / 'w'}\n")
        self.assertEqual(runlog._head(link), SHA)

    def test_an_application_carries_it_in_a_file(self):
        for said, shown in ((SHA + "\n", SHA[:7]), ("0123456+\n", "0123456+"), ("\n", ""), ("no commit", "")):
            (Path(self.tmp.name) / runlog.COMMIT_FILE).write_text(said)
            runlog.commit.cache_clear()
            with mock.patch.object(sys, "_MEIPASS", self.tmp.name, create=True):
                self.assertEqual(runlog.commit(), shown)
        (Path(self.tmp.name) / runlog.COMMIT_FILE).unlink()   # one built before there was such a file
        runlog.commit.cache_clear()
        with mock.patch.object(sys, "_MEIPASS", self.tmp.name, create=True):
            self.assertEqual(runlog.commit(), "")

    def test_this_checkout(self):
        try:
            said = subprocess.run(["git", "rev-parse", "HEAD"], cwd=ROOT, capture_output=True, text=True)
        except OSError:
            said = SimpleNamespace(returncode=1)
        if said.returncode or not (ROOT / ".git").exists():
            self.skipTest("not a checkout with git")
        self.assertEqual(runlog.commit(), said.stdout[:7])


if __name__ == "__main__":
    unittest.main()
