"""A scan frame by frame: one calibration, then for every frame a fast move of
the holder to it, a pass over that frame alone with its own exposure, and the
return of the holder. The frames, their lines and their exposures come from a
prescan (optiscan/meter.py, `python -m optiscan prescan`).

Not the vendor's sequence (run on the scanner, docs/protocol.md, "Prescan and the scan frame by frame on the scanner"). Its parts:

- the calibration and the shading lines of optiscan/scan.py, with the gain codes
  aiming at half of full scale (the level scan.Scan takes for exposures above
  2), so that one calibration serves every exposure;
- before a frame whose exposure differs from the one before, the shading
  table again with its level divided by the exposure (the white lines are
  those of the one calibration; the dark lines are taken in it once for every
  exposure of the plan, scan.Scan._dark_lines);
- the move: the forward move of the holder load (optiscan/load.py) with the fast
  table of a scan, as the quit move has it (optiscan/quit.py), and the feed
  length CAsic::MoveCarriage gives for the distance: two half steps per line
  of 3600 dpi less the 255 ramp steps at each end (`moves.feed` gives it in
  the step of the moves, eighth steps unless `--half-step-moves`); The vendor driver moves the
  holder the same way before a scan that does not begin at the start
  (CScan::StartMove), which no recording shows;
- the pass of optiscan/scan.py with fewer lines (LINCNT), in eighth steps;
- the return: the chip brings the holder back by itself as after a whole pass
  (reg 0x02 = 30 has AGOHOME). That it does so from the middle of the holder
  is taken from the whole pass, where the way back takes the time of the fast
  table up to the home sensor.

What is not known and how the run deals with it:

- reg 0x101 away from the home sensor: the loader bit is expected clear and
  the feed-finished bit is accepted set or clear; reg 0x100 is read where the
  whole pass reads it and not compared;
- after the return the holder must be at the home sensor with reg 0x101 = f8
  as after a whole pass; anything else ends the run with the motor stopped;
- whether clear film far past the converter's range disturbs the pixels next
  to it.

Two more keys of a pass (optiscan/backtest.py, `sweeps`; not the vendor's, run
once 2026-12-07): "reverse" runs the pass with MTRREV (reg 0x02 = 34), as run once on the
scanner. "stay" makes the pass without AGOHOME (reg 0x02 = 10, with "reverse"
14): the chip does not bring the holder home after the last line, and instead
of the return the run waits for the motor to stop and reads reg 0x101. "here"
leaves out the fast move: the pass starts where the "stay" pass before it
stopped, in the other direction (003=30 is written first, the end of every
pass having written 003=20). After a "stay" pass the motor is stopped at once and reg 0x101 reads d0;
a pass can start from there (run once with 2,2,2,2).

`ChannelPasses` with `frame_sweeps` (`scan --plan --per-channel`) is the scan
frame by frame with a there-and-back group of passes for every frame, one pass
per exposure of the frame's sweep, forward and backward in turn (optiscan/backtest.py
`sweeps`): one calibration for everything, the fast move before the first pass
of a group, the chip's return home after its last, then the next frame. Not the
vendor's sequence and not run on the scanner in this combination: several
groups in one run, and the exposures 3, 4, 8 and 12 inside a there-and-back
group (what ran: groups of 2, 3 and 4 passes, exposures 2 and 6, 5500 lines).
Motor power stays on between the passes of a group (reg 0x02 = 10 forward, 14
backward); the longest so far was 62 s and 185 s. A backward pass covers the
lines before its first_line, so the last frame of the holder can be swept.
"""

from __future__ import annotations

import time

from . import moves, session, shading
from .calibrate import PAUSE_SETTLE
from .scan import _HALF_SCALE, CURRENT_FULL, DEFAULT_STEPS, EXPOSURES, FLAT, HALF, LPERIOD, REG_CURRENT, Scan, divided, exposure_allowed, line_period
from .sequence import BUFEMPTY, FEEDFSH, LAMP, LOADER, MOTORENB, PAUSE_AFTER_STOP, PWRBIT, REG_STATUS, SCANFSH, Aborted, Cancelled, Write

