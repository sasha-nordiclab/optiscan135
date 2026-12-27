"""Streaks along the holder: sensor pixels that read lighter or darker than
their neighbours all the way down a pass.

Needs numpy; not imported by the driver. Command line: tools/passes/stripes.py.

A pixel of the line sensor that the shading table leaves a little off draws a
streak through every frame. It is told from the picture by being there in the
whole pass: the film lines are taken in blocks of BLOCK lines, in each block a
pixel's mean is compared with its neighbours across the sensor (the mean of
REACH pixels on either side, in the logarithm, so as a ratio), and the streak of a
pixel is the median of that over all the blocks. An edge of the picture that
runs along the film is in a few blocks and falls out; so does a scratch on the
film that runs through fewer than half of the frames (it is on the film, not
in the scanner, and is not corrected here).

All this holds for a pass whose pixels across are the pixels of the sensor. A
frame of a scanner whose holder is pushed by hand (models.BY_HAND) is kept
turned, a pixel across it is a line of the carriage: what stays the same over
two such frames is the pictures, and taking it out put 0.3 % of one frame's
shapes into the other, up to 1.8 % (two frames of film at 3600). The editor
does not ask for the gains of those.

`gains(data)` gives the factor per pixel and colour that takes the streaks
out. A colour of a pixel that is more than 5 % off is taken for dead, hot or
stuck: no factor mends it, and it is drawn from the pixels on either side
instead (`apply`); tools/passes/positive.py, tools/passes/cut.py and the editor apply it.
"""

from __future__ import annotations

import numpy as np

from optiscan.film import frames

BLOCK = 256        # lines of a pass at 3600 in a block
STEP = 3           # every third line of a block is read
REACH = 15         # pixels on each side that make the neighbourhood
SKIP = 2           # pixels next to a pixel that are left out of it: a streak may be a few pixels wide
MOST = 0.05        # a factor is kept within 1 +- this
EDGE = 20          # pixels at each side of the window left alone
LEAST_BLOCKS = 20  # fewer blocks of film than this: no correction


def smooth(v: np.ndarray, reach: int = REACH, skip: int = SKIP) -> np.ndarray:
    """Mean along the first axis of the `reach` values on either side, without
    the value itself and the `skip` next to it; the ends held. (A running
    median will not do: across a smooth slope of the picture it gives the
    value itself back, and the streak with it.)"""
    pad = np.pad(v, [(reach, reach)] + [(0, 0)] * (v.ndim - 1), mode="edge").astype(np.float64)
    total = np.cumsum(np.concatenate([np.zeros((1,) + pad.shape[1:]), pad]), axis=0)
    n = len(v)
    wide = total[2 * reach + 1 : 2 * reach + 1 + n] - total[:n]
    near = total[reach + skip + 1 : reach + skip + 1 + n] - total[reach - skip : reach - skip + n]
    return (wide - near) / (2 * (reach - skip))


def streaks(data: np.ndarray, dpi: int = frames.DPI, film: tuple | None = None) -> np.ndarray | None:
    """Per pixel of the sensor and colour, the logarithm of how much lighter
    than its neighbours the pixel reads over the pass; None if the pass holds
    too little film. `data`: lines x pixels x 3 as the scanner gave them (the
    colours need not be on the same line). `film`: the pixels between which the
    film lies in the holder (models.Profile.across of the model that scanned;
    the 135's, frames.ACROSS, when not said)."""
    scale = max(1, dpi // frames.DPI)
    k = max(1, data.shape[1] // frames.WIDTH)  # a wide pass has k times the pixels across
    a, b = (v * k for v in film or frames.ACROSS)
    found = []
    for first in range(0, data.shape[0] - BLOCK * scale + 1, BLOCK * scale):
        block = data[first : first + BLOCK * scale : STEP * scale]
        film = block[:, a + 300 * k : b - 300 * k : 16 * k, frames.GREEN].mean(axis=1) >= frames.THRESHOLD
        if film.sum() < len(block) * 0.9:
            continue  # a bar of the holder is in the block
        level = np.log(np.clip(block.astype(np.float32), 1.0, None)).mean(axis=0)
        found.append(level - smooth(level))
    if len(found) < LEAST_BLOCKS:
        return None
    out = np.median(np.array(found), axis=0)
    out[: a + EDGE * k], out[b - EDGE * k :] = 0.0, 0.0  # the holder at the sides and the edge of its window are not film
    return out


def gains(data: np.ndarray, dpi: int = frames.DPI, film: tuple | None = None) -> np.ndarray:
    """Factor per pixel of the sensor and colour (pixels x 3) that takes the
    streaks out of the pass; ones where there is nothing to go by. A pixel
    whose colour is further off than MOST is not a matter of a factor (dead,
    hot or stuck): it gets NaN, and `apply` fills it in from its neighbours."""
    s = streaks(data, dpi, film)
    if s is None:
        return np.ones((data.shape[1], 3), dtype=np.float32)
    out = np.exp(-s).astype(np.float32)
    out[np.abs(out - 1.0) > MOST] = np.nan
    return out


def apply(picture: np.ndarray, g: np.ndarray) -> np.ndarray:
    """`picture` (rows = the pixels of the sensor that `g` is for, columns =
    lines, 3 colours; float) with the streaks taken out, in place: every row
    times its factor, and a colour of a row marked NaN drawn straight between
    the nearest rows on either side that are not."""
    good = ~np.isnan(g)
    picture *= np.where(good, g, 1.0)[:, None, :]
    rows = np.arange(len(g))
    for c in range(3):
        bad = rows[~good[:, c]]
        if len(bad) == 0 or good[:, c].sum() < 2:
            continue
        ok = rows[good[:, c]]
        after = np.clip(np.searchsorted(ok, bad), 1, len(ok) - 1)
        lo, hi = ok[after - 1], ok[after]
        t = np.clip((bad - lo) / (hi - lo), 0.0, 1.0).astype(picture.dtype)[:, None]
        picture[bad, :, c] = picture[lo, :, c] * (1 - t) + picture[hi, :, c] * t
    return picture
