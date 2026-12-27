"""A pass put on another pass's lines and pixels to a fraction both ways, for passes of one exposure that are averaged.

merge.py's own placing looks at the middle 400 pixels only, moves a pass by whole pixels across and knows no tilt. That is
enough for passes that lie a few lines apart. On a 135i a forward pass lies 116 to 139 lines and 2 to 7 pixels from a
backward one and is turned by 0.5 to 1.6 lines per 1000 pixels (measured 2026-12-26 on two strips): placed the old way,
four averaged passes kept two thirds of a single pass's sharpness along the holder, or the pass was dropped.

Here the pass is first found as a whole (`whole`, as merge.global_shift does for the blocks), then the shift is measured
on tiles over the whole width, each looked for near that place (`field`), a line per row of tiles gives shift, tilt,
shift across and width (`model`), and the pass is resampled with Lanczos 3 along and then across (`warp`). On the same passes
the average of four keeps the sharpness of one (MTF50 1265 against 1272 per inch along)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent), str(Path(__file__).resolve().parent.parent)]
import backtest as bt  # noqa: E402
from optiscan.picture.threads import in_order  # noqa: E402

TILE = 256          # pixels and lines a side
# Lines from one row of tiles to the next. A quarter of a tile: the shift along swings by a line or two within some 400
# lines (a 135i, frame 3 of a strip: 1.07 lines rms were left with a row every 256 lines, 0.50 every 128, 0.28 every 64
# and 0.23 every 32; placing the pass took 1.8 s at 128, 2.2 s at 64 and 3.9 s at 32).
STEP = 64
# Lines, pixels within which a tile is looked for around the place of the whole pass. Within a frame a 135i's passes
# wander 12 lines and are turned by up to 1.6 lines per 1000 pixels: 40 lines hold that twice over, at 7200 too.
REACH = (40, 12)
WIDE = (220, 12)    # the same when the pass was not found as a whole: around no shift, as before there was `whole`
WHOLE_SHARE = 0.3   # of the lines: how far off the pass as a whole is looked for (merge.GLOBAL_SHARE: at 7200 a 135's later passes lay 203 and 397 lines late)
INSIDE = (0.174, 0.816)  # shares of the width between which the tiles lie: the window of a 135's holder in its pass
SKIP = 300          # lines left out at the start, where the bar of a 135's holder lies. None at the end: the shift goes on wandering to the last line
COHERENT = 0.3      # a tile's match that counts
NEAR = (3.0, 1.5)   # lines, pixels a tile may lie from the line through its row
MIN_TILES, MIN_ROWS = 6, 12  # rows: fewer cannot follow how the shift wanders along a frame (a frame at 3600 per inch has about 77)
TAPS = 3


class NotPlaced(Exception):
    pass


_window = {}


def spec(a: np.ndarray) -> np.ndarray:
    """Transform of a tile: its mean level divided out, under a Hann window."""
    n = a.shape[0]
    if n not in _window:
        h = np.hanning(n)
        _window[n] = np.outer(h, h)
    a = a.astype(np.float64)
    level = a.mean()
    return np.fft.fft2((a / level - 1.0 if level > 0 else a) * _window[n])  # nothing but zeros (lines that are missing) matches nothing


def shift_of(r: np.ndarray, p: np.ndarray, fmax: float = 0.2) -> tuple:
    """(lines, pixels, match) by which the content of the transform p lies off r's, to a fraction: the top of their
    cross-correlation, found by Newton steps on the phase that is left."""
    n = r.shape[0]
    f = np.fft.fftfreq(n)
    fy, fx = np.meshgrid(f, f, indexing="ij")
    c = np.conj(r) * p
    use = (np.abs(fy) <= fmax) & (np.abs(fx) <= fmax) & ((fy != 0) | (fx != 0))
    cc = np.fft.ifft2(np.where(use, c, 0)).real
    k = np.unravel_index(np.argmax(cc), cc.shape)
    d = np.array([k[0] if k[0] < n / 2 else k[0] - n, k[1] if k[1] < n / 2 else k[1] - n], float)
    c, y, x = c[use], fy[use], fx[use]
    for _ in range(6):
        z = c * np.exp(2j * np.pi * (y * d[0] + x * d[1]))
        g = np.array([(z.imag * y).sum(), (z.imag * x).sum()]) * 2 * np.pi
        h = -(2 * np.pi) ** 2 * np.array([[(z.real * y * y).sum(), (z.real * y * x).sum()], [(z.real * y * x).sum(), (z.real * x * x).sum()]])
        try:
            step = np.linalg.solve(h, g)
        except np.linalg.LinAlgError:
            break
        d = d + step
        if np.abs(step).max() < 1e-4:
            break
    z = c * np.exp(2j * np.pi * (y * d[0] + x * d[1]))
    power = np.sqrt((np.abs(r[use]) ** 2).sum() * (np.abs(p[use]) ** 2).sum())
    return float(d[0]), float(d[1]), float(z.real.sum() / power) if power > 0 else 0.0


def whole(ref: np.ndarray, other: np.ndarray) -> int | None:
    """Lines by which `other` lies off `ref` as a whole (other[i + g] ~ ref[i]), looked for over WHOLE_SHARE of the
    lines on the strip the blocks use; None when no place matches."""
    margin = bt.REACH[1]
    fa, fb = bt.feature(ref, 1, margin), bt.feature(other, 1, margin)
    if min(fa.shape) < 1 or min(fb.shape) < 1:
        return None
    reach = max(bt.BLOCK_REACH, int(min(fa.shape[0], fb.shape[0]) * WHOLE_SHARE))
    (g, _), c = bt.best_shift(fa, fb, (reach, margin), margin)
    return int(g) if c >= bt.GOOD else None


def coarse(ref: np.ndarray, other: np.ndarray, y: int, x: int, near: int = 0, reach: tuple = WIDE) -> tuple | None:
    """(lines, pixels), whole, at which the green tile of `ref` at (y, x) is found in `other`, within `reach` of
    `near` lines along; None where that part of `other` is not there."""
    t = ref[y:y + TILE, x:x + TILE, 1].astype(np.float64)
    t -= t.mean()
    y0, y1, x0 = max(0, y + near - reach[0]), y + near + TILE + reach[0], max(0, x - reach[1])
    if y1 - y0 < TILE:
        return None
    w = other[y0:y1, x0:x + TILE + reach[1], 1].astype(np.float64)
    if w.shape[0] < TILE or w.shape[1] < TILE:
        return None
    w -= w.mean()
    pad = np.zeros_like(w)
    pad[:TILE, :TILE] = t
    cc = np.fft.irfft2(np.fft.rfft2(w) * np.conj(np.fft.rfft2(pad)), w.shape)[: w.shape[0] - TILE + 1, : w.shape[1] - TILE + 1]
    k = np.unravel_index(np.argmax(cc), cc.shape)
    return y0 + int(k[0]) - y, x0 + int(k[1]) - x


def starts(h: int) -> list:
    """The first lines of the rows of tiles in a picture of h lines, the last row flush with its end."""
    return [*range(SKIP, h - TILE, STEP), h - TILE]


def field(ref: np.ndarray, other: np.ndarray) -> np.ndarray:
    """A row per tile: (line, pixel, lines along, pixels across, match, kept); other[y + dy, x + dx] ~ ref[y, x]."""
    h, w = ref.shape[:2]
    g = whole(ref, other)
    near, reach = (g, REACH) if g is not None else (0, WIDE)

    def tile(at: tuple):
        y, x = at
        found = coarse(ref, other, y, x, near, reach)
        if found is None:
            return None
        iy, ix = found
        if y + iy < 0 or y + iy + TILE > other.shape[0] or x + ix < 0 or x + ix + TILE > other.shape[1]:
            return None
        d = shift_of(spec(ref[y:y + TILE, x:x + TILE, 1]), spec(other[y + iy:y + iy + TILE, x + ix:x + ix + TILE, 1]))
        return y, x, iy + d[0], ix + d[1], d[2]

    tiles = [(y, x) for y in starts(h) for x in range(int(w * INSIDE[0]), int(w * INSIDE[1]) - TILE + 1, TILE)]
    res = [found for found in in_order(tile, tiles) if found is not None]  # every tile stands on its own: on threads
    if not res:
        raise NotPlaced("no tile of the pass lies within reach")
    res = np.array(res)
    ok = res[:, 4] > COHERENT
    for y in set(res[:, 0]):  # a tile far from the others of its row found something else
        row = np.flatnonzero(res[:, 0] == y)
        ok[row] &= together(res[row], ok[row])
    return np.column_stack([res, ok])


def together(row: np.ndarray, ok: np.ndarray) -> np.ndarray:
    """Which tiles of a row lie on one line with most of the others, along and across: within NEAR of the line through
    two of the matching tiles that the most tiles agree with. Not within NEAR of the row's median: where the holder
    turns at the end of its way (a 135i, the last frame, a forward pass against a backward one: 9 lines per 1000 pixels)
    the shift along differs by 30 lines from one edge of the row to the other."""
    best, cand = np.zeros(len(row), bool), np.flatnonzero(ok)
    for i, a in enumerate(cand):
        for b in cand[i + 1:]:
            t = (row[:, 1] - row[a, 1]) / (row[b, 1] - row[a, 1])
            near = (np.abs(row[:, 2] - (row[a, 2] + t * (row[b, 2] - row[a, 2]))) < NEAR[0]) & (np.abs(row[:, 3] - (row[a, 3] + t * (row[b, 3] - row[a, 3]))) < NEAR[1])
            if (near & ok).sum() > (best & ok).sum():
                best = near
    return best


def model(res: np.ndarray, n: int, width: int) -> tuple:
    """((A, B, C, E) per line of the reference, rows of tiles used): lines along = A + B u, pixels across = C + E u, with u
    the pixel from the middle in thousands. A line through each row of tiles; between the rows linear, beyond them as the
    nearest."""
    ok = res[:, 5] > 0
    pos, coef = [], []
    for y in sorted(set(res[:, 0])):
        s = ok & (res[:, 0] == y)
        if s.sum() < MIN_TILES:
            continue
        u = (res[s, 1] + TILE / 2 - width / 2) / 1000
        b, a = np.polyfit(u, res[s, 2], 1)
        e, c = np.polyfit(u, res[s, 3], 1)
        pos.append(y + TILE / 2)
        coef.append((a, b, c, e))
    if len(pos) < MIN_ROWS:
        raise NotPlaced("only %d rows of tiles match: the pass cannot be placed finely" % len(pos))
    coef, lines = np.array(coef), np.arange(n)
    return [np.interp(lines, pos, coef[:, k]) for k in range(4)], len(pos)


def _lanczos(t: np.ndarray) -> np.ndarray:
    return _KERNEL[np.clip((t + (TAPS + 1)) * _FINE + 0.5, 0, len(_KERNEL) - 1).astype(np.int32)]


_FINE = 16384  # places of the kernel kept per line or pixel: its value is off by 0.00004 at the most
_at = np.arange(-(TAPS + 1) * _FINE, (TAPS + 1) * _FINE + 1) / _FINE
_KERNEL = np.where(np.abs(_at) < TAPS, np.sinc(_at) * np.sinc(_at / TAPS), 0).astype(np.float32)  # nothing beyond its taps


def warp(other: np.ndarray, m: list, n: int, chunk: int = 64) -> tuple:
    """(`other` on the reference's lines and pixels by the model m as float32 (n, width, 3), valid (n, width)). `chunk` lines
    at a time: the threads are those the pictures of the page wait for, and at 10368 pixels 256 lines hold one for 0.4 s."""
    a, b, c, e = m
    h, w = other.shape[:2]
    u = ((np.arange(w) - w / 2) / 1000).astype(np.float32)
    out, valid = np.zeros((n, w, 3), np.float32), np.zeros((n, w), bool)
    offs = np.arange(-TAPS + 1, TAPS + 1)

    def part(k0: int) -> None:
        # Within a chunk of lines the pass lies off by much the same everywhere (a fraction of a line more or less), so
        # every tap is a whole block of lines or pixels a fixed number further, weighted: no pixel is fetched by itself.
        k1 = min(n, k0 + chunk)
        dy = a[k0:k1, None].astype(np.float32) + b[k0:k1, None].astype(np.float32) * u[None, :]  # lines along, per pixel
        base = int(np.floor(dy.min()))
        taps = range(base - TAPS + 1, int(np.floor(dy.max())) + TAPS + 1)
        r0, r1 = k0 + taps[0], k1 + taps[-1]
        if r0 >= h or r1 <= 0:
            return
        src = np.zeros((r1 - r0, w, 3), np.float32)
        src[max(0, -r0):min(h, r1) - r0] = other[max(0, r0):min(h, r1)]
        tmp, wsum = np.zeros((k1 - k0, w, 3), np.float32), np.zeros((k1 - k0, w), np.float32)
        for o in taps:
            wt = _lanczos(dy - o)
            tmp += wt[:, :, None] * src[o - taps[0]:o - taps[0] + k1 - k0]
            wsum += wt
        tmp /= wsum[:, :, None]
        i0 = np.arange(k0, k1)[:, None] + np.floor(dy).astype(np.int64)
        along = (i0 - TAPS + 1 >= 0) & (i0 + TAPS < h)
        dx = c[k0:k1, None].astype(np.float32) + e[k0:k1, None].astype(np.float32) * u[None, :]  # pixels across
        taps = range(int(np.floor(dx.min())) - TAPS + 1, int(np.floor(dx.max())) + TAPS + 1)
        wide = np.zeros((k1 - k0, w + len(taps) - 1, 3), np.float32)
        lo = -taps[0]  # where pixel 0 lies in `wide`
        d0, d1 = max(0, lo), min(wide.shape[1], lo + w)
        wide[:, d0:d1] = tmp[:, d0 - lo:d1 - lo]
        acc, wsum = np.zeros_like(tmp), np.zeros_like(wsum)
        for o in taps:
            wt = _lanczos(dx - o)
            acc += wt[:, :, None] * wide[:, o + lo:o + lo + w]
            wsum += wt
        j0 = np.arange(w)[None, :] + np.floor(dx).astype(np.int64)
        out[k0:k1] = acc / wsum[:, :, None]
        valid[k0:k1] = along & (j0 - TAPS + 1 >= 0) & (j0 + TAPS < w)

    for _ in in_order(part, range(0, n, chunk)):  # every chunk of lines stands on its own: on threads
        pass
    return out, valid


def fine(ref: np.ndarray, other: np.ndarray) -> tuple:
    """(`other` on `ref`'s place, valid, what was found: tiles matching, of how many, rows used, of how many, the range of
    the shift along and across). NotPlaced when too little of the two matches."""
    if len(starts(ref.shape[0])) < MIN_ROWS:  # said before any tile is looked for: the plain way is the next thing tried
        raise NotPlaced("the picture is too short for %d rows of tiles" % MIN_ROWS)
    res = field(ref, other)
    m, rows = model(res, ref.shape[0], ref.shape[1])
    placed, valid = warp(other, m, ref.shape[0])
    ok = res[res[:, 5] > 0]
    return placed, valid, {"tiles_matching": int(len(ok)), "tiles": int(len(res)), "rows": rows, "rows_of": len(starts(ref.shape[0])),
                           "shift_lines": [float(ok[:, 2].min()), float(ok[:, 2].max())],
                           "shift_pixels": [float(ok[:, 3].min()), float(ok[:, 3].max())]}