RAMP_STEPS = moves.VENDOR_RAMP  # at each end of a fast move, in the vendor's half steps (moves.feed scales both)
FAST_STEPS_PER_SECOND = 4800  # half steps; the holder speed is the same in finer steps
MOVE_SPARE_SECONDS = 2.0
STATUS_AT_FRAME = PWRBIT | BUFEMPTY | FEEDFSH | SCANFSH | LAMP  # 0xf4: as after the load's forward move, lamp on
LEAST_FIRST_LINE = RAMP_STEPS + 1
STOP_LIMIT_SECONDS = 3.0  # for the motor to stop after the last data of a pass that stays
HOME_LINES = 64  # the short pass with AGOHOME that brings the holder home after a cancel in a pass that stays
PASS_DPIS = (300, 3600, 7200)  # of the passes of a scan frame by frame (7200: both rows of the sensor, widescan.py)
PREVIEW_DPI = 300
LEAST_PREVIEW_ROW = -(-(LEAST_FIRST_LINE + 3600 // PREVIEW_DPI * 9) // (3600 // PREVIEW_DPI))  # the move to it is still a move
PREVIEW_MARGIN = 32  # lines of the preview before and after a frame's window (the one run on the scanner, 2026-12-10, came 13 lines late with 16)


PREVIEW_LATE = (4.9, 0.115)  # lines of 300 dpi: measured, see preview_start


def preview_start(row: int, exposure: float) -> int:
    """Where the fast move goes ("first_line", of a whole pass at 3600 dpi) for a pass at 300 dpi and `exposure`
    whose first line is to be line `row` of a whole pass at 300 dpi and exposure 1 (the preview that found the
    frames). Measured, not worked out: a pass sent to 12 x row shows the picture 5.3, 5.6 and 6.3 lines late at
    exposures 3.3, 5.5 and 12 (two runs on the scanner over one frame, 2026-12-10; the arithmetic of scan.ramp_lag
    said 7 to 8 lines early, which made it 12 to 14 late). The move goes that much further; this formula itself
    has not run on the scanner."""
    late = PREVIEW_LATE[0] + PREVIEW_LATE[1] * exposure
    return round(3600 // PREVIEW_DPI * (row + late))


def preview_span(window) -> tuple:
    """The lines of a 300 dpi pass over a frame's `window` (lines of a whole pass at 3600 dpi): from, up to."""
    per_line = 3600 // PREVIEW_DPI
    return (max(LEAST_PREVIEW_ROW, window[0] // per_line - PREVIEW_MARGIN),
            min(session.pass_lines(PREVIEW_DPI), -(-window[1] // per_line) + PREVIEW_MARGIN))


def preview_sweeps(frames) -> list:
    """The passes of `frame_sweeps(frames, forward=True)` as passes at 300 dpi: `frames` have "window" (lines
    of a whole pass at 3600 dpi, as app/scanner.py's plan gives it) and "sweep". Each pass covers the window
    and PREVIEW_MARGIN lines around it; "at_line" is its first line in a whole pass at 300 dpi."""
    out = []
    for number, f in enumerate(frames, 1):
        if not f["sweep"]:
            raise ValueError("frame %d has no exposure" % number)
        row, hi = preview_span(f["window"])
        lines = hi - row
        for i, e in enumerate(f["sweep"]):
            p = {"first_line": preview_start(row, e), "lines": lines, "exposure": e, "frame": number, "pass_of_frame": i, "at_line": row}
            if "pixels" in f:
                p["window_pixels"] = list(f["pixels"])
            out.append(p)
    return out


def chain_sweeps(frames, dpi: int = 3600) -> list:
    """Frames next to each other in one go forward: the holder moves once to the first of them, then one pass per
    frame at the first exposure of its "sweep", each starting where the one before stopped (no fast move, no return
    between them), and the chip brings the holder home after the last. The passes of such a run cover the strip
    without a gap: each ends half way between its frame and the next. Where a frame is left out (the "number"s of
    two frames are not next to each other) the run ends and the next one begins with the fast move, as before: the
    frame left out is not scanned. Then the second exposures of the sweeps (OptiScan) the same way, over the same
    lines as each frame's first pass, frames next to each other that both have one in one run; then the third.

    `frames` as for preview_sweeps at 300 dpi ("window", lines of a whole pass at 3600 dpi) and as for frame_sweeps
    at 3600 ("first_line", "lines"); "sweep", "pixels" and "number" as there. Every pass has "frame",
    "pass_of_frame" and "at_line" (its first line in a whole pass at `dpi`); within a run all passes but the last
    "stay" and all but the first are "here". Not the vendor's; ran on the scanner 2026-12-10 (the preview of six
    frames in one run, frames 2 and 3 at 3600 in one run)."""
    # where a pass begins, in lines of a whole pass at 3600 dpi (the fast move counts in them); at 7200 the pass
    # after a move begins at the even line below
    to_3600 = (lambda line: line * (3600 // dpi)) if dpi <= 3600 else (lambda line: line // (dpi // 3600))
    from_3600 = (lambda line: line // (3600 // dpi)) if dpi <= 3600 else (lambda line: line * (dpi // 3600))
    spans = []
    for number, f in enumerate(frames, 1):
        if not f["sweep"]:
            raise ValueError("frame %d has no exposure" % number)
        if dpi == PREVIEW_DPI:
            lo, hi = preview_span(f["window"])
        else:
            lo, hi = f["first_line"], f["first_line"] + f["lines"]
        spans.append((lo, hi))
    if any(b[0] < a[0] for a, b in zip(spans, spans[1:])):
        raise ValueError("the frames must be in their order along the holder")
    late = (lambda e: PREVIEW_LATE[0] + PREVIEW_LATE[1] * e) if dpi == PREVIEW_DPI else (lambda e: 0.0)
    first = (lambda row, e: preview_start(row, e)) if dpi == PREVIEW_DPI else (lambda row, e: to_3600(row))
    nexts = [k + 1 < len(frames) and frames[k].get("number") is not None and frames[k + 1].get("number") == frames[k]["number"] + 1
             for k in range(len(frames))]  # frame k runs on into frame k + 1
    bounds = []
    for k in range(len(frames)):
        lo = (spans[k - 1][1] + spans[k][0]) // 2 if k > 0 and nexts[k - 1] else spans[k][0]
        hi = (spans[k][1] + spans[k + 1][0]) // 2 if nexts[k] else spans[k][1]
        bounds.append((lo, hi))
    out = []
    for i in range(max(len(f["sweep"]) for f in frames)):  # the first passes of every frame, then the second ones, ...
        have = [len(f["sweep"]) > i for f in frames]
        for k, f in enumerate(frames):
            if not have[k]:
                continue
            lo, hi = bounds[k]
            e = f["sweep"][i]
            on_from = k > 0 and nexts[k - 1] and have[k - 1]  # starts where the pass of frame k - 1 stopped
            p = {"first_line": to_3600(lo) if on_from else first(lo, e), "lines": hi - lo, "exposure": e,
                 "frame": k + 1, "pass_of_frame": i, "at_line": lo}
            if dpi > 3600 and not on_from:  # the move goes to whole lines of 3600: the pass begins there
                p["at_line"] = from_3600(p["first_line"])
                p["lines"] = hi - p["at_line"]
            if on_from:
                # a pass started from a stop comes late by the same ramp as one after a move, the pass before as well
                p["here"], p["at_line"] = True, lo + round(late(e) - late(frames[k - 1]["sweep"][i]))
            if nexts[k] and have[k + 1]:
                p["stay"] = True
            out.append(p)
    for p in out:
        if "pixels" in frames[p["frame"] - 1]:
            p["window_pixels"] = list(frames[p["frame"] - 1]["pixels"])
    return out


def there_and_back(frames) -> list:
    """chain_sweeps at 3600 dpi with the later passes of the frames (OptiScan) made on the way back and forth: after the
    passes at the first exposures, forward over a run of frames next to each other, the holder is not brought home;
    the passes at the second exposures run backward over the same lines, from the last frame of the run to its first,
    those at the third forward again, and the chip brings the holder home after the last. A backward pass has
    "reverse" and "first_line" at its far end (the line it starts from); "at_line" is, as for every pass, the first
    line of the strip it covers. The passes of a run come one after another, a run after the run before.

    Only where the same frames have the next exposure too and lie next to each other: else the holder comes home
    after the pass and the frames that have one are passed forward, as chain_sweeps does it. The author's choice of 2026-12-12 (the holder no
    longer comes out and in between the passes of a frame). A backward pass lies on the forward one shifted by 82 to
    93 lines, wandering along the frame, and not to a fraction of a line (docs/protocol.md, "What the join keeps of
    the grain"): the join lays it by blocks and loses some of the finest detail. Forward and backward in turn ran on
    the scanner 2026-12-07 at sensor speed 2 in quarter steps, one frame; not with both rows of the sensor, not in
    eighth steps, not over several frames."""
    numbers = [f.get("number") for f in frames]
    runs, run = [], []
    for k in range(len(frames)):  # frames next to each other make a run
        if run and not (numbers[k] is not None and numbers[run[-1]] is not None and numbers[k] == numbers[run[-1]] + 1):
            runs.append(run)
            run = []
        run.append(k)
    if run:
        runs.append(run)
    out = []
    for run in runs:
        deepest = max(len(frames[k]["sweep"]) for k in run)
        before, had, forward = None, None, True  # the passes and frames of the level before, when the holder can go on from where they ended
        for i in range(deepest):
            have = [k for k in run if len(frames[k]["sweep"]) > i]
            level = chain_sweeps([{**frames[k], "sweep": [frames[k]["sweep"][i]]} for k in have])
            for p in level:
                p["frame"], p["pass_of_frame"] = have[p["frame"] - 1] + 1, i
            chained = all(p.get("here") for p in level[1:])  # one go without a move in between
            on = before is not None and have == had and chained  # the same frames again: no way home in between
            if on:
                before[-1]["stay"] = True
                forward = not forward
                if forward:
                    for p in level:
                        p["here"] = True
                else:
                    level = [{**p, "first_line": p["at_line"] + p["lines"], "reverse": True, "here": True} for p in reversed(level)]
                    for p in level:
                        p.pop("stay", None)
                    for p in level[:-1]:
                        p["stay"] = True
            else:
                forward = True
            out.extend(level)
            before, had = (level, have) if chained else (None, None)
    return out


def feed_steps(first_line: int) -> int:
    """Feed length of the fast move that brings line `first_line` of a whole
    pass at 3600 dpi under the sensor (CAsic::MoveCarriage: the distance in
    half steps less the two ramps)."""
    if first_line < LEAST_FIRST_LINE:
        raise ValueError(f"a frame's pass cannot begin before line {LEAST_FIRST_LINE}")
    return first_line * 2 - 2 * RAMP_STEPS


class FramePasses(Scan):
    exposures = EXPOSURES
    pause_seconds = 0.0  # wait with the motor stopped before a "here" pass; nothing is written

    def __init__(self, io, sink, passes, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                 after_pass: bool = False, dpi: int = 3600):
        """`passes`: one dict per pass with "first_line" (of a whole pass at
        3600 dpi: where the fast move goes), "lines" (of the pass itself, at
        `dpi`) and "exposure". `sink(number, data)` takes the image data of
        pass `number` (from 0) as it arrives.

        `dpi` 300 makes every pass the quick pass of a preview (half steps,
        optiscan/scan.py) over the frame alone: the frames at their exposures
        in a fraction of the time. Not the vendor's; run once on the scanner, 2026-12-10 (one frame, exposures 3.3, 5.5, 12)."""
        if dpi not in PASS_DPIS:
            raise ValueError("a scan frame by frame is made at %s dpi" % " or ".join(map(str, PASS_DPIS)))
        super().__init__(io, None, sleep, clock, lamp_on, DEFAULT_STEPS if dpi >= 3600 else HALF, FLAT, 1, dpi, after_pass)
        self.line_gain = _HALF_SCALE
        self.passes = list(passes)
        end, per_line = session.pass_lines(3600), 3600 / dpi  # a line of the pass in lines of 3600 dpi
        for p in self.passes:
            if not p.get("here", False):
                feed_steps(p["first_line"])
            if p.get("reverse", False):
                if dpi != 3600:
                    raise ValueError("a backward pass is made at 3600 dpi")
                # a backward pass covers the lines first_line - lines .. first_line
                if p["lines"] < 1 or p["first_line"] > end or p["first_line"] - p["lines"] < LEAST_FIRST_LINE:
                    raise ValueError("a backward pass must lie within lines %d to %d of the whole pass" % (LEAST_FIRST_LINE, end))
            elif p["lines"] < 1 or p["first_line"] + p["lines"] * per_line > end:
                raise ValueError("a frame's pass must lie within the whole pass of %d lines" % end)
            if not exposure_allowed(p["exposure"], self.exposures):
                raise ValueError(f"exposure must be between 1 and {max(self.exposures)}")
        previous = None
        for n, p in enumerate(self.passes):
            here, stay = p.get("here", False), p.get("stay", False)
            if here and (previous is None or not previous.get("stay", False)):
                raise ValueError("pass %d starts where the pass before stopped, which must be a 'stay' pass" % n)
            if previous is not None and previous.get("stay", False) and not here:
                raise ValueError("pass %d follows a 'stay' pass and must be a 'here' pass" % n)
            previous = p
        if previous is not None and previous.get("stay", False):
            raise ValueError("the last pass must not 'stay': the holder must end at the home sensor")
        self.dark_exposures = {p["exposure"] for p in self.passes} - {1}
        self.frame_sink = sink
        self.away = False
        self.after_cut = False  # the short pass home after a cancel in a pass that stays (_cancelled_away)

    def expect(self, reg: int, *known: int) -> int:
        if self.away:
            if reg == 0x100:
                return self.read(reg)
            if reg == REG_STATUS:
                known = tuple(k & ~LOADER for k in known)
                known += tuple(k | FEEDFSH for k in known)
                if self.after_cut:  # "scan finished" may stay clear after a pass ended early, as after a cancelled whole pass
                    known += tuple(k & ~SCANFSH for k in known)
        return super().expect(reg, *known)

    def steps(self) -> dict:
        self._setup()
        result = self._front_end()
        result.update(self._prepare(result))
        self.loaded, done = 1, []
        for number, p in enumerate(self.passes):
            if number:
                # The vendor's line period back before every pass but the first, with the motor stopped, as the
                # calibration leaves it after each block of dark lines: every pass then comes up from it as the first
                # pass of the run does. A pass at a shorter exposure than the pass before it gave no data on the
                # scanner (2026-12-10, four times; docs/protocol.md, "A shorter exposure after a longer one").
                self.where = "line period back before pass %d" % number
                self.text(line_period(LPERIOD))
                self.sleep(PAUSE_SETTLE)
            self._table_for(p["exposure"], result)
            if p.get("here", False):
                self.where = "pass %d, from where the pass before stopped" % number
                paused = self.pause_seconds
                if paused > 0:
                    self.sleep(paused)
                self.text("003=30")
                self.away = True
                moved = 0.0
            else:
                moved = self._move(p["first_line"])
            self.exposure, self.pass_lines = p["exposure"], p["lines"]
            self.sink = lambda data, number=number: self.frame_sink(number, data)
            # only optiscan/backtest.py's passes carry these keys; reg 0x02: 30, 34, 10, 14
            self.pass_reg02 = 0x30 + (0x04 if p.get("reverse") else 0) - (0x20 if p.get("stay") else 0)
            try:
                r = self._pass()
            finally:
                self.away = False
                self.pass_reg02 = 0x30
            r.update(self._stopped() if p.get("stay") else self._return())
            if p.get("here", False) and paused > 0:
                r["pause_seconds"] = paused
            done.append({"move_seconds": moved, **r})
        self._finish()
        return {**result, "passes": done, "lines": self.lines, "blocks": self.blocks, "status": self.status}

    # optiscan/widescan.py has its own of these three
    def _prepare(self, result: dict) -> dict:
        return self._shading(result["offsets"], result["dac_diff"])

    def _table_for(self, exposure: int, result: dict) -> None:
        if exposure != self.loaded:
            self.where = "shading table for exposure %g" % exposure
            level = divided(FLAT[1], exposure)
            self._upload_shading(shading.final_entries(result["dark_by_exposure"][exposure], result["white_lines"], level))
            self.loaded = exposure

    def _finish(self) -> None:
        pass

    def _move(self, first_line: int) -> float:
        self.where = "move to line %d" % first_line
        self.text("003=30")
        self.expect(REG_STATUS, self.lit, self.lit | FEEDFSH)
        steps = feed_steps(first_line)
        moves.prepare(self)
        self.write((0x02, 0x18), *moves.ramp(), *moves.feed(steps))
        table = moves.table(400)
        for address in session.TABLE_FAST:
            self.upload(address, table)
        limit = (steps + 2 * RAMP_STEPS) / FAST_STEPS_PER_SECOND + MOVE_SPARE_SECONDS
        status, seconds = self.run_motor(limit)
        if status != STATUS_AT_FRAME:
            self.stop()
            raise Aborted("%s: reg 0x101 is %02x after the move, expected %02x" % (self.where, status, STATUS_AT_FRAME))
        self.sleep(PAUSE_AFTER_STOP)
        self.away = True
        self.expect(REG_STATUS, self.lit)
        return seconds

    def _stopped(self) -> dict:
        """After a pass without AGOHOME: wait for the motor to stop, read reg
        0x101, write nothing."""
        self.where = "motor stopping after a pass that stays"
        t0 = self.data_end
        while self.read(0x100) & 0x03:
            if self.clock() - t0 > STOP_LIMIT_SECONDS:
                self.stop()
                raise Aborted("the motor has not stopped %.0f s after the last data" % STOP_LIMIT_SECONDS)
        seconds = self.clock() - t0
        status = self.read(REG_STATUS)
        if status & MOTORENB:
            raise Aborted("after a pass that stays: reg 0x101 is %02x, the motor bit is set" % status)
        if status & LOADER:
            raise Aborted("after a pass that stays: reg 0x101 is %02x, the loader bit is set (holder at the home sensor?)" % status)
        return {"stop_seconds": seconds, "status_after": status}

    def _cancelled_away(self) -> None:
        """A cancel in a pass that stays (0x02 = 10: every pass of a run but the last), where the chip has no way home
        to make: the read is ended as the end of a pass ends it, the motor stops by itself as after a pass that stays,
        and a short pass from there with AGOHOME (HOME_LINES lines, the data dropped) lets the chip bring the holder
        home. Each part ran on the scanner in the runs of 2026-12-10; a cancel followed by them has not. `home` is set
        when the holder is back; anything else raises Cancelled with what went wrong, after the motor stop if needed.
        Any other pass without AGOHOME (a pass backwards): the motor stop."""
        if self.pass_reg02 != 0x10:
            super()._cancelled_away()
            return
        self.home = False
        try:
            self.where = "pass that stays, cancelled"
            self.data_end = self.clock()
            if self.pass_current is not None:
                self.write((REG_CURRENT, CURRENT_FULL))
            self.send([Write(0x8D, 0, b"\x00")])
            self.io.control_in(0x8E, 0x0018, 1)
            self.read(REG_STATUS)
            self.text("003=20", "001=22")
            self._stopped()
            self.where = "after the cancel: line period back"
            self.text(line_period(LPERIOD))
            self.sleep(PAUSE_SETTLE)
            self.where = "after the cancel: a short pass home"
            self.text("003=30")
            self.after_cut = True
            self.pass_lines, self.sink, self.pass_reg02 = HOME_LINES, lambda data: None, 0x30
            try:
                Scan._pass(self)
            finally:
                self.away = False
            self._return()
        except Aborted as e:  # still the person's cancel, with what went wrong after it
            raise Cancelled(f"cancelled; {e}") from e
        except BaseException:
            self.stop()
            raise
        self.home = True

    def _cancelled_home(self) -> None:
        # The chip brings the holder home after a cancel as after the last line: the loader bit is then expected set
        # (2026-12-10 21:11 a cancel in a frame's pass waited for it with `away` still set)
        self.away = False
        super()._cancelled_home()

    def _return(self, cut: bool = False) -> dict:
        try:
            return super()._return(cut)
        except Aborted as e:
            if not self.read(REG_STATUS) & LOADER:
                raise Aborted(f"{e}; the holder is not at the home sensor") from None
            raise


class ChannelPasses(FramePasses):
    exposures = (1, 2, 3, 4, 6, 8, 12)  # 12 ran on the scanner in the frame test (optiscan/frametest.py)


def frame_sweeps(frames, forward: bool = False) -> list:
    """The passes of several frames, each swept by there-and-back passes over
    its lines, one per exposure of its "sweep" (ascending, at least one).
    `frames`: dicts with "first_line", "lines", "sweep" and optionally
    "pixels", which goes into every pass as "window_pixels" (not "pixels": a
    backward pass makes no picture of its own). Every pass also has "frame"
    (from 1) and "pass_of_frame" (from 0). A sweep of one exposure is one
    plain pass. With `forward` every pass is a plain forward pass of its own
    (fast move, pass, the chip's return), as the frame test ran them: passes in
    one direction lie on each other to a fraction of a line, a backward pass
    does not (docs/protocol.md, "What the join keeps of the grain")."""
    from .backtest import sweeps  # backtest imports this module

    out = []
    for number, f in enumerate(frames, 1):
        sweep = list(f["sweep"])
        if not sweep:
            raise ValueError("frame %d has no exposure" % number)
        group = ([{"first_line": f["first_line"], "lines": f["lines"], "exposure": e} for e in sweep] if forward
                 else sweeps(sweep, f["first_line"], f["lines"]))
        for i, p in enumerate(group):
            p["frame"], p["pass_of_frame"] = number, i
            if "pixels" in f:
                p["window_pixels"] = list(f["pixels"])
            out.append(p)
    return out


def sweep_seconds(passes) -> float:
    """Time the passes themselves take (moves and returns not counted)."""
    return sum(p["exposure"] * p["lines"] for p in passes) * session.SECONDS_PER_LINE


def scan_frames(io, sink, passes, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                after_pass: bool = False, dpi: int = 3600) -> dict:
    return FramePasses(io, sink, passes, sleep, clock, lamp_on, after_pass, dpi).run()
