#!/usr/bin/env python3
"""Say which holder a stored pass shows and where its frames lie, found by the picture (optiscan/film/framefind.py).

    .venv/bin/python tools/passes/framefind.py <pass.raw> [...] [--positive] [--dpi N] [--across-dpi N]

Nothing here talks to the scanner. The width of a line, and for a pass that is not ours its resolutions, come from
the .json beside the file (line_pixels, dpi, across_dpi). Beside each frame: its length in mm, what bounds it
(holder, gap, light, data, grid) and how sure the finder is; then the windows frames.find_windows gives today.
"""

import argparse
import json
import mmap
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from optiscan.film import framefind, frames  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("passes", nargs="+", type=Path)
    parser.add_argument("--positive", action="store_true", help="slide film: no search for clear gaps")
    parser.add_argument("--dpi", type=int, help="lines per inch along the holder (told by the line count otherwise)")
    parser.add_argument("--across-dpi", type=int, help="pixels per inch across, for a pass that is not ours")
    args = parser.parse_args()
    for raw in args.passes:
        raw = raw / "pass.raw" if raw.is_dir() else raw
        side = raw.with_suffix(".json")
        try:
            info = json.loads(side.read_text())
        except (OSError, ValueError):
            info = {}
        width = int(info.get("line_pixels", frames.WIDTH))
        with open(raw, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as mm:
            samples = frames.words(memoryview(mm), width)
            dpi = args.dpi or info.get("dpi") or frames.dpi_of(samples, width)
            across = args.across_dpi or info.get("across_dpi")
            found = framefind.find_frames(samples, dpi, width, negative=not args.positive, across_dpi=across)
            holes = "not in the pass" if found.holes is None else found.holes
            print(f"{raw}: {frames.line_count(samples, width)} lines at {dpi} dpi, {width} pixels a line")
            print(f"  holder: {found.holder} (sure {found.holder_confidence}), holes of the tab: {holes}, "
                  f"channel pixels {found.channel[0]}-{found.channel[1]}" + (", FALLBACK to the fixed windows" if found.fallback else ""))
            print("  film seen at lines " + ", ".join(f"{a}-{b}" for a, b in found.openings))
            for number, frame in enumerate(found.frames, 1):
                print(f"  frame {number}: lines {frame.first}-{frame.last}, pixels {frame.p0}-{frame.p1}, "
                      f"{(frame.last - frame.first) / dpi * 25.4:.1f} mm, {frame.start} to {frame.end}, sure {frame.confidence}")
            for a, b, quality in found.gaps:
                print(f"  gap: lines {a}-{b}, {(b - a) / dpi * 25.4:.1f} mm, clear {quality}")
            for note in found.notes:
                print(f"  note: {note}")
            if width % frames.WIDTH == 0 and not across:
                print(f"  frames.find_windows: {frames.find_windows(samples, dpi, width)}")
            samples.release()
    return 0


if __name__ == "__main__":
    sys.exit(main())
