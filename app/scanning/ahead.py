"""The passes of a frame made into one while the scanner reads the next frame (off until the person switches it on:
"joinahead" in editor.json, Settings, General, "Being tried"; written 2026-12-22, not run with a scanner yet).

A process of its own, at a low priority, does for one frame at a time what follows a scan otherwise: the two rows of
the sensor joined (optiscan/picture/wide.py), how full the sensor was measured and the passes put into one
(app/scanning/joins.py), with the same functions, so that the result is the same to the byte. It is a process and not a thread
because the thread that reads the scanner must never wait for Python here. It writes only into the folder "ahead" of
the scan. The sensor's files stay until the frame is taken over (Ahead.take): whatever goes wrong here, the frame is
made after the scan as without this module, and a run cut short throws the folder away (Ahead.drop)."""
from __future__ import annotations

import json
import multiprocessing
import os
import queue
import shutil
import signal
import threading
import time
from pathlib import Path

from app.scanning.framesjob import preview_lines
from app.scanning.joins import join_passes, own_fills
from app.system import jsonfile
from optiscan.core import atomic
from optiscan.picture import wide

FOLDER = "ahead"
FRAME_SECONDS = 300  # a frame of eight passes takes about a minute; a process that says nothing for so long is given up
LOOK_SECONDS = 1.0   # so often the process is looked at while a frame is waited for
RUN = ("line_pixels", "dpi", "dark_white", "white", "by_exposure")  # what wide.develop goes by in sensor.json, for a pass of a known exposure


def make(task: dict) -> dict:
    """One frame, in a folder of its own beside the still lines of the run: {"said": of joins.join_passes, "fill": of
    joins.own_fills, None for one pass}; the frame is part-1.raw there."""
    folder, frame = Path(task["folder"]), task["frame"]
    at = folder / str(frame)
    at.mkdir()
    for n, (number, p) in enumerate(task["passes"], 1):
        wide.develop(folder, report=lambda text: None, sensor=f"../frame-{number}-sensor.raw", out=f"{frame}/frame-{n}.raw",
                     exposure=p["exposure"], average=True, reverse=bool(p.get("reverse")), dpi=p.get("dpi"))
    passes = [{**p, "frame": 1} for _, p in task["passes"]]
    (at / "passes.json").write_text(json.dumps({"passes": passes}))
    seen = preview_lines(Path(task["scans"]), task["preview"]) if task["preview"] else None
    fills = own_fills(at, passes, [task["chosen"]], task["width"], False, False, task["across"], seen)  # before the join removes the passes
    return {"said": join_passes(at, passes, 1, task["dpi"], task["width"])[0], "fill": fills.get(1)}


def work(conn) -> None:
    """The process: a frame for every task that comes, until None comes or the editor is gone."""
    signal.signal(signal.SIGINT, signal.SIG_IGN)  # Ctrl-C in the terminal is the editor's to deal with
    if hasattr(os, "nice"):
        os.nice(10)
    try:
        while (task := conn.recv()) is not None:
            try:
                conn.send(make(task))
            except Exception as e:
                conn.send({"error": f"{type(e).__name__}: {e}"})
    except (EOFError, OSError):
        pass


