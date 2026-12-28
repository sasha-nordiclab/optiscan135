"""The driver the editor calls (optiscan/plustek/driver.py), for an OpticFilm 135i: the same calls with the same results and files.

- `start`, `load`, `quit`, `eject`: the vendor's sequences for a 135i with their state checks and logs
  (optiscan/plustek/model135i/of135i.py).
- `strip_preview`, `strip_frames`, `scan_frames`, `strip_home`: the 135's own mechanics, as its owner uses them in
  the editor (docs/protocol.md, "A strip without idle moves"): the preview at 300 dpi from the home sensor after
  which the holder stays at the far end and waits, the frames from there on the way back, each with its own
  exposure, and the holder home after the last. The passes and moves are framescan.FramePasses on a 135i's tick,
  motor curve and registers (optiscan/plustek/sequences/scan.py, `own`), not the vendor's sequence for a 135i.

A 135i's pass is one row of the sensor, a line of 5256 pixels with the chip's shading applied; the editor is
written for the 135's two rows (lines of 10368 pixels, brought together afterwards). `AsWide` hands the data on
as such lines, the first 5184 pixels with each pixel twice, so that everything that reads a pass while it comes
goes on as it is; frame-N.raw and pass.raw are then the 5184 pixels a line (the author's decision of 2026-12-18:
a 135i's line is stored as 5184 pixels; its 72 more lie at the far end of the line).

Every call is behind models.step_allowed ("start", "load", "eject", "quit"; "preview" and "frames" for the passes)
and goes to a log in `log_dir` in the format of the usbtrace recordings (optiscan/core/runlog.py).

The strip's rounds of optiscan/plustek/model135i/strip135i.py ran through here on an owner's 135i on 2026-12-21 and 22: the preview,
frames back and forth, six frames in a row, an infrared pass, a cancel. Two things ask for steps of their own besides
(of135i.steps_needed); both ran on that scanner on 2026-12-22, as commands of the Scanner Tester: "again", passes from the home sensor once the holder is home from others
(the stages "after scan" and "scan stopped", calibrated as a later scan of the session); "reload", the next holder loaded after
an eject without the quit and the start. Where such a step is not allowed the refusal says how it goes without it. "out"
brings out a holder the scanner was switched on with.

Frames at 7200 dpi (`scan_frames` with `dpi` 7200 and both rows kept; written 2026-12-28, run on no scanner, behind
the step "ultra-frames"): a run of its own from the home sensor, every pass forward, on the line, the calibration and
the shading table of the vendor's whole scan at 7200 (session.shape: both rows of the sensor, a line of 10512 pixels
that lasts two line periods), which ran on two owners' scanners. `AsBothRows` hands on the first 10368 pixels of a
line; frame-N.raw is then those lines with the two rows brought to the same line (`aligned`: the even pixels see a
place 4 lines earlier, measured on the pieces of both owners' whole scans, the 135's way round). Not in a strip left
open by a preview, whose calibration is that of one row.

Not written: a whole pass (`scan`); the vendor's whole scan at 7200 is the command line's
(optiscan/plustek/model135i/of135i.py).
"""

from __future__ import annotations

import contextlib
import json
import tempfile
import time
from pathlib import Path

from optiscan.core import atomic, runlog, stored
from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.chip.sequence import LAMP, LOADER, Aborted
from optiscan.plustek.driver import WAIT_SLICE_SECONDS, Driver, Refused, Stopped, table_level
from optiscan.plustek.sequences import framescan, load as load_seq, scan as scan_seq

from . import of135i

PIXELS = session.LINE_PIXELS  # of a stored line
BOTH_ROWS_DPI = 7200          # frames with both rows of the sensor kept, lines of 2 x PIXELS
BOTH_ROWS_STEP = "ultra-frames"
ROW_DISTANCE = 4              # lines of 7200 dpi the even pixels are ahead of the odd ones (two owners' scans, 2026-12-22 and 25)
NOT_BOTH_ROWS = ("Both rows of the sensor of a 135i are read at 7200 dpi only, in a run of its own from the home sensor: "
                 "scan at 3600 dpi")
