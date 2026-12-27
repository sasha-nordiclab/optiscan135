"""Files written whole or not at all: through a file of their own beside them, renamed when complete.

A quit, a crash or a full disk in the middle leaves the old file (or none), never half of a new one. The name of
the file in between carries the process and the thread, so two writers (two threads, two copies of the app on one
scans folder) never write into the same one; the last rename wins.
"""

from __future__ import annotations

import contextlib
import os
import shutil
import threading
import time
from pathlib import Path


WAITS = (0.02, 0.05, 0.1, 0.2, 0.4, 0.8) if os.name == "nt" else ()  # seconds between the tries of `patiently`


def patiently(step):
    """What step() gives. Windows refuses to rename over a file or to remove it while anything has it open (the page being
    sent it, a virus scanner), which is over in a moment: there it is tried again for a second and a half. Elsewhere an
    open file is no hindrance and a refusal is meant."""
    for wait in WAITS:
        try:
            return step()
        except PermissionError:
            time.sleep(wait)
    return step()


def replace(tmp: Path, path: Path) -> None:
    """`tmp` renamed to `path`, over what is there."""
    patiently(lambda: os.replace(tmp, path))


def remove(path: Path, missing_ok: bool = False) -> None:
    """The file `path` removed."""
    patiently(lambda: Path(path).unlink(missing_ok=missing_ok))


def _beside(path: Path) -> Path:
    return path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")


@contextlib.contextmanager
def writing(path: Path, mode: str = "wb"):
    """An open file that becomes `path` when the block ends without an exception; otherwise it is removed."""
    path = Path(path)
    tmp = _beside(path)
    try:
        with open(tmp, mode, encoding=None if "b" in mode else "utf-8") as fh:
            yield fh
        replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


@contextlib.contextmanager
def changing(base: Path, path: Path, copy=shutil.copyfile):
    """An open copy of the file `base` (made by `copy(base, tmp)`) that becomes `path` when the block ends without an
    exception; otherwise it is removed."""
    path = Path(path)
    tmp = _beside(path)
    try:
        copy(base, tmp)
        with open(tmp, "r+b") as fh:
            yield fh
        replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def write(path: Path, data: str | bytes) -> None:
    """`data` (text or bytes) into `path`, whole or not at all."""
    with writing(path, "w" if isinstance(data, str) else "wb") as fh:
        fh.write(data)
