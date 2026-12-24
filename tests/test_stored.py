"""Raw files read so that one taken off the disk is an error and not the end of the program (optiscan/stored.py), and the
folder of the scans told to be a cloud service's (app/desktop.py). No file of these tests is in iCloud."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import desktop  # noqa: E402
import framesjob  # noqa: E402
from livepicture import FINE_PIXELS, STRIP_PIXELS, thin  # noqa: E402
from optiscan import frames, stored  # noqa: E402


class LinesOfAFile(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name) / "pass.raw"
        self.data = np.random.default_rng(1).integers(0, 65536, (50, 8, 3), dtype="<u2")
        self.data.tofile(self.path)

    def test_gives_what_an_array_gives(self):
        lines = stored.Lines(self.path, 8)
        self.assertEqual(len(lines), 50)
        for key in (0, 49, -1, slice(3, 40, 7), slice(5, 5), np.array([4, 4, 9, 2, 3]), np.array([], dtype=int),
                    (np.array([7, 1, 7]), slice(0, None, 2)), (3, slice(None, None, 2))):
            np.testing.assert_array_equal(lines[key], self.data[key], str(key))

    def test_a_file_that_lost_its_end_is_an_error(self):
        lines = stored.Lines(self.path, 8)
        with open(self.path, "r+b") as f:
            f.truncate(30 * 8 * 6)
        np.testing.assert_array_equal(lines[10], self.data[10])
        with self.assertRaises(OSError):
            lines[40]
        with self.assertRaises(IndexError):
            lines[50]

    def test_a_file_that_is_away_is_read_before_it_is_mapped(self):
        self.assertFalse(stored.away(self.path))
        read, real = [], open

        def opened(path, *args, **kwargs):
            read.append(Path(path))
            return real(path, *args, **kwargs)
        with mock.patch.object(stored, "away", return_value=True), mock.patch.object(stored, "open", opened, create=True):
            np.testing.assert_array_equal(stored.mapped(self.path), self.data.ravel())
        self.assertEqual(read, [self.path])


class TheScanBefore(unittest.TestCase):
    """The scan the frames are laid over goes off the disk in the middle of a run: the bus error of issue 31."""

    JOB = """
import sys
sys.path[:0] = [{root!r}, {app!r}]
from pathlib import Path
import numpy as np
import framesjob
from optiscan import frames
job = framesjob.FramesJob(Path("."), [], [], False, True, False, False, True, "")
base = Path({base!r})
with open(base / "pass.raw", "wb") as f:
    f.truncate(job.out_whole * job.width * 6)
job.lay_over(base)
assert job.kept is not None
with open(base / "pass.raw", "r+b") as f:
    f.truncate(0)
rows, fine = [], []
job.fill_up(rows, fine)
assert len(rows) == -(-job.whole // job.k) and len(fine) == -(-job.whole // job.kf)
try:
    job.kept[np.array([5, 6])]
except OSError:
    print("an error")
"""

    def test_the_run_goes_on(self):
        with tempfile.TemporaryDirectory() as d:  # a process of its own: a bus error would end the tests
            done = subprocess.run([sys.executable, "-c", self.JOB.format(root=str(ROOT), app=str(ROOT / "app"), base=d)],
                                  capture_output=True, text=True, cwd=d)
        self.assertEqual((done.returncode, done.stdout.strip()), (0, "an error"), done.stderr)

    def test_its_rows_are_those_of_the_file(self):
        with tempfile.TemporaryDirectory() as d:
            job = framesjob.FramesJob(Path(d), [], [], False, True, False, False, True, "")
            data = np.random.default_rng(2).integers(0, 65536, (job.out_whole, frames.WIDTH, 3), dtype="<u2")
            data.tofile(Path(d) / "pass.raw")
            job.lay_over(Path(d))
            rows, fine = [], []
            job.fill_up(rows, fine, 100)
            job.fill_up(rows, fine)
            np.testing.assert_array_equal(rows, [thin(data[i], STRIP_PIXELS) for i in range(0, job.whole, job.k)])
            np.testing.assert_array_equal(fine, [thin(data[i], FINE_PIXELS) for i in range(0, job.whole, job.kf)])


class TheCloudsFolder(unittest.TestCase):
    def cloud(self, folder, marks=None, optimise="1"):
        with mock.patch.object(desktop, "MAC", True), \
                mock.patch.object(desktop, "_attribute", lambda path, name: (marks or {}).get(str(path))), \
                mock.patch.object(desktop.subprocess, "run", return_value=SimpleNamespace(returncode=0, stdout=optimise + "\n")):
            return desktop.cloud_of(Path(folder))

    def test_a_folder_below_a_marked_one(self):
        marks = {"/Users/x/Documents": b"com.apple.CloudDocs.iCloudDriveFileProvider/1"}
        self.assertEqual(self.cloud("/Users/x/Documents/OptiScan", marks), "iCloud Drive")
        self.assertEqual(self.cloud("/Users/x/OptiScan", marks), "")
        self.assertEqual(self.cloud("/Users/x/Documents/OptiScan", marks, optimise="0"), "")  # nothing is taken off the disk
        self.assertEqual(self.cloud("/Users/x/Documents/OptiScan", {"/Users/x/Documents": b"com.example.drive/1"}), "a cloud service")

    def test_the_clouds_own_folders(self):
        library = Path.home().resolve() / "Library"
        self.assertEqual(self.cloud(library / "Mobile Documents/com~apple~CloudDocs/OptiScan"), "iCloud Drive")
        self.assertEqual(self.cloud(library / "CloudStorage/Dropbox/OptiScan"), "a cloud service")

    def test_only_on_a_mac(self):
        with mock.patch.object(desktop, "MAC", False), mock.patch.object(desktop, "_attribute", side_effect=AssertionError):
            self.assertEqual(desktop.cloud_of(Path("/home/x")), "")

    @unittest.skipUnless(sys.platform == "darwin", "macOS")
    def test_the_attribute_is_read_from_the_system(self):
        with tempfile.NamedTemporaryFile() as f:
            self.assertIsNone(desktop._attribute(Path(f.name), "optiscan.test"))
            subprocess.run(["/usr/bin/xattr", "-w", "optiscan.test", "a mark", f.name], check=True)
            self.assertEqual(desktop._attribute(Path(f.name), "optiscan.test"), b"a mark")


if __name__ == "__main__":
    unittest.main()
