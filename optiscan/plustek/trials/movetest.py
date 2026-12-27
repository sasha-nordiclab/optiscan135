"""A trial the vendor driver never makes: the first move of the holder load
again, at another top speed, to find how fast the idle moves (to a frame, the
return after a pass, the load, the quit) can go before the motor loses steps.

The vendor's fast moves follow `Motor/Curve = 30,3000,180` times
`MotorBackRatio = 80` %: 2400 full steps a second at the top, 17 mm/s
(docs/protocol.md, "Motor tables"). Nothing has run faster on this scanner.

From the state the holder load leaves (lamp off, holder at the home sensor),
two moves:

1. forward exactly like the first load move (reg 0x02 = 18, the same feed
   length, ramp and step size as every fast move, optiscan/plustek/chip/moves.py), but its
   table is the vendor's curve at `percent` of the top speed instead of 80.
   The whole curve is scaled, so the ramp is as many steps and that much
   steeper.
2. the second load move unchanged (optiscan/plustek/sequences/load.py), at the usual speed: back
   until the home sensor bit returns.

`sensor_back_seconds` of the second move tells how far the first one went. A
run at 80 gives the figure to compare with (not the load's 1.0 s: the trial
starts further in); a motor that lost steps on the way forward went
less far and the sensor is back sooner. `forward_seconds` against
`planned_seconds` shows that the chip ran the table as written.

Limits: those of the load for both moves (the forward one must end within
3 s with the feed finished and the sensor bit clear); past a limit the motor
stop is sent. The speed is held to 50 to 250 % of the curve.

Written 2026-12-10 at the owner's wish. The first run on the scanner (80 %) stopped on the way back: the load's
limit for the sensor bit was too short for a start from the home sensor (see the limits below).
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import motor_tables, moves
from optiscan.plustek.chip.sequence import BUFEMPTY, FEEDFSH, PAUSE_AFTER_STOP, PWRBIT, REG_STATUS, SCANFSH, TABLE_ADDRESSES, Aborted
from optiscan.plustek.sequences.calibrate import REG32_HOME
from optiscan.plustek.sequences.load import FORWARD_LIMIT_SECONDS, FORWARD_STEPS, STATUS_IDLE, Load

VENDOR_PERCENT = motor_tables.BACK_RATIO
LEAST_PERCENT, MOST_PERCENT = 50, 250
TICK_NS = 250  # before a scan is set up


def table(percent: int) -> tuple:
    """The fast table of the step size in force with the curve's top at `percent`."""
    return motor_tables.curve_table(TICK_NS, fast=True, back_ratio=percent, step_select=moves.select, entries=moves.entries())


def planned_seconds(percent: int) -> float:
    """The forward move by its table: both ramps and the feed at the top speed."""
    periods = table(percent)
    return (2 * sum(periods[: moves.ramp_steps()]) + moves.feed_steps(FORWARD_STEPS) * periods[-1]) * TICK_NS / 1e9


# The way back is longer than in a load: the load starts with the holder at the slot, the trial with the holder at
# the home sensor, already further in, and the forward move goes its whole length from there. The first run on the
# scanner (2026-12-10, 80 %) stopped on the load's limit of 1.25 s with the sensor bit still clear. The way back
# cannot be longer than the way forward: the vendor's forward time and a margin.
SENSOR_BACK_LIMIT_SECONDS = 2.2
BACK_LIMIT_SECONDS = 2.6


class MoveTest(Load):
    sensor_back_limit, back_limit = SENSOR_BACK_LIMIT_SECONDS, BACK_LIMIT_SECONDS

    def __init__(self, io, percent: int, sleep=time.sleep, clock=time.monotonic):
        if not LEAST_PERCENT <= percent <= MOST_PERCENT:
            raise ValueError("the speed is %d to %d per cent of the curve (the vendor's moves: %d)" % (LEAST_PERCENT, MOST_PERCENT, VENDOR_PERCENT))
        super().__init__(io, sleep, clock)
        self.percent = percent

    def steps(self) -> dict:
        self.expect(REG_STATUS, STATUS_IDLE)
        self.expect(0x32, REG32_HOME)
        self.expect(0xA0, 0x09, moves.reg_a0())
        self.expect(REG_STATUS, STATUS_IDLE)
        self._fast_forward()
        self._back()
        # The load's own last writes and reads. Without them the second trial in a row was refused on the scanner
        # (2026-12-10: its table upload answered 0a, not 02, before any move); whether they are what was missing is
        # not known, but with them the trial ends exactly as the load does.
        self._lights()
        return {
            "percent": self.percent,
            "planned_seconds": planned_seconds(self.percent),
            "forward_seconds": self.forward_seconds,
            "back_seconds": self.back_seconds,
            "sensor_back_seconds": self.sensor_back_seconds,
            "status": self.status,
        }

    def _upload_tables(self) -> None:
        """The way back always at the vendor's speed, whatever the commands' moves use: it is the ruler."""
        data = motor_tables.pack(table(VENDOR_PERCENT))
        for address in TABLE_ADDRESSES:
            self.upload(address, data)

    def _fast_forward(self) -> None:
        self.where = "trial, forward at %d %%" % self.percent
        self._registers()
        data = motor_tables.pack(table(self.percent))
        for address in TABLE_ADDRESSES:
            self.upload(address, data)
        status, self.forward_seconds = self.run_motor(FORWARD_LIMIT_SECONDS)
        left_sensor = PWRBIT | BUFEMPTY | FEEDFSH | SCANFSH  # 0xf0: feed finished, sensor bit clear
        if status != left_sensor:
            self.stop()
            raise Aborted("%s: reg 0x101 is %02x after the move, after the load's it is %02x" % (self.where, status, left_sensor))
        self.sleep(PAUSE_AFTER_STOP)
        self.expect(REG_STATUS, left_sensor)


def move_test(io, percent: int, sleep=time.sleep, clock=time.monotonic) -> dict:
    return MoveTest(io, percent, sleep, clock).run()
