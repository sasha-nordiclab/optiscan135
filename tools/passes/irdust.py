"""Find dust in a stored pass from its infrared pass: a mask of the whole pass and a count of places. Does not talk to the scanner.

    python3 tools/passes/irdust.py <scan dir> [--out DIR]

Reads <scan>/pass.raw and <scan>/infrared.raw (uint16 little-endian, same lines and width; the
infrared one has one value per pixel), aligns them, and writes infrared-mask.png (0 / 128 / 255, lines
across the picture as stored: one row per line) and prints the places per 1000 lines. Needs numpy and
Pillow (they come with the extra "editor"). Tried on one real frame: the infrared lines of a 135i recorded with VueScan, its channel rows
put on the same line first (docs/protocol.md, "Infrared lines of a 135i read for dust").
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from optiscan.film import frames  # noqa: E402
from optiscan.picture import infrared  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("scan", type=Path)
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()
    raw = args.scan / "pass.raw"
    width = frames.pass_width(raw)
    rgb = np.memmap(raw, "<u2", "r").reshape(-1, width, 3)
    ir = np.memmap(args.scan / "infrared.raw", "<u2", "r")
    if ir.size != rgb.shape[0] * width:
        sys.exit(f"infrared.raw has {ir.size} values, pass.raw {rgb.shape[0]} lines of {width}")
    ir = ir.reshape(-1, width)
    ir_a, shifts = infrared.aligned(ir, rgb)
    print("shift (lines, pixels) per block of 400 lines:", shifts.tolist())
    area = infrared.film_area(ir_a)
    mask = infrared.dust_mask(infrared.transmission(ir_a, rgb, area=area))
    out = args.out or args.scan
    out.mkdir(parents=True, exist_ok=True)
    Image.fromarray(mask).save(out / "infrared-mask.png")
    found = infrared.places(mask)
    print(f"{len(found)} places, {1000 * len(found) / len(rgb):.1f} per 1000 lines")


if __name__ == "__main__":
    main()
