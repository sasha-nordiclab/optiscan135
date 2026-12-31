"""A scan of chosen frames (or a preview of them) by passes of their own, as the Station runs it (Station._scan_frames).

FramesJob is what the scan is: its frames, passes, resolutions and the pass its frames are laid over. FramesView shows
its passes in the live picture while they run and says what is being done. put_together makes one pass.raw of the
passes afterwards: files only, no scanner and no station.
"""

from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from app.scanning.joins import (
    INFRARED_PART,
    across_window,
    cut_ways,
    cut_windows,
    infrared_parts,
    infrared_place,
    infrared_ways,
    join_frames,
    join_infrared,
    join_passes,
    join_preview,
    made_at,
    model_of,
    own_fills,
    preview_place,
    scale_for,
    slip_note,
    station_model,
    staying,
    table_level,
    with_cut,
)
from app.scanning.livepicture import (
    ALIGN_REACH,
    ALIGN_ROWS,
    FINE,
    FINE_PIXELS,
    FINE_WIDTH,
    STRIP_PIXELS,
    STRIP_WIDTH,
    film_columns,
    fine_step,
    strip_step,
    thin,
)
from app.system import jsonfile
from optiscan.core import stored
from optiscan.film import frames, meter
from optiscan.picture import fill, wide
from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import framescan

PLAN_SCALE = frames.DPI // meter.PRESCAN_DPI  # lines of a whole pass at 3600 per line of the preview
NOT_FORWARD = ("The frames are scanned there and back this time: passes forward only do not fit from where the holder stands. "
               "They do again after a new Preview.")


