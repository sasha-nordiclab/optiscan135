"""The vendor driver's front-end calibration, step for step: scan set-up and
five single-line scans, with the gain and offset codes worked out from what
the scans return (optiscan/plustek/chip/afe.py).

Written from the two recordings of a scan; tests/driver/test_calibrate.py replays
both, reads and pauses included. It follows the holder load (optiscan/plustek/sequences/load.py)
and ends where the vendor switches the lamp off for its dark lines (`03 = 20`,
sent here too, so the lamp is off afterwards).

Each scan is one line with feed length 1 and reg 0x02 = 00: motor power is
off, nothing moves. The status register still shows the motor bit while the
chip counts its one step. A scan is refused unless this run itself wrote
reg 0x02 = 00 last.

Run on the scanner 2026-12-07 from the state the holder load leaves: levels
and codes like those of the recordings (docs/protocol.md, "Whole session").
It leaves reg 0x01 = 02, 0x02 = 00, 0x03 = 20, which is not the state `scan`
or a second run starts from.

Given a 135i (io.model), the same sequence on that model's values (session.shape, LINEGAIN_135I) and with its
reads; replayed against its owners' recordings of a first scan (tests/models/test_135i.py) and of the scans after it in the
same session (tests/models/test_135i_second.py). Both have run on an owner's scanner (2026-12-20 and 22).
"""

from __future__ import annotations

import struct
import time

from optiscan.plustek import models
from optiscan.plustek.chip import afe, init, session
from optiscan.plustek.chip.sequence import (
    BUFEMPTY,
    FEEDFSH,
    LAMP,
    LOADER,
    REG31,
    REG_STATUS,
    SCANFSH,
    START,
    STATUS_IDLE,
    Aborted,
    Sequence,
    Write,
    differences,
    unit_variants,
)

REG32_TABLE, REG32_HOME = 0x9F, 0x9D
DATA_READY_SECONDS = 1.0  # the vendor's limit for the first data of a scan
SCAN_STOP_SECONDS = 5.0   # and for the end of it
PAUSE_LAMP = 0.052        # after the lamp and standby writes
PAUSE_SETTLE = 0.012      # before the status read that follows a scan or a block

LINEGAIN = models.OF135.profile.line_gain  # config, Positive and Negative alike
LINEGAIN_135I = models.OF135I.profile.line_gain  # the 135i's file (driver 2.8.8.2): below full scale

# Exposure per colour (CAsic::AdjustTG, the branch for TGMODE other than 0; the
# vendor leaves it off for this model: MULTITG 0). TGMODE is bits 6 and 7 of
# reg 0x17 (CGL126::TGMODE), the vendor's value of the register is 0c. EXPR,
# EXPG, EXPB are three bytes each from 0x8a: a colour is exposed for the line
# period less its register, and no register is below MIN_TG
# (CAsic::MinTG: (0x1580 << DPIHW) / sensor speed, DPIHW 1, speed 2).
#
# From the trial on the scanner (2026-12-07, one line): the sensor has the
# shutter. The first register, at 0x8a, is the one of the channel our data has
# as blue, the last, at 0x90, of red. The pixels of a line are read from about
# count 8480 of the period to 13740; a register inside that puts its pulse in
# the readout: the channel steps to another level in the middle of the line
# and the covered pixels read thousands.
LINE_PERIOD = 14000
MIN_TG = 5504
READOUT_COUNTS = (8480, 13740)  # estimated from the two steps of that line
OPEN_PIXELS = 40                # the first pixels are covered
SECTIONS = 8
REG17, REG17_TGMODE1 = 0x0C, 0x4C


