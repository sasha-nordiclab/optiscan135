"""A pass put on another pass's lines and pixels to a fraction both ways, for passes of one exposure that are averaged.

merge.py's own placing looks at the middle 400 pixels only, moves a pass by whole pixels across and knows no tilt. That is
enough for passes that lie a few lines apart. On a 135i a forward pass lies 116 to 139 lines and 2 to 7 pixels from a
backward one and is turned by 0.5 to 1.6 lines per 1000 pixels (measured 2026-12-26 on two strips): placed the old way,
four averaged passes kept two thirds of a single pass's sharpness along the holder, or the pass was dropped.

Here the shift is measured on tiles over the whole width (`field`), a line per row of tiles gives shift, tilt, shift
across and width (`model`), and the pass is resampled with Lanczos 3 along and then across (`warp`). On the same passes
the average of four keeps the sharpness of one (MTF50 1265 against 1272 per inch along)."""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).resolve().parent.parent)]
from optiscan.picture.threads import in_order  # noqa: E402

TILE = 256          # pixels and lines a side
REACH = (220, 12)   # lines, pixels within which a tile is looked for
INSIDE = (0.174, 0.816)  # share of the width the tiles lie in: the window of the holder
SKIP = (300, 200)   # lines left out at the start and at the end
COHERENT = 0.3      # a tile's match that counts
NEAR = (3.0, 1.5)   # lines, pixels a tile may lie from the median of its row
MIN_TILES, MIN_ROWS = 6, 4  # rows: fewer cannot follow how the shift wanders along a frame (a frame at 3600 per inch has about 19)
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
    return np.fft.fft2((a / max(a.mean(), 1e-9) - 1.0) * _window[n])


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


def coarse(ref: np.ndarray, other: np.ndarray, y: int, x: int) -> tuple:
    """(lines, pixels), whole, at which the green tile of `ref` at (y, x) is found in `other` within REACH."""
    t = ref[y:y + TILE, x:x + TILE, 1].astype(np.float64)
    t -= t.mean()
    y0, x0 = max(0, y - REACH[0]), max(0, x - REACH[1])
    w = other[y0:y + TILE + REACH[0], x0:x + TILE + REACH[1], 1].astype(np.float64)
    if w.shape[0] < TILE or w.shape[1] < TILE:
        return 0, 0
    w -= w.mean()
    pad = np.zeros_like(w)
    pad[:TILE, :TILE] = t
    cc = np.fft.irfft2(np.fft.rfft2(w) * np.conj(np.fft.rfft2(pad)), w.shape)[: w.shape[0] - TILE + 1, : w.shape[1] - TILE + 1]
    k = np.unravel_index(np.argmax(cc), cc.shape)
    return y0 + int(k[0]) - y, x0 + int(k[1]) - x


def field(ref: np.ndarray, other: np.ndarray) -> np.ndarray:
    """A row per tile: (line, pixel, lines along, pixels across, match, kept); other[y + dy, x + dx] ~ ref[y, x]."""
    h, w = ref.shape[:2]
    res = []
    for y in range(SKIP[0], h - SKIP[1] - TILE + 1, TILE):
        for x in range(int(w * INSIDE[0]), int(w * INSIDE[1]) - TILE + 1, TILE):
            iy, ix = coarse(ref, other, y, x)
            if y + iy < 0 or y + iy + TILE > other.shape[0] or x + ix < 0 or x + ix + TILE > other.shape[1]:
                continue
            d = shift_of(spec(ref[y:y + TILE, x:x + TILE, 1]), spec(other[y + iy:y + iy + TILE, x + ix:x + ix + TILE, 1]))
            res.append((y, x, iy + d[0], ix + d[1], d[2]))
    if not res:
        raise NotPlaced("no tile of the pass lies within reach")
    res = np.array(res)
    ok = res[:, 4] > COHERENT
    for _ in range(2):  # a tile far from the others of its row found something else
        for y in set(res[:, 0]):
            row = res[:, 0] == y
            if (ok & row).any():
                ok &= ~row | ((np.abs(res[:, 2] - np.median(res[ok & row, 2])) < NEAR[0]) & (np.abs(res[:, 3] - np.median(res[ok & row, 3])) < NEAR[1]))
    return np.column_stack([res, ok])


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
    return (np.sinc(t) * np.sinc(t / TAPS)).astype(np.float32)


