"""The driver the editor calls for an OpticFilm 8200i (07b3:1825) and its sister the 8300i (07b3:181f): the editor's calls
over optiscan/plustek/model8200i/driver8200i.py, and a frame put together from what a scan of it gives.

They are not a 135: the holder is pushed by hand to the frame and a carriage moves inside, so there is no load, no
eject, no strip and no run of frames. The editor's Station asks for two things (`by_hand`): `prepare` at Connect, then
`frame(dpi, ...)` for each frame the holder is pushed to. The preview is a frame at 600 dpi, which an 8300i's is made to
from a pass at 1200 (Profile.preview_dpi). Every step goes
through driver8200i.Run: its gate (models.step_allowed, the trial steps "8200i-start", "8300i-scan" and so on), its state
checks, its log in the usbtrace format, its stops. What the two models have of their own is their profile
(of8200i.Profile, `ByHand.of`): the functions here take it last, an 8200i's when it is not given.

A pass of the 8200i is RGB, 16 bit, (last - first) x dpi / 7200 pixels a line. Its three colour rows of the sensor
read the same place of the film `rows_apart(dpi)` lines apart: red row i is green row i + k, blue row i is green row
i - k (k = 24 x dpi / 7200; on one owner's VueScan passes at 600, 1200 and 3600, issue 15, and another owner's own at
600 to 7200, issue 16; an 8300i's at 1200 and 3600, issue 2). At 7200 the even pixels of the sensor read it `comb` lines
after the odd ones besides. `aligned` lays them over each other; the frame then has `lines_lost` lines fewer than the pass.
`as_pass` turns the frame into what the editor reads as a 135's pass (lines along the frame's long side, 3600 dpi
across in 5184 pixels).

Written 2026-12-20 at the author's word, the 8300i 2026-12-22. What of it has run with a scanner: docs/plan.md, 5.3.
"""

from __future__ import annotations

import json
import tempfile
import time
from pathlib import Path

import numpy as np
import usb.core

from optiscan.film import frames, meter
from optiscan.plustek import models
from optiscan.plustek.driver import DiskFull, Driver, Refused, Stopped
from optiscan.plustek.model135i.of135i import Refused as RunRefused, Stopped as RunStopped

from . import driver8200i as d8, of8200i as m

PREVIEW_DPI = 600
FRAME_DPIS = (1200, 3600, 7200)  # what the Station offers of itself; a driver's own are ByHand.frame_dpis
# Recorded on an 8200i (usb-20261220-171525-ladder.log) and not offered: a stored pass has 3600 dpi across, and the editor
# makes a pixel of a picture from a whole number of its pixels (frames.picture_steps), which 2400 does not give.
NOT_KEPT = {2400: "2400 dpi: the editor cannot keep a frame at 2400. Scan at 1800 or 3600."}
# the driver's stages as the editor names them: "ready" is a scanner the next frame can be scanned from
STAGES = {"not started": "cold", "ready": "ready", "away": "away", "moving": "moving"}
SWITCH = "Switch the scanner off for 30 s, on, then Connect."
AWAY = f"The carriage is not at home. {SWITCH}"
# After two to five minutes without use an 8200i goes to sleep: its light turns orange and it leaves the USB (issue 15,
# 2026-12-22). A button on it wakes it; what the start had set is lost then, and Connect starts it again.
ASLEEP = "If its light is orange, the scanner sleeps: press its IntelliScan button, wait for the light to change, then Connect."
MOVING = f"The carriage does not come to rest. {SWITCH}"
# An 8200i that reads as started before this driver started it was started by another program, or by an earlier run of
# this one: what that left in it is not known (SilverFast leaves the lamp on, 0x101 = ec; issue 16), so nothing is
# scanned until it was started again (`prepare`) or switched off and on. Our own start leaves 0x101 = d8. An 8300i is sent
# the whole start-up block at the head of every scan (Profile.anew), as in its logs, and needs neither.
STARTED_ELSEWHERE = ("The scanner was started by another program (or before this one was opened). "
                     "Switch it off for 30 s, on, then Connect.")
HOMING = "Bringing the carriage home"
CONNECT = "Press Connect: it brings the carriage home."


def rows_apart(dpi: int) -> int:
    """Lines of a pass between two colour rows of the sensor that read the same place of the film."""
    return 24 * dpi // m.SENSOR_DPI


def comb(dpi: int) -> int:
    """Lines of a pass by which the even pixels of the sensor read a place of the film after the odd ones: 4 at 7200, as
    the two rows of a 135's sensor (picture/wide.py, row_distance), none below, where a line has one row only. Measured on
    an owner's pass of an 8200i (usb-20261220-171035-top.log, 6881 lines) at 12 places in all three colours: the two match at
    4 lines (correlation 0.58 to 0.88) and not at 0 (-0.08 to 0.13); at 3600 and 1200 they match at 0. The 8300i's is taken to be
    the same (3.95 lines by pyopticfilm's notes; no log has a pass of it at 7200)."""
    return 4 if dpi == m.SENSOR_DPI else 0


def lines_lost(dpi: int) -> int:
    """Lines by which a frame (`aligned`) is shorter than its pass."""
    return 2 * rows_apart(dpi) + comb(dpi)