def exposure_registers(percent, period: int = LINE_PERIOD) -> tuple[int, int, int]:
    """EXPR, EXPG, EXPB for exposures of `percent` (red, green, blue) of the
    longest a line period allows, period - MIN_TG."""
    if any(not 1 <= p <= 100 for p in percent):
        raise ValueError("exposure per colour is 1 to 100 per cent")
    return tuple(period - (period - MIN_TG) * p // 100 for p in percent)


def exposure_lines(registers) -> tuple[str, str]:
    """Register lines that set the exposure registers and then TGMODE 1.
    `registers` are for red, green, blue; on the chip they go blue first."""
    data = b"".join(r.to_bytes(3, "big") for r in reversed(registers))
    return " ".join("%03x=%02x" % (0x8A + i, b) for i, b in enumerate(data)), "017=%02x" % REG17_TGMODE1


def in_readout(register: int) -> bool:
    """Whether the pulse of this register falls where the line is read."""
    return READOUT_COUNTS[0] <= register <= READOUT_COUNTS[1]


def section_ratios(line, reference, sections: int = SECTIONS) -> list[tuple[float, float, float]]:
    """Level of `line` against `reference` per channel, in equal sections of
    the open pixels: a pulse inside the readout shows as sections that differ."""
    n = (len(line) - OPEN_PIXELS) // sections
    out = []
    for s in range(sections):
        a = OPEN_PIXELS + s * n
        out.append(tuple(
            round(sum(p[c] for p in line[a:a + n]) / max(1, sum(p[c] for p in reference[a:a + n])), 4)
            for c in range(3)
        ))
    return out


EXPOSURE_OFF = ("017=%02x" % REG17, " ".join("%03x=00" % r for r in range(0x8A, 0x93)))

# State the holder load leaves: (0x01, 0x02, 0x09, 0x31, 0x32, 0x33, 0x100),
# read on the scanner 2026-12-07. Reg 0x03 and the lamp bit of 0x101 depend on
# whether the load switched the lamp on.
AFTER_LOAD_REGS = (0x01, 0x02, 0x09, 0x31, 0x32, 0x33, 0x100)
AFTER_LOAD = (0x22, 0x1C, 0x00, REG31, REG32_HOME, 0x0E, 0xF0)


def after_load_problem(state: tuple, reg03: int, status: int) -> str | None:
    """Reason not to start, or None if the scanner is as the holder load
    leaves it. `state` holds the values of AFTER_LOAD_REGS."""
    lamp = {0x00: 0, 0x30: LAMP}.get(reg03)
    if lamp is None:
        return "reg 0x03 reads %02x, after the load it is 00 or 30" % reg03
    if status != STATUS_IDLE | lamp:
        return "reg 0x101 reads %02x, after the load it is %02x" % (status, STATUS_IDLE | lamp)
    differ = differences(AFTER_LOAD_REGS, state, AFTER_LOAD)
    return "the scanner is not as the holder load leaves it: " + differ if differ else None


# State a whole pass leaves with the holder back inside (`scan --keep`), read
# on the scanner 2026-12-07: as after the load but for reg 0x02 (30: the pass
# ends with AGOHOME), the lamp register (20) and the feed-finished bit of reg
# 0x101 (f8). The scan set-up writes 0x02 and 0x03 before anything else.
AFTER_PASS = (0x22, 0x30, 0x00, REG31, REG32_HOME, 0x0E, 0xF0)
AFTER_PASS_REG03 = 0x20


# A pass ended early (a Stop of the editor) leaves, once the chip has brought the holder home: reg 0x33 = 2e for 0e
# and reg 0x101 without "scan finished" (e8), or without "feed finished" too when the holder had not left the home
# sensor (c8); read on the scanner 2026-12-09 and 2026-12-10 (optiscan/plustek/sequences/scan.py STATUS_BACK_CUT, STATUS_BACK_AT_ONCE).
# The eject from there has run; a pass begun from there has not (written 2026-12-12 for the editor's Stop that keeps
# the holder in).
AFTER_CUT_REG33 = 0x2E
AFTER_CUT_STATUS = (STATUS_IDLE & ~SCANFSH | FEEDFSH, STATUS_IDLE & ~SCANFSH)


def after_pass_problem(state: tuple, reg03: int, status: int) -> str | None:
    """Reason not to start a second scan, or None if the scanner is as a whole
    pass leaves it with the holder inside, or as a pass ended early leaves it
    (AFTER_CUT_REG33, AFTER_CUT_STATUS). `state` holds the values of
    AFTER_LOAD_REGS."""
    if reg03 != AFTER_PASS_REG03:
        return "reg 0x03 reads %02x, after a pass it is %02x" % (reg03, AFTER_PASS_REG03)
    if status != STATUS_IDLE | FEEDFSH and status not in AFTER_CUT_STATUS:
        return "reg 0x101 reads %02x, after a pass it is %02x" % (status, STATUS_IDLE | FEEDFSH)
    i = AFTER_LOAD_REGS.index(0x33)
    if state[i] == AFTER_CUT_REG33:
        state = (*state[:i], AFTER_PASS[i], *state[i + 1:])
    differ = differences(AFTER_LOAD_REGS, state, AFTER_PASS)
    return "the scanner is not as a pass leaves it: " + differ if differ else None


# State the vendor's cold start leaves with no holder in (`start` with the slot
# empty): (0x01, 0x02, 0x09, 0x31, 0x32), read on the scanner 2026-12-11 three
# times. No holder load has run: reg 0x02 holds the base table's 78, 0x31 and
# 0x32 read with the holder bits as an empty slot gives them (ff, 9b against
# f7, 9d) and 0x101 without the loader bit (d0, d4 with the lamp on).
NO_HOLDER_REGS = (0x01, 0x02, 0x09, 0x31, 0x32)
NO_HOLDER = (0x22, 0x78, 0x00, 0xFF, 0x9B)
# The load's last writes, sent first in place of the load: no motor in them.
LOAD_LIGHTS = ((0x36, 0xFC), (0x3A, 0x00), (0x36, 0xFC), (0x33, 0x0E))


def no_holder_problem(state: tuple, reg03: int, status: int) -> str | None:
    """Reason not to calibrate with the slot empty, or None if the scanner is
    as `start` leaves it with no holder. `state` holds the values of
    NO_HOLDER_REGS."""
    lamp = {0x00: 0, 0x30: LAMP}.get(reg03)
    if lamp is None:
        return "reg 0x03 reads %02x, after start it is 00 or 30" % reg03
    if status != (STATUS_IDLE & ~LOADER) | lamp:
        return "reg 0x101 reads %02x, after start with no holder it is %02x" % (status, (STATUS_IDLE & ~LOADER) | lamp)
    differ = differences(NO_HOLDER_REGS, state, NO_HOLDER)
    return "the scanner is not as start leaves it with no holder: " + differ if differ else None


def pixels(data: bytes) -> list[tuple[int, int, int]]:
    """Image bytes -> (red, green, blue) per pixel."""
    return list(struct.iter_unpack("<HHH", data))


class FrontEnd(Sequence):
    def __init__(self, io, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False, after_pass: bool = False,
                 sensor_speed: int = 2, channel_exposure=None):
        """`lamp_on`: the lamp was switched on with the holder load.
        `channel_exposure`: a trial, never sent by the vendor:
        per cent of exposure for red, green, blue. One more white line is
        read right after the vendor's, with TGMODE 1 and EXPR, EXPG, EXPB set
        (exposure_registers), the line period as it is; then both are put
        back and the calibration goes on as always. Run once (2026-12-07,
        with the registers in the wrong order of colours): the sensor has a
        shutter per colour. A channel comes out near 0.607 x per cent / 100
        of the vendor's white line. The result's "exposure_sections" has the
        level against that line in SECTIONS parts of the line,
        "exposure_ratio" the last of them.
        `sensor_speed`: 2 is the vendor's. 1 is a trial, never sent by the
        vendor (the calibration alone has run on the scanner, as has a pass over it, optiscan/plustek/sequences/widescan.py): the config's register set for sensor speed 1
        (session.SPEED1) in place of the one for speed 2, and the white line
        read with twice the pixels (62208 bytes). The short black scans keep
        their 512 pixels. Gain and offset codes are worked out as always.
        Motor power is off as in every calibration scan. For the calibration
        alone, not for a scan (scan.Scan does not take it).
        `after_pass`: the run starts from the state a whole pass leaves
        (after_pass_problem), not from the holder load. No recording of a 135 has
        a second scan; it has run on the scanner (the editor's passes one after the other): the transfers are those of a first
        scan, and reg 0x101 may read with the feed-finished bit set or clear
        wherever a first scan reads it clear, because it is not known which
        transfer clears it. The status trail of the run shows it. A 135i's recordings have it (the bit is clear from the
        front end's reset on), and it is sent what they show (session.later)."""
        super().__init__(io, sleep, clock)
        self.shape = session.shape(self.model)
        # A 135i is sent the vendor's calibration and nothing else: only that is in its owners' recordings.
        self.vendor_only = self.profile.vendor_only
        if self.vendor_only and (sensor_speed != 2 or channel_exposure):
            raise ValueError(f"the {self.model.name} is sent the vendor's calibration only")
        self.after_pass = after_pass
        if sensor_speed not in (1, 2):
            raise ValueError("sensor speed must be 1 or 2")
        self.sensor_speed = sensor_speed
        self.channel_exposure = channel_exposure and exposure_registers(channel_exposure)
        self.idle = STATUS_IDLE | (LAMP if lamp_on else 0)
        self.lit = STATUS_IDLE | LAMP
        self.reg02: int | None = None  # what this run last wrote to reg 0x02
        self.lines: dict[str, bytes] = {}
        self.line_gain = self.profile.line_gain  # white level the gain codes aim at
        self.fixed_gains = None    # a trial: gain codes used whatever the white line reads

    # transfers

    no_holder = False  # set by the caller: the slot is empty, no load has run
    # Set by the caller, a 135i only: a scan was made in this session, and the holder has been ejected and loaded again
    # since (load.Reload135i): the calibration of a later scan with the first one's register table (session.later). Reg
    # 0x101 has no "scan finished" bit there when that scan was stopped (c8).
    loaded_again = False

    def expect(self, reg: int, *known: int) -> int:
        if reg == REG_STATUS and self.after_pass:
            known += tuple(k | FEEDFSH for k in known)
        if reg == REG_STATUS and (self.after_pass or self.loaded_again):
            known += tuple(k & ~SCANFSH for k in known)  # after a pass ended early: a 135i's front-end reset sets the bit again, on a 135 it is not known what does
        if self.no_holder:
            # an empty slot: no loader bit in 0x101, holder bits of 0x31 (0x08)
            # and 0x32 (0x04, and 0x02 as start leaves it) read the other way
            if reg == REG_STATUS:
                known += tuple(k & ~LOADER for k in known)
            elif reg == 0x31:
                known += tuple(k | 0x08 for k in known)
            elif reg == 0x32:
                got = self.read(reg)
                if any(got & ~0x06 == k & ~0x06 for k in known):
                    return got
        return super().expect(reg, *known)

    def send(self, ops) -> None:
        for op in ops:
            if op.value == 0x83:
                for reg, value in zip(op.data[0::2], op.data[1::2]):
                    if reg == 0x02:
                        self.reg02 = value
            self.io.control_out(op.value, op.index, op.data)

    def text(self, *lines: str) -> None:
        self.send([session._w(line) for line in lines])

    def codes(self, first: int, values) -> None:
        self.send(session._afe(first, values))

    def start_scan(self, name: str, mode: int, motor_power: bool = False) -> float:
        """Write the scan mode to reg 0x01 and start. Without `motor_power` the
        start is refused unless this run wrote reg 0x02 = 00 last."""
        self.where = name
        if not motor_power and self.reg02 != 0x00:
            raise Aborted(f"{name}: reg 0x02 was not written as 00 (motor power off) by this run")
        self.io.control_out(0x83, 0, bytes([0x01, mode]), allow_scan_start=True)
        t0 = self.clock()
        self.io.control_out(START.value, START.index, START.data, allow_motor_start=True)
        return t0

    def wait_data(self, name: str, t0: float, least_words: int) -> None:
        while self.read(REG_STATUS) & BUFEMPTY:
            if self.clock() - t0 > DATA_READY_SECONDS:
                raise Aborted(f"{name}: no data after {DATA_READY_SECONDS:.0f} s")
        while self._valid_words() < least_words:
            if self.clock() - t0 > DATA_READY_SECONDS:
                raise Aborted(f"{name}: the buffer stays empty")

    def wait_scan_stop(self, name: str, limit: float = SCAN_STOP_SECONDS) -> None:
        t0 = self.clock()
        while self.read(0x100) & 0x03:
            if self.clock() - t0 > limit:
                raise Aborted(f"{name}: the scan does not stop (reg 0x100)")

    def settle(self, name: str) -> None:
        """After the scan bit is cleared: wait for the scan to stop, one more read and a pause. A 135i whose first
        read of reg 0x100 already shows it stopped gets neither (the owner's first recording of a scan, every
        shot of it; in the second every shot counts on for 25 ms and gets both, as the 135 does)."""
        if self.profile.stopped_at_once and not self.read(0x100) & 0x03:
            return
        self.wait_scan_stop(name)
        self.read(0x100)
        self.sleep(PAUSE_SETTLE)

    def scan_block(self, name: str, length: int, status_after: int, read_ms: int | None = None) -> bytes:
        """A scan with motor power off, read in one piece (the single lines and
        the dark lines). `read_ms`: time allowed for the data when the lines
        take longer than the vendor's."""
        t0 = self.start_scan(name, 0x03)
        try:
            self.wait_data(name, t0, 3)
            self.send(session._read(length)[:1])
            data = self.io.bulk_in(length) if read_ms is None else self.io.bulk_in(length, read_ms)
            reply = self.io.control_in(0x8E, 0x0018, 1)
            if reply != b"\x02":
                raise Aborted(f"{name}: the read answered {reply.hex()}")
        finally:
            self.text("001=02")
        self.settle(name)
        self.expect(REG_STATUS, status_after)
        return data

    def scan_line(self, name: str, length: int) -> list[tuple[int, int, int]]:
        """One single-line scan; returns its pixels."""
        data = self.scan_block(name, length, self.lit)
        self.lines[name] = data
        return pixels(data)

    def _valid_words(self) -> int:
        return int.from_bytes(bytes(self.read(reg) for reg in (0x102, 0x103, 0x104, 0x105)), "big")

    # the sequence

    def steps(self) -> dict:
        self._setup()
        result = self._front_end()
        self.where = "lamp off"
        self.text("003=20")
        return {**result, "lines": self.lines, "status": self.status}

    def _setup(self) -> None:
        if self.vendor_only and (self.after_pass or self.loaded_again):
            self.shape = session.later(self.shape, self.after_pass)
        if self.no_holder:
            self.where = "in place of the load"
            self.write(*LOAD_LIGHTS)
        before, pause, after = self.profile.setup_reads
        for _ in range(before):
            self.expect(REG_STATUS, self.idle)
        self.sleep(pause)
        for _ in range(after):
            self.expect(REG_STATUS, self.idle)
        self.buffer_state()
        self.where = "scan set-up"
        self.send(session._end_access(0x0D))
        self.expect(REG_STATUS, self.idle)
        self.text("003=30", "003=30")
        self.write((0x31, self.expect(0x31, *(unit_variants(0x31, REG31) if self.profile.pins_vary else (REG31,))) | 0x80))
        self.sleep(PAUSE_LAMP)
        self.send(session._end_access(self.shape.access))
        table, reg32 = self.shape.mode_table, int(self.shape.reg32[1][-2:], 16)
        if self.sensor_speed == 1:
            table, reg32 = session.swapped(table, session.SPEED1), reg32 & ~0x80
        self.text(*table)
        self.send(Write(*init.write_afe(addr, value)) for addr, value in self.shape.afe)
        self.expect(REG_STATUS, self.lit)
        self.write((0x32, self.expect(0x32, reg32) & ~0x02))
        self.sleep(PAUSE_SETTLE)
        for _ in range(3):
            self.expect(REG_STATUS, self.lit)

    first_shot = ("00d=05", "00d=05", "00d=07")  # optiscan/plustek/model135i/toggle.py has its own
    first_shot_pause = 0.011

    def _black_pair(self, name: str, first: bool) -> tuple[list[int], list[int]]:
        """Black level with all offsets at 0x80, then at 0xff."""
        short = session.CAL_PIXELS * 6
        self.codes(5, (afe.OFFSET_MIN_REF,) * 3)
        if first:  # the first scan after the register table
            self.sleep(self.first_shot_pause)
            self.text(*self.first_shot)
        else:
            self.text(*["00d=07"] * 3)
        low = afe.black_level(self.scan_line(f"{name}, offsets 0x80", short))
        self.codes(5, (afe.OFFSET_MAX_REF,) * 3)
        self.text(*["00d=07"] * 3)
        high = afe.black_level(self.scan_line(f"{name}, offsets 0xff", short))
        if any(hi <= lo for lo, hi in zip(low, high)):
            raise Aborted(f"{name}: black {low} at offset 0x80 and {high} at 0xff: the offset has no effect")
        return low, high

    def _front_end(self) -> dict:
        self.where = "front end"
        self.text(*self.shape.clock_block, *self.shape.cal_short)
        self.codes(2, (0, 0, 0))
        black_unit = self._black_pair("black at unit gain", first=True)
        pre_offsets, _ = afe.zero_offsets(*black_unit)
        self.codes(5, map(afe.offset_register, pre_offsets))
        self.expect(REG_STATUS, self.lit)
        self.expect(REG_STATUS, self.lit)

        line, length = self.shape.cal_line, self.shape.cal_line_pixels * 6
        if self.sensor_speed == 1:
            line, length = session.swapped(line, session.SPEED1_LINE), session.SPEED1_LINE_PIXELS * 6
        self.text(*self.shape.clock_block, *line)
        self.codes(2, (0, 0, 0))
        self.text("00d=07", "00d=07")
        white_line = self.scan_line("white line", length)
        white = afe.white_level(white_line)
        if min(white) < 0x1000:
            raise Aborted(f"white line: level {white}, too dark for an open lamp")
        trial = {}
        if self.channel_exposure:
            self.where = "white line, exposure per colour"
            self.text(*exposure_lines(self.channel_exposure))
            try:
                self.text("00d=07", "00d=07")
                shut_line = self.scan_line("white line, exposure per colour", length)
            finally:
                self.text(*EXPOSURE_OFF)
            trial = {
                "exposure_registers": self.channel_exposure, "white_exposure": afe.white_level(shut_line),
                "exposure_sections": (parts := section_ratios(shut_line, white_line)),
                "exposure_ratio": parts[-1],
            }
            self.where = "front end"
        gains = afe.gain_codes(white, self.line_gain) if self.fixed_gains is None else list(self.fixed_gains)
        self.codes(2, gains)

        self.text(session.CAL_SHORT_WINDOW)
        black_gain = self._black_pair("black at the new gain", first=False)
        offsets, dac_diff = afe.zero_offsets(*black_gain)
        self.codes(5, map(afe.offset_register, offsets))
        self.expect(REG_STATUS, self.lit)
        self.expect(REG_STATUS, self.lit)
        return {
            "black_unit": black_unit, "pre_offsets": pre_offsets, "white": white, "gains": gains,
            "black_gain": black_gain, "offsets": offsets, "dac_diff": dac_diff, **trial,
        }


def front_end(io, sleep=time.sleep, clock=time.monotonic, lamp_on: bool = False, after_pass: bool = False,
              sensor_speed: int = 2, channel_exposure=None) -> dict:
    return FrontEnd(io, sleep, clock, lamp_on, after_pass, sensor_speed, channel_exposure).run()
