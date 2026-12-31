"""Dust and scratches of a frame: marked by hand in the Dust tab of the editor,
repaired, and the repair judged. The export of the editor puts
the same repair into the files it writes.

The frames are developed as the editor exports them now (the saved settings of
the scan with their detail work, mirrored and turned the same way) and kept in
<scan>/OptiScan data/dust-marks/ (app/system/scanfolder.py): frame-N.npy (16 bit), frame-N.jpg for the page, and
frame-N.json with the key of what the frame was developed from
(openscan.Scan.frame_key); with another key the frame is developed again.
Everything marked goes to marks.json there after every change:

    {"frames": {"1": {"size": [w, h], "mirror": true, "rotation": 0, "window": [x0, x1, y0, y1],
                      "marks": [{"kind": "dust", "r": 6, "points": [[x, y], ...]}],  # one found from infrared also "ir": true
                      "infrared": {"places": 722, "window": [x0, x1, y0, y1]},  # the infrared marks were put in for this cut (below)
                      "checked": [[x0, y0, x1, y1], ...],
                      "review": [{"box": [x0, y0, x1, y1], "verdict": "good"}],
                      "repaired": {"marks": 67, "idle": 3, "pixels": 12402, "frame": "<key>"}}},
     "aside": [{"frame": 1, ...}]}

in pixels of the exported frame; a mark is a dot (one point) or a stroke, `r`
is half its width. "checked" are the pieces of the frame that were looked through in Mark.

A mark of "kind": "object" is no dust but a large thing or fault to be taken out ("Remove object"), with "loop": true when its
points are a line drawn round it. All of it is replaced, after the dust (`take_out`), and the infrared never touches it.

The marks belong to the frame as it was when they were made: its size, the
side of the film, its turn and its window in the pass. Turned or seen from the
other side since, they are carried over exactly (`Marks.fit`). Cut anew, they
go with the film to the frame they lie in now, and those in no frame wait in
"aside" with "left": true until a frame reaches them (`Marks.follow`). A record
that says too little for that, or is found to be of another cut only later, no longer fits (`Misfit`): the page starts the
frame over and the old record goes to "aside" whole. A record whose window carries another number now (a frame
was taken out or put in on the Cut table) follows its window (`Marks.rehome`).

Repair needs onnxruntime and the LaMa model (Apache 2.0) at
local/models/lama_fp32.onnx, from huggingface.co/Carve/LaMa-ONNX, or the same model rewritten to run quicker,
lama_lean.onnx (packaging/lean_lama.py), which is taken when it is there. Under a
mark only what stands out from the film around it is replaced; the model
fills it from a piece of 512 pixels around, small places sixteen at a time (`together`), and grain as strong as next to it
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
is what lies in box K of the frame, 8 bit, for the page to show until the whole repair is there). What the model
gave for a piece is kept in fills-N.npz under a hash of the piece and of what was hidden in it (`remembered`):
the model gives the same for the same piece, so a repair after one more mark asks the model for the pieces that
changed and takes the others from there, value for value.

"All frames" of the page (POST repair without a number, `Marks.repair_all`) is the same job over every frame that has
something to repair (`waits`), one after another: the infrared marks are put in where nobody has opened the frame yet, then
the frame is repaired as by its own Repair. `job` has "queue" (the frames), "turn" (which of them is at work) and what became
of those before it: "repaired", "empty" (nothing to mark was found) and "failed" (with the reason; the others go on). Stop ends
the whole run, and what is repaired by then stays.
"""

from __future__ import annotations

import collections
import contextlib
import functools
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from app.scanning import scanner
from app.system import jsonfile, scanfolder
from optiscan.core import atomic, tiff
from optiscan.film import frames
from optiscan.picture import develop, infrared, negative, threads

KINDS = {"dust": 255, "scratch": 128, "object": 64}  # "object": a large thing to be taken out ("Remove object"), no dust: `take_out`
# The models: local/models in the repository; in the Mac application packaging/macos/build.sh puts them in its
# "models" (sys._MEIPASS: the application's own files).
MODELS = Path(getattr(sys, "_MEIPASS", "")) / "models" if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[2] / "local" / "models"
MODEL = MODELS / "lama_fp32.onnx"
LEAN = "lama_lean.onnx"  # beside MODEL: the same model made by packaging/lean_lama.py, taken in its place when it is there
SIDE = 512        # the piece the model sees
INNER = 64        # a place this near the side of a piece waits for a piece of its own
STANDS_OUT = 0.04  # of the scale: the least a pixel under a mark differs from the film around to be replaced
LONG = 32         # pixels: a mark longer than twice this is judged piece by piece, against what stands out this near
FAINT = 0.01      # ... and there down to this, where the film is even enough for a scratch so faint to be seen
SHARE = 0.3       # ... and of the most any pixel under that mark differs
DAMAGE = 4        # times what the film around differs (95 of 100 pixels): from there a dark place under an infrared mark is a damage
REPAIR = 3        # the version of the repair: another number, and the kept patches are made again
INFRARED = 2      # ... and of what is taken under an infrared mark: only the patches of frames with such marks are made again
OBJECT = 1        # ... and of how an object is taken out: only the patches of frames with one are made again
GEOMETRY = ("size", "mirror", "rotation", "window")  # of a frame, in its record: what the places of its marks hang on
DEVELOPING = 2    # frames developed at a time: the one wanted now beside one that was begun for a frame left since
FILLS = 2         # the version of fills-N.npz
EVEN = 2.0        # a place lies on even film while the level in a ring around it is uneven by at most this many times the grain; 0: every place goes to the model
WIDE = 32         # pixels: a place wider than this goes to the model whatever lies around it (nothing wider was measured)
DENSE = 2500      # pixels of a place up to which its membrane is solved outright
AHEAD = 8         # pieces the model is given before they are needed, while the grain of those before is made
TOGETHER = 4      # small places are given to the model this many a side in one picture, each with its own film around it; 1: never
STACK = 200000    # pixels of the boxes of one size that are worked on at once (in_stacks)
KEEP_EVERY = 10   # pieces the model filled between two writings of fills-N.npz while a repair runs (a writing takes about 10 ms)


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


def summed(a: np.ndarray, axis: int) -> np.ndarray:
    """np.cumsum along the first or the second axis, in place: value for value the same. Of a stack of boxes a line at a time,
    which is 3 to 5 times as quick as along each box by itself."""
    if a[0, 0].size < 24:
        return np.cumsum(a, axis, out=a)
    lines = a if axis == 0 else a.swapaxes(0, 1)
    for i in range(1, len(lines)):
        lines[i] += lines[i - 1]
    return a


def edged(a: np.ndarray, k: int, dtype) -> np.ndarray:
    """A picture with its sides repeated k + 1 pixels before and k after, as the sums of soft3() and count() want it."""
    return np.pad(a, ((k + 1, k), (k + 1, k), *((0, 0),) * (a.ndim - 2)), mode="edge").astype(dtype)


def soft3(a: np.ndarray, k: int) -> np.ndarray:
    """blur() of every channel of a picture (H, W, C) at once: the same sums in the same order for each. Also of a stack of
    boxes of one size (H, W, boxes) or (H, W, boxes, C)."""
    n = 2 * k + 1
    c = summed(summed(edged(a, k, np.float64), 0), 1)
    out = c[n:, n:] - c[:-n, n:]
    out -= c[n:, :-n]
    out += c[:-n, :-n]
    out /= n * n
    return out.astype(np.float32)


def count(m: np.ndarray, k: int) -> np.ndarray:
    """How many of the (2k+1)^2 pixels around each are set in the mask `m`, the sides repeated as blur() repeats them:
    whole numbers, so count > 0 is grow(m, k) and count / (2k+1)^2 is blur(m, k), without the sums in float64. Also of a
    stack of masks (H, W, boxes)."""
    n = 2 * k + 1
    c = summed(edged(m, k, np.int32), 0)
    c = summed(c[n:] - c[:-n], 1)
    return c[:, n:] - c[:, :-n]


# Thousands of small places in a frame are worked on in stacks: boxes of one size side by side in one array (H, W, boxes, C). numpy
# takes as long to begin as to do a box of 60 pixels, and lets the other threads work only in its loops (2026-12-25,
# issue 32: 17,700 marks took longer in 0.3.0 than before the even places were filled without the model).
def in_stacks(work, boxes: list):
    """(ids, work(ids)) for all `boxes`, each (y0, y1, x0, x1): `ids` are the numbers of boxes of one size, up to STACK pixels
    together. Made on the shared threads; a box larger than that by itself and one after another, for the memory."""
    sizes: dict = {}
    for i, (y0, y1, x0, x1) in enumerate(boxes):
        sizes.setdefault((y1 - y0, x1 - x0), []).append(i)
    small, large = [], []
    for (h, w), ids in sizes.items():
        n = max(1, STACK // (h * w))
        (small if h * w <= STACK else large).extend(ids[k:k + n] for k in range(0, len(ids), n))
    yield from zip(small, threads.in_order(work, small))
    for ids in large:
        yield ids, work(ids)


def stack(a: np.ndarray, boxes: list) -> np.ndarray:
    """The `boxes` of a picture or a mask, all of one size, as (H, W, boxes, ...)."""
    return np.stack([a[y0:y1, x0:x1] for y0, y1, x0, x1 in boxes], axis=2)


def missing_grain(tile: np.ndarray, got: np.ndarray, hidden: np.ndarray, now: np.ndarray) -> np.ndarray:
    """How strong the grain is that a fill still lacks, for every pixel and channel: the fine grain (a pixel less the
    mean of its 3x3) of the film next to the marked places, less that of what the fill gave (`got`, where `now`). Also for a
    stack of boxes."""
    ring = (count(hidden, 10) > 0) & ~(count(hidden, 2) > 0)
    area = (2 * 12 + 1) ** 2
    share = np.maximum((count(ring, 12) / area).astype(np.float32), 1e-3)
    filled = np.maximum((count(now, 12) / area).astype(np.float32), 1e-3)
    fine, gave = tile - soft3(tile, 1), got - soft3(got, 1)
    want = soft3(np.where(ring[..., None], fine ** 2, 0), 12) / share[..., None]
    have = soft3(np.where(now[..., None], gave ** 2, 0), 12) / filled[..., None]
    return np.sqrt(np.maximum(want - have, 0))


def grained(tile: np.ndarray, got: np.ndarray, hidden: np.ndarray, now: np.ndarray, noise: np.ndarray) -> np.ndarray:
    """A piece with what the fill gave (`got`) where `now`, and grain on it as uneven as the film next to the place,
    less what the fill gave already. `hidden`: all that is marked in the piece; `noise`: normal, changed in place."""
    noise -= soft3(noise, 1)
    noise /= noise.std()
    return np.where(now[..., None], got + noise * missing_grain(tile, got, hidden, now), tile)


# ---- places on even film: filled without the model ----
# Measured 2026-12-24 on 1519 places hidden on clean film of two real frames, the truth known: where the film around a place
# is even, the smoothest surface through its rim (a membrane) lies as near to the truth as what the model gives, or nearer,
# at every width up to 31 pixels and along strokes; the model wins only where there is picture under the place. What lies
# under a place is told by a ring around it (rank correlation 0.96). So only the places on picture go to the model: about half
# of the pieces of a 3600 dpi frame, and a piece of the model takes seconds.
def places(mask: np.ndarray) -> list:
    """The connected places of `mask` (8 neighbours), each as (lines, pixels) of its pixels."""
    ys, x0, x1, lab = infrared._runs(mask)
    if not len(ys):
        return []
    n = x1 - x0
    run = np.repeat(np.arange(len(ys)), n)
    px = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n) + x0[run]
    py, pl = ys[run], lab[run]
    order = np.argsort(pl, kind="stable")
    px, py = px[order], py[order]
    ends = np.cumsum(np.bincount(pl))
    return [(py[a:b], px[a:b]) for a, b in zip(np.concatenate([[0], ends[:-1]]), ends) if b > a]


