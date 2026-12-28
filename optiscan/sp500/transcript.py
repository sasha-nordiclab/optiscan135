"""Every byte of an exchange with an SP-500, as it goes over the pipes: the first thing to look at when a scanner does what nobody
expected, and the way to make a test of it.

A line a transfer: seconds since the start, `>` or `<`, the endpoint, the length, the bytes. What is longer than SHORT goes
whole to a second file (`.bulk`), and the line has its place there. A read in which nothing came is not written down, there
are many. The files hold the unit's number and calibration: they stay out of the repository."""

from __future__ import annotations

import time
from pathlib import Path

from .link import LinkError, Timeout

SHORT = 0x1200


class Transcript:
    """`pipes` for link.Link, between it and the real ones. A disk that takes no more ends the transcript and not the scan."""

    def __init__(self, pipes, path: Path, clock=time.monotonic):
        self.pipes, self.path, self.clock = pipes, Path(path), clock
        self.failed: OSError | None = None
        self._begin = clock()
        self._lines = self.path.open("x", encoding="utf-8", buffering=1)
        self._bulk, self._size = None, 0

    def write(self, endpoint: int, data: bytes, seconds: float) -> None:
        self._note(">", endpoint, data)
        try:
            self.pipes.write(endpoint, data, seconds)
        except LinkError as e:
            self.say(f"write failed: {e}")
            raise

    def read(self, endpoint: int, size: int, seconds: float) -> bytes:
        try:
            data = self.pipes.read(endpoint, size, seconds)
        except Timeout:
            raise
        except LinkError as e:
            self.say(f"read failed: {e}")
            raise
        self._note("<", endpoint, data)
        return data

    def say(self, words: str) -> None:
        self._line(f"# {words}")

    def close(self) -> None:
        for file in (self._lines, self._bulk):
            if file is not None:
                file.close()

    def _note(self, way: str, endpoint: int, data: bytes) -> None:
        what = data.hex()
        if len(data) > SHORT:
            what = f"@{self._size}"
            self._keep(data)
        self._line(f"{way} {endpoint:02x} {len(data)} {what}")

    def _keep(self, data: bytes) -> None:
        if self.failed is None:
            try:
                if self._bulk is None:
                    self._bulk = self.path.with_name(self.path.name + ".bulk").open("xb")
                self._size += self._bulk.write(data)
            except OSError as e:
                self.failed = e

    def _line(self, line: str) -> None:
        if self.failed is None:
            try:
                self._lines.write(f"{self.clock() - self._begin:.6f} {line}\n")
            except OSError as e:
                self.failed = e