@dataclass
class FramesJob:
    """What a scan of frames is. The frames are dicts of the plan (Station.plan), the passes of optiscan/plustek/sequences/framescan.py."""
    out: Path
    chosen: list     # the frames scanned, "first_line": where each lies in a whole pass at `dpi`
    every: list      # all the frames of the plan
    mirror: bool
    preview: bool    # 300 dpi
    ultra: bool      # both rows of the sensor kept: 7200 dpi, lines of 10368 pixels
    half: bool       # the normal scan made into 1800 dpi after the join
    strip: bool      # goes on in an open strip, from where the holder stands; else from the home sensor
    plan_name: str   # the preview whose plan the frames come from: a frame from the far end is placed against it
    name: str = ""   # the preview the scans of this film go back to
    passes: list = field(default_factory=list)
    base: Path | None = None  # the scan the frames are laid over: the frames left out stay as they are there
    kept: stored.Lines | None = None  # its lines
    kept_rows: dict = field(default_factory=dict)  # its rows for the live picture, {lines between rows: [rows]}
    ahead: object = None  # app/scanning/ahead.py: makes the frames while the next ones are scanned
    notes: list = field(default_factory=list)  # what the person should know of this scan, a sentence each

    def __post_init__(self) -> None:
        # ultra: both rows kept, 7200 along
        self.dpi = framescan.PREVIEW_DPI if self.preview else 7200 if self.ultra else frames.DPI
        # a preview from the far end has the calibration of the preview before: both rows
        self.speed = 2 if self.preview and not self.strip else 1
        self.width = frames.WIDTH * (2 if self.ultra else 1)  # pixels in a line of the scan made here
        self.across = self.width // frames.WIDTH
        self.whole = session.pass_lines(self.dpi)
        self.out_dpi = self.dpi // 2 if self.half else self.dpi  # of the pass made here: half resolution is 1800
        self.out_whole = session.pass_lines(self.out_dpi)
        self.k, self.kf = strip_step(self.dpi), fine_step(self.dpi)  # lines between rows of the live picture, coarse and fine
        self.opens = not self.strip and not self.preview and not self.ultra  # a run from the home sensor left open where it stops

    def _forward(self, start, infrared, before: list) -> list:
        """The passes with every pass of a frame forward, or [] when they do not fit from where the holder stands."""
        try:
            plan = framescan.from_where(self.chosen, start, stay=True, infrared=infrared, before=before, forward=True)
        except ValueError:
            return []
        fits = framescan.within_the_pass(plan) and (start is None or framescan.forward_fits(plan, self.chosen, before))
        return plan if fits else []

    def along(self, window: list) -> list:
        """A window [line0, line1, pixel0, pixel1] of the plan's lines (3600 dpi) in the lines of the pass made here."""
        if self.half:
            return [window[0] // 2, -(-window[1] // 2), *window[2:]]
        return [window[0] * 2, window[1] * 2, *window[2:]] if self.ultra else list(window)

    def laid_window(self, f: dict) -> list:
        """Where a frame is cut in the pass made here: its window of the plan, or the one the person cut."""
        return self.along(across_window(f.get("cut", f["window"]), self.across))

    def plan(self, position, infrared, before: list, forward: bool = False) -> None:
        """The passes, and where each frame lies in the scan's own lines. `position`: where the holder of an open strip
        stands; `before`: the passes made in it so far; `infrared`: the lines per inch of an infrared pass of its own.
        ValueError when the frames cannot be scanned from there.

        At 3600 the frames run by run, the later passes of a frame (OptiScan) back and forth over its run, the holder
        not coming home in between, from the home sensor or from where it waits (framescan.from_where); a backward
        pass is made at 3600 only. At 7200 every pass forward, the holder back by a crossing at 300 dpi; the pixels in
        lines of 10368 (framescan.ultra_weave). A preview: the exposures of the frames back and forth at 300 dpi, no
        way home in between (framescan.preview_weave).

        `forward`: the person chose "Forward only" (Settings, General): at 3600 and 1800 every pass of a frame forward.
        Where such a plan does not fit (framescan.within_the_pass, forward_fits), there and back as ever, and the person is told."""
        start = position if self.strip else None
        if self.preview:
            self.passes = framescan.preview_weave(self.chosen, start, stay=self.strip)
        elif self.ultra:
            self.passes = framescan.ultra_weave([{**f, **({"pixels": [2 * v for v in f["pixels"]]} if "pixels" in f else {})} for f in self.chosen],
                                                start, stay=self.strip)
        else:
            before = before if self.strip else []
            self.passes = self._forward(start, infrared, before) if forward else []
            if not self.passes:
                self.passes = framescan.from_where(self.chosen, start, stay=True, infrared=infrared, before=before)
                if forward:
                    self.notes.append(NOT_FORWARD)
        # "frame": from 1 among the chosen; "at_line": the first line of the pass in a whole pass at `dpi`
        first = {p["frame"]: p for p in self.passes if p["pass_of_frame"] == 0}
        if self.preview:  # where each frame lies in the scan's own lines
            per_line = frames.DPI // self.dpi
            late = round(framescan.PREVIEW_EARLY / per_line) if self.strip else 0  # where the picture of a pass from the far end lies
            self.chosen = [{**f, "first_line": first[n]["at_line"] + late,
                            "window": [f["window"][0] // per_line, -(-f["window"][1] // per_line), *f["window"][2:]]}
                           for n, f in enumerate(self.chosen, 1)]
        else:  # each frame's part of the chain begins half way from the frame before
            self.chosen = [{**f, "first_line": first[n]["at_line"]} for n, f in enumerate(self.chosen, 1)]

    def lay_over(self, base: Path | None) -> None:
        """The frames scanned now are laid over the pass of `base`, where it has one of this size."""
        self.base, self.kept, self.kept_rows = None, None, {}
        if base is None:
            return
        try:
            if (base / "pass.raw").stat().st_size == self.out_whole * self.width * 6:
                kept = stored.Lines(base / "pass.raw", self.width)
                # read now, before the scanner moves: while a pass comes nothing waits for this file (`between`)
                # the rows count lines of the pass made here; the scan before is in its own (half resolution: 1800 dpi)
                self.kept_rows = {step: [thin(kept[at * self.out_whole // self.whole], pixels) for at in range(0, self.whole, step)]
                                  for step, pixels in ((self.k, STRIP_PIXELS), (self.kf, FINE_PIXELS))}
                self.base, self.kept = base, kept
        except OSError:
            pass

    def between(self, rows: list, upto: int, step: int, width: int) -> list:
        """The rows of the strip from the end of `rows` up to row `upto`: of the pass before, else empty."""
        if self.kept is None:
            return list(np.zeros((max(0, upto - len(rows)), width, 3), dtype="<u2"))
        return self.kept_rows[step][len(rows) : upto]

    def fill_up(self, rows: list, fine: list, line: int | None = None) -> None:
        """The live picture's coarse and fine rows filled up to `line` of the pass (its end when not said)."""
        line = self.whole if line is None else line
        rows.extend(self.between(rows, -(-line // self.k), self.k, STRIP_WIDTH))
        fine.extend(self.between(fine, -(-line // self.kf), self.kf, FINE_WIDTH))


class FramesView:
    """The passes of a job in the live picture of `station` while they run, and what the station says it is doing."""

    def __init__(self, station, job: FramesJob) -> None:
        self.station, self.job, self.model = station, job, station_model(station)
        self.passes, self.chosen = job.passes, job.chosen
        self.count = {f: sum(1 for p in self.passes if p["frame"] == f and not p.get("crossing")) for f in range(1, len(self.chosen) + 1)}
        self.at, self.shown = -1, -1
        self.got = [0] * len(self.passes)
        self.ends = list(itertools.accumulate(p["lines"] for p in self.passes))  # sensor lines in when each pass is whole
        self.line_bytes = session.LINE_BYTES * (3 - job.speed)  # speed 1: the driver counts the lines of both rows (10368 pixels)
        self.fed = [0] * len(self.passes)  # bytes of each pass's sensor file already drawn in the strip
        self.starts = [0, *(e * self.line_bytes for e in self.ends)]

    def open(self) -> None:
        """The live picture emptied, or filled with the strip as it was scanned before, for the passes to come."""
        s, job = self.station, self.job
        lead = next(p for p in self.passes if not p.get("crossing"))  # the first pass of a frame (a crossing is not one)
        # the still lines of the run: in `out` once it is over; before that those of the preview the
        # strip was opened by (a run from the home sensor has none on the disk while it runs)
        still = [job.out, *([s.scans / job.plan_name] if job.strip and job.plan_name else [])]
        scale = scale_for(self.model, *still)
        with s._lock:
            s._line_bytes = self.line_bytes
            s._rows, s._fine, s._pending, s._lines, s._back = [], [], bytearray(), 0, None
            s._only = s._made = None
            s._revision, s._changes = 0, {"coarse": [], "fine": []}
            s._pass = {"got": 0, "total": sum(p["lines"] for p in self.passes), "of_rows": -(-job.whole // job.k), "frames_total": len(self.chosen),
                       "dpi": job.dpi, "exposure": self.made(lead), "start": time.monotonic(), "frame": self.chosen[lead["frame"] - 1]["number"],
                       "line_pixels": job.width, "raw": True}  # at speed 1 the lines come from the sensor files while it runs (raw_window)
            s._raw = {"kind": "frames", "out": job.out, "passes": self.passes, "whole": job.whole, "width": job.width, "dpi": job.dpi,
                      "mirror": job.mirror, "kept": job.kept, "got": [0] * len(self.passes), "joined": False, "wide": job.speed == 1,
                      "sensor_bytes": self.line_bytes, "model": self.model, "levels_in": still, "levels": {}}
            s._hist, s._hist_basis, s._hist_exposure = fill.Histogram(scale), "film", self.made(lead)
            s._columns = film_columns(self.model)
            if job.strip:  # the frames come last first: the rows of the whole strip are there from the start and every pass is drawn over them
                job.fill_up(s._rows, s._fine)

    def made(self, p: dict):
        """The exposure pass `p` is made with (joins.made_at)."""
        return made_at(self.model, p.get("dpi", self.job.dpi), p["exposure"])

    def close(self) -> None:
        s = self.station
        s._flush_held()
        with s._lock:
            s._back, s._only, s._made, s._align, s._base, s._shift_lines = None, None, None, None, [], 0

    def begin(self, number: int) -> None:
        """A new pass: the rows of the strip up to a new frame stay empty."""
        if number == self.at:
            return
        s, job, p = self.station, self.job, self.passes[number]
        self.at = number
        s._flush_held()  # a pass too short to be placed: what was held of it is shown where the plan put it
        with s._lock:
            s._pending = bytearray()
            s._made = p["exposure"] if job.speed == 1 else None  # lines of both rows: their levels are put on here
            s._lines = p["at_line"]  # passes of one frame start at the same line: row i of each is row i of the strip
            # a crossing at 300 dpi in a scan at 3600: its lines (not shown) as lines of the scan, for where it is
            span = p["lines"] * (job.dpi // p["dpi"]) if p.get("dpi", job.dpi) < job.dpi else p["lines"]
            s._back = (p["at_line"], span) if p.get("reverse") else None  # a backward pass: its lines come from the far end
            # A later pass of a frame is made for the colours that can take its exposure (the plan's "limits":
            # red runs full first): only those are shown, brought to the light of the frame's first pass, the
            # others dark. They are full in it and made red stripes of the picture (the author, 2026-12-12).
            f, s._only = self.chosen[p["frame"] - 1], None
            if p["pass_of_frame"] > 0 and len(f.get("limits") or ()) == 3:
                s._only = ([p["exposure"] <= 1.001 * limit for limit in f["limits"]], f["sweep"][0] / p["exposure"])
            s._shift_lines, s._align = 0, None
            if p["pass_of_frame"] == 1:
                s._base = list(s._fine)  # rows are replaced, never changed in place: the list is enough
            if p["pass_of_frame"] > 0 and not p.get("crossing"):
                fk = max(1, job.k // FINE)  # lines between rows of the fine picture (_reduce)
                s._align = {"held": [], "rows": 0, "kf": fk, "need": max(8, min(ALIGN_ROWS, span // fk // 3)),
                            "reach": -(-ALIGN_REACH * job.dpi // frames.DPI // fk),
                            "colour": next((c for c in (1, 2, 0) if s._only is None or s._only[0][c]), 1)}
            if p["pass_of_frame"] == 0:
                job.fill_up(s._rows, s._fine, p["at_line"])
                s._hist_exposure = self.made(p)
            if s._pass:
                s._pass["frame"], s._pass["exposure"] = f["number"], self.made(p)

    def on_data(self, number: int, data: bytes) -> None:
        """The data of a pass at sensor speed 2, as the driver gives it."""
        s, p = self.station, self.passes[number]
        self.got[number] += len(data)  # first: the count holds even when the picture below fails (_live)
        self.begin(number)
        # The fill shows the first pass of a frame. A later pass (a longer exposure) is shown by itself as it comes,
        # over the rows of the pass before and not rescaled by the exposures (that made the live picture red,
        # 2026-12-10, OptiScan of frames 2 and 3); the join shows the passes together.
        if p.get("crossing"):
            pass  # the holder only passes here: nothing of it is shown
        elif p["pass_of_frame"] == 0 and not self.job.strip:
            s._on_data(data, self.job.k)
        else:
            s._over(data, self.job.k)
        # derived: data of pass N is pass N; all its lines in is the chip's way back, then the move to the next pass
        # (the driver says nothing of either; they are told apart only if it emits "move" and "return")
        with s._lock:
            if s._raw is not None:  # the file has it (the driver flushes each write): raw_lines may read it now
                s._raw["got"][number] = self.got[number] // session.LINE_BYTES
        self.announce(number, self.got[number] // session.LINE_BYTES)

    def progress(self, got_bytes: int) -> None:
        """Sensor speed 1 has no on_data while it runs (the rows are joined afterwards): where the scan is comes from the
        count of sensor bytes the driver reports."""
        if self.job.ahead:
            self.job.ahead.whole(got_bytes, self.starts)
        s, lines_in = self.station, got_bytes // self.line_bytes
        number = next((i for i, end in enumerate(self.ends) if lines_in < end), len(self.passes) - 1)
        if number != self.shown:
            self.shown = number
            with s._lock:
                if s._pass:
                    s._pass["frame"], s._pass["exposure"] = self.chosen[self.passes[number]["frame"] - 1]["number"], self.made(self.passes[number])
                    s._hist_exposure = self.made(self.passes[number])
        self.announce(number, lines_in - (self.ends[number - 1] if number else 0))
        self.show_sensor_lines(got_bytes)

    def show_sensor_lines(self, got_bytes: int) -> None:
        """The driver gives no picture at sensor speed 1, but it flushes the sensor lines of each pass to
        frame-N-sensor.raw as they come: every pass is drawn from there, a later pass of a frame over the one before,
        rough (with the levels of the still lines, the two rows not yet brought to one line), and the strip is made again from the finished
        scan (_strip_from). The crops of the Scan window at full resolution come from the same files (raw_window)."""
        s = self.station
        for i, p in enumerate(self.passes):
            if got_bytes <= self.starts[i]:
                break
            have = min(got_bytes - self.starts[i], p["lines"] * self.line_bytes)
            if have <= self.fed[i]:
                continue
            try:
                with open(self.job.out / f"frame-{i + 1}-sensor.raw", "rb") as f:
                    f.seek(self.fed[i])
                    data = f.read(have - self.fed[i])
            except OSError:
                continue
            self.begin(i)
            self.fed[i] += len(data)
            with s._lock:
                if s._raw is not None:  # whole lines of the sensor file that raw_window may read now
                    s._raw["got"][i] = self.fed[i] // self.line_bytes
            if p.get("crossing"):
                continue  # the holder only passes here
            if p["pass_of_frame"] == 0 and not self.job.strip:
                s._on_data(data, self.job.k, False)
            else:  # a later pass of a frame is shown by itself, over the rows of the pass before
                s._over(data, self.job.k)

    def announce(self, number: int, lines_in: int) -> None:
        """What is being done, from the lines of pass `number` that are in."""
        p, say = self.passes[number], self.station._stage
        n, f, count = p["pass_of_frame"] + 1, p["frame"], self.count[p["frame"]]
        label = f"Frame {f} of {len(self.chosen)}" + (f": pass {n} of {count}" if count > 1 else "")
        if p.get("infrared"):
            say("pass", f"Frame {f} of {len(self.chosen)}: infrared at {p['dpi']} dpi")
            return
        if p.get("crossing"):
            say("moving", "On to the next frame")
            return
        where = {"frame": self.chosen[f - 1]["number"], "frame_index": f, "frames_total": len(self.chosen),
                 "pass_of_frame": n, "passes_of_frame": count, "exposure": p["exposure"]}
        if lines_in < p["lines"]:
            say("pass", f"{label} at exposure {p['exposure']:g}", **where)
        elif p.get("stay") and number + 1 == len(self.passes):  # the holder waits here for the next scan
            say("pass", f"{label} done: the holder waits there for the next scan", **where)
        elif p.get("stay"):  # the next pass starts from here: of the next frame, or of this one the other way
            say("pass", f"{label} done: on to the next {'pass' if self.passes[number + 1]['frame'] == f else 'frame'}", **where)
        elif number + 1 < len(self.passes):
            say("returning", f"{label} done: holder returning, then on to the next pass", **where)
        else:
            say("returning", f"{label} done: holder returning to the home sensor", **where)


def preview_lines(scans: Path, name: str):
    """The lines of preview `name`, to place the frames by; None when there is none to go by: the frames then stay where
    the arithmetic puts them."""
    try:
        return np.fromfile(scans / name / "pass.raw", dtype="<u2").reshape(session.pass_lines(framescan.PREVIEW_DPI), frames.WIDTH, 3)
    except (OSError, ValueError):
        return None


def as_made(chosen: list, passes: list) -> list:
    """The frames with the exposures their passes were made with, where the driver changed one ("asked" in the pass: a
    135i makes none above its longest, and no preview faster than its holder goes)."""
    out = []
    for n, f in enumerate(chosen, 1):
        mine = sorted((p for p in passes if p["frame"] == n and not p.get("crossing") and p.get("pass_of_frame", 0) >= 0), key=lambda p: p["pass_of_frame"])
        changed = any("asked" in p for p in mine)
        out.append({**f, "exposure": mine[0]["exposure"], "sweep": [p["exposure"] for p in mine]} if changed else f)
    return out


def halve_infrared(out: Path, count: int, width: int, late: dict) -> None:
    """The infrared parts of `out` (INFRARED_PART) made into 1800 dpi as wide.halve makes the colour parts: line y is the
    mean of what lies on lines 2y and 2y + 1 of the picture. They lie on their colour parts afterwards: `late` is taken up."""
    for n in range(1, count + 1):
        path = out / (INFRARED_PART % n)
        if not path.exists():
            continue
        one = np.fromfile(path, dtype="<u2").reshape(-1, width)
        at = np.clip(np.arange(len(one) + len(one) % 2) + late.get(n, 0), 0, len(one) - 1)
        pairs = one[at].reshape(-1, 2, width)
        np.rint(pairs.mean(axis=1, dtype=np.float32)).astype("<u2").tofile(path)
        late[n] = 0


def put_together(job: FramesJob, scans: Path) -> dict:
    """The passes of a job read whole, in job.out, made into one pass.raw: the passes of a frame joined (optiscan/picture/merge.py), every
    frame at its place, over the pass of job.base where there is one. Returns what scan.json is to say:
    {"about": of the scan, "frames": one a frame, "was": numbers of the frames of the scan before, "again": of those scanned now}."""
    out, width, chosen, name, model = job.out, job.width, as_made(job.chosen, job.passes), job.name, model_of(job.out)
    # each frame of a strip where its picture lies in the preview that found it, at 7200 as well: every pass there
    # starts where the pass before stopped, a forward one at 7200 after a crossing that may have run backward
    # (a run from home left open has crossings too)
    seen, placed = preview_lines(scans, job.plan_name) if (job.strip or job.opens) and not job.preview else None, False
    ahead = job.ahead.take() if job.ahead else {}  # the frames made while the scan went on, {place: what is said of each}
    fills = own_fills(out, job.passes, chosen, width, job.preview, job.ultra, job.across, seen, set(ahead), model)  # before the join removes the passes
    fills.update({n: said["fill"] for n, said in ahead.items() if said["fill"]})
    infrared_parts(out, job.passes, width)  # before the join too: to the join they are crossings
    joined = join_passes(out, job.passes, len(chosen), job.dpi, width, {n: said["said"] for n, said in ahead.items()})
    slip: dict = {}
    infrared_late = infrared_place(out, len(chosen), width, job.dpi, infrared_ways(job.passes), slip)
    if slip:
        job.notes.append(slip_note(slip["found"], slip["lost"], [f["number"] for f in chosen]))
    if seen is not None:
        try:
            at = []
            for n, f in enumerate(chosen, 1):
                part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
                # in the lines of the frame's cut, which is its window here
                # (a frame at the far end may reach past the last line of the pass: join_frames leaves those lines out;
                # held back to fit, its picture lay 126 lines off its window, the author's scan of 2026-12-13)
                at.append(min(max(0, preview_place(part, seen, f, job.ultra)), job.whole - 1))
                del part
            chosen, placed = [{**f, "first_line": a} for f, a in zip(chosen, at)], True
        except (OSError, ValueError):
            part = None  # let go: it is rewritten or removed below. The frames stay where the arithmetic puts them
    if job.half:  # each frame at 1800 dpi: its pairs of lines averaged, its place and window in those lines
        for n in range(1, len(chosen) + 1):
            wide.halve(out / f"part-{n}.raw", width)
        halve_infrared(out, len(chosen), width, infrared_late)
        chosen = [{**f, "first_line": f["first_line"] // 2, "window": job.along(f["window"]),
                   **({"cut": job.along(f["cut"])} if f.get("cut") else {})} for f in chosen]
    lines = [(out / f"part-{n}.raw").stat().st_size // (width * 6) for n in range(1, len(chosen) + 1)]
    said = [{"number": f["number"], "exposure": f["exposure"], "passes": f["sweep"], **j,
             **({"fill": fills[n]} if n in fills else {})} for n, (f, j) in enumerate(zip(chosen, joined), 1)]
    about = {"dpi": job.out_dpi, "exposure": max(f["exposure"] for f in chosen), "mirror": job.mirror,
             **({"sensor_speed": 1, "averaged": not job.ultra} if job.speed == 1 else {}), **({"halved": True} if job.half else {}),
             # which scanner made it, and at what level (a 135's scan names neither: it is what a scan is without them)
             **({} if model is models.OF135 else {"model": model.key, "table_level": table_level(out)})}
    numbers = {f["number"] for f in chosen}
    if job.kept is None:
        along = job.along if job.ultra else list  # half resolution has its frames in its own lines already
        laid = chosen if job.preview else [{**f, "window": along(across_window(f.get("cut", f["window"]), job.across))} for f in chosen]
        join_frames(out, laid, job.out_dpi, width)
        join_infrared(out, None, [f["first_line"] for f in laid], infrared_late, job.out_dpi, width, lines)
        said = [{**f, "window": list(g["window"])} for f, g in zip(said, laid)]  # where each frame lies: app/scans/openscan.py's film_numbers
        if not job.preview and name:
            about["of"] = name
        return {"about": about, "frames": said, "was": [], "again": numbers}
    # the frames left out stay as the pass before has them
    before = jsonfile.read(job.base / "scan.json")
    was = {f.get("number"): f for f in before.get("frames", []) if isinstance(f, dict)}
    if not job.preview:  # a frame that stays lies where the person cut it in the Cut tab, not where the plan had it
        cut, ways = cut_windows(job.base, before), cut_ways(job.base, before)
        was = {n: with_cut(f, cut[n], ways.get(n)) if n in cut else f for n, f in was.items()}
    # a preview has every frame of the holder; a scan the frames scanned now or before
    there = job.every if job.preview else [f for f in job.every if f["number"] in numbers or f["number"] in was]
    windows = ([[f["window"][0] // PLAN_SCALE, -(-f["window"][1] // PLAN_SCALE), *f["window"][2:]] for f in there] if job.preview
               else [list(was[f["number"]]["window"]) if f["number"] not in numbers and was.get(f["number"], {}).get("window")  # where the pass before laid it
                     else job.laid_window(f) for f in there])
    # a frame that stays, stays to its edge
    # and beyond it, to the edge of the window it was scanned with: "Without crop" goes back there (joins.with_cut)
    stay = [] if job.preview else staying([was[f["number"]].get("whole") or w for f, w in zip(there, windows) if f["number"] not in numbers],
                                          [w for f, w in zip(there, windows) if f["number"] in numbers])
    late = join_preview(out, chosen, job.base, windows, job.out_dpi, width, placed=placed, stay=stay)
    join_infrared(out, job.base, [f["first_line"] - s for f, s in zip(chosen, late)], infrared_late, job.out_dpi, width, lines, stay)
    new = {f["number"]: {**f, "late_lines": s} for f, s in zip(said, late)}
    said = [{**(new.get(f["number"]) or {**was.get(f["number"], {"number": f["number"], "exposure": before.get("exposure", 1)}), "kept": True}),
             "window": list(w)} for f, w in zip(there, windows)]
    about["of"] = name
    return {"about": about, "frames": said, "was": [f.get("number") for f in before.get("frames", []) if isinstance(f, dict)], "again": numbers}
