"""A small positive picture of a prescan, to look at before the pass that
counts: preview.png, the frames side by side as they lie in the holder.

Nothing here talks to the scanner, and nothing here is meant to be a finished
picture: each colour is turned over between the film base and the densest
place of the strip (which takes the orange mask out roughly) and given a plain
tone curve. Standard library only. For passes of 600 dpi and less.
"""

from __future__ import annotations

import math
import struct
import zlib
from array import array

from . import frames

MOST_DPI = 600
GAP = 6          # pixels between two frames
CURVE = 0.6      # brightness = density ** CURVE: the middle of a negative lies near a quarter of its range


def table(base: int, dense: int) -> bytes:
    """Sample -> 8-bit brightness for one colour: the film base black, the
    densest place white."""
    span = math.log(max(base, 2) / max(dense, 1)) or 1.0
    out = bytearray(65536)
    for v in range(1, 65536):
        d = min(1.0, max(0.0, math.log(max(base, 2) / v) / span))
        out[v] = round(255 * d ** CURVE)
    out[0] = 255
    return bytes(out)


def png(width: int, height: int, rows) -> bytes:
    """8-bit RGB PNG from `height` rows of `width` x 3 bytes."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">L", len(data)) + kind + data + struct.pack(">L", zlib.crc32(kind + data))

    raw = b"".join(b"\x00" + bytes(row) for row in rows)
    if len(raw) != height * (width * 3 + 1):
        raise ValueError("rows do not fill the picture")
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">LLBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def picture(samples, result: dict) -> tuple[int, int, list]:
    """(width, height, rows) of the preview for a measured pass
    (meter.measure): every frame turned positive with the same numbers."""
    dpi = result["dpi"]
    if dpi > MOST_DPI:
        raise ValueError(f"the preview is for passes of {MOST_DPI} dpi and less")
    found = result["frames"]
    dense = [min(f["dense"][c] for f in found) for c in range(3)]
    tables = [table(result["base"][c], dense[c]) for c in range(3)]
    parts = []
    for f in found:
        rows = []
        for row in frames.rows(samples, *f["lines"], *f["pixels"], dpi):
            words = array("H", row)
            out = bytearray(len(words))
            for c in range(3):
                out[c::3] = bytes(tables[c][v] for v in words[c::3])
            rows.append(out)
        parts.append(rows)
    height = min(len(rows) for rows in parts)
    gap = bytes([40]) * (GAP * 3)
    lines = [gap.join(bytes(rows[y]) for rows in parts) for y in range(height)]
    return len(lines[0]) // 3, height, lines


def write(path, samples, result: dict) -> None:
    width, height, rows = picture(samples, result)
    with open(path, "wb") as f:
        f.write(png(width, height, rows))
