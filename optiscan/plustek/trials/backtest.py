"""A trial: a pass with the holder moving backwards, over lines a forward pass
has just taken.

Not a vendor sequence. Run once on the scanner, 2026-12-07 20:53
(local/scans/20261207-205331-backtest, docs/protocol.md "The pass backwards on
the scanner"): data came at the first attempt, the holder moved backwards, the
chip went on to the home sensor afterwards; the turned-round backward pass
lies on the forward one at a shift of 75 lines, equal in the channels, drifting
by about 9 lines over 1200. It is the scan frame by
frame (optiscan/plustek/sequences/framescan.py) with two passes over the same lines and one
calibration:

1. pass 0 as framescan has it: the fast move to `first_line`, the pass of
   `lines` lines, the chip's own return to the home sensor;
2. pass 1: the fast move to `first_line + lines`, the same pass with reg 0x02
   = 34 (the pass's 30, AGOHOME | MTRPWR, plus MTRREV 0x04) in its registers,
   then the same wait for the chip's return.

What is known: reverse motion works for feed moves. The second move of the
holder load has reg 0x02 = 1c (MTRREV) and the chip stops it by itself at the
home sensor (docs/protocol.md, "Holder moves"). The vendor driver uses
BACKSCAN (reg 0x09) for positioning moves only (CScan::StartMove).

What is not known:

- the cause of the 75 lines (backlash, lines of the ramp, or both) and of the
  drift; whether the shift repeats from run to run;
- the offsets between the channels in a backward pass (expected opposite to a
  forward pass, the 12 lines of optiscan/film/frames.py going the other way; not
  measured: tools/trials/backtest.py compares each channel with itself, so the shifts
  it finds are equal);
- a backward pass starting right where a forward one ended, without the fast
  move in between; other exposures.

Safety bound, checked before anything is sent: `first_line + 2 * lines` must
not pass the lines of a whole pass at 3600 dpi. The backward pass begins at
`first_line + lines`; if the scanner ignores the direction bit and runs it
forward from there, the holder still stays inside the travel an ordinary
whole pass has.

On failure: no data, and the existing wait times out and the motor stop is
sent; the holder not at the home sensor afterwards ends the run (framescan's
`_return`), and the owner must switch the scanner off and on and run `eject`.

tools/trials/backtest.py reads the stored passes.

`sweeps` (written 2026-12-07, run once that day) is the same without the return and the
fast move in between: one pass per exposure over the same lines, alternately
forward and backward. Pass 0 has the fast move to `first_line`; every later
pass is "here" (starts where the pass before stopped, 003=30 written first) and
every pass but the last is "stay" (reg 0x02 = 10 forward, 14 backward: no
AGOHOME), so only the last has the chip bring the holder home, from the far end
if the count is odd. They are meant to show whether a direction repeats itself,
whether the 75 lines are there without the fast move in between (backlash
against the ramp), and the offsets between the channels in a backward pass.
Result of `--sweeps 2,2,2,2` (docs/protocol.md "There and back on the
scanner"): reg 0x101 = d0 after a pass without AGOHOME and the next pass starts
from there; backward against forward 91 lines, each direction repeats itself;
channel offsets as in a forward pass. Unknown: other exposures, other runs,
more than 1600 lines. Failure: the holder stays inside, switch the scanner off
and on and run `eject`.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import session
from optiscan.plustek.sequences.framescan import FramePasses, sweeps

from .frametest import FIRST_LINE, LINES

EXPOSURE = 2


def passes(first_line: int = FIRST_LINE, lines: int = LINES, exposure: int = EXPOSURE) -> list:
    """Pass 0 forward over the lines, pass 1 backward over the same."""
    return [{"first_line": first_line, "lines": lines, "exposure": exposure},
            {"first_line": first_line + lines, "lines": lines, "exposure": exposure, "reverse": True}]


class BackTest(FramePasses):
    def __init__(self, io, sink, first_line: int = FIRST_LINE, lines: int = LINES, exposure: int = EXPOSURE,
                 sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False, after_pass: bool = False, exposures=None,
                 pause: float = 0.0):
        """`sink(number, data)` takes the image data of pass `number`: 0
        forward, 1 backward. `exposures` (at least two) selects the sweeps
        instead of the two-pass trial."""
        if lines < 1 or first_line + 2 * lines > session.pass_lines(3600):
            raise ValueError("the two passes must lie within the whole pass of %d lines: first line + 2 x lines"
                             % session.pass_lines(3600))
        if not 0 <= pause <= 60:
            raise ValueError("the pause is 0 to 60 seconds")
        if exposures is not None and len(exposures) < 2:
            raise ValueError("the sweeps need at least two exposures")
        plan = passes(first_line, lines, exposure) if exposures is None else sweeps(exposures, first_line, lines)
        super().__init__(io, sink, plan, sleep, clock, lamp_on, after_pass)
        self.pause_seconds = pause
