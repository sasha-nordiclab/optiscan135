"""Read the blocks of `optiscan sweep` (optiscan/plustek/trials/sweep.py): level, noise from line
to line and cut-off of open light at each set of gain codes and line period.

    python3 tools/trials/sweep.py local/captures/sweep-<time>

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.

Per block and channel (red, green, blue), over the pixels that see the light:

- level: mean of the lit lines less the mean of the dark lines of the same
  gain codes and line period;
- per unit: level / (line period / 100), against the first period of the
  round. 1.00 as long as the sensor and the converter are linear;
- noise: how much a pixel differs from line to line (the median over the
  pixels of its standard deviation over the 128 lines), lit and dark;
- S/N: level / noise;
- e/count: level / (lit noise^2 - dark noise^2), the electrons a count stands
  for if the noise of the light is shot noise; electrons = level x that;
- cut: share of the samples at 65535.

A level that stops rising below 65535 with the noise falling is a pixel that
is full; a level at 65535 is the converter's end.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

LINE_PIXELS, COVERED, EDGE = 5184, 31, 100


def block(path: Path) -> np.ndarray:
    """lines x pixels x 3, the pixels that see the light, away from the ends."""
    data = np.fromfile(path, dtype="<u2").reshape(-1, LINE_PIXELS, 3)
    return data[:, COVERED + EDGE : -EDGE, :].astype(np.float64)


def measure(lit: np.ndarray, dark: np.ndarray) -> dict:
    noise = lambda a: np.median(a.std(axis=0, ddof=1), axis=0)
    level = lit.mean(axis=(0, 1)) - dark.mean(axis=(0, 1))
    lit_noise, dark_noise = noise(lit), noise(dark)
    shot = np.maximum(lit_noise**2 - dark_noise**2, 1e-9)
    return {
        "level": level, "dark_level": dark.mean(axis=(0, 1)), "noise": lit_noise, "dark_noise": dark_noise,
        "snr": level / np.maximum(lit_noise, 1e-9), "e_per_count": level / shot,
        "cut": (lit >= 65535).mean(axis=(0, 1)),
    }


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 1
    out = Path(argv[0])
    three = lambda v, f: "  ".join(f % x for x in v)
    for round_ in json.loads((out / "sweep.json").read_text())["rounds"]:
        blocks = {(b["period"], b["lit"]): b for b in round_["blocks"]}
        print("gain codes %s, offsets %s" % (round_["gains"], round_["offsets"]))
        print("period   took  |  level (r g b)        | per unit          | noise lit          | noise dark     | S/N             | e/count        | cut %")
        first = None
        for period in sorted({p for p, _ in blocks}):
            lit, dark = blocks[(period, True)], blocks[(period, False)]
            file = lambda b: out / (b["name"].replace(" ", "-") + ".bin")
            m = measure(block(file(lit)), block(file(dark)))
            unit = m["level"] / period
            first = unit if first is None else first
            # where most samples are cut off the noise says nothing
            sound = lambda v, f: "  ".join(f % x if c < 0.01 else "   -" for x, c in zip(v, m["cut"]))
            print("%5d%%  %5.2f  |  %s  |  %s  |  %s  |  %s  |  %s  |  %s  |  %s" % (
                period, lit["seconds"], three(m["level"], "%6.0f"), three(unit / first, "%4.2f"),
                three(m["noise"], "%5.1f"), three(m["dark_noise"], "%4.1f"), sound(m["snr"], "%4.0f"),
                sound(m["e_per_count"], "%4.2f"), three(m["cut"] * 100, "%4.1f")))
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
