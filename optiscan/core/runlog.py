"""A log of every transfer of a run, in the format of the usbtrace recordings (tools/usbtrace/README.md).

`Logged(io, path)` stands between a sequence and the transport and writes one line per transfer as it is made:
control reads and writes with their bytes, table uploads (the bytes go to `path`.bulk, the line has their offset),
image reads by their length (the data is the caller's to keep), the bytes of the interrupt endpoint, and NOTE lines
for what the caller says and for a transfer that failed. tests/helpers/trace_io.py and tools/vendor/tracelog.py read such a log as
they read a recording of the vendor's program, so a run on an owner's scanner can be laid beside the recording it
was written from (docs/plan.md, item 3: every run on a 135i is logged). A disk that takes no more ends the log, not
the run: the transfer was made, and the carriage has to be brought home. The first lines say which driver wrote it and
when (`written_by`), because a log comes back from an owner days later and by itself.
"""

from __future__ import annotations

import functools
import re
import sys
import threading
import time
from collections import deque
from datetime import datetime
from pathlib import Path

from optiscan import __version__

BREQUEST = 0xA0
_GPIO = (0x8A, 0x26FE)
COMMIT_FILE = "commit.txt"  # in an application: the commit it was built from, "+" after it when files were changed since (packaging/build.py)


def _head(git: Path) -> str:
    """The commit the checkout with the folder (or, in a worktree, the file) `git` stands on, "" when it is not there."""
    def said(path: Path) -> str:
        return path.read_text(encoding="utf-8")  # as git writes paths and branch names, whatever the system's encoding

    if git.is_file():
        git = git.parent / said(git).partition(":")[2].strip()
    head = said(git / "HEAD").strip()
    if not head.startswith("ref: "):
        return head
    ref, shared = head[5:], git / "commondir"
    common = git / said(shared).strip() if shared.is_file() else git
    for folder in (git, common):
        if (folder / ref).is_file():
            return said(folder / ref).strip()
    packed = said(common / "packed-refs").splitlines()
    return next((line.split()[0] for line in packed if line.endswith(" " + ref)), "")


@functools.lru_cache(maxsize=1)
def commit() -> str:
    """The commit this code is of, its first seven figures; "" when nothing says it (a downloaded copy, a package). In a
    checkout git's own files are read and git is not asked: on a Mac without the developer tools that would open the
    offer to install them."""
    bundle = getattr(sys, "_MEIPASS", None)
    try:
        said = (Path(bundle) / COMMIT_FILE).read_text().strip() if bundle else _head(Path(__file__).resolve().parents[2] / ".git")
    except (OSError, ValueError, IndexError):
        return ""
    found = re.fullmatch(r"([0-9a-f]{7})[0-9a-f]*(\+?)", said)
    return "".join(found.groups()) if found else ""


def written_by() -> dict:
    """Which driver writes a log or a report of a step, and when by this computer's clock."""
    return {"optiscan": __version__, "commit": commit(), "time": datetime.now().astimezone().isoformat(timespec="seconds")}


def written_text() -> str:
    """The same in words."""
    by = written_by()
    return f"OptiScan {by['optiscan']}{', commit ' + by['commit'] if by['commit'] else ''}, {by['time']}"


