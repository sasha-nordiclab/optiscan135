"""tests/run.py, on test files made up for it: it must not say OK when something was not run or did not pass."""

import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parents[1]  # tests/
GOOD = "import unittest\nclass Good(unittest.TestCase):\n    def test_a(self): pass\n    def test_b(self): self.skipTest('no')\n"


def runner():
    """tests/run.py as a module of its own: tools/tester has a run.py too."""
    spec = importlib.util.spec_from_file_location("tests_run", HERE / "run.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class TheRunner(unittest.TestCase):
    def setUp(self):
        self.env = {}  # more of the environment for the run of `run_on`

    def run_on(self, *names, **files):
        with tempfile.TemporaryDirectory() as folder:
            tests = Path(folder) / "tests"
            tests.mkdir()
            (tests / "__init__.py").touch()
            shutil.copy(HERE / "run.py", tests)
            for name, text in files.items():
                (tests / f"test_{name}.py").write_text(text)
            r = subprocess.run([sys.executable, str(tests / "run.py"), "-j", "2", *names], capture_output=True, text=True, timeout=120,
                               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **self.env})
            return r.returncode, r.stdout + (r.stderr if names else "")

    def test_little_memory_means_two_processes(self):
        run = runner()
        self.assertGreater(run.memory(), 1 << 30)  # this computer says how much it has
        for gib, cores, jobs in ((8, 8, 2), (7, 3, 2), (16, 8, 6), (16, 4, 4), (48, 12, 6), (8, 1, 2), (0, 8, 6), (32, None, 2)):
            with self.subTest(gib=gib, cores=cores):
                self.assertEqual(run.jobs_by_default(gib << 30, cores), jobs)
        self.assertEqual(run.jobs_by_default(7 << 30, 3, ci=True), 3)  # GitHub's Mac: as before

    def test_all_well(self):
        code, said = self.run_on(good=GOOD, more=GOOD.replace("Good", "More"))
        self.assertEqual(code, 0, said)
        self.assertIn("4 of 4 tests ran in 2 processes, 2 skipped", said)
        self.assertIn("OK", said)

    def test_a_failure_an_error_of_the_class_and_a_file_that_does_not_load(self):
        for what, text in {"a failing one": "import unittest\nclass Bad(unittest.TestCase):\n    def test_it(self): self.assertEqual(1, 'a failing one')\n",
                           "a class that is not set up": "import unittest\nclass Bad(unittest.TestCase):\n    @classmethod\n    def setUpClass(cls): "
                                                         "raise OSError('a class that is not set up')\n    def test_it(self): pass\n",
                           "a file that does not load": "raise OSError('a file that does not load')\n"}.items():
            with self.subTest(what):
                code, said = self.run_on(good=GOOD, bad=text)
                self.assertEqual(code, 1)
                self.assertIn(what, said)
                self.assertIn("FAILED", said.splitlines()[-1])

    def test_a_file_that_is_not_there_is_told(self):
        code, said = self.run_on("test_good.py", "test_slip.py", good=GOOD)
        self.assertNotEqual(code, 0)
        self.assertIn("no test file test_slip.py", said)

    def test_a_process_that_dies_and_no_tests_at_all(self):
        code, said = self.run_on(good=GOOD, bad="import os, unittest\nclass Bad(unittest.TestCase):\n    def test_it(self): os._exit(0)\n")
        self.assertEqual(code, 1)
        self.assertIn("test_bad.Bad.test_it", said)
        self.assertEqual(self.run_on()[0], 1)

    def test_what_tests_leave_in_the_temporary_folder_goes_with_the_run(self):
        """A test that never removes its folder, and one whose process is ended holding one: neither stays. Nor does the
        folder of a run that was stopped from outside, once the next run begins."""
        leaves = ("import os, tempfile, unittest\nfrom pathlib import Path\nclass Leaves(unittest.TestCase):\n    def test_it(self):\n"
                  "        with open(os.environ['SAID'], 'a') as f:\n            f.write(tempfile.mkdtemp() + '\\n')\n")
        with tempfile.TemporaryDirectory() as temp:
            temp = Path(temp).resolve()
            ended = subprocess.Popen([sys.executable, "-c", ""])
            ended.wait()
            stopped, running = temp / f"optiscan-tests-{ended.pid}", temp / f"optiscan-tests-{os.getpid()}"
            for run in (stopped, running):
                (run / "tmpabc").mkdir(parents=True)
            self.env = {"TMPDIR": str(temp), "TEMP": str(temp), "TMP": str(temp), "SAID": str(temp / "said.txt")}
            for end, code in (("", 0), ("        os._exit(0)\n", 1)):  # a run that ends well, a run with a process that dies
                self.assertEqual(self.run_on(leaves=leaves + end)[0], code)
            made = [Path(line) for line in (temp / "said.txt").read_text().splitlines()]
            self.assertEqual(len(made), 2)
            for folder in made:
                self.assertEqual(folder.parent.parent, temp)  # in the folder of the run, not beside it
                self.assertTrue(folder.parent.name.startswith("optiscan-tests-"), folder)
            left = sorted(p.name for p in temp.iterdir())
            self.assertEqual(left, sorted(["said.txt", running.name] + ([] if os.name == "posix" else [stopped.name])))


if __name__ == "__main__":
    unittest.main()