def aligned(data: np.ndarray, dpi: int, first: int = 0) -> np.ndarray:
    """The pass (lines, pixels, 3) with its rows laid over each other: (lines - lines_lost(dpi), pixels, 3). `first`: the
    sensor pixel its lines begin with (Window.first), which tells the even ones."""
    k, late = rows_apart(dpi), comb(dpi)
    n = data.shape[0] - lines_lost(dpi)
    if n <= 0:
        return np.zeros((0, *data.shape[1:]), dtype=data.dtype)
    out = np.empty((n, *data.shape[1:]), dtype=data.dtype)
    even = slice(first % 2, None, 2)
    for c in range(3):
        out[..., c] = data[c * k: c * k + n, :, c]
        if late:
            out[:, even, c] = data[c * k + late: c * k + late + n, even, c]
    return out


def coarser(frame: np.ndarray, k: int) -> np.ndarray:
    """`frame` with the mean of each `k` by `k` pixels as one."""
    if k == 1:
        return frame
    h, w = frame.shape[0] // k, frame.shape[1] // k
    return np.rint(frame[: h * k, : w * k].reshape(h, k, w, k, 3).mean((1, 3), dtype=np.float32)).astype(frame.dtype)


HOLDER = 620  # what a 135 reads through its holder (frames.THRESHOLD): the pass around an 8200i's frame
BAR = 128  # lines of holder before and after a frame, as the bars between a 135's frames: what reads a frame and the
           # lines around it (the dust mask from infrared: picture.infrared.window_mask) finds the film's edge there