class Ahead:
    """The frames of one app/scanning/framesjob.py job. `began` and `whole` are called by the thread that reads the scanner and
    only put something into a queue; a thread here hands it to the process, one frame at a time."""

    def __init__(self, job, scans: Path) -> None:
        self.job, self.folder = job, job.out / FOLDER
        self.numbers: dict = {}  # frame (from 1) -> its passes (from 1)
        for n, p in enumerate(job.passes, 1):
            if not p.get("crossing"):
                self.numbers.setdefault(p["frame"], []).append(n)
        self.made: dict = {}     # frame -> what `make` said
        self.problem = ""        # why no more is made ahead
        self._told: set = set()
        self._lines = self._settled = False
        self._task = {"folder": str(self.folder), "scans": str(scans), "preview": job.plan_name if job.strip or job.opens else "",
                      "width": job.width, "across": job.across, "dpi": job.dpi}
        self._queue: queue.SimpleQueue = queue.SimpleQueue()
        spawn = multiprocessing.get_context("spawn")  # a fork of a process with threads and a USB handle is not safe
        self._conn, theirs = spawn.Pipe()
        self._process = spawn.Process(target=work, args=(theirs,), name="frames ahead", daemon=True)
        self._process.start()
        theirs.close()
        self._thread = threading.Thread(target=self._feed, name="frames ahead", daemon=True)
        self._thread.start()

    def began(self, write) -> None:
        """The calibration of the run is over (the first data are in): `write(folder)` puts its still lines and
        sensor.json there."""
        self._queue.put(write)

    def whole(self, got_bytes: int, starts: list) -> None:
        """So many bytes of the sensor are in their files; pass n (from 0) ends where starts[n + 1] says."""
        for frame, numbers in self.numbers.items():
            if frame not in self._told and got_bytes >= starts[numbers[-1]]:
                self._told.add(frame)
                self._queue.put(frame)

    def _feed(self) -> None:
        while (what := self._queue.get()) is not None:
            if self.problem:
                continue
            try:
                if callable(what):
                    self.folder.mkdir()
                    what(self.folder)
                    self._lines = True
                    continue
                if not self._lines:
                    raise RuntimeError("the still lines are not known")
                passes = [(n, self.job.passes[n - 1]) for n in self.numbers[what]]
                self._conn.send({**self._task, "frame": what, "passes": passes, "chosen": self.job.chosen[what - 1]})
                said = self._answer(what)
                if "error" in said:
                    raise RuntimeError(said["error"])
                self.made[what] = said
            except Exception as e:
                self.problem = self.problem or f"{type(e).__name__}: {e}"

    def _answer(self, frame: int) -> dict:
        """What the process says of the frame it was given. On a Mac the wait is over when the process is gone; on Windows
        the pipe says nothing of it, and the end of the scan stood still for all of FRAME_SECONDS (issue 41)."""
        until = time.monotonic() + FRAME_SECONDS
        while not self._conn.poll(LOOK_SECONDS):
            if not self._process.is_alive() and not self._conn.poll(0):  # its last word may still be in the pipe
                raise RuntimeError(f"the process making frame {frame} is gone")
            if time.monotonic() > until:
                raise TimeoutError(f"frame {frame} took more than {FRAME_SECONDS} s")
        return self._conn.recv()

    def _end(self) -> None:
        """The thread and the process over; the process is given a moment to go by itself."""
        self._queue.put(None)
        self._thread.join()
        try:
            self._conn.send(None)
        except OSError:
            pass
        self._process.join(1 if self.problem else 5)
        if self._process.is_alive():
            self._process.terminate()
            self._process.join(5)
        self._conn.close()

    def settled(self, out: Path) -> set:
        """The run is over, its still lines and sensor.json are in `out` (Driver._develop_frames): waits for the frame
        being made and returns the passes (from 1) that need not be made any more. None of them when the run's still
        lines are not those the frames were made with."""
        self._end()
        try:
            if self.made and not self._same(out):
                self.made, self.problem = {}, "the still lines of the run changed while it went on"
        except (OSError, ValueError, KeyError) as e:
            self.made, self.problem = {}, f"{type(e).__name__}: {e}"
        self._settled = True
        return {n for frame in self.made for n in self.numbers[frame]}

    def _same(self, out: Path) -> bool:
        mine, runs = (json.loads((folder / "sensor.json").read_text()) for folder in (self.folder, out))
        return all(mine[k] == runs[k] for k in RUN) and all(
            path.read_bytes() == (out / path.name).read_bytes() for path in self.folder.glob("*.bin"))

    def take(self) -> dict:
        """The frames made here as part-N.raw of the scan, as joins.join_passes leaves them, their sensor files and the
        folder removed; returns {frame: what `make` said}. Only after `settled`."""
        if not self._settled:
            self.drop()
            return {}
        out = self.job.out
        for frame in self.made:
            (self.folder / str(frame) / "part-1.raw").replace(out / f"part-{frame}.raw")
            for n in self.numbers[frame]:
                atomic.remove(out / f"frame-{n}-sensor.raw", missing_ok=True)
        if self.made:  # passes.json named every pass as whole for as long as the sensor files were needed
            about = jsonfile.read(out / "passes.json")
            about.pop("whole", None)
            atomic.write(out / "passes.json", json.dumps(about, indent=1) + "\n")
        shutil.rmtree(self.folder, ignore_errors=True)
        return self.made

    def drop(self) -> None:
        """A run cut short, or one that failed: nothing made here is used."""
        self.problem, self.made = self.problem or "dropped", {}
        if not self._settled:
            self._process.terminate()  # the frame it is at is not waited for
            self._end()
            self._settled = True
        shutil.rmtree(self.folder, ignore_errors=True)
