"""Dust and scratches of a frame: marked by hand in the Dust tab of the editor,
repaired, and the repair judged. The export of the editor puts
the same repair into the files it writes.

The frames are developed as the editor exports them now (the saved settings of
the scan with their detail work, mirrored and turned the same way) and kept in
<scan>/dust-marks/: frame-N.npy (16 bit), frame-N.jpg for the page, and
frame-N.json with the key of what the frame was developed from
(openscan.Scan.frame_key); with another key the frame is developed again.
Everything marked goes to <scan>/dust-marks/marks.json after every change:

    {"frames": {"1": {"size": [w, h], "mirror": true, "rotation": 0, "window": [x0, x1, y0, y1],
                      "marks": [{"kind": "dust", "r": 6, "points": [[x, y], ...]}],  # one found from infrared also "ir": true
                      "infrared": {"places": 722, "window": [x0, x1, y0, y1]},  # the infrared marks were put in for this cut (below)
                      "checked": [[x0, y0, x1, y1], ...],
                      "review": [{"box": [x0, y0, x1, y1], "verdict": "good"}],
                      "repaired": {"marks": 67, "pixels": 12402, "frame": "<key>"}}},
     "aside": [{"frame": 1, ...}]}

in pixels of the exported frame; a mark is a dot (one point) or a stroke, `r`
is half its width. A checked area is a box in which everything was marked.

The marks belong to the frame as it was when they were made: its size, the
side of the film, its turn and its window in the pass. Turned or seen from the
other side since, they are carried over exactly (`Marks.fit`). Cut anew, they
go with the film to the frame they lie in now, and those in no frame wait in
"aside" with "left": true until a frame reaches them (`Marks.follow`). A record
that says too little for that, or is found to be of another cut only later, no longer fits (`Misfit`): the page starts the
frame over and the old record goes to "aside" whole. A record whose window carries another number now (a frame
was taken out or put in on the Cut table) follows its window (`Marks.rehome`).

Repair needs onnxruntime and the LaMa model (Apache 2.0) at
local/models/lama_fp32.onnx, from huggingface.co/Carve/LaMa-ONNX. Under a
mark only what stands out from the film around it is replaced; the model
fills it from a piece of 512 pixels around, and grain as strong as next to it
is put on top (`repair_picture`). What it replaced is kept as a patch,
patch-N.npz: the rows, the columns and the 16-bit sRGB values of the replaced
pixels, under a key of the frame, the marks and REPAIR. The page's Repair and
the export take the same patch: made once, it is laid into every file of the
frame (for a ProPhoto file through develop.reburned). The page also writes
repaired-N.tif (16 bit, sRGB) and repaired-N.jpg.

A scan of an OpticFilm 135i or 8200i has an infrared picture beside its pass (infrared.raw: optiscan/picture/infrared.py).
The first time the page asks for the marks of a frame of such a scan, what the infrared shows as dust is put in
as marks (`Marks.infrared_once`): a speck as a Dust dot, a hair or a scratch as a Scratch stroke along it, each
with "ir": true. They are marks like the hand ones from then on: shown, rubbed out, repaired, kept. "Redo from
infrared" of the page (POST infrared/N, then GET infrared/N) finds them anew and the page puts them in the place
of the infrared marks that are left; the hand marks stay. Off in
the settings ("Infrared capture", scanner.infrared_choice), nothing is put in by itself. A scan without
infrared.raw (every scan of an OpticFilm 135) never comes near any of this.

The rule for when they are put in: once for every cut of the frame. "infrared" in the frame's record names the
window they were found for. While the frame keeps that window nothing is looked for again, so a mark the person
rubbed out stays out and what they added is never written over. When the frame is cut anew (another window) its marks
go with it, and "searched" names the windows that were looked through: at the next opening only what lies outside
them is added, once. Hand marks made on the cut of
now while infrared was switched off stay when it is switched on and the infrared marks come in beside them.

Black and white film (scan.film "bw"): nothing is put in by itself. Silver holds infrared back as dust does, so
the picture itself would be marked. Chromogenic black and white film (developed in C-41, dyes only) is clear in
infrared like colour film, but the editor cannot tell the two apart yet: for such a film "Redo from infrared"
puts the marks in on request.

The locks, one set for a folder whatever scan the editor has made of it (Marks.__init__). Held in this order when
more than one is: mending, making(n), lock.
  mending       one repair at a time (the model takes all the processor): `patch`, for the page and for the export.
  making(n)     one for every frame: the files frame-N.* and the infrared marks of frame n. Held while frame n is
                developed, so two askers of one frame develop it once; the frames do not wait for each other, and
                neither do the marks of another frame. Only DEVELOPING frames are developed at a time (`room`:
                a develop takes about half a gigabyte): the others wait for a place with making(n) held.
  lock          the record (`data`, marks.json) and `job`; never held while anything slow is done.
What takes no lock: a frame that is already developed is read from its files (`frame`: frame-N.jpg is removed
before the key of a new develop is written, so a picture read under the key of now is the picture of that key),
and so is the question whether infrared marks are still to be put in (`infrared_once`).
The page asks for one frame at a time and gives up the one before: the frame asked for last is the one wanted
(`want`). A develop that still waits for a place when another frame is wanted is not begun (Overtaken, the page
gets 409); one that has begun is finished and kept, in its own place, beside the develop of the frame wanted now.

The repair of the page says how far it is piece by piece (`job`: "step", "pieces", "of", "boxes"; GET piece/N.K.png
is what piece K put into the frame, 8 bit, for the page to show until the whole repair is there). What the model
gave for a piece is kept in fills-N.npz under a hash of the piece and of what was hidden in it (`remembered`):
the model gives the same for the same piece, so a repair after one more mark asks the model for the pieces that
changed and takes the others from there, value for value.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import sys
import threading
import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

import scanner
from optiscan import atomic, frames, tiff
from optiscan.picture import develop, infrared, negative

KINDS = {"dust": 255, "scratch": 128}
# The models: local/models in the repository; in the Mac application packaging/macos/build.sh puts them in its
# "models" (sys._MEIPASS: the application's own files).
MODELS = Path(getattr(sys, "_MEIPASS", "")) / "models" if getattr(sys, "frozen", False) else Path(__file__).resolve().parent.parent / "local" / "models"
MODEL = MODELS / "lama_fp32.onnx"
SIDE = 512        # the piece the model sees
INNER = 64        # a place this near the side of a piece waits for a piece of its own
STANDS_OUT = 0.04  # of the scale: the least a pixel under a mark differs from the film around to be replaced
LONG = 32         # pixels: a mark longer than twice this is judged piece by piece, against what stands out this near
FAINT = 0.01      # ... and there down to this, where the film is even enough for a scratch so faint to be seen
SHARE = 0.3       # ... and of the most any pixel under that mark differs
REPAIR = 1        # the version of the repair: another number, and the kept patches are made again
GEOMETRY = ("size", "mirror", "rotation", "window")  # of a frame, in its record: what the places of its marks hang on
DEVELOPING = 2    # frames developed at a time: the one wanted now beside one that was begun for a frame left since
FILLS = 1         # the version of fills-N.npz


class NotRepaired(Exception):
    """The repair of a frame cannot be made: the export writes the frame without it and says why."""


class Misfit(NotRepaired):
    """The marks were made on another cut of the frame."""


class Stopped(Exception):
    """The person pressed Stop: the repair ends between two pieces, and nothing of it is written but the fills it had."""


class Overtaken(Exception):
    """The frame was not developed: the page asked for another one while this one waited its turn."""


def blur(a: np.ndarray, k: int) -> np.ndarray:
    """The mean over a square of 2k+1 pixels."""
    c = np.cumsum(np.cumsum(np.pad(a, ((k + 1, k), (k + 1, k)), mode="edge"), 0, dtype=np.float64), 1)
    n = 2 * k + 1
    return ((c[n:, n:] - c[:-n, n:] - c[n:, :-n] + c[:-n, :-n]) / (n * n)).astype(np.float32)


def grow(m: np.ndarray, k: int) -> np.ndarray:
    return blur(m.astype(np.float32), k) > 0.5 / (2 * k + 1) ** 2


def soft(a: np.ndarray) -> np.ndarray:
    return np.stack([blur(a[..., c], 1) for c in range(a.shape[2])], -1)


def brushed(m: dict, x0: int, y0: int, w: int, h: int) -> np.ndarray:
    """The pixels under one mark, in a window of the frame."""
    picture = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(picture)
    r, points = m["r"], [(x - x0, y - y0) for x, y in m["points"]]
    if len(points) > 1:
        draw.line(points, fill=255, width=max(1, round(2 * r)))
    for x, y in points:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return np.asarray(picture) > 0


def defects(picture: np.ndarray, marks: list) -> np.ndarray:
    """What to replace: under each mark, the pixels that stand out from the film next to the mark."""
    h, w = picture.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    for m in marks:
        xs, ys = [p[0] for p in m["points"]], [p[1] for p in m["points"]]
        pad = int(m["r"]) + 24
        x0, x1 = max(0, int(min(xs)) - pad), min(w, int(max(xs)) + pad + 1)
        y0, y1 = max(0, int(min(ys)) - pad), min(h, int(max(ys)) + pad + 1)
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        brush = brushed(m, x0, y0, x1 - x0, y1 - y0)
        if not brush.any():
            continue
        level = blur(picture[y0:y1, x0:x1].mean(axis=2), 1)
        clear = (~grow(brush, 2)).astype(np.float32)
        weight = blur(clear, 10)
        around = np.where(weight > 0.05, blur(level * clear, 10) / np.maximum(weight, 1e-6), np.median(level[clear > 0]) if clear.any() else np.median(level))
        off = level - around
        inside = off[brush]
        if -inside.min() > inside.max():  # darker than the film around: turn it over
            off, inside = -off, -inside
        least = max(STANDS_OUT, SHARE * float(inside.max()))
        if max(max(xs) - min(xs), max(ys) - min(ys)) > 2 * LONG:
            # a scratch is strong over one part of the picture and faint over another: one threshold for all of it left the
            # faint parts standing (issue 5, 2026-12-23: a quarter to a third of a scratch along the film was replaced)
            strongest = infrared._dilate(np.where(brush, off, 0).astype(np.float32), LONG)
            # (no clear film near the middle of a wide brush: the sums of blur leave a hair less than nothing there)
            grain = np.sqrt(np.maximum(blur(off * off * clear, 10), 0) / np.maximum(weight, 1e-6))
            least = np.maximum(np.clip(3 * grain, FAINT, STANDS_OUT), SHARE * strongest)
        core = brush & (off > least)
        if not core.any():
            core = brush
        mask[y0:y1, x0:x1] |= grow(core, 2) & grow(brush, 2)
    return mask


# ---- the repair: one for the Dust page and for the export ----
_lama = None  # the session of the model, one for the process
_lama_lock = threading.Lock()


def lama():
    """The LaMa model as a fill: (piece, hidden) -> the piece filled, 0..1. The model is loaded at the first call,
    once for the process. NotRepaired when the model or onnxruntime is not there."""
    global _lama
    with _lama_lock:
        if _lama is None:
            if not MODEL.exists():
                raise NotRepaired(f"no model at {MODEL} (lama_fp32.onnx of huggingface.co/Carve/LaMa-ONNX)")
            try:
                import onnxruntime
            except ImportError:
                raise NotRepaired("onnxruntime is not installed") from None
            try:
                _lama = onnxruntime.InferenceSession(str(MODEL), providers=["CPUExecutionProvider"])
            except Exception as e:
                raise NotRepaired(f"the model at {MODEL} cannot be loaded: {e}") from None
        session = _lama

    def fill(tile: np.ndarray, hidden: np.ndarray) -> np.ndarray:
        return session.run(None, {"image": tile.transpose(2, 0, 1)[None], "mask": hidden[None, None].astype(np.float32)})[0][0].transpose(1, 2, 0) / 255

    return fill


def pieces(mask: np.ndarray):
    """The pieces the repair goes through for what `mask` marks, in their order: (y0, x0, now, left) for each, a
    piece of SIDE pixels a side from (y0, x0), `now` what is filled in it this time and `left` how many pixels
    wait after it. Nothing of this hangs on the picture, so the pieces can be counted before the model is asked."""
    side, room = SIDE, INNER
    h, w = mask.shape
    left = mask.copy()
    while True:
        rows = np.flatnonzero(left.any(axis=1))
        if not len(rows):
            break
        y = int(rows[0])
        x = int(np.flatnonzero(left[y])[0])
        y0, x0 = min(max(y - 96, 0), max(h - side, 0)), min(max(x - side // 2, 0), max(w - side, 0))
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        inner = np.zeros((side, side), dtype=bool)  # room around what is filled, except at the side of the frame
        inner[(room if y0 else 0):(side - room if y0 + side < h else side), (room if x0 else 0):(side - room if x0 + side < w else side)] = True
        now = left[here] & inner
        now[y - y0, x - x0] = True  # so that every piece gets something done
        left[here] &= ~now
        yield y0, x0, now, int(left.sum())


def repair_picture(picture: np.ndarray, marks: list, fill, seed: int = 0, progress=None, piece=None) -> np.ndarray:
    """Replaces in place, in a float32 sRGB picture 0..1 (H, W, 3), what stands out under the marks; returns the
    mask of what was replaced. `fill(piece, hidden)` gives a piece of SIDE pixels a side with its hidden pixels
    filled (`lama()`, or a stand-in); grain as uneven as the film next to the place is put on top, drawn from `seed`.
    The replaced pixels may lie a little outside 0..1. `progress(done, total)`, in pixels, is called after every
    piece; when it raises, the work ends there: nothing was written anywhere but into `picture`.
    `piece(k, of, box, part)`, when given, is called before the first piece (k = 0, no box) and after piece k of
    `of`: `box` [x0, y0, x1, y1] is where it filled something and `part` the picture there as it is now.
    NotRepaired for a frame smaller than a piece."""
    side = SIDE
    h, w = picture.shape[:2]
    if h < side or w < side:
        raise NotRepaired(f"the frame is {w} x {h} pixels, smaller than the piece of {side} the model takes")
    mask = defects(picture, marks)
    total = int(mask.sum())
    rng = np.random.default_rng(seed)
    of = sum(1 for _ in pieces(mask)) if piece else 0
    if piece:
        piece(0, of, None, None)
    for k, (y0, x0, now, left) in enumerate(pieces(mask), 1):
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        tile, hidden = picture[here], mask[here]
        got = np.where(now[..., None], fill(tile, hidden), tile)
        # grain: as uneven as the film next to the place, less what the model gave
        ring = grow(hidden, 10) & ~grow(hidden, 2)
        share = np.maximum(blur(ring.astype(np.float32), 12), 1e-3)
        fine, gave = tile - soft(tile), got - soft(got)
        want = np.stack([blur(np.where(ring, fine[..., c] ** 2, 0), 12) / share for c in range(3)], -1)
        have = np.stack([blur(np.where(now, gave[..., c] ** 2, 0), 12) / np.maximum(blur(now.astype(np.float32), 12), 1e-3) for c in range(3)], -1)
        noise = rng.normal(size=tile.shape).astype(np.float32)
        noise -= soft(noise)
        noise /= noise.std()
        picture[here] = np.where(now[..., None], got + noise * np.sqrt(np.maximum(want - have, 0)), tile)
        if progress:
            progress(total - left, total)
        if piece:
            ys, xs = np.flatnonzero(now.any(axis=1)), np.flatnonzero(now.any(axis=0))
            box = [x0 + int(xs[0]), y0 + int(ys[0]), x0 + int(xs[-1]) + 1, y0 + int(ys[-1]) + 1]
            piece(k, of, box, picture[box[1]:box[3], box[0]:box[2]])
    return mask


def infrared_marks(shapes: list, window, dpi: int, width: int, mirror: bool, rotation: int) -> list:
    """Defects found in the infrared of a frame window (infrared.shapes: points as [pixel, line] from the window's
    first pixel and line) as marks of the frame as it is exported: mirrored, turned, in its pixels. One point: a
    Dust dot. A line of points: a Scratch stroke (the brush of the page along a hair). A checked Area is not made:
    it says that a person looked at everything inside, which nobody did."""
    across, along = frames.picture_steps(dpi, width)
    shape = develop.frame_size(window, dpi, width)
    out = []
    for s in shapes:
        points = [develop.oriented(shape, mirror, rotation, (x + 0.5) / across, (y + 0.5) / along) for x, y in s["points"]]
        out.append({"kind": "dust" if len(points) == 1 else "scratch", "r": round(max(1.5, s["r"] / max(across, along)), 1),
                    "points": [[round(float(x), 1), round(float(y), 1)] for x, y in points], "ir": True})
    return out


def marked_in(entry: dict) -> bool:
    """Whether a record holds anything a person did."""
    return bool(entry.get("marks") or entry.get("checked") or entry.get("review"))


def inside(window, outer) -> bool:
    """Whether a window (first line, line after, first pixel, pixel after) lies in another."""
    return outer[0] <= window[0] and window[1] <= outer[1] and outer[2] <= window[2] and window[3] <= outer[3]


def meets(window, other) -> bool:
    """Whether two windows have film in common."""
    return min(window[1], other[1]) > max(window[0], other[0]) and min(window[3], other[3]) > max(window[2], other[2])


def searched_in(entry: dict) -> list:
    """The windows of the pass whose infrared marks a record has had, whatever became of them since."""
    out, found = [list(w) for w in entry.get("searched", [])], entry.get("infrared")
    if isinstance(found, dict):
        w = found.get("window", entry.get("window"))
        if w and list(w) not in out:
            out.append(list(w))
    return out


def parted(points: list, within) -> tuple[list, list]:
    """A stroke (points [x, y]) cut where it leaves a region: (the runs in it, the runs out of it), `within(x, y)` says which.
    A stroke that lies on one side whole comes back as it is; one that crosses gets points close enough to be cut at."""
    fine = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        k = max(1, int(np.ceil(max(abs(x1 - x0), abs(y1 - y0)) / 8)))
        fine += [[x0 + (x1 - x0) * i / k, y0 + (y1 - y0) * i / k] for i in range(1, k + 1)]
    sides = [bool(within(*p)) for p in fine]  # not of its own points alone: a long line may cross with both its ends outside
    if len(set(sides)) == 1:
        return ([points], []) if sides[0] else ([], [points])
    runs = {True: [], False: []}
    side, run = sides[0], [fine[0]]
    for p, now in zip(fine[1:], sides[1:]):
        if now != side:
            runs[side].append(run)
            side, run = now, []
        run.append(p)
    runs[side].append(run)
    return runs[True], runs[False]


IDLE = {"step": "", "pieces": 0, "of": 0, "boxes": [], "at": 0.0, "piece_s": None}  # of a job that has not said more yet


class Marks:
    def __init__(self, scan, earlier: "Marks | None" = None):
        """`scan`: a scan the editor has open and loaded (openscan.Scan). `earlier`: the Marks of a scan the editor made
        of the same folder before (marks_of): the record, the locks and the job are theirs, one for the folder, so
        what a repair that still runs on the earlier scan saves is the record the page works on."""
        self.scan = scan
        self.dir = scan.dir
        self.out = self.dir / "dust-marks"
        self.file = self.out / "marks.json"
        self.fill = None  # the fill of the repair; None: the LaMa model (lama())
        self.remember = None  # whether what the fill gave is kept for the next repair (fills-N.npz); None: for the model only
        self.redone: dict = {}  # frame -> (its geometry, the marks) of the last "Redo from infrared", for the page to fetch
        self.count = len(scan.windows)
        if earlier is not None:
            self.lock, self.makings, self.mending = earlier.lock, earlier.makings, earlier.mending
            self.rooms = earlier.rooms
            self.job, self.data, self.shared = earlier.job, earlier.data, earlier.shared
            self.shared["latest"] = self
            with self.lock:
                self.rehome()
            return
        # held in this order when more than one is: mending, making(n), lock (the module's docstring says what each is for)
        self.lock, self.makings, self.mending = threading.Lock(), {}, threading.Lock()
        self.rooms = threading.BoundedSemaphore(DEVELOPING)
        self.job = {"what": "repair", "frame": 0, "running": False, "done": 0, "total": 0, "error": None, **IDLE}  # never another dict: shared
        # of the folder: the Marks of the scan made last (a scan keeps its own Marks itself, marks_of), the frame the page
        # asked for last (`want`) and what the pieces of the running repair put in (`crops`: piece -> PNG)
        self.shared = {"latest": self, "wanted": None, "crops": {}}
        try:
            self.data = json.loads(self.file.read_text())
            if not (isinstance(self.data, dict) and isinstance(self.data.get("frames", {}), dict)
                    and all(isinstance(e, dict) for e in self.data.get("frames", {}).values())
                    and isinstance(self.data.get("aside", []), list) and all(isinstance(e, dict) for e in self.data.get("aside", []))):
                raise ValueError("not a record of marks")
        except OSError:
            self.data = {"frames": {}}
        except ValueError:  # a damaged file, or one that is not a record of marks: keep it aside, not overwritten by the next save
            try:
                self.file.replace(self.file.with_name("marks.json.bak"))
            except OSError:
                pass
            self.data = {"frames": {}}
        self.rehome()

    def rehome(self) -> None:
        """Marks follow their frame. After a frame was taken out or put in on the Cut table the frames that were
        not touched carry other numbers: a record whose window is that of another frame now goes to that frame. A
        record in its way that fits no frame goes to "aside", and a frame whose record does not fit it takes back
        the record of its window from there."""
        try:
            place = {tuple(int(v) for v in w): str(n) for n, w in enumerate(self.scan.windows, 1)}
        except (TypeError, ValueError):
            return
        frames = self.data.setdefault("frames", {})
        aside = self.data.get("aside") or []
        for e in [*frames.values(), *aside]:
            self.settle(e)
        home = lambda e: place.get(tuple(e["window"])) if isinstance(e.get("window"), list) else None  # noqa: E731
        out = {n: e for n, e in frames.items() if home(e) == n}
        rest = [(n, e) for n, e in frames.items() if n not in out]
        changed = False
        for n, e in list(rest):  # windows that carry another number now
            if home(e) is not None and home(e) not in out:
                out[home(e)] = e
                rest.remove((n, e))
                changed = True
        rest, aside, recut = self.follow(out, rest, aside, place)
        changed = changed or recut
        for n, e in rest:  # a record without a window, or of a window that is no more: it stays where there is room
            if n not in out:
                out[n] = e
                continue
            changed = True
            if marked_in(e) or searched_in(e):  # (searched and empty: the person rubbed all of it out)
                aside.append({"frame": int(n), **e, "left": True})
        for i in range(len(aside) - 1, -1, -1):  # the last put aside first
            n = home(aside[i])
            there = out.get(n, {})
            if n is None or home(there) == n or (marked_in(there) and "window" not in there):
                continue
            if marked_in(there):
                aside.append({"frame": int(n), **there})
            out[n] = {k: v for k, v in aside.pop(i).items() if k not in ("frame", "left")}
            changed = True
        if changed:
            self.data["frames"] = out
            self.data.pop("aside", None)
            if aside:
                self.data["aside"] = aside
            self.save()

    def settle(self, e: dict) -> None:
        """A record brought from the scan before says where frames were scanned anew since ("rescanned", joins.carry_settings): its marks
        of the old pass there are taken out, once. What is marked there later is of the new pass and stays."""
        if not e.get("rescanned") or not isinstance(e.get("window"), list) or not all(k in e for k in GEOMETRY):
            return
        anew, now = e.pop("rescanned"), {k: e[k] for k in GEOMETRY}
        old = lambda x, y: any(self.lies_in(x, y, now, w) for w in anew)  # noqa: E731
        e["marks"] = [{**m, "points": run} for m in e.get("marks", []) for run in parted(m["points"], old)[1]]
        if "checked" in e:
            e["checked"] = [b for b in e["checked"] if not old((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)]

    def follow(self, out: dict, rest: list, aside: list, place: dict) -> tuple[list, list, bool]:
        """Marks follow the film when it is cut anew: every frame of `place` ({window: number}) that has no record of its own in `out`
        gets one, of the marks that lie in its window now, out of the records of the windows that are no more: `rest` ((number,
        record)) and those rehome put into `aside` before ("left"). So a frame made larger or smaller, two frames made one and one made
        two keep their marks (asked for in issue 5, 2026-12-23). What lies in no frame waits in `aside`, and comes back when a
        frame reaches it again. The places searched in the infrared go along ("searched"), so what was rubbed out stays out.
        Returns what is left of `rest` and `aside`, and whether anything was done."""
        whole = {tuple(e["window"]) for e in aside if isinstance(e.get("window"), list) and not e.get("left")}  # the old record of that very cut returns
        free = {w: n for w, n in place.items() if n not in out and w not in whole}
        known = lambda e: isinstance(e.get("window"), list) and all(k in e for k in GEOMETRY)  # noqa: E731
        sources = [(n, e, False) for n, e in rest if known(e)] + [(str(e["frame"]), e, True) for e in reversed(aside) if e.get("left") and known(e)]
        steps = frames.picture_steps(self.scan.dpi, self.scan.width)  # pixels across, lines along
        shape = lambda w: develop.frame_size(w, self.scan.dpi, self.scan.width)  # noqa: E731
        gone, left = [], []
        for number, e, waited in sources:
            w = e["window"]
            near = [(v, n) for v, n in free.items() if meets(v, w)]
            if not near:
                continue

            def film(x, y, w=w, e=e):  # a point of the old frame -> (line, pixel) of the pass
                r, c = develop.unoriented(shape(w), e["mirror"], e["rotation"], x, y)
                return w[0] + c * steps[1], w[2] + r * steps[0]

            marks, checked = e.get("marks", []), e.get("checked", [])
            for v, n in near:
                now = self.geometry(int(n))

                def point(x, y, v=v, now=now):
                    line, pixel = film(x, y)
                    return develop.oriented(shape(v), now["mirror"], now["rotation"], (pixel - v[2]) / steps[0], (line - v[0]) / steps[1])

                def within(x, y, v=v):
                    line, pixel = film(x, y)
                    return v[0] <= line < v[1] and v[2] <= pixel < v[3]

                entry = out.setdefault(n, {**now, "marks": []})
                stay = []
                for m in marks:
                    here, there = parted(m["points"], within)
                    entry["marks"] += [{**m, "points": [[round(a, 1) for a in point(x, y)] for x, y in run]} for run in here]
                    stay += [{**m, "points": [[round(a, 1) for a in p] for p in run]} for run in there]
                marks = stay
                for b in [b for b in checked if within(b[0], b[1]) and within(b[2] - 1, b[3] - 1)]:
                    (xa, ya), (xb, yb) = point(b[0], b[1]), point(b[2], b[3])
                    entry.setdefault("checked", []).append([round(min(xa, xb)), round(min(ya, yb)), round(max(xa, xb)), round(max(ya, yb))])
                    checked = [c for c in checked if c is not b]
                seen = entry.setdefault("searched", [])
                seen += [s for s in searched_in(e) if s not in seen]
            gone.append(id(e))
            searched = searched_in(e)
            if marks or checked or searched and not any(inside(w, v) for v, _ in near):  # (nothing left of it but that it was looked through)
                left.append({"frame": int(number), **{k: e[k] for k in GEOMETRY}, "marks": marks, "checked": checked,
                             **({"searched": searched} if searched else {}), "left": True})
        for n in {n for _, n in place.items() if n in out and not out[n].get("searched", True)}:
            del out[n]["searched"]
        waiting = []  # the last cut of a frame says the same of the places searched as the cuts before it: once is enough
        for e in [e for e in aside if id(e) not in gone] + left[::-1]:
            if e.get("left") and not marked_in(e) and any(o.get("left") and inside(e["window"], o["window"]) and all(
                    any(inside(s, t) for t in searched_in(o)) for s in searched_in(e)) for o in waiting):
                continue
            waiting.append(e)
        return [(n, e) for n, e in rest if id(e) not in gone], waiting, bool(gone)

    # ---- the frame ----
    def settings(self, n: int) -> dict:
        """The settings frame n is developed with now."""
        return self.scan.look(self.scan.settings(n))

    def label(self, n: int):
        """The number on the film of frame n: what the page shows."""
        labels = getattr(self.scan, "labels", [])
        return labels[n - 1] if n <= len(labels) else n

    def geometry(self, n: int, s: dict | None = None) -> dict:
        """The frame as it is developed now: its size, the side of the film, its turn and its window in the pass."""
        rotation = int((self.settings(n) if s is None else s)["rotation"])
        return {"size": list(self.scan.final_size(n, rotation)), "mirror": bool(self.scan.mirror), "rotation": rotation,
                "window": [int(v) for v in self.scan.windows[n - 1]]}

    def kept_key(self, n: int) -> str | None:
        """The key frame-N.npy was developed under (openscan.Scan.frame_key), from frame-N.json beside it."""
        try:
            return json.loads((self.out / f"frame-{n}.json").read_text())["key"]
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def making(self, n: int):
        """The lock of frame n: its files frame-N.* and its infrared marks (the module's docstring)."""
        return self.makings.setdefault(n, threading.RLock())  # one for the frame whoever asks first: setdefault is one step

    def want(self, n: int):
        """The page asks for frame n: the frame wanted from now on. Returns the question whether it still is."""
        self.shared["wanted"] = n
        return lambda: self.shared["wanted"] == n

    @contextlib.contextmanager
    def room(self, wanted=None):
        """A place to develop a frame in: DEVELOPING at a time for the folder. `wanted()`, when given, is asked
        while waiting and once more with the place in hand: Overtaken as soon as it says no, and nothing is begun."""
        while not self.rooms.acquire(timeout=0.05):
            if wanted is not None and not wanted():
                raise Overtaken("another frame was opened meanwhile")
        try:
            if wanted is not None and not wanted():
                raise Overtaken("another frame was opened meanwhile")
            yield
        finally:
            self.rooms.release()

    def words(self, n: int, s: dict | None = None, wanted=None) -> np.ndarray:
        """The frame as the export has it now, 16 bit, sRGB: kept in frame-N.npy, and developed again when the
        settings, the cut, the pass or the code are not what it was developed from. `wanted`: as in `room`, for a
        frame only the page waits for; a frame that is kept is given whatever it says."""
        s = self.settings(n) if s is None else s
        key = self.scan.frame_key(n, s)
        path, about = self.out / f"frame-{n}.npy", self.out / f"frame-{n}.json"
        with self.making(n):
            self.out.mkdir(exist_ok=True)
            words = None
            if self.kept_key(n) == key:
                try:
                    words = np.load(path)
                except Exception:  # empty, cut short or not a frame at all: developed again
                    words = None
            if words is None:
                with self.room(wanted):
                    grain = self.scan.grain_level(n, s) if self.scan.needs_grain(s) else None
                    words = self.scan.with_pass(lambda samples, data: develop.developed(
                        data, self.scan.windows[n - 1], self.scan.dpi, self.scan.mirror, self.scan.gains, self.scan.numbers, n, s, grain))
                about.unlink(missing_ok=True)  # a crash from here on leaves a frame without a key: developed again
                with atomic.writing(path) as f:
                    np.save(f, words)
                (self.out / f"frame-{n}.jpg").unlink(missing_ok=True)
                atomic.write(about, json.dumps({"key": key}))
                self.adopt(n, key, words)
        try:
            self.fit(n, s)
        except Misfit:  # the picture is shown all the same; the page says that the marks are of another cut
            pass
        return words

    def adopt(self, n: int, key: str, words: np.ndarray) -> None:
        """The repair carried from an earlier scan of the film (joins.carry_repair, carried-* files) becomes the
        repair of frame n, just developed as `words` under `key`: only when the frame it was made of is the very same
        picture, value for value, and the marks are the ones it was made of. Then its patch is kept under the key of
        this frame, and the pictures of the Check view with the record of the repair too. Otherwise nothing is taken
        and Repair makes it again. The carried files are removed either way: this is tried once."""
        c = self.out
        files = [c / f"carried-{n}.npy", c / f"carried-{n}.json", c / f"carried-patch-{n}.npz", c / f"carried-repaired-{n}.jpg", c / f"carried-repaired-{n}.tif"]
        if not files[0].exists():
            return
        was = None
        try:
            old = json.loads(files[1].read_text())["key"]
            was = np.load(files[0], mmap_mode="r")
            same = was.shape == words.shape and was.dtype == words.dtype and np.array_equal(was, words)
            was = None  # the file is let go before it is removed
            if not same:
                return
            with self.lock:
                marks = [[m["r"], [list(p) for p in m["points"]]] for m in self.entry(n).get("marks", [])]
            sign = lambda frame: hashlib.sha1(json.dumps([REPAIR, frame, marks]).encode()).hexdigest()
            with np.load(files[2]) as kept:
                if str(kept["key"]) != sign(old):
                    return  # a patch of other marks
                patch = {k: kept[k] for k in ("rows", "cols", "words")}
            path = c / f"patch-{n}.npz"
            with atomic.writing(path) as f:
                np.savez(f, key=np.array(sign(key)), **patch)
            with self.lock:
                done = self.entry(n).get("repaired")
                if isinstance(done, dict) and done.get("frame") == old and files[3].exists():
                    atomic.replace(files[3], c / f"repaired-{n}.jpg")
                    if files[4].exists():
                        atomic.replace(files[4], c / f"repaired-{n}.tif")
                    done["frame"] = key
                    self.save()
        except Exception:
            pass  # damaged or half carried: Repair makes the repair again
        finally:
            was = None
            for file in files:
                try:
                    file.unlink(missing_ok=True)
                except OSError:
                    pass

    def frame(self, n: int, wanted=None) -> bytes:
        """The frame for the page, a JPEG: of the frame as it is developed now, never one kept from other settings.
        One that is kept is read without waiting for anything (the module's docstring says why that is safe).
        `wanted` as in `words`: Overtaken when the frame was not developed because another one is wanted now."""
        s = self.settings(n)
        key = self.scan.frame_key(n, s)
        path = self.out / f"frame-{n}.jpg"
        if self.kept_key(n) == key:
            try:
                return path.read_bytes()
            except OSError:  # developed, the picture for the page not made yet
                pass
        with self.making(n):
            if self.kept_key(n) != key or not path.exists():
                words = self.words(n, s, wanted)
                atomic.write(path, develop.page_picture(develop.to_8bit(words), quality=93, subsampling=0))
            return path.read_bytes()

    # ---- what was marked ----
    def save(self) -> None:
        self.out.mkdir(exist_ok=True)
        atomic.write(self.file, json.dumps(self.data, indent=1))

    def entry(self, n: int) -> dict:
        return self.data["frames"].get(str(n), {})

    def marked(self, n: int) -> bool:
        """Whether anything is marked in frame n for a repair. Reads no file."""
        return bool(self.entry(n).get("marks"))

    def fit(self, n: int, s: dict | None = None) -> None:
        """Brings the record of frame n to the frame as it is developed now. Turned or seen from the other side of
        the film since the marks were made: the points and the boxes are carried over, exactly. Cut anew: Misfit, and
        nothing is changed. A record from before the window was kept is taken for the cut of now when the size of
        its frame is the size of now. A record with nothing marked in it just takes the frame of now."""
        now = self.geometry(n, s)
        with self.lock:
            entry = self.data["frames"].get(str(n))
            if entry is None or {k: entry.get(k) for k in GEOMETRY} == now:
                return
            if "size" not in entry or not marked_in(entry):
                if isinstance(entry.get("infrared"), dict) and "window" in entry:
                    entry["infrared"].setdefault("window", entry["window"])  # of the cut it was found for, not of the new one
                entry.update(now)
                return self.save()
            mirror, rotation = entry.get("mirror", now["mirror"]), entry.get("rotation", now["rotation"])
            if (list(self.scan.final_size(n, rotation)) != list(entry["size"]) if entry.get("window") is None
                    else list(entry["window"]) != now["window"]):
                k = len(entry.get("marks", []))
                raise Misfit(f"frame {self.label(n)} was cut anew after its dust was marked: the {k} mark{'' if k == 1 else 's'} no longer fit it")
            if (mirror, rotation) != (now["mirror"], now["rotation"]):
                shape = develop.frame_size(self.scan.windows[n - 1], self.scan.dpi, self.scan.width)

                def point(x, y):
                    return develop.oriented(shape, now["mirror"], now["rotation"], *develop.unoriented(shape, mirror, rotation, x, y))

                def box(b):
                    (xa, ya), (xb, yb) = point(b[0], b[1]), point(b[2], b[3])
                    return [round(min(xa, xb)), round(min(ya, yb)), round(max(xa, xb)), round(max(ya, yb))]

                for m in entry.get("marks", []):
                    m["points"] = [[round(v, 1) for v in point(x, y)] for x, y in m["points"]]
                if "checked" in entry:
                    entry["checked"] = [box(b) for b in entry["checked"]]
                for v in entry.get("review", []):
                    v["box"] = box(v["box"])
            entry.update(now)
            self.save()

    def fresh(self, n: int, s: dict | None = None) -> None:
        """Before new marks are kept for frame n: a record made on another cut of the frame goes to "aside" in
        marks.json, and the frame starts with an empty one. A record that meets no frame of now (its frame was taken out) waits
        there for the frame that reaches it ("left", `follow`)."""
        try:
            self.fit(n, s)
        except Misfit:
            now = self.geometry(n, s)
            with self.lock:
                old = self.data["frames"].pop(str(n), None)
                if old is not None:
                    alone = all(old.get(k) is not None for k in GEOMETRY) and not any(meets(old["window"], w) for w in self.scan.windows)
                    self.data.setdefault("aside", []).append({"frame": n, **old, **({"left": True} if alone else {})})
                self.data["frames"][str(n)] = {**now, "marks": []}
                self.save()

    def is_repaired(self, n: int, s: dict | None = None) -> bool:
        """Whether repaired-N.jpg is the repair of the frame as it is developed now."""
        key = (self.entry(n).get("repaired") or {}).get("frame")
        return bool(key) and (self.out / f"repaired-{n}.jpg").exists() and key == self.scan.frame_key(n, self.settings(n) if s is None else s)

    def kept(self, n: int) -> dict:
        s = self.settings(n)
        try:
            self.fit(n, s)
        except Misfit as e:  # the marks are of another cut: the page starts over, the record stays until something new is kept
            note = {"misfit": str(e)}
        else:
            note = {}
        try:
            put = self.infrared_once(n, s)  # of a new cut too: then the record of the old one goes aside here
            if put is not None:
                note["infrared"] = put
        except Exception as e:  # the frame opens without them; the page says why
            import traceback
            traceback.print_exc()
            note["infrared_error"] = f"{type(e).__name__}: {e}"
        if "misfit" in note and "infrared" not in note:
            return {"marks": [], "checked": [], "review": [], "repaired": None, **note}
        if self.infrared_waits(n):
            note["infrared_bw"] = True
        e = self.entry(n)
        return {"marks": e.get("marks", []), "checked": e.get("checked", []), "review": e.get("review", []),
                "repaired": e.get("repaired") if self.is_repaired(n, s) else None, **note}

    # ---- dust from the infrared picture of a 135i scan ----
    def infrared_map(self):
        """infrared.raw of the scan (lines x width), or None: no such file (every scan of an OpticFilm 135), or not
        of the size of the pass."""
        try:
            lines = (self.dir / "pass.raw").stat().st_size // (self.scan.width * 6)
        except OSError:
            return None
        return infrared.stored(self.dir, self.scan.width, lines)

    def has_infrared(self) -> bool:
        return self.infrared_map() is not None

    def infrared_on(self) -> bool:
        """Whether "Infrared capture" is on in the settings of the scans folder this scan lies in."""
        return scanner.infrared_choice(self.dir.parent)["capture"]

    def infrared_found(self, n: int, s: dict | None = None) -> list:
        """What the infrared shows as dust in frame n, as marks of the frame as it is developed now. Reads the
        window of the frame only. ValueError when the scan has no infrared picture."""
        ir = self.infrared_map()
        if ir is None:
            raise ValueError("this scan has no infrared picture")
        now = self.geometry(n, s)
        window, dpi = self.scan.windows[n - 1], self.scan.dpi
        listed = self.scan._listed() if hasattr(self.scan, "_listed") else []
        own = next((f for f in listed if isinstance(f, dict) and f.get("number") == self.label(n)), {})
        levels = {"levels": infrared.LOW_LEVELS} if own.get("infrared_dpi") == 1200 else {}  # an 8200i's quick infrared pass
        mask = self.scan.with_pass(lambda _, data: infrared.window_mask(data, ir, window, frames.shift(dpi), **levels))
        del ir
        return infrared_marks(infrared.shapes(mask), window, dpi, self.scan.width, now["mirror"], now["rotation"])

    def infrared_done(self, n: int, s: dict | None = None) -> bool:
        """Whether the infrared marks were put in for frame n as it is cut now ("infrared" of its record names the
        window; a record from before the window was named there: its own window)."""
        entry, now = self.entry(n), self.geometry(n, s)["window"]
        done = entry.get("infrared")
        if isinstance(done, dict) and done.get("window", entry.get("window")) == now:
            return True
        return entry.get("window") == now and any(inside(now, w) for w in entry.get("searched", []))

    def infrared_waits(self, n: int) -> bool:
        """Whether the infrared marks of frame n are held back only because the film is black and white."""
        return bool(getattr(self.scan, "bw", False)) and not self.infrared_done(n) and self.has_infrared() and self.infrared_on()

    def infrared_once(self, n: int, s: dict | None = None) -> int | None:
        """Puts the infrared marks into the record of frame n if that was never done for the frame as it is cut
        now, and returns how many; None when there is nothing to do: done for this cut before (whatever the person
        has made of the marks since), no infrared picture, switched off in the settings, or black and white film
        (silver is as dark in infrared as dust; see the module's docstring). A record of another cut that has marks
        goes to "aside" (`fresh`)."""
        nothing = lambda: self.infrared_done(n, s) or getattr(self.scan, "bw", False) or not self.has_infrared() or not self.infrared_on()  # noqa: E731
        if nothing():  # asked before the lock: the marks of a frame that is being developed do not wait for it
            return None
        with self.making(n):
            if nothing():
                return None
            found = self.infrared_found(n, s)
            self.fresh(n, s)
            now = self.geometry(n, s)
            with self.lock:
                entry = self.data["frames"].setdefault(str(n), {})
                if "size" not in entry:
                    entry.update(now)
                if entry.get("searched"):  # the frame was cut anew and its marks came along: only what lies where nobody looked yet
                    seen = lambda x, y: any(self.lies_in(x, y, now, w) for w in entry["searched"])  # noqa: E731
                    found = [{**m, "points": [[round(a, 1) for a in p] for p in run]} for m in found for run in parted(m["points"], seen)[1]]
                    entry["marks"] = entry.get("marks", []) + found
                else:
                    entry["marks"] = [m for m in entry.get("marks", []) if not m.get("ir")] + found
                entry["infrared"] = {"places": len(found), "window": now["window"]}
                self.save()
            return len(found)

    def lies_in(self, x: float, y: float, now: dict, window) -> bool:
        """Whether a point of a frame (`now`: its geometry) lies in a window of the pass."""
        across, along = frames.picture_steps(self.scan.dpi, self.scan.width)
        r, c = develop.unoriented(develop.frame_size(now["window"], self.scan.dpi, self.scan.width), now["mirror"], now["rotation"], x, y)
        line, pixel = now["window"][0] + c * along, now["window"][2] + r * across
        return window[0] <= line < window[1] and window[2] <= pixel < window[3]

    def infrared_redo(self, n: int) -> None:
        """The job of "Redo from infrared": the marks found now, kept for the page to fetch (`redone`). The record
        is not touched: the page puts them in the place of its infrared marks and keeps the lot, so Undo works."""
        self.redone = {n: (self.geometry(n), self.infrared_found(n))}

    def put(self, n: int, body: dict) -> None:
        def box(b):
            x0, y0, x1, y1 = (float(v) for v in b)
            return [round(min(x0, x1)), round(min(y0, y1)), round(max(x0, x1)), round(max(y0, y1))]

        def one(m):
            out = {"kind": m["kind"], "r": round(float(m.get("r", 4)), 1),
                   "points": [[round(float(x), 1), round(float(y), 1)] for x, y in m["points"]]}
            if m.get("ir"):
                out["ir"] = True
            return out

        marks = [one(m) for m in body["marks"] if m.get("kind") in KINDS and m.get("points")]
        checked = [b for b in map(box, body.get("checked", [])) if b[2] - b[0] >= 8 and b[3] - b[1] >= 8]
        review = [{"box": box(v["box"]), "verdict": v["verdict"]} for v in body.get("review", []) if v.get("verdict") in ("good", "bad")]
        self.fresh(n)  # the page marks the frame as it is developed now
        now = self.geometry(n)
        with self.lock:
            entry = self.data["frames"].setdefault(str(n), {})
            if "size" not in entry:  # a new record says at once which frame its marks are of
                entry.update(now)
            entry["marks"] = marks
            if "checked" in body:
                entry["checked"] = checked
            if "review" in body:
                entry["review"] = review
            self.save()

    # ---- the negative of a frame, turned as the frame is now ----
    def negative(self, n: int) -> np.ndarray:
        x0, x1, y0, y1 = self.scan.windows[n - 1]
        picture = self.scan.with_pass(lambda _, data: negative.window(data, x0, x1, y0, y1, self.scan.dpi, False, self.scan.gains))
        return np.ascontiguousarray(develop.orient(picture, self.scan.mirror, self.geometry(n)["rotation"]))

    # ---- the jobs: one at a time, the page polls `job` ----
    def start(self, what: str, n: int) -> bool:
        with self.lock:
            if self.job["running"]:
                return False
            self.job.update({"what": what, "frame": n, "running": True, "done": 0, "total": 0, "error": None, **IDLE, "boxes": [], "stop": False, "stopped": False, "at": time.monotonic()})
            if what == "repair":
                self.shared["crops"] = {}  # those of the repair before were for the page to show until that repair was there
        threading.Thread(target=self._run, args=(what, n), daemon=True).start()
        return True

    def stop(self) -> bool:
        """Stop of the page: the running repair ends at the next piece. False when none runs."""
        with self.lock:
            if not (self.job["running"] and self.job["what"] == "repair"):
                return False
            self.job["stop"] = True
            return True

    def go_on(self) -> None:
        """Raises Stopped once Stop was pressed."""
        if self.job.get("stop"):
            raise Stopped("the repair was stopped")

    def start_repair(self, n: int) -> bool:
        return self.start("repair", n)

    def _run(self, what: str, n: int) -> None:
        import traceback
        try:
            if what == "repair":
                self.repair(n)
            else:
                self.infrared_redo(n)
        except Stopped:  # as it was before; what the model gave so far is in fills-N.npz for the next Repair
            self.job["stopped"] = True
        except Exception as e:  # shown by the page
            traceback.print_exc()
            self.job["error"] = f"{type(e).__name__}: {e}"
        self.job["running"] = False

    def step(self, name: str) -> None:
        """What the running job is at, for the page."""
        self.job["step"], self.job["at"] = name, time.monotonic()

    # ---- the repair ----
    def patch_key(self, n: int, s: dict) -> tuple[list, str]:
        """The marks of frame n and the key a patch of them is kept under (patch-N.npz)."""
        with self.lock:
            marks = [{"r": m["r"], "points": [list(p) for p in m["points"]]} for m in self.entry(n).get("marks", [])]
        key = hashlib.sha1(json.dumps([REPAIR, self.scan.frame_key(n, s), [[m["r"], m["points"]] for m in marks]]).encode()).hexdigest()
        return marks, key

    def kept_patch(self, n: int, s: dict) -> dict | None:
        """The patch kept for frame n as it is now ({"rows", "cols", "words"} as `patch` gives), or None when there is
        none, it is of other marks or settings, or the marks are of another cut. Makes nothing, takes no lock."""
        try:
            self.fit(n, s)
            marks, key = self.patch_key(n, s)
            if not marks:
                return None
            with np.load(self.out / f"patch-{n}.npz") as kept:
                if str(kept["key"]) == key:
                    return {"rows": kept["rows"], "cols": kept["cols"], "words": kept["words"]}
        except Exception:
            pass
        return None

    def remembered(self, n: int, fill):
        """`fill` with a memory, and what keeps that memory: (fill, keep). What the fill gave for a piece is kept
        in fills-N.npz under a hash of the piece and of what was hidden in it; asked with the very same piece
        again, the kept values are put into it and the fill is not called. Only the hidden pixels are kept, and
        only they are ever taken from what a fill gives (repair_picture). `keep()` writes the fills of this
        repair, and no others: the file does not grow with the repairs. `keep(True)`, of one that was stopped, leaves those
        it had not come to."""
        path = self.out / f"fills-{n}.npz"
        about = json.dumps([FILLS, REPAIR, SIDE, [MODEL.stat().st_size, MODEL.stat().st_mtime_ns] if self.fill is None else None])
        old, used = {}, {}
        try:
            with np.load(path) as kept:
                if str(kept["about"]) == about:
                    old = {k: kept[k] for k in kept.files if k != "about"}
        except Exception:  # none yet, of another model or version, or damaged: the fill is asked
            pass

        def with_memory(tile: np.ndarray, hidden: np.ndarray) -> np.ndarray:
            key = "f" + hashlib.sha1(np.ascontiguousarray(tile).tobytes() + np.packbits(hidden).tobytes()).hexdigest()
            got = used.get(key, old.get(key))
            if got is None or got.shape != (int(hidden.sum()), tile.shape[2]):
                out = fill(tile, hidden)
                used[key] = np.ascontiguousarray(out[hidden])
                return out
            used[key] = got
            out = tile.astype(got.dtype)
            out[hidden] = got
            return out

        def keep(stopped: bool = False) -> None:
            try:
                self.out.mkdir(exist_ok=True)
                with atomic.writing(path) as f:
                    np.savez(f, about=np.array(about), **({**old, **used} if stopped else used))
            except OSError:  # no memory then: the next repair asks the fill for every piece
                pass

        return with_memory, keep

    def patch(self, n: int, s: dict, frame, progress=None, piece=None, step=None, waiting=None) -> dict | None:
        """What the repair replaces in frame n developed with the settings `s`: {"rows", "cols": the places,
        "words": their 16-bit sRGB values, "marks": how many marks, "made": whether it was made just now}; None when
        nothing is marked. Kept in patch-N.npz under a key of the frame, the marks and REPAIR: asked for again, it is
        read back, and neither the model nor `frame` is touched. `frame()` gives the frame developed with `s`, 16 bit,
        sRGB, mirrored and turned; it is called only when the repair has to be made. `progress(done, total)` as in
        repair_picture, and so is `piece`. `step(name)` is told what is begun: "model" (it is loaded), "mending".
        `waiting()` is called again and again while the repair of another frame runs, and may raise.
        Misfit when the marks are of another cut; NotRepaired when the repair cannot be made."""
        while not self.mending.acquire(timeout=0.1):
            waiting and waiting()
        try:
            self.fit(n, s)
            marks, key = self.patch_key(n, s)
            if not marks:
                return None
            path = self.out / f"patch-{n}.npz"
            try:
                with np.load(path) as kept:
                    if str(kept["key"]) == key:
                        return {"rows": kept["rows"], "cols": kept["cols"], "words": kept["words"], "marks": len(marks), "made": False}
            except Exception:  # missing, cut short or damaged: made again
                pass
            step and step("model")
            fill, keep = self.fill or lama(), None
            if self.fill is None if self.remember is None else self.remember:
                fill, keep = self.remembered(n, fill)
            picture = frame().astype(np.float32)
            picture /= 65535
            step and step("mending")
            try:
                mask = repair_picture(picture, marks, fill, n, progress, piece)
            except Stopped:
                keep and keep(True)
                raise
            keep and keep()
            rows, cols = np.nonzero(mask)
            words = np.round(np.clip(picture[rows, cols], 0, 1) * 65535).astype("<u2")
            del picture
            self.out.mkdir(exist_ok=True)
            with atomic.writing(path) as f:
                np.savez(f, key=np.array(key), rows=rows.astype(np.int32), cols=cols.astype(np.int32), words=words)
            return {"rows": rows, "cols": cols, "words": words, "marks": len(marks), "made": True}
        finally:
            self.mending.release()

    def mend(self, n: int, s: dict, words: np.ndarray, space: str | None, frame, progress=None) -> bool:
        """Puts the repair of frame n into `words`, in place: the frame developed with `s` as it is about to be
        written, 16 bit, mirrored and turned, burned into `space` ("prophoto", else sRGB). False when nothing is
        marked. `frame` and `progress` as in `patch`, which also says what is raised."""
        p = self.patch(n, s, frame, progress)
        if p is None:
            return False
        words[p["rows"], p["cols"]] = develop.reburned(p["words"], space)
        return True

    def repair(self, n: int) -> None:
        """The Repair of the page: the frame as it is developed now with its patch laid in, as repaired-N.tif and
        repaired-N.jpg.
        `job` says what it is at ("step": developing, model, mending, writing) and how far, piece by piece."""
        s = self.settings(n)

        def step(name):
            self.go_on()
            self.step(name)

        step("developing")
        words = self.words(n, s)
        began = [0.0]

        def progress(done, total):
            self.job["done"], self.job["total"] = done, total
            if done < total:  # with the last piece filled there is nothing left to spare
                self.go_on()

        def piece(k, of, box, part):
            now = time.monotonic()
            if not k:
                began[0] = now
            else:  # what the piece put in, as the page will see it in the repaired frame: shown there until that one comes
                self.shared["crops"][k] = develop.page_picture(develop.to_8bit(np.round(np.clip(part, 0, 1) * 65535).astype("<u2")), "PNG", compress_level=1)
                self.job["boxes"] = self.job["boxes"] + [box]
                self.job["piece_s"] = round((now - began[0]) / k, 2)
            self.job["pieces"], self.job["of"], self.job["at"] = k, of, now

        def same() -> None:
            # The editor may have opened the folder again meanwhile, with another cut: this is the repair of the frame
            # as it was, and record n may be that of another frame now.
            now = self.shared["latest"].scan.windows
            if n > len(now) or [int(v) for v in now[n - 1]] != [int(v) for v in self.scan.windows[n - 1]]:
                raise NotRepaired(f"frame {self.label(n)} was cut anew while it was repaired: press Repair again")

        p = self.patch(n, s, lambda: words, progress, piece, step, self.go_on)
        if p is None:
            raise ValueError("nothing is marked in this frame")
        same()
        self.step("writing")
        words[p["rows"], p["cols"]] = p["words"]
        h, w = words.shape[:2]
        tiff.write(self.out / f"repaired-{n}.tif", w, h, (np.ascontiguousarray(row).tobytes() for row in words),
                   develop.pitch_dpi(self.scan.dpi, self.scan.width), None, develop.tiff_profile("srgb"))
        atomic.write(self.out / f"repaired-{n}.jpg", develop.page_picture(develop.to_8bit(words), quality=93, subsampling=0))
        with self.lock:
            same()
            entry = self.data["frames"].setdefault(str(n), {})
            entry["repaired"] = {"marks": p["marks"], "pixels": int(len(p["rows"])), "frame": self.scan.frame_key(n, s)}
            entry["review"] = [v for v in entry.get("review", []) if v["verdict"] == "good"]  # what was bad is to be looked at again
            self.save()


_open: dict | None = None  # the folder of a scan -> the Marks of the scan the editor made of it last
_open_lock = threading.Lock()


def marks_of(scan) -> Marks:
    """The marks of the editor's scan. The editor makes its scan anew (opened again, cut anew, another film, a
    calibration) while a repair or an export may still run on the one before: the Marks of all the scans of one folder
    share one record (Marks.__init__), and a scan keeps the Marks it had. The record of another folder is let go, and
    read from its file the next time, unless something still runs on it."""
    global _open
    with _open_lock:
        if _open is None:
            _open = {}
        key = Path(scan.dir).resolve()
        last = _open.get(key)
        m = getattr(scan, "dust_marks", None)  # kept on the scan, and let go with it: a table of them here would hold every scan made
        if last is None or m is None or m.shared is not last.shared:
            m = scan.dust_marks = Marks(scan, last)
        _open = {k: v for k, v in _open.items() if v.job["running"] or v.mending.locked()}
        _open[key] = m.shared["latest"]
        return m


def route(h, method: str, parts: list, scan) -> None:
    """/api/dust/...: `h` is the editor's request handler, `scan` its open scan."""
    if scan is None or not scan.ready:
        return h.json({"error": "no scan is open yet"}, 409)
    m = marks_of(scan)

    def number(text: str):
        n = int(text) if text.isdigit() else 0
        return n if 1 <= n <= m.count else None

    if method == "GET" and parts == ["info"]:
        frames = m.data["frames"]
        now = {n: m.settings(n) for n in range(1, m.count + 1)}
        return h.json({"name": m.dir.name, "frames": m.count, "labels": list(scan.labels) or list(range(1, m.count + 1)),
                       "marked": {n: len(f.get("marks", [])) for n, f in frames.items()},
                       "checked": {n: len(f.get("checked", [])) for n, f in frames.items()},
                       "repaired": [n for n, s in now.items() if m.is_repaired(n, s)],
                       # for the page to lay a quick picture out before the frame is developed, and to know a frame it has shown before
                       "sizes": {n: m.geometry(n, s)["size"] for n, s in now.items()},
                       "keys": {n: hashlib.sha1(str(scan.frame_key(n, s)).encode()).hexdigest()[:16] for n, s in now.items()},
                       "infrared": m.has_infrared()})
    if method == "GET" and parts == ["repair"]:
        job = dict(m.job)
        job["since"] = round(max(0.0, time.monotonic() - job.pop("at")), 2)  # in the step or the piece it is at
        return h.json(job)
    if method == "POST" and parts == ["stop"]:
        return h.json({"stopping": m.stop()})
    if len(parts) != 2:
        return h.json({"error": "not found"}, 404)
    what, n = parts[0], number(parts[1].split(".")[0])
    if n is None:
        return h.json({"error": "no such frame"}, 404)
    if method == "GET" and what == "frame":
        try:
            return h.send(m.frame(n, m.want(n)), "image/jpeg")
        except Overtaken as e:  # the page has left this frame: nothing was developed for it
            return h.json({"error": str(e)}, 409)
    if method == "GET" and what == "piece":  # piece/N.K.png: what piece K of the running repair of frame n put in
        k = parts[1].split(".")[1] if parts[1].count(".") == 2 else ""
        body = m.shared["crops"].get(int(k)) if k.isdigit() and m.job["what"] == "repair" and m.job["frame"] == n else None
        return h.send(body, "image/png") if body else h.json({"error": "no such piece"}, 404)
    if method == "GET" and what == "repaired":
        path = m.out / f"repaired-{n}.jpg"
        return h.send(path.read_bytes(), "image/jpeg") if path.exists() else h.json({"error": "not repaired yet"}, 404)
    if what == "infrared" and method in ("GET", "POST"):
        if not m.has_infrared():
            return h.json({"error": "this scan has no infrared picture"}, 404)
        if method == "POST":
            if not m.start("infrared", n):
                return h.json({"error": "a repair or a search is running"}, 409)
            return h.json({"started": n})
        of, found = m.redone.get(n, (None, None))
        if of != m.geometry(n):
            return h.json({"error": "nothing found yet"}, 404)
        return h.json({"marks": found})
    if method == "GET" and what == "marks":
        return h.json(m.kept(n))
    if method == "PUT" and what == "marks":
        m.put(n, h.body())  # marks of another cut of the frame go aside first (Marks.fresh)
        return h.json({"kept": len(m.entry(n).get("marks", []))})
    if method == "POST" and what == "repair":
        try:
            m.fit(n)
        except Misfit as e:
            return h.json({"error": str(e)}, 409)
        if not m.entry(n).get("marks"):
            return h.json({"error": "nothing is marked in this frame"}, 400)
        if not m.start("repair", n):
            return h.json({"error": "a repair or a search is running"}, 409)
        return h.json({"started": n})
    h.json({"error": "not found"}, 404)