def warp(other: np.ndarray, m: list, n: int, chunk: int = 256) -> tuple:
    """(`other` on the reference's lines and pixels by the model m as float32 (n, width, 3), valid (n, width))."""
    a, b, c, e = m
    h, w = other.shape[:2]
    u = ((np.arange(w) - w / 2) / 1000).astype(np.float32)
    out, valid = np.zeros((n, w, 3), np.float32), np.zeros((n, w), bool)
    offs = np.arange(-TAPS + 1, TAPS + 1)

    def part(k0: int) -> None:
        k1 = min(n, k0 + chunk)
        p = np.arange(k0, k1, dtype=np.float32)[:, None] + a[k0:k1, None].astype(np.float32) + b[k0:k1, None].astype(np.float32) * u[None, :]
        i0 = np.floor(p).astype(np.int64)
        r0, r1 = max(0, int(i0.min()) - TAPS), min(h, int(i0.max()) + TAPS + 2)
        if r1 - r0 < 2 * TAPS + 2:
            return
        src = other[r0:r1].astype(np.float32)
        tmp, wsum = np.zeros((k1 - k0, w, 3), np.float32), np.zeros((k1 - k0, w), np.float32)
        along = (i0 - TAPS + 1 >= r0) & (i0 + TAPS < r1)
        for o in offs:
            wt = _lanczos(p - (i0 + o))
            tmp += wt[:, :, None] * np.take_along_axis(src, np.clip(i0 + o - r0, 0, r1 - r0 - 1)[:, :, None], axis=0)
            wsum += wt
        tmp /= wsum[:, :, None]
        q = np.arange(w, dtype=np.float32)[None, :] + c[k0:k1, None].astype(np.float32) + e[k0:k1, None].astype(np.float32) * u[None, :]
        j0 = np.floor(q).astype(np.int64)
        across = (j0 - TAPS + 1 >= 0) & (j0 + TAPS < w)
        acc = np.zeros_like(tmp)
        wsum = np.zeros_like(wsum)
        for o in offs:
            wt = _lanczos(q - (j0 + o))
            acc += wt[:, :, None] * np.take_along_axis(tmp, np.clip(j0 + o, 0, w - 1)[:, :, None], axis=1)
            wsum += wt
        out[k0:k1] = acc / wsum[:, :, None]
        valid[k0:k1] = along & across

    for _ in in_order(part, range(0, n, chunk)):  # every chunk of lines stands on its own: on threads
        pass
    return out, valid


def fine(ref: np.ndarray, other: np.ndarray) -> tuple:
    """(`other` on `ref`'s place, valid, what was found: tiles matching, of how many, rows used, the range of the shift
    along and across). NotPlaced when too little of the two matches."""
    if (ref.shape[0] - SKIP[0] - SKIP[1]) // TILE < MIN_ROWS:  # said before any tile is looked for: the plain way is the next thing tried
        raise NotPlaced("the picture is too short for %d rows of tiles" % MIN_ROWS)
    res = field(ref, other)
    m, rows = model(res, ref.shape[0], ref.shape[1])
    placed, valid = warp(other, m, ref.shape[0])
    ok = res[res[:, 5] > 0]
    return placed, valid, {"tiles_matching": int(len(ok)), "tiles": int(len(res)), "rows": rows,
                           "shift_lines": [float(ok[:, 2].min()), float(ok[:, 2].max())],
                           "shift_pixels": [float(ok[:, 3].min()), float(ok[:, 3].max())]}
