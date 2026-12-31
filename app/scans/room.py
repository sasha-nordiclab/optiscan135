"""The room on the disk of the scans: how much is free, and which scans are only earlier copies.

Every scan of frames is a folder with the whole strip in it, the frames scanned before as well. A strip scanned frame by frame so
leaves a folder a scan, and all but the last may hold nothing of its own. Such a copy is told by its pixels, not by its name:
every frame of it lies in a newer scan of the same film, the same to the last bit. Nothing is removed without being asked for.
"""

from __future__ import annotations

import os
import shutil
from pathlib import Path

from app.scanning.joins import CUT_FILE
from app.scanning.later import stamp
from app.scans.projects import exports_inside, link_inside, scan_label
from app.system import jsonfile, scanfolder
from optiscan.film import frames

LOW = 10 * 10**9  # bytes free: below it the page says so. A strip at 3600 with OptiScan and infrared asks for about as much
LOOKS = 40        # lines of a frame compared when the copies are only listed


def disk(scans: Path) -> dict:
    """{"free", "total", "low"} of the disk the scans are on; {} when it cannot be asked."""
    at = next((p for p in (scans, *scans.parents) if p.exists()), scans)
    try:
        d = shutil.disk_usage(at)
    except OSError:
        return {}
    return {"free": d.free, "total": d.total, "low": d.free < LOW}


def taken(folder: Path) -> int:
    """The bytes the folder takes on the disk. On APFS files share what they have in common: removing it may give less."""
    total = 0
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                s = os.lstat(os.path.join(root, name))
            except OSError:
                continue
            total += s.st_blocks * 512 if hasattr(s, "st_blocks") else s.st_size
    return total


def _windows(folder: Path, about: dict) -> list:
    """The lines (first, after) of the frames of a scan: as they were scanned ("whole", joins.with_cut), as they are listed, and as
    the person cut them."""
    entries = [f for f in about.get("frames", []) if isinstance(f, dict)] if isinstance(about.get("frames"), list) else []
    listed = [f.get("window") for f in entries]
    cut = jsonfile.read(folder / CUT_FILE).get("windows")
    whole = [w for w in [*listed, *(f.get("whole") for f in entries), *(cut if isinstance(cut, list) else [])] if isinstance(w, list) and len(w) == 4]
    return [(int(w[0]), int(w[1])) for w in whole] if listed and all(listed) else []


def _same(a: Path, b: Path, line_bytes: int, spans: list, every: bool) -> bool:
    """Whether two files have the same bytes on the lines of `spans`: all of them, or LOOKS lines of each."""
    if not a.exists():
        return True  # nothing there to lose
    try:
        if a.stat().st_size != b.stat().st_size:
            return False
        with open(a, "rb") as f, open(b, "rb") as g:
            for lo, hi in spans:
                step, count = (256, 256) if every else (max(1, (hi - lo) // LOOKS), 1)
                # the last line too: up to 0.3.5 the pass of a frame added beside it went over the edge of a frame
                for at in (*range(max(0, lo), hi, step), hi - 1):
                    size = min(count, hi - at) * line_bytes
                    f.seek(at * line_bytes), g.seek(at * line_bytes)
                    if f.read(size) != g.read(size):
                        return False
    except OSError:
        return False
    return True


def _asides(folder: Path) -> list:
    aside = jsonfile.read(scanfolder.dust(folder) / "marks.json").get("aside")
    return aside if isinstance(aside, list) else []


def _since(old: Path, newer: list) -> int:
    """Up to when what the person changed in the scan `old` was copied into the `newer` ones of its film (stamp): as they
    noted it ("took", later.py), else when the first of them was put together."""
    said = [jsonfile.read(d / "scan.json").get("took") for d in newer]
    noted = [t[old.name] for t in said if isinstance(t, dict) and isinstance(t.get(old.name), int)]
    return max(noted) if noted else (newer[0] / "pass.raw").stat().st_mtime_ns


def held_by(old: Path, new: Path, every: bool = False) -> bool:
    """Whether the scan `new` has everything the scanner read for the scan `old`: every frame of it, to the last bit
    (`every`: all lines are compared, else some)."""
    was, now = jsonfile.read(old / "scan.json"), jsonfile.read(new / "scan.json")
    if not was.get("of") or was.get("of") != now.get("of") or was.get("dpi") != now.get("dpi") or old == new:
        return False
    number = lambda d: {f.get("number") for f in d.get("frames", []) if isinstance(f, dict)}  # noqa: E731
    spans = _windows(old, was)
    if not spans or not number(was) <= number(now) or any(a not in _asides(new) for a in _asides(old)):
        return False
    width = frames.pass_width(old / "pass.raw")
    return (width == frames.pass_width(new / "pass.raw")
            and _same(old / "pass.raw", new / "pass.raw", width * 6, spans, every)
            and _same(old / "infrared.raw", new / "infrared.raw", width * 2, spans, every))


def copies(scans: Path, keep=(), every: bool = False, only=None) -> list:
    """The scans of the folder that a newer one holds whole: [(folder, the newer one)], the oldest first. `keep`: names of
    folders in use, never told; `only`: names, when not all are asked about."""
    try:
        folders = sorted(d for d in scans.iterdir() if (d / "pass.raw").is_file() and not d.is_symlink())
    except OSError:
        return []
    of: dict = {}
    for d in folders:
        if (film := jsonfile.read(d / "scan.json").get("of")) and isinstance(film, str):
            of.setdefault(film, []).append(d)
    out = []
    for group in of.values():
        for i, old in enumerate(group):
            if old.name in keep or (only is not None and old.name not in only):
                continue
            later_ones = group[i + 1:]
            if not later_ones or max(stamp(old)) > _since(old, later_ones):  # a correction made in it since is nowhere else
                continue
            newer = next((new for new in reversed(later_ones) if held_by(old, new, every)), None)
            if newer and not exports_inside(old, scans) and not link_inside(old) and not scanfolder.aside(old):
                out.append((old, newer))
    return sorted(out)


def listed(scans: Path, keep=()) -> list:
    """The copies for the page: [{"name", "label", "bytes", "in": the label of the scan that holds it}]."""
    def label(d: Path) -> str:
        width = frames.pass_width(d / "pass.raw")
        return scan_label(d.name, (d / "pass.raw").stat().st_size // (width * 6), width)
    return [{"name": old.name, "label": label(old), "bytes": taken(old), "in": label(new)} for old, new in copies(scans, keep)]


def remove(scans: Path, names, keep=()) -> list:
    """Removes the copies named, each compared line for line once more just before: the names that are gone. The oldest goes
    first, and each only while the scan that holds it is there."""
    gone = []
    for name in sorted(set(names)):
        for old, _ in copies(scans, keep, every=True, only={name}):
            shutil.rmtree(old)
            gone.append(old.name)
    return gone