def boxed(shape: tuple, ys: np.ndarray, xs: np.ndarray, pad: int) -> tuple:
    """The box of a place with `pad` pixels around it, inside a picture of `shape`: (y0, y1, x0, x1), and the place in it."""
    y0, y1 = max(0, int(ys.min()) - pad), min(shape[0], int(ys.max()) + pad + 1)
    x0, x1 = max(0, int(xs.min()) - pad), min(shape[1], int(xs.max()) + pad + 1)
    m = np.zeros((y1 - y0, x1 - x0), dtype=bool)
    m[ys - y0, xs - x0] = True
    return (y0, y1, x0, x1), m


def on_even_film(picture: np.ndarray, mask: np.ndarray, spots: list) -> np.ndarray:
    """Which of the places `spots` of `mask` lie on even film: the level around the place, smoothed over 5 pixels, is uneven by no
    more than EVEN times the fine grain there. Not a place wider than WIDE nor one with too little film around."""
    cut = [boxed(mask.shape, ys, xs, 12) for ys, xs in spots]
    boxes = [box for box, _ in cut]

    def judged(ids: list) -> list:
        tile, hid = stack(picture, [boxes[i] for i in ids]), stack(mask, [boxes[i] for i in ids])
        m = np.stack([cut[i][1] for i in ids], axis=2)
        free = ~(count(hid, 2) > 0)
        ring, around = (count(m, 6) > 0) & free, (count(m, 8) > 0) & free
        clear = (~hid).astype(np.float32)
        smooth = soft3(tile.mean(axis=3) * clear, 2) / np.maximum(soft3(clear, 2), 1e-6)
        fine = tile - soft3(tile, 1)
        wide = (count(m, WIDE // 2) == (WIDE + 1) ** 2).any(axis=(0, 1))
        few = ring.sum(axis=(0, 1)) < 8
        return [not wide[i] and not few[i]
                and float(smooth[..., i][ring[..., i]].std()) <= EVEN * max(float(np.sqrt((fine[:, :, i][around[..., i]] ** 2).mean())), 1e-6)
                for i in range(len(ids))]

    even = np.zeros(len(spots), dtype=bool)
    for ids, found in in_stacks(judged, boxes):
        even[ids] = found
    return even


def membrane(tile: np.ndarray, m: np.ndarray) -> np.ndarray | None:
    """The smoothest surface over the pixels `m` of a box, through the film next to them as it is (their 4 neighbours):
    the values of tile[m], or None when no film touches the place. Up to DENSE pixels the equations are solved outright,
    a larger place by conjugate gradients."""
    h, w = m.shape
    ys, xs = np.nonzero(m)
    n = len(ys)
    steps = ((0, 1), (0, -1), (1, 0), (-1, 0))
    if n <= DENSE:
        each = np.arange(n)
        number = np.full((h + 2) * (w + 2), -2)  # with a rim of -2: a neighbour outside the frame does not count
        number.reshape(h + 2, w + 2)[1:-1, 1:-1] = -1
        at = (ys + 1) * (w + 2) + xs + 1
        number[at] = each
        a, b, touched = np.zeros((n, n)), np.zeros((n, tile.shape[2])), False
        for dy, dx in steps:
            j = number[at + dy * (w + 2) + dx]
            inside, film = np.flatnonzero(j >= 0), np.flatnonzero(j == -1)
            a[each, each] += j > -2
            a[inside, j[inside]] = -1
            b[film] += tile[ys[film] + dy, xs[film] + dx]
            touched = touched or len(film) > 0
        return np.linalg.solve(a, b).astype(np.float32) if touched else None

    def moved(v, dy, dx):
        out = np.zeros_like(v)
        out[max(-dy, 0):h + min(-dy, 0), max(-dx, 0):w + min(-dx, 0)] = v[max(dy, 0):h + min(dy, 0), max(dx, 0):w + min(dx, 0)]
        return out

    inside = m.astype(np.float64)[..., None]
    film = np.where(m[..., None], 0, tile).astype(np.float64)
    near = sum(moved(np.ones((h, w, 1)), dy, dx) for dy, dx in steps)
    b = sum(moved(film, dy, dx) for dy, dx in steps) * inside
    if not (sum(moved(1 - inside, dy, dx) for dy, dx in steps) * inside).any():
        return None
    times = lambda u: (near * u - sum(moved(u, dy, dx) for dy, dx in steps)) * inside  # noqa: E731
    u = np.zeros_like(b)
    r = b.copy()
    d, rr, least = r.copy(), float((r * r).sum()), 1e-10 * max(float((b * b).sum()), 1e-30)
    for _ in range(4000):
        ad = times(d)
        step = rr / max(float((d * ad).sum()), 1e-30)
        u += step * d
        r -= step * ad
        was, rr = rr, float((r * r).sum())
        if rr < least:
            break
        d = r + (rr / was) * d
    return u[m].astype(np.float32)


def layers(a: np.ndarray) -> list:
    """A picture in three layers of its grain: the pixels against their 3x3, clumps of 3 to 7 pixels, of 7 to 15."""
    one, three, seven = soft3(a, 1), soft3(a, 3), soft3(a, 7)
    return [a - one, one - three, three - seven]


def film_grain(picture: np.ndarray, mask: np.ndarray, side: int = 64, share: float = 0.05):
    """How the grain of this film is made up, measured on the evenest patches of the frame that hold nothing marked: how
    strong its clumps of 3 to 7 and of 7 to 15 pixels are against the pixel grain, and how the three colours go together in
    the fine layer and in the clumps. As what film_noise() takes; None for a frame with too few even patches."""
    h, w = picture.shape[:2]
    level = picture.mean(axis=2)
    small = level[:h // 4 * 4, :w // 4 * 4].reshape(h // 4, 4, w // 4, 4).mean(axis=(1, 3))  # the level without its grain
    found = []
    for y in range(16, h - side - 16, side):
        for x in range(16, w - side - 16, side):
            if mask[y - 4:y + side + 4, x - 4:x + side + 4].any():
                continue
            patch = picture[y:y + side, x:x + side]
            if patch.min() < 0.03 or patch.max() > 0.97:
                continue
            found.append((float(small[y // 4:(y + side) // 4, x // 4:(x + side) // 4].std()), y, x))
    if len(found) < 12:
        return None
    found = sorted(found)[:max(12, int(len(found) * share))]
    power, fine, clumps = np.zeros(3), np.zeros((3, 3)), np.zeros((3, 3))
    for _, y, x in found:
        a, b, c = (v[16:-16, 16:-16] for v in layers(picture[y - 16:y + side + 16, x - 16:x + side + 16]))
        power += [(a ** 2).mean(), (b ** 2).mean(), ((c - c.mean(axis=(0, 1))) ** 2).mean()]
        fine += np.corrcoef(a.reshape(-1, 3).T)
        clumps += np.corrcoef(b.reshape(-1, 3).T)
    if not power[0] > 0 or not np.isfinite(fine).all() or not np.isfinite(clumps).all():
        return None

    def root(c):  # a factor of the colours' correlation, also of one that is all ones (black and white film)
        values, vectors = np.linalg.eigh(c / len(found))
        return (vectors * np.sqrt(np.clip(values, 0, None))).astype(np.float32)

    roots = [root(fine), root(clumps), root(clumps)]
    # how much of each layer to draw: found once on a large field, so that every place gets the same mixture
    rng = np.random.default_rng(0)
    parts = [layers(rng.normal(size=(256, 256, 3)).astype(np.float32) @ roots[j].T)[j] for j in range(3)]
    scale = [float(v.std()) for v in parts]
    if min(scale) <= 0:
        return None
    parts = [v / k for v, k in zip(parts, scale)]
    held = np.array([[float((layers(parts[j])[i] ** 2).mean()) for j in range(3)] for i in range(3)])  # layer i of part j
    try:
        much = np.sqrt(np.clip(np.linalg.solve(held, np.array([1.0, power[1] / power[0], power[2] / power[0]])), 0, None))
    except np.linalg.LinAlgError:
        return None
    mixed = sum(k * v for k, v in zip(much, parts))
    unit = np.sqrt((layers(mixed)[0] ** 2).mean(axis=(0, 1)))  # the fine layer of the mixture is 1 in every colour
    if not np.isfinite(unit).all() or unit.min() <= 0:
        return None
    return roots, [float(k / j) for k, j in zip(much, scale)], unit.astype(np.float32)


def film_noise(shape: tuple, rngs: list, grain) -> np.ndarray:
    """Noise for boxes of one `shape` (h, w), one for each of `rngs`, as (h, w, boxes, 3), made up as the film's grain is
    (film_grain), its fine layer of strength 1 in every colour; without a measure of the film (None): white noise less its 3x3
    mean, as on what the model fills."""
    edge = 8  # the layers are means over up to 15 pixels: drawn wider and cut, the sides of the box are as the middle

    def drawn(root=None):
        some = (rng.normal(size=(shape[0] + 2 * edge, shape[1] + 2 * edge, 3)).astype(np.float32) for rng in rngs)
        return np.stack([a if root is None else a @ root for a in some], axis=2)

    if grain is None:
        noise = drawn()
        noise -= soft3(noise, 1)
        noise /= np.array([np.ascontiguousarray(noise[:, :, i]).std() for i in range(len(rngs))], dtype=np.float32)[:, None]
        return noise[edge:-edge, edge:-edge]
    roots, much, unit = grain
    noise = 0
    for j, k in enumerate(much):  # layers() of each, only the one that is wanted
        a = drawn(roots[j].T)
        noise = noise + k * ((soft3(a, (0, 1, 3)[j]) if j else a) - soft3(a, (1, 3, 7)[j]))
    return (noise / unit)[edge:-edge, edge:-edge]


def fill_even(picture: np.ndarray, mask: np.ndarray, seed: int = 0) -> tuple:
    """The places of `mask` that lie on even film: a membrane through the film at the rim of each, and on it grain made up
    as this film's is, as strong as next to the place. Returns the mask of the places left for the model, which is known
    soon, and what fills the even ones in place, which takes most of the time and may run while the model works; None when
    there are none. Every place is judged and filled from the film as it was, and its grain is drawn from its own place:
    the order does not matter, and a place comes out the same whatever else is marked in the frame."""
    spots = places(mask)
    even = [spot for spot, lies in zip(spots, on_even_film(picture, mask, spots)) if lies]
    if not even:
        return mask, None
    rest = mask.copy()
    for ys, xs in even:
        rest[ys, xs] = False

    def finish() -> None:
        grain, cut = film_grain(picture, mask), [boxed(mask.shape, ys, xs, 24) for ys, xs in even]
        boxes = [box for box, _ in cut]

        def filled(ids: list) -> list:
            tile, hidden = stack(picture, [boxes[i] for i in ids]), stack(mask, [boxes[i] for i in ids])
            now, got = np.stack([cut[i][1] for i in ids], axis=2), tile.copy()
            for k in range(len(ids)):  # there is film beside every one of them (on_even_film): membrane() finds a surface
                got[:, :, k][now[..., k]] = membrane(tile[:, :, k], now[..., k])
            noise = film_noise(now.shape[:2], [np.random.default_rng([seed, int(ys.min()), int(xs.min()), len(ys)]) for ys, xs in (even[i] for i in ids)], grain)
            made = got + noise * missing_grain(tile, got, hidden, now)
            return [made[:, :, k][now[..., k]] for k in range(len(ids))]

        for ids, values in list(in_stacks(filled, boxes)):  # written when all are made: none saw the fill of another
            for i, v in zip(ids, values):
                picture[even[i][0], even[i][1]] = v

    return rest, finish


def brushed(m: dict, x0: int, y0: int, w: int, h: int) -> np.ndarray:
    """The pixels under one mark, in a window of the frame."""
    picture = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(picture)
    r, points = m["r"], [(x - x0, y - y0) for x, y in m["points"]]
    if m.get("loop") and len(points) > 2:  # a line drawn round an object: closed, and all that is inside
        points.append(points[0])
        draw.polygon(points, fill=255)
    if len(points) > 1:
        draw.line(points, fill=255, width=max(1, round(2 * r)))
    for x, y in points:
        draw.ellipse((x - r, y - r, x + r, y + r), fill=255)
    return np.asarray(picture) > 0


def damage(off: np.ndarray, brush: np.ndarray, clear: np.ndarray, stroke: bool) -> bool:
    """Whether what stands out under an infrared mark on the side dust does not lie on (`off`, turned so that it is above 0)
    is a hole or a scratch in the emulsion, which lets more light through: on film so even that nothing of the picture comes
    near it, and whole under the brush, where a line or an edge of the picture runs on over its rim. (A stroke follows a
    scratch and may end before it does.) By the strength alone, 0.08 of the scale, 169 places of nine frames of two owners
    were taken, nearly all of them picture; by this 18, every one a damage (issue 39, 2026-12-26)."""
    most = float(off[brush].max())
    if most < STANDS_OUT or not clear.any() or most < DAMAGE * float(np.quantile(np.abs(off[clear]), 0.95)):
        return False
    rim = brush & (count(~brush, 1) > 0)
    return stroke or not rim.any() or float(off[rim].max()) <= most / 2


def idle(marks: list, rows: np.ndarray, cols: np.ndarray) -> int:
    """How many of the infrared marks the repair changed nothing under; `rows`, `cols`: the pixels it replaced."""
    mask = np.zeros((int(rows.max()) + 1, int(cols.max()) + 1) if len(rows) else (0, 0), dtype=bool)
    mask[rows, cols] = True
    n = 0
    for m in marks:
        if m.get("ir"):
            xs, ys, r = [p[0] for p in m["points"]], [p[1] for p in m["points"]], int(m["r"]) + 2
            x0, y0 = max(0, int(min(xs)) - r), max(0, int(min(ys)) - r)
            part = mask[y0:int(max(ys)) + r + 1, x0:int(max(xs)) + r + 1] if max(xs) + r >= 0 and max(ys) + r >= 0 else mask[:0]
            n += not (part.any() and (part & brushed(m, x0, y0, part.shape[1], part.shape[0])).any())
    return n


def defects(picture: np.ndarray, marks: list, positive: bool = False) -> np.ndarray:
    """What to replace: under each mark, the pixels that stand out from the film next to the mark.
    A mark made by hand: lighter or darker, whichever differs most there, and the whole brush when nothing stands out
    (a person pointed at the place). A mark from the infrared picture ("ir"): only on the side dust lies on, lighter in
    the picture of a negative and darker in a slide (`positive`), because what the infrared saw holds light back; a
    dark bar of the picture under the same brush is not taken for it. Where nothing stands out on that side, the other
    is taken for a damage of the emulsion only (`damage`); else the infrared saw something the picture does not show,
    and the picture stays as it is."""
    h, w = picture.shape[:2]
    mask = np.zeros((h, w), dtype=bool)
    under, boxes = [], []
    for m in marks:
        xs, ys = [p[0] for p in m["points"]], [p[1] for p in m["points"]]
        pad = int(m["r"]) + 24
        x0, x1 = max(0, int(min(xs)) - pad), min(w, int(max(xs)) + pad + 1)
        y0, y1 = max(0, int(min(ys)) - pad), min(h, int(max(ys)) + pad + 1)
        if x1 - x0 < 3 or y1 - y0 < 3:
            continue
        under.append((m, max(max(xs) - min(xs), max(ys) - min(ys)) > 2 * LONG))
        boxes.append((y0, y1, x0, x1))

    def found(ids: list) -> np.ndarray:
        """What is to be replaced in the boxes `ids`, all of one size: (H, W, boxes)."""
        some, n = [boxes[i] for i in ids], len(ids)
        brush = np.stack([brushed(under[i][0], x0, y0, x1 - x0, y1 - y0) for i, (y0, y1, x0, x1) in zip(ids, some)], axis=2)
        level = soft3(stack(picture, some).mean(axis=3), 1)
        near = count(brush, 2) > 0
        clear = (~near).astype(np.float32)
        weight = soft3(clear, 10)
        around = soft3(level * clear, 10) / np.maximum(weight, 1e-6)
        core = np.zeros_like(brush)
        for i in range(n):
            (m, long), b, heavy = under[ids[i]], brush[..., i], weight[..., i] > 0.05
            if not b.any():
                continue
            if not heavy.all():  # too little clear film near: the middle of what is clear in the box
                free = clear[..., i] > 0
                around[..., i][~heavy] = np.median(level[..., i][free]) if free.any() else np.median(level[..., i])
            off = level[..., i] - around[..., i]
            inside = off[b]
            if positive if m.get("ir") else -inside.min() > inside.max():  # darker than the film around: turn it over
                off, inside = -off, -inside
            if m.get("ir") and inside.max() < STANDS_OUT and damage(-off, b, clear[..., i] > 0, len(m["points"]) > 1):
                off, inside = -off, -inside
            least = max(STANDS_OUT, SHARE * float(inside.max()))
            if long:
                # a scratch is strong over one part of the picture and faint over another: one threshold for all of it left the
                # faint parts standing (issue 5, 2026-12-23: a quarter to a third of a scratch along the film was replaced)
                strongest = infrared._dilate(np.where(b, off, 0).astype(np.float32), LONG)
                # (no clear film near the middle of a wide brush: the sums of blur leave a hair less than nothing there)
                grain = np.sqrt(np.maximum(blur(off * off * clear[..., i], 10), 0) / np.maximum(weight[..., i], 1e-6))
                least = np.maximum(np.clip(3 * grain, FAINT, STANDS_OUT), SHARE * strongest)
            core[..., i] = b & (off > least)
            if not m.get("ir") and not core[..., i].any():
                core[..., i] = b
        return (count(core, 2) > 0) & near

    for ids, out in in_stacks(found, boxes):
        for i, k in enumerate(ids):
            y0, y1, x0, x1 = boxes[k]
            mask[y0:y1, x0:x1] |= out[..., i]
    return mask


# ---- the repair: one for the Dust page and for the export ----
_lama = None  # the session of the model, one for the process
_lama_chip = None  # whether it was loaded for the graphics chip or, by the person's choice, for the processor
_lama_used = 0.0  # when it was last asked (time.monotonic)
LAMA_RESTS = 600  # seconds without a repair after which the model is let go: it takes 1 GB, and 2.5 s to load again
LAMA_WAITS = 20   # ... when memory is short, or an export has ended since
_lama_done = False  # an export has ended since it was last asked (lama_done)
PIECES_REST = 60  # seconds after a repair for which the pictures of its pieces are kept for the page
_lama_lock = threading.Lock()
DIRECTML = "DmlExecutionProvider"  # the graphics chip on Windows, with the package onnxruntime-directml
_directml_lock = threading.Lock()  # it takes one run at a time, and two folders may be repaired at once


def model_file() -> Path:
    """The model the repair takes: the rewritten one where it is there (the same values within 0.002 of 255), else MODEL."""
    lean = MODEL.with_name(LEAN)
    return lean if lean.exists() else MODEL


def graphics_chip(onnxruntime, path: Path) -> str | None:
    """What onnxruntime calls the graphics chip that the model at `path` can run on in this computer; None: only the processor."""
    if path.name != LEAN:
        return None
    chip = "CoreMLExecutionProvider" if sys.platform == "darwin" and platform.machine() == "arm64" else DIRECTML if sys.platform == "win32" else None
    return chip if chip in onnxruntime.get_available_providers() else None


def graphics_offered() -> bool:
    """Whether Settings has anything to switch: a graphics chip the repair can use."""
    try:
        import onnxruntime
    except ImportError:
        return False
    return graphics_chip(onnxruntime, model_file()) is not None


def graphics_chosen() -> bool:
    """Settings › General, "Use the graphics card" ("graphics" in editor.json): on unless it was switched off."""
    return jsonfile.read(scanner.SCANS / scanner.PREFS_FILE).get("graphics") is not False


def session_of(onnxruntime, path: Path, graphics: bool = True):
    """The model on the graphics chip of a Mac with an Apple chip or of a Windows computer (DirectML), else, and when that
    cannot be had or `graphics` is off, on the processor. Only the rewritten model: of the original CoreML takes a part only and gives other
    values, and DirectML fails on it. Measured 2026-12-25: on an M3 0.56 s a piece on the graphics chip, 2.8 s on the
    processor, 4 s the original; on a Ryzen with a Radeon 890M 0.18 s, 0.84 s and 1.4 s."""
    chip = graphics_chip(onnxruntime, path) if graphics else None
    if chip == "CoreMLExecutionProvider":
        try:
            return onnxruntime.InferenceSession(str(path), providers=[
                ("CoreMLExecutionProvider", {"ModelFormat": "MLProgram", "MLComputeUnits": "CPUAndGPU", "RequireStaticInputShapes": "1"}),
                "CPUExecutionProvider"])
        except Exception:
            pass
        finally:
            # onnxruntime writes 380 MB for CoreML into the folder for temporary files and removes it with the session, which
            # the application never lets go (it ends by os._exit). Once loaded, or refused, nothing reads it again.
            for left in Path(tempfile.gettempdir()).glob(f"onnxruntime-*-{os.getpid()}-*"):
                shutil.rmtree(left, ignore_errors=True)
    if chip == DIRECTML:
        options = onnxruntime.SessionOptions()
        options.enable_mem_pattern = False  # DirectML asks for both
        options.execution_mode = onnxruntime.ExecutionMode.ORT_SEQUENTIAL
        try:
            return onnxruntime.InferenceSession(str(path), options, providers=[
                (DIRECTML, {"performance_preference": "high_performance"}), "CPUExecutionProvider"])  # of two chips the faster
        except Exception as e:
            print(f"The dust repair runs on the processor: DirectML does not take the model ({e})", file=sys.stderr)
    return onnxruntime.InferenceSession(str(path), providers=["CPUExecutionProvider"])


def without_directml(failed):
    """The model on the processor, for a repair whose session `failed` on the graphics chip, and for those after it until the
    model is let go (let_lama_go): then the chip is asked again."""
    global _lama
    import onnxruntime
    with _lama_lock:
        if _lama is None or _lama is failed:  # else another repair has been here already
            _lama = onnxruntime.InferenceSession(str(model_file()), providers=["CPUExecutionProvider"])
        return _lama


def lama():
    """The LaMa model as a fill: (piece, hidden) -> the piece filled, 0..1. The model is loaded at the first call and
    stays for the next repairs (let_lama_go), unless the graphics chip was switched on or off since. NotRepaired when the model or onnxruntime is not there."""
    global _lama, _lama_chip, _lama_used, _lama_done
    graphics = graphics_chosen()
    with _lama_lock:
        if _lama is not None and _lama_chip not in (None, graphics):
            _lama = None
        if _lama is None:
            path = model_file()
            if not path.exists():
                raise NotRepaired(f"no model at {MODEL} (lama_fp32.onnx of huggingface.co/Carve/LaMa-ONNX)")
            try:
                import onnxruntime
            except ImportError:
                raise NotRepaired("onnxruntime is not installed") from None
            try:
                _lama, _lama_chip = session_of(onnxruntime, path, graphics), graphics
            except Exception as e:
                raise NotRepaired(f"the model at {path} cannot be loaded: {e}") from None
        session = _lama
        _lama_used, _lama_done = time.monotonic(), False

    def fill(tile: np.ndarray, hidden: np.ndarray) -> np.ndarray:
        global _lama_used
        nonlocal session
        _lama_used = time.monotonic()
        asked = {"image": tile.transpose(2, 0, 1)[None], "mask": hidden[None, None].astype(np.float32)}
        if DIRECTML in session.get_providers():
            try:
                with _directml_lock:
                    got = session.run(None, asked)[0][0]
                if not np.isfinite(got).all():
                    raise ValueError("it gave no numbers")
                return got.transpose(1, 2, 0) / 255
            except Exception as e:  # its driver was changed or reset, or its memory is full: the piece is asked again
                print(f"The dust repair goes on on the processor: DirectML failed ({e})", file=sys.stderr)
                session = without_directml(session)
        return session.run(None, asked)[0][0].transpose(1, 2, 0) / 255

    return fill


def pieces(mask: np.ndarray):
    """The pieces the repair goes through for what `mask` marks, in their order: (y0, x0, now, left) for each, a
    piece of SIDE pixels a side from (y0, x0), `now` what is filled in it this time and `left` how many pixels
    wait after it. Nothing of this hangs on the picture, so the pieces can be counted before the model is asked."""
    side, room = SIDE, INNER
    h, w = mask.shape
    left = mask.copy()
    rows = left.any(axis=1)  # the lines that still hold something: only those of the piece just done are looked at again
    count = int(np.count_nonzero(left))
    y = 0
    while count:
        y += int(np.argmax(rows[y:]))  # nothing is left above the line found last
        x = int(np.argmax(left[y]))
        y0, x0 = min(max(y - 96, 0), max(h - side, 0)), min(max(x - side // 2, 0), max(w - side, 0))
        here = (slice(y0, y0 + side), slice(x0, x0 + side))
        inner = np.zeros((side, side), dtype=bool)  # room around what is filled, except at the side of the frame
        inner[(room if y0 else 0):(side - room if y0 + side < h else side), (room if x0 else 0):(side - room if x0 + side < w else side)] = True
        now = left[here] & inner
        now[y - y0, x - x0] = True  # so that every piece gets something done
        left[here] &= ~now
        rows[y0:y0 + side] = left[y0:y0 + side].any(axis=1)
        count -= int(np.count_nonzero(now))
        yield y0, x0, now, count


def lama_done() -> None:
    """An export has ended: the frames are out, and the model does not stay for as long as between two repairs."""
    global _lama_done
    _lama_done = True


def let_pieces_go() -> bool:
    """The pictures of the pieces of a repair that ended PIECES_REST seconds ago; whether there were any."""
    with _open_lock:
        rested = [m for m in (_open or {}).values() if m.shared["crops"] and not m.job["running"] and time.monotonic() - m.job["at"] > PIECES_REST]
    for m in rested:
        m.shared["crops"] = {}
    return bool(rested)


def let_lama_go(short: bool = False) -> bool:
    """The model taken out of memory when no repair has asked it for LAMA_RESTS seconds, or LAMA_WAITS while memory is `short`
    and after an export; whether it was. The next repair loads it again."""
    global _lama
    with _lama_lock:
        if _lama is None or time.monotonic() - _lama_used < (LAMA_WAITS if short or _lama_done else LAMA_RESTS):
            return False
        _lama = None
        return True


def together(mask: np.ndarray) -> tuple[list, np.ndarray]:
    """The small places of `mask` in lots of up to TOGETHER x TOGETHER, each lot for one picture of the model, and the mask of
    what is left for pieces(). No lots where the pieces alone are as few: places that lie close together share a piece anyway.
    tsaijack's idea (issue 32). Measured 2026-12-25 on 388 places on picture detail, the truth known: as near to it as
    a piece for each (7.1 against 7.3 of 255 at 1800 dpi, 6.8 against 7.0 at 3600)."""
    lot = TOGETHER ** 2
    most = SIDE // TOGETHER // 3  # so that there is film as wide as the place on every side of it
    small = [(ys, xs) for ys, xs in places(mask) if max(np.ptp(ys), np.ptp(xs)) < most] if TOGETHER > 1 else []
    rest = mask.copy()
    for ys, xs in small:
        rest[ys, xs] = False
    lots = [small[k:k + lot] for k in range(0, len(small), lot)]
    number = lambda m: sum(1 for _ in pieces(m))  # noqa: E731
    return (lots, rest) if lots and len(lots) + number(rest) < number(mask) else ([], mask)


def side_by_side(picture: np.ndarray, mask: np.ndarray, lot: list) -> tuple:
    """The places of one lot of together(), each in a square of film around it, the squares side by side in one picture for
    the model: the picture, what is hidden in it, and for each square where it lies in the frame and where in the picture.
    A lot that is not full is laid out again and again until the picture is."""
    c = SIDE // TOGETHER
    sheet, hidden = np.zeros((SIDE, SIDE, 3), dtype=np.float32), np.zeros((SIDE, SIDE), dtype=bool)
    squares = []
    for q in range(TOGETHER ** 2):
        ys, xs = lot[q % len(lot)]
        y0 = min(max((int(ys.min()) + int(ys.max())) // 2 - c // 2, 0), picture.shape[0] - c)
        x0 = min(max((int(xs.min()) + int(xs.max())) // 2 - c // 2, 0), picture.shape[1] - c)
        here = (slice(y0, y0 + c), slice(x0, x0 + c))
        there = (slice(q // TOGETHER * c, (q // TOGETHER + 1) * c), slice(q % TOGETHER * c, (q % TOGETHER + 1) * c))
        sheet[there], hidden[there] = picture[here], mask[here]
        squares.append((here, there))
    return sheet, hidden, squares


def in_turn(fill, jobs, ahead: int):
    """(job, what the fill gave) for each of `jobs`, in their order. A job begins with the piece and what is hidden in it, or
    None and None when there is nothing to ask. With `ahead` the fill works on a thread of its own and is given up to so
    many jobs more than the one handed out; without, a piece is read from the frame only when all before it are done.
    To be closed: what was not begun is then dropped, and what was is waited for."""
    if not ahead:
        for job in jobs:
            yield job, None if job[0] is None else fill(job[0], job[1])
        return
    queue = collections.deque()
    with ThreadPoolExecutor(1) as pool:
        try:
            jobs = iter(jobs)
            while True:
                while len(queue) <= ahead and (job := next(jobs, None)) is not None:
                    queue.append((job, None if job[0] is None else pool.submit(fill, job[0].copy(), job[1])))
                if not queue:
                    return
                job, got = queue.popleft()
                yield job, None if got is None else got.result()
        finally:
            for _, got in queue:
                if got is not None:
                    got.cancel()


def grain_from(folder: Path, n: int) -> int:
    """What the dust repair draws the grain of frame n from: its number in the scan, and in one made of a TIFF Pack the number it
    had where it was packed, so that the places repaired come out the same."""
    came = jsonfile.read(folder / "scan.json").get("pack")
    kept = came.get("grain_from") if isinstance(came, dict) else None
    return kept if n == 1 and isinstance(kept, int) and not isinstance(kept, bool) and kept >= 0 else n


def repair_picture(picture: np.ndarray, marks: list, fill, seed: int = 0, progress=None, piece=None, positive: bool = False, ahead: int = 0) -> np.ndarray:
    """Replaces in place, in a float32 sRGB picture 0..1 (H, W, 3), what stands out under the marks; returns the
    mask of what was replaced. The places on even film are filled without the model (fill_even). For the others
    `fill(piece, hidden)` gives a piece of SIDE pixels a side with its hidden pixels filled (`lama()`, or a stand-in;
    hidden is all that is marked in the piece, the places on even film too, so the model sees the film as it was);
    grain as uneven as the film next to the place is put on top, drawn from `seed`.
    The replaced pixels may lie a little outside 0..1. `progress(done, total)`, in pixels, is called after every
    piece; when it raises, the work ends there: nothing was written anywhere but into `picture`.
    `piece(k, of, box, part)`, when given, is called before the first piece (k = 0, no box) and after piece k of
    `of`: `box` [x0, y0, x1, y1] is where it filled something and `part` the picture there as it is now. For a piece
    of small places put together (together()) it is called once for each of them, with the same k.
    `ahead`: how many pieces the fill may be given before they are needed (in_turn): the same picture sooner, for a fill
    that does not look at the hidden pixels, which may still be the dust then where they would be filled already.
    `positive`: the film is a slide (defects). NotRepaired for a frame smaller than a piece.
    The marks of objects ("object") come after all the others, on the repaired picture, so that no speck is sown into what
    fills them: each is a piece of its own to `piece` and to `progress`."""
    side = SIDE
    h, w = picture.shape[:2]
    if h < side or w < side:
        raise NotRepaired(f"the frame is {w} x {h} pixels, smaller than the piece of {side} the model takes")
    things, spots = objects_of([m for m in marks if m.get("object")], (h, w))
    if things.mean() > 1 / 3:
        raise NotRepaired("more than a third of the frame is painted over to be removed: too much to fill from the rest")
    mask = defects(picture, [m for m in marks if not m.get("object")], positive)
    later = sum(len(ys) for ys, _ in spots)  # pixels of the objects, filled after everything else
    total = int(mask.sum()) + later
    rng = np.random.default_rng(seed)
    rest, even = fill_even(picture, mask, seed) if EVEN > 0 else (mask, None)  # what is left for the model
    lots, large = together(rest)
    of = len(lots) + sum(1 for _ in pieces(large)) + len(spots) if piece else 0
    if piece:
        piece(0, of, None, None)

    # Each job: the piece, what is hidden in it, and what puts the fill of it into the picture. That returns the boxes it
    # filled and is called in the order of the jobs, so the grain is drawn in one order whenever the model was asked.
    def grain_on(here, got, now):
        tile = picture[here]
        picture[here] = grained(tile, np.where(now[..., None], got, tile), mask[here], now, rng.normal(size=tile.shape).astype(np.float32))

    def lot_in(lot, squares, got):
        boxes = []
        for (ys, xs), (here, there) in zip(lot, squares):
            now = np.zeros((SIDE // TOGETHER,) * 2, dtype=bool)
            now[ys - here[0].start, xs - here[1].start] = True
            grain_on(here, got[there], now)
            boxes.append([int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1])
        return boxes

    def piece_in(here, now, got):
        grain_on(here, got, now)
        ys, xs = np.flatnonzero(now.any(axis=1)), np.flatnonzero(now.any(axis=0))
        y0, x0 = here[0].start, here[1].start
        return [[x0 + int(xs[0]), y0 + int(ys[0]), x0 + int(xs[-1]) + 1, y0 + int(ys[-1]) + 1]]

    def jobs():
        waiting = int(rest.sum()) + later  # pixels still to be filled after a job
        if even:
            yield None, None, lambda _: even(), waiting
        for lot in lots:
            sheet, hidden, squares = side_by_side(picture, mask, lot)
            waiting -= sum(len(ys) for ys, _ in lot)
            yield sheet, hidden, functools.partial(lot_in, lot, squares), waiting
        for y0, x0, now, left in pieces(large):
            here = (slice(y0, y0 + side), slice(x0, x0 + side))
            yield picture[here], mask[here], functools.partial(piece_in, here, now), left + later

    k = 0
    with contextlib.closing(in_turn(fill, jobs(), ahead)) as done:
        for (tile, _, put_in, waiting), got in done:
            boxes = put_in(got)
            if progress:
                progress(total - waiting, total)
            if tile is None:
                continue
            k += 1
            for box in boxes if piece else ():
                piece(k, of, box, picture[box[1]:box[3], box[0]:box[2]])

    def go_on():  # between two pieces of one object: Stop is heard there too
        if progress:
            progress(total - later, total)

    for ys, xs in spots:
        box = (int(ys.min()), int(ys.max()) + 1, int(xs.min()), int(xs.max()) + 1)
        brush = np.zeros((box[1] - box[0], box[3] - box[2]), dtype=bool)
        brush[ys - box[0], xs - box[2]] = True
        (y0, y1, x0, x1), put = take_out(picture, brush, things, box, fill, seed, go_on)
        mask[y0:y1, x0:x1] |= put
        things[ys, xs] = False
        later -= len(ys)
        k += 1
        if progress:
            progress(total - later, total)
        if piece:
            piece(k, of, [x0, y0, x1, y1], picture[y0:y1, x0:x1])
    return mask


# ---- a large thing taken out ("Remove object") ----
# What is painted is replaced whole: nothing is asked of what stands out in it (defects). The model sees SIDE pixels and leaves mud or the edges of
# its pieces in a hole wider than about a quarter of them, so the place is filled in a reduced picture, at the least by 2, and what the
# reduction took (the grain, the fine detail) is laid back from the clear film round it. Tried 2026-12-30 on four frames of another scanner
# (a Frontier SP-500) with holes of 220 to 3200 pixels, not yet on those of an OpticFilm.
def resized(a: np.ndarray, w: int, h: int, how=Image.BOX, box=None) -> np.ndarray:
    """A float32 picture (H, W, C) in another size, a channel at a time; `box` (x0, y0, x1, y1): of that part of it only."""
    return np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(a[..., c])).resize((w, h), how, box)) for c in range(a.shape[2])], -1)


def thickness(m: np.ndarray) -> int:
    """The side of the largest square that lies in the mask."""
    c = np.pad(np.cumsum(np.cumsum(m, 0, dtype=np.int32), 1), ((1, 0), (1, 0)))
    lo, hi = 1, min(m.shape)
    while lo < hi:
        k = (lo + hi + 1) // 2
        lo, hi = (k, hi) if ((c[k:, k:] - c[:-k, k:] - c[k:, :-k] + c[:-k, :-k]) == k * k).any() else (lo, k - 1)
    return lo


def levelled(film: np.ndarray, got: np.ndarray, hidden: np.ndarray, most: float = 0.02) -> np.ndarray:
    """What the model gave for the hidden pixels, brought to the level of the film at their rim: on a clear sky it is off by one to three levels of
    255, which shows the shape of the hole. The step is measured in cells of 8 pixels and spread as a membrane; one that is more than twice `most` is an
    edge of the picture, not an error, and left."""
    c, (h, w) = 8, hidden.shape
    rows, cols, inside = h // c, w // c, hidden[..., None]
    cells = lambda v: v[:rows * c, :cols * c].reshape(rows, c, cols, c, -1).mean((1, 3))  # noqa: E731
    mean = lambda a, share: soft3(cells(a), 2) / np.maximum(soft3(share, 2), 1e-6)  # noqa: E731
    n = cells(inside.astype(np.float32))
    hole = n[..., 0] > 0
    step = mean(np.where(inside, 0, film), 1 - n) - mean(np.where(inside, got, 0), n)
    step = np.where(np.abs(step).max(-1, keepdims=True) > 2 * most, 0, np.clip(step, -most, most))
    rim = (count(hole, 1) > 0) & ~hole
    tile = np.where(rim[..., None], step, 0).astype(np.float32)
    spread = membrane(tile, hole) if hole.any() else None
    if spread is None:
        return got
    tile[hole] = spread
    return np.where(inside, got + resized(tile, w, h, Image.BILINEAR), got)


def filled_small(small: np.ndarray, hidden: np.ndarray, fill, go_on) -> np.ndarray:
    """The reduced picture with its hidden pixels filled, piece by piece; each piece sees what those before it gave."""
    h, w = hidden.shape
    pad = ((0, max(0, SIDE - h)), (0, max(0, SIDE - w)))  # narrower than a piece: mirrored, the hole too, or the thing itself would stand in the mirror
    out, left = np.pad(small, (*pad, (0, 0)), mode="symmetric"), np.pad(hidden, pad, mode="symmetric")
    for y0, x0, now, _ in list(pieces(left)):
        here = (slice(y0, y0 + SIDE), slice(x0, x0 + SIDE))
        hid = left[here].copy()
        got = levelled(out[here], fill(np.where(hid[..., None], 0, out[here]).astype(np.float32), hid), hid)
        out[here] = np.where(now[..., None], got, out[here])
        left[here] &= ~now
        go_on()
    return out[:h, :w]


def detail(film: np.ndarray, low: np.ndarray, hidden: np.ndarray, rng) -> np.ndarray:
    """What the reduced picture `low` lacks in the hidden pixels, taken from the clear film in blocks of 32 pixels that overlap by half: for each the
    detail of a place whose reduced picture is much like its own, one of the four most alike among 6000. So the grain is the film's own."""
    b, q, few = 32, 4, 4
    h, w = hidden.shape
    lack = film - low
    c = np.pad(np.cumsum(np.cumsum(hidden, 0, dtype=np.int32), 1), ((1, 0), (1, 0)))
    held = lambda y, x: c[y + b, x + b] - c[y, x + b] - c[y + b, x] + c[y, x]  # noqa: E731
    grid = lambda n: np.unique(np.append(np.arange(0, n - b + 1, b // 2), n - b))  # noqa: E731
    ty, tx = (v.ravel() for v in np.meshgrid(grid(h), grid(w), indexing="ij"))
    wanted = held(ty, tx) > 0
    ty, tx = ty[wanted], tx[wanted]
    sy, sx = rng.integers(0, h - b + 1, 60000), rng.integers(0, w - b + 1, 60000)
    clear = held(sy, sx) == 0
    sy, sx = sy[clear][:6000], sx[clear][:6000]
    if len(sy) < few:  # no clear film near: the fill alone
        return np.zeros_like(film)
    blocks = np.stack([lack[y:y + b, x:x + b] for y, x in zip(sy, sx)])
    grey = np.abs(blocks.mean(-1)).reshape(len(sy), -1)
    clean = grey.max(1) <= 7 * np.sqrt((grey ** 2).mean(1))  # a speck of dust is no detail to be sown over the place
    if clean.sum() >= few:
        sy, sx, blocks = sy[clean], sx[clean], blocks[clean]
    small, at = resized(low, w // q, h // q), np.arange(b // q)
    seen = lambda y, x: small[np.minimum((y // q)[:, None, None] + at[:, None], h // q - 1),  # noqa: E731
                              np.minimum((x // q)[:, None, None] + at, w // q - 1)].reshape(len(y), -1)
    want, have, pick = seen(ty, tx), seen(sy, sx), []
    power = (have ** 2).sum(1)
    for i in range(0, len(ty), 512):
        near = np.argpartition(power - 2 * want[i:i + 512] @ have.T, few - 1, axis=1)[:, :few]
        pick.append(near[np.arange(len(near)), rng.integers(0, few, len(near))])
    window = np.sin(np.pi * (np.arange(b) + 0.5) / b)
    window = np.outer(window, window).astype(np.float32)[..., None]
    out, total = np.zeros_like(film), np.zeros((h, w, 1), np.float32)
    for y, x, k in zip(ty, tx, np.concatenate(pick)):
        out[y:y + b, x:x + b] += blocks[k] * window
        total[y:y + b, x:x + b] += window ** 2
    out /= np.sqrt(np.maximum(total, 1e-6))  # as strong as the film's: blocks that are not alike add up by their squares
    return out


def take_out(picture: np.ndarray, brush: np.ndarray, waiting: np.ndarray, box: tuple, fill, seed: int, go_on=lambda: None) -> tuple:
    """Fills one object in place, in a float32 picture 0..1: `brush`, its pixels in `box` (y0, y1, x0, x1); `waiting`: all the objects of the frame
    not filled yet, this one with them (no fill is to be made of another of them). Returns the box and the mask of what was replaced: the brush and a narrow rim, over which the fill runs into the film."""
    H, W = waiting.shape
    y0, y1, x0, x1 = box
    thick = thickness(brush)
    # reduced so far that the hole is a quarter of a piece across, or the whole of it lies in one piece
    f = max(2.0, min(max(brush.shape) / (SIDE * 5 / 8), thick / (SIDE / 4)))
    rim = int(np.ceil(2 * f)) + 2
    a = int(SIDE / 2 * f) + rim  # the film round it that the model sees
    a0, a1, b0, b1 = max(0, y0 - a), min(H, y1 + a), max(0, x0 - a), min(W, x1 + a)
    wide = count(waiting[a0:a1, b0:b1], rim) > 0
    h, w = wide.shape
    sh, sw = max(8, round(h / f)), max(8, round(w / f))
    hidden = resized(wide[..., None].astype(np.float32), sw, sh)[..., 0] > 0  # hidden whole where any of it is
    small = filled_small(resized(picture[a0:a1, b0:b1], sw, sh), hidden, fill, go_on)
    # at full size, of the place and the clear film near it only
    g = min(max(SIDE // 2, thick), SIDE)
    c0, c1, d0, d1 = max(a0, y0 - g), min(a1, y1 + g), max(b0, x0 - g), min(b1, x1 + g)
    here = (slice(c0, c1), slice(d0, d1))
    part = (slice(c0 - a0, c1 - a0), slice(d0 - b0, d1 - b0))
    low = resized(small, d1 - d0, c1 - c0, Image.BICUBIC, ((d0 - b0) * sw / w, (c0 - a0) * sh / h, (d1 - b0) * sw / w, (c1 - a0) * sh / h))
    own = np.zeros(low.shape[:2], dtype=bool)
    own[y0 - c0:y1 - c0, x0 - d0:x1 - d0] = brush
    low += detail(picture[here], low, wide[part], np.random.default_rng([seed, y0, x0]))
    share = np.clip(2 * blur(own.astype(np.float32), rim // 2), 0, 1)
    share[own] = 1
    mask = share > 0
    share = share[mask][:, None]
    picture[here][mask] = picture[here][mask] * (1 - share) + low[mask] * share
    return (c0, c1, d0, d1), mask


def objects_of(marks: list, shape: tuple) -> tuple:
    """What the marks of objects cover in a frame of `shape` (H, W), and its connected places, each as (lines, pixels): strokes that touch are one object."""
    mask = np.zeros(shape, dtype=bool)
    for m in marks:
        xs, ys, r = [p[0] for p in m["points"]], [p[1] for p in m["points"]], int(m["r"]) + 2
        x0, x1 = max(0, int(min(xs)) - r), min(shape[1], int(max(xs)) + r + 1)
        y0, y1 = max(0, int(min(ys)) - r), min(shape[0], int(max(ys)) + r + 1)
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1] |= brushed(m, x0, y0, x1 - x0, y1 - y0)
    return mask, places(mask)


def infrared_marks(shapes: list, window, dpi: int, width: int, mirror: bool, rotation: int) -> list:
    """Defects found in the infrared of a frame window (infrared.shapes: points as [pixel, line] from the window's
    first pixel and line) as marks of the frame as it is exported: mirrored, turned, in its pixels. One point: a
    Dust dot. A line of points: a Scratch stroke (the brush of the page along a hair). No piece is called looked
    through ("checked"): nobody did."""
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


def named(m: dict) -> str:
    """A short name of a mark as the repair takes it (Marks.to_repair): the record of a repair says by it which marks it was made of."""
    return hashlib.sha1(json.dumps([m["r"], m["points"], bool(m.get("ir")), bool(m.get("object")), bool(m.get("loop"))]).encode()).hexdigest()[:12]


def reaches(m: dict, box) -> bool:
    """Whether mark `m` reaches into `box` [x0, y0, x1, y1], as the Dust page counts it to a piece (touches in dust.html)."""
    (x0, y0, x1, y1), r = box, m["r"]
    if m.get("loop"):  # what lies inside the line counts too
        xs, ys = zip(*m["points"])
        return min(xs) < x1 and max(xs) > x0 and min(ys) < y1 and max(ys) > y0
    return any(x0 - r < x < x1 + r and y0 - r < y < y1 + r for x, y in m["points"])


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


def shared(m: dict, within) -> tuple[list, list]:
    """The points of a mark as `parted` gives them. An object is never cut: a piece of the line round it would mean another place. It goes
    whole to the side its middle lies on."""
    if m.get("kind") != "object":
        return parted(m["points"], within)
    xs, ys = [p[0] for p in m["points"]], [p[1] for p in m["points"]]
    return ([m["points"]], []) if within((min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2) else ([], [m["points"]])


IDLE = {"step": "", "pieces": 0, "of": 0, "boxes": [], "at": 0.0, "piece_s": None}  # of a job that has not said more yet
ALONE = {"queue": [], "turn": 0, "repaired": [], "empty": [], "failed": []}  # of a job of one frame; of all frames: see the module's docstring


class Marks:
    def __init__(self, scan, earlier: "Marks | None" = None):
        """`scan`: a scan the editor has open and loaded (openscan.Scan). `earlier`: the Marks of a scan the editor made
        of the same folder before (marks_of): the record, the locks and the job are theirs, one for the folder, so
        what a repair that still runs on the earlier scan saves is the record the page works on."""
        self.scan = scan
        self.dir = scan.dir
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
        self.job = {"what": "repair", "frame": 0, "running": False, "done": 0, "total": 0, "error": None, "box": None, **IDLE, **ALONE}  # never another dict: shared
        # of the folder: the Marks of the scan made last (a scan keeps its own Marks itself, marks_of), the frame the page
        # asked for last (`want`) and what the pieces of the running repair put in (`crops`: piece -> PNG)
        self.shared = {"latest": self, "wanted": None, "crops": {}}
        try:
            self.data = json.loads(self.file.read_text())
            if not (isinstance(self.data, dict) and isinstance(self.data.get("frames", {}), dict)
                    and all(isinstance(e, dict) for e in self.data.get("frames", {}).values())
                    and isinstance(self.data.get("aside", []), list) and all(isinstance(e, dict) for e in self.data.get("aside", []))):
                raise ValueError("not a record of marks")
        except FileNotFoundError:  # another OSError goes on: marks that are there but could not be read would be written over
            self.data = {"frames": {}}
        except ValueError:  # a damaged file, or one that is not a record of marks: keep it aside, not overwritten by the next save
            try:
                self.file.replace(self.file.with_name("marks.json.bak"))
            except OSError:
                pass
            self.data = {"frames": {}}
        self.rehome()

    @property
    def out(self) -> Path:
        return scanfolder.dust(self.dir)  # asked for each time, as Scan.cache

    @property
    def file(self) -> Path:
        return self.out / scanfolder.MARKS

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
        e["marks"] = [{**m, "points": run} for m in e.get("marks", []) for run in shared(m, old)[1]]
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
                    here, there = shared(m, within)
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
        return self.scan.look(self.scan.settings(n), n)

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
            self.out.mkdir(parents=True, exist_ok=True)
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
            made_of = (self.entry(n).get("repaired") or {}).get("each")
            marks = [m for m in self.to_repair(n) if made_of is None or named(m) in made_of]  # some of them: a repair piece by piece
            sign = lambda frame: self.signed(frame, marks)  # noqa: E731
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
                    done["frame"], done["of"] = key, sign(key)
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
        self.out.mkdir(parents=True, exist_ok=True)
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

    def is_current(self, n: int, s: dict) -> bool:
        """Whether the repair of frame n (`is_repaired`) is of the marks of now: "of" is their key; a record from before it
        was kept: the kept patch says."""
        done = self.entry(n)["repaired"]  # of some of the marks (a repair piece by piece): "of" is the key of those, not of all
        return done["of"] == self.patch_key(n, s)[1] if "of" in done else self.kept_patch(n, s) is not None

    def waits(self, n: int, s: dict | None = None) -> bool:
        """Whether "All frames" has something to do in frame n: marks that are not repaired as they are now, or an
        infrared picture nobody has looked through yet."""
        s = self.settings(n) if s is None else s
        if self.infrared_due(n, s):
            return True
        return self.marked(n) and not (self.is_repaired(n, s) and self.is_current(n, s))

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
        done = e.get("repaired") if self.is_repaired(n, s) else None
        if done:
            out, of = done.get("objects", []), set(done.get("each", []))
            done = {**{k: v for k, v in done.items() if k != "each"}, "current": self.is_current(n, s),
                    **({"which": [i for i, m in enumerate(self.to_repair(n)) if named(m) in of]} if of else {}),  # the marks of now it was made of
                    "removed": [i for i, m in enumerate(e.get("marks", [])) if m["kind"] == "object" and [m["r"], m["points"], bool(m.get("loop"))] in out]}
        return {"marks": e.get("marks", []), "checked": e.get("checked", []), "review": e.get("review", []), "repaired": done, **note}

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
        # the second look, for the small dust that is pale in the infrared: a scan coarser than 1800 does not show such specks
        faint = (dpi / frames.DPI, self.scan.width / frames.WIDTH) if dpi >= 1800 else None
        mask = self.scan.with_pass(lambda _, data: infrared.window_mask(data, ir, window, frames.shift(dpi), faint=faint, **levels))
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

    def infrared_due(self, n: int, s: dict | None = None) -> bool:
        """Whether the infrared marks are still to be put in for frame n as it is cut now (`infrared_once`)."""
        return not (self.infrared_done(n, s) or getattr(self.scan, "bw", False) or not self.has_infrared() or not self.infrared_on())

    def infrared_once(self, n: int, s: dict | None = None) -> int | None:
        """Puts the infrared marks into the record of frame n if that was never done for the frame as it is cut
        now, and returns how many; None when there is nothing to do: done for this cut before (whatever the person
        has made of the marks since), no infrared picture, switched off in the settings, or black and white film
        (silver is as dark in infrared as dust; see the module's docstring). A record of another cut that has marks
        goes to "aside" (`fresh`)."""
        if not self.infrared_due(n, s):  # asked before the lock: the marks of a frame that is being developed do not wait for it
            return None
        with self.making(n):
            if not self.infrared_due(n, s):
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
            r, points = float(m.get("r", 4)), [[float(x), float(y)] for x, y in m["points"]]
            if not all(abs(v) < 1e7 for v in (r, *(v for q in points for v in q))):  # NaN and Infinity too
                raise ValueError("a mark with a number that is no place in a frame")
            out = {"kind": m["kind"], "r": round(min(200.0, max(0.5, r)), 1), "points": [[round(x, 1), round(y, 1)] for x, y in points]}
            if m.get("ir"):
                out["ir"] = True
            if m["kind"] == "object" and m.get("loop"):  # a line drawn round it: what lies inside is meant too
                out["loop"] = True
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
            if body.get("redone"):
                # "Redo from infrared", as the page kept it: the search of this cut. Without the note the marks a person
                # rubbed out afterwards came back with the next opening, when Infrared capture was off at the time of the
                # Redo (or the film black and white) and was switched on later.
                entry["infrared"] = {"places": sum(1 for m in marks if m.get("ir")), "window": now["window"]}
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
    def start(self, what: str, n: int, queue: list | None = None, box: list | None = None) -> bool:
        """`queue`: the frames of "All frames", n the first of them. `box`: the piece of the frame that is repaired alone."""
        with self.lock:
            if self.job["running"]:
                return False
            self.job.update({"what": what, "frame": n, "running": True, "done": 0, "total": 0, "error": None, **IDLE, **ALONE, "queue": queue or [], "box": box, "stop": False, "stopped": False, "at": time.monotonic()})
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

    def start_repair(self, n: int, box: list | None = None) -> bool:
        return self.start("repair", n, box=box)

    def in_piece(self, n: int, box: list) -> set:
        """The names of the marks a repair of the piece `box` of frame n is made of: those that reach into it, and those the
        repair the frame has now was made of, so that the pieces repaired before stay so. Empty when nothing is marked in the piece."""
        marks = self.to_repair(n)
        here = {named(m) for m in marks if reaches(m, box)}
        if not here or not self.is_repaired(n):
            return here
        done = self.entry(n)["repaired"]
        before = done["each"] if "each" in done else [named(m) for m in marks] if self.is_current(n, self.settings(n)) else []
        return here | set(before) & {named(m) for m in marks}

    def start_all(self) -> bool | None:
        """Repair of every frame that waits for one, in their order. None when none does, False when a job runs."""
        queue = [n for n in range(1, self.count + 1) if self.waits(n)]
        return self.start("repair", queue[0], queue) if queue else None

    def _run(self, what: str, n: int) -> None:
        import traceback
        began = time.monotonic()
        try:
            if self.job["queue"]:
                self.repair_all(self.job["queue"])
            elif what == "repair":
                self.repair(n, self.job["box"])
            else:
                self.infrared_redo(n)
        except Stopped:  # as it was before; what the model gave so far is in fills-N.npz for the next Repair
            self.job["stopped"] = True
        except Exception as e:  # shown by the page
            traceback.print_exc()
            self.job["error"] = f"{type(e).__name__}: {e}"
        said = self.ended(what, n)
        self.job["running"] = False
        scanner.notify_end(scanner.SCANS, time.monotonic() - began, said)

    def ended(self, what: str, n: int) -> str:
        """What the system's notification says of the repair that has just ended; "" of one the person stopped, and of a new
        look at the infrared. All frames in one go are told once."""
        job, m = self.job, self.shared["latest"]
        if what != "repair" or job.get("stopped"):
            return ""
        if job["error"]:
            return f"The dust repair failed: {job['error']}"
        if not job.get("queue"):
            return f"Dust repair done: frame {m.label(n)}."
        done, failed = len(job["repaired"]), [str(m.label(f["frame"])) for f in job["failed"]]
        return (f"Dust repair done: {done} frame{'' if done == 1 else 's'}."
                + (f" Not repaired: frame{'' if len(failed) == 1 else 's'} {', '.join(failed)}." if failed else ""))

    def step(self, name: str) -> None:
        """What the running job is at, for the page."""
        self.job["step"], self.job["at"] = name, time.monotonic()

    # ---- the repair ----
    def patch_key(self, n: int, s: dict, only: set | None = None) -> tuple[list, str]:
        """The marks of frame n and the key a patch of them is kept under (patch-N.npz). `only`: of these marks (`named`)."""
        marks = [m for m in self.to_repair(n) if only is None or named(m) in only]
        return marks, self.signed(self.scan.frame_key(n, s), marks)

    def to_repair(self, n: int) -> list:
        """The marks of frame n as the repair takes them: the half width, the points, "ir" of one from the infrared, "object" of a
        thing to be taken out and "loop" where a line was drawn round it."""
        with self.lock:
            return [{"r": m["r"], "points": [list(p) for p in m["points"]], **({"ir": True} if m.get("ir") else {}),
                     **({"object": True, "loop": bool(m.get("loop"))} if m["kind"] == "object" else {})} for m in self.entry(n).get("marks", [])]

    @staticmethod
    def things(marks: list) -> list:
        """The objects among `marks` (to_repair), as the record of a repair names those it took out: they stay out of the picture
        of the page while other marks are made after it (`kept`, "removed")."""
        return [[m["r"], m["points"], m["loop"]] for m in marks if m.get("object")]

    @staticmethod
    def signed(frame: str, marks: list) -> str:
        """The key of the patch of `marks` (to_repair) in a frame developed under the key `frame`."""
        return hashlib.sha1(json.dumps([REPAIR, frame, [[m["r"], m["points"], INFRARED if m.get("ir") else False, *([[OBJECT, m["loop"]]] if m.get("object") else [])] for m in marks]]).encode()).hexdigest()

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
        it had not come to; so does the writing every KEEP_EVERY pieces while the repair runs."""
        path = self.out / f"fills-{n}.npz"
        about = json.dumps([FILLS, REPAIR, SIDE, [(at := model_file().stat()).st_size, at.st_mtime_ns] if self.fill is None else None])
        old, used, asked = {}, {}, [0]
        try:
            with np.load(path) as kept:
                if str(kept["about"]) == about:
                    old = {k: kept[k] for k in kept.files if k != "about"}
        except Exception:  # none yet, of another model or version, or damaged: the fill is asked
            pass

        def with_memory(tile: np.ndarray, hidden: np.ndarray) -> np.ndarray:
            # The model never sees what is hidden (the same answer, value for value, whatever lies there), so its pixels are
            # no part of the key: a place repaired a moment ago does not make the pieces around it new ones. A stand-in
            # fill may read them, and is keyed by the whole piece.
            seen = np.where(hidden[..., None], 0, tile) if self.fill is None else tile
            key = "f" + hashlib.sha1(np.ascontiguousarray(seen).tobytes() + np.packbits(hidden).tobytes()).hexdigest()
            got = used.get(key, old.get(key))
            if got is None or got.shape != (int(hidden.sum()), tile.shape[2]):
                out = fill(tile, hidden)
                used[key] = np.ascontiguousarray(out[hidden])
                asked[0] += 1
                if asked[0] % KEEP_EVERY == 0:  # an editor closed in the middle, or a fault at one piece, costs these few again and not all
                    keep(True)
                return out
            used[key] = got
            out = tile.astype(got.dtype)
            out[hidden] = got
            return out

        def keep(stopped: bool = False) -> None:
            try:
                self.out.mkdir(parents=True, exist_ok=True)
                with atomic.writing(path) as f:
                    np.savez(f, about=np.array(about), **({**old, **used} if stopped else used))
            except OSError:  # no memory then: the next repair asks the fill for every piece
                pass

        return with_memory, keep

    def patch(self, n: int, s: dict, frame, progress=None, piece=None, step=None, waiting=None, only: set | None = None) -> dict | None:
        """What the repair replaces in frame n developed with the settings `s`: {"rows", "cols": the places,
        "words": their 16-bit sRGB values, "marks": how many marks, "idle": how many of the
        infrared ones changed nothing, "made": whether it was made just now, "key": the key it is kept under}; None when
        nothing is marked. Kept in patch-N.npz under a key of the frame, the marks and REPAIR: asked for again, it is
        read back, and neither the model nor `frame` is touched. `frame()` gives the frame developed with `s`, 16 bit,
        sRGB, mirrored and turned; it is called only when the repair has to be made. `progress(done, total)` as in
        repair_picture, and so is `piece`. `step(name)` is told what is begun: "model" (it is loaded), "mending".
        `waiting()` is called again and again while the repair of another frame runs, and may raise. `only`: a patch of these
        marks (`named`) and no others, the pieces repaired so far; the export asks for all of them and makes the rest.
        Misfit when the marks are of another cut; NotRepaired when the repair cannot be made."""
        path = self.out / f"patch-{n}.npz"

        def kept_one(marks, key):
            try:
                with np.load(path) as kept:
                    if str(kept["key"]) == key:
                        rows, cols = kept["rows"], kept["cols"]
                        return {"rows": rows, "cols": cols, "words": kept["words"], "marks": len(marks), "idle": idle(marks, rows, cols), "made": False, "key": key,
                                "objects": self.things(marks), "each": [named(m) for m in marks]}
            except Exception:  # missing, cut short or damaged: made again
                return None

        # A kept patch is given at once: an export of repaired frames does not stand still while another frame is repaired
        # (the file is written whole or not at all, and the preview reads it without the lock too).
        self.fit(n, s)
        marks, key = self.patch_key(n, s, only)
        if not marks:
            return None
        if (got := kept_one(marks, key)) is not None:
            return got
        while not self.mending.acquire(timeout=0.1):
            waiting and waiting()
        try:
            self.fit(n, s)
            marks, key = self.patch_key(n, s, only)
            if not marks:
                return None
            if (got := kept_one(marks, key)) is not None:  # made meanwhile, by the repair this one waited for
                return got
            taken = None
            if (self.out / f"carried-{n}.npy").exists():
                # carried from the scan before (joins.carry_repair) and never looked at in Dust: the export asks first. Taken
                # when the frame is the very same picture (adopt), so the model is not asked for what it gave already.
                taken = frame()
                with self.making(n):
                    self.adopt(n, self.scan.frame_key(n, s), np.ascontiguousarray(taken))
                if (got := kept_one(marks, key)) is not None:
                    return got
            step and step("model")
            fill, keep = self.fill or lama(), None
            if self.fill is None if self.remember is None else self.remember:
                fill, keep = self.remembered(n, fill)
            picture = (frame() if taken is None else taken).astype(np.float32)
            del taken
            picture /= 65535
            step and step("mending")
            try:
                mask = repair_picture(picture, marks, fill, grain_from(self.dir, n), progress, piece, bool(getattr(self.scan, "positive", False)),
                                      AHEAD if self.fill is None else 0)
            except Stopped:
                keep and keep(True)
                raise
            keep and keep(only is not None)  # after a piece the fills of the others are kept too
            rows, cols = np.nonzero(mask)
            words = np.round(np.clip(picture[rows, cols], 0, 1) * 65535).astype("<u2")
            del picture
            self.out.mkdir(parents=True, exist_ok=True)
            with atomic.writing(path) as f:
                np.savez(f, key=np.array(key), rows=rows.astype(np.int32), cols=cols.astype(np.int32), words=words)
            return {"rows": rows, "cols": cols, "words": words, "marks": len(marks), "idle": idle(marks, rows, cols), "made": True, "key": key, "objects": self.things(marks), "each": [named(m) for m in marks]}
        finally:
            self.mending.release()

    def mend(self, n: int, s: dict, words: np.ndarray, space: str | None, frame, progress=None, waiting=None) -> bool:
        """Puts the repair of frame n into `words`, in place: the frame developed with `s` as it is about to be
        written, 16 bit, mirrored and turned, burned into `space` ("prophoto", else sRGB). False when nothing is
        marked. `frame`, `progress` and `waiting` as in `patch`, which also says what is raised."""
        p = self.patch(n, s, frame, progress, waiting=waiting)
        if p is None:
            return False
        words[p["rows"], p["cols"]] = develop.reburned(p["words"], space)
        return True

    def repair(self, n: int, box: list | None = None) -> None:
        """The Repair of the page: the frame as it is developed now with its patch laid in, as repaired-N.tif and
        repaired-N.jpg. `box`: of the marks in this piece of the frame, beside those repaired before (`in_piece`).
        `job` says what it is at ("step": developing, model, mending, writing) and how far, piece by piece."""
        s = self.settings(n)
        only = self.in_piece(n, box) if box else None
        if box and not only:
            raise NotRepaired("nothing is marked in this piece")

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
                self.shared["crops"][len(self.job["boxes"]) + 1] = develop.page_picture(develop.to_8bit(np.round(np.clip(part, 0, 1) * 65535).astype("<u2")), "PNG", compress_level=1)
                self.job["boxes"] = self.job["boxes"] + [box]
                self.job["piece_s"] = round((now - began[0]) / k, 2)
            self.job["pieces"], self.job["of"], self.job["at"] = k, of, now

        def same() -> None:
            # The editor may have opened the folder again meanwhile, with another cut: this is the repair of the frame
            # as it was, and record n may be that of another frame now.
            now = self.shared["latest"].scan.windows
            if n > len(now) or [int(v) for v in now[n - 1]] != [int(v) for v in self.scan.windows[n - 1]]:
                raise NotRepaired(f"frame {self.label(n)} was cut anew while it was repaired: press Repair again")

        p = self.patch(n, s, lambda: words, progress, piece, step, self.go_on, only)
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
            entry["repaired"] = {"marks": p["marks"], "idle": p["idle"], "pixels": int(len(p["rows"])), "frame": self.scan.frame_key(n, s), "of": p["key"], "each": p["each"],
                                 **({"objects": p["objects"]} if p["objects"] else {})}
            entry["review"] = [v for v in entry.get("review", []) if v["verdict"] == "good"]  # what was bad is to be looked at again
            self.save()

    def repair_all(self, queue: list) -> None:
        """The job of "All frames": the frames of `queue` one after another. A frame that cannot be repaired is noted with
        its reason and the next one begun; without the model nothing is, and the job ends there. The editor may open the
        folder again meanwhile: a frame is known by its window, and the scan made last is the one that is repaired."""
        window = lambda w: tuple(int(v) for v in w)  # noqa: E731
        windows, ready = [window(self.scan.windows[n - 1]) for n in queue], False
        for turn, (n, at) in enumerate(zip(queue, windows)):
            self.go_on()
            m = self.shared["latest"]
            now = [window(w) for w in m.scan.windows]
            if at not in now:
                self.job["failed"] = self.job["failed"] + [{"frame": n, "why": "it was cut anew meanwhile"}]
                continue
            n = n if n <= len(now) and now[n - 1] == at else now.index(at) + 1
            with self.lock:
                self.shared["crops"] = {}
                self.job.update({"frame": n, "turn": turn, "done": 0, "total": 0, **IDLE, "at": time.monotonic()})
            try:
                if m.infrared_due(n):
                    m.step("infrared")
                    m.infrared_once(n)
                    m.go_on()
                if not m.marked(n):
                    self.job["empty"] = self.job["empty"] + [n]
                    continue
            except Stopped:
                raise
            except Exception as e:
                self.job["failed"] = self.job["failed"] + [{"frame": n, "why": f"its infrared picture could not be read ({type(e).__name__}: {e})"}]
                continue
            if not ready:  # before a frame is developed for it: without the model it would be the same with every frame
                m.step("model")
                m.fill or lama()
                ready = True
            try:
                m.repair(n)
            except Stopped:
                raise
            except Exception as e:
                self.job["failed"] = self.job["failed"] + [{"frame": n, "why": str(e) or type(e).__name__}]
            else:
                self.job["repaired"] = self.job["repaired"] + [n]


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


def repairing(folder: Path | None = None) -> bool:
    """Whether a dust job runs, or a patch is being filled, on the scan in `folder` or on any."""
    with _open_lock:
        return any(m.job["running"] or m.mending.locked() for key, m in (_open or {}).items() if folder is None or key == Path(folder).resolve())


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
        return h.json({"name": m.dir.name, "preview": scan.only_preview, "frames": m.count, "labels": list(scan.labels) or list(range(1, m.count + 1)),
                       "marked": {n: len(f.get("marks", [])) for n, f in frames.items()},
                       "checked": {n: len(f.get("checked", [])) for n, f in frames.items()},
                       "repaired": [n for n, s in now.items() if m.is_repaired(n, s)],
                       "waiting": [n for n, s in now.items() if m.waits(n, s)],  # what "All frames" would go through
                       # for the page to lay a quick picture out before the frame is developed, and to know a frame it has shown before
                       "sizes": {n: m.geometry(n, s)["size"] for n, s in now.items()},
                       "keys": {n: hashlib.sha1(str(scan.frame_key(n, s)).encode()).hexdigest()[:16] for n, s in now.items()},
                       "infrared": m.has_infrared(),
                       "aside": [p.relative_to(scan.dir).as_posix() for p in scanfolder.aside(scan.dir)]})  # marks painted in an earlier version, not these
    if method == "GET" and parts == ["repair"]:
        job = dict(m.job)
        job["since"] = round(max(0.0, time.monotonic() - job.pop("at")), 2)  # in the step or the piece it is at
        return h.json(job)
    if method == "POST" and parts == ["repair"]:
        started = m.start_all()
        if started is None:
            return h.json({"error": "nothing is left to repair: every marked frame is repaired already"}, 400)
        return h.json({"started": m.job["queue"]} if started else {"error": "a repair or a search is running"}, 200 if started else 409)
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
        return h.json({"kept": len(m.entry(n).get("marks", [])), "waits": m.waits(n)})
    if method == "POST" and what == "repair":
        try:
            m.fit(n)
        except Misfit as e:
            return h.json({"error": str(e)}, 409)
        if not m.entry(n).get("marks"):
            return h.json({"error": "nothing is marked in this frame"}, 400)
        box = (h.body() or {}).get("box")  # one piece of the frame
        if box is not None:
            try:
                box = [float(v) for v in box]
                fits = len(box) == 4 and all(abs(v) < 1e7 for v in box)
            except (TypeError, ValueError):
                fits = False
            if not fits:
                return h.json({"error": "a piece is [x0, y0, x1, y1]"}, 400)
            if not m.in_piece(n, box):
                return h.json({"error": "nothing is marked in this piece"}, 400)
        if not m.start_repair(n, box):
            return h.json({"error": "a repair or a search is running"}, 409)
        return h.json({"started": n})
    h.json({"error": "not found"}, 404)