class Logged:
    def __init__(self, io, path: Path, clock=time.monotonic):
        self.io, self.path, self.clock = io, Path(path), clock
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.log = open(self.path, "a", encoding="utf-8", errors="backslashreplace")  # a system's words for an error may be in any letters
        self.bulk = open(str(self.path) + ".bulk", "ab")
        self.t0 = clock()
        self._writing = threading.Lock()
        self.note("log opened for the %s" % getattr(getattr(io, "model", None), "name", "scanner"))
        self.note("written by " + written_text())

    def __getattr__(self, name):  # model, dev, join, open_like_vendor ...
        return getattr(self.io, name)

    @property
    def step(self):
        return getattr(self.io, "step", None)

    @step.setter
    def step(self, name) -> None:
        self.io.step = name
        self.note("step %s" % name)

    _held = None  # lines kept in memory while a pass is read (`hold`)

    def _line(self, text: str) -> None:
        line = "t=%.6f %s\n" % (self.clock() - self.t0, text)
        if self._held is not None:
            self._held.append(line)
        else:
            self._write(line)

    def _write(self, text: str) -> None:
        try:
            self.log.write(text)
            self.log.flush()
        except OSError:
            pass

    # While a pass is read a line of the log must not hold up the next read (optiscan/core/behind.py): the thread that reads
    # calls `hold` and `release`, the thread that writes the lines of the pass calls `write_held`.

    def hold(self) -> None:
        if self._held is None:
            self._held = deque()

    def write_held(self) -> None:
        with self._writing:
            held = self._held
            text = "".join(held.popleft() for _ in range(len(held))) if held else ""
            if text:
                self._write(text)

    def release(self) -> None:
        self.write_held()
        self._held = None

    def note(self, text: str) -> None:
        self._line("NOTE " + " ".join(str(text).split()))

    def close(self) -> None:
        self.release()
        for f in (self.log, self.bulk):
            try:
                f.close()
            except OSError:
                pass

    def _made(self, what: str, call):
        try:
            return call()
        except BaseException as e:
            self.note("failed: %s: %s: %s" % (what, type(e).__name__, e))
            raise

    def _ctl(self, way: str, rq: int, value: int, index: int, length: int, data: bytes) -> None:
        self._line("CTL %s rt=%s rq=%02x val=%04x idx=%04x len=%u ret=0 data=%s"
                   % (way, "c0" if way == "IN" else "40", rq, value, index, length, bytes(data).hex()))

    # reads

    def control_in(self, value: int, index: int, length: int, brequest: int = BREQUEST) -> bytes:
        data = self._made("read val=%04x idx=%04x" % (value, index), lambda: self.io.control_in(value, index, length, brequest))
        self._ctl("IN", brequest, value, index, length, data)
        return data

    def read_reg(self, reg: int, brequest: int = 0x04) -> int:
        value = self._made("read of reg %03x" % reg, lambda: self.io.read_reg(reg, brequest))
        self._ctl("IN", brequest, (reg & 0x100) | 0x8E, ((reg & 0xFF) << 8) | 0x22, 2, bytes([value, 0x55]))
        return value

    def read_gpio(self, brequest: int = 0x0C) -> int:
        value = self._made("gpio read", lambda: self.io.read_gpio(brequest))
        self._ctl("IN", brequest, *_GPIO, 1, bytes([value]))
        return value

    def read_interrupt(self, timeout_ms: int):
        byte = self._made("interrupt read", lambda: self.io.read_interrupt(timeout_ms))
        if byte is not None:
            self._line("BULK IN pipe=3 len=1 ret=0 off=-")
            self.note("interrupt byte %02x" % byte)
        return byte

    def bulk_in(self, length: int, *timeout) -> bytes:
        data = self._made("image read of %u bytes" % length, lambda: self.io.bulk_in(length, *timeout))
        self._line("BULK IN pipe=1 len=%u ret=0 off=-" % len(data))
        return data

    # writes

    def control_out(self, value: int, index: int, data: bytes, **allow) -> None:
        data = bytes(data)
        self._made("write val=%04x idx=%04x data=%s" % (value, index, data.hex()),
                   lambda: self.io.control_out(value, index, data, **allow))
        self._ctl("OUT", allow.get("brequest", BREQUEST), value, index, len(data), data)

    def bulk_out(self, data: bytes) -> None:
        self._made("upload of %u bytes" % len(data), lambda: self.io.bulk_out(data))
        try:
            self._line("BULK OUT pipe=2 len=%u ret=0 off=%u" % (len(data), self.bulk.tell()))
            self.bulk.write(data)
            self.bulk.flush()
        except OSError:
            pass
