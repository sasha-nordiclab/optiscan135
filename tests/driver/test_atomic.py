"""Files written whole or not at all (optiscan/core/atomic.py): a write that fails leaves the old file and no leftover."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from optiscan.core import atomic

ROOT = Path(__file__).resolve().parents[2]

# In a Python of its own, which says where text is opened in the system's encoding (cp1252 on Windows): the program's
# JSON and git's files are UTF-8 wherever they are written and read.
UTF8 = """
import json, pathlib, sys, warnings
sys.path[:0] = [sys.argv[2]]
from app.system import jsonfile
from optiscan.core import atomic, runlog
warnings.simplefilter("error", EncodingWarning)
d = pathlib.Path(sys.argv[1])
atomic.write(d / "scan.json", json.dumps({"name": "Пляж"}, ensure_ascii=False))
assert (d / "scan.json").read_bytes() == '{"name": "Пляж"}'.encode("utf-8")
assert jsonfile.read(d / "scan.json") == {"name": "Пляж"}
(d / "refs" / "heads").mkdir(parents=True)
(d / "HEAD").write_bytes("ref: refs/heads/ветка".encode("utf-8"))
(d / "refs" / "heads" / "ветка").write_bytes(b"0123456789")
assert runlog._head(d) == "0123456789"
"""


class Atomic(unittest.TestCase):
    def test_a_failed_write_keeps_the_old_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "pass.json"
            atomic.write(p, "old")
            with self.assertRaises(OSError):
                with atomic.writing(p, "w") as fh:
                    fh.write("half")
                    raise OSError("no space left on device")
            self.assertEqual(p.read_text(), "old")
            self.assertEqual([q.name for q in Path(d).iterdir()], ["pass.json"])

    def test_text_and_bytes(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "a"
            atomic.write(p, b"\x00\x01")
            self.assertEqual(p.read_bytes(), b"\x00\x01")
            atomic.write(p, "new")
            self.assertEqual(p.read_text(), "new")

    def test_text_is_utf8_whatever_the_system_reads_in(self):
        with tempfile.TemporaryDirectory() as d:
            done = subprocess.run([sys.executable, "-X", "warn_default_encoding", "-c", UTF8, d, str(ROOT)], capture_output=True,
                                  encoding="utf-8", errors="replace")
        self.assertEqual((done.returncode, done.stderr), (0, ""))


class OnWindows(unittest.TestCase):
    """A file somebody has open can neither be renamed over nor removed there; it is tried again for a moment."""

    def refusing(self, name, times):
        real, left = getattr(atomic.os, name), [times]

        def step(*args, **kwargs):
            if left[0]:
                left[0] -= 1
                raise PermissionError(13, "Access is denied")
            return real(*args, **kwargs)
        return mock.patch.object(atomic.os, name, step)

    def test_a_file_open_for_a_moment_is_written_all_the_same(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(atomic, "WAITS", (0, 0, 0)):
            p = Path(d) / "scan.json"
            atomic.write(p, "old")
            with self.refusing("replace", 3):
                atomic.write(p, "new")
            self.assertEqual(p.read_text(), "new")
            with self.refusing("replace", 9), self.assertRaises(PermissionError):
                atomic.write(p, "never")
            self.assertEqual((p.read_text(), [q.name for q in Path(d).iterdir()]), ("new", ["scan.json"]))

    def test_and_removed(self):
        tries = []

        def step():
            tries.append(1)
            if len(tries) < 3:
                raise PermissionError(13, "in use")
        with mock.patch.object(atomic, "WAITS", (0, 0, 0)):
            atomic.patiently(step)
        self.assertEqual(len(tries), 3)
        with tempfile.TemporaryDirectory() as d:
            atomic.remove(Path(d) / "none", missing_ok=True)
            with self.assertRaises(FileNotFoundError):
                atomic.remove(Path(d) / "none")

    def test_elsewhere_a_refusal_is_meant(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(atomic, "WAITS", ()):
            with self.refusing("replace", 1), self.assertRaises(PermissionError):
                atomic.write(Path(d) / "a", "x")


if __name__ == "__main__":
    unittest.main()
