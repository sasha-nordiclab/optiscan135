"""A whole pass at sensor speed 1: 10368 pixels a line, 7200 per inch across,
for the vendor's 5184. Not a vendor sequence. A whole pass ran on the scanner
once (2026-12-08: 36219 lines in 405.6 s, the quit after it), the scan frame by
frame once (2026-12-08, six frames). Its parts had run before, one by one:

- the set-up and the front-end calibration with the config's registers of
  sensor speed 1 (`calibrate --sensor-speed 1`, 2026-12-07);
- a pass at speed 1 read without the shading table, 1600 lines at the vendor's
  line period, and the registers of speed 2 written back afterwards
  (optiscan/plustek/trials/speedtest.py, 2026-12-08);
- lines without the motor at a longer line period, lamp off and lamp on
  (Scan._still_lines: optiscan/plustek/trials/sweep.py and the dark lines of a longer exposure,
  2026-12-07, all at speed 2).

A cancelled pass at speed 1 ran on 2026-12-11 (Wide._cancelled_home) and in the
strip on 2026-12-13 (Wide._cancelled_away).

`WideFramePasses` is the scan frame by frame (optiscan/plustek/sequences/framescan.py) made the
same way: one calibration, the dark lines once for every exposure of the plan,
the open light once, then per frame the fast move, the pass and the chip's
return, and the registers of speed 2 at the end. Ran on the scanner with a
return after every frame (2026-12-08). It takes the exposures of
framescan.ChannelPasses and chains of passes
(neighbouring frames in one run, "stay" and "here", no return between them:
ran 2026-12-11). Passes backwards ran at 3600 (2026-12-12 and 13); they see
the two rows in the other order, which optiscan/picture/wide.py is told.

The chip's shading table has 5184 entries, and where it would keep one of
twice the length is not known. So nothing is uploaded and every scan is read
with scan mode 03 (no shading): 64 dark lines at the vendor's line period, 64
more at the line period of the pass if that is longer, 64 lines of open light,
then the pass. optiscan/picture/wide.py does afterwards what the chip's table
does in the vendor's scan, with the same arithmetic, and brings the two rows
of the sensor to the same line.

The offsets stay those of the dark lines (black at LINEDARK), as in a scan
with our levels (Scan.pixel_dark 0). The vendor's levels cut the white lines
off at full scale, so this pass takes only levels that do not (scan.FLAT,
scan.OPEN_LIGHT).

The run ends with the registers of sensor speed 2, as every vendor session.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import afe, session
from optiscan.plustek.chip.sequence import REG_STATUS, Aborted, Cancelled

from .calibrate import PAUSE_SETTLE, STATUS_IDLE
from .framescan import ChannelPasses, FramePasses
from .scan import DEFAULT_STEPS, FLAT, LINEDARK, LPERIOD, PAUSE_LAMP_DARK, Scan, divided, exposure_ticks

LINE_PIXELS = session.SPEED1_LINE_PIXELS
LINE_BYTES = LINE_PIXELS * 6
NO_SHADING = {"001=22": "001=02"}
# The line of the pass at speed 1: session.SPEED1_LINE's window and MAXWD
# (its reg 0x2b is the pass's own, optiscan/plustek/sequences/scan.py buffer_select).
WIDE = {**NO_SHADING, "086=14 087=63": "086=28 087=a3", "029=34 02a=97": "029=3e 02a=b7"}
# Config "Speed2" written back over "Speed1": session.SPEED1 the other way,
# reg 0x32 apart (only its bit 7 is set again, the other bits are the run's).
SPEED2_BACK = tuple(old for old, new in session.SPEED1.items() if not old.startswith("032="))
REG32_SPEED2 = 0x80
REG32_SPEED1 = 0x1D  # reg 0x32 after the calibration at speed 1, read on the scanner 2026-12-07
STILL_LINES = session.SHADING_LINES // 2  # as many bytes as the vendor's 128 lines of 5184 pixels
STILL = session.swapped(session.CAL_DARK, {**session.SPEED1_LINE, "027=80": "027=%02x" % STILL_LINES})
DPIS = (3600, 7200)  # along the holder; the two rows are a whole number of lines apart only at these
DARK, WHITE = "dark lines", "white lines"


def dark_name(exposure: int) -> str:
    return DARK if exposure == 1 else "%s, exposure %g" % (DARK, exposure)


class Wide:
    """What a pass at sensor speed 1 has in place of the shading tables;
    mixed into scan.Scan and framescan.FramePasses."""
    pass_mode = 0x03
    pass_swap = WIDE
    pass_line_bytes = LINE_BYTES
    still_registers = STILL
    still_bytes = STILL_LINES * LINE_BYTES

    def _references(self, offsets) -> dict:
        """The dark lines, once for every line period of the run, and the
        lines of open light, the holder at the home sensor and motor power
        off. Leaves the lamp on and the offsets set."""
        self.where = "lamp off"
        self.text("003=20")
        self.sleep(PAUSE_LAMP_DARK)
        seconds = {}
        for n in sorted({1} | self.dark_exposures):
            _, seconds[n] = self._still_lines(dark_name(n), exposure_ticks(n), offsets, STATUS_IDLE)
        self.where = "lamp on"
        self.text("003=30")
        self.expect(REG_STATUS, self.lit)
        self.sleep(PAUSE_SETTLE)
        self.expect(REG_STATUS, self.lit)
        _, seconds["white"] = self._still_lines(WHITE, LPERIOD, offsets, self.lit)
        return {"dark_offsets": offsets, "scan_offsets": offsets, "still_seconds": seconds}

    def _cancelled_home(self) -> None:
        """As scan.Scan's, then the registers of sensor speed 2 as at the end of a whole pass: the quit reads reg
        0x32 = 9d. Ran on the scanner 2026-12-11."""
        super()._cancelled_home()
        try:
            self._to_speed2()
        except Aborted as e:
            self.home = False
            raise Cancelled(f"cancelled; {e}") from e

    def _cancelled_away(self) -> None:
        """As framescan.FramePasses's (a cancel in a pass that stays: a short pass lets the chip bring the holder
        home), then the registers of sensor speed 2 once the holder is home. Ran on the scanner 2026-12-13."""
        super()._cancelled_away()
        if getattr(self, "home", False):
            try:
                self._to_speed2()
            except Aborted as e:
                self.home = False
                raise Cancelled(f"cancelled; {e}") from e

    def _to_speed2(self) -> None:
        self.where = "registers of sensor speed 2"
        self.text(*SPEED2_BACK)
        self.write((0x32, self.expect(0x32, REG32_SPEED1) | REG32_SPEED2))
        self.sensor_speed = 2


def pass_offsets(result: dict) -> list:
    return [afe.adjust_offset(o, LINEDARK, d) for o, d in zip(result["offsets"], result["dac_diff"])]


class WideScan(Wide, Scan):
    def __init__(self, io, sink, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                 step_select: int = DEFAULT_STEPS, levels=FLAT, exposure: int = 1, dpi: int = 3600, after_pass: bool = False):
        """As scan.Scan; `sink` gets lines of 62208 bytes, as the sensor gives
        them. `levels` may not be None (the vendor's)."""
        if levels is None:
            raise ValueError("a pass at sensor speed 1 needs levels that keep the white lines below full scale")
        if dpi not in DPIS:
            raise ValueError(f"a pass at sensor speed 1 is made at {DPIS} lines per inch")
        super().__init__(io, sink, sleep, clock, lamp_on, step_select, levels, exposure, dpi, after_pass)
        self.sensor_speed = 1

    def steps(self) -> dict:
        self._setup()
        result = self._front_end()
        result.update(self._references(pass_offsets(result)))
        result.update(self._pass())
        result.update(self._return())
        self._to_speed2()
        return {**result, "lines": self.lines, "blocks": self.blocks, "status": self.status}


class WideFramePasses(Wide, FramePasses):
    exposures = ChannelPasses.exposures  # the extra passes of a frame (OptiScan) go up to 12
    two_rows = True  # a run of 3600 dpi (the strip of the preview) may have passes at 7200 with "dpi" 7200

    def __init__(self, io, sink, passes, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                 after_pass: bool = False, dpi: int = 3600, open_end: bool = False):
        """As framescan.FramePasses at 3600 or 7200 dpi; `sink(number, data)` gets lines of 62208 bytes. Passes with
        the chip's return or chained ("stay", then "here"). 7200 frame by frame ran on the scanner 2026-12-11. A backward
        pass ("reverse", at 3600 only as in FramePasses) gives the two rows of the sensor in the other order, which
        optiscan/picture/wide.py's develop is told; it ran 2026-12-12 and 13."""
        if dpi not in DPIS:
            raise ValueError(f"a pass at sensor speed 1 is made at {DPIS} lines per inch")
        super().__init__(io, sink, passes, sleep, clock, lamp_on, after_pass, dpi, open_end)
        self.sensor_speed = 1
        if open_end:
            # The exposures of the passes to come are not known yet, and dark lines cannot be taken once the holder is
            # away (they are taken with motor power off): those of the longest exposure, and
            # optiscan/picture/wide.py works out the ones in between (wide.between).
            self.dark_exposures = self.dark_exposures | {max(self.exposures)}

    def _prepare(self, result: dict) -> dict:
        return self._references(pass_offsets(result))

    def _table_for(self, exposure: int, result: dict) -> None:
        pass

    def _finish(self) -> None:
        self._to_speed2()


def info(run) -> dict:
    """What optiscan/picture/wide.py needs to know of a run: the files of the
    still lines and the counts open light at the vendor's line period is
    brought to, per channel. At the top those of the run's own exposure, under
    "by_exposure" those of every exposure it has dark lines for (a scan frame
    by frame)."""
    base = run.pixel_gain if isinstance(run, FramePasses) else None
    by = {
        str(n): {"dark": dark_name(n), "targets": list(divided(base, n)) if base else list(run.pixel_gain)}
        for n in sorted({1} | run.dark_exposures) if base or n == run.exposure
    }
    own = by.get(str(run.exposure), by["1"]) if base else by[str(run.exposure)]  # a run left open: its passes come later
    return {
        "line_pixels": LINE_PIXELS, "dpi": getattr(run, "run_dpi", run.dpi), "exposure": run.exposure, "still_lines": STILL_LINES,
        **own, "dark_white": DARK, "white": WHITE, "by_exposure": by,
    }
