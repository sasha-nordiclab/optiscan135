"""A whole scan as the vendor driver makes it, step for step: front-end
calibration (optiscan/plustek/sequences/calibrate.py), 128 dark and 128 white lines with the two
shading tables, the pass over the holder at 3600 dpi, the return of the holder.

Written from the two recordings of a scan; tests/driver/test_scan.py replays both,
reads and pauses included, and optiscan/plustek/chip/shading.py reproduces the vendor's tables
from the lines of those recordings entry for entry. It follows the holder load
(optiscan/plustek/sequences/load.py). The vendor's SPI flash write after the pass (a counter) is not
sent.

The dark and white lines are taken with motor power off. The pass runs the
transport motor for about 200 s; the chip then brings the holder back by itself
(reg 0x02 = 30 has AGOHOME), about 15 s. If the data stops coming or the holder
is not back in time, the motor stop of optiscan/plustek/chip/sequence.py is sent and the run
ends; the holder then stays where it is.

First run on the scanner 2026-12-07: 36219 lines in 202.8 s, the holder back
15.4 s after the last data (docs/protocol.md, "Whole session").

`step_select=2` is not the vendor's scan: the pass is made in quarter steps to
make the motor quieter (docs/protocol.md, "Motor tables"). Reg 0xa0 goes from
09 to 0a before the tables are sent and back to 09 when the holder is back,
and the scan table is the one the driver's own arithmetic gives for that step
select: half the step period, four steps per line. Nothing else differs. The
holder must then be back within 17 s instead of 25, in case the chip counts
the way back in steps of the pass. First run on the scanner 2026-12-07:
36219 lines in 202.8 s, the holder back after 15.4 s, as with half steps.

`step_select=3`, eighth steps, is the default of the whole pass of the `scan`
command since 2026-12-08: reg 0xa0 = 0b, a quarter of the step period, eight
steps per line. First run on the scanner 2026-12-08, at sensor speed 1 and
exposure 2: 36219 lines in 405.6 s, the holder back after 15.5 s, the frames
where the quarter-step pass has them; the quietest of the three to the owner's
ear. Step select 4 only makes the motor hum (optiscan/plustek/trials/steptest.py). The passes
frame by frame (optiscan/plustek/sequences/framescan.py) are made in eighth steps too (run on the
scanner 2026-12-08, docs/protocol.md, "Every move in eighth steps"). Bits 3-5
of reg 0xa0, the step of the fast moves, are `moves.select`'s: the pass writes
reg 0xa0 with both and writes `moves.reg_a0()` back after the return.

Given a 135i (io.model): the vendor's scan (half steps, exposure 1, its own levels; 600, 1200, 1800, 2400, 3600 or
7200 dpi) on that model's line, tables and registers (session.shape), with its own end of the pass (`_return_135i`), as
the first scan of a session or a later one (`after_pass`, `loaded_again`). Replayed against its owners' recordings
(tests/models/test_135i.py, tests/models/test_135i_second.py); at 1200, 3600 and 7200, and as a later scan, it has run on an owner's scanner
(2026-12-20 to 22). A pass of our own on a 135i is `Scan.own`.
"""

from __future__ import annotations

import re
import time

from optiscan.plustek import models
from optiscan.plustek.chip import afe, motor_tables, moves, session, shading
from optiscan.plustek.chip.sequence import FEEDFSH, MOTORENB, REG_STATUS, SCANFSH, Aborted, Cancelled, Write

from .calibrate import PAUSE_SETTLE, SCAN_STOP_SECONDS, STATUS_IDLE, FrontEnd

LINEDARK = 0x300   # config: black level asked for the dark lines
PIXELDARK = 0x200  # and added for the white lines and the pass
BLOCK = session.SHADING_LINES * session.LINE_BYTES
PAUSE_LAMP_DARK = 0.3      # after the lamp is switched off
PAUSE_AFTER_WHITE = 0.1    # before the scan bit is cleared
RETURN_LIMIT_SECONDS = 25.0  # the holder was back 15.4 s after the last data in both recordings
RETURN_LIMIT_QUARTER_SECONDS = 17.0
HALF, QUARTER, EIGHTH = 1, 2, 3  # step select of the pass (reg 0xa0 bits 0-2)
DEFAULT_STEPS = EIGHTH  # of every pass at 3600 and 7200 dpi; the finest the scanner does
REG_A0 = {HALF: 0x09, QUARTER: 0x0A, EIGHTH: 0x0B}  # bits 0-2 only (bits 3-5, the step of fast moves, are moves.select)
# Not the vendor's: (level the gain codes bring open light to, level the
# shading table brings it to), per channel. The vendor's are both above full
# scale (0x14000; 0x15000 for blue in the table), which cuts the white lines
# off at 65535 and leaves the table without its gains (docs/protocol.md, "What
# the vendor's levels leave uncorrected").
_UNCUT = (0xC000, 0xC000, 0xC000)  # three quarters of full scale
OPEN_LIGHT = (_UNCUT, _UNCUT)      # for a pass over an empty holder: open light is measured
# For film: white lines not cut off. With the vendor's levels the gain codes
# bring open light to 0x14000 / 0x10000 = 1.25 of full scale and the table,
# whose white lines are all 65535, multiplies by PIXELGAIN / 0x10000 once more;
# these levels are that product, so the pictures come out as bright.
# A 135i's own table level is already what the picture is brought to: its vendor's gain codes leave the white lines
# below full scale, and nothing is cut off.
_FULL_SCALE = 0x10000