# The stages of of135i.stage as the application knows them (Driver.stage). "ejected" is one of its own only where the load
# after an eject may be sent; elsewhere, and after a scan at 7200, start() closes the session first. "cold, holder":
# start() brings the holder out an inch. "brought out" and "not taken in": out_move() and load() say what to do.
STAGES = {"cold": "cold", "warm": "cold", "warm, holder": "cold", "cold, holder": "cold", "started": "started",
          "started, holder in": "started", "started, holder": "started", "started, holder out": "started", "not taken in": "started",
          "brought out": "started", "loaded": "loaded", "after scan": "after_pass", "scan stopped": "after_pass", "ejected": "cold", "other": "other"}
CANCELLED, NO_SIGNAL = "cancelled", "no insert signal came"  # how a wait for the holder ends without one (of135i.Run.load)
INSIDE = ("loaded", *of135i.SCANNED)
NOT_TAKEN = "The rollers did not take the holder. Push it in until it stops, hold it there and press Connect again."
ONE_RUN = ("This build scans a 135i once from the home sensor and then only on from where the holder waits: Eject, press Connect, "
           "then push the holder in again")
PRESS_CONNECT = "The holder is not loaded by itself on this scanner: take it out, press Connect, then push it in"
LEFT_INSIDE = ("The scanner was switched on with a holder in it, and this build does not bring one out: take it out if it stands at "
               "the slot, else have QuickScan Plus bring it out; then switch the scanner off for 30 s and on, and press Connect")
DEEP = "The holder stood deep inside: press Eject until it is out, take it out of the slot, then press Connect"
BROUGHT_OUT = ("No recording loads a holder from where this start left the scanner: take the holder out, switch the scanner off for 30 s "
               "and on, then press Connect")
FASTER = "At 300 dpi the holder of this scanner keeps up from exposure %g on: frames set shorter are previewed at it."
LONGER = "Exposure %s is more than this scanner is asked for: %g, its longest, is taken."


def widened(data: bytes, line_pixels: int) -> bytes:
    """Lines of `line_pixels` pixels as lines of the 135's two rows: the first 5184 pixels, each twice."""
    import numpy as np

    lines = np.frombuffer(data, dtype="<u2").reshape(-1, line_pixels, 3)[:, :PIXELS]
    return np.repeat(lines, 2, axis=1).tobytes()


def cut(data: bytes, line_pixels: int) -> bytes:
    """Lines of `line_pixels` pixels as lines of the 135's one row: the first 5184 pixels."""
    import numpy as np

    return np.ascontiguousarray(np.frombuffer(data, dtype="<u2").reshape(-1, line_pixels, 3)[:, :PIXELS]).tobytes()


def narrowed(source: Path, path: Path, about: dict) -> Path:
    """`path` (5184 pixels a line) of a file of widened lines, with the .json optiscan/picture/wide.py writes."""
    import numpy as np

    wide = stored.mapped(source)
    lines = len(wide) // (2 * PIXELS * 3)
    wide = wide[: lines * 2 * PIXELS * 3].reshape(lines, 2 * PIXELS, 3)
    with atomic.writing(path) as f:
        for y in range(0, lines, 512):
            f.write(np.ascontiguousarray(wide[y:y + 512, ::2]).tobytes())
    del wide
    path.with_suffix(".json").write_text(json.dumps({"line_pixels": PIXELS, "lines": lines, "row_distance": 0, "averaged": True, **about}, indent=1))
    return path


def both(data: bytes, line_pixels: int) -> bytes:
    """Lines of `line_pixels` pixels of both rows of the sensor as lines of the 135's two rows: the first 10368 pixels."""
    import numpy as np

    return np.ascontiguousarray(np.frombuffer(data, dtype="<u2").reshape(-1, line_pixels, 3)[:, :2 * PIXELS]).tobytes()


