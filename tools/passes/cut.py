"""Cut the frames out of the picture of a whole pass, and turn them.

    python3 tools/passes/cut.py local/scans/<time>/strip.tif [--out DIR]

strip.tif is what `optiscan scan --strip` writes (or `optiscan frames --strip` from
a stored pass.raw): the whole pass as one picture, a row a pixel of the sensor,
a column a line of the pass. Needs numpy (it comes with the extra "editor"). Nothing
here talks to the scanner.

The frames are found by the picture (optiscan/film/framefind.py, as the editor
finds them): with the strip holder its six windows as `optiscan frames` finds
them (optiscan/film/frames.py), so the pictures are the same as its frame-N.tif;
with another holder (a panorama, slides) the frames as found. What can be
asked for:

--holder H       auto (the default), strip (the six windows, as before
                 2026-12-18), panorama or slides

--frames 1,3     only these frames
--margin N       N pixels more on every side: the bars of the holder and the
                 edge of the film come into the picture
--mirror         mirror across the film, for a film that lay the other side up
--rotate N       turn by 90, 180 or 270 degrees clockwise, after the mirror
--lines          keep every line and pixel instead of averaging the finer
                 direction down to the other (a pass at 7200: two lines to
                 one; a pass of 10368 pixels a line at 3600: two pixels to
                 one); pixels are then not square
--bin N          average N x N pixels
--destripe       take out the streaks along the holder: sensor pixels that
                 read lighter or darker than their neighbours through the
                 whole pass (optiscan/picture/stripes.py)

Output: frame-1.tif ... (16-bit, linear, as scanned) into --out, by default
next to the strip.
"""

from __future__ import annotations

import argparse
import struct
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from optiscan.core import tiff  # noqa: E402
from optiscan.film import framefind, frames  # noqa: E402
from optiscan.picture import stripes  # noqa: E402


def load(path: Path) -> tuple[np.ndarray, int]:
    """(the picture as written by optiscan/core/tiff.py, rows x columns x 3, mapped
    from the file; lines per inch along it)."""
    with open(path, "rb") as f:
        head = f.read(4096)
    if head[:4] != b"II*\x00":
        raise ValueError(f"{path}: not a TIFF of this driver")
    at = struct.unpack_from("<L", head, 4)[0]
    tags = {}
    for i in range(struct.unpack_from("<H", head, at)[0]):
        tag, kind, count = struct.unpack_from("<HHL", head, at + 2 + 12 * i)
        tags[tag] = struct.unpack_from("<H" if kind == 3 and count == 1 else "<L", head, at + 10 + 12 * i)[0]
    if tags.get(259) != 1 or tags.get(277) != 3 or struct.unpack_from("<H", head, tags[258])[0] != 16:
        raise ValueError(f"{path}: not uncompressed 16-bit RGB")
    dpi = struct.unpack_from("<L", head, tags[282])[0]
    return np.memmap(path, "<u2", "r", tags[273], (tags[257], tags[256], 3)), dpi


