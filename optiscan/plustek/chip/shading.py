"""Shading (per-sample dark and gain) table, as the vendor driver uploads it.

One entry per sample of a scan line, in line order (pixel 0 red, green, blue,
pixel 1 ...): two little-endian uint16, dark then gain. The chip computes
(raw - dark) * gain / 0x4000, so gain 0x4000 is unity.

On the wire the entries are cut into 512-byte blocks: 126 entries (504 bytes)
followed by 8 bytes the chip ignores. The vendor driver announces the length
without the padding of the last block and sends whole 512-byte blocks.
Worked out from the USB traces; the values are computed as the vendor driver
does (decompiled), which reproduces both uploads of both scan traces entry for
entry. See docs/protocol.md, "Calibration".
"""

from __future__ import annotations

import struct

UNITY_GAIN = 0x4000
ADDRESS = 0x10014000
ADDRESS_SECOND = 0x10034000  # a 135i's Toggle pass: the table of the colour lines (reg 0xd1 = 1a, bank 26)
PIXELGAIN_INFRARED = (0xF000,) * 3   # the 135i's file: the infrared lines
PIXELGAIN_TOGGLE = (0x16000,) * 3    # and the colour lines of a Toggle pass
_BLOCK, _DATA = 512, 504
ENTRIES_PER_BLOCK = _DATA // 4
TRIM = 16  # values dropped at each end of a sample's 128
PIXELGAIN = (0x14000, 0x14000, 0x15000)
PIXELGAIN_135I = (0x14000, 0x14800, 0x15600)  # the 135i's file (driver 2.8.8.2), without infrared


def unpack(wire: bytes) -> list[tuple[int, int]]:
    """Wire bytes -> (dark, gain) entries; block padding dropped, and so are
    the zero entries that fill the last block."""
    out: list[tuple[int, int]] = []
    for i in range(0, len(wire), _BLOCK):
        data = wire[i : i + _DATA]
        out += struct.iter_unpack("<HH", data[: len(data) // 4 * 4])
    while out and out[-1] == (0, 0):
        out.pop()
    return out


def pack(entries) -> tuple[bytes, int]:
    """(dark, gain) entries -> (bytes to send in 512-byte blocks, length to announce)."""
    entries = list(entries)
    wire = bytearray()
    for i in range(0, len(entries), ENTRIES_PER_BLOCK):
        block = b"".join(struct.pack("<HH", d, g) for d, g in entries[i : i + ENTRIES_PER_BLOCK])
        wire += block.ljust(_BLOCK, b"\0")
    full, rest = divmod(len(entries), ENTRIES_PER_BLOCK)
    return bytes(wire), full * _BLOCK + rest * 4


def gain(white: int, target: int) -> int:
    """Gain entry from the white level of a sample (CScan::SetWhiteShading) and
    the target, the vendor's PIXELGAIN (0x14000 red and green, 0x15000 blue in
    positive and negative mode)."""
    if white <= 0:
        return 0xFFFF
    return min(target * UNITY_GAIN // white, 0xFFFF)


def level(lines) -> list[int]:
    """Level of every sample over the shading lines, as the vendor driver takes
    it (CScan::DarkShading, WhiteShading with PixelDarkFilter and
    PixelGainFilter "128,16,16"): of the 128 values of a sample the 16 largest
    and the 16 smallest are dropped and the rest averaged, rounding down.
    `lines` are equally long sequences of samples."""
    keep = len(lines) - 2 * TRIM
    if keep <= 0:
        raise ValueError(f"{len(lines)} lines are too few to drop {TRIM} at each end")
    return [sum(sorted(column)[TRIM:-TRIM]) // keep for column in zip(*lines)]


def dark_entries(dark: list[int]) -> list[tuple[int, int]]:
    """The table uploaded after the dark lines: unity gain."""
    return [(d, UNITY_GAIN) for d in dark]


def final_entries(dark: list[int], white: list[int], targets=PIXELGAIN) -> list[tuple[int, int]]:
    """The table for the pass. `white` is the level of the white lines, which
    the chip returns with the dark table already applied; `targets` per channel."""
    return [(d, gain(w, targets[i % 3])) for i, (d, w) in enumerate(zip(dark, white))]
