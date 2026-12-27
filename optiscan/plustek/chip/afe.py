"""Analog front end (AD9826 family): gain and offset codes from measured levels.

The maths of the vendor driver (CAfe and CScan::ZeroOffset, MaximizeGain,
DarkShading in ScanApi), checked against both scan traces; see
docs/protocol.md, "From levels to codes". Nothing here talks to the scanner.

A calibration line is a sequence of pixels, each (red, green, blue) samples.
"""

from __future__ import annotations

GAIN_CODE_MAX = 63
OFFSET_MIN_REF = 0x80  # the two offsets the driver measures the offset DAC at
OFFSET_MAX_REF = 0xFF
OFFSET_LIMIT = 255

# Config "OpticalBlack" = "5,17": first covered pixel (counted from 1) and how many.
OPTICAL_BLACK_FIRST = 5
OPTICAL_BLACK_COUNT = 17
WHITE_BLOCK = 4  # pixels averaged before taking the maximum


def code_gain(code: int) -> float:
    """Gain of a gain code: 1.0 at code 0, 6.0 at code 63."""
    return 6.0 / (6.0 - 5.0 * code / 63.0)


def gain_code(gain: float) -> int:
    """Largest code whose gain does not exceed `gain`."""
    if gain <= 0:
        return 0  # no gain at all: the lowest code (a gain below 1 gives 0 as well)
    return max(0, min(GAIN_CODE_MAX, int(75.6 - 75.6 / gain)))


def offset_register(offset: int) -> int:
    """Signed offset (-255..255) -> nine-bit register value, bit 8 = minus."""
    return offset if offset >= 0 else 0x100 | -offset


def register_offset(value: int) -> int:
    return -(value & 0xFF) if value & 0x100 else value


def black_level(line) -> list[int]:
    """Level of the covered pixels of a line, per channel (CScan::ScanDark)."""
    first = OPTICAL_BLACK_FIRST - 1
    pixels = line[first : first + OPTICAL_BLACK_COUNT]
    return [sum(p[c] for p in pixels) // OPTICAL_BLACK_COUNT for c in range(3)]


def white_level(line) -> list[int]:
    """Brightest four-pixel mean of a line, per channel (CScan::ScanWhite)."""
    out = []
    for c in range(3):
        best = 0
        for i in range(0, len(line), WHITE_BLOCK):
            block = line[i : i + WHITE_BLOCK]
            best = max(best, sum(p[c] for p in block) // len(block))
        out.append(best)
    return out


def _div(a: int, b: int) -> int:
    """Integer division that rounds towards zero, as in C."""
    q = abs(a) // abs(b)
    return q if (a < 0) == (b < 0) else -q


def adjust_offset(offset: int, delta: int, dac_diff: int) -> int:
    """Offset that moves the level by `delta` counts (CAfe::AdjustOffset).

    `dac_diff` is the level at OFFSET_MAX_REF minus the level at
    OFFSET_MIN_REF, measured at the gain in use."""
    step = _div(delta * (OFFSET_MAX_REF - OFFSET_MIN_REF), dac_diff or 1)
    return max(-OFFSET_LIMIT, min(OFFSET_LIMIT, offset + step))


def zero_offsets(black_at_min: list[int], black_at_max: list[int]) -> tuple[list[int], list[int]]:
    """(offsets that bring the black level to zero, dac_diff per channel) from
    the black levels read with all offsets at OFFSET_MIN_REF and then at
    OFFSET_MAX_REF."""
    diffs = [hi - lo for lo, hi in zip(black_at_min, black_at_max)]
    offsets = [adjust_offset(OFFSET_MAX_REF, -hi, d) for hi, d in zip(black_at_max, diffs)]
    return offsets, diffs


def gain_codes(white: list[int], target: list[int]) -> list[int]:
    """Gain codes from the white level read at code 0 and the config's
    LINEGAIN (CScan::MaximizeGain)."""
    return [gain_code(t / w) if w > 0 else GAIN_CODE_MAX for w, t in zip(white, target)]
