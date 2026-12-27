"""Read the passes of `optiscan frametest` (optiscan/plustek/trials/frametest.py): for every
exposure the noise, the places past the converter's range and the level
against the first pass, per channel; and whether two passes fall on the same
pixels.

    python3 tools/trials/frametest.py local/scans/<time>-frametest

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.

The passes come out equally bright (the shading table divides by the
exposure), so a place of the film has the same value in all of them but for
the noise and for what was cut off. A sample that ran out of the converter's
range reads (65535 - dark) x table gain, which is lower the longer the
exposure: `ceiling` below, from the levels in passes.json.

- shift: the move (lines, pixels) of the second pass of a pair against the
  first that makes them most alike, and how alike they are there and
  unmoved (correlation of the green channel);
- noise: two passes with the same exposure differ by the noise alone; the
  spread of their difference / sqrt 2 (from the median, so that edges of a
  picture slightly moved do not count), in per cent of the level, for the
  thin places of the film (the brightest tenth of the first pass), the middle
  and the dense ones (the darkest tenth);
- cut: share of the samples within 2 % of the ceiling;
- level: against the first pass, over the places cut off in neither;
- last, per channel: the noise of the dense places against the exposure, how
  much of the gain of more light is really there, and the shortest exposure
  whose noise is within 10 % of the lowest: longer than that costs time and
  gives little.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

LINE_PIXELS = 5184
PIXELS = slice(1000, 4380)  # inside the window of the holder across
SKIP_LINES = 300            # the bar of the holder and the edge of the window
REACH = (3, 2)              # lines, pixels a pass may lie off another
MOST_CUT = 0.001            # share of a channel past the range that an exposure may have and still count
WITHIN = 1.10               # an exposure is long enough when its noise is within this of the lowest


def load(path: Path) -> np.ndarray:
    data = np.memmap(path, dtype="<u2", mode="r")
    return data[: len(data) // (LINE_PIXELS * 3) * LINE_PIXELS * 3].reshape(-1, LINE_PIXELS, 3)


def part(a: np.ndarray, dy: int = 0, dx: int = 0) -> np.ndarray:
    m = max(REACH)
    return a[SKIP_LINES + m + dy : a.shape[0] - m + dy, PIXELS.start + dx : PIXELS.stop + dx, :].astype(np.float64)


def shift(a: np.ndarray, b: np.ndarray) -> tuple:
    """((lines, pixels) of b against a where the green channels agree best,
    correlation there, correlation unmoved)."""
    ref = part(a)[::2, ::2, 1]
    ref = ref - ref.mean()
    found = {}
    for dy in range(-REACH[0], REACH[0] + 1):
        for dx in range(-REACH[1], REACH[1] + 1):
            other = part(b, dy, dx)[::2, ::2, 1]
            other = other - other.mean()
            found[(dy, dx)] = float((ref * other).sum() / np.sqrt((ref**2).sum() * (other**2).sum()))
    best = max(found, key=found.get)
    if found[best] - found[(0, 0)] < 1e-4:  # no better than unmoved
        best = (0, 0)
    return best, found[best], found[(0, 0)]


def spread(d: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(d - np.median(d))))


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 1
    out = Path(argv[0])
    info = json.loads((out / "passes.json").read_text())
    exposures = [p["exposure"] for p in info["passes"]]
    passes = [load(out / f"frame-{n}.raw") for n in range(1, len(exposures) + 1)]
    dark = {float(n): v for n, v in info["dark"].items()}  # an exposure may lie between the whole ones
    ceiling = lambda n: [(65535 - dark[n][c]) * info["table_level"][c] / n / max(info["white"][c], 1) for c in range(3)]
    print("gain codes %s, white lines %s, %d lines a pass" % (info["gains"], info["white"], passes[0].shape[0]))

    first = part(passes[0])
    edges = [np.quantile(first[::4, ::4, c], [0.1, 0.45, 0.55, 0.9]) for c in range(3)]
    zones = {
        "thin": [first[:, :, c] >= edges[c][3] for c in range(3)],
        "middle": [(first[:, :, c] >= edges[c][1]) & (first[:, :, c] <= edges[c][2]) for c in range(3)],
        "dense": [first[:, :, c] <= edges[c][0] for c in range(3)],
    }
    print("levels of the first pass (r g b): thin %s, dense %s" % (
        [int(e[3]) for e in edges], [int(e[0]) for e in edges]))
    print()

    cut_first = [first[:, :, c] >= 0.98 * ceiling(exposures[0])[c] for c in range(3)]
    cut_share = {}
    print("pass  exposure | ceiling (r g b)        | cut %             | level against pass 1")
    for n, (a, e) in enumerate(zip(passes, exposures), 1):
        p, top = part(a), ceiling(e)
        cut = [p[:, :, c] >= 0.98 * top[c] for c in range(3)]
        keep = [~cut[c] & ~cut_first[c] for c in range(3)]
        level = [p[:, :, c][keep[c]].mean() / max(first[:, :, c][keep[c]].mean(), 1e-9) if keep[c].any() else float("nan")
                 for c in range(3)]
        cut_share[e] = [float(c.mean()) for c in cut]
        print("%4d  %8g | %s | %s | %s" % (
            n, e, "  ".join("%6.0f" % t for t in top), "  ".join("%5.1f" % (100 * c.mean()) for c in cut),
            "  ".join("%5.3f" % v for v in level)))
    print()

    dense = [{}, {}, {}]  # per channel: exposure -> noise of the dense places, where little is cut off
    print("pair   exposure | shift (lines, pixels), alike there / unmoved | noise in per cent of the level: thin (r g b) | middle | dense")
    for i in range(len(passes) - 1):
        if exposures[i] != exposures[i + 1] or passes[i].shape != passes[i + 1].shape:
            continue
        best, there, unmoved = shift(passes[i], passes[i + 1])
        a, b = part(passes[i]), part(passes[i + 1], *best)
        top = ceiling(exposures[i])
        cells = []
        for zone in ("thin", "middle", "dense"):
            row = []
            for c in range(3):
                mask = zones[zone][c] & (a[:, :, c] < 0.98 * top[c]) & (b[:, :, c] < 0.98 * top[c])
                if mask.sum() < 1000:
                    row.append("  cut")
                    continue
                level = (a[:, :, c][mask].mean() + b[:, :, c][mask].mean()) / 2
                noise = 100 * spread(a[:, :, c][mask] - b[:, :, c][mask]) / np.sqrt(2) / level
                row.append("%5.2f" % noise)
                if zone == "dense" and cut_share[exposures[i]][c] <= MOST_CUT:
                    dense[c][exposures[i]] = noise
            cells.append("  ".join(row))
        print("%d, %d  %8g | %s  %.4f / %.4f | %s | %s | %s" % (
            i + 1, i + 2, exposures[i], best, there, unmoved, *cells))
    print()
    print("noise of the dense places against the exposure, where no more than %.1f %% of the channel is cut off;" % (100 * MOST_CUT))
    print("x sqrt: what is left of the gain the light alone would give since the shortest exposure (1.00: all of it,")
    print("below: something else is seen, the grain of the film or the sensor)")
    for c, name in enumerate(("red", "green", "blue")):
        if not dense[c]:
            print("%-5s  no pair of passes without cut-off" % name)
            continue
        first = min(dense[c])
        steps = ["%g: %.2f %% (x sqrt %.2f)" % (e, n, dense[c][first] / n / np.sqrt(e / first)) for e, n in sorted(dense[c].items())]
        lowest = min(dense[c].values())
        enough = min(e for e, n in dense[c].items() if n <= lowest * WITHIN)
        print("%-5s  %s -> exposure %g is within %d %% of the lowest noise" % (
            name, ",  ".join(steps), enough, round(100 * (WITHIN - 1))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
