"""The step size of fast holder moves: the start-up move, both load moves, the
move on quit, the move to a frame and the chip's own return after a pass.
Not the passes themselves (their step select is `scan.Scan.step_select`) and
not the trial moves of `steptest`, which set their own reg 0xa0, ramp and table.

The vendor makes them in half steps (reg 0xa0 bits 3-5, FSTPSEL, = 1) with a
ramp of 255 steps at each end and a table of 256 step periods. `select` = 3
makes them in eighth steps over the same distances at the same speeds, by the
vendor driver's own arithmetic (docs/protocol.md, "Motor tables" and "Every
move in eighth steps"):

- the distance in steps and the top speed of the curve are shifted by the
  step select (`CAsic::Unit2Step`, `GetMotorTable`);
- the table has 1024 periods instead of 256, so that the ramp stays as long
  on the holder and in time. The driver takes the length from the config's
  `MotorSteps` (512 and 1024 in other models' files, absent in this one's);
  `MoveCarriage` then writes FMOVNO (reg 0xae/0xaf) = length - 1 and the feed
  length = steps - 2 * FMOVNO.

No recording has such a move. The module's value is the vendor's, which the
replays of the recordings need; the commands set it (optiscan/__main__.py, the
global `--half-step-moves` flag) and so does the editor, by the person's choice (`chosen`; the vendor's half steps unless
they chose finer ones, since 2026-12-26: an owner's 135i stalled on four of five long ways home in eighth steps and on
none of nineteen in half steps).
Every write of reg 0xa0, 0xae/0xaf and the fast tables goes through this module.
"""

from __future__ import annotations

import contextlib

from . import motor_tables

HALF, QUARTER, EIGHTH = 1, 2, 3
DEFAULT = EIGHTH  # what the commands use
select = HALF

# The top speed of the fast moves in per cent of the motor curve. The vendor's is 80 (config MotorBackRatio). On the
# scanner the motor kept its steps up to 120 and lost them at 125 (2026-12-10, optiscan/plustek/trials/movetest.py: the load's move
# forward in eighth steps, an empty holder); FAST leaves a fifth of margin. It was measured on that one move only:
# the moves backwards, the long move to a frame and the return after a pass have not run above 80. Half-step moves
# are the vendor's recorded tables whatever `percent` is. Set by the commands and the editor's server, as `select`.
VENDOR_PERCENT = motor_tables.BACK_RATIO
FAST_PERCENT = 100
percent = VENDOR_PERCENT

# Reg 0xa0 written before half-step moves too. The recordings do not write it, and the replays need them as they are; but
# where the step may change between two moves (the editor), a half-step table must not run in the finer steps left there.
written = False


@contextlib.contextmanager
def chosen(fine: bool):
    """The moves made within: in eighth steps, as the commands make them, or in the vendor's half steps at its speed."""
    global select, percent, written
    before = select, percent, written
    select, percent, written = (EIGHTH, FAST_PERCENT, True) if fine else (HALF, VENDOR_PERCENT, True)
    try:
        yield
    finally:
        select, percent, written = before


VENDOR_RAMP = 255  # steps at each end of a half-step move, not counted in its feed length
_CAPTURED = {250: motor_tables.STARTUP_MOVE, 400: motor_tables.FAST_AT_SCAN}


def reg_a0(pass_select: int = HALF) -> int:
    """Reg 0xa0 with the step select of the pass in bits 0-2."""
    return pass_select | select << 3


def entries() -> int:
    return 256 << (select - HALF)


def ramp_steps() -> int:
    return entries() - 1


def table(tick_ns: int) -> bytes:
    """The fast table, packed: the captured one for half steps."""
    if select == HALF:
        return motor_tables.pack(_CAPTURED[tick_ns])
    return motor_tables.pack(motor_tables.curve_table(tick_ns, fast=True, back_ratio=percent, step_select=select, entries=entries()))


def feed_steps(half_feed: int) -> int:
    """Feed length for a move whose vendor feed length is `half_feed` half steps."""
    total = half_feed + 2 * VENDOR_RAMP
    return (total << (select - HALF)) - 2 * ramp_steps()


def ramp() -> tuple:
    n = ramp_steps()
    return ((0xAE, n >> 8), (0xAF, n & 0xFF))


def feed(half_feed: int) -> tuple:
    n = feed_steps(half_feed)
    return ((0x3D, n >> 16), (0x3E, (n >> 8) & 0xFF), (0x3F, n & 0xFF))


def prepare(sequence, pass_select: int = HALF) -> None:
    """Write reg 0xa0 before a fast move, unless the moves are the vendor's as recorded."""
    if select != HALF or written:
        sequence.write((0xA0, reg_a0(pass_select)))
