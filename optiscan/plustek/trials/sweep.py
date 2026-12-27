"""A trial with motor power off: what the sensor gives over open light at
several gain codes and line periods, 128 lines each, dark and lit.

Not a vendor sequence; run on the scanner 2026-12-07 and 2026-12-11. It answers, without film
and without a move of the holder:

- whether LPERIOD sets the line period of a scan with motor power off (the
  time a block takes, and its level);
- up to what level the sensor is linear at unit gain, and whether a pixel
  runs full before the converter does (the lit level against the line period);
- whether the gain code changes the ratio of signal to noise at the same
  light (the same line period at two sets of codes);
- the noise of a pixel from line to line at each level, and from it the
  electrons a count stands for.

The sequence: scan set-up as for a scan. Then for every set of gain codes the
vendor's front-end calibration with those codes in place of the ones it would
work out (optiscan/plustek/sequences/calibrate.py, `fixed_gains`), which gives the offsets for
them; lamp off, the dark scan of optiscan/plustek/sequences/scan.py once per line period
(Scan._still_lines); lamp on, the same scan lit, once per line period. The
lit blocks are read without the shading table (reg 0x01 = 03), as the dark
lines are. The lamp is switched off at the end.

The holder is loaded and stays where the load left it: the sensor looks past
its leading edge at open light, as in every calibration. Like `calibrate`, the
run leaves reg 0x01 = 02, 0x02 = 00, 0x03 = 20, which is not a state `scan`
starts from.

tools/trials/sweep.py reads the stored blocks.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import afe
from optiscan.plustek.chip.sequence import REG_STATUS
from optiscan.plustek.sequences.calibrate import PAUSE_SETTLE, STATUS_IDLE
from optiscan.plustek.sequences.scan import FLAT, LINEDARK, LPERIOD, PAUSE_LAMP_DARK, Scan

GAINS = ((0, 0, 0), (27, 12, 22))        # unit gain; the codes of the scans of 2026-12-07
PERIODS = (100, 125, 150, 175, 200, 250)  # per cent of the vendor's line period
MOST_PERCENT = 1600


def block_name(gains, percent: int, lit: bool) -> str:
    return "gain %d-%d-%d period %d %s" % (*gains, percent, "lit" if lit else "dark")


class Sweep(Scan):
    def __init__(self, io, gain_sets=GAINS, periods=PERIODS, sleep=time.sleep, clock=time.monotonic,
                 lamp_on: bool = False):
        """`gain_sets`: gain codes (red, green, blue), one triple per round.
        `periods`: line periods in per cent of the vendor's, 100 or more."""
        super().__init__(io, None, sleep, clock, lamp_on, levels=FLAT)
        self.gain_sets = [tuple(g) for g in gain_sets]
        self.periods = list(periods)
        if not self.gain_sets or not self.periods:
            raise ValueError("nothing to measure")
        for gains in self.gain_sets:
            if len(gains) != 3 or any(not 0 <= g <= afe.GAIN_CODE_MAX for g in gains):
                raise ValueError("gain codes are three numbers from 0 to %d" % afe.GAIN_CODE_MAX)
        if any(not 100 <= p <= MOST_PERCENT for p in self.periods):
            raise ValueError("line periods are 100 to %d per cent of the vendor's" % MOST_PERCENT)

    def steps(self) -> dict:
        self._setup()
        rounds = []
        for gains in self.gain_sets:
            self.fixed_gains = gains
            front = self._front_end()
            offsets = [afe.adjust_offset(o, LINEDARK, d) for o, d in zip(front["offsets"], front["dac_diff"])]
            done = []
            self.where = "lamp off"
            self.text("003=20")
            self.sleep(PAUSE_LAMP_DARK)
            for percent in self.periods:
                done.append(self._block(gains, percent, False, offsets))
            self.where = "lamp on"
            self.text("003=30")
            self.expect(REG_STATUS, self.lit)
            self.sleep(PAUSE_SETTLE)
            self.expect(REG_STATUS, self.lit)
            for percent in self.periods:
                done.append(self._block(gains, percent, True, offsets))
            rounds.append({"gains": list(gains), "offsets": offsets, "white": front["white"], "blocks": done})
        self.where = "lamp off"
        self.text("003=20")
        return {"rounds": rounds, "blocks": self.blocks, "status": self.status}

    def _block(self, gains, percent: int, lit: bool, offsets) -> dict:
        name = block_name(gains, percent, lit)
        _, seconds = self._still_lines(name, LPERIOD * percent // 100, offsets, self.lit if lit else STATUS_IDLE)
        return {"name": name, "period": percent, "lit": lit, "seconds": round(seconds, 3)}


def sweep(io, gain_sets=GAINS, periods=PERIODS, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False) -> dict:
    return Sweep(io, gain_sets, periods, sleep, clock, lamp_on).run()
