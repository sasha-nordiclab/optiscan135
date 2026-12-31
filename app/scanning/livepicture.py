"""The picture of a pass while the scanner makes it: the strip the page draws and its raw lines.

LivePicture is the part of the Station (app/scanning/scanner.py) that turns the data of a pass into rows as it comes, coarse and
fine, puts the rows of a frame's later passes in the place of the first's, and serves them and the full-size crops from
the files the driver writes. No USB, no HTTP. What it holds is guarded by the station's lock.
"""

from __future__ import annotations

import threading
from pathlib import Path

import numpy as np

from optiscan.core import stored
from optiscan.film import frames
from optiscan.picture import fill, wide
from optiscan.plustek import models
from optiscan.plustek.chip import session

STRIP_PIXELS = 43  # every 43rd pixel of the sensor, as app/scans/openscan.py's strip


def strip_step(dpi: int) -> int:
    """Lines of the pass between two rows of the strip."""
    return max(1, STRIP_PIXELS * dpi // frames.DPI)


STRIP_WIDTH = len(range(0, frames.WIDTH, STRIP_PIXELS))
# The picture of a pass under way that the Scan window shows large: this many times finer than the strip each way
# (as the picture of the pass on the cutting table, app/scans/openscan.py TABLE_FINER).
FINE = 4
FINE_PIXELS = max(1, STRIP_PIXELS // FINE)
FINE_WIDTH = len(range(0, frames.WIDTH, FINE_PIXELS))


def fine_step(dpi: int) -> int:
    """Lines of the pass between two rows of the fine picture."""
    return max(1, strip_step(dpi) // FINE)


def film_columns(model=models.OF135) -> np.ndarray:
    """Strip columns that lie within the film across the holder (models.Profile.across, an edge of fill.MARGIN pixels
    left out)."""
    first, last = model.profile.across
    return np.array([j for j in range(STRIP_WIDTH) if first + 120 <= j * STRIP_PIXELS <= last - 120])


FILM_COLUMNS = film_columns()


def rows_apart(model, dpi: int) -> int:
    """Lines of a pass at `dpi` between the two rows of the sensor in the lines the driver writes while it runs: a
    135i gives the rows as one, and driver135i.widened writes each of its pixels twice. Brought together over the
    135's distance the two halves of a pixel came from lines that far apart (a frame of an owner's, 2026-12-21, off by
    4877 counts on the average; by none at 0)."""
    return 0 if model.product_id == models.OF135I.product_id else wide.row_distance(dpi)


def film_rows(dpi: int, first_row: int, count: int, k: int, found=None) -> np.ndarray:
    """Which of `count` rows of the strip, from row number `first_row` (a row is every k-th line), lie inside a
    frame: of `found` (first line, line after the last, in lines of a pass at 3600 dpi: the frames the preview found,
    Station.plan) when given, else a window of the holder as it sits in the recordings (frames._windows; the real
    edges are found later), a meter.INSET share of each end left out. The colour shift is ignored: a rough number."""
    line = (first_row + np.arange(count)) * k
    inside = np.zeros(count, dtype=bool)
    spans = [(a * dpi // frames.DPI, b * dpi // frames.DPI) for a, b in found] if found else frames._windows(dpi)
    for a, b in spans:
        inset = int((b - a) * 0.04)
        inside |= (line >= a + inset) & (line < b - inset)
    return inside


ALIGN_ROWS = 60  # fine rows of a later pass of a frame (600 lines at 3600 dpi) held to find where it lies against the first
ALIGN_REACH = 360  # lines at 3600 dpi either way within which it is looked for


def place_shift(align: dict, base: list) -> int:
    """Fine rows by which the rows held of a later pass of a frame lie off the first pass's (`base`): the best match
    of one colour the pass shows, across the middle of the film. 0 when nothing matches well or the best is at the
    end of the reach (no place then: the picture is shown where the plan put it)."""
    numbers = [n for fine_at, _, _, _ in align["held"] for n in fine_at]
    rows = [row for _, fine, _, _ in align["held"] for row in fine]
    if len(rows) < 4 or not base:
        return 0
    c, reach, cols = align["colour"], align["reach"], slice(FINE_WIDTH // 5, FINE_WIDTH * 4 // 5)
    x = np.stack(rows)[:, cols, c].astype(np.float64)
    x -= x.mean()
    xx = (x * x).sum()
    best, shift = 0.6, 0
    for s in range(-reach, reach + 1):
        if min(numbers) + s < 0 or max(numbers) + s >= len(base):
            continue
        y = np.stack([base[n + s] for n in numbers])[:, cols, c].astype(np.float64)
        y -= y.mean()
        r = float((x * y).sum() / np.sqrt(xx * (y * y).sum() + 1e-12))
        if r > best:
            best, shift = r, s
    return 0 if abs(shift) == reach else shift


def thin(row: np.ndarray, pixels: int) -> np.ndarray:
    """Every `pixels`-th pixel of a line (a row of the strip): of a line of 10368 pixels the mean of each pair
    (2i, 2i+1) of 2 * `pixels` apart, so that the row is as wide as one of a line of 5184."""
    if row.shape[0] > frames.WIDTH:
        return ((row[:: 2 * pixels].astype(np.uint32) + row[1 :: 2 * pixels]) // 2).astype("<u2")
    return row[::pixels].copy()


class LivePicture:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._pass = None
        self._rows: list = []
        self._fine: list = []  # the same pass FINE times finer, for the large picture of the Scan window
        self._pending = bytearray()
        self._lines = 0
        self._only = None  # (colours shown, factor) of a later pass of a frame while it runs: see _scan_frames
        self._made = None  # exposure of the running pass whose sensor lines (both rows) get their levels here: _levels_now
        self._align = None  # a later pass of a frame while its place against the first is found: see _over
        self._base = []  # the fine rows as the first pass of the frame left them (a later pass is placed on them)
        self._shift_lines = 0  # lines by which the running pass lies off its planned place in the live picture
        self._back = None  # (first line, lines) of the strip a backward pass covers while it runs: its lines count down
        self._line_bytes = session.LINE_BYTES
        self._raw = None  # where the raw lines of the pass under way (or made last) are on the disk (Station.raw_lines)
        self._hist = fill.Histogram()
        self._hist_basis, self._hist_exposure = "film", None
        self._columns = FILM_COLUMNS  # of the strip, where the film of the scanner lies: the fill is measured there
        self._revision = 0  # of the strip: +1 on every batch of rows rewritten after they were shown (_over, _strip_from)
        self._changes: dict = {"coarse": [], "fine": []}  # per rewrite batch: (revision, first row, end row)
    def raw_pass(self) -> dict | None:
        """{"dpi", "whole" (lines of a whole pass), "width" (pixels in a line), "mirror"} of the pass whose raw lines raw_lines
        and raw_window serve, or None (no pass yet, a calibration)."""
        with self._lock:
            raw = self._raw
            return None if raw is None else {k: raw[k] for k in ("dpi", "whole", "width", "mirror")}

    def raw_lines(self, first: int, count: int, step: int = 1) -> tuple:
        """(lines, have): lines `first`, `first` + step, ... below `first` + `count` of the pass the station is making or made last,
        as an array (n, width, 3) uint16 straight from the files the driver writes, and the number of lines of the pass that hold
        data so far. (None, 0) when there is no such pass. Never reads past what on_data has delivered, so a line half written is
        not served; the array is empty (n = 0) when the region has no lines yet.
        A plain scan: lines 0 .. delivered of out/pass.raw. A frames job: the lines at_line .. at_line + delivered of the first pass
        of each frame (out/frame-N.raw), zeros between the frames (or the lines of the preview before, for a preview frame by
        frame); once the passes are joined, out/pass.raw. A wide pass (sensor speed 1) and a calibration are not served
        (a frames job at sensor speed 1 has its lines from raw_window while it runs)."""
        with self._lock:
            raw = self._raw
            if raw is None:
                return None, 0
            raw, delivered, got = dict(raw), self._lines, list(raw.get("got", ()))
        if raw.get("wide") and not raw["joined"]:
            got = [0] * len(got)  # counted for raw_window: the frame files here are not made yet, or not yet the right way round
        first = max(0, first)
        width, size = raw["width"], raw["width"] * 6
        try:
            if raw["kind"] == "plain" or raw["joined"]:
                path = raw["path"] if raw["kind"] == "plain" else raw["out"] / "pass.raw"
                have = min(delivered, raw["whole"]) if raw["kind"] == "plain" else raw["whole"]
                have = min(have, path.stat().st_size // size)
                n = len(range(first, min(first + count, have), step))
                if n <= 0:
                    return np.zeros((0, width, 3), dtype="<u2"), have
                return stored.Lines(path, width, have)[first : first + (n - 1) * step + 1 : step], have
            firsts = [(number, p) for number, p in enumerate(raw["passes"]) if p["pass_of_frame"] == 0]
            ready = {}  # pass number -> (path, first line, end line) of what is in its file
            for number, p in firsts:
                path = raw["out"] / f"frame-{number + 1}.raw"
                try:
                    lines = min(got[number], path.stat().st_size // size)
                except OSError:
                    lines = 0
                if lines:
                    ready[number] = (path, p["at_line"], p["at_line"] + lines)
            have = max([end for _, _, end in ready.values()], default=0)
            index = np.arange(first, min(first + count, have), step)
            result = np.zeros((len(index), width, 3), dtype="<u2")
            kept = raw["kept"]
            if kept is not None and len(index):
                inside = index < len(kept)
                result[inside] = kept[index[inside]]
            for path, lo, end in ready.values():
                mine = (index >= lo) & (index < end)
                if mine.any():
                    result[mine] = stored.Lines(path, width, end - lo)[index[mine] - lo]
            return result, have
        except (OSError, ValueError):
            return None, 0  # the files are gone (the passes were joined while this looked) or not there yet

    def raw_window(self, first: int, count: int, step: int = 1) -> tuple:
        """(lines, first, more, have): raw_lines for the page's crops, of any pass that has lines to show. `first` is the
        line of the pass the first of `lines` is; `more`: the region asked for has lines the scanner has yet to read
        (the crop is worth asking for again). A frames job at sensor speed 1 while it runs (raw_lines has nothing of
        it): the first pass of each frame from frame-N-sensor.raw as the driver flushes it, the two rows brought
        together and averaged as optiscan/picture/wide.py does after the run, with the levels of the still lines when
        they are on the disk (`levels_in`; else the samples as the sensor gave them). Of the region, the longest run
        of lines without a line still to come is given: a backward pass fills a region from its far side."""
        with self._lock:
            raw = self._raw
            if raw is not None:
                raw, got = dict(raw), list(raw.get("got", ()))
        if raw is None or not raw.get("wide") or raw["joined"]:
            lines, have = self.raw_lines(first, count, step)
            return lines, max(0, first), False, have
        whole, width = raw["whole"], raw["width"]
        index = np.arange(max(0, first), min(first + count, whole), step)
        if not len(index):
            return None, max(0, first), False, whole
        here, coming, parts = np.zeros(len(index), bool), np.zeros(len(index), bool), []
        for number, p in enumerate(raw["passes"]):
            if p["pass_of_frame"] != 0 or p.get("crossing"):
                continue
            lo, end, n = p["at_line"], p["at_line"] + p["lines"], min(got[number], p["lines"])
            a, b = (end - n, end) if p.get("reverse") else (lo, lo + n)  # a backward pass: its first line is the last of its region
            mine = (index >= a) & (index < b)
            coming |= (index >= lo) & (index < end) & ~mine
            if mine.any():
                here |= mine
                parts.append((number, p, n, mine))
        edges = np.flatnonzero(np.diff(np.concatenate(([0], (~coming).astype(np.int8), [0]))))
        runs = [(a, b) for a, b in zip(edges[::2], edges[1::2]) if here[a:b].any()]
        if not runs:
            return None, max(0, first), bool(coming.any()), whole
        a, b = max(runs, key=lambda r: here[r[0] : r[1]].sum())
        result = np.zeros((b - a, width, 3), dtype="<u2")
        pixels = raw["sensor_bytes"] // 6
        try:
            for number, p, n, mine in parts:
                mine = mine[a:b]
                if not mine.any():
                    continue
                dark, gain = self._levels(raw, p["exposure"])
                sensor = stored.Lines(raw["out"] / f"frame-{number + 1}-sensor.raw", pixels, n)
                lines = index[a:b][mine]
                at = p["at_line"] + p["lines"] - 1 - lines if p.get("reverse") else lines - p["at_line"]
                distance = rows_apart(raw.get("model", models.OF135), p.get("dpi", raw["dpi"])) * (-1 if p.get("reverse") else 1)
                result[mine] = wide.picked(sensor, at, dark, gain, distance, pixels != width)
        except (OSError, ValueError):
            return None, max(0, first), True, whole  # the sensor files are gone: the passes are being joined
        return result, int(index[a]), bool(coming.any()), whole

    @staticmethod
    def _levels(raw: dict, exposure: float) -> tuple:
        """(dark, gain) of optiscan/picture/wide.py for a pass at `exposure` from the first folder of raw["levels_in"] that
        has the still lines, or (None, None) as long as none has; found once for an exposure of a job."""
        known = raw["levels"]  # the job's own dict: shared by the copies raw_window takes, and by the crops asked for at one time
        if exposure not in known:
            for folder in raw["levels_in"]:
                try:
                    known[exposure] = wide.levels(folder, exposure)[:2]
                    break
                except (OSError, KeyError, ValueError):
                    continue
        return known.get(exposure, (None, None))

    def _levels_now(self) -> tuple:
        """(dark, gain) for the sensor lines of the pass under way, as the crops over them have (raw_window), or (None, None):
        lines the scanner corrects itself, or no still lines on the disk. Without them the rough picture was lighter than the
        crops, which lay on it as dark rectangles (the author, 2026-12-31)."""
        with self._lock:
            raw, made = self._raw, self._made
        if raw is None or made is None or not raw.get("wide"):
            return None, None
        return self._levels(raw, made)

    def strip_rows(self, since: int = 0, fine: bool = False) -> tuple:
        """(first_row, rows) with rows of shape (n, STRIP_WIDTH, 3), uint16; `fine`: of the fine picture,
        (n, FINE_WIDTH, 3)."""
        return self.strip_view(since, fine)[:2]

    def strip_view(self, since: int = 0, fine: bool = False) -> tuple:
        """(first_row, rows, revision): strip_rows with the revision of the strip as it was when the rows were taken."""
        with self._lock:
            rows = self._fine if fine else self._rows
            since = min(max(0, since), len(rows))
            got, revision = rows[since:], self._revision
        return since, self._stack(got, fine), revision

    def strip_changes(self, after: int, fine: bool = False) -> tuple:
        """(revision, first_row, rows): the one span of rows, from the first to the last, that a later pass of a frame
        rewrote after revision `after` (rows of strip_rows' shape; none if nothing was rewritten since). The strip
        itself is append-only: the page asks for the rows it has not got with strip_rows and for these with this."""
        with self._lock:
            rows = self._fine if fine else self._rows
            spans = [(a, b) for revision, a, b in self._changes["fine" if fine else "coarse"] if revision > after]
            first, end = (min(a for a, _ in spans), max(b for _, b in spans)) if spans else (0, 0)
            got, revision = rows[first:end], self._revision
        return revision, first, self._stack(got, fine)

    @staticmethod
    def _stack(got: list, fine: bool) -> np.ndarray:
        if not got:
            return np.zeros((0, FINE_WIDTH if fine else STRIP_WIDTH, 3), dtype="<u2")
        return np.stack(got)

    # ---- the data of a pass as it comes ----
    def _found_spans(self) -> list | None:
        """The frames the preview found, [(first line, line after the last)] at 3600 dpi; None when there is none."""
        return None

    def _strip_from(self, path: Path, whole: int, width: int, k: int, kf: int, passes: list) -> None:
        """The live strip (coarse and fine rows, and the fill) from the pass.raw of a scan frames made at sensor speed 1,
        which gave no picture while it ran."""
        data = stored.mapped(path).reshape(whole, width, 3)
        rows = [thin(data[i], STRIP_PIXELS) for i in range(0, whole, k)]
        fine = [thin(data[i], FINE_PIXELS) for i in range(0, whole, kf)]
        with self._lock:
            if self._rows:  # a rough picture came while the pass ran (_scan_frames): the page takes these rows in its place
                self._revision += 1
                for kind, now, made in (("coarse", self._rows, rows), ("fine", self._fine, fine)):
                    differ = [i for i, row in enumerate(made) if i < len(now) and not np.array_equal(row, now[i])]
                    now[:] = made
                    if differ:  # the rows the page has are drawn again from the first to the last that changed
                        self._changes[kind].append((self._revision, differ[0], differ[-1] + 1))
                if not any(r == self._revision for kind in self._changes.values() for r, _, _ in kind):
                    self._revision -= 1  # nothing was rewritten
                self._hist = fill.Histogram(self._hist.scale)
            else:
                self._rows.extend(rows)
                self._fine.extend(fine)
            for p in passes:
                if p["pass_of_frame"]:
                    continue
                a, b = -(-p["at_line"] // k), -(-(p["at_line"] + p["lines"]) // k)
                keep = film_rows(self._pass["dpi"] if self._pass else 3600, a, len(rows[a:b]), k, self._found_spans())
                if keep.any():
                    self._hist.add(np.stack(rows[a:b])[keep][:, self._columns], p["exposure"], self._hist_basis)

    def _split(self, data: bytes) -> tuple | None:
        """Chunks of any size in; the whole lines they complete out as (block, first): an array (lines, pixels, 3) and the
        number of the pass's first line in it (None if no line is whole yet)."""
        self._pending += data
        size = self._line_bytes
        whole = len(self._pending) // size
        if not whole:
            return None
        block = np.frombuffer(bytes(self._pending[: whole * size]), dtype="<u2").reshape(whole, size // 6, 3)
        del self._pending[: whole * size]
        first = self._lines
        self._lines += whole
        return block, first

    def _reduce(self, block: np.ndarray, first: int, k: int) -> tuple:
        """The fine and the coarse rows of a block of lines from line `first`, each as (row numbers, rows): every k-th
        line of the pass (every fine step) becomes a row, every 43rd pixel (every FINE_PIXELS-th), the three colours from the
        same line (no colour shift: it is a rough picture). A wide line has pairs of pixels averaged, so that the row is as
        wide as the others, after the dark level and the gain of each where they are known (_levels_now)."""
        whole, wide = len(block), block.shape[1] * 6 != session.LINE_BYTES
        dark, gain = self._levels_now() if wide else (None, None)

        def pair(line: np.ndarray, pixels: int) -> np.ndarray:
            if dark is None:
                return ((line[:: 2 * pixels].astype(np.uint32) + line[1 :: 2 * pixels]) // 2).astype("<u2")
            a, b = ((line[at].astype(np.float32) - dark[at]) * gain[at] for at in (slice(0, None, 2 * pixels), slice(1, None, 2 * pixels)))
            return np.clip(np.rint((a + b) / 2), 0, 65535).astype("<u2")

        def pick(step: int, pixels: int) -> tuple:
            take = range(-first % step, whole, step)  # lines whose number in the pass is a multiple of step
            if wide:
                rows = [pair(block[i], pixels) for i in take]
            else:
                rows = [block[i, ::pixels].copy() for i in take]
            return [(first + i) // step for i in take], rows

        return pick(max(1, k // FINE), FINE_PIXELS), pick(k, STRIP_PIXELS)

    def _on_data(self, data: bytes, k: int, count: bool = True) -> None:
        """The data of a pass whose rows are appended to the strip; `count` false: not counted in the fill (data
        that is not corrected yet)."""
        got = self._split(data)
        if got is None:
            return
        (_, fine), (_, rows) = self._reduce(*got, k)
        if fine:
            with self._lock:
                self._fine.extend(fine)
        if rows:
            with self._lock:
                first_row = len(self._rows)
                self._rows.extend(rows)
                keep = film_rows(self._pass["dpi"] if self._pass else 3600, first_row, len(rows), k, self._found_spans())
                if count and keep.any():
                    self._hist.add(np.stack(rows)[keep][:, self._columns], self._hist_exposure, self._hist_basis)

    def _over(self, data: bytes, k: int) -> None:
        """The data of a later pass of a frame, whose rows are in the strip already: its rows take their place, as the
        sensor gave them (strip_changes tells the page), so that the page shows the pass that runs. Not counted in the fill."""
        got = self._split(data)
        if got is None:
            return
        if self._back is not None:  # a backward pass: its first line is the last of the strip it covers (to some 90
            block, first = got  # lines, which a picture this rough does not show)
            got = block[::-1], max(0, 2 * self._back[0] + self._back[1] - first - len(block))
        (fine_at, fine), (rows_at, rows) = self._reduce(*got, k)
        with self._lock:
            align = self._align
            if align is not None and "shift" not in align:
                # A later pass lies some tens of lines off the first (a pass the other way 75 to 93, a pass after a
                # turn round less: docs/protocol.md), and shown at its planned place its picture stood beside the
                # frame (the author, 2026-12-13). Its first rows are held until they show where it lies.
                align["held"].append((fine_at, fine, rows_at, rows))
                align["rows"] += len(fine)
                if align["rows"] < align["need"]:
                    return
                align["shift"] = place_shift(align, self._base)
                self._shift_lines = align["shift"] * align["kf"]
                held = align.pop("held")
            else:
                held = [(fine_at, fine, rows_at, rows)]
        shift = self._shift_lines
        for fine_at, fine, rows_at, rows in held:
            self._put([n + round(shift / max(1, k // FINE)) for n in fine_at], fine, [n + round(shift / k) for n in rows_at], rows)

    def _flush_held(self) -> None:
        """The rows held of a later pass that ended before its place was found: shown where the plan put them."""
        with self._lock:
            align, self._align = self._align, None
        if align and align.get("held"):
            for fine_at, fine, rows_at, rows in align["held"]:
                self._put(fine_at, fine, rows_at, rows)

    def _put(self, fine_at: list, fine: list, rows_at: list, rows: list) -> None:
        """Rows of a later pass of a frame in their places of the fine and the coarse picture (strip_changes tells the page)."""
        only = self._only
        light = only[1] if only and self._levels_now()[0] is None else 1.0  # the levels bring every exposure to one light already

        def shown(row: np.ndarray, was: np.ndarray) -> np.ndarray:
            """The row as the page gets it: of a pass made for some colours, those colours only and the others dark. Laid
            over the colours of the pass before they made fringes: a pass the other way lies some lines off it
            (the author's picture of 2026-12-12); the join brings the passes together when the scan is over."""
            if only is None:
                return row
            out = np.zeros_like(was, dtype="<u2")
            for c, mine in enumerate(only[0]):
                if mine:
                    out[:, c] = np.clip(np.rint(row[:, c] * light), 0, 65535)
            return out

        with self._lock:
            revision, rewrote = self._revision + 1, False
            for kind, now, numbers, made in (("coarse", self._rows, rows_at, rows), ("fine", self._fine, fine_at, fine)):
                put = [(n, shown(row, now[n])) for n, row in zip(numbers, made) if 0 <= n < len(now)]
                for n, row in put:
                    now[n] = row
                if put:
                    self._changes[kind].append((revision, put[0][0], put[-1][0] + 1))
                    rewrote = True
            if rewrote:
                self._revision = revision