def _lay(turned: np.ndarray, dpi: int, lag) -> tuple[np.ndarray, list]:
    """`turned` (lines along the frame's long side, pixels across at dpi; with or without colours) in the 135's width,
    each colour `lag[c]` lines later (see as_pass)."""
    if dpi < frames.DPI:
        turned = np.repeat(turned, frames.DPI // dpi, axis=1)
    k = 2 if dpi > frames.DPI else 1
    width, middle = frames.WIDTH * k, k * (frames.ACROSS[0] + frames.ACROSS[1]) // 2
    lines, pixels = turned.shape[:2]
    if pixels > width:
        cut = (pixels - width) // 2
        turned, pixels = turned[:, cut: cut + width], width
    first = min(max(0, middle - pixels // 2), width - pixels)
    flat = turned.ndim == 2
    planes = turned[..., None] if flat else turned
    out = np.full((BAR + lines + max(frames.shift(dpi)) + BAR, width, planes.shape[2]), HOLDER, dtype=turned.dtype)
    across = slice(first, first + pixels)
    for c in range(planes.shape[2]):
        s = BAR + lag[c]
        out[s: s + lines, across, c] = planes[:, :, c]
    return (out[..., 0] if flat else out), [BAR, BAR + lines, first, first + pixels]


# The part of an 8300i's frame its holder leaves open, in 7200ths of an inch: (pixel, line, pixel after, line after). Its
# windows are the whole width of the sensor, and around the film they show the holder. Where it opens differs: the light is
# at nine tenths at pixels 254-258 and 10360-10368, lines 184-192 and 7066-7074 with one owner's holder (04, 06 and 08 at 1200
# dpi, 09 at 3600), at 210-212 and 10208-10212, 125-135 and 7009-7016 with another's (2026-12-26). This is what both leave
# open, as large as an 8200i's window; `_opening` looks for the edges of the frame at hand.
OPENING = {m.OF8300I.product_id: (258, 192, 10210, 7012)}
AROUND = (250, 100)  # so far outside and inside of OPENING an edge is looked for, in 7200ths: 0.9 and 0.35 mm
EDGE = 42            # 7200ths: the light rises from the holder to the film within this
RISE = 3             # times, at least. On the two holders it is 9 to 40
SHADOW = 0.08        # of the frame's light at most is behind the holder at the window's rim: up to 0.02 on both, 0.045 in infrared.
                     # The side the first holder leaves open to the rim has 0.8 there


def _side(light: np.ndarray, nominal: float, per: int, dark: float, bright: float) -> float:
    """Where on `light` (a frame's levels from the window's rim inwards, a value for each `per` 7200ths) the holder ends and
    the film begins, in 7200ths from the rim: the first steep rise out of the shadow around `nominal`, to nine tenths of the
    level behind it. A later one is in the picture; one the light falls back from is a glint on the holder's edge (up to 0.17 of
    the frame's light on the first holder). `dark` and `bright`: the darkest rim and the brightest line of the frame.
    0 where the rim is no holder's, `nominal` where the picture does not tell: film as dark as the holder, or no film at all."""
    k, shadow = max(1, round(EDGE / per)), max(RISE * dark, dark + SHADOW * (bright - dark))
    if np.median(light[:k]) > shadow:
        return 0
    first, last = max(0, round((nominal - AROUND[0]) / per)), round((nominal + AROUND[1]) / per)
    p = np.maximum(light[: last + 3 * k], max(1.0, 0.01 * bright))  # below it the noise of a black near zero makes rises
    stays = np.minimum.accumulate(p[::-1])[::-1]
    edges = np.flatnonzero((stays[first + k: last + k] >= RISE * p[first: last]) & (stays[first + k: last + k] > shadow))
    if not len(edges):
        return nominal
    start = first + int(edges[0])
    at = start + int((p[start + k: start + 3 * k] / p[start: start + 2 * k]).argmax())
    enough = 0.9 * np.median(p[at + k: at + 3 * k])
    return (at + int(np.argmax(p[at: at + 2 * k + 1] >= enough))) * per


def _opening(frame: np.ndarray, dpi: int, of: m.Profile) -> tuple:
    """OPENING of the holder in this `frame` (aligned): each side found by its own light, along the middle of it."""
    per, (h, w) = m.SENSOR_DPI // dpi, frame.shape[:2]
    x0, y0, x1, y1 = OPENING[of.product_id]
    if h * per < y1 or w * per < x1:  # a piece of a frame
        return x0, y0, x1, y1
    level = lambda part, axis: np.percentile(part.sum(axis=2, dtype=np.float32), 75, axis=axis)  # noqa: E731
    across = level(frame[h // 10: h - h // 10: max(1, h // 200)], 0)
    down = level(frame[:, w // 10: w - w // 10: max(1, w // 200)], 1)
    of_frame = per, min(across[0], across[-1], down[0], down[-1]), max(across.max(), down.max())
    return (_side(across, x0, *of_frame), _side(down, y0, *of_frame),
            w * per - _side(across[::-1], w * per - x1, *of_frame), h * per - _side(down[::-1], h * per - y1, *of_frame))


def _open(window: list, frame: np.ndarray, dpi: int, of: m.Profile) -> list:
    """`window`, where _lay laid the `frame` (aligned), without the holder it shows around the film: Cut can widen it again,
    the whole frame is stored."""
    if of.product_id not in OPENING:
        return window
    per, across, shape = m.SENSOR_DPI // dpi, max(1, frames.DPI // dpi), frame.shape
    x0, y0, x1, y1 = _opening(frame, dpi, of)
    x0, y0, x1, y1 = -(-x0 // per), -(-y0 // per), min(x1 // per, shape[1]), min(y1 // per, shape[0])
    if x0 >= x1 or y0 >= y1:  # a piece of a frame
        return window
    return [window[0] + x0, window[0] + x1, window[2] + y0 * across, window[2] + y1 * across]


def as_pass(frame: np.ndarray, dpi: int, of: m.Profile = m.OF8200I) -> tuple[np.ndarray, list]:
    """An aligned frame (lines, pixels, 3) as the editor reads a 135's pass: (the block of lines, the frame's window in
    it as [first line, line after the last, first pixel, pixel after the last]).

    The editor takes a 135's lines along the strip (the frame's long side) and its pixels across at 3600 dpi, 5184 of
    them (10368, 7200 across, in a pass at 7200), with the film between frames.ACROSS. On an 8200i the carriage moves
    along the frame's short side and a scan has the same dpi both ways. So the frame is turned (its pixels become the
    lines), its pixels across repeated up to 3600 dpi below that, and laid in the middle of the 135's film; around it
    the level of the 135's holder. The editor then reads colour c of line x at line x + frames.shift(dpi)[c] (the
    135's rows lag behind each other): each colour is laid that much later here. BAR lines of holder come before and
    after the frame, as the bars between a 135's frames."""
    if dpi in NOT_KEPT:
        raise ValueError(NOT_KEPT[dpi])
    block, window = _lay(frame.transpose(1, 0, 2), dpi, frames.shift(dpi))
    return block, _open(window, frame, dpi, of)


# The infrared pass of a frame has this resolution whatever the frame's: 14 s against 28 at 3600 and 88 at 7200, and dust is
# all it is for. A speck is paler in it, so the Dust tab reads it with levels of its own (picture.infrared.LOW_LEVELS;
# docs/protocol.md, "Infrared at a lower resolution").
INFRARED_DPI = 1200


def _finer(plane: np.ndarray, per: float, shape, moved=(0, 0)) -> np.ndarray:
    """`plane` made `per` times finer, linear between the centres of its pixels: [y, x] of the result (`shape`) is the
    place [y + moved[0], x + moved[1]] of the finer grid. The edge repeats."""
    def at(n, size, shift):
        v = np.clip((np.arange(n) + shift + 0.5) / per - 0.5, 0, size - 1)
        low = np.minimum(v.astype(int), max(0, size - 2))
        return low, np.minimum(low + 1, size - 1), (v - low).astype(np.float32)

    (y0, y1, fy), (x0, x1, fx) = at(shape[0], plane.shape[0], moved[0]), at(shape[1], plane.shape[1], moved[1])
    across = plane[:, x0] * (1 - fx) + plane[:, x1] * fx
    out = np.empty(shape, np.float32)
    for a in range(0, shape[0], 512):
        r = slice(a, a + 512)
        out[r] = across[y0[r]] * (1 - fy[r, None]) + across[y1[r]] * fy[r, None]
    return out


def infrared_layer(infra: np.ndarray, colour: np.ndarray, per: float | None = None) -> tuple[np.ndarray, tuple]:
    """The infrared pass of a frame (aligned, lines x pixels x 3) as one value a pixel on the colour pass of the same
    frame (aligned), which is `per` times finer (1.5 at 1800 dpi; by the widths of the two, which are of the same pixels of
    the sensor, when it is not given): the mean of its three rows, moved by the shift picture.infrared.aligned
    finds between the dark places of both (the median of its blocks; on banenaa's VueScan pass at 3600 the infrared lay
    1 to 2 lines early and 0 to 1 pixel across, issue 15; AlLaguna's own pass 1 line and 2 pixels, issue 16). The shift
    is looked for on every second pixel of a frame at 7200. Returns (layer uint16, (lines, pixels) moved)."""
    from optiscan.picture import infrared

    ir = infra.astype(np.float32).mean(axis=2)
    per = colour.shape[1] / infra.shape[1] if per is None else per
    k = 2 if per > frames.DPI // INFRARED_DPI else 1
    seen = colour[::k, ::k]
    _, found = infrared.aligned(_finer(ir, per / k, seen.shape[:2]), seen.astype(np.float32), reach=(12, 6))
    dy, dx = (int(v) * k for v in np.median(found, axis=0)) if len(found) else (0, 0)
    layer = _finer(ir, per, colour.shape[:2], (dy, dx))
    return np.clip(np.rint(layer), 0, 65535).astype("<u2"), (dy, dx)


def as_infrared(layer: np.ndarray, dpi: int) -> np.ndarray:
    """The infrared layer of a frame laid as as_pass lays its colours, on the lines of the picture (picture.infrared,
    "The stored format": line y is the place the colour picture has on line y, that is no lag)."""
    return _lay(layer.T, dpi, (0,))[0]


# ---- the exposure ----
# The shading table brings open light to 1.02 of full scale at exposure 1 and is left so for a longer one, as VueScan
# leaves it: a sample grows with the exposure, and the scale of the file ends before the converter's (1.07 times open
# light) and before the pixel's well as measured on a 135 (meter.WELL). So the longest exposure of a colour is the one that
# keeps the thinnest place of the picture under meter.HEADROOM of full scale.
# Checked on banenaa's recorded passes of one frame (issue 15): the preview at 600 gives the thinnest place of the pass at
# 1200 within 1 %, and the pass at exposure 2 is 2.0 to 2.05 times the one at 1 (docs/protocol.md, "Exposure by the frame").
FULL = 65535
# The level that does not grow with the exposure (Profile.black): 2 x (exposure 1) - (exposure 2) in the densest places. An
# 8200i's is 400. The calibration gives a number for it too, the black added for the white lines times the gain of the shading
# table: 340, 310 and 305 in the same scans. With those the two passes agree worse (blue 1.9 to 4.2 % off at 1000 to 5000
# counts, with 400 0.6 to 1.5 %), so the constant stays. An 8300i's is 250, from our own passes at 1 and 2 of one frame
# (2026-12-26): green and blue agree within 1.4 % from the densest film on, with 400 the densest was 6.7 % too light, with 200
# green 2.8 % too dark; the red of that frame, all above 6000 counts, does not tell.
# A sample grows a little faster than the light: light x (1 + GROWS x light / full scale). Seen in both models and in every
# colour: an 8200i's pass at exposure 2 is 2.00 times the one at 1 in dense film and 2.06 times at 25000 counts
# (usb-20261220-171403-exposure.log), an 8300i's at 4 is 4.0 and 4.18 times (08-1200-long.log, 10-3600-infrared-long.log).
# With 0.07 a pass brought to exposure 1 lies within 1.5 % of the pass made at 1, from 2000 counts on; without, up to 4.8 % off.
GROWS = 0.07
RAN_FULL = 0.98    # of full scale: a colour whose thinnest place is there has run full
MOST_FULL = 0.0005  # or with more than this share of its samples at the top


def _light(counts):
    """The light behind samples `counts` above the black (GROWS)."""
    return (np.sqrt(1 + 4 * GROWS / FULL * counts) - 1) * (FULL / (2 * GROWS))


def scaled(frame: np.ndarray, k: float, of: m.Profile = m.OF8200I) -> np.ndarray:
    """What a frame (uint16) would read with `k` times the light."""
    light = _light(np.arange(FULL + 1.0) - of.black) * k
    return np.clip(np.rint(light * (1 + GROWS / FULL * light) + of.black), 0, FULL).astype("<u2")[frame]


def at_one(frame: np.ndarray, exposure, of: m.Profile = m.OF8200I) -> np.ndarray:
    """A frame scanned at `exposure` on the scale of exposure 1, so that the frames of a film stay on one scale (the
    editor takes the film's base from all of them together)."""
    return frame if exposure == 1 else scaled(frame, of.line_period / m.line_period(exposure, of), of)


def _first_step(window: m.Window, of: m.Profile) -> int:
    """The carriage step at which the first line of a pass of `window` lies: an 8300i's feed makes up for the ramp
    (of8200i.placed)."""
    return of.place or window.feed


def advise(frame: np.ndarray, dpi: int, exposure=1, of: m.Profile = m.OF8200I) -> dict:
    """The exposures the film of a frame can take, from a pass of it at `exposure` (the preview, or the first pass of a
    scan): {"limits": the longest of each colour, "advised": the longest all three can take, "sweep": the passes of
    OptiScan, as meter.frame_plan: the advised one, then one at the limit of each colour that can take at least
    meter.APART times the pass before}. The thinnest place is meter.measure's of a picture: clear film between two
    frames in the window is left out."""
    step = max(1, dpi // PREVIEW_DPI)
    small = np.ascontiguousarray(frame[::step, ::step])
    if dpi == PREVIEW_DPI:  # an 8200i's preview has a wider window than a frame
        w, p = d8.windows(of)[FRAME_DPIS[0]], d8.windows(of)[dpi]
        first, left = (_first_step(w, of) - _first_step(p, of)) * dpi // m.STEPS_PER_INCH, (w.first - p.first) * dpi // m.SENSOR_DPI
        small = small[first: first + w.lines * dpi // w.dpi, left: left + w.pixels * dpi // w.dpi]
    block, window = as_pass(small, PREVIEW_DPI, of)
    found = meter.measure(memoryview(np.ascontiguousarray(block).tobytes()).cast("H"), PREVIEW_DPI, windows=[tuple(window)])
    limits = []
    for peak in found["frames"][0]["picture_peak"]:
        light = max(1.0, float(_light(peak - of.black)) * of.line_period / m.line_period(exposure, of))  # of exposure 1
        longest = float(_light(meter.HEADROOM * FULL - of.black)) / light
        limits.append(min(m.LONGEST, max(1, int(longest * 10 + 1e-9) / 10)))
    sweep = [min(limits)]
    for e in sorted(set(limits)):
        if e >= meter.APART * sweep[-1]:
            sweep.append(e)
    whole = lambda e: int(e) if e == int(e) else e  # noqa: E731
    return {"limits": [whole(e) for e in limits], "advised": whole(sweep[0]), "sweep": [whole(e) for e in sweep]}


def fits(advice: dict, exposure, dpi: int, of: m.Profile = m.OF8200I) -> bool:
    """Whether `exposure`, advised by an earlier pass, is right for the frame `advice` was made of: it is not when the
    holder was pushed on after the preview."""
    longest = min(advice["advised"], m.longest_exposure(dpi, of))
    return exposure <= 1.08 * longest and longest < meter.APART * exposure


def stands(preview: np.ndarray, frame: np.ndarray, dpi: int, of: m.Profile = m.OF8200I) -> bool:
    """Whether the holder stands where it stood for `preview` (a frame at PREVIEW_DPI), told by a colour pass of the frame
    at `dpi`: then the infrared pass made after the preview is of the same film. Both are brought to 300 dpi, high-passed
    in the log and compared at the place the windows give and up to 4 pixels (0.34 mm) around it: the best must be there or
    next to it, and the place itself nearly as good. On the recorded passes of a holder left alone it is 0.94 to 0.95, one pixel (85 um) aside 0.8
    or less (docs/protocol.md, "Infrared after the preview"). A move of less than half a pixel infrared_layer finds."""
    from optiscan.picture.infrared import _box

    def small(picture, at):
        k = at // 300
        h, w = picture.shape[0] // k, picture.shape[1] // k
        x = np.log(picture[: h * k, : w * k, 1].reshape(h, k, w, k).mean((1, 3), dtype=np.float32) + 50)
        return x - _box(_box(x, 15, 0), 15, 1)

    a, b = small(preview, PREVIEW_DPI), small(frame, dpi)
    w, p = d8.windows(of)[FRAME_DPIS[0]], d8.windows(of)[PREVIEW_DPI]
    top = round((_first_step(w, of) - _first_step(p, of)) * 300 / m.STEPS_PER_INCH)
    left = round((w.first - p.first) * 300 / m.SENSOR_DPI)
    edge = min(b.shape) // 10  # the rim of the window does not move with the film
    b = b[edge:-edge, edge:-edge]
    b = b - b.mean()
    alike = {}
    for dy in range(-4, 5):
        for dx in range(-4, 5):
            y, x = top + edge + dy, left + edge + dx
            c = a[y: y + b.shape[0], x: x + b.shape[1]]
            if c.shape == b.shape:
                c = c - c.mean()
                alike[dy, dx] = float((b * c).sum() / max(1e-9, float(np.sqrt((b * b).sum() * (c * c).sum()))))
    best = max(alike, key=alike.get)
    return max(map(abs, best)) <= 1 and alike[0, 0] > max(0.6, 0.9 * alike[best])


def fill_of(passes: list, exposures: list) -> dict:
    """How full the scale was, each colour in the longest of the frame's passes in which it did not run full; in the form
    of picture/fill.py with "each" (app/scanning/joins.py own_fills)."""
    from optiscan.picture import fill

    best = [None, None, None]
    for e, frame in sorted(zip(exposures, passes), key=lambda p: p[0]):
        h, w = frame.shape[:2]
        step = max(1, h // 400)
        s = frame[h // 25: h - h // 25: step, w // 25: w - w // 25: step].reshape(-1, 3)
        levels = np.percentile(s, [fill.PEAK, fill.TYPICAL, fill.FLOOR], axis=0)
        clipped = (s >= fill.TOP).mean(axis=0)
        for c in range(3):
            if best[c] is None or (levels[0][c] < RAN_FULL * FULL and clipped[c] <= MOST_FULL):
                best[c] = (e, levels[:, c], clipped[c], (s[:, c] == 0).mean())
    out = fill.describe([b[1][0] for b in best], [b[1][1] for b in best], [b[2] for b in best], None, "level",
                        floor=[b[1][2] for b in best], zero=[b[3] for b in best])
    return {**out, "exposure": min(exposures), "each": [b[0] for b in best], "note": "sample level / 65535, each colour in its own pass"}


def read_pass(path: Path, pixels: int) -> np.ndarray:
    data = np.fromfile(path, dtype="<u2")
    lines = data.size // (pixels * 3)
    return data[: lines * pixels * 3].reshape(lines, pixels, 3)


LIVE_DPI = 300


class Live:
    """The picture of a pass while its lines come, LIVE_DPI both ways, for the page to look at: `show(first, rows)` gets the
    rows (n, width, 3), uint16 as the scanner gave them, that follow the `first` it has. It is no strip as a 135's
    (app/scanning/livepicture.py): there a line of the pass is a column of the picture, here it is a row of the frame. It reads the
    pass's file, in which the lines are before the driver tells of them, one line in `step`; nothing that fails in it
    reaches the pass."""

    def __init__(self, path: Path, window: m.Window, show):
        self.path, self.window, self.show = path, window, show
        self.step = window.dpi // LIVE_DPI  # and so the rows of the sensor, 24 x dpi / 7200 lines apart, are one row apart here
        self.file, self.held, self.shown = None, [], 0

    @staticmethod
    def shape(window: m.Window) -> tuple[int, int]:
        """(rows, width) of the whole picture."""
        step = window.dpi // LIVE_DPI
        return -(-window.lines // step) - 2, window.pixels // step

    def more(self) -> None:
        """Called when more of the pass is in the file."""
        if self.show is None:
            return
        try:
            self._more()
        except Exception:
            self.show = None  # the pass goes on without it

    def _more(self) -> None:
        if self.file is None:
            self.file = open(self.path, "rb")
        size, (rows, width) = self.window.line_bytes, self.shape(self.window)
        have = self.file.seek(0, 2) // size
        while (at := (self.shown + len(self.held)) * self.step) < have:
            self.file.seek(at * size)
            line = np.frombuffer(self.file.read(size), "<u2")[: width * self.step * 3]
            self.held.append(line.reshape(width, self.step, 3).mean(1).astype("<u2"))
        n = min(len(self.held) - 2, rows - self.shown)
        if n > 0:
            self.show(self.shown, np.stack([np.stack([self.held[r + c][:, c] for c in range(3)], axis=1) for r in range(n)]))
            del self.held[:n]
            self.shown += n

    def close(self) -> None:
        self.show = None
        if self.file is not None:
            self.file.close()


class ByHand:
    """What the Station and the page ask of a scanner whose holder is pushed by hand, the real one and the simulated: its
    own numbers, by its profile `of`, which the functions of this module take too."""

    by_hand = True               # the Station asks for frames, not strips
    of: m.Profile = m.OF8200I

    @property
    def key(self) -> str:
        """"8200i" or "8300i", the "model" of scan.json."""
        return models.KEYS[self.of.product_id]

    @property
    def name(self) -> str:
        return self.of.name

    @property
    def windows(self) -> dict:
        return d8.windows(self.of)

    @property
    def frame_dpis(self) -> tuple:
        """The resolutions of a frame, besides PREVIEW_DPI."""
        return tuple(sorted(d for d in self.windows if d != PREVIEW_DPI and d not in NOT_KEPT))

    @property
    def buttons(self) -> dict:
        """{byte: name} of the buttons on the scanner, as app/scanning/scanner.py BUTTONS has a 135's; what a press does is set on
        the page (QuickScan a quick look, IntelliScan the frame, until the person says otherwise). An 8300i sends the same two bytes; that they stand for the same two buttons is taken from the 8200i,
        its owner has not said which was pressed first."""
        return {byte: name.lower() for byte, name in m.BUTTONS.items()}

    def longest_exposure(self, dpi: int) -> float:
        return m.longest_exposure(dpi, self.of)

    def exposure_allowed(self, exposure, dpi: int) -> bool:
        return m.exposure_allowed(exposure, dpi, self.of)

    def not_recorded(self, dpi: int, exposure: float = 1, infrared: bool = False) -> str:
        """What of such a scan has run on no scanner of the model, in words, or ""."""
        return m.not_recorded(dpi, exposure, infrared, self.of)

    def seconds(self, dpi: int) -> float:
        """Of the lines of a pass at exposure 1; the calibration, the moves and the way home take some 9 s more."""
        window = self.windows[dpi]
        return window.lines * (m.line_turns(window, False, self.of) + 1) * self.of.line_period * self.of.tick_ns / 1e9

    def offers(self) -> dict:
        """What the page needs of the model to ask for a frame (JSON: the resolutions are keys of text)."""
        by = lambda what: {str(dpi): what(dpi) for dpi in self.frame_dpis}  # noqa: E731
        return {"model": self.key, "name": self.name, "preview_dpi": PREVIEW_DPI, "dpis": list(self.frame_dpis),
                "longest": by(self.longest_exposure), "seconds": by(lambda dpi: round(self.seconds(dpi), 1)),
                "infrared_seconds": round(self.seconds(INFRARED_DPI), 1), "not_recorded": by(self.not_recorded)}

    def frame_problem(self, dpi, exposure=1, infrared: bool = False) -> str | None:
        """Why the scanner cannot be asked for such a frame, for the person, or None."""
        dpis = (PREVIEW_DPI, *self.frame_dpis)
        if dpi in self.windows and dpi in NOT_KEPT:
            return NOT_KEPT[dpi]
        if dpi not in dpis:
            return f"{dpi} dpi: an {self.name} scans at {', '.join(map(str, dpis))}"
        if not self.exposure_allowed(exposure, dpi):
            return f"exposure {exposure}: an {self.name} scans from 1 to {self.longest_exposure(dpi)} at {dpi} dpi"
        return "an infrared pass has exposure 1" if infrared and exposure != 1 else None

    def pass_dpi(self, dpi: int) -> int:
        """The resolution of the pass a frame at `dpi` is made of: its own, but for the preview's (Profile.preview_dpi)."""
        return self.of.preview_dpi if dpi == PREVIEW_DPI else dpi

    def live_shape(self, dpi: int) -> tuple[int, int]:
        """(rows, width) of the picture `frame(live=...)` gives of the pass for a frame at `dpi`."""
        return Live.shape(self.windows[self.pass_dpi(dpi)])


class Driver8200i(ByHand, Driver):
    """The editor's driver for an 8200i or an 8300i; Driver.connect makes a Driver into one when such a scanner answers."""

    log_dir: Path | None = None  # the application sets it; every step's folder (log, reports, the pass) lies there
    environ = None               # for driver8200i.Run: None reads os.environ (OPTISCAN_TRIAL of a trial build)

    started_here = False   # this driver started the scanner since it was opened (`prepare`, `start`)
    _failed = False        # a carriage `prepare` sent for did not come home: not sent for again till the scanner was switched off and on

    def _adopt(self) -> None:
        """After Driver.connect made this a Driver8200i."""
        self.started_here, self.of = False, d8.profile(self.io)

    def connect(self) -> dict:
        """Driver.connect; a handle that died since (the scanner was switched off and on, as `prepare` asks for) is opened
        anew once before the person hears of it."""
        held = self.io is not None and self._owns
        try:
            return super().connect()
        except usb.core.USBError:
            if not held:
                raise
        try:
            self.close()
        except Exception:  # a handle of a device that is gone
            self.io, self._owns = None, False
        return self.connect()  # closed, it is a Driver again: what answers now may be a scanner of another model

    def _connected(self) -> dict:
        self.of = d8.profile(self.io)
        return super()._connected()

    def close(self) -> None:
        self.started_here = False  # opened again, it may have been switched off and on, or taken by another
        super().close()

    def _enter(self, write: bool) -> None:  # the gate is per step, in driver8200i.Run
        if self.io is None:
            raise Refused("not connected", "state")
        if not self._lock.acquire(blocking=False):
            from optiscan.plustek.driver import Busy
            raise Busy("another call is running")

    def _folder(self, what: str) -> Path:
        base = Path(self.log_dir) if self.log_dir else Path(tempfile.gettempdir()) / f"optiscan-{self.key}"
        out, n = base / f"{time.strftime('%Y%m%d-%H%M%S')}-{what}", 1
        while out.exists():
            n += 1
            out = base / f"{time.strftime('%Y%m%d-%H%M%S')}-{what}-{n}"
        return out

    def _run(self, what: str, do, say=None):
        """One step of driver8200i.Run, its refusals and stops as the editor's. A step that ended early and left the
        scanner ready is Stopped with `home`: the next frame can be scanned from there."""
        self._enter(True)
        try:
            run = d8.Run(self.io, self._folder(what), self._sleep, self._clock, self.environ, say)
            try:
                return run, do(run)
            except RunRefused as e:
                text = str(e)
                kind = "model" if "has not run on one yet" in text else "disk" if "room on the disk" in text else "state"
                raise Refused(text, kind) from e
            except RunStopped as e:
                lines, of_lines = self._lines(run)
                raise Stopped(str(e), status=e.report.get("status"), after=e.report.get("after"),
                              home=e.report.get("stage_after") == "ready", lines=lines, of_lines=of_lines) from e
        finally:
            self._lock.release()

    @staticmethod
    def _lines(run) -> tuple:
        """(lines, of how many) that came of a pass that broke off, from its pass.json; None of a step without one."""
        try:
            about = json.loads((run.out / "pass.json").read_text())
            return about["lines"], about["of_lines"]
        except (OSError, ValueError, KeyError):
            return None, None

    # what the Station reads

    def status(self, brequest: int = 0x04) -> dict:
        self._enter(False)
        try:
            state = d8.read_state(self.io)
        finally:
            self._lock.release()
        name, why = d8.stage(state)
        model = self._model()
        return {"usb": {"id": "07b3:%04x" % model.product_id, "model": model.name}, "stage": name, "why": why,
                "registers": {k: "%02x" % v for k, v in state.items() if k != "product"}}

    def stage(self) -> dict:
        s = self.status()
        return {"stage": STAGES.get(s["stage"], s["stage"]), "why": s["why"], "registers": s["registers"]}

    def button(self, timeout_ms: int = 200) -> int | None:
        """Driver.button; the carriage's own byte, which it sends at its reference and at home, is no button."""
        byte = super().button(timeout_ms)
        return None if byte == m.REFERENCE_SIGNAL else byte

    # the calls

    def _may(self, what: str) -> bool:
        step = f"{self.key}-{what}"
        return step in models.STEPS and models.step_allowed(self._model(), step, self.environ)

    @property
    def way_out(self) -> str:
        """What the person can do after a step that did not leave the scanner ready."""
        return CONNECT if self._may("home") and not self._failed else SWITCH

    def prepare(self, say=None) -> dict:
        """The scanner brought to where a frame can be scanned from, whatever state it is found in: started when it was
        just switched on, started again when another program had started it, its carriage brought home when that is not
        there (driver8200i.start_step, each a step of its own in models.STEPS). Nothing is sent to one that is ready.
        Where no such step is, or may be sent, Refused with what the person can do. `say(text)`: what goes on."""
        def do(run):
            state = run._settled()
            name, _ = d8.stage(state)
            if state["101"] & d8.HOME or d8.never_started(state):
                self._failed = False  # it is there, or the scanner was switched off and on: one more try, not one a press
            if name == "ready" and (self.started_here or self.of.anew):
                return {}
            step, _ = d8.start_step(state)
            may = name == "not started" or step and models.step_allowed(self._model(), step, self.environ)
            if not may or self._failed:
                raise Refused({"ready": STARTED_ELSEWHERE, "moving": MOVING}.get(name, AWAY), "state")
            if name in ("away", "moving") and say:
                say(HOMING)
            try:
                return run.start()
            except RunStopped:
                self._failed = True
                raise

        report = self._run("start", do, say)[1]
        self.started_here, self._failed = True, False
        return report

    def start(self) -> dict:
        report = self._run("start", lambda run: run.start())[1]
        self.started_here = True
        return report

    def frame(self, dpi: int, exposure: float = 1, progress=None, infrared: bool = False, live=None, say=None) -> dict:
        """The frame in the window at `dpi` (PREVIEW_DPI, made of a pass at pass_dpi, or one of frame_dpis), its rows laid
        over each other.
        Returns {"frame": array (lines, pixels, 3) uint16, "dpi", "exposure", "infrared", "black": the level in it that does not
        grow with the exposure, "not_recorded": what of the scan is on no recording, "folder": where the step's files are}.
        `progress(part)` and `live(first, rows)` (Live) as the lines come; Driver.cancel() ends the pass the way the recorded
        cancel does, and `say(text)` is told when it has to wait for the pass. No picture stays in the folder of the step.
        `infrared`: the infrared pass of the same window instead (exposure 1; the holder must not have moved)."""
        if reason := self.frame_problem(dpi, exposure, infrared):
            raise Refused(reason, "state")
        if not self.started_here and not self.of.anew:
            raise Refused(STARTED_ELSEWHERE, "state")
        of_pass = self.pass_dpi(dpi)
        window = self.windows[of_pass]

        def do(run):
            raw = run.out / "pass.raw"
            picture = Live(raw, window, live)

            def along(part: float) -> None:
                picture.more()
                if progress:
                    progress(part)

            try:
                report = run.scan(of_pass, infrared=infrared, progress=along, cancelled=lambda: self.cancelled, exposure=exposure)
                return report, None if report.get("cancelled") else coarser(aligned(read_pass(raw, window.pixels), of_pass, window.first), of_pass // dpi)
            finally:
                picture.close()
                try:
                    raw.unlink(missing_ok=True)  # the frame goes where the Station puts it; the owners send the folder
                except OSError:
                    pass

        what = "preview" if dpi == PREVIEW_DPI else f"{dpi}dpi" + ("-infrared" if infrared else "")
        run, (report, frame) = self._run(what, do, say)
        if why := report.get("cancelled"):
            raise Stopped(why, after=report.get("after"), cancelled=True, home=report.get("stage_after") == "ready",
                          lines=report.get("lines"), of_lines=report.get("of_lines")) from (DiskFull(why) if report.get("disk_full") else None)
        return {"frame": frame, "dpi": dpi, "exposure": exposure, "infrared": infrared, "black": self.of.black,
                "not_recorded": report.get("not_recorded", ""), "folder": str(run.out)}

    # nothing of the 135's mechanics

    def _not_here(self, *args, **kwargs):
        raise Refused(f"an {self.name} has no load, eject or strip: the holder is pushed by hand", "state")

    load = out_move = scan = scan_frames = strip_preview = strip_frames = strip_home = eject = _not_here

    def quit(self, standby: bool = True) -> dict:
        return {}

    @property
    def strip_open(self) -> bool:
        return False


def known_models() -> dict:
    """The models the editor opens: the 135, the 135i, the 8200i and the 8300i."""
    return {**models.MODELS, **models.TRIAL_MODELS}
