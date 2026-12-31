"""Where things lie in the folder of a scan, and nothing else says it:

    <scan>/pass.raw, infrared.raw, scan.json, cut.json, edit.json ...   the scan itself: every version looks for it there
    <scan>/OptiScan data/app-cache, .../dust-marks                       the program's working copies
    <scan>/Export/<format>/                                              what the person exported beside the scan

Up to 0.3.6 app-cache and dust-marks lay beside pass.raw and the exports in "export". Such a folder is read and written
where its things lie (cache, dust) until `tidy` has put them away.
"""

from __future__ import annotations

import os
import shutil
import time
from pathlib import Path

from app.system import jsonfile
from optiscan.core import atomic

DATA, CACHE, DUST = "OptiScan data", "app-cache", "dust-marks"
EXPORT, EXPORT_BEFORE = "Export", "export"
MARKS = "marks.json"  # in DUST: what the person painted


def _at(folder: Path, name: str) -> Path:
    here, before = Path(folder) / DATA / name, Path(folder) / name
    return before if not here.exists() and before.exists() else here


def cache(folder: Path) -> Path:
    return _at(folder, CACHE)


def dust(folder: Path) -> Path:
    return _at(folder, DUST)


def export(folder: Path) -> Path:
    return Path(folder) / EXPORT


def aside(folder: Path) -> list:
    """Marks a person painted in an earlier version after this one had put theirs away (tidy): in no other scan."""
    return sorted((Path(folder) / DATA).glob(f"{DUST} *"))


def _painted(place: Path) -> bool:
    """Whether marks of a person may lie in a dust-marks folder: else all of it is made again from the scan."""
    for name in (MARKS, f"{MARKS}.bak"):
        if (place / name).exists():
            doc = jsonfile.read(place / name)
            told = doc.get("frames")
            if not isinstance(told, dict) or doc.get("aside") or any(not isinstance(e, dict) or e.get("marks") for e in told.values()):
                return True
    return False


def tidy(folder: Path) -> list:
    """The folder of a scan made up to 0.3.6 as it is now: renames inside it, nothing copied. What was done, for the log."""
    folder, done = Path(folder), []

    def move(a: Path, b: Path) -> None:
        atomic.patiently(lambda: os.rename(a, b))
        done.append(f"{a.relative_to(folder)} is {b.relative_to(folder)}")

    with jsonfile.changing:  # what a scan took over from the one before is written under it too (later.carry)
        try:
            names = {e.name for e in os.scandir(folder) if e.is_dir(follow_symlinks=False)}
            if names & {CACHE, DUST}:
                (folder / DATA).mkdir(exist_ok=True)
            if CACHE in names:
                if (folder / DATA / CACHE).exists():  # an earlier version was here since: a cache is made again
                    shutil.rmtree(folder / CACHE, ignore_errors=True)
                else:
                    move(folder / CACHE, folder / DATA / CACHE)
            if DUST in names:
                now, old = folder / DATA / DUST, folder / DUST
                aside = folder / DATA / f"{DUST} {time.strftime('%Y%m%d-%H%M%S')}"
                if now.exists() and _painted(now) and _painted(old):
                    move(old, aside)  # both were worked in: ours holds, the other is kept, and the Dust window says so
                elif now.exists() and not _painted(old):
                    shutil.rmtree(old, ignore_errors=True)  # working copies only: gigabytes that would be kept for ever
                else:
                    if now.exists():
                        shutil.rmtree(now, ignore_errors=True)
                    move(old, now)
            if EXPORT_BEFORE in names and EXPORT not in names:
                move(folder / EXPORT_BEFORE, folder / EXPORT)
        except OSError:  # a disk that cannot be written, a file held open on Windows: it is used where it lies
            pass
    return done
