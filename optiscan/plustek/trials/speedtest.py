"""A trial: the same lines of the holder read at sensor speed 1 (10368 pixels
across, 7200 per inch) and at the vendor's speed 2 (5184 pixels), to see
whether the pixels the vendor's mode never reads add resolution across.

Not a vendor sequence. Run on the scanner once, 2026-12-08 (docs/protocol.md,
"A pass at sensor speed 1 on the scanner"). What is not the vendor's in it:

- a pass at sensor speed 1, which the vendor's driver never makes (the trial ran on the scanner 2026-12-08;
  docs/protocol.md, "Sensor speed 1 on the scanner");
- both passes are read without the shading table (scan mode 03, as every
  calibration scan, in place of the mode 23 of a pass): the chip's table is 5184 entries
  long, and where it keeps one of twice the length has not been read. So the
  pictures hold the sensor's own unevenness and its black level, the same in
  both passes; tools/trials/speedtest.py takes them out from the pass itself;
- the registers of the sensor speed are written a second time in a run: the
  set-up and the calibration are those of `calibrate --sensor-speed 1`, the
  first pass is at speed 1, then the values of speed 2 are written back and
  the second pass is at speed 2 with the gain codes and offsets of speed 1
  (the gain codes of the two came out within one code of each other; black at
  speed 2 read about 200 counts lower, which the 768 counts the offsets leave
  under black cover). The run ends with the registers of speed 2, as every
  vendor session, so that `quit` finds the state it checks for.

Everything else is the scan frame by frame (optiscan/plustek/sequences/framescan.py): one
calibration, per pass the fast move, the pass, the chip's own return. No dark
or white lines and no shading upload.

At speed 1 a line is 62208 bytes in the same 5.6 ms, twice the data rate of a
pass. Whether the chip and the USB keep up is part of the trial.

If the sensor has two rows of 3600 per inch half a pixel apart, the odd and
the even pixels of a line were taken some lines apart (the config's
StaggeredLine: 4 lines at 7200 per inch, 2 at the 3600 of these passes).
tools/trials/speedtest.py finds that distance from the picture.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import afe, session
from optiscan.plustek.sequences.framescan import FramePasses
from optiscan.plustek.sequences.scan import LINEDARK
from optiscan.plustek.sequences.widescan import NO_SHADING, REG32_SPEED1, REG32_SPEED2, SPEED2_BACK, WIDE

from .frametest import FIRST_LINE, LINES

SPEED1_LINE_BYTES = session.SPEED1_LINE_PIXELS * 6
SPEEDS = (1, 2)  # the order of the passes


def passes(first_line: int = FIRST_LINE, lines: int = LINES) -> list:
    return [{"first_line": first_line, "lines": lines, "exposure": 1, "sensor_speed": speed} for speed in SPEEDS]


def line_bytes(speed: int) -> int:
    return SPEED1_LINE_BYTES if speed == 1 else session.LINE_BYTES


class SpeedTest(FramePasses):
    def __init__(self, io, sink, first_line: int = FIRST_LINE, lines: int = LINES, sleep=time.sleep,
                 clock=time.monotonic, lamp_on: bool = False, after_pass: bool = False):
        """`sink(number, data)` takes the image data of pass `number`: 0 at
        sensor speed 1 (lines of 62208 bytes), 1 at speed 2 (31104)."""
        super().__init__(io, sink, passes(first_line, lines), sleep, clock, lamp_on, after_pass)
        self.sensor_speed = 1  # the set-up and the front-end calibration of `calibrate --sensor-speed 1`
        self.dark_exposures = set()
        self.pass_mode = 0x03

    def steps(self) -> dict:
        self._setup()
        result = self._front_end()
        self.where = "offsets for the passes"
        offsets = [afe.adjust_offset(o, LINEDARK, d) for o, d in zip(result["offsets"], result["dac_diff"])]
        self.codes(5, map(afe.offset_register, offsets))
        done = []
        for number, p in enumerate(self.passes):
            if p["sensor_speed"] != self.sensor_speed:
                self._to_speed2()
            moved = self._move(p["first_line"])
            self.exposure, self.pass_lines = 1, p["lines"]
            self.pass_swap = WIDE if p["sensor_speed"] == 1 else NO_SHADING
            self.pass_line_bytes = line_bytes(p["sensor_speed"])
            self.sink = lambda data, number=number: self.frame_sink(number, data)
            try:
                r = self._pass()
            finally:
                self.away = False
            r.update(self._return())
            done.append({"move_seconds": moved, **r})
        return {**result, "pass_offsets": offsets, "passes": done, "lines": self.lines, "blocks": self.blocks,
                "status": self.status}

    def _to_speed2(self) -> None:
        """The registers of sensor speed 2 back in place, the holder at the
        home sensor and nothing running."""
        self.where = "registers of sensor speed 2"
        self.text(*SPEED2_BACK)
        self.write((0x32, self.expect(0x32, REG32_SPEED1) | REG32_SPEED2))
        self.sensor_speed = 2


def seconds(lines: int = LINES) -> float:
    """Time the two passes themselves take (moves and returns not counted)."""
    return len(SPEEDS) * lines * session.SECONDS_PER_LINE
