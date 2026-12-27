"""A trial on film: the same part of one frame scanned several times, each
pass with its own exposure, the gain codes fixed (unit gain unless told
otherwise).

Not a vendor sequence; run on the scanner 2026-12-07 and 2026-12-09. It is the scan frame by
frame (optiscan/plustek/sequences/framescan.py) with every pass over the same lines: one
calibration, then per pass the shading table of its exposure, the fast move,
the pass, the chip's own return. What framescan.py says is not known holds
here too.

What it is for: with the gain codes at 0 the converter's range ends later, so
a channel can be exposed longer before the film base runs out of it; and a
colour negative lets through about 0.48, 0.22, 0.12 of the light in red,
green and blue, so each channel has its own longest exposure (about 4, 6 and
12 times the vendor's on the strip of 2026-12-07, worked out, not measured).
Two passes with the same exposure show the noise (their difference holds no
picture) and whether two passes fall on the same pixels; passes with
different exposures show where each channel runs out of range and whether the
sensor stays linear up to there. tools/trials/frametest.py reads the stored passes.

The default lines are the start of the first window of the holder: 200 lines
of its bar and 1400 of the picture.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import afe, session
from optiscan.plustek.sequences.framescan import FramePasses

EXPOSURES = (1, 2, 3, 4, 6, 8, 12, 16)
DEFAULT = (2, 2, 4, 4, 6, 6, 12, 12)
FIRST_LINE, LINES = 3338, 1600  # the pass of the first frame begins at 3338 (docs/protocol.md, "Frame by frame")
UNIT_GAIN = (0, 0, 0)


def passes(exposures=DEFAULT, first_line: int = FIRST_LINE, lines: int = LINES) -> list:
    return [{"first_line": first_line, "lines": lines, "exposure": n} for n in exposures]


class FrameTest(FramePasses):
    exposures = EXPOSURES

    def __init__(self, io, sink, exposures=DEFAULT, first_line: int = FIRST_LINE, lines: int = LINES,
                 gains=UNIT_GAIN, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                 after_pass: bool = False):
        """`sink(number, data)` takes the image data of pass `number`."""
        gains = tuple(gains)
        if len(gains) != 3 or any(not 0 <= g <= afe.GAIN_CODE_MAX for g in gains):
            raise ValueError("gain codes are three numbers from 0 to %d" % afe.GAIN_CODE_MAX)
        super().__init__(io, sink, passes(exposures, first_line, lines), sleep, clock, lamp_on, after_pass)
        self.fixed_gains = gains


def seconds(exposures=DEFAULT, lines: int = LINES) -> float:
    """Time the passes themselves take (moves and returns not counted)."""
    return sum(exposures) * lines * session.SECONDS_PER_LINE
