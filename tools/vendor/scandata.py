"""Turn the image data of a usbtrace recording into a picture.

    python tools/vendor/scandata.py LOG [--bulk LOG.bulk] --out preview.png [--scale 3]

Needs numpy and Pillow (they come with the extra "editor").

Takes the last scan of the recording (reg 0x01 bit 0 set, LINCNT > 1000). Line
width and line count come from the registers written before its start
(STRPIXEL 0x82-0x84, ENDPIXEL 0x85-0x87, LINCNT 0x25-0x27). Data format, see
docs/protocol.md "Image data": every line is ENDPIXEL - STRPIXEL pixels, each
three little-endian uint16 samples; the three colour rows of the sensor look at
the film LINE_SHIFT lines apart. usbtrace keeps only the first 64 MB of bulk IN
data, so a long scan is decoded as far as it was stored.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import numpy as np
from PIL import Image

LINE_SHIFT = 12  # scan lines between neighbouring colour rows at 3600 dpi

_CTL = re.compile(r"t=(\S+) CTL OUT rt=40 rq=\w+ val=0083 idx=0000 len=\d+ ret=0 data=(\w+)")
_BULK = re.compile(r"t=(\S+) BULK IN pipe=1 len=(\d+) ret=0 off=(\S+)")


def last_scan(log: Path):
    """(registers at the start, [(offset, length) of each stored chunk], chunks in all)."""
    regs: dict[int, int] = {}
    found = None
    for line in log.read_text().splitlines():
        m = _CTL.match(line)
        if m:
            data = bytes.fromhex(m.group(2))
            for reg, val in zip(data[0::2], data[1::2]):
                regs[reg] = val
                if reg == 0x0F and val == 1 and regs.get(0x01, 0) & 1:
                    lincnt = (regs.get(0x25, 0) << 16) | (regs.get(0x26, 0) << 8) | regs.get(0x27, 0)
                    if lincnt > 1000:
                        found = (dict(regs), [], [0])
            continue
        m = _BULK.match(line)
        if m and found:
            found[2][0] += 1
            if m.group(3) == "-":
                found[2].append("gap")  # not stored from here on
            elif len(found[2]) == 1:
                found[1].append((int(m.group(3)), int(m.group(2))))
    if not found:
        sys.exit("no scan with more than 1000 lines in this recording")
    return found[0], found[1], found[2][0]


def three(regs: dict, first: int) -> int:
    return (regs[first] << 16) | (regs[first + 1] << 8) | regs[first + 2]


def decode(raw: np.ndarray, width: int) -> np.ndarray:
    """uint16 samples -> (lines, width, 3), colour rows brought to the same line."""
    lines = raw[: raw.size // (width * 3) * width * 3].reshape(-1, width, 3)
    n = lines.shape[0] - 2 * LINE_SHIFT
    return np.stack(
        [lines[2 * LINE_SHIFT :, :, 0][:n], lines[LINE_SHIFT :, :, 1][:n], lines[:n, :, 2]], axis=2
    )


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("log", type=Path)
    ap.add_argument("--bulk", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--scale", type=int, default=3, help="keep every Nth pixel and line")
    args = ap.parse_args()
    bulk = args.bulk or Path(str(args.log) + ".bulk")

    regs, chunks, total_chunks = last_scan(args.log)
    width = three(regs, 0x85) - three(regs, 0x82)
    lincnt = three(regs, 0x25)
    run = chunks  # stored back to back in the bulk file, up to the first chunk not kept
    if not run:
        raise SystemExit("no bulk chunk of the last scan was stored in " + str(args.log))
    stored = sum(length for _, length in run)
    raw = np.memmap(bulk, dtype="<u2", mode="r", offset=run[0][0], shape=(stored // 2,))
    img = decode(raw, width)
    print(f"line: {width} pixels x 3 x 16 bit = {width * 6} bytes; LINCNT {lincnt}")
    print(f"stored: {stored // (width * 6)} lines in {len(run)} of {total_chunks} chunks")
    small = img[:: args.scale, :: args.scale].astype(np.float64) / 65535
    Image.fromarray((small ** (1 / 2.2) * 255).astype(np.uint8)).save(args.out)
    print(f"{args.out}: {small.shape[1]} x {small.shape[0]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
