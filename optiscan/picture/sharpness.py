"""How sharp a scanned frame really is, from its own detail.

Needs numpy; not imported by the driver. Nothing here talks to the scanner.

A blind measure: no target, no edge. The grain and the detail of the film
reach the picture through the scanner's optics, so the spectrum of the
picture falls where the scanner stops passing detail, and below the noise of
the scanner it falls no further. The cut-off found here is where the picture
spectrum meets that floor. It says what the scanner gave on this frame, not
what the film held: a frame without fine detail reads soft. Earlier by-hand
analysis of passes at 3600 dpi found film grain sinking into the noise at
about 0.40 to 0.42 cycles per pixel (docs/protocol.md, "Sharpness from a
blade"); that is the neighbourhood to expect.

The measure, per picture axis:

1. green channel of a centred crop (CROP pixels at most), log of the samples
   (density, so that grain is an even signal);
2. tiles of TILE x TILE at half-tile steps, Hann window, mean removed,
   power spectra averaged;
3. a 1-D spectrum: the 2-D one averaged over the lowest BAND frequencies of
   the other axis, then smoothed over SMOOTH bins;
4. floor = mean power at FLOOR_FROM..0.5 cycles per pixel;
5. cut-off = the first frequency, going up from LOWEST, where the power falls
   below FACTOR x floor and stays there for HOLD bins.

`status`: "cutoff" (found), "full" (the power never falls below FACTOR x
floor: detail reaches the pixel pitch, the scanner is not what limits the
picture), "none" (not even the lowest frequencies are above FACTOR x floor:
white noise, or nothing in the picture), "flat" (no variation at all), "small"
(the picture is smaller than a tile). ASSUMPTIONS, not verified on a target:
the grain and detail spectrum is at least FACTOR x the noise up to the real
cut-off; the noise is white; the floor band holds no detail.
"""

from __future__ import annotations

import numpy as np

from optiscan.film import frames

from . import negative

CROP = 2048
TILE = 256
BAND = 6           # low frequency bins of the other axis averaged for a 1-D spectrum (0.023 cycles per pixel)
SMOOTH = 5         # bins of the moving mean
FLOOR_FROM = 0.45  # cycles per pixel
FACTOR = 2.0
LOWEST = 0.03      # cycles per pixel where the search upward starts
HOLD = 3           # bins that must stay below FACTOR x floor
PLANE = 1          # green
TINY = 1e-12


pitch_dpi = frames.pitch_dpi


def power(plane: np.ndarray, tile: int = TILE) -> np.ndarray | None:
    """Mean power spectrum (tile x (tile // 2 + 1), axis 0 = picture rows,
    axis 1 = picture columns) of the tiles of `plane` with a Hann window; None
    if the plane is smaller than a tile."""
    h, w = plane.shape
    if h < tile or w < tile:
        return None
    win = np.outer(np.hanning(tile), np.hanning(tile))
    step = tile // 2
    total, n = 0.0, 0
    for y in range(0, h - tile + 1, step):
        row = np.stack([plane[y : y + tile, x : x + tile] for x in range(0, w - tile + 1, step)])
        row = row - row.mean(axis=(1, 2), keepdims=True)
        total = total + (np.abs(np.fft.rfft2(row * win)) ** 2).sum(axis=0)
        n += len(row)
    return total / n


def smooth(v: np.ndarray, width: int = SMOOTH) -> np.ndarray:
    kernel = np.ones(width) / width
    padded = np.concatenate([np.full(width // 2, v[0]), v, np.full(width // 2, v[-1])])
    return np.convolve(padded, kernel, mode="valid")


def spectra(p: np.ndarray) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(frequencies in cycles per pixel, spectrum across = along the rows,
    spectrum along the columns) from the 2-D power."""
    tile = p.shape[0]
    f = np.arange(tile // 2 + 1) / tile
    rows_axis = np.fft.fftfreq(tile)
    # axis 0 of p is the full-complex axis (rows); axis 1 the half one (columns)
    low_rows = np.abs(rows_axis) <= (BAND / tile)
    along_rows = p[low_rows].mean(axis=0)               # the spectrum of the columns' direction, rows' lows averaged
    along_cols = p[:, : BAND + 1].mean(axis=1)           # the spectrum of the rows' direction, columns' lows averaged
    # fold the signed frequencies of axis 0 onto 0..0.5
    order = np.abs(np.fft.fftfreq(tile) * tile).astype(int)
    across = np.zeros(tile // 2 + 1)
    count = np.zeros(tile // 2 + 1)
    np.add.at(across, order, along_cols)
    np.add.at(count, order, 1)
    return f, smooth(across / count), smooth(along_rows)


def cutoff(f: np.ndarray, s: np.ndarray) -> dict:
    """The cut-off of one 1-D spectrum, as the module's docstring says."""
    floor = float(s[f >= FLOOR_FROM].mean())
    if s.max() <= TINY or floor <= TINY:
        return {"status": "flat", "cutoff": None, "floor": floor}
    start = int(np.searchsorted(f, LOWEST))
    top = int(np.searchsorted(f, FLOOR_FROM))
    above = s >= FACTOR * floor
    if not above[start]:
        return {"status": "none", "cutoff": None, "floor": floor}
    for i in range(start, top):
        if not above[i : i + HOLD].any() and i + HOLD <= len(s):
            return {"status": "cutoff", "cutoff": round(float(f[i - 1]), 4), "floor": floor}
    return {"status": "full", "cutoff": 0.5, "floor": floor}


def analyse(plane: np.ndarray) -> dict:
    """Per axis of a log-density plane: {"across": ..., "along": ...}; rows of
    the plane are across the sensor, columns along the film."""
    p = power(plane)
    if p is None:
        return {"across": {"status": "small", "cutoff": None}, "along": {"status": "small", "cutoff": None}}
    f, across, along = spectra(p)
    return {"across": cutoff(f, across), "along": cutoff(f, along)}


def crop_window(window, dpi: int, width: int, crop: int = CROP) -> tuple[int, int, int, int]:
    """The centred part of a frame's window (lines, pixels) that makes a
    picture of at most crop x crop pixels."""
    x0, x1, y0, y1 = window
    across, along = frames.picture_steps(dpi, width)
    n_along, n_across = min(crop, (x1 - x0) // along), min(crop, (y1 - y0) // across)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    a, b = cx - n_along * along // 2, cy - n_across * across // 2
    return a, a + n_along * along, b, b + n_across * across


def measure_frame(data: np.ndarray, window, dpi: int, mirror: bool = False, gains=None) -> dict:
    """The sharpness of a frame of a pass (`data` as the app holds it: lines,
    pixels, 3): the crop is cut with negative.window, so the streak gains are
    applied as in the previews, and nothing is binned."""
    width = data.shape[1]
    picture = negative.window(data, *crop_window(window, dpi, width), dpi, mirror, gains)
    plane = np.log(np.clip(picture[..., PLANE], 1.0, None))
    pitch = pitch_dpi(dpi, width)
    out = {"nominal_dpi": pitch, "scan_dpi": dpi, "crop": list(plane.shape),
           "axes": "across = across the sensor (picture rows); along = along the film travel (picture columns)"}
    for axis, r in analyse(plane).items():
        r["detail_dpi"] = (round(r["cutoff"] / 0.5 * pitch) if r["cutoff"] is not None else None)
        out[axis] = r
    return out
