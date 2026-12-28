"""A scan frame by frame: one calibration, then for every frame a fast move of
the holder to it, a pass over that frame alone with its own exposure, and the
return of the holder. The frames, their lines and their exposures come from a
prescan (optiscan/film/meter.py, `python -m optiscan prescan`).

Not the vendor's sequence (run on the scanner, docs/protocol.md, "Prescan and the scan frame by frame on the scanner"). Its parts:

- the calibration and the shading lines of optiscan/plustek/sequences/scan.py, with the gain codes
  aiming at half of full scale (the level scan.Scan takes for exposures above
  2), so that one calibration serves every exposure;
- before a frame whose exposure differs from the one before, the shading
  table again with its level divided by the exposure (the white lines are
  those of the one calibration; the dark lines are taken in it once for every
  exposure of the plan, scan.Scan._dark_lines);
- the move: the forward move of the holder load (optiscan/plustek/sequences/load.py) with the fast
  table of a scan, as the quit move has it (optiscan/plustek/sequences/quit.py), and the feed
  length CAsic::MoveCarriage gives for the distance: two half steps per line
  of 3600 dpi less the 255 ramp steps at each end (`moves.feed` gives it in
  the step of the moves, eighth steps unless `--half-step-moves`); The vendor driver moves the
  holder the same way before a scan that does not begin at the start
  (CScan::StartMove), which no recording shows;
- the pass of optiscan/plustek/sequences/scan.py with fewer lines (LINCNT), in eighth steps;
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

Three more keys of a pass (`sweeps` below; first tried by optiscan/plustek/trials/backtest.py, 2026-12-07; not the
vendor's): "reverse" runs the pass with MTRREV (reg 0x02 = 34). "stay" makes the pass without AGOHOME (reg 0x02 = 10, with "reverse"
14): the chip does not bring the holder home after the last line, and instead
of the return the run waits for the motor to stop and reads reg 0x101. "here"
leaves out the fast move: the pass starts where the "stay" pass before it
stopped, in either direction (003=30 is written first, the end of every
pass having written 003=20). After a "stay" pass the motor is stopped at once and reg 0x101 reads d0;
a pass can start from there.

`ChannelPasses` with `frame_sweeps` (`scan --plan --per-channel`) is the scan
frame by frame with a there-and-back group of passes for every frame, one pass
per exposure of the frame's sweep, forward and backward in turn (`sweeps`): one
calibration for everything, the fast move before the first pass
of a group, the chip's return home after its last, then the next frame. Not the
vendor's sequence. What ran on the scanner (2026-12-07): groups of 2, 3 and 4 passes at
exposures 2 and 6, up to 5500 lines, and one frame with 3, 4 and 12; several
groups in one run not.
Motor power stays on between the passes of a group (reg 0x02 = 10 forward, 14
backward); the longest so far was 93, 124 and 372 s. A backward pass covers the
lines before its first_line, so the last frame of the holder can be swept.
"""

from __future__ import annotations

import time

from optiscan.plustek import models
from optiscan.plustek.chip import moves, session, shading
from optiscan.plustek.chip.sequence import (
    BUFEMPTY,
    FEEDFSH,
    LAMP,
    LOADER,
    MOTORENB,
    PAUSE_AFTER_STOP,
    PWRBIT,
    REG_STATUS,
    SCANFSH,
    STATUS_IDLE,
    Aborted,
    Cancelled,
    Write,
)

from .calibrate import PAUSE_SETTLE
from .scan import (
    _HALF_SCALE,
    DEFAULT_STEPS,
    EXPOSURES,
    HALF,
    LPERIOD,
    REG15_135I,
    SHUTTER_135I,
    Scan,
    divided,
    exposure_allowed,
    flat,
    samples,
    scan_table,
)

