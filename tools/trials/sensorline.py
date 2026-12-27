"""Look at a white line taken at sensor speed 1 (`optiscan calibrate
--sensor-speed 1`, white-line.bin of 62208 bytes): does the sensor give 10368
different pixels, or 5184 twice?

    python3 tools/trials/sensorline.py local/captures/calibrate-<time>-speed1/white-line.bin [white-line.bin of a speed 2 run]

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.

A sensor of two rows set half a pixel apart gives neighbours that differ by
the noise and the unevenness of two pixels each; a sensor read twice as fast
with nothing more to give repeats pixels or mixes neighbours, and pairs then
differ less than pixels across a pair boundary. Over open light this is the
only sign there is: the picture itself needs a pass.
"""

from __future__ import annotations

import sys

import numpy as np


def line(path: str) -> np.ndarray:
    data = np.fromfile(path, dtype="<u2")
    return data[: len(data) // 3 * 3].reshape(-1, 3).astype(np.float64)


def main(argv) -> int:
    if not argv:
        print(__doc__)
        return 1
    a = line(argv[0])
    n = len(a)
    print("%d pixels; mean %s, least %s, most %s" % (n, a.mean(0).round().tolist(), a.min(0).tolist(), a.max(0).tolist()))
    dark = np.flatnonzero(a[:200, 1] < a[:, 1].mean() / 4)
    print("covered pixels at the start: %d (31 at speed 2)" % (dark.max() + 1 if len(dark) else 0))
    lit = a[200 : n // 2 * 2 - 200]
    lit = lit[: len(lit) // 2 * 2]
    smooth = np.stack([np.convolve(lit[:, c], np.ones(33) / 33, mode="same") for c in range(3)], axis=1)
    r = (lit / smooth - 1)[40:-40]
    within = np.abs(r[0::2] - r[1::2]).mean(0)        # pixels 2k and 2k + 1
    across = np.abs(r[1:-1:2] - r[2::2]).mean(0)      # pixels 2k + 1 and 2k + 2
    print("unevenness from pixel to pixel, rms %%: %s" % (r.std(0) * 100).round(3).tolist())
    print("mean difference of neighbours, %%: within a pair %s, across pairs %s" % ((within * 100).round(3).tolist(), (across * 100).round(3).tolist()))
    print("even pixels against odd, mean level ratio: %s" % (lit[0::2].mean(0) / lit[1::2].mean(0)).round(4).tolist())
    ratio = within / across
    print("within / across: %s  (near 1: every pixel its own; well below 1: pairs repeat)" % ratio.round(2).tolist())
    if len(argv) > 1:
        b = line(argv[1])
        print("speed 2 line: %d pixels, mean %s; speed 1 / speed 2 level: %s" % (len(b), b.mean(0).round().tolist(), (a[200:-200].mean(0) / b[100:-100].mean(0)).round(3).tolist()))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
