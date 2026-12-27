"""A trial the vendor driver never makes: one short holder move at the speed
of the scan pass, in half steps or in quarter steps, to hear the difference
and to see whether the scanner does quarter steps at all (docs/protocol.md,
"Motor tables"). No recording exists to compare it with.

From the state the holder load leaves (lamp off), two moves:

1. forward like the first load move (reg 0x02 = 18), but 1800 half steps
   (6.35 mm) at a constant 357 half steps/s, the speed of the pass: 5.0 s.
   With `quarter` reg 0xa0 goes from 09 to 11 (step select of fast moves 2),
   the step count doubles and the step period halves, which is what the
   driver's own arithmetic gives for that step select. The table is built as
   the driver builds the scan table: its curve, cut off at the pass period.
2. reg 0xa0 back to 09, then the second load move unchanged (optiscan/plustek/sequences/load.py):
   back until the home sensor bit returns.

`sensor_back_seconds` of the second move tells how far the first one went:
it must be the same for both kinds of step. If the scanner ignores the step
select, the quarter-step run goes twice as far at twice the speed (12.7 mm;
the pass is 255 mm).

Limits: the first move must end within 7 s with the feed finished; if the
home sensor bit is still set after it, nothing more is sent (the back move
needs it clear). The second move has the limits of the load. Past a limit
the motor stop is sent.

Run on the scanner 2026-12-07, half then quarter: forward 5.082 and 5.061 s,
the sensor back after 0.442 and 0.444 s. Twice the steps in the same time
over the same distance: the scanner does quarter steps.

Two more things to hear, written 2026-12-08 at the owner's wish:
`eighth` (reg 0xa0 = 19, step select 3: four times the steps at a quarter of
the period; whether the motor driver on the board does eighth steps is not
known, and if it does not the move goes further than 6.35 mm, 25.4 mm at the
most) and `current` 0 to 3: bits 2-3 of reg 0x3b (VRMOVE, the reference
voltage of fast moves, which this move is) for the forward move only, ff
written back before the move home. The vendor's is 3; which value is less
current is not known. With too little the motor loses steps and the move ends
short, which the time of the move home shows.

Run on the scanner 2026-12-08: eighth steps work (forward 5.051 s, the sensor
back after 0.442 s) and are the quietest of the three to the owner's ear; the
current makes no audible difference at quarter or at eighth steps and no move
came short (docs/protocol.md, "A quieter motor on the scanner").

The trial sets reg 0xa0, the ramp (00ff) and the 256-period table of its
step select itself, whatever `moves.select` is; only the move home of the load
(`_back`) follows `moves.select`, and reg 0xa0 is read back as 09 or as
`moves.reg_a0()` before it starts.

Step select 4 (reg 0xa0 = 21, computed as 1/16 of a step) was tried once on
the scanner 2026-12-08 and does not work: the motor hummed loudly, the home
sensor bit never cleared (reg 0x101 d9, f9, f8) and the move was stopped there
with nothing more sent. A second try the same day: the same hum, reg 0x101
d9, d1, d9, f9, f8 (the holder shook off the sensor and back), no movement.
Eighth steps are the finest the scanner does; 4 and the whole step (0) are not
offered (the whole step was never run).
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import motor_tables, moves
from optiscan.plustek.chip.sequence import BUFEMPTY, FEEDFSH, LOADER, PAUSE_AFTER_STOP, PWRBIT, REG_STATUS, SCANFSH, TABLE_ADDRESSES, Aborted
from optiscan.plustek.sequences.calibrate import AFTER_LOAD, AFTER_LOAD_REGS, REG32_HOME
from optiscan.plustek.sequences.load import STATUS_IDLE, Load, _steps

HALF, QUARTER, EIGHTH = 1, 2, 3  # step select values (reg 0xa0 bits 3-5 for fast moves)
REG_A0 = {HALF: 0x09, QUARTER: 0x11, EIGHTH: 0x19}
HALF_STEPS = 1800                # 6.35 mm at 7200 half steps per inch
RAMP_STEPS = 255                 # at each end, off the feed length (reg 0xae/0xaf = 00ff, whatever the step select)
TICK_NS = 250                    # before a scan is set up
HALF_STEP_TICKS = 2_800_000 // TICK_NS  # 2.8 ms, the half-step period of the pass
MOVE_SECONDS = HALF_STEPS * 0.0028
TIME_LIMIT_SECONDS = 7.0


def table(step_select: int) -> tuple:
    """Periods held to 16 bits: the first of the whole-step table alone is longer (121212 ticks)."""
    periods = motor_tables.curve_table(
        TICK_NS, fast=True, step_select=step_select,
        slowest_period=HALF_STEP_TICKS * 2 >> step_select,
    )
    return tuple(min(period, 0xFFFF) for period in periods)


def feed_steps(step_select: int) -> int:
    return (HALF_STEPS << step_select >> 1) - 2 * RAMP_STEPS


def after_load_problem(state: tuple, reg03: int, status: int) -> str | None:
    """Reason not to start, or None if the scanner is as the holder load
    leaves it with the lamp off. `state` holds the values of AFTER_LOAD_REGS."""
    if reg03 != 0x00:
        return "reg 0x03 reads %02x, the trial is written for 00 (lamp off)" % reg03
    if status != STATUS_IDLE:
        return "reg 0x101 reads %02x, after the load it is %02x" % (status, STATUS_IDLE)
    differ = ", ".join(
        f"{reg:#05x} = {got:02x} (want {want:02x})"
        for reg, got, want in zip(AFTER_LOAD_REGS, state, AFTER_LOAD)
        if got != want
    )
    return "the scanner is not as the holder load leaves it: " + differ if differ else None


class StepTest(Load):
    def __init__(self, io, step_select: int, sleep=time.sleep, clock=time.monotonic):
        if step_select not in REG_A0:
            raise ValueError("step select must be 1 (half), 2 (quarter) or 3 (eighth)")
        super().__init__(io, sleep, clock)
        self.step_select = step_select

    def steps(self) -> dict:
        self.expect(REG_STATUS, STATUS_IDLE)
        self.expect(0x32, REG32_HOME)
        self.expect(0xA0, REG_A0[HALF], moves.reg_a0())
        self.expect(REG_STATUS, STATUS_IDLE)
        self._slow_forward()
        self._back()
        self.expect(REG_STATUS, STATUS_IDLE)
        return {
            "forward_seconds": self.forward_seconds,
            "back_seconds": self.back_seconds,
            "sensor_back_seconds": self.sensor_back_seconds,
            "status": self.status,
        }

    def _slow_forward(self) -> None:
        self.where = "trial, forward"
        self.write((0xA0, REG_A0[self.step_select]))
        self.write((0x02, 0x18), (0xAE, 0x00), (0xAF, 0xFF), *_steps(feed_steps(self.step_select)))
        data = motor_tables.pack(table(self.step_select))
        for address in TABLE_ADDRESSES:
            self.upload(address, data)
        status, self.forward_seconds = self.run_motor(TIME_LIMIT_SECONDS)
        self.sleep(PAUSE_AFTER_STOP)
        self.write((0xA0, REG_A0[HALF]))
        done = PWRBIT | BUFEMPTY | FEEDFSH | SCANFSH  # 0xf0: feed finished, sensor bit clear
        if status == done | LOADER:
            raise Aborted(
                "trial, forward: the move ended with the home sensor bit still set; "
                "no move back was made, the holder is where the move left it"
            )
        if status != done:
            raise Aborted("trial, forward: reg 0x101 is %02x after the move, expected %02x" % (status, done))
        self.expect(REG_STATUS, done)


def step_test(io, step_select: int, sleep=time.sleep, clock=time.monotonic) -> dict:
    return StepTest(io, step_select, sleep, clock).run()
