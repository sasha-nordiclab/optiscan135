"""Read the passes of `optiscan backtest` (optiscan/plustek/trials/backtest.py): did a pass run
backwards over the lines of the first, and how well does it fall on the same
pixels?

    python3 tools/trials/backtest.py local/scans/<time>-backtest

Needs numpy (it comes with the extra "editor"). Nothing here talks to the scanner.

frame-1.raw ... frame-N.raw are the passes as the scanner sent them; passes.json
(when there) says which ran backwards (key "reverse"), otherwise pass 1 is
forward and pass 2 backward. A backward pass is turned round along the holder
before it is compared. The three colour rows are not brought to one line; each
channel is compared with the same channel on its own. For every pass after the
first the tool prints

- against pass 1, per channel: the shift (lines along the holder, pixels
  across; at least +-200 lines, +-4 pixels) that best matches, and the
  correlation; for a backward pass also the best correlation of the pass as it
  is, and the verdict below;
- the same against the previous pass of the same direction (does a direction
  repeat itself);
- for each of those pairs the shift in green in blocks of 200 lines along the
  holder with its correlation (the drift);
- per pass and channel the line of the largest step in the line means of the
  centre strip (the edge between the holder's bar and the picture), to a tenth
  of a line, counted along the holder (a backward pass turned round), and the
  offsets red-green and blue-green from it, along the holder and as recorded
  (in the order the lines came). Rows fixed in the sensor give offsets that
  change sign as recorded in a backward pass and stay equal along the holder;
  anything else is a finding.

For a backward pass against a forward one the table has two parts:
- flipped: the pass turned round along the holder, the shift that best matches
  the first, and the correlation there;
- unflipped: the best correlation of the pass as it is, so that a pass that
  did not run backwards is recognised;

then one line: ran backwards (the flipped copy matches, the unflipped does
not), ran forwards (the other way round), or no match. A pass that ran forwards
from the far end, over other lines, matches neither.

The comparison is made on a strip in the middle of the lines across and of
the across-pixel difference of the samples (the grain and edges of the film,
not its slow changes), the shift found by Fourier cross-correlation and then worked out exactly.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from optiscan.picture.shifts import BLOCK, CHANNELS, REACH, SKIP_LINES, STRIP, best_shift, block_shift, feature, load  # noqa: E402

GOOD = 0.25                # correlation that counts as a match
CLEAR = 0.2                # by which the better of flipped/unflipped must lead


def compare(first: np.ndarray, second: np.ndarray) -> list:
    """Per channel: (shift flipped, corr flipped, shift unflipped, corr unflipped)."""
    out = []
    for c in range(3):
        a = feature(first, c, REACH[1])
        out.append((*best_shift(a, feature(second[::-1], c, REACH[1])), *best_shift(a, feature(second, c, REACH[1]))))
    return out


def verdict(rows: list) -> str:
    flipped = float(np.mean([r[1] for r in rows]))
    plain = float(np.mean([r[3] for r in rows]))
    if flipped >= GOOD and flipped > plain + CLEAR:
        return "ran backwards"
    if plain >= GOOD and plain > flipped + CLEAR:
        return "ran forwards"
    return "no match"


def blocks(a: np.ndarray, b: np.ndarray) -> str:
    out = []
    for start in range(0, a.shape[0] - BLOCK + 1, BLOCK):
        (dy, dx), c = block_shift(a, b, start)
        out.append("%d:%+d,%+d(%.2f)" % (start + SKIP_LINES, dy, dx, c))
    return " ".join(out)


def edge(a: np.ndarray, c: int) -> float:
    """Line (to a tenth) of the largest step of the line means of the strip,
    channel c: where the mean crosses the middle of the step."""
    m = a[:, STRIP, c].astype(np.float64).mean(axis=1)
    k = 4
    step = np.array([m[i : i + k].mean() - m[i - k : i].mean() for i in range(k, len(m) - k)])
    i = int(np.argmax(np.abs(step))) + k
    before, after = m[max(0, i - 40) : max(1, i - 10)].mean(), m[i + 10 : i + 40].mean()
    mid = (before + after) / 2
    for j in range(max(1, i - 12), min(len(m), i + 12)):
        if (m[j - 1] - mid) * (m[j] - mid) <= 0 and m[j - 1] != m[j]:
            return j - 1 + (mid - m[j - 1]) / (m[j] - m[j - 1])
    return float(i)


def directions(out: Path, count: int) -> list:
    """True for a backward pass: from passes.json, else pass 1 forward, 2 backward."""
    plan = out / "passes.json"
    if plan.exists():
        passes = json.loads(plan.read_text())["passes"]
        if len(passes) == count:
            return [bool(p.get("reverse")) for p in passes]
    return [n % 2 == 1 for n in range(count)]


def table(rows: list) -> None:
    print("channel | flipped: shift (lines, pixels), correlation | unflipped: shift, correlation")
    for name, (s, c, su, cu) in zip(CHANNELS, rows):
        print("%-7s | %-20s %.3f | %-20s %.3f" % (name, s, c, su, cu))
    print("verdict: " + verdict(rows))


def main(argv) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 1
    out = Path(argv[0])
    files = sorted(out.glob("frame-*.raw"), key=lambda f: int(f.stem.split("-")[1]))
    if len(files) < 2:
        print("need at least two passes (frame-1.raw, frame-2.raw, ...) in " + str(out))
        return 1
    raw = [load(f) for f in files]
    back = directions(out, len(raw))
    print("passes: " + ", ".join("%d: %d lines %s" % (n + 1, r.shape[0], "backward" if b else "forward")
                                 for n, (r, b) in enumerate(zip(raw, back))))
    turned = [r[::-1] if b else r for r, b in zip(raw, back)]  # along the holder, forward orientation
    feats = [[feature(t, c, REACH[1]) for c in range(3)] for t in turned]
    for j in range(1, len(raw)):
        refs = [(0, "pass 1")]
        same = [i for i in range(j - 1, 0, -1) if back[i] == back[j]]
        if same:
            refs.append((same[0], "pass %d, the previous one the same way" % (same[0] + 1)))
        for i, name in refs:
            if i == j:
                continue
            print("\npass %d against %s%s" % (j + 1, name, " (turned round)" if back[j] != back[i] else ""))
            if back[j] and not back[i]:  # the table of the first version of this tool: the pass as it is too
                table(compare(raw[i], raw[j]))
            else:
                for c in range(3):
                    shift, cr = best_shift(feats[i][c], feats[j][c])
                    print("%-7s shift %s, correlation %.3f" % (CHANNELS[c], shift, cr))
            print("green blocks (first line:lines,pixels(correlation)): " + blocks(feats[i][1], feats[j][1]))
    print("\nedge of the largest step in the centre strip, line along the holder (turned round), tenths:")
    for n, t in enumerate(turned):
        e = [edge(t, c) for c in range(3)]
        print("pass %d %-8s red %.1f green %.1f blue %.1f | red-green %+.1f blue-green %+.1f | as recorded %+.1f %+.1f"
              % (n + 1, "backward" if back[n] else "forward", *e, e[0] - e[1], e[2] - e[1],
                 *((e[1] - e[0], e[1] - e[2]) if back[n] else (e[0] - e[1], e[2] - e[1]))))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