def flat(model=models.OF135) -> tuple:
    """The levels for film on `model` (FLAT: the 135's)."""
    p = model.profile
    return _UNCUT, tuple(g * max(line, _FULL_SCALE) // _FULL_SCALE for g, line in zip(p.pixel_gain, p.line_gain))


FLAT = flat()
TICK_NS = 400                # motor counter tick once a scan is set up


# Not the vendor's settings but its arithmetic (CScan::StartScan1 with
# MultiExposure, CAsic::SetSTEPNO, SetBUFSEL; docs/protocol.md, "Longer
# exposure in the vendor driver"): the line period of the pass, and with it the
# exposure, is `exposure` times the 14000 ticks of the calibration.
LPERIOD = 14000
MOTOR_DPI = 3600  # config MotorDPI: full steps per inch
EXPOSURES = (1, 2, 3, 4, 6, 8)
EXPOSURE = 2  # what the commands use unless told otherwise; the class below keeps the vendor's 1
_HALF_SCALE = (0x8000, 0x8000, 0x8000)  # level of the gain codes for exposure 3 and 4
# An exposure may also be a number in between (2.5): the line period is then the nearest multiple of PERIOD_STEP
# ticks, which keeps the step period of the motor a whole number of ticks for a line (eighth steps at 3600 per
# inch divide the line period by 8, at 7200 by 4), so the holder still moves exactly a line per line. The whole
# exposures give the periods they always gave (14000 is 875 x 16). Not the vendor's, whose MultiExposure is whole.
PERIOD_STEP = 16


def exposure_ticks(exposure) -> int:
    """The line period of a pass of `exposure`, in ticks."""
    return round(LPERIOD * exposure / PERIOD_STEP) * PERIOD_STEP


def exposure_allowed(exposure, known=EXPOSURES) -> bool:
    """One of `known`, or any number between 1 and the longest of them."""
    return isinstance(exposure, (int, float)) and not isinstance(exposure, bool) and (exposure in known or 1 <= exposure <= max(known))


def divided(levels, exposure) -> tuple:
    """Levels of a shading table for a pass of `exposure`: divided by it (by the line period it really gets)."""
    return tuple(g * LPERIOD // exposure_ticks(exposure) for g in levels)


def line_period(ticks: int) -> str:
    """Register line that sets LPERIOD."""
    return "07d=%02x 07e=%02x 07f=%02x" % tuple(ticks.to_bytes(3, "big"))


def step_count(table) -> int:
    """STEPNO and FASTNO for a scan table: steps up to the first of its
    constant period (CAsic::SetSTEPNO)."""
    return table.index(table[-1]) + 1


def buffer_select(table, lperiod: int, line_bytes: int = session.LINE_BYTES) -> int:
    """Reg 0x2b for the pass (CAsic::SetBUFSEL with FWDSTEP 0): the lines taken
    while the motor comes up to speed, in units of 0x2000 bytes."""
    lines = (sum(table[: step_count(table)]) + lperiod) // lperiod
    return max(1, (lines * line_bytes + 0x1FFF) // 0x2000)


def pass_registers(table, exposure: int, dpi: int = 3600, lines: int | None = None,
                   line_bytes: int = session.LINE_BYTES, base=session.PASS, channel_ticks: int = 0) -> tuple:
    """`base` (session.PASS, or another model's) with the line period, step count and buffer select of a longer
    exposure, and the line count of another resolution along the holder or of a part of it (`lines`).
    `channel_ticks`: what regs 0x90-0x92 hold at the vendor's line period; it grows with the exposure."""
    lperiod, steps = exposure_ticks(exposure), step_count(table)
    swap = {
        "025=.. 026=.. 027=..": "025=%02x 026=%02x 027=%02x" % tuple((lines or session.pass_lines(dpi)).to_bytes(3, "big")),
        "07d=.. 07e=.. 07f=..": "07d=%02x 07e=%02x 07f=%02x" % tuple(lperiod.to_bytes(3, "big")),
        "0a4=00 0a5=..": "0a4=00 0a5=%02x" % steps,
        "0aa=00 0ab=..": "0aa=00 0ab=%02x" % steps,
        "02b=..": "02b=%02x" % buffer_select(table, lperiod, line_bytes),
    }
    if channel_ticks:
        swap["090=.. 091=.. 092=.."] = channel_period(channel_ticks, lperiod)
    out = []
    for line in base:
        for old, new in swap.items():
            if new is not None and re.search(old, line):
                line = re.sub(old, new, line, count=1)
                swap[old] = None
        out.append(line)
    if any(swap.values()):
        raise RuntimeError("the registers of the pass have changed: " + ", ".join(k for k, v in swap.items() if v))
    return tuple(out)


def channel_period(channel_ticks: int, lperiod: int) -> str:
    """Regs 0x90-0x92 for a line period of `lperiod` ticks: the share of the line they hold at the vendor's."""
    return "090=%02x 091=%02x 092=%02x" % tuple(round(channel_ticks * lperiod / LPERIOD).to_bytes(3, "big"))


def scan_table(step_select: int, exposure: int = 1, dpi: int = 3600, shape=None) -> tuple:
    """The scan table of CAsic::SetSTEPNO: the curve cut off at the step
    period that moves the holder one line of `dpi` per line period. `shape`: another model's tick and curve
    (session.Shape), and the line periods its line lasts (two at a 135i's 7200: 28000 ticks a half step, as its vendor's
    table has it); a line period at which its curve never gets the holder fast enough is refused."""
    tick, curve = (shape.tick_ns, shape.curve) if shape is not None else (TICK_NS, motor_tables.CURVE)
    period = exposure_ticks(exposure) * (shape.line_periods if shape is not None else 1) * dpi // (MOTOR_DPI << step_select)
    if motor_tables.curve_table(tick, fast=False, curve=curve, step_select=step_select)[-1] > period:
        raise ValueError("the holder cannot go a line of %d dpi in a line period of exposure %g: take a longer exposure" % (dpi, exposure))
    return motor_tables.curve_table(tick, fast=False, curve=curve, step_select=step_select, slowest_period=period)


def ramp_lag(dpi: int, exposure: int = 1) -> float:
    """Lines by which the picture of a half-step pass comes late because the
    holder is still coming up to speed: the lines taken during the ramp less
    the lines the ramp's steps are worth. 1.8 at 3600 dpi, 8.3 at 300. Worked
    out from the scan table, not measured."""
    table = scan_table(HALF, exposure, dpi)
    steps = step_count(table)
    return sum(table[:steps]) / exposure_ticks(exposure) - steps * dpi / (MOTOR_DPI << HALF)


PAUSE_AFTER_RETURN = 0.52
STATUS_BACK = STATUS_IDLE | FEEDFSH  # 0xf8
# After a pass ended early the holder is back at the home sensor with the "scan finished" bit clear: 0xe8, and reg 0x33
# reads 2e for 0e (seen once on the scanner, 2026-12-09, a pass cancelled after 336 lines).
STATUS_BACK_CUT = STATUS_BACK & ~SCANFSH
# 0xc8: a pass cancelled in its first lines (16 of them, 2026-12-10 00:04, once): the holder had not left the home
# sensor, the chip had no way back to make, and "feed finished" stays clear as well. Motor off, sensor on.
STATUS_BACK_AT_ONCE = STATUS_BACK_CUT & ~FEEDFSH
STATUS_BACK_ANY_CUT = (STATUS_BACK, STATUS_BACK_CUT, STATUS_BACK_AT_ONCE)
# The 135i (owner's recordings of a scan, 2026-12-17 and 2026-12-18)
PAUSE_135I_AFTER_PASS = 0.8   # between the scan bit cleared and the registers that follow the pass
PAUSE_135I_IDLE_POLL = 0.9    # the vendor program's idle look at regs 0x31 and 0x100
REG15_135I, SHUTTER_135I = 0x90, 0x10
STATUS_135I_RETURNING = 0xF1  # the holder on its way home: motor on, lamp off, the loader's sensor clear


def samples(data: bytes, line_pixels: int = session.LINE_PIXELS) -> list:
    """Image bytes -> one sequence of samples per line."""
    if len(data) % 2:
        raise ValueError(f"image data of {len(data)} bytes: not a whole number of 16-bit samples")
    words = memoryview(data).cast("B").cast("H")
    n = line_pixels * 3
    return [words[i : i + n] for i in range(0, len(words), n)]


class Scan(FrontEnd):
    pass_reg02 = 0x30  # reg 0x02 of the pass; optiscan/plustek/sequences/framescan.py sets other values for passes that stay or run backwards
    # optiscan/plustek/sequences/widescan.py and optiscan/plustek/trials/speedtest.py only: a pass read without the shading table (scan mode
    # 03, as the calibration scans, for 23), other registers of the pass and
    # another length of a line. Not the vendor's.
    pass_mode = 0x23
    pass_swap: dict = {}
    pass_line_bytes = session.LINE_BYTES
    # optiscan/plustek/sequences/widescan.py only: the registers and the length of the lines taken
    # without the motor (_still_lines).
    still_registers = session.CAL_DARK
    still_bytes = BLOCK

    @property
    def motor_reverse(self) -> bool:
        return bool(self.pass_reg02 & 0x04)

    def __init__(self, io, sink, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
                 step_select: int = HALF, levels=None, exposure: int = 1, dpi: int = 3600, after_pass: bool = False):
        """`sink(data)` takes the image data of the pass as it arrives.
        `dpi`: resolution along the holder (session.PASS_DPIS). Below 3600 the
        holder moves faster and the pass has fewer lines; a line still has all
        5184 pixels. Not seen in a recording: the vendor's arithmetic for the
        step period, the step count, the buffer select and the line count
        (docs/protocol.md, "Other resolutions"). Half steps only. 7200: the
        holder moves half a line of the sensor per line, in quarter steps
        (two a line); a line is as wide and as long exposed as at 3600, and
        the pass takes twice the time. Not a resolution of the vendor's
        (PhysicalDpi 3600); run on the scanner once (2026-12-07).
        `levels`: OPEN_LIGHT, FLAT or None for the vendor's.
        `exposure`: line period of the pass in units of the vendor's; above 1
        only with `levels`, whose table level is divided by it, so that the
        pictures stay as bright (1 to 8, also in between, as 2.5: exposure_ticks; numbers in
        between ran on the scanner in frametest, 2026-12-09). For film only: what lets through more than
        about 1 / exposure of the open light is cut off. Above 1 the dark
        lines are taken a second time at the line period of the pass
        (_dark_lines; not the vendor's, run on the scanner 2026-12-07)."""
        if step_select not in REG_A0:
            raise ValueError("step select must be 1 (half), 2 (quarter) or 3 (eighth)")
        super().__init__(io, sleep, clock, lamp_on, after_pass)
        # Another model than the 135 (`vendor_only`: its calibration is the vendor's): the vendor's scan as its
        # recordings have it, or `own`: the 135's passes (finer steps, longer exposures, parts of the holder, both
        # directions) by the vendor's arithmetic on that model's tick, curve and registers, with our levels.
        vendors = step_select == HALF and levels is None and exposure == 1
        self.own = self.vendor_only and not vendors
        if self.own and levels is None:
            raise ValueError(f"a pass of our own on the {self.model.name} takes our levels")
        if self.vendor_only:  # the model's own line; the 135's stay what the classes say (optiscan/plustek/sequences/widescan.py has its own)
            # the vendor's scan: ValueError where no recording has that resolution; ours: the line of 3600 at any
            # resolution up to it, above it the vendor's line of both rows (a 135i at 7200: written 2026-12-28 from its
            # vendor's whole scan at 7200, which ran on owners' scanners; a pass of our own on that line ran on none)
            self.shape = session.shape(self.model, 3600 if self.own and dpi <= 3600 else dpi)
            self.pass_line_bytes = self.shape.line_bytes
        self.step_select = step_select
        self.pixel_gain = self.profile.pixel_gain
        if not exposure_allowed(exposure):
            raise ValueError(f"exposure must be between 1 and {max(EXPOSURES)}")
        if exposure > 1 and levels is None:
            raise ValueError("a longer exposure needs levels that keep the white lines below full scale")
        self.exposure = exposure
        # Not the vendor's: line periods, in units of the vendor's, at which
        # dark lines are taken besides the vendor's own (_dark_lines).
        self.dark_exposures = {exposure} - {1}
        vendors_135i = self.vendor_only and not self.own
        self.pass_lines = self.shape.lines if vendors_135i else session.pass_lines(dpi)
        if dpi < 3600 and step_select != HALF:
            raise ValueError("below 3600 dpi the pass is made in half steps")
        if dpi > 3600 and step_select == HALF and not vendors_135i:
            raise ValueError("above 3600 dpi the pass is not made in half steps")
        self.dpi = dpi
        # The vendor raises the black level by PIXELDARK after the dark lines.
        # The shading table does not take that out again but multiplies it by
        # its gain: about 1100 counts of black in the pictures with our levels,
        # more at the ends of the line. With our levels it is left out: black
        # is what the dark lines measured, and the table brings it to zero.
        self.pixel_dark = PIXELDARK
        if levels is not None:
            self.pixel_dark = 0
            self.line_gain, self.pixel_gain = levels
        if exposure > 1:
            self.pixel_gain = divided(self.pixel_gain, exposure)
            if exposure > 2:
                self.line_gain = _HALF_SCALE
        self.sink = sink
        self.blocks: dict[str, bytes] = {}

    def steps(self) -> dict:
        self._setup()
        result = self._front_end()
        result.update(self._shading(result["offsets"], result["dac_diff"]))
        result.update(self._pass())
        result.update(self._return())
        return {**result, "lines": self.lines, "blocks": self.blocks, "status": self.status}

    def _upload_shading(self, entries, address: int = shading.ADDRESS) -> None:
        wire, announced = shading.pack(entries)
        split = len(wire) - 512  # the driver sends the last block on its own
        self.send([session._setup(address, announced, True)])
        self.io.bulk_out(wire[:split])
        self.io.bulk_out(wire[split:])
        for _ in range(256):  # the chip busy with the write: read again, as Sequence.upload (EndWriteTransaction)
            reply = self.io.control_in(0x8E, 0x0018, 1)
            if not reply[0] & 0x0C:
                break
        if reply != b"\x02":
            raise Aborted(f"{self.where}: table upload answered {reply.hex()}")

    def _dark_lines(self, exposure: int, offsets) -> tuple[list[int], float]:
        """Not the vendor's (run on the scanner 2026-12-07): the dark lines once more with the
        line period of a pass of `exposure`, because the dark current of the
        sensor grows with the exposure. The vendor's dark scan again, set-up
        and all, with LPERIOD written after its registers and put back after
        the scan; nothing moves (reg 0x02 = 00). Returns the level and the
        seconds the scan took: 0.72 x exposure if LPERIOD times these lines."""
        data, seconds = self._still_lines("dark lines, exposure %g" % exposure, exposure_ticks(exposure), offsets, STATUS_IDLE)
        return shading.level(samples(data, self.shape.line_pixels)), seconds

    def period(self, ticks: int) -> tuple:
        """The register lines that set the line period, with the registers that go with it on this model."""
        lines = (line_period(ticks),)
        if self.own and self.shape.channel_ticks:
            lines += (channel_period(self.shape.channel_ticks, ticks),)
        return lines

    def _still_lines(self, name: str, ticks: int, offsets, status_after: int) -> tuple[bytes, float]:
        """128 lines with motor power off and no shading at a line period of
        `ticks`: the vendor's dark scan with LPERIOD written after its
        registers and put back after the scan. With the lamp off these are
        dark lines; with it on, open light as the sensor gives it."""
        self.where = name
        registers, length = self.still_registers, self.still_bytes
        if self.vendor_only:  # another model: its own dark lines
            registers, length = self.shape.cal_dark, session.SHADING_LINES * self.shape.line_bytes
        self.text(*self.shape.clock_block, *registers)
        self.codes(5, map(afe.offset_register, offsets))
        self.text(*self.period(ticks))
        t0 = self.clock()
        try:
            read_ms = 5000 + session.SHADING_LINES * ticks * TICK_NS // 1_000_000
            data = self.blocks[name] = self.scan_block(name, length, status_after, read_ms)
        finally:
            self.text(*self.period(LPERIOD))
        return data, self.clock() - t0

    def _shading(self, offsets, dac_diff) -> dict:
        dark_offsets = [afe.adjust_offset(o, LINEDARK, d) for o, d in zip(offsets, dac_diff)]
        scan_offsets = [afe.adjust_offset(o, self.pixel_dark, d) for o, d in zip(dark_offsets, dac_diff)]

        self.where = "dark lines"
        self.text("003=20")
        self.sleep(PAUSE_LAMP_DARK)
        block, line_pixels = session.SHADING_LINES * self.shape.line_bytes, self.shape.line_pixels
        self.text(*self.shape.clock_block, *self.shape.cal_dark)
        self.codes(5, map(afe.offset_register, dark_offsets))
        data = self.blocks["dark lines"] = self.scan_block("dark lines", block, STATUS_IDLE)
        dark = shading.level(samples(data, line_pixels))
        self._upload_shading(shading.dark_entries(dark))
        # The white lines are taken at the vendor's line period and come back
        # with the table above applied; the darks below go into the tables of
        # the passes only.
        darks, seconds = {1: dark}, {}
        for n in sorted(self.dark_exposures):
            darks[n], seconds[n] = self._dark_lines(n, dark_offsets)
        other_light = self._other_light(dark_offsets, dark)  # while the lamp is off

        self.where = "white lines"
        self.text("003=30")
        self.codes(5, map(afe.offset_register, scan_offsets))
        self.expect(REG_STATUS, self.lit)
        self.sleep(PAUSE_SETTLE)
        self.expect(REG_STATUS, self.lit)
        self.text(*self.shape.clock_block, *self.shape.cal_white)
        t0 = self.start_scan("white lines", 0x23)
        try:
            self.wait_data("white lines", t0, 2)
            self.send(session._read(block)[:1])
            data = self.blocks["white lines"] = self.io.bulk_in(block)
            reply = self.io.control_in(0x8E, 0x0018, 1)
            if reply != b"\x02":
                raise Aborted(f"white lines: the read answered {reply.hex()}")
            self.sleep(PAUSE_AFTER_WHITE)
        finally:
            self.text("001=22")
        self._white_lines_end()
        white = shading.level(samples(data, line_pixels))
        self._upload_shading(shading.final_entries(darks.get(self.exposure, dark), white, self.pixel_gain))
        return {"dark_offsets": dark_offsets, "scan_offsets": scan_offsets, "dark": dark, "white_lines": white,
                "dark_by_exposure": darks, "dark_seconds": seconds, **other_light}

    def _white_lines_end(self) -> None:
        """The scan bit is cleared: the chip has stopped, as the recordings read it. One that is still at it (reg 0x100
        = f1, 0x101 = dd on an owner's 135i, 2026-12-20, 2 ms after the last line) is given SCAN_STOP_SECONDS."""
        t0 = self.clock()
        while (stopped := self.read(0x100)) & 0x03:
            if self.clock() - t0 > SCAN_STOP_SECONDS:
                raise Aborted("white lines: the scan does not stop (reg 0x100)")
        if stopped != 0xF0:
            raise Aborted(f"white lines: reg 0x100 reads {stopped:02x}, the vendor traces have f0")
        while (status := self.read(REG_STATUS)) & MOTORENB:
            if self.clock() - t0 > SCAN_STOP_SECONDS:
                raise Aborted("white lines: the motor bit stays up (reg 0x101)")
        if status != self.lit:
            raise Aborted(f"white lines: reg 0x101 reads {status:02x}, the vendor traces have {self.lit:02x}")

    def _other_light(self, dark_offsets, dark) -> dict:
        """What a run takes, with the lamp off after the dark lines, for a light of its own (framescan.FramePasses:
        the white lines of a 135i's infrared light). Nothing here, and nothing is sent."""
        return {}

    lamp_line = "003=30"  # the lamp for a pass; a pass by the infrared light alone keeps it off

    def _pass(self) -> dict:
        self.where = "pass, set-up"
        self.expect(REG_STATUS, self.lit)
        self.expect(0x100, 0xF0)
        self.expect(REG_STATUS, self.lit)
        self.text("00a=48", *self.shape.clock_block)
        self.expect(REG_STATUS, self.lit)
        fast, slow, registers = self._pass_tables()
        for address in session.TABLE_FAST:
            self.upload(address, fast)
        self.expect(REG_STATUS, self.lit)
        for address in session.TABLE_SCAN:
            self.upload(address, slow)
        self.sleep(0.014)
        self.text(self.lamp_line, *registers)
        if self.profile.period_read_back:  # by the vendor's program, before it starts a 135i
            for reg, value in zip((0x7D, 0x7E, 0x7F), exposure_ticks(self.exposure).to_bytes(3, "big")):
                self.expect(reg, value)
        t0 = self.start_scan("pass", self.pass_mode, motor_power=True)
        try:
            self.wait_data("pass", t0, 3)
            left = self.pass_lines * self.pass_line_bytes
            chunk = session.READ_CHUNK if not self.vendor_only else self.shape.read_lines * self.pass_line_bytes
            while left:
                n = min(left, chunk)
                self.send(session._read(n)[:1])
                self.sink(self.io.bulk_in(n))
                left -= n
        except Cancelled:
            if self.pass_reg02 != 0x30:  # no AGOHOME, or a pass backwards: the chip does not bring the holder home
                self._cancelled_away()
                raise
            self._cancelled_home()
            raise
        except BaseException:
            self.stop()
            raise
        seconds = self.clock() - t0
        self.data_end = self.clock()
        self.where = "pass, end"
        self._end_pass()
        return {"pass_seconds": seconds}

    def _end_pass(self, cut: bool = False) -> None:
        """The end of the read, the lamp off, the scan bit cleared. `cut`: sent early, whatever the read answers."""
        self.text(*self.shape.pass_end)
        self.send([Write(0x8D, 0, b"\x00")])
        reply = self.io.control_in(0x8E, 0x0018, 1)
        if reply != b"\x02" and not cut:
            raise Aborted(f"pass: the end of the read answered {reply.hex()}")
        self.read(REG_STATUS)
        self.text("003=20", "001=22")

    def _fast_table(self) -> bytes:
        """The fast table for the moves once a scan is set up, packed: in the step of optiscan/plustek/chip/moves.py."""
        m = self.shape
        if m.back_ratio is None:  # the 135: the speed optiscan/plustek/chip/moves.py is set to
            return moves.table(m.fast_tick_ns)
        if moves.select == HALF:
            return motor_tables.pack(m.fast_table)
        # another model in finer steps: the vendor's speed for it, by its arithmetic (ran on two owners' 135i's; the long way
        # home stalled on one, docs/protocol/holder.md)
        return motor_tables.pack(motor_tables.curve_table(
            m.fast_tick_ns, fast=True, curve=m.curve, back_ratio=m.back_ratio, step_select=moves.select, entries=moves.entries()))

    def _pass_tables(self) -> tuple:
        """The fast table and the scan table, packed, and the registers of the pass."""
        m = self.shape
        if self.vendor_only and not self.own:
            return motor_tables.pack(m.fast_table), motor_tables.pack(m.scan_table), m.pass_
        shape = m if self.own else None
        fast, slow = self._fast_table(), motor_tables.pack(m.scan_table)
        registers = m.pass_
        if moves.reg_a0(self.step_select) != REG_A0[HALF] or moves.written:
            self.write((0xA0, moves.reg_a0(self.step_select)))
        if self.step_select != HALF:
            slow = motor_tables.pack(scan_table(self.step_select, shape=shape))
        if (self.exposure > 1 or self.dpi != 3600 or self.pass_lines != session.pass_lines(self.dpi)
                or self.pass_line_bytes != m.line_bytes):
            table = scan_table(self.step_select, self.exposure, self.dpi, shape)
            slow = motor_tables.pack(table)
            registers = pass_registers(table, self.exposure, self.dpi, self.pass_lines, self.pass_line_bytes, m.pass_,
                                       m.channel_ticks if self.own else 0)
        if self.pass_reg02 != 0x30:  # optiscan/plustek/sequences/framescan.py: MTRREV (0x04) and/or no AGOHOME (0x20) in the pass's reg 0x02 = 30; not the vendor's
            registers = session.swapped(registers, {"002=30": "002=%02x" % self.pass_reg02})
        if self.pass_swap:
            registers = session.swapped(registers, self.pass_swap)
        if moves.select != HALF:  # the ramp of the chip's own return
            registers = session.swapped(registers, {"0ae=00 0af=ff": "0ae=%02x 0af=%02x" % tuple(v for _, v in moves.ramp())})
        return fast, slow, registers

    shutter_set = True  # a 135i: reg 0x15 bit 4, set by the scan-mode table and cleared after a pass

    home = False  # a cancelled pass ended with the holder back at the home sensor

    def _cancelled_away(self) -> None:
        """A cancel in a pass without AGOHOME or a pass backwards: the motor stop, the holder stays where it is
        (optiscan/plustek/sequences/framescan.py brings it home after a pass that stays)."""
        self.stop()

    def _cancelled_home(self) -> None:
        """A cancelled pass: the end of a whole pass sent early. The vendor
        driver (CScan::StopScanThread, CScanApi::StopScan, decompiled) ends the
        read, clears the scan bit and waits for the motor; reg 0x02 keeps
        AGOHOME, so the chip turns the holder round as it does after the last
        line. `home` is set when the holder is back and the scanner reads as
        after a whole pass; anything else raises Aborted, with the motor stop
        sent if the holder did not come back in time. Not in the recordings;
        run on the scanner 2026-12-10 (the Eject button during a whole pass)."""
        self.home = False
        self.where = "pass, cancelled"
        self.data_end = self.clock()
        try:
            self._end_pass(cut=True)
            self._return(cut=True)
        except Aborted as e:  # still the person's cancel, with what went wrong after it
            raise Cancelled(f"cancelled; {e}") from e
        except BaseException:
            self.stop()
            raise
        self.home = True

    def _return(self, cut: bool = False) -> dict:
        """Waits for the chip to bring the holder home. `cut`: the pass was ended early, and the status may read
        STATUS_BACK_CUT, or STATUS_BACK_AT_ONCE when it was ended before the holder had moved off the sensor."""
        back = STATUS_BACK_ANY_CUT if cut else (STATUS_BACK,)
        if not self.profile.waits_for_holder:
            return self._return_135i(back, cut)
        self.where = "holder coming back"
        t0 = self.data_end  # the chip turns the holder round when the last line is taken
        limit = RETURN_LIMIT_SECONDS if self.step_select == HALF else RETURN_LIMIT_QUARTER_SECONDS
        while self.read(0x100) & 0x03:
            if self.clock() - t0 > limit:
                self.stop()
                raise Aborted("the holder is not back after %.0f s" % limit)
        seconds = self.clock() - t0
        self.read(0x100)
        self.sleep(0.013)
        self.expect(REG_STATUS, *back)
        self.sleep(PAUSE_AFTER_RETURN)
        self.read(0x06)
        self.where = "after the pass"
        self.text("002=30", *session.AFTER_MOVE)
        self.expect(REG_STATUS, *back)
        if self.step_select != HALF:
            self.write((0xA0, moves.reg_a0()))
        return {"return_seconds": seconds}


    def _lights_off(self) -> None:
        """After the lamp is switched off behind a pass: optiscan/plustek/model135i/toggle.py switches the infrared light off."""

    def _return_135i(self, back: tuple, cut: bool) -> dict:
        """The vendor's program does not wait for a 135i's holder: 0.8 s after the scan bit is cleared it clears
        the shutter bit of reg 0x15 (SHUTTERREG 0x15, 0x10), writes what follows a move and switches the lamp
        off, all while the chip is bringing the holder home (reg 0x101 = f1: motor on, the loader's sensor
        clear). Then it only watches, as it does whenever it is idle: regs 0x31 and 0x100 every 0.9 s, and
        reg 0x101 once reg 0x100 shows the motor stopped. The same here, with the limit of the 135's return: the
        holder was home 15.0 and 15.6 s after the last data in the owner's two recordings. There the program sent
        the end of the pass 3 and 7 s after the last data, the holder already on its way; here it follows the
        data at once, as the vendor's does on a 135."""
        self.where = "after the pass"
        self.sleep(PAUSE_135I_AFTER_PASS)
        self.text("03a=00")
        self.write((0x15, self.expect(0x15, REG15_135I) & ~SHUTTER_135I))
        self.sleep(0.011)
        self.read(0x06)
        self.text("002=30", *session.AFTER_MOVE)
        self.shutter_set = False
        # after a pass of our own the holder may be home already, or the lamp bit read otherwise: only read
        moving = STATUS_135I_RETURNING if not (cut or self.own) else None
        for reg in (REG_STATUS, 0x100, REG_STATUS):
            if reg == REG_STATUS and moving is not None:
                self.expect(reg, moving)
            else:
                self.read(reg)
        self.text(*self.shape.after_return)
        self._lights_off()
        self.where = "holder coming back"
        t0 = self.data_end
        while True:
            self.read(0x31)
            if not self.read(0x100) & 0x03:
                break
            if self.clock() - t0 > RETURN_LIMIT_SECONDS:
                self.stop()
                raise Aborted("the holder is not back after %.0f s" % RETURN_LIMIT_SECONDS)
            self.sleep(PAUSE_135I_IDLE_POLL)
        seconds = self.clock() - t0
        self.expect(REG_STATUS, *back)
        if self.own and (self.step_select != HALF or moves.select != HALF):
            # the vendor's step select back: its quit and eject, which may follow, do not write reg 0xa0, and their
            # moves are reckoned in half steps (the passes and moves of ours write it before each)
            self.write((0xA0, REG_A0[HALF]))
        return {"return_seconds": seconds}


def scan(io, sink, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False,
         step_select: int = HALF, levels=None, exposure: int = 1, dpi: int = 3600, after_pass: bool = False) -> dict:
    return Scan(io, sink, sleep, clock, lamp_on, step_select, levels, exposure, dpi, after_pass).run()
