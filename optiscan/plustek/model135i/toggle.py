"""The 135i's scan with infrared, as its vendor's program makes it ("Toggle"): one pass in which the chip takes an
infrared line and a colour line in turn, at twice the lines and twice the time of the plain pass (72398 lines of
5256 pixels in 270 s).

Written from a recording of the vendor's Mac program (owner's second run, 2026-12-18) and what
the recordings of both owners showed (docs/protocol.md, "The 135i recordings worked through"); the replay with reads
and pauses is tests/models/test_135i.py, and tests/models/test_135i_second.py has the scan after others of a session (`after_pass`;
a third owner's, 2026-12-20). It has run on an owner's scanner as the first scan of a session (2026-12-21).
What differs from scan.Scan on a 135i:

- the scan-mode table sets reg 0x0c = 01 (a cycle of two lines) and reg 0x19 bit 3 (the line counter that switches
  the infrared light, reg 0x32 bit 5, by itself: the bit then reads either way);
- every shot of the front end is two lines, the dark and the white lines 256;
- for the dark lines the counter and the light are switched off (reg 0x19 = 00, reg 0x32 = 9d) and on again after
  them (reg 0x19 = 08, reg 0x32 = bd);
- two shading tables, each from its own lines: the even lines (infrared; the first line of a scan is infrared)
  into the table at shading.ADDRESS with the level 0xf000, the odd ones (colour) into the second with 0x16000;
- after the pass reg 0x32 bit 5 and reg 0x19 are cleared.

Not known, and guessed here: which of the two lines of a shot the vendor's driver reads the front end's levels
from (the recording has no image data, and the codes it sent follow from them). Ours takes of every pixel the
brighter of the two, so that neither light is cut off by the gain; the vendor's codes may differ.

The data handed to the sink are the lines as they come, infrared first; optiscan/picture/infrared.py
(`write_toggle`) makes pass.raw and infrared.raw of them.
"""

from __future__ import annotations

import time

from optiscan.plustek.chip import afe, session, shading
from optiscan.plustek.chip.sequence import REG_STATUS, STATUS_IDLE, Aborted
from optiscan.plustek.sequences.calibrate import PAUSE_SETTLE, pixels
from optiscan.plustek.sequences.scan import LINEDARK, Scan, samples

IRMASK, CNT0_EN = 0x20, 0x08
PAUSE_DARK = 0.1  # after the lamp, the counter and the infrared light are switched off (the plain scan: 0.3 s)


class ToggleScan(Scan):
    first_shot = ("00d=01", "00d=05", "00d=07")
    first_shot_pause = 0.0  # the recording has no pause before them

    def __init__(self, io, sink, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False, after_pass: bool = False):
        super().__init__(io, sink, sleep, clock, lamp_on, after_pass=after_pass)
        if self.model.product_id not in session.SHAPES_TOGGLE:
            raise ValueError(f"the {self.model.name} has no infrared light")
        self.shape = session.shape(self.model, toggle=True)
        self.pass_lines, self.pass_line_bytes = self.shape.lines, self.shape.line_bytes

    def expect(self, reg: int, *known: int) -> int:
        if reg == 0x32:  # the chip switches the light itself: bit 5 reads either way
            known = tuple(k | IRMASK for k in known) + tuple(k & ~IRMASK for k in known)
        return super().expect(reg, *known)

    def scan_line(self, name: str, length: int) -> list:
        """A shot of two lines, an infrared and a colour one: of every pixel the brighter (see the module)."""
        data = self.scan_block(name, 2 * length, self.lit)
        self.lines[name] = data
        both = pixels(data)
        half = len(both) // 2
        return [tuple(map(max, a, b)) for a, b in zip(both[:half], both[half:])]

    def _levels(self, name: str, block: int, line_pixels: int) -> tuple:
        """(infrared, colour) levels of a block of lines taken in turn."""
        lines = samples(self.blocks[name], line_pixels)
        return shading.level(lines[0::2]), shading.level(lines[1::2])

    def _shading(self, offsets, dac_diff) -> dict:
        dark_offsets = [afe.adjust_offset(o, LINEDARK, d) for o, d in zip(offsets, dac_diff)]
        scan_offsets = [afe.adjust_offset(o, self.pixel_dark, d) for o, d in zip(dark_offsets, dac_diff)]
        block, line_pixels = 2 * session.SHADING_LINES * self.shape.line_bytes, self.shape.line_pixels

        self.where = "dark lines"
        self.text("003=20", "019=00")
        self.write((0x32, self.read(0x32) & ~IRMASK))
        self.sleep(PAUSE_DARK)
        self.text(*self.shape.clock_block, *self.shape.cal_dark)
        self.codes(5, map(afe.offset_register, dark_offsets))
        self.blocks["dark lines"] = self.scan_block("dark lines", block, STATUS_IDLE)
        dark = self._levels("dark lines", block, line_pixels)
        self._upload_shading(shading.dark_entries(dark[0]))
        self.expect(0x100, 0xF0)
        self.expect(REG_STATUS, STATUS_IDLE)
        self._upload_shading(shading.dark_entries(dark[1]), shading.ADDRESS_SECOND)

        self.where = "white lines"
        self.text("003=30", "019=%02x" % CNT0_EN)
        self.write((0x32, self.read(0x32) | IRMASK))
        self.codes(5, map(afe.offset_register, scan_offsets))
        self.expect(REG_STATUS, self.lit)
        self.sleep(PAUSE_SETTLE)
        self.expect(REG_STATUS, self.lit)
        self.text(*self.shape.clock_block, *self.shape.cal_white)
        t0 = self.start_scan("white lines", 0x23)
        try:
            self.wait_data("white lines", t0, 2)
            self.send(session._read(block)[:1])
            self.blocks["white lines"] = self.io.bulk_in(block)
            reply = self.io.control_in(0x8E, 0x0018, 1)
            if reply != b"\x02":
                raise Aborted(f"white lines: the read answered {reply.hex()}")
        finally:
            self.text("001=22")
        self._white_lines_end()  # waits: the recording has no pause here, and an owner's 135i was still at it (2026-12-20)
        white = self._levels("white lines", block, line_pixels)
        self._upload_shading(shading.final_entries(dark[0], white[0], shading.PIXELGAIN_INFRARED))
        self.expect(0x100, 0xF0)
        self.expect(REG_STATUS, self.lit)
        self._upload_shading(shading.final_entries(dark[1], white[1], shading.PIXELGAIN_TOGGLE), shading.ADDRESS_SECOND)
        return {"dark_offsets": dark_offsets, "scan_offsets": scan_offsets, "dark": dark[1], "white_lines": white[1],
                "dark_infrared": dark[0], "white_infrared": white[0], "dark_by_exposure": {1: dark[1]}, "dark_seconds": {}}

    def _lights_off(self) -> None:
        self.write((0x32, self.read(0x32) & ~IRMASK))
        self.text("019=00")