RAMP_STEPS = moves.VENDOR_RAMP  # at each end of a fast move, in the vendor's half steps (moves.feed scales both)
FAST_STEPS_PER_SECOND = 4800  # half steps; the holder speed is the same in finer steps
MOVE_SPARE_SECONDS = 2.0
STATUS_AT_FRAME = PWRBIT | BUFEMPTY | FEEDFSH | SCANFSH | LAMP  # 0xf4: as after the load's forward move, lamp on
LEAST_FIRST_LINE = RAMP_STEPS + 1
# Lines by which the picture of a pass of a strip lies later than the lines it was sent over, in the lines of the
# frames' cuts (a pass from the home sensor): measured 2026-12-13 against the preview that left the holder at the far
# end, 227 for six frames backward in a row and 242 for a forward pass after a crossing (app/scanning/joins.py's
# late_by_preview, with the preview 97 lines early: frames.late). The bounds between the frames are sent that much
# earlier, so that each frame's picture is whole in its own pass; the editor places each frame by its picture.
# (110 till then, from two runs measured against windows that were not found: the picture began 80 to 100 lines into
# its pass for the 200 planned.)
FAR_END_EARLY = 230
# The same for a pass of the strip at 300 dpi (the preview of the frames, the whole preview backward), in lines of 3600
# against the preview from the home sensor that found the frames: its picture lies earlier, not later. Six frames
# backward from among the frames, 2026-12-13: sent with 230 (19 lines of 300 dpi) the pictures lay 27 to 32 lines of
# 300 dpi after their windows.
PREVIEW_EARLY = -120
TURN_PAUSE = 0.5  # seconds with the motor stopped before a pass in the other direction (the author's wish, 2026-12-12)
STOP_LIMIT_SECONDS = 3.0  # for the motor to stop after the last data of a pass that stays
HOME_LINES = 64  # the short pass with AGOHOME that brings the holder home after a cancel in a pass that stays
PREVIEW_DPI = 300
LEAST_PREVIEW_ROW = -(-(LEAST_FIRST_LINE + 3600 // PREVIEW_DPI * 9) // (3600 // PREVIEW_DPI))  # the move to it is still a move
PREVIEW_MARGIN = 32  # lines of the preview before and after a frame's window (the one run on the scanner, 2026-12-10, came 13 lines late with 16)
# A stretch of the strip the holder only passes over (no frame of the scan in it) is crossed by a pass at 300 dpi and
# exposure 1, twelve times as quick as a pass at 3600 and exposure 1 (from_where); one shorter than this many lines
# of 3600 dpi goes into the pass of the frame next to it instead, as the margins between frames next to each other.
CROSS_LEAST = 600


PREVIEW_LATE = (4.9, 0.115)  # lines of 300 dpi: measured, see preview_start
# A 135i (ran on an owner's 2026-12-21 and 22): the same passes and moves, by the vendor's arithmetic on its tick and motor
# curve, with the resolutions and the exposure of a preview of its profile (models.PROFILES).
# A pass of a 135i by the infrared light alone ("infrared" in its dict; on no recording; ran on owners' over one frame
# at 1800 on 2026-12-21, over the frames of strips on 2026-12-24): lines per inch along the holder it may have. Across it is the whole line whatever this is. Its time is
# its lines times the line period, so 1200 takes a third of the time of 3600; 400 is the fewest lines the motor
# curve reaches at exposure 1 (docs/protocol.md, "An infrared pass of its own").
INFRARED_DPIS = (400, 600, 900, 1200, 1800, 3600)
IRMASK = 0x20  # reg 0x32 bit 5: the infrared light


def preview_exposure(model=models.OF135) -> float:
    """The shortest exposure of a preview pass on `model`."""
    return model.profile.preview_exposure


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
    of a whole pass at 3600 dpi, as app/scanning/scanner.py's plan gives it) and "sweep". Each pass covers the window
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


def strip_preview(exposure: float = 1) -> dict:
    """The preview of a strip scanned without idle moves: the whole pass at 300 dpi from the home sensor, after
    which the holder stays at the far end."""
    return {"first_line": 0, "lines": session.pass_lines(PREVIEW_DPI), "exposure": exposure, "dpi": PREVIEW_DPI,
            "home": True, "stay": True, "at_line": 0, "preview": True}


def strip_preview_back(position: int | None = None) -> dict:
    """The preview of a strip whose holder stands at the far end (after `strip_preview`), at line `position`: the
    pass at 300 dpi backward from there down to the first line a pass may have, after which the chip brings the
    holder home. "at_line": the first line of the whole pass (of 3600 dpi) it covers. Written 2026-12-12, not run
    on the scanner; backward passes at 300 dpi over frames have (2026-12-12 and 13)."""
    position = min(session.pass_lines(3600), far_end() if position is None else position)
    per_line = 3600 // PREVIEW_DPI
    lines = (position - LEAST_FIRST_LINE) // per_line
    return {"first_line": position, "lines": lines, "exposure": 1, "dpi": PREVIEW_DPI, "here": True, "reverse": True,
            "at_line": position - lines * per_line, "preview": True}


def far_end() -> int:
    """Where the holder stands after `strip_preview`, in lines of a whole pass at 3600 dpi (the arithmetic; where
    the pictures of the passes from there lie is found from the pictures)."""
    return session.pass_lines(PREVIEW_DPI) * (3600 // PREVIEW_DPI)


def from_far_end(frames, position: int | None = None, stay: bool = False) -> list:
    """The passes of `frames` ("first_line", "lines", "sweep", "pixels", "number" as frame_sweeps has them) for a
    holder that stands at the far end after `strip_preview`, at line `position` (None: far_end()): from_where's.
    Ran on the scanner 2026-12-12 before the crossings (one frame, one and three exposures, the first pass from the
    far end itself). Its preview of the frames at 300 dpi (no caller) went 2026-12-13: the editor previews the
    frames by preview_weave."""
    return from_where(frames, far_end() if position is None else position, stay)


def crossing_pass(start: int, stop: int, frame: int) -> dict:
    """The pass at 300 dpi and exposure 1 that takes the holder from line `start` to line `stop` (of 3600 dpi, a
    whole number of lines of 300 apart) over a stretch where nothing is scanned: "crossing", "pass_of_frame" -1,
    "frame" the frame it goes to; its data is dropped by the join. "at_line" here is the first line of the strip it
    covers in lines of 3600 dpi, as the frames' passes of the run have it."""
    per = 3600 // PREVIEW_DPI
    p = {"first_line": start, "lines": abs(start - stop) // per, "exposure": 1, "dpi": PREVIEW_DPI, "frame": frame,
         "pass_of_frame": -1, "at_line": min(start, stop), "here": True, "stay": True, "crossing": True}
    if stop < start:
        p["reverse"] = True
    return p


def neighbours(frames) -> list:
    """For each of `frames` but the last: True when it and the next meet half way (next to each other by "number",
    or closer than CROSS_LEAST lines)."""
    numbers = [f.get("number") for f in frames]
    return [(numbers[k] is not None and numbers[k + 1] == numbers[k] + 1)
            or frames[k]["first_line"] + frames[k]["lines"] + CROSS_LEAST > frames[k + 1]["first_line"]
            for k in range(len(frames) - 1)]


def frame_runs(frames, joined=None) -> list:
    """`frames` (their places from 0) in runs: neighbours (`joined`, else `neighbours`) with as many exposures each.
    The passes weave back and forth over one run, then go on to the next: the holder crosses a run again only to get
    past it after an even number of exposures, never the whole strip for a frame at the other end."""
    joined = neighbours(frames) if joined is None else joined
    runs = []
    for k, f in enumerate(frames):
        if runs and joined[k - 1] and len(f["sweep"]) == len(frames[k - 1]["sweep"]):
            runs[-1].append(k)
        else:
            runs.append([k])
    return runs


# Why a picture of the strip does not lie on the lines its pass was sent over (worked out 2026-12-21 from the first
# frames of a 135i, small copies of 12 lines, against its preview, and the 135's of 2026-12-13). Two things move it, on
# both models alike: a pass at 300 dpi and the preview's speed gets CROSSING_AHEAD lines ahead of its count while the
# motor comes up to speed, in the direction it goes, and stays ahead; and a change of direction takes up TURN_SLACK
# lines before the holder follows. After the preview the holder is PREVIEW_AHEAD lines ahead. So the picture of a pass
# lies `ahead_of` lines before the lines it was sent over:
#   135i, measured: 118 (preview, crossing back, frame), -2 (another crossing back), -102 (turned forward)
#   by these three:  115                                   0                           -104
#   135, measured:  227 (backward from the preview), 242 (then a crossing and a frame forward); by these: 230, 241
# FAR_END_EARLY is the first of the 135's cases, and until 2026-12-21 every pass was sent by it.
PREVIEW_AHEAD, CROSSING_AHEAD, TURN_SLACK = 126, 115, 104
CROSSING_SHORT = 120  # CROSSING_AHEAD in whole lines of 300 dpi (_from_where, forward only; 118 to -2 on a 135i is 120)


def ahead_of(passes: list, before: list = ()) -> list:
    """For each of `passes` of a strip, how many lines of 3600 dpi before the lines it was sent over its picture lies.
    `before`: the passes of the run so far, the preview from the home sensor first; [] stands for that preview alone."""
    ahead, backward, out = PREVIEW_AHEAD, False, []
    for p in [*before[1:], *passes]:
        way = bool(p.get("reverse"))
        if way != backward:
            ahead += TURN_SLACK if way else -TURN_SLACK
            backward = way
        out.append(ahead)
        if p.get("dpi") == PREVIEW_DPI and p["exposure"] <= PREVIEW_AHEAD_EXPOSURE:
            ahead += -CROSSING_AHEAD if way else CROSSING_AHEAD
    return out[len(out) - len(passes):]


PREVIEW_AHEAD_EXPOSURE = 1.5  # of a crossing; slower passes at 300 dpi hardly get ahead: their ramp is short
PLAN_ROUNDS = 4
INTO_LEAST = 32  # lines of 3600 between where the holder stands inside a frame's stretch and the frame's cut


def cut_lines(frame):
    """[first, end] of the lines of `frame` that make its picture (its "cut", else its "window"), or None."""
    w = frame.get("cut") or frame.get("window")
    return (w[0], w[1]) if w else None


def frame_bounds(frames, origin: int, early=0) -> list:
    """[first line, end] of the one stretch every pass of each of `frames` ("first_line", "lines", "sweep",
    "number") covers, in lines of 3600 dpi: its lines sent `early` lines early; frames next to each other by
    "number", or closer than CROSS_LEAST lines, meet half way between them. `early` may be one number, or for every
    frame the least and the most its passes need (from_where): the stretch then covers both. Every bound lies a whole number of lines
    of 300 dpi from line `origin` (where the holder stands, or where it starts), within the lines a pass may have."""
    per, end = 3600 // PREVIEW_DPI, session.pass_lines(3600)
    spans = [(f["first_line"], f["first_line"] + f["lines"]) for f in frames]
    if any(b[0] <= a[0] or b[1] < a[1] for a, b in zip(spans, spans[1:])):
        raise ValueError("the frames must be in their order along the holder")
    for number, f in enumerate(frames, 1):
        if not f["sweep"]:
            raise ValueError("frame %d has no exposure" % number)
    n = len(frames)
    joined = neighbours(frames)

    def down(line: int) -> int:
        """`line` on the grid of whole lines of 300 dpi from `origin`, at or before it."""
        return origin + (line - origin) // per * per

    def up(line: int) -> int:
        return origin - (origin - line) // per * per

    least, most = up(LEAST_FIRST_LINE), down(end)
    each = early if isinstance(early, list) else [(early, early)] * n
    bounds = []
    for k in range(n):
        # two frames that meet: half way, by the mean of what their passes need
        between = lambda a, b: down((spans[a][1] + spans[b][0]) // 2 - (sum(each[a]) + sum(each[b])) // 4)
        lo = between(k - 1, k) if k and joined[k - 1] else down(spans[k][0] - each[k][1])
        hi = between(k, k + 1) if k + 1 < n and joined[k] else up(spans[k][1] - each[k][0])
        bounds.append([max(least, lo), min(most, hi)])
    if any(hi <= lo for lo, hi in bounds):
        raise ValueError("a frame's pass cannot lie within lines %d to %d" % (LEAST_FIRST_LINE, end))
    return bounds


def from_where(frames, position: int | None, stay: bool = False, infrared: int | None = None, before: list = (),
               forward: bool = False) -> list:
    """The passes of `_from_where` (see there), each frame's stretch laid by where the pictures of its own passes will
    lie (`ahead_of`), which depends on the crossings and turns before them: planned with FAR_END_EARLY for all, then
    again with what that plan's passes need, until the plan stays the same. `before`: the passes of the open run so
    far (the preview first), for a holder that has made frames since the preview. From the home sensor (`position`
    None), or in a run that began there without a preview, every pass is sent by FAR_END_EARLY as before: nothing was
    measured there. `forward`: every pass of a frame forward (`_from_where`); whether such a plan may be sent is
    `forward_fits`'s to say."""
    early, plan = FAR_END_EARLY, None
    for _ in range(PLAN_ROUNDS):
        new = _from_where(frames, position, stay, infrared, early, forward)
        if position is None or not FAR_END_EARLY or (before and not before[0].get("preview")):
            return new
        if new == plan:
            break
        plan, need = new, {}
        for p, ahead in zip(plan, ahead_of(plan, before)):
            if p["pass_of_frame"] >= 0 or p.get("infrared"):
                # forward only: what the crossings before were sent shorter by is in "first_line", not in "at_line"
                need.setdefault(p["frame"], []).append(ahead + (p["first_line"] - p["at_line"] if forward else 0))
        early = [(min(need[k]), max(need[k])) for k in range(1, len(frames) + 1)]
    return _where_they_lie(plan, before) if forward else plan


def _where_they_lie(plan: list, before: list) -> list:
    """`plan` (passes of frames forward only) with "at_line" where the picture of the frame's first pass lies by
    `ahead_of`, one line for all passes of a frame: scan after scan of a strip the count and the place drift apart
    (every scan begins with a crossing back), and the editor looks for a picture near "at_line"."""
    per, end, at = 3600 // PREVIEW_DPI, session.pass_lines(3600), {}
    out = []
    for p, ahead in zip(plan, ahead_of(plan, before)):
        if p["pass_of_frame"] >= 0 or p.get("infrared"):
            span = p["lines"] * (3600 // p.get("dpi", 3600))
            line = at.setdefault(p["frame"], max(0, min(end - span, p["first_line"] + round(ahead / per) * per)))
            p = {**p, "at_line": line}
        out.append(p)
    return out


def _from_where(frames, position: int | None, stay: bool, infrared: int | None, early, forward: bool = False) -> list:
    """The passes at 3600 dpi of `frames` ("first_line", "lines", "sweep", "pixels", "number", "window" or "cut" as
    as frame_sweeps has them) for a holder that stands at line `position` of an open run (after `strip_preview`, or after
    passes of this kind that stayed): no fast move and no way home, every pass starts where the one before stopped
    and only the direction changes. `position` None: the holder is at the home sensor; the fast move takes it to the
    first frame's stretch and everything after is as from a holder standing there (a run of its own, with its own
    calibration: Driver.scan_frames with `stay`; written 2026-12-13, not run on the scanner).

    Each frame has one stretch of the strip that every pass of it covers: its lines, sent `early` lines early (the
    picture of a pass that turned round lies that much later; from_where works it out); frames next to each other by "number", or
    closer than CROSS_LEAST lines, meet half way between them. The holder goes first to the end of the frames
    nearer to it, then over the frames towards the other end run by run (`frame_runs`: neighbours with as many
    exposures): the first exposures over the run, the second ones back over it, the third as the first, then on to
    the next run (2026-12-13: before, every exposure level went over all frames, and OptiScan of frames 1 and 6
    crossed the whole strip twice). A stretch where nothing is scanned on the way (from where the holder stands to
    the frames, a frame left out, a run passed again after an even number of exposures) is crossed by a pass at 300
    dpi and exposure 1 (`crossing_pass`) instead of being scanned at 3600. Every bound lies a whole number of lines
    of 300 dpi from `position`, so every crossing ends on one. A stretch shorter than CROSS_LEAST between the
    holder and the frames is scanned with the frame next to it, and so is the start of the first frame's stretch when
    the holder stands a little way into it but before its cut (INTO_LEAST; the end of the last frame's backward the
    same, FAR_END_EARLY more away from the cut): the holder then goes on without turning round for a few lines.

    `infrared` (a 135i; ran on owners' 2026-12-21 and 24): lines per inch along of a pass by the infrared light alone
    (INFRARED_DPIS, FramePasses) made over every frame after the last exposure of its run, the way the next exposure
    would go: "infrared", its "dpi", "pass_of_frame" -1 and "crossing", so that whoever joins the colour passes
    leaves it out; "lines" are its own, the stretch is the frame's.

    `forward` (the person's choice in the editor, Settings, General; written 2026-12-25, not run on a scanner as a
    run): no pass of a frame is made backward. The runs go from the first frame to the last, every exposure of a run
    and its infrared pass forward over it, and the holder comes back to the run's start by a crossing each time, as
    ultra_weave has it for 7200. It ends at the last frame's far side. A crossing takes the holder CROSSING_AHEAD lines
    further than is counted, and with no backward pass between them that adds up; so every crossing after the first
    pass of a frame is sent CROSSING_SHORT lines shorter, and all passes of a frame lie on the same lines of the film. What ran of it: a crossing back and frames
    forward after it, on the 135 (2026-12-13, the picture 242 lines late) and on a 135i (2026-12-21, and an owner's
    last frame of three strips, 2026-12-24).

    The last pass has the chip bring the holder home; with `stay` it stays where that pass stopped and the run is
    left open for the next scan (`FramePasses.more`). Every pass has "frame" (place in `frames`, from 1),
    "pass_of_frame" (-1 for a crossing) and "at_line" (the first line of the strip it covers, lines of 3600 dpi).

    Ran on the 135 in the editor on 2026-12-13 (docs/protocol/strip.md, "The run of 2026-12-13 on the scanner"): six
    frames backward from the far end, a frame from among the frames after a crossing, a frame at three exposures back
    and forth, the strip left open after each. The stretches were then all sent FAR_END_EARLY early. As `ahead_of` plans
    them since 2026-12-21 they ran on an owner's 135i (2026-12-22), not on the 135 as far as the notes say."""
    if not frames:
        return []
    home = position is None
    # from the home sensor: the grid of the bounds starts where the fast move takes the holder, the first frame's stretch
    position = frames[0]["first_line"] - FAR_END_EARLY if home else min(session.pass_lines(3600), position)
    bounds = frame_bounds(frames, position, early)
    if not home:
        # a short way between the holder and the frames is scanned with the frame next to it
        if not forward and 0 < position - bounds[-1][1] < CROSS_LEAST:  # forward only: the holder goes back over it anyway
            bounds[-1][1] = position
        if 0 < bounds[0][0] - position < CROSS_LEAST:
            bounds[0][0] = position
        # the holder a little way into the first frame's stretch, before its cut (the next ▶ after the frame before):
        # forward from there, no short crossing back and turn; the same backward into the last frame's, where the
        # picture of a backward pass lies FAR_END_EARLY late
        head, tail = cut_lines(frames[0]), cut_lines(frames[-1])
        if (head and bounds[0][0] < position < min(bounds[0][1], bounds[0][0] + CROSS_LEAST)
                and position <= head[0] - INTO_LEAST):
            bounds[0][0] = position
        elif (not forward and tail and max(bounds[-1][0], bounds[-1][1] - CROSS_LEAST) < position < bounds[-1][1]
              and position >= tail[1] + FAR_END_EARLY + INTO_LEAST):
            bounds[-1][1] = position
    low, high = bounds[0][0], bounds[-1][1]
    if home or forward or position <= low:
        backward = False
    elif position >= high:
        backward = True
    else:  # the holder stands among the frames: to the nearer end of them first
        backward = high - position <= position - low
    out, where = [], None if home else position
    short = 0  # forward only: lines the count is behind the bounds, for the crossings sent shorter so far
    for run in frame_runs(frames)[::-1 if backward else 1]:
        way = backward  # each run begins in the holder's direction of travel
        exposures = len(frames[run[0]]["sweep"])
        for i in range(exposures + (1 if infrared else 0)):
            for k in (reversed(run) if way else run):
                lo, hi = bounds[k]
                if forward and where is not None and where != lo + short and any(p["pass_of_frame"] >= 0 for p in out):
                    short += CROSSING_SHORT if where > lo + short else -CROSSING_SHORT
                lo, hi = lo + short, hi + short
                first, last = (hi, lo) if way else (lo, hi)
                if where is not None and where != first:  # over what is not scanned on the way, quickly
                    out.append(crossing_pass(where, first, k + 1))
                if i == exposures:  # the infrared light alone, at its own lines along
                    per = 3600 // infrared
                    if infrared not in INFRARED_DPIS or (hi - lo) % per:
                        raise ValueError("an infrared pass at %d dpi does not fit the frame's %d lines" % (infrared, hi - lo))
                    p = {"first_line": first, "lines": (hi - lo) // per, "exposure": 1, "frame": k + 1, "pass_of_frame": -1,
                         "at_line": lo - short, "stay": True, "infrared": True, "crossing": True, "dpi": infrared}
                else:
                    p = {"first_line": first, "lines": hi - lo, "exposure": frames[k]["sweep"][i], "frame": k + 1,
                         "pass_of_frame": i, "at_line": lo - short, "stay": True}
                if where is not None:
                    p["here"] = True
                if way:
                    p["reverse"] = True
                if "pixels" in frames[k] and i < exposures:
                    p["window_pixels"] = list(frames[k]["pixels"])
                out.append(p)
                where = last
            way = not way and not forward
    if not stay:
        del out[-1]["stay"]  # the chip brings the holder home after it
    return out


AHEAD_MOST = 60  # lines a pass of a frame may lie from its "at_line" by the reckoning: the passes of a frame are joined
ROOM_LEAST = 24  # lines a pass has at the least before and after its frame's cut


def within_the_pass(plan: list) -> bool:
    """Whether every pass of `plan`, as it is sent, lies within the whole pass: what FramePasses._checked refuses otherwise.
    The passes of a "Forward only" plan move along by CROSSING_SHORT with every way back, and may leave it at either end."""
    end = session.pass_lines(3600)
    for p in plan:
        span = p["lines"] * (3600 // p.get("dpi", 3600))
        lo, hi = (p["first_line"] - span, p["first_line"]) if p.get("reverse") else (p["first_line"], p["first_line"] + span)
        if hi > end or lo < LEAST_FIRST_LINE:
            return False
    return True


def forward_fits(plan: list, frames: list, before: list = ()) -> bool:
    """Whether `plan` (from_where's for `frames` with `forward`, the holder standing in a run opened by a preview) may
    be sent, by where the holder really stands in each pass (`ahead_of`): within the lines it has been over, every pass
    of a frame within AHEAD_MOST lines of its "at_line", and the cut of its frame whole in it with ROOM_LEAST lines to
    spare. A frame without a cut is not looked at. True for a run that did not begin with a preview: nothing is
    reckoned there. (After the check tsaijack wrote for the last frame of a 135i's strip, issue 26.)"""
    if before and not before[0].get("preview"):
        return True
    for p, ahead in zip(plan, ahead_of(plan, before)):
        span = p["lines"] * (3600 // p.get("dpi", 3600))
        lo, hi = (p["first_line"] - span, p["first_line"]) if p.get("reverse") else (p["first_line"], p["first_line"] + span)
        lo, hi = lo + ahead, hi + ahead
        if lo < LEAST_FIRST_LINE or hi > far_end() + PREVIEW_AHEAD + TURN_SLACK:
            return False
        if p["pass_of_frame"] < 0 and not p.get("infrared"):
            continue
        cut = cut_lines(frames[p["frame"] - 1])
        if abs(lo - p["at_line"]) > AHEAD_MOST or cut and not lo + ROOM_LEAST <= cut[0] < cut[1] <= hi - ROOM_LEAST:
            return False
    return True


def ultra_weave(frames, position: int | None = None, stay: bool = False) -> list:
    """The passes at 7200 dpi (ultra resolution: both rows of the sensor kept, widescan.py) of `frames` (as for
    from_where, in lines of 3600 dpi). A pass at 7200 is made forward only, so every pass of a frame runs forward
    over the frame's stretch (frame_bounds, not sent early: the holder has turned forward before it); the holder
    goes back between them by a crossing at 300 dpi, and over what is not scanned on the way forward too. Run by
    run (`frame_runs`): the first exposures of the run's frames in one go, a crossing back to the run's start, the
    second ones, and so on, then on to the next run: the holder never comes home in between.

    `position` None: the holder is at the home sensor and the fast move takes it to the first frame (a run of its
    own at 7200 dpi). Else it stands at line `position` of an open run (the strip of the preview, a run of 3600 in
    which passes at 7200 are allowed with both rows): a crossing to the first frame, back or forward. The chip brings
    the holder home after the last pass, or with `stay` it stays there. Every frame pass has "dpi" 7200, "lines"
    and "at_line" in lines of 7200 dpi, "first_line" of 3600 as ever; a crossing's "at_line" is in lines of 7200 too.

    Ran on the scanner 2026-12-13: one frame at 7200 in the strip's run of 3600, from where the pass before had stopped,
    with no crossing between. Before that frames at 7200 with both rows from the home sensor by the forward chains of
    2026-12-11 and 12, since replaced by this plan: two neighbours one after the other at one exposure, further
    exposures each after a fast move and with the chip's return. Not run as far as the notes say: a crossing in a run
    with passes at 7200, before the first frame or back to it for its next exposure."""
    if not frames:
        return []
    end = session.pass_lines(3600)
    home = position is None
    origin = frames[0]["first_line"] if home else min(end, position)
    bounds = frame_bounds(frames, origin)
    if not home and 0 < bounds[0][0] - origin < CROSS_LEAST:  # a short way to the first frame: scanned with it
        bounds[0][0] = origin
    head = cut_lines(frames[0])
    if not home and head and bounds[0][0] < origin < bounds[0][1] and origin <= head[0] - INTO_LEAST:
        bounds[0][0] = origin  # a little way into the first frame's stretch, before its cut: on from there, no crossing back
    if home and bounds[0][0] < LEAST_FIRST_LINE:
        raise ValueError(f"a frame's pass cannot begin before line {LEAST_FIRST_LINE}")
    out, where = [], None if home else origin
    for run in frame_runs(frames):  # run by run (2026-12-13; before, each exposure level went over all frames)
        for i in range(len(frames[run[0]]["sweep"])):
            for k in run:
                lo, hi = bounds[k]
                if where is not None and where != lo:  # back to the frame, or forward over what is not scanned
                    crossing = crossing_pass(where, lo, k + 1)
                    crossing["at_line"] *= 2
                    out.append(crossing)
                p = {"first_line": lo, "lines": 2 * (hi - lo), "exposure": frames[k]["sweep"][i], "dpi": 7200, "frame": k + 1,
                     "pass_of_frame": i, "at_line": 2 * lo, "stay": True}
                if where is not None:
                    p["here"] = True
                if "pixels" in frames[k]:
                    p["window_pixels"] = list(frames[k]["pixels"])
                out.append(p)
                where = hi
    if not stay:
        del out[-1]["stay"]  # the chip brings the holder home after it
    return out


def preview_weave(frames, position: int | None = None, stay: bool = False) -> list:
    """The passes at 300 dpi of a preview of `frames` ("window", "sweep", "pixels", "number") with no way home
    between the exposures: run by run (`frame_runs`: frames next to each other with as many exposures), the first
    exposures of the run's frames in one go, the second ones over the same lines the other way, the third as the
    first, then on to the next run; the chip brings the holder home after the last pass only, or with `stay` (a
    holder away from the home sensor only) the holder stays where the last pass stopped and the run is left open for
    the scan that follows (from_where). `position` None: the holder is at the home sensor, the fast move goes to the
    first frame and the first exposures run forward. Else it stands at line `position` after `strip_preview` (or
    after passes that stayed) and they run backward from there, the last frame first (sent PREVIEW_EARLY lines
    early, which is later: the number is negative); when a frame reaches beyond the holder, a crossing forward to the end of the last
    frame comes first.

    A run the holder must get past again (after an even number of exposures) is crossed at exposure 1, and so is
    the strip between the far end and the last frame ("crossing" true: the quickest way there is, its data is not
    part of any frame; "frame" says which one it lies at, "pass_of_frame" is -1). The passes of a frame all cover the same lines: the bounds between the
    frames lie whole lines of 300 dpi from where the holder starts. Every pass has "frame", "pass_of_frame",
    "at_line" (the first line it covers in a whole pass at 300 dpi) and "dpi". Written 2026-12-12; ran in the
    editor the same evening from the far end with one exposure per frame and the holder home after it (scans
    20261212-222710, -225149, -233716, -233913: the crossing and six backward passes at 300 dpi), and on 2026-12-13
    from among the frames, with a crossing forward, three exposures of one frame and `stay`."""
    if stay and position is None:
        raise ValueError("a preview of the frames from the home sensor is a run of its own: it ends at the home sensor")
    if not frames:
        return []
    per, end = 3600 // PREVIEW_DPI, session.pass_lines(3600)
    far = position is not None
    spans = []
    for number, f in enumerate(frames, 1):
        if not f["sweep"]:
            raise ValueError("frame %d has no exposure" % number)
        lo, hi = preview_span(f["window"])
        spans.append((lo * per, hi * per))
    if any(b[0] <= a[0] or b[1] < a[1] for a, b in zip(spans, spans[1:])):
        raise ValueError("the frames must be in their order along the holder")
    out = []
    if far:
        position = min(end, position)
        # a frame reaches beyond the holder (it stands among the frames after a scan): first forward, at 300 dpi and
        # exposure 1, to where the last frame's stretch ends, then backward from there as from the far end (ran on the
        # scanner 2026-12-13; before, the holder went home and the preview began there)
        reach = position + -(-(spans[-1][1] - PREVIEW_EARLY - position) // per) * per
        while reach > end:
            reach -= per
        if reach - position >= per:
            out.append({"first_line": position, "lines": (reach - position) // per, "exposure": 1, "dpi": PREVIEW_DPI,
                        "frame": len(frames), "pass_of_frame": -1, "at_line": position // per, "here": True, "stay": True,
                        "crossing": True})
            position = reach
    origin = position if far else spans[0][0]
    early = PREVIEW_EARLY if far else 0

    def grid(line: int) -> int:
        """`line` on a whole line of the passes, which are counted from where the holder starts; from the far end
        `early` lines before it (rounded towards the holder)."""
        return origin - (origin - line + early) // per * per if far else origin + (line - origin) // per * per

    # the last frame's end: from the far end no further than where the holder stands (grid() has the lines early
    # already; before 2026-12-13 they were taken early twice there)
    edges = [grid(spans[0][0]), *(grid((a[1] + b[0]) // 2) for a, b in zip(spans, spans[1:])),
             min(grid(spans[-1][1]), origin) if far else grid(min(spans[-1][1], end))]
    bounds = list(zip(edges, edges[1:]))
    if any(lo < LEAST_FIRST_LINE or hi <= lo for lo, hi in bounds):
        raise ValueError("a frame's pass cannot begin before line %d" % LEAST_FIRST_LINE)
    if far and position - edges[-1] >= per:  # the way from the far end to the last frame
        out.append({"first_line": position, "lines": (position - edges[-1]) // per, "exposure": 1, "dpi": PREVIEW_DPI,
                    "frame": len(frames), "pass_of_frame": -1, "at_line": edges[-1] // per, "here": True, "stay": True,
                    "reverse": True, "crossing": True})
    at = len(frames) if far else 0  # the bound the holder stands at: frames at..n-1 lie beyond it

    def add(k: int, backward: bool, e: float, level: int) -> None:
        """The pass over frame k's stretch; `level` -1: a crossing at exposure 1."""
        lo, hi = bounds[k]
        p = {"first_line": hi if backward else lo, "lines": (hi - lo) // per, "exposure": e, "dpi": PREVIEW_DPI,
             "frame": k + 1, "pass_of_frame": level, "at_line": lo // per, "here": True, "stay": True}
        if not out and not far:  # the fast move from the home sensor
            del p["here"]
            p["first_line"] = preview_start(lo // per, e)
        if backward:
            p["reverse"] = True
        if level < 0:
            p["crossing"] = True
        if "pixels" in frames[k]:
            p["window_pixels"] = list(frames[k]["pixels"])
        out.append(p)

    # run by run (frames next to each other with as many exposures): the levels back and forth over a run, then on
    # to the next; a run passed again to get beyond it is crossed at exposure 1
    numbers = [f.get("number") for f in frames]
    joined = [(numbers[k] is not None and numbers[k + 1] == numbers[k] + 1) or spans[k][1] + CROSS_LEAST > spans[k + 1][0]
              for k in range(len(frames) - 1)]
    for run in frame_runs(frames, joined)[::-1 if far else 1]:
        a, b, way = run[0], run[-1] + 1, far
        for i in range(len(frames[a]["sweep"])):
            target = b if way else a
            while at != target:  # across what lies between the holder and the run's end it starts from
                if at > target:
                    add(at - 1, True, 1, -1)
                    at -= 1
                else:
                    add(at, False, 1, -1)
                    at += 1
            for k in (range(b - 1, a - 1, -1) if way else range(a, b)):
                add(k, way, frames[k]["sweep"][i], i)
            at = a if way else b
            way = not way
    if not stay:
        del out[-1]["stay"]  # the chip brings the holder home after it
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
    # both rows of the sensor (widescan.WideFramePasses): a run of 3600 dpi may have passes at 7200 too, made in the
    # same eighth steps (ultra resolution in a strip left open by the preview; ran with one frame, 2026-12-13)
    two_rows = False
    more_dpis: tuple = ()  # of a run besides the model's own (optiscan/plustek/model135i/driver135i.py: a 135i's 7200)

    def __init__(self, io, sink, passes, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                 after_pass: bool = False, dpi: int = 3600, open_end: bool = False, infrared: bool = False):
        """`passes`: one dict per pass with "first_line" (of a whole pass at
        3600 dpi: where the fast move goes), "lines" (of the pass itself, at
        `dpi`) and "exposure". `sink(number, data)` takes the image data of
        pass `number` (from 0) as it arrives.

        `dpi` 300 makes every pass the quick pass of a preview (half steps,
        optiscan/plustek/sequences/scan.py) over the frame alone: the frames at their exposures
        in a fraction of the time. Not the vendor's; run on the scanner from 2026-12-10 on (first one frame, exposures 3.3, 5.5, 12).

        Three more things for a strip scanned without idle moves (written 2026-12-12; the preview that stays, passes
        from where it stopped and `home_now` ran in `oneway` the same day, docs/protocol.md "A strip without idle
        moves"; see `from_where`). A pass with "home" starts at the home sensor with no move before it (the first pass of a run
        only): with "stay" it is the preview that leaves the holder at the far end. A pass with "dpi" is made at
        that resolution instead of the run's (300: the preview, in half steps, inside a run of 3600). `open_end`:
        the last pass may "stay" and the run is not finished: `more(passes)` goes on from where the holder stands,
        with the same calibration, as often as its last pass stays; `home_now()` brings the holder home instead.

        A 135i only (the vendor's driver read but no recording of it; ran on owners' 2026-12-21 and 24): a pass with
        "infrared" is made with the lamp off and the infrared light on (reg 0x32 bit 5), at its "dpi" along the
        holder (INFRARED_DPIS, forward or backward) and the whole line across, with a shading table of its own from
        white lines taken under that light in the calibration. `infrared`: take those lines although no pass of
        `passes` asks for them, for a pass of `more` later."""
        model = getattr(io, "model", models.OF135)
        self.pass_dpis = model.profile.pass_dpis + self.more_dpis
        if dpi not in self.pass_dpis:
            raise ValueError("a scan frame by frame is made at %s dpi" % " or ".join(map(str, self.pass_dpis)))
        self.flat = flat(model)
        super().__init__(io, None, sleep, clock, lamp_on, DEFAULT_STEPS if dpi >= 3600 else HALF, self.flat, 1, dpi, after_pass)
        self.line_gain = _HALF_SCALE
        self.run_dpi, self.run_steps = dpi, self.step_select
        self.open_end = open_end
        self.made = 0  # passes run so far, over `steps` and every `more`
        self.calibration: dict | None = None
        self.infrared = infrared or any(p.get("infrared") for p in passes)
        self.passes = self._checked(list(passes), None)
        self.dark_exposures = {p["exposure"] for p in self.passes} - {1}
        self.frame_sink = sink
        self.away = False
        self.after_cut = False  # the short pass home after a cancel in a pass that stays (_cancelled_away)

    def _checked(self, passes: list, previous) -> list:
        """`passes` if they can follow `previous` (the last pass before them, None at the start of the run)."""
        end = session.pass_lines(3600)
        first = previous is None
        for n, p in enumerate(passes):
            dpi = p.get("dpi", self.run_dpi)
            infrared = bool(p.get("infrared", False))
            if infrared:
                if not (self.own and self.model.infrared):
                    raise ValueError(f"the {self.model.name} has no infrared light")
                if not self.infrared:
                    raise ValueError("this run was calibrated without the infrared light: no infrared pass in it")
                if dpi not in INFRARED_DPIS or dpi > self.run_dpi:
                    raise ValueError("an infrared pass is made at one of %s dpi" % (INFRARED_DPIS,))
            elif dpi not in self.pass_dpis or (dpi > self.run_dpi and not (self.two_rows and self.run_dpi >= 3600)):
                raise ValueError("a pass of this run is made at %d dpi or below, at one of %s" % (self.run_dpi, self.pass_dpis))
            if self.own and self.shape.line_periods > 1 and (dpi != self.run_dpi or infrared):
                # a 135i's run of both rows: its line, calibration and shading table are those of 7200 only
                raise ValueError("every pass of a run at %d dpi on the %s is made at %d dpi, by the lamp" % (self.run_dpi, self.model.name, self.run_dpi))
            per_line = 3600 / dpi  # a line of the pass in lines of 3600 dpi
            if p.get("home", False):
                if not (first and n == 0) or p.get("here") or p.get("reverse") or p["first_line"] != 0:
                    raise ValueError("only the first pass of a run starts at the home sensor, forward from line 0")
            elif not p.get("here", False):
                feed_steps(p["first_line"])
            if p.get("reverse", False):
                if dpi not in (3600, PREVIEW_DPI) and not infrared:
                    raise ValueError("a backward pass is made at 3600 dpi, or at %d for the preview" % PREVIEW_DPI)
                # a backward pass covers the lines first_line - lines .. first_line (of 3600 dpi)
                if p["lines"] < 1 or p["first_line"] > end or p["first_line"] - p["lines"] * per_line < LEAST_FIRST_LINE:
                    raise ValueError("a backward pass must lie within lines %d to %d of the whole pass" % (LEAST_FIRST_LINE, end))
            elif p["lines"] < 1 or (p["first_line"] + p["lines"] * per_line > end
                                    # the vendor's whole pass at a lower dpi ends a few lines of 3600 dpi later
                                    and not (p.get("home", False) and p["lines"] <= session.pass_lines(dpi))):
                raise ValueError("a frame's pass must lie within the whole pass of %d lines" % end)
            if not exposure_allowed(p["exposure"], self.exposures):
                raise ValueError(f"exposure must be between 1 and {max(self.exposures)}")
            if self.own:  # another model's curve: the holder must get as fast as the pass wants it
                scan_table(self.run_steps if dpi >= 3600 else HALF, p["exposure"], dpi, self.shape)
        for n, p in enumerate(passes):
            here, stay = p.get("here", False), p.get("stay", False)
            if here and (previous is None or not previous.get("stay", False)):
                raise ValueError("pass %d starts where the pass before stopped, which must be a 'stay' pass" % n)
            if previous is not None and previous.get("stay", False) and not here:
                raise ValueError("pass %d follows a 'stay' pass and must be a 'here' pass" % n)
            previous = p
        if previous is not None and previous.get("stay", False) and not self.open_end:
            raise ValueError("the last pass must not 'stay': the holder must end at the home sensor")
        return passes

    def expect(self, reg: int, *known: int) -> int:
        if self.away:
            if reg == 0x100:
                return self.read(reg)
            if reg == REG_STATUS:
                known = tuple(k & ~LOADER for k in known)
                known += tuple(k | FEEDFSH for k in known)
                if self.after_cut:  # "scan finished" may stay clear after a pass ended early, as after a cancelled whole pass
                    known += tuple(k & ~SCANFSH for k in known)
        if reg == REG_STATUS and self.lamp_line == "003=20":
            # A pass by the infrared light alone: no recording has reg 0x101 in a pass with the lamp off. A 135 reads
            # the lamp bit clear then (d0 after every pass); a chip that keeps it set is taken too, and what it
            # read is kept for the pass's result ("status_lamp_off").
            known += tuple(k | LAMP for k in known)
            self.lamp_off_status = value = super().expect(reg, *known)
            return value
        return super().expect(reg, *known)

    lamp_off_status = None

    @property
    def open(self) -> bool:
        """The run is not finished: the holder stands where the last pass stopped and `more` or `home_now` follows."""
        return self.calibration is not None and bool(self.passes) and bool(self.passes[-1].get("stay", False))

    todo = None  # what `run` does in place of the whole run: the passes of `more` or `home_now`

    def steps(self) -> dict:
        return self.todo() if self.todo else self._whole()

    def _whole(self) -> dict:
        self._setup()
        result = self._front_end()
        result.update(self._prepare(result))
        self.loaded = 1
        self.calibration = result
        done = self._passes(self.passes, 0)
        self._rest()
        return {**result, "passes": done, "lines": self.lines, "blocks": self.blocks, "status": self.status}

    def more(self, passes: list) -> dict:
        """Further passes of a run left open (`open_end`, the last pass a "stay"): the first is a "here" pass. The
        sink gets them numbered on from the passes before. Run as `run` runs `steps`: an error stops the motor."""
        if not self.open:
            raise ValueError("the run is not open: its last pass did not stay")
        passes = self._checked(list(passes), self.passes[-1])
        first = len(self.passes)
        self.passes += passes
        return self._run_only(lambda: self._more(passes, first))

    def _run_only(self, todo) -> dict:
        self.todo = todo
        try:
            return self.run()
        finally:
            self.todo = None

    def _more(self, passes: list, first: int) -> dict:
        done = self._passes(passes, first)
        self._rest()
        return {**self.calibration, "passes": done, "lines": self.lines, "blocks": self.blocks, "status": self.status}

    @property
    def position(self) -> int | None:
        """Where the holder stands while the run is open: the line (of a whole pass at 3600 dpi) the last pass
        stopped at, by the arithmetic of the passes (no more than the lines of a whole pass). None when the run is
        not open (the holder at the home sensor)."""
        if not self.open:
            return None
        last = self.passes[-1]
        dpi = last.get("dpi", self.run_dpi)
        span = round(last["lines"] * 3600 / dpi)
        at = last["first_line"] - span if last.get("reverse") else last["first_line"] + span
        return min(session.pass_lines(3600), at)

    def home_now(self) -> dict:
        """The holder home from where an open run left it: a short pass with AGOHOME (HOME_LINES lines, the data
        dropped), as after a cancel in a pass that stays, and the end of the run."""
        if not self.open:
            raise ValueError("the run is not open: the holder is at the home sensor")
        last = self.passes[-1]
        at = min(session.pass_lines(3600), max(LEAST_FIRST_LINE + HOME_LINES, self.position))
        # backward: forward from the far end there may be no way left, and a backward pass with AGOHOME brought
        # the holder home on the scanner (2026-12-07)
        short = {"first_line": at, "lines": HOME_LINES, "exposure": 1, "here": True, "reverse": True, "dropped": True}
        self._checked([short], last)
        self.passes.append(short)
        return self._run_only(lambda: self._more([short], len(self.passes) - 1))

    def _rest(self) -> None:
        """After the passes asked for. A run left open waits for the person with the holder inside: on a 135i the
        shutter bit is cleared for the wait, as the vendor's program clears it 0.8 s after its pass (`_passes`
        sets it again). What the bit switches is not known; the vendor's keeps it set from the scan request to
        the end of the pass, three minutes."""
        if not self.open:
            self._finish()
        elif self.own and self.shutter_set:
            self.where = "the run waits: shutter bit"
            self.write((0x15, self.expect(0x15, REG15_135I) & ~SHUTTER_135I))
            self.shutter_set = False

    def _passes(self, passes: list, first: int) -> list:
        done = []
        for number, p in enumerate(passes, first):
            if self.own and not self.shutter_set:
                self.where = "shutter bit before pass %d" % number
                self.write((0x15, REG15_135I))  # as the scan-mode table sets it
                self.shutter_set = True
            if self.made:
                # The vendor's line period back before every pass but the first, with the motor stopped, as the
                # calibration leaves it after each block of dark lines: every pass then comes up from it as the first
                # pass of the run does. A pass at a shorter exposure than the pass before it gave no data on the
                # scanner (2026-12-10, four times; docs/protocol.md, "A shorter exposure after a longer one").
                self.where = "line period back before pass %d" % number
                self.text(*self.period(LPERIOD))
                self.sleep(PAUSE_SETTLE)
            infrared = bool(p.get("infrared", False))
            self._table_for(p["exposure"], self.calibration, *((True,) if infrared else ()))
            if p.get("here", False):
                self.where = "pass %d, from where the pass before stopped" % number
                paused = self.pause_seconds
                before = self.passes[number - 1] if number else {}
                if bool(before.get("reverse", False)) != bool(p.get("reverse", False)):
                    paused = max(paused, TURN_PAUSE)  # the holder turns round: let it come to rest first
                if paused > 0:
                    self.sleep(paused)
                self.text("003=20" if infrared else "003=30")
                self.away = True
                moved = 0.0
            elif p.get("home", False):
                self.where = "pass %d, from the home sensor" % number
                paused, moved = 0.0, 0.0
            else:
                moved = self._move(p["first_line"])
            self.exposure, self.pass_lines = p["exposure"], p["lines"]
            self.dpi = p.get("dpi", self.run_dpi)
            self.step_select = self.run_steps if self.dpi >= 3600 else HALF
            if self.step_select == HALF and self.run_steps != HALF and self.made:
                self.write((0xA0, moves.reg_a0(HALF)))  # the passes before left the step of theirs in it
            self.sink = (lambda data: None) if p.get("dropped") else (lambda data, number=number: self.frame_sink(number, data))
            # only optiscan/plustek/trials/backtest.py's passes carry these keys; reg 0x02: 30, 34, 10, 14
            self.pass_reg02 = 0x30 + (0x04 if p.get("reverse") else 0) - (0x20 if p.get("stay") else 0)
            lit = self.lit
            try:
                if infrared:
                    self._infrared_light(True)
                r = self._pass()
                if infrared and self.lamp_off_status is not None:
                    r["status_lamp_off"] = self.lamp_off_status
            finally:
                if infrared:
                    self._infrared_light(False)
                    self.lit = lit
                self.away = False
                self.pass_reg02 = 0x30
                self.dpi, self.step_select = self.run_dpi, self.run_steps
            r.update(self._stopped() if p.get("stay") else self._return())
            if p.get("here", False) and paused > 0:
                r["pause_seconds"] = paused
            done.append({"move_seconds": moved, **r})
            self.made += 1
        return done

    # optiscan/plustek/sequences/widescan.py has its own of these three
    def _prepare(self, result: dict) -> dict:
        return self._shading(result["offsets"], result["dac_diff"])

    def _table_for(self, exposure: int, result: dict, infrared: bool = False) -> None:
        if infrared:
            if self.loaded != ("infrared", exposure):
                self.where = "infrared shading table for exposure %g" % exposure
                level = divided(shading.PIXELGAIN_INFRARED, exposure)
                self._upload_shading(shading.final_entries(self._dark_for(exposure, result), result["white_infrared"], level))
                self.loaded = ("infrared", exposure)
        elif exposure != self.loaded:
            self.where = "shading table for exposure %g" % exposure
            level = divided(self.flat[1], exposure)
            self._upload_shading(shading.final_entries(self._dark_for(exposure, result), result["white_lines"], level))
            self.loaded = exposure

    def _other_light(self, dark_offsets, dark) -> dict:
        """The white lines of the infrared light, for the shading table of an infrared pass: the dark lines once
        more, lamp off, with reg 0x32 bit 5 set. They come without shading, so the dark level is taken off here.
        Not the vendor's (its infrared pass has a calibration of its own with a second gain search): at the gain
        codes of the colour the infrared white lines read 36000-50000 in an owner's Toggle recording."""
        if not self.infrared:
            return {}
        self._infrared_bit(True)
        try:
            data, _ = self._still_lines("infrared white lines", LPERIOD, dark_offsets, STATUS_IDLE)
        finally:
            self._infrared_bit(False)
        white = shading.level(samples(data, self.shape.line_pixels))
        return {"white_infrared": [max(1, w - d) for w, d in zip(white, dark)]}

    def _infrared_bit(self, on: bool) -> None:
        value = self.read(0x32)
        self.write((0x32, value | IRMASK if on else value & ~IRMASK))

    def _infrared_light(self, on: bool) -> None:
        """Before an infrared pass: the lamp off and to stay off (the pass writes `lamp_line`), the infrared light
        on; the status is the one without the lamp bit. After it: the light off, the lamp line the usual one (the
        end of a pass has the lamp off anyway)."""
        self.where = "infrared light %s" % ("on" if on else "off")
        if on:
            self.text("003=20")
            self.lamp_line, self.lit = "003=20", self.lit & ~LAMP
        else:
            self.lamp_line = "003=30"
        self._infrared_bit(on)

    @staticmethod
    def _dark_for(exposure, result: dict) -> list:
        """The dark level for a pass of `exposure`: the dark lines taken at it, or, for an exposure a run left open
        is asked for later, the straight line through the two nearest that were taken (the dark level grows in a
        straight line with the exposure: optiscan/picture/wide.py `between`, measured 2026-12-12)."""
        known = {1: result["dark"], **result["dark_by_exposure"]}
        if exposure in known:
            return known[exposure]
        at = sorted(known)
        if len(at) < 2:
            raise Aborted("no dark lines for exposure %g, and one exposure only to reckon them from" % exposure)
        below, above = [e for e in at if e <= exposure], [e for e in at if e >= exposure]
        lo, hi = (below[-1], above[0]) if below and above else (at[0], at[1]) if not below else (at[-2], at[-1])
        w = (exposure - lo) / (hi - lo)
        return [max(0, round(a + (b - a) * w)) for a, b in zip(known[lo], known[hi])]

    def _finish(self) -> None:
        pass

    def _move(self, first_line: int) -> float:
        self.where = "move to line %d" % first_line
        self.text("003=30")
        self.expect(REG_STATUS, self.lit, self.lit | FEEDFSH)
        steps = feed_steps(first_line)
        moves.prepare(self)
        self.write((0x02, 0x18), *moves.ramp(), *moves.feed(steps))
        table = self._fast_table()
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
        home. Ran on the scanner 2026-12-13: Stop in a pass of the strip, twice (docs/protocol/strip.md; which way those
        passes went is not said there), and in the preview of an owner's 135i, forward, 2026-12-21. `home` is set
        when the holder is back; anything else raises Cancelled with what went wrong, after the motor stop if needed.
        A backward pass that stays (0x02 = 14, the passes of from_far_end) is ended the same way,
        the short pass backward with AGOHOME. A backward pass with AGOHOME: the motor
        stop."""
        if self.pass_reg02 not in (0x10, 0x14):
            super()._cancelled_away()
            return
        home_reg02 = 0x34 if self.pass_reg02 == 0x14 else 0x30
        self.home = False
        try:
            self.where = "pass that stays, cancelled"
            self.data_end = self.clock()
            self.send([Write(0x8D, 0, b"\x00")])
            self.io.control_in(0x8E, 0x0018, 1)
            self.read(REG_STATUS)
            self.text("003=20", "001=22")
            self._stopped()
            self.where = "after the cancel: line period back"
            self.text(*self.period(LPERIOD))
            self.sleep(PAUSE_SETTLE)
            self.where = "after the cancel: a short pass home"
            self.text("003=30")
            self.after_cut = True
            self.pass_lines, self.sink, self.pass_reg02 = HOME_LINES, lambda data: None, home_reg02
            self.away = True  # _stopped found the loader bit clear; a pass from the home sensor (the strip preview) never set it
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
    exposures = (1, 2, 3, 4, 6, 8, 12)  # 12 ran on the scanner in the frame test (optiscan/plustek/trials/frametest.py)


def sweeps(exposures, first_line: int, lines: int) -> list:
    """One pass per exposure over the same lines, forward and backward in turn,
    without the return to the home sensor but after the last."""
    n = len(exposures)
    return [{"first_line": first_line + (i % 2) * lines, "lines": lines, "exposure": e,
             **({"reverse": True} if i % 2 else {}), **({"here": True} if i else {}),
             **({"stay": True} if i < n - 1 else {})}
            for i, e in enumerate(exposures)]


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
