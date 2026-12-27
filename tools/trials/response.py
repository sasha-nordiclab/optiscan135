"""The response of the sensor on film, from the passes of `optiscan frametest`
(optiscan/plustek/trials/frametest.py): how a pass at a longer exposure reads against the passes
at the shortest one, by how many counts the sensor had collected.

    python3 tools/trials/response.py local/scans/<time>-frametest

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.

The passes come out equally bright (the shading table divides by the
exposure), so over a linear sensor the ratio of two passes is the same at
every level. A value v of the picture at exposure E was
v x E x white / table level counts above the dark level at the converter
(`white`, `table_level` of passes.json; gain codes 0, 0, 0 in the frame test).
The table has, per channel and exposure, the median ratio over the places
whose counts fall in a column. Means of 8 x 8 pixels are compared, so that a
shift of a few lines between the passes does not count.

Read a row from the left: where the ratio is level the sensor is linear, where
it falls the pixels run full. That the level part differs from 1 and between
the rows is a thing of the whole pass (see docs/protocol.md, "The frame test
on the scanner"), not of the sensor's response.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

import frametest

BLOCK = 8          # pixels a side of the means compared
STEP = 4000        # counts a column
LEAST = 300        # blocks a column needs


def blocks(a: np.ndarray) -> np.ndarray:
    h, w = a.shape[0] // BLOCK * BLOCK, a.shape[1] // BLOCK * BLOCK
    return a[:h, :w].reshape(h // BLOCK, BLOCK, w // BLOCK, BLOCK, -1).mean((1, 3))


def curve(ref: np.ndarray, cur: np.ndarray, counts_per_value: float, edges) -> list:
    """Median of cur / ref over the blocks whose counts (of `ref`, at the
    exposure of `cur`) fall between two edges; None where too few do."""
    raw = ref * counts_per_value
    row = []
    for lo, hi in zip(edges[:-1], edges[1:]):
        m = (raw >= lo) & (raw < hi)
        row.append(float(np.median(cur[m] / ref[m])) if m.sum() >= LEAST else None)
    return row


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 1
    out = Path(argv[0])
    info = json.loads((out / "passes.json").read_text())
    exposures = [p["exposure"] for p in info["passes"]]
    means = {}
    for n, e in enumerate(exposures, 1):
        means.setdefault(e, []).append(blocks(frametest.part(frametest.load(out / f"frame-{n}.raw"))))
    means = {e: sum(v) / len(v) for e, v in means.items()}
    shortest = min(means)
    edges = np.arange(0, 64001, STEP)
    print("gain codes %s; against exposure %g; columns: thousands of counts above the dark level, from"
          % (info["gains"], shortest))
    print("             " + " ".join("%5d" % (lo // 1000) for lo in edges[:-1]))
    for c, name in enumerate(("red", "green", "blue")):
        for e in sorted(means):
            if e == shortest:
                continue
            row = curve(means[shortest][:, :, c], means[e][:, :, c], e * info["white"][c] / info["table_level"][c], edges)
            print("%-5s at %-4g  " % (name, e) + " ".join("  -  " if r is None else "%5.3f" % r for r in row))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
