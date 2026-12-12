"""Dust and scratches from an infrared pass beside the visible one: transmission, alignment, mask, places.

Needs numpy. Nothing here talks to the scanner. Written against synthetic data only
(tests/test_infrared.py): no real infrared pass exists yet, so every number below is a
guess to be re-measured.

Colour film dyes are nearly transparent in infrared, dust and scratches are not, so
the infrared pass (`<scan>/infrared.raw`: uint16, one linear value per pixel, the lines
and width of pass.raw) is a picture of the defects alone. Coordinates: y = line, x =
pixel across, as in the pass. Pictures are float arrays; `rgb` is lines x width x 3.
"""

from __future__ import annotations

import numpy as np

FLOOR = 1.0  # linear counts added before a logarithm, so black does not give minus infinity


def clear_level(ir, q=90.0, smooth=1):
    """Infrared level of clean film, one value per column (width,): the `q` percentile of every
    column over the lines, in a box of `smooth` columns. Per column because the light is uneven
    across and the sensor pixels differ; along the strip it is taken as constant (a drift along the
    strip would need blocks of lines). Lines are subsampled to at most ~2000 for speed."""
    ir = np.asarray(ir)
    step = max(1, ir.shape[0] // 2000)
    level = np.percentile(ir[::step].astype(np.float32), q, axis=0)
    return _box(level, smooth, 0) if smooth > 1 else level


def transmission(ir, rgb=None, clear=None, iterations=5, sigmas=3.0):
    """Infrared divided by the clean level: 1.0 is clean film, below it light is held back.

    With `rgb`, what is left of the picture in infrared (cyan dye takes a little near infrared) is
    removed: log infrared is fitted linearly on the logs of the three colours (and a constant), and
    the fit taken out, so the clean film stays at 1. Dust is dark in all four channels and would be
    learned as picture, so the fit is repeated on the pixels that fit the last round, within
    `sigmas` robust sigmas, and starts without the pixels below 0.9. Pixels are subsampled to
    ~100000 for the fit."""
    ir = np.asarray(ir, np.float32)
    t = ir / np.maximum(clear_level(ir) if clear is None else clear, 1e-6)
    if rgb is None:
        return t
    y = np.log(np.maximum(t, 1e-4))
    stride = max(1, int(np.sqrt(y.size / 1e5)))
    ys = y[::stride, ::stride].ravel()
    xs = np.log(np.maximum(np.asarray(rgb)[::stride, ::stride].reshape(-1, 3), FLOOR))
    xs = np.column_stack([xs, np.ones(len(xs))])
    keep = ys > np.log(0.9)
    coef = np.zeros(4)
    for _ in range(iterations):
        if keep.sum() < 50:
            break
        coef = np.linalg.lstsq(xs[keep], ys[keep], rcond=None)[0]
        res = ys - xs @ coef
        sigma = 1.4826 * np.median(np.abs(res[keep] - np.median(res[keep]))) + 1e-6
        keep = np.abs(res) < sigmas * sigma
    fit = np.log(np.maximum(np.asarray(rgb, np.float32), FLOOR)) @ coef[:3].astype(np.float32) + coef[3]
    return np.exp(y - fit)


def aligned(ir, rgb, reach=(12, 3), block=400):
    """The infrared pass on the lines and pixels of the visible one, and the shift found.

    Per block of `block` lines the shift (dy, dx) is searched within +-reach: ir[y+dy, x+dx] belongs
    to rgb[y, x]. Both pictures are high-passed in the log (a box of 15 pixels away) and only the
    dark side kept, since dust is dark in both; the strongest dark places of the visible block are
    looked up in the infrared at every shift. A block with fewer than 20 such places, or no clear
    best shift (best score under twice the median), takes the shift of the nearest block that has
    one (0, 0 if none has). Whole pixels only: a first version, no resampling between pixels, and a
    shift constant within a block. Returns (ir_aligned float32, shifts int array (blocks, 2))."""
    ir = np.asarray(ir, np.float32)
    n, w = ir.shape
    ry, rx = reach
    shifts = np.zeros((-(-n // block), 2), int)
    found = np.zeros(len(shifts), bool)
    log_v = np.log(np.maximum(np.asarray(rgb, np.float32), FLOOR)).mean(axis=2)
    log_i = np.log(np.maximum(ir, FLOOR))
    for b in range(len(shifts)):
        y0, y1 = b * block, min(n, (b + 1) * block)
        lo, hi = max(0, y0 - ry), min(n, y1 + ry)
        hv = _dark(log_v[lo:hi])[y0 - lo:y1 - lo]
        hi_ = _dark(log_i[lo:hi])
        cut = 4.0 * 1.4826 * np.median(np.abs(hv[hv < 0])) if (hv < 0).any() else np.inf
        yy, xx = np.nonzero(hv < -cut)
        if len(yy) < 20:
            continue
        if len(yy) > 3000:
            top = np.argpartition(hv[yy, xx], 3000)[:3000]
            yy, xx = yy[top], xx[top]
        dv = np.maximum(hv[yy, xx], -1.5)
        scores = {}
        for dy in range(-ry, ry + 1):
            for dx in range(-rx, rx + 1):
                py = np.clip(yy + y0 + dy - lo, 0, hi_.shape[0] - 1)
                px = np.clip(xx + dx, 0, w - 1)
                scores[dy, dx] = float((dv * np.maximum(hi_[py, px], -1.5)).sum())
        best = max(scores, key=scores.get)
        if scores[best] > 2.0 * max(np.median(list(scores.values())), 1e-9):
            shifts[b], found[b] = best, True
    if found.any():
        have = np.nonzero(found)[0]
        for b in np.nonzero(~found)[0]:
            shifts[b] = shifts[have[np.argmin(np.abs(have - b))]]
    out = np.empty_like(ir)
    for b, (dy, dx) in enumerate(shifts):
        y0, y1 = b * block, min(n, (b + 1) * block)
        rows = np.clip(np.arange(y0, y1) + dy, 0, n - 1)
        out[y0:y1] = ir[rows][:, np.clip(np.arange(w) + dx, 0, w - 1)]
    return out, shifts


def dust_mask(t, sure=0.75, maybe=0.92, grow=1):
    """uint8 mask of defects in the transmission `t`: 255 where `t` < `sure`, 128 where it is below
    `maybe` and connected (8 neighbours) to a sure place, 0 elsewhere; grown by `grow` pixels. A lone
    place below `maybe` is grain or picture left over, and is not taken."""
    soft = np.asarray(t) < maybe
    hard = np.asarray(t) < sure
    ys, x0, x1, lab = _runs(soft)
    mask = np.zeros(soft.shape, np.uint8)
    if len(ys):
        width = soft.shape[1] + 1
        sy, sx = np.nonzero(hard)
        run = np.searchsorted(ys * width + x0, sy * width + sx, side="right") - 1
        good = np.zeros(lab.max() + 1, bool)
        good[lab[run]] = True
        mask = _paint(soft.shape, ys, x0, x1, good[lab]).astype(np.uint8) * 128
    mask[hard] = 255
    return _dilate(mask, grow)


def places(mask, min_pixels=3):
    """Connected defects of `mask` (any value above 0, 8 neighbours) as [{"x", "y", "r", "pixels"}]:
    centre in pixels of the pass and radius of the circle of the same area, the shape of the editor's
    found places (app/dust.py). Places under `min_pixels` are left out."""
    ys, x0, x1, lab = _runs(np.asarray(mask) > 0)
    if not len(ys):
        return []
    n = x1 - x0
    count = np.bincount(lab, n)
    sx = np.bincount(lab, n * (x0 + x1 - 1) / 2.0)
    sy = np.bincount(lab, n * ys.astype(float))
    return [{"x": float(sx[i] / count[i]), "y": float(sy[i] / count[i]),
             "r": float(np.sqrt(count[i] / np.pi)), "pixels": int(count[i])}
            for i in range(len(count)) if count[i] >= min_pixels]


def _box(a, n, axis):
    """Mean over a box of n samples along `axis`, edges held."""
    a = np.moveaxis(np.asarray(a, np.float32), axis, 0)
    pad = np.concatenate([np.repeat(a[:1], n // 2, 0), a, np.repeat(a[-1:], n - 1 - n // 2, 0)])
    cs = np.cumsum(pad, axis=0, dtype=np.float64)
    cs = np.concatenate([np.zeros_like(cs[:1]), cs])
    return np.moveaxis(((cs[n:] - cs[:-n]) / n).astype(np.float32), 0, axis)


def _dark(a, n=15):
    """Dark side of the high-pass of `a`: min(a - local mean, 0)."""
    return np.minimum(a - _box(_box(a, n, 0), n, 1), 0)


def _dilate(a, n):
    """Maximum over a (2n+1) square."""
    for axis in (0, 1):
        b = a.copy()
        for k in range(1, n + 1):
            for sl_a, sl_b in ((slice(k, None), slice(None, -k)), (slice(None, -k), slice(k, None))):
                idx_a = [slice(None)] * 2
                idx_b = [slice(None)] * 2
                idx_a[axis], idx_b[axis] = sl_a, sl_b
                np.maximum(b[tuple(idx_a)], a[tuple(idx_b)], out=b[tuple(idx_a)])
        a = b
    return a


def _runs(m):
    """Horizontal runs of True in `m` with component numbers (8 neighbours): rows, first x, x after
    the last, label. Runs are listed row by row, so there are few of them for a sparse mask."""
    d = np.diff(np.pad(m, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    ys, x0 = np.nonzero(d == 1)
    x1 = np.nonzero(d == -1)[1]
    parent = np.arange(len(ys))

    def find(i):
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    first = np.searchsorted(ys, np.arange(m.shape[0] + 1))
    for i in range(len(ys)):
        a, b = first[ys[i] - 1] if ys[i] else 0, first[ys[i]]
        if not ys[i]:
            continue
        j = a + int(np.searchsorted(x1[a:b], x0[i], side="left"))  # first run above ending at or after x0
        while j < b and x0[j] <= x1[i]:
            parent[find(j)] = find(i)
            j += 1
    roots = np.array([find(i) for i in range(len(ys))], int)
    return ys, x0, x1, np.unique(roots, return_inverse=True)[1].ravel()


def _paint(shape, ys, x0, x1, use):
    """Boolean picture of the runs where `use` is True."""
    diff = np.zeros((shape[0], shape[1] + 1), np.int8)
    diff[ys[use], x0[use]] += 1
    diff[ys[use], x1[use]] -= 1
    return np.cumsum(diff, axis=1)[:, :-1] > 0
