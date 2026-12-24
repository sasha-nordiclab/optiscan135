"""Raw files of a scan read so that a file taken off the disk is an error, not the end of the program.

A folder kept by iCloud Drive (on many Macs Documents is one) may lose the contents of its files while the program runs:
macOS sends them away to make room, and gigabytes written in minutes are just when it needs room. A file that is mapped
(np.memmap) then ends the program with a bus error at the next page that is read, in the middle of a pass, with the
holder inside (sipkewoudstra, issue 31, 2026-12-24). A file that is read is brought back by the system, or gives an OSError.

What is read while the scanner works is read by `Lines`; what is mapped after it goes through `mapped`, which brings the
file back first. Neither has met a file that iCloud took away: tried on files cut short under the program.
"""

from __future__ import annotations

import errno
import os
from pathlib import Path

import numpy as np

SF_DATALESS = 0x40000000  # of st_flags (macOS, sys/stat.h): the contents are not on this disk


def away(path: Path) -> bool:
    """Whether the contents of `path` are not on the disk now."""
    return bool(getattr(os.stat(path), "st_flags", 0) & SF_DATALESS)


def here(path: Path) -> Path:
    """`path`, its contents on the disk: read through once when they were away."""
    if away(path):
        with open(path, "rb", buffering=0) as f:
            while f.read(1 << 24):
                pass
    return Path(path)


def mapped(path: Path) -> np.ndarray:
    """The 16-bit samples of `path`, mapped, for work of a moment on a file too large for the memory."""
    return np.memmap(here(path), dtype="<u2", mode="r")


class Lines:
    """The lines of `width` pixels of a raw file as an array (lines, width, 3) that is read where it is asked:
    lines[5], lines[10:20:2], lines[array of lines], lines[array of lines, pixels]. The file is open only while it is
    read. `count`: the lines that count, of a file still being written. OSError when the file does not give them."""

    def __init__(self, path: Path, width: int, count: int | None = None):
        self.path, self.width = Path(path), width
        self.count = self.path.stat().st_size // (width * 6) if count is None else count

    def __len__(self) -> int:
        return self.count

    def __getitem__(self, key):
        rows, rest = (key[0], key[1:]) if isinstance(key, tuple) else (key, ())
        if isinstance(rows, slice):
            rows = np.arange(*rows.indices(self.count))
        wanted = np.asarray(rows)
        if wanted.size and (wanted.min() < -self.count or wanted.max() >= self.count):
            raise IndexError(f"{self.path.name} has {self.count} lines")
        each, place = np.unique(np.where(wanted < 0, wanted + self.count, wanted), return_inverse=True)
        got = np.empty((len(each), self.width, 3), dtype="<u2")
        ends = [*(np.flatnonzero(np.diff(each) != 1) + 1).tolist(), len(each)] if len(each) else []
        with open(self.path, "rb") as f:
            first = 0
            for end in ends:  # lines that follow one another in one read
                f.seek(int(each[first]) * self.width * 6)
                want = memoryview(got[first:end]).cast("B")
                if f.readinto(want) != len(want):
                    raise OSError(errno.EIO, "the file ends before its lines do", str(self.path))
                first = end
        found = got[place.reshape(wanted.shape)]
        return found[(slice(None),) * wanted.ndim + rest] if rest else found
