"""Highlights and Shadows: the light or the dark places of a frame printed darker or lighter than the rest, as a print is burned in and
dodged under the enlarger.

    guide = of(d)                          the light map of a whole frame, from a small density of it
    base(guide, d, rect, print_)           how light the surroundings of every pixel of a part of the frame are, 0..1
    chain.render_wide(d, settings, ..., base=...)

A print draws its lights together: on 25 frames of a Frontier SP-500 (2026-12-30) what is lighter than 0.85 of the scale was a tenth to a half of most
pictures, and the 0.2 to 0.4 of density the scan has there came out within 0.05 of the scale. Brightness parts them again, but darkens the whole frame (its
slider stood at the end on four of the ten frames the author had corrected); the Highs of the tones and any curve take one amount off all of them, which makes white
grey and parts nothing. So the brightness is changed only where it is light round a pixel. What lies side by side in a light place is
darkened alike and keeps its differences, larger than before; the rest of the frame stays.

"Round a pixel" stops at edges: a guided filter (He, Sun, Tang 2013) in its fast form. Its two numbers, a and b, are measured on the frame made SIDE pixels
long and are laid between those pixels on a picture of any size: base = a * value + b. So the page's shader (gl.js), a small
picture, a crop at full size and the export all see the same map, whatever the size and wherever a block of rows begins."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

from . import chain

SIDE = 320      # the longer side of the picture the map is measured on, about
AROUND = 0.04   # how far round a pixel is looked, a share of the shorter side
EDGE = 0.003    # a place whose values vary less (their variance) is taken as even; more is an edge, and not looked across


class Guide(NamedTuple):
    map: np.ndarray       # (rows, columns, 2): a and b, as the page has the frame (rows turned over for a mirrored pass, not rotated)
    mirror: bool = False  # the rows of the sensor go the other way


class Print(NamedTuple):
    """What the value of a grey place in an untouched frame depends on."""
    exposure: float
    black: float
    white: float
    pivot: float


def _mean(a: np.ndarray, r: int) -> np.ndarray:
    """The mean of the (2 r + 1)² places round each; beyond the picture its edge goes on."""
    for axis in (0, 1):
        p = np.pad(a, [(r + 1, r) if k == axis else (0, 0) for k in (0, 1)], mode="edge")
        c = np.cumsum(p, axis=axis, dtype=np.float64)
        n = a.shape[axis]
        c = c - np.take(c, [0], axis=axis)
        a = (np.take(c, range(2 * r + 1, 2 * r + 1 + n), axis=axis) - np.take(c, range(n), axis=axis)) / (2 * r + 1)
    return a


def of(d: np.ndarray, print_: Print, mirror: bool = False) -> Guide:
    """The light map of a frame from a density of all of it, about SIDE pixels long."""
    y = chain.plain(np.asarray(d, dtype=np.float32) @ chain.LUMA, *print_).astype(np.float64)
    r = max(1, round(AROUND * min(y.shape)))
    mean = _mean(y, r)
    spread = np.maximum(_mean(y * y, r) - mean * mean, 0.0)
    a = spread / (spread + EDGE)
    return Guide(np.stack([_mean(a, r), _mean(mean - a * mean, r)], axis=-1).astype(np.float32), mirror)


def small(d: np.ndarray, exposure: float) -> np.ndarray:
    """A density made about SIDE pixels long, for `of`."""
    from . import develop

    return develop.smaller(d, times(d.shape), exposure)


def times(shape) -> int:
    return max(1, round(max(shape[:2]) / SIDE))


def _between(at: np.ndarray, size: int) -> tuple:
    """Shares 0..1 of a side -> the two map pixels round each and how far it is towards the second, as a texture is read (gl.LINEAR, its edge going on)."""
    x = np.clip(at * size - 0.5, 0.0, size - 1.0)
    i = np.minimum(x.astype(int), max(size - 2, 0))
    return i, np.minimum(i + 1, size - 1), (x - i).astype(np.float32)


def base(guide: Guide, d: np.ndarray, rect: tuple, print_: Print, sensor: bool = False) -> np.ndarray:
    """How light it is round every pixel of `d` (rows, columns, 3), a density at any size of the part `rect` = (u0, v0, u1, v1) of the frame, in
    shares of its columns and rows. `sensor`: the rows are those of the sensor."""
    m = guide.map[::-1] if sensor and guide.mirror else guide.map
    rows, cols = d.shape[:2]
    u = rect[0] + (np.arange(cols) + 0.5) / cols * (rect[2] - rect[0])
    v = rect[1] + (np.arange(rows) + 0.5) / rows * (rect[3] - rect[1])
    (r0, r1, fr), (c0, c1, fc) = _between(v, m.shape[0]), _between(u, m.shape[1])
    fr, fc = fr[:, None], fc[None, :]
    y, out = chain.plain(np.asarray(d, dtype=np.float32) @ chain.LUMA, *print_), []
    for k in (0, 1):
        across = m[..., k][:, c0] * (1 - fc) + m[..., k][:, c1] * fc
        out.append(across[r0] * (1 - fr) + across[r1] * fr)
    return np.clip(out[0] * y + out[1], 0.0, 1.0).astype(np.float32)


def alone(d: np.ndarray, print_: Print) -> np.ndarray:
    """base() of a picture that is a whole frame, or near it, with no map of its frame at hand; of a single place or a row of them, their own value."""
    if d.ndim != 3 or min(d.shape[:2]) < 8:
        return chain.plain(np.asarray(d, dtype=np.float32) @ chain.LUMA, *print_)
    return base(of(small(d, print_.exposure), print_), d, (0.0, 0.0, 1.0, 1.0), print_)
