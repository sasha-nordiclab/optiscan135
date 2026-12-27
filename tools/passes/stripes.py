"""Streaks along the holder: sensor pixels that read lighter or darker than
their neighbours all the way down a pass.

    python3 tools/passes/stripes.py local/scans/<time>/pass.raw [another pass.raw ...]

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.
How the streaks are found and corrected: optiscan/picture/stripes.py.

Printed: how strong the streaks are (rms and the worst pixels, per cent of
the level) and, with several passes, how alike their streaks are: streaks of
the scanner come back at the same pixels in every pass, whichever way the
film lay.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from optiscan.film import frames  # noqa: E402
from optiscan.picture.stripes import EDGE, MOST, streaks  # noqa: E402


def load(path: Path) -> tuple[np.ndarray, int]:
    if frames.pass_width(path) != frames.WIDTH:
        raise SystemExit("%s: a wide pass is not handled here" % path)
    data = np.memmap(path, "<u2", "r")
    data = data[: len(data) // (frames.WIDTH * 3) * frames.WIDTH * 3].reshape(-1, frames.WIDTH, 3)
    return data, frames.dpi_of(data.reshape(-1))


def main(argv=None) -> int:
    paths = [Path(p) for p in (sys.argv[1:] if argv is None else argv)]
    if not paths:
        print(__doc__)
        return 1
    a, b = frames.ACROSS
    seen = []
    for path in paths:
        data, dpi = load(path)
        s = streaks(data, dpi)
        if s is None:
            print(f"{path}: too little film in the pass")
            continue
        per_cent = s[a + EDGE : b - EDGE] * 100
        seen.append(per_cent)
        print(f"{path}: streaks rms %.2f, %.2f, %.2f %% of the level (red, green, blue)" % tuple(per_cent.std(axis=0)))
        worst = np.argsort(-np.abs(per_cent).max(axis=1))[:12]
        off = np.argwhere(np.abs(np.exp(-s) - 1.0) > MOST)
        print("  dead, hot or stuck (more than %d %% off): %s" % (MOST * 100, ", ".join(
            "pixel %d %s" % (p, ("red", "green", "blue")[c]) for p, c in off) or "none"))
        for p in sorted(worst):
            print("  pixel %4d  %+5.2f %+5.2f %+5.2f" % (p + a + EDGE, *per_cent[p]))
    for i in range(len(seen)):
        for j in range(i + 1, len(seen)):
            r = [np.corrcoef(seen[i][:, c], seen[j][:, c])[0, 1] for c in range(3)]
            print(f"{paths[i].parent.name} and {paths[j].parent.name}: streaks alike %.2f, %.2f, %.2f" % tuple(r))
    return 0


if __name__ == "__main__":
    sys.exit(main())
