"""How far one pass lies from another over the same film: the shift in lines and pixels that best matches the two.

Used where passes are joined (merge.py, place.py) and where the trial of a backward pass is read (tools/trials/backtest.py). Compared is a
strip in the middle of the lines, by the across-pixel difference of its samples (the grain and edges of the film, not its slow
changes); the shift is found by Fourier cross-correlation and then worked out exactly.

A caller with passes of another resolution sets STRIP, SKIP_LINES, BLOCK and BLOCK_REACH for the time of its join
(app/scanning/joins.py). Needs numpy.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

LINE_PIXELS = 5184
STRIP = slice(2300, 2700)  # across the holder, inside the window
SKIP_LINES = 100
REACH = (200, 4)           # lines, pixels
GOOD = 0.25                # correlation that counts as a match


def load(path: Path, width: int = LINE_PIXELS) -> np.ndarray:
    """The pass `path`, lines of `width` pixels (10368 for both rows of the sensor kept)."""
    data = np.memmap(path, dtype="<u2", mode="r")
    return data[: len(data) // (width * 3) * width * 3].reshape(-1, width, 3)


def feature(a: np.ndarray, c: int, margin: int) -> np.ndarray:
    """Across-pixel difference of channel c on the strip, with `margin`
    pixels to each side for the search across."""
    x = a[SKIP_LINES:, STRIP.start - margin : STRIP.stop + margin, c].astype(np.float64)
    return np.diff(x, axis=1)


def corr(a: np.ndarray, b: np.ndarray, dy: int, dx: int, margin: int) -> float:
    """Correlation of b moved by (dy, dx) against a, on what both have."""
    n = min(a.shape[0], b.shape[0])
    lo, hi = max(0, -dy), min(n, n - dy)
    if hi - lo < 200:
        return -1.0
    w = a.shape[1] - 2 * margin
    x = a[lo:hi, margin : margin + w]
    y = b[lo + dy : hi + dy, margin + dx : margin + dx + w]
    x, y = x - x.mean(), y - y.mean()
    return float((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum() + 1e-12))


def best_shift(a: np.ndarray, b: np.ndarray, reach=REACH, margin: int = REACH[1]) -> tuple:
    """((lines, pixels), correlation): the shift of b against a within
    `reach`, found by Fourier cross-correlation of the two (padded, mean
    removed) and then worked out exactly at the best few places."""
    h, w = a.shape[0], a.shape[1]
    x, y = a - a.mean(), b - b.mean()
    size = (h + 2 * reach[0], w)
    full = np.fft.irfft2(np.fft.rfft2(x, size) * np.conj(np.fft.rfft2(y, size)), size)  # full[k] ~ sum x[i] y[i - k]
    lags = [(dy, dx) for dy in range(-reach[0], reach[0] + 1) for dx in range(-reach[1], reach[1] + 1)]
    # b moved by (dy, dx) against a is what corr() takes: y[i + dy, j + dx] with x[i, j]: lag (-dy, -dx)
    top = sorted(lags, key=lambda l: -full[-l[0] % size[0], -l[1] % size[1]])[:5]
    found = {l: corr(a, b, l[0], l[1], margin) for l in top}
    best = max(found, key=found.get)
    return best, found[best]


# ---- in blocks along the holder: the drift ----------------------------------

BLOCK = 200
BLOCK_REACH = 130
CHANNELS = ("red", "green", "blue")


def block_shift(a: np.ndarray, b: np.ndarray, start: int, margin: int = REACH[1]) -> tuple:
    """((lines, pixels), correlation) of the BLOCK lines of a from `start`
    against b, b moved by the shift within BLOCK_REACH lines and `margin`
    pixels; found by Fourier cross-correlation, the best few worked out."""
    end = start + BLOCK
    lo, hi = max(0, start - BLOCK_REACH), min(b.shape[0], end + BLOCK_REACH)
    if end > a.shape[0] or hi - lo < BLOCK:
        return (0, 0), -1.0
    x = a[start:end, margin : a.shape[1] - margin]
    x = x - x.mean()
    y = b[lo:hi] - b[lo:hi].mean()
    size = (hi - lo + BLOCK, y.shape[1] + x.shape[1])
    full = np.fft.irfft2(np.fft.rfft2(y, size) * np.conj(np.fft.rfft2(x, size)), size)  # full[k] = sum x[i] y[i + k]
    lags = [(k, j) for k in range(0, hi - lo - BLOCK + 1) for j in range(2 * margin + 1)]
    top = sorted(lags, key=lambda l: -full[l])[:5]
    best = (0, 0), -1.0
    for k, j in top:
        w = y[k : k + BLOCK, j : j + x.shape[1]]
        w = w - w.mean()
        c = float((x * w).sum() / np.sqrt((x * x).sum() * (w * w).sum() + 1e-12))
        if c > best[1]:
            best = (lo + k - start, j - margin), c
    return best