def aligned(source: Path, path: Path, about: dict) -> Path:
    """`path` (10368 pixels a line) of a file of lines of both rows as the sensor gave them, the chip's shading applied:
    the two rows brought to the same line as optiscan/picture/wide.py does it for the 135, with the .json it writes."""
    import numpy as np

    from optiscan.picture import wide

    sensor = wide.lines_of(stored.mapped(source), 2 * PIXELS)
    lines = len(sensor)
    with atomic.writing(path) as f:
        for y in range(0, lines, 512):
            f.write(wide.picked(sensor, np.arange(y, min(y + 512, lines)), None, None, ROW_DISTANCE).tobytes())
    del sensor
    path.with_suffix(".json").write_text(json.dumps({"line_pixels": 2 * PIXELS, "lines": lines, "row_distance": ROW_DISTANCE, **about}, indent=1))
    return path


def narrowed_frame(source: Path, path: Path, p: dict, dpi: int, both_rows: bool = False) -> None:
    """frame-N.raw of the pass `p` of a run at `dpi` from its file of widened lines, which is removed. `both_rows`: the
    lines are those of both rows of the sensor (a run at 7200), and stay as wide."""
    if both_rows:
        aligned(source, path, {"dpi": p.get("dpi", dpi)})
    else:
        narrowed(source, path, {"dpi": p.get("dpi", dpi), **({"reverse": True} if p.get("reverse") else {}),
                                **({"infrared": True} if p.get("infrared") else {})})
    atomic.remove(source)


class AsWide(framescan.FramePasses):
    """FramePasses whose sink gets the lines widened (see the module). Its exposures end at 8 (scan.EXPOSURES): the longest
    that has run on a 135i is 2."""

    lines_as = staticmethod(widened)

    @property
    def frame_sink(self):
        return self._widened

    @frame_sink.setter
    def frame_sink(self, sink) -> None:
        self._sink = sink

    def _widened(self, number: int, data: bytes) -> None:
        self._sink(number, self.lines_as(data, self.shape.line_pixels))


class AsOneRow(AsWide):
    """The same with lines of 5184 pixels: a run of 300 dpi from the home sensor, which a 135 makes with one row."""

    lines_as = staticmethod(cut)


class AsBothRows(AsWide):
    """A run at 7200 dpi: both rows of the sensor, on the line of the vendor's whole scan at 7200 (scan.Scan takes
    session.shape of 7200 for it); the sink gets the first 10368 pixels of every line. No pass by the infrared light
    in it, and no white lines of that light: no recording has them with both rows."""

    lines_as = staticmethod(both)
    more_dpis = (BOTH_ROWS_DPI,)
    both_rows = True

    def __init__(self, io, sink, passes, infrared: bool = False, **options):
        super().__init__(io, sink, passes, infrared=False, **options)


