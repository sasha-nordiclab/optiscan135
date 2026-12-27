"""Sharpness of the scanner from a pass over a razor blade lying in the holder
(`optiscan scan --open-light --exposure 1`, no film): the edge of the blade is a
step from no light to open light in the plane of the film, sharper than
anything the lens can pass, so the way the step comes out is the scanner's
own blur, apart from film and camera.

    python3 tools/passes/edge.py local/scans/<time>/pass.raw

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.

The blade has to lie a few degrees off the lines or off the pixel columns
(2 to 25 degrees): each line then meets the edge at another fraction of a
pixel, and all lines together give the step four times finer than the pixels
(the slanted edge of ISO 12233). An edge that runs along the holder measures
the sharpness across (lens and sensor); an edge that runs across the holder
measures it along (lens, sensor and the move of the holder during a line).
One blade turned a little shows one long edge and, if its end lies inside a
window, a short one for the other direction; two blades in two windows, one
turned a quarter turn, are surer.

Printed for each direction and channel, the median over the stretches of edge
found:

- rise: pixels from 10 % to 90 % of the step;
- MTF at 1/8, 1/4, 3/8 and 1/2 cycle per pixel: how much of a detail of that
  fineness is left (1/2 is the finest a 3600 dpi pass can hold);
- MTF50, MTF10: the fineness at which half and a tenth is left, in cycles per
  pixel and as the resolution of a scanner whose pixels would just hold it.
  MTF10 is about the finest detail there is to see;
- halo: the light under the blade 4 to 8, 8 to 16 and 16 to 26 pixels from
  the edge, in per cent of open light, over the level far under the blade;
- black: the level far under the blade, where no light arrives.

Then MTF50 window by window and for the two halves of the line, to see
whether the focus is the same over the holder.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

LINE_PIXELS = 5184
DPI = 3600
SHIFT = (24, 12, 0)   # lines by which red, green and blue lag behind
WINDOWS = ((3545, 8661), (8917, 14025), (14293, 19398), (19672, 24764), (25046, 30130), (30408, 35494))
ACROSS = (942, 4432)
INSET = 60            # kept off the edges of a window
TILE = 256            # a stretch of edge
STEP = 128
FINER = 4             # bins per pixel
REACH = 32            # pixels each side of the edge
SLOPES = (0.035, 0.47)  # 2 to 25 degrees
NAMES = ("red", "green", "blue")


def load(path: Path) -> np.ndarray:
    data = np.memmap(path, dtype="<u2", mode="r")
    return data[: len(data) // (LINE_PIXELS * 3) * LINE_PIXELS * 3].reshape(-1, LINE_PIXELS, 3)


def crossings(tile: np.ndarray, level: float):
    """For each row the place where it crosses `level`, or None unless every
    row crosses it exactly once."""
    smooth = (tile[:, :-2] + tile[:, 1:-1] + tile[:, 2:]) / 3
    above = smooth > level
    change = above[:, 1:] != above[:, :-1]
    if not (change.sum(axis=1) == 1).all():
        return None
    i = change.argmax(axis=1)
    rows = np.arange(len(tile))
    a, b = smooth[rows, i], smooth[rows, i + 1]
    return i + 1 + (level - a) / (b - a)


def measure(tile: np.ndarray):
    """A tile whose rows each cross one straight slanted edge: dict with the
    step `esf` (dark 0, lit 1) on `d` (pixels from the edge, dark side
    negative), `mtf` on `f` (cycles per pixel), `black` and `white`. None if
    the tile holds no such edge."""
    tile = np.asarray(tile, dtype=np.float64)
    lo, hi = np.percentile(tile, (5, 95))
    if hi - lo < 4 * tile[tile <= lo].std() + 1e-9:
        return None
    x = crossings(tile, (lo + hi) / 2)
    if x is None:
        return None
    rows = np.arange(len(tile))
    slope, at = np.polyfit(rows, x, 1)
    if not SLOPES[0] <= abs(slope) <= SLOPES[1] or np.std(x - (at + slope * rows)) > 0.35:
        return None
    cos = 1 / np.hypot(1, slope)
    d = (np.arange(tile.shape[1])[None, :] - (at + slope * rows)[:, None]) * cos
    if tile[d < -8].mean() > tile[d > 8].mean():
        d = -d
    bins = np.round((d + REACH) * FINER).astype(int)
    ok = (bins >= 0) & (bins < 2 * REACH * FINER)
    total = np.bincount(bins[ok], weights=tile[ok], minlength=2 * REACH * FINER)
    count = np.bincount(bins[ok], minlength=2 * REACH * FINER)
    if count.min() == 0:
        return None
    esf = total / count
    axis = np.arange(2 * REACH * FINER) / FINER - REACH
    black, white = esf[axis < -REACH + 6].mean(), esf[axis > REACH - 6].mean()
    esf = (esf - black) / (white - black)
    lsf = np.diff(esf) * np.hanning(len(esf) - 1)
    spectrum = np.abs(np.fft.rfft(lsf))
    f = np.fft.rfftfreq(len(lsf), 1 / FINER)
    keep = f <= 0.75
    # the bins average over a quarter pixel and the difference over another
    mtf = spectrum[keep] / spectrum[0] / np.sinc(f[keep] / FINER) ** 2
    return {"d": axis, "esf": esf, "f": f[keep], "mtf": mtf, "black": black, "white": white, "slope": slope}


def falls_to(f: np.ndarray, mtf: np.ndarray, level: float) -> float:
    """The lowest frequency at which `mtf` is down to `level`."""
    below = np.flatnonzero(mtf < level)
    if not len(below):
        return float("nan")
    i = below[0]
    return f[i - 1] + (mtf[i - 1] - level) / (mtf[i - 1] - mtf[i]) * (f[i] - f[i - 1])


def rise(d: np.ndarray, esf: np.ndarray) -> float:
    smooth = np.convolve(esf, np.ones(3) / 3, mode="same")
    return d[np.argmax(smooth > 0.9)] - d[np.argmax(smooth > 0.1)]


def summary(m: dict) -> dict:
    d, esf = m["d"], m["esf"]
    return {
        "rise": rise(d, esf),
        "at": [float(np.interp(q, m["f"], m["mtf"])) for q in (0.125, 0.25, 0.375, 0.5)],
        "mtf50": falls_to(m["f"], m["mtf"], 0.5),
        "mtf10": falls_to(m["f"], m["mtf"], 0.1),
        "halo": [100 * esf[(d >= -b) & (d < -a)].mean() for a, b in ((4, 8), (8, 16), (16, 26))],
        "black": m["black"],
        "white": m["white"],
    }


def channel(data: np.ndarray, c: int, lines: slice, pixels: slice) -> np.ndarray:
    return np.asarray(data[lines.start + SHIFT[c] : lines.stop + SHIFT[c], pixels, c], dtype=np.float64)


def edges(data: np.ndarray, report=print) -> list:
    """Every stretch of slanted edge in the windows of the pass: (direction,
    window, first line, first pixel, [summary per channel])."""
    found = []
    last = data.shape[0] - SHIFT[0]
    for w, (first, end) in enumerate(WINDOWS, 1):
        end = min(end, last)
        if end - first < 2 * INSET + TILE:
            continue
        lines, pixels = slice(first + INSET, end - INSET), slice(ACROSS[0] + INSET, ACROSS[1] - INSET)
        green = channel(data, 1, lines, pixels)
        lit = np.percentile(green[::16, ::16], 99)
        small = green[: green.shape[0] // 32 * 32, : green.shape[1] // 32 * 32].reshape(green.shape[0] // 32, 32, -1, 32).mean(axis=(1, 3))
        for i in range(0, green.shape[0] - TILE + 1, STEP):
            for j in range(0, green.shape[1] - TILE + 1, STEP):
                part = small[i // 32 : (i + TILE) // 32, j // 32 : (j + TILE) // 32]
                if part.max() < 0.7 * lit or part.min() > 0.2 * lit:
                    continue
                for direction, turn in (("across", False), ("along", True)):
                    tiles = [channel(data, c, slice(lines.start + i, lines.start + i + TILE), slice(pixels.start + j, pixels.start + j + TILE)) for c in range(3)]
                    got = [measure(t.T if turn else t) for t in tiles]
                    if all(got):
                        found.append((direction, w, lines.start + i, pixels.start + j, [summary(m) for m in got]))
                        break
        report(f"window {w}: {sum(1 for e in found if e[1] == w)} stretches of edge")
    return found


def median(values) -> float:
    values = [v for v in values if v == v]
    return float(np.median(values)) if values else float("nan")


def as_dpi(f: float) -> str:
    return "%5.3f (%4.0f dpi, %2.0f lp/mm)" % (f, 2 * f * DPI, f * DPI / 25.4)


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 1
    data = load(Path(argv[0]))
    print(f"{argv[0]}: {data.shape[0]} lines")
    found = edges(data)
    if not found:
        print("no slanted edge between dark and open light found: the blade has to lie 2 to 25 degrees off the lines or the columns")
        return 1
    for direction, what in (("across", "edge along the holder: sharpness across (lens, sensor)"), ("along", "edge across the holder: sharpness along (lens, sensor, move of the holder)")):
        here = [e for e in found if e[0] == direction]
        print(f"\n{what}: {len(here)} stretches")
        if not here:
            continue
        print("         rise   MTF at 1/8  1/4   3/8   1/2   MTF50                          MTF10                          halo % at 4-8, 8-16, 16-26 px   black  open light")
        for c in range(3):
            s = [e[4][c] for e in here]
            at = [median(x["at"][k] for x in s) for k in range(4)]
            halo = [median(x["halo"][k] for x in s) for k in range(3)]
            print("  %-5s %5.2f px     %5.2f %5.2f %5.2f %5.2f   %s   %s   %5.2f %5.2f %5.2f             %6.0f  %6.0f" % (
                NAMES[c], median(x["rise"] for x in s), *at, as_dpi(median(x["mtf50"] for x in s)), as_dpi(median(x["mtf10"] for x in s)),
                *halo, median(x["black"] for x in s), median(x["white"] for x in s)))
        print("  MTF50 of green, cycles per pixel, by place:")
        middle = (ACROSS[0] + ACROSS[1]) // 2
        for w in sorted({e[1] for e in here}):
            halves = []
            for name, test in (("pixels below %d" % middle, lambda p: p + TILE // 2 < middle), ("above", lambda p: p + TILE // 2 >= middle)):
                part = [e[4][1]["mtf50"] for e in here if e[1] == w and test(e[3])]
                halves.append("%s: %s" % (name, "%.3f (%d)" % (median(part), len(part)) if part else "none"))
            print(f"    window {w}: " + ", ".join(halves))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