def find_windows(strip: np.ndarray, dpi: int, off: int = 0) -> list[tuple[int, int, int, int]]:
    """As frames.find_windows, on the picture of the pass: (first line, line
    after the last, first pixel, pixel after the last) of each window. `off`:
    lines the holder lies after its usual place."""
    lines = strip.shape[1]
    k = max(1, strip.shape[0] // frames.WIDTH)
    a, b = frames.ACROSS[0] * k, frames.ACROSS[1] * k
    reach = frames.SEARCH_LINES * dpi // frames.DPI
    inset, step = 300 * dpi // frames.DPI, max(1, 64 * dpi // frames.DPI)

    def along(i: int) -> float:
        return float(strip[a + 300 * k : b - 300 * k : 32 * k, min(max(i, 0), lines - 1), frames.GREEN].mean())

    found = []
    for first, last in ((max(0, v + off), w + off) for v, w in frames._windows(dpi)):
        if last + reach >= lines:
            break
        x0, x1 = frames._edges(along, first, last, reach)
        rows = np.arange(x0 + inset, x1 - inset, step)

        def across(p: int) -> float:
            return float(strip[p, rows, frames.GREEN].mean())

        found.append((x0, x1, *frames._edges(across, a, b, frames.SEARCH_PIXELS * k)))
    return found


def found_windows(strip: np.ndarray, dpi: int, holder: str = "auto") -> tuple[list, dict]:
    """(windows, about) as framefind.frame_windows finds them in the picture of the pass; where those are the windows
    of the strip holder, find_windows' above (the same windows as before). The picture's colours are brought to one
    line already: it is laid out as a pass again, its green where a pass has it (a copy of the whole pass)."""
    if holder == "strip":
        return find_windows(strip, dpi), {"holder": framefind.STRIP, "chosen": holder, "fallback": False, "grid": True}
    lag = frames.shift(dpi)
    width = strip.shape[0]
    lines = np.zeros((strip.shape[1] + max(lag), width, 3), "<u2")
    lines[lag[frames.GREEN] : lag[frames.GREEN] + strip.shape[1]] = strip.transpose(1, 0, 2)
    samples = frames.words(memoryview(lines), width)  # Python ints, as frames.find_windows sums them
    windows, about = framefind.frame_windows(samples, dpi, width, holder)
    samples.release()
    del lines
    if about.get("grid"):  # the strip holder, or nothing found: the windows as before
        return find_windows(strip, dpi, about.get("along", 0)), about
    return [tuple(w) for w in windows], about


def picture(strip: np.ndarray, window, dpi: int, margin: int = 0, mirror: bool = False, rotate: int = 0,
            lines: bool = False, bin_by: int = 1, gains: np.ndarray | None = None) -> tuple[np.ndarray, int, int]:
    """(the frame as uint16 rows x columns x 3, its resolution across the
    picture, its resolution down it). `gains`: a factor per sensor pixel and
    colour that takes the streaks out (optiscan/picture/stripes.py)."""
    x0, x1, y0, y1 = window
    down = frames.DPI * max(1, strip.shape[0] // frames.WIDTH)  # resolution down the picture
    across, along = (1, 1) if lines else (max(1, down // dpi) if down > frames.DPI else 1, max(1, dpi // down))
    lines_per_pixel = max(1, dpi // frames.DPI)
    x0, x1 = max(0, x0 - margin * lines_per_pixel), min(strip.shape[1], x1 + margin * lines_per_pixel)
    y0, y1 = max(0, y0 - margin * across), min(strip.shape[0], y1 + margin * across)
    out = np.asarray(strip[y0:y1, x0:x1])
    if gains is not None:
        out = np.clip(np.rint(stripes.apply(out.astype(np.float32), gains[y0:y1])), 0, 65535).astype(np.uint16)
    across_dpi, down_dpi = dpi, down
    if along > 1:
        n = out.shape[1] // along * along
        out = out[:, :n].reshape(out.shape[0], n // along, along, 3).astype(np.uint32).sum(axis=2) // along
        across_dpi = down
    if across > 1:
        n = out.shape[0] // across * across
        out = out[:n].reshape(n // across, across, out.shape[1], 3).astype(np.uint32).sum(axis=1) // across
        down_dpi = dpi
    if bin_by > 1:
        h, w = out.shape[0] // bin_by * bin_by, out.shape[1] // bin_by * bin_by
        out = out[:h, :w].reshape(h // bin_by, bin_by, w // bin_by, bin_by, 3).astype(np.uint32).sum(axis=(1, 3)) // bin_by**2
        across_dpi, down_dpi = across_dpi // bin_by, down_dpi // bin_by
    if mirror:
        out = out[::-1]
    if rotate:
        out = np.rot90(out, -rotate // 90)
        if rotate in (90, 270):
            across_dpi, down_dpi = down_dpi, across_dpi
    return np.ascontiguousarray(out, dtype="<u2"), across_dpi, down_dpi


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("strip", type=Path, help="strip.tif of a scan")
    parser.add_argument("--out", type=Path, help="directory for the pictures (default: next to the strip)")
    parser.add_argument("--frames", help="only these frames, as 1,3")
    parser.add_argument("--margin", type=int, default=0, help="pixels more on every side")
    parser.add_argument("--mirror", action="store_true", help="mirror across the film, for a film that lay the other side up")
    parser.add_argument("--rotate", type=int, default=0, choices=(0, 90, 180, 270), help="degrees clockwise, after the mirror")
    parser.add_argument("--lines", action="store_true", help="a pass at 7200: keep every line instead of averaging two to one")
    parser.add_argument("--destripe", action="store_true", help="take out the streaks along the holder (optiscan/picture/stripes.py)")
    parser.add_argument("--bin", type=int, default=1, choices=(1, 2, 4), help="average n x n pixels")
    parser.add_argument("--holder", default="auto", choices=framefind.CHOICES, help="the holder: auto finds it (default)")
    args = parser.parse_args(argv)
    out = args.out or args.strip.parent
    out.mkdir(parents=True, exist_ok=True)
    strip, dpi = load(args.strip)
    windows, about = found_windows(strip, dpi, args.holder)
    print(framefind.describe(about, len(windows)))
    if not windows:
        print("no whole window of the holder in this picture", file=sys.stderr)
        return 6
    gains = stripes.gains(strip.transpose(1, 0, 2), dpi) if args.destripe else None
    wanted = {int(n) for n in args.frames.split(",")} if args.frames else set(range(1, len(windows) + 1))
    for number, window in enumerate(windows, 1):
        if number not in wanted:
            continue
        frame, across_dpi, down_dpi = picture(strip, window, dpi, args.margin, args.mirror, args.rotate, args.lines, args.bin, gains)
        path = out / f"frame-{number}.tif"
        height, width = frame.shape[:2]
        tiff.write(path, width, height, (row.tobytes() for row in frame), across_dpi, down_dpi)
        print(f"{path}: {width} x {height}, lines {window[0]}-{window[1]}, pixels {window[2]}-{window[3]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
