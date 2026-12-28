"""All the tests in several processes at once: `python tests/run.py [-j N] [test_page.py ...]`.

The tests lie in folders (tests/README.md) and a file is named without its folder. The same tests as
`python -m unittest discover -s tests -t .`, which goes on working and takes about three times as long:
much of the time is waiting for simulated passes. Every process loads all the files, as the one process does, and
takes the next few tests of a class when it is done with the last ones; a class with a setUpClass stays whole. The run
fails when a test fails, when a file does not load, when a process dies, and when fewer tests ran than there are.
The temporary files of a run lie in one folder of its own, which goes with the run: `own_folder`."""

import argparse
import ctypes
import faulthandler
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from concurrent.futures import ProcessPoolExecutor, as_completed
from concurrent.futures.process import BrokenProcessPool
from multiprocessing import get_context
from pathlib import Path

HERE = Path(__file__).resolve().parent
AT_ONCE = 6     # tests of a class one process takes before it looks for the next
STUCK = 300.0   # seconds after which a part says where it hangs and ends the run
FIRST = ("FrameByFrame", "RoundsOfTheTester", "AFilmThroughTheStation")  # the longest classes: begun last they would be waited for
LITTLE = 12 << 30  # bytes: with less (a computer of 8 GB) two processes; six ran into the watchdog there (issue 29)
OWN = "optiscan-tests-"  # the folder of a run's temporary files in the system's one, the number of its process after it
_tests = {}     # of this process: id -> test


def gone(pid: int) -> bool:
    """Whether no process has this number. Asked the POSIX way only: on Windows os.kill would end the process."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        pass
    return False


def own_folder() -> Path:
    """A new folder for every temporary file of this run; the processes of the tests and what they start are told of it.

    A test removes its own temporary folder when its process ends well. A process that is ended does not: the watchdog
    (`STUCK`), a pool that broke (its other processes are ended with it), a run stopped from outside. Each such run left
    up to some gigabytes of made-up scans in the system's temporary folder, 8 GB in two days of 2026-12. So the run
    removes its folder when it is over, however it went, and when it begins the folders of runs whose process is gone."""
    base = Path(tempfile.gettempdir())
    if os.name == "posix":
        for left in base.glob(OWN + "*"):
            pid = left.name[len(OWN):]
            if pid.isdigit() and gone(int(pid)):
                shutil.rmtree(left, ignore_errors=True)
    folder = base / f"{OWN}{os.getpid()}"
    shutil.rmtree(folder, ignore_errors=True)  # of a run long gone that had this number
    folder.mkdir()
    for name in ("TMPDIR", "TEMP", "TMP"):  # what tempfile reads, in its order; node and Chrome read them too
        os.environ[name] = str(folder)
    tempfile.tempdir = None  # asked again, in this process too
    return folder


def memory() -> int:
    """The memory of this computer in bytes, 0 when the system does not say (app/system/memory.py's way, this file standing alone)."""
    try:
        if sys.platform == "win32":
            class Status(ctypes.Structure):
                _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [(k, ctypes.c_uint64) for k in "abcdefg"]
            s = Status(length=ctypes.sizeof(Status))
            return int(s.a) if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(s)) else 0
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError):
        return 0


def jobs_by_default(total: int, cores: int | None, ci: bool = False) -> int:
    """Processes when -j says nothing: one a core from 2 to 6, two with little memory (`total`, 0: not known). Not so
    on a build server (`ci`): GitHub's Mac has 7 GB and nothing else to hold, its three processes pass, and with two the
    run would not fit the time its job is given."""
    return max(2, min(2 if 0 < total < LITTLE and not ci else 6, cores or 2))


def each(suite):
    for t in suite:
        yield from each(t) if isinstance(t, unittest.TestSuite) else (t,)


def load(files) -> dict:
    """Every test of `files` (none: of all), by id, in the order unittest runs them."""
    if str(HERE.parent) not in sys.path:
        sys.path.insert(0, str(HERE.parent))
    found = {}
    for name in files or ["test_*.py"]:
        for t in each(unittest.TestLoader().discover(str(HERE), pattern=name, top_level_dir=str(HERE.parent))):
            found[t.id()] = t
    return found


def begin(files) -> None:
    _tests.update(load(files))


def part(ids: list) -> tuple:
    """(tests run, tests skipped, all is well, what the failures say) of these tests."""
    faulthandler.dump_traceback_later(STUCK, exit=True)
    said = io.StringIO()
    result = unittest.TextTestRunner(said, verbosity=0, buffer=True).run(unittest.TestSuite(_tests[i] for i in ids))
    faulthandler.cancel_dump_traceback_later()
    return result.testsRun, len(result.skipped), result.wasSuccessful(), "" if result.wasSuccessful() else said.getvalue()


def parts(tests: dict) -> list:
    """The tests as lists of ids, each for one process at a time, the longest classes first."""
    classes = {}
    for i, t in tests.items():
        classes.setdefault(type(t), []).append(i)
    out = []
    for cls in sorted(classes, key=lambda c: FIRST.index(c.__name__) if c.__name__ in FIRST else len(FIRST)):
        ids = classes[cls]
        whole = cls.setUpClass.__func__ is not unittest.TestCase.setUpClass.__func__
        step = len(ids) if whole else AT_ONCE
        out += [ids[k : k + step] for k in range(0, len(ids), step)]
    return out


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="*", help="test files by name (default: all)")
    jobs = jobs_by_default(memory(), os.cpu_count(), bool(os.environ.get("CI")))
    ap.add_argument("-j", "--jobs", type=int, default=jobs, help="processes (default %(default)s)")
    args = ap.parse_args(argv)
    for name in args.files:
        if not any(HERE.rglob(name)):  # a slip in a name would pass as "OK" beside files that are there
            ap.error(f"no test file {name} in {HERE}")
    folder = own_folder()
    ran = skipped = 0
    left, bad = {}, []
    try:
        began, tests = time.monotonic(), load(args.files)
        with ProcessPoolExecutor(args.jobs, mp_context=get_context("spawn"), initializer=begin, initargs=(args.files,)) as pool:
            for ids in parts(tests):
                left[pool.submit(part, ids)] = ids
            for f in as_completed(list(left)):
                try:
                    n, s, well, said = f.result()
                except BrokenProcessPool:
                    break
                ids = left.pop(f)
                ran, skipped = ran + n, skipped + s
                if not well:
                    bad.append(ids)
                    print(said, flush=True)
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    if left:
        print("A process of the tests died or hung; these were not finished:\n  " + "\n  ".join(i for ids in left.values() for i in ids))
    well = not bad and not left and ran == len(tests) > 0
    print("%d of %d tests ran in %d processes, %d skipped, %.0f s: %s"
          % (ran, len(tests), args.jobs, skipped, time.monotonic() - began, "OK" if well else "FAILED"))
    return 0 if well else 1


if __name__ == "__main__":
    sys.exit(main())