class Driver135i(Driver):
    log_dir: Path | None = None  # the application sets it; a trial's archive is what lies here
    _log = None                  # the log of the run of passes under way (kept while a strip is open)
    joins_ahead = False          # its lines are made whole another way (_develop_frames)
    _widened = True              # what its passes leave on the disk before they are made frame-N.raw (AsWide)
    longest_exposure = max(AsWide.exposures)
    _calibration = {"after_pass": False, "loaded_again": False}  # of135i.calibration of the state read last (_loaded_problem)
    _put_back = None             # after an eject: watches for a holder pushed in, on a unit that sends no byte for it (`button`)
    _deep = False                # the holder stood past the home sensor when the scanner was started: an inch out is not out

    def _adopt(self) -> None:
        """After Driver.connect made this a Driver135i."""
        self._wide_frames_class = self._passes
        self._frames_class = lambda *run, **options: self._passes(*run, made=AsOneRow, **options)

    def _enter(self, write: bool) -> None:  # the model's gate is per step: `_stepping`
        if self.io is None:
            raise Refused("not connected", "state")
        if not self._lock.acquire(blocking=False):
            from optiscan.plustek.driver import Busy
            raise Busy("another call is running")

    def _folder(self) -> Path:
        base = self.log_dir or Path(tempfile.gettempdir()) / "optiscan-135i"
        return Path(base) / time.strftime("%Y%m%d-%H%M%S")

    @contextlib.contextmanager
    def _stepping(self, step: str):
        """`step` allowed for the model and named to the transport while the call runs."""
        if self.io is None:
            raise Refused("not connected", "state")
        if not models.step_allowed(self._model(), step):
            raise Refused(models.STEP_REFUSED % (self._model().name, step), "model")
        self._step = step
        (self._log or self.io).step = step
        try:
            yield
        finally:
            self._step = None
            (self._log or self.io).step = None
            if self._log is not None and not self.strip_open:
                self._log.close()
                self._log = None

    _step = None
    # the run takes the white lines of the infrared light in its calibration, so that a pass with "infrared" (the
    # light alone, at its own "dpi" along; framescan.FramePasses) may be asked of it: the editor's "separate" mode
    infrared_separate = False

    @property
    def strip_infrared(self) -> bool:
        """Whether the run left open (`strip_open`) took the white lines of the infrared light."""
        return self._strip is not None and bool(getattr(self._strip[0], "infrared", False))

    def _passes(self, io, sink, passes, made=AsWide, **options):
        """The run of passes for the editor's calls, on a log of its own. Which calibration it begins with the state said
        (_loaded_problem), whatever the caller asked for."""
        options["after_pass"] = self._calibration["after_pass"]
        if options.get("dpi", 3600) == BOTH_ROWS_DPI:
            made = AsBothRows
        if self._log is not None:
            self._log.close()
        folder = self._folder()
        folder.mkdir(parents=True, exist_ok=True)
        self._log = runlog.Logged(io, folder / time.strftime(f"usb-%Y%m%d-%H%M%S-{self._step}.log"), self._clock)
        self._log.step = self._step
        run = made(self._log, sink, passes, infrared=self.infrared_separate, **options)
        run.loaded_again = self._calibration["loaded_again"]
        run.dark_exposures |= {max(run.exposures)}  # for the exposures asked of an open run later (FramePasses._dark_for)
        return run

    def _vendors(self, step: str, do, name: str | None = None, begun: bool = True, **more) -> dict:
        """One of the vendor's steps (optiscan/plustek/model135i/of135i.py) as a call of the driver, told of as `name` (`step` when not
        said). `begun` False: `do` tells of the beginning itself. `more` goes with the event of it."""
        name = name or step
        self._enter(True)
        try:
            if begun:
                self._emit(name, "begin", **more)
            self._asked = []  # what the step asks of the person (of135i.Run.load)
            steps = of135i.Run(self.io, self._folder(), self._sleep, self._clock, say=self._asked.append)
            try:
                r = do(steps)
            except of135i.Refused as e:
                raise Refused(str(e), "model" if not models.step_allowed(self._model(), step) else "state") from e
            except of135i.Stopped as e:
                self._emit(name, "stopped")
                if "before any write" in str(e):
                    reason = str(e).replace("before any write: ", "")
                    raise Refused(reason, {CANCELLED: "cancelled", NO_SIGNAL: "no_signal"}.get(reason, "state")) from e
                if load_seq.NOT_TAKEN in str(e):  # nothing is lost: the holder stands at the slot, Connect loads it again
                    raise Refused(NOT_TAKEN) from e
                raise Stopped(str(e), [tuple(pair) for pair in e.report["status"]], e.report["after"]) from e
            self._emit(name, "done")
            return r
        finally:
            self._lock.release()

    def _stage(self) -> tuple:
        """(name, why) of of135i.stage, and whether there is a holder: inside, or seen by the loader's sensor (reg 0x101
        bit 3), which it is wherever a scanner waits for one; None where that sensor is not the one that is read."""
        self._enter(False)
        try:
            state = of135i.read_state(self.io)
        finally:
            self._lock.release()
        name, why = of135i.stage(state)
        return name, why, True if name in INSIDE else None if name in ("other", "not taken in") else bool(state["101"] & LOADER)

    def _heard(self) -> list:
        """The bytes left unread on the interrupt endpoint, read away: as Driver.start, the load would take one of them
        for a push."""
        waiting = []
        while len(waiting) < 8 and (byte := self.io.read_interrupt(300)) is not None:
            waiting.append(byte)
        return waiting

    # calls

    def stage(self) -> dict:
        """As Driver.stage, and "holder": whether there is one, at the slot or inside, None where that is not known. "why"
        has the stage's own name and its reason."""
        name, why, holder = self._stage()
        at = STAGES[name]
        if name == "ejected" and not why and not of135i.step_missing(self._model(), "load", name):
            at = "ejected"
        return {"stage": at, "holder": holder, "why": {"135i": name, "reason": why}}

    def start(self) -> dict:
        """As Driver.start. A session a holder was ejected from is closed first. A holder the scanner was switched on with
        comes an inch out ("beyond_home" true: it stood deeper in than the home sensor, and is not out by that inch)."""
        name, *_ = self._stage()
        if name == "ejected":
            self._vendors("quit", lambda steps: steps.quit())
        self._put_back = None
        if name == "cold, holder":
            self._may_bring_out()
            r = self._vendors("out", lambda steps: steps.out_(), "start")
        else:
            r = self._vendors("start", lambda steps: steps.start())
        self._deep = bool(r.get("beyond_home"))
        return {**r, "holder": r.get("kind") in ("warm, holder", "cold, holder"), "interrupt": self._heard()}

    def _may_bring_out(self) -> None:
        if models.step_allowed(self._model(), "start") and not models.step_allowed(self._model(), "out"):
            raise Refused(LEFT_INSIDE)

    def load(self, wait_seconds: float, after_eject: bool = False, signalled: bool = False) -> dict:
        """As Driver.load; which load is sent the state says, not `after_eject`. The event ("load", "waiting") has the
        "text" of what the person is to do with the holder, which is not the same everywhere: one that stands at the slot
        is taken out and pushed in again. A holder pushed in is told by the byte 08 or, on a unit that sends none, by
        reading (load.HolderPutBack); other bytes are buttons and are let pass."""
        name, why, _ = self._stage()
        if name == "ejected" and (why or of135i.step_missing(self._model(), "load", name) == "reload"):
            raise Refused(PRESS_CONNECT)
        if name == "brought out":
            raise Refused(BROUGHT_OUT)
        if self._deep and name == "started, holder":
            raise Refused(DEEP)
        self._deep = False

        def wait(io, seconds: float, found=None) -> bool:
            if not signalled:
                text = self._asked[-1].split(" (waiting")[0] if self._asked else "push the holder in until it stops"
                self._emit("load", "waiting", seconds=seconds, text=text[0].upper() + text[1:])
            end = self._clock() + seconds
            while not signalled:
                if self._cancel.is_set():
                    raise Aborted("before any write: " + CANCELLED)
                if self._clock() >= end:
                    return False
                if load_seq.wait_for_insert(io, WAIT_SLICE_SECONDS, self._clock, drop_others=True, found=found):
                    break
            self._emit("load", "begin")
            return True

        r = self._vendors("load", lambda steps: steps.load(wait_seconds, wait), begun=False)
        self._put_back = None
        return r

    def button(self, timeout_ms: int = 200) -> int | None:
        """As Driver.button. After an eject a holder pushed in is told of by the byte 08 also where the scanner sends none
        (a third owner's unit, eleven times out of eleven): seen by reading reg 0x101."""
        byte = super().button(timeout_ms)
        if self._put_back is None or byte not in (None, load_seq.INSERT_SIGNAL):
            return byte
        self._enter(False)
        try:
            if byte is not None or self._put_back(self.io):
                self._put_back, byte = load_seq.HolderPutBack(), load_seq.INSERT_SIGNAL  # told once
        finally:
            self._lock.release()
        return byte

    def out_move(self) -> dict:
        """The start-up move once more: the holder an inch further out. "holder" of the result: the loader's sensor still
        sees it, at the slot or inside."""
        name, _, holder = self._stage()
        self._deep = False
        if holder is False:  # taken out by hand since: that is what the caller waits to hear
            return {"holder": False, "held": False, "moves": 0}
        if name in ("started, holder in", "not taken in"):
            raise Refused("The holder stands at the slot, not taken in: take it out by hand")
        self._may_bring_out()
        r = self._vendors("out", lambda steps: steps.out_(), text="Moving the holder out by an inch")
        self._heard()
        return {**r, "holder": bool(r["holder"]), "held": False, "moves": 1}

    def scan(self, out, options=None, on_data=None) -> dict:
        raise Refused("a whole pass is not what the editor takes from a 135i: Preview, then the frames")

    def quit(self, standby: bool = True) -> dict:
        if self.strip_open:
            raise Refused("a strip is open: the holder is away from the home sensor (strip_home first)")
        if standby:
            return self._vendors("quit", lambda steps: steps.quit())
        name, _, holder = self._stage()
        if name == "ejected" or holder is False:
            raise Refused("The holder is out already")
        r = self._vendors("eject", lambda steps: steps.eject(), "quit")  # told of as Driver.quit tells of it
        self._put_back = load_seq.HolderPutBack()
        return r

    def _loaded_problem(self, after_pass: bool) -> tuple:
        """As Driver's; from which of the two states the passes start is read, whatever `after_pass` says."""
        state = of135i.read_state(self.io)
        name, _ = of135i.stage(state)
        if of135i.step_missing(self._model(), self._step, name) == "again":
            return ONE_RUN, 0
        try:
            self._calibration = of135i.calibration(state)
        except ValueError as e:
            return str(e), 0
        return None, 0x30 if state["101"] & LAMP else 0  # Driver takes "the lamp is on" from reg 0x03 = 30

    def _may_stop(self, run, number: int, lines: int) -> bool:
        """Not in the first sixth of an inch of a pass (of135i.CUT_FROM_DPI): stopped before the holder has left the home
        sensor it reads as at home, and no recording shows how a 135i goes on from there. And not in a pass backward that
        ends at the home sensor: the holder is on its way there, and ended early it would be left where it is
        (framescan._cancelled_away); at the end of it the wish is taken up (Driver._recorded)."""
        p = run.passes[number]
        if p.get("reverse") and not p.get("stay"):
            return False
        return lines >= p.get("dpi", run.run_dpi) // of135i.CUT_FROM_DPI

    def scan_frames(self, out: Path, passes: list, after_pass: bool = False, on_data=None, dpi: int = 3600,
                    sensor_speed: int = 2, average: bool = True, stay: bool = False) -> dict:
        """As Driver.scan_frames with the rows averaged, at the one sensor speed a 135i has, whatever is asked for: at 3600
        dpi what Driver does at speed 1, at 300 (the preview of the frames from the home sensor) at speed 2, with
        `on_data`. "notes" of the result: what `_fitted` changed.

        `dpi` 7200 without `average`: both rows of the sensor (`AsBothRows`), every pass forward and the holder home
        after the run; frame-N.raw has lines of 10368 pixels. Behind the step "ultra-frames" besides; run on no scanner."""
        both_rows = dpi == BOTH_ROWS_DPI and not average
        if (dpi > 3600 or not average) and not both_rows or both_rows and stay:
            raise Refused(NOT_BOTH_ROWS)
        if both_rows and not models.step_allowed(self._model(), BOTH_ROWS_STEP):
            raise Refused(models.STEP_REFUSED % (self._model().name, BOTH_ROWS_STEP), "model")
        quick = dpi == framescan.PREVIEW_DPI and not stay
        with self._stepping("frames"):
            notes = self._fitted(passes, dpi)
            return {**super().scan_frames(Path(out), passes, after_pass, on_data if quick else None, dpi, 2 if quick else 1,
                                          not both_rows, stay),
                    "notes": notes}

    def strip_frames(self, out: Path, passes: list, average: bool = True) -> dict:
        if not average:  # the calibration of a strip left open is that of one row
            raise Refused(NOT_BOTH_ROWS)
        with self._stepping("frames"):
            notes = self._fitted(passes)
            return {**super().strip_frames(Path(out), passes, True), "notes": notes}

    def _fitted(self, passes: list, dpi: int = 3600) -> list:
        """`passes` given exposures a 135i can be asked for: `longest_exposure` at most, and at 300 dpi
        framescan.preview_exposure where the holder could not keep up with a line at the one asked for (the crossings are
        planned at exposure 1 for the 135; the frames previewed as the person set them). Returns what was changed, a
        sentence each, for the person. The dicts themselves are changed: who joins the passes afterwards goes by the
        exposures in them (app/scanning/joins.py), and passes.json has them, with the one planned under "asked". The shading table
        brings every pass to one level, whatever its exposure."""
        slow, shape = framescan.preview_exposure(self._model()), session.shape(self._model())
        faster, longer = False, set()
        for p in passes:
            asked = p["exposure"]
            if framescan.exposure_allowed(asked, framescan.ChannelPasses.exposures) and asked > self.longest_exposure:
                longer.add(asked)
                p.update(exposure=self.longest_exposure, asked=asked)
            elif p.get("dpi", dpi) == framescan.PREVIEW_DPI and framescan.exposure_allowed(asked, (slow,)):
                try:  # the chip counts the steps up to the pass's speed in one byte: at 1.29 they are 256
                    fits = scan_seq.step_count(scan_seq.scan_table(scan_seq.HALF, asked, framescan.PREVIEW_DPI, shape)) < 256
                except ValueError:
                    fits = False
                if not fits:
                    p["exposure"] = slow
                    if not p.get("crossing"):
                        faster, p["asked"] = True, asked
        return [FASTER % slow] * faster + [LONGER % (", ".join("%g" % e for e in sorted(longer)), self.longest_exposure)] * bool(longer)

    def limits(self) -> dict:
        """As Driver.limits; 7200 dpi where this build may send the frames of both rows. "ultra_from_home": such frames
        are a run of their own from the home sensor, so a holder waiting in a strip is brought home first."""
        said = Driver.limits(self)  # by name: the editor's simulated 135i borrows this method (app/scanning/simulated.py)
        if said and models.step_allowed(self._model(), BOTH_ROWS_STEP):
            said = {**said, "dpis": sorted({*said["dpis"], BOTH_ROWS_DPI}), "ultra_from_home": True}
        return said

    def strip_home(self) -> dict:
        with self._stepping("frames" if models.step_allowed(self._model(), "frames") else "preview"):
            return super().strip_home()

    def strip_preview(self, out: Path, after_pass: bool = False, on_data=None) -> dict:
        """As Driver.strip_preview. The pass is made at framescan.preview_exposure, the shortest at which a 135i's
        holder keeps up with a line of 300 dpi: the 135's step periods."""
        with self._stepping("preview"):
            return super().strip_preview(out, after_pass, on_data)

    def _preview_pass(self, back: bool) -> dict:
        exposure = framescan.preview_exposure(self._model())
        return {**framescan.strip_preview_back(), "exposure": exposure} if back else framescan.strip_preview(exposure)

    def _develop_preview(self, out: Path, run, preview: dict) -> Path:
        return narrowed(out / "sensor.raw", out / "pass.raw", {"dpi": preview["dpi"], **({"reverse": True} if preview.get("reverse") else {}),
                                                               "table_level": table_level(run)})  # for the exposures of the frames (meter.frame_plan)

    def _after_preview(self) -> dict:
        return of135i.read_state(self.io)

    def _note_rows(self, out: Path, run, passes: list, captured: list, whole: list) -> None:
        """The passes read whole are made frame-N.raw here (develop_whole finds them made). Nothing is told of it: "develop"
        says that a pass is over in order, and what ended this one is still to be heard of."""
        for n in whole:
            narrowed_frame(captured[n - 1], out / f"frame-{n}.raw", passes[n - 1], run.run_dpi, getattr(run, "both_rows", False))

    def _develop_frames(self, out: Path, run, passes: list, captured: list, paths: list, average: bool) -> None:
        self._emit("scan", "develop")
        for p, source, path in zip(passes, captured, paths):
            narrowed_frame(source, path, p, run.run_dpi, getattr(run, "both_rows", False))

    def close(self) -> None:
        if self._log is not None:
            self._log.close()
            self._log = None
        self._put_back, self._deep = None, False
        self.__dict__.pop("infrared_separate", None)  # the application's word for this scanner (it asks whether a driver has it)
        super().close()
