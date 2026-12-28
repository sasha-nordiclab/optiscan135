"""Every transfer of a vendor scan session after the holder load, as functions of
the measured values.

Written from two USB traces of Plustek's application (captures/2026-12-06 and
2026-12-07): scan set-up, calibration, a 3600 dpi pass, return of the holder,
quit. The start and the holder load before them are optiscan/plustek/sequences/start.py and
optiscan/plustek/sequences/load.py. The two traces send the same transfers; they differ only in the
front-end codes and shading tables the driver computed from what it measured.
tests/driver/test_session.py rebuilds both traces from the start, the load and this
module, transfer for transfer.

The 135i is sent the same session with a handful of values of its own (`SHAPES`, `SHAPES_BY_DPI`, from its owners'
recordings of QuickScan Plus 2.8.8.1 and 2.8.8.2; tests/models/test_135i.py rebuilds their passes at 3600): every function
takes the model, and the 135's transfers are the default. A scan after the first of a session: `later`.

Nothing here talks to the scanner; optiscan/plustek/sequences/calibrate.py, scan.py and quit.py
send these transfers. The vendor's SPI flash requests (wValue 0x8b: an
identification read at start, a
counter write after each scan) and the three clear-halt requests on quit are
not reproduced.

A register line is one control transfer, written as in docs/protocol.md:
"001=22 004=42" is reg 0x01 = 0x22, reg 0x04 = 0x42.
"""

from __future__ import annotations

from typing import NamedTuple

from optiscan.plustek import models

from . import init, motor_tables, shading
from .sequence import START, Bulk, Write

LINE_PIXELS = 5184
LINE_BYTES = LINE_PIXELS * 6
SECONDS_PER_LINE = 0.0056  # one line of a pass at 3600 dpi and exposure 1 (a pass of eighth steps; the vendor line period)
SCAN_LINES = 36219          # one pass over the whole holder at 3600 dpi
READ_CHUNK = 16 * LINE_BYTES  # 497664 bytes per read request during the pass
CAL_PIXELS = 512            # width of the short front-end scans
SHADING_LINES = 128

PASS_INCHES = 10            # config AreaPage: 72000 units of 1/7200 inch
PASS_DPIS = (300, 600, 900, 1200, 1800, 3600, 7200)


def pass_lines(dpi: int = 3600) -> int:
    """Lines of a pass at `dpi` along the holder, as the vendor driver counts
    them for LINCNT (CScan::SetScanBuf): the area, the lines the three sensor
    rows lie apart plus one (config LineSpace = -24 at 7200 dpi, twice), and
    config DiscardLine = 54 thousandths of an inch."""
    if dpi not in PASS_DPIS:
        raise ValueError(f"dpi must be one of {PASS_DPIS}")
    return PASS_INCHES * dpi + 2 * 24 * dpi // 7200 + 1 + 54 * dpi // 1000


MOST_LINES = pass_lines(max(PASS_DPIS))  # the longest pass there is


DATA_ADDRESS = 0x10000000
TABLE_FAST = (0x1000C000, 0x10010000)
TABLE_SCAN = (0x10000000, 0x10004000, 0x10008000)


class BulkIn(NamedTuple):
    """Read this many bytes of image data from endpoint 0x81."""

    length: int


class Wait(NamedTuple):
    """Poll the status registers until this happens (see docs/protocol.md)."""

    what: str


class Calibration(NamedTuple):
    """What the driver works out during calibration. Front-end codes are the
    raw register values: gains 6 bit, offsets 9 bit with bit 8 = minus."""

    pre_offsets: tuple[int, int, int]    # after the first two short scans
    gains: tuple[int, int, int]          # after the full-line scan
    offsets: tuple[int, int, int]        # after the second two short scans
    dark_offsets: tuple[int, int, int]   # for the 128 dark lines
    white_offsets: tuple[int, int, int]  # for the 128 white lines and the pass
    dark_table: bytes                    # shading table, wire format, unity gain
    final_table: bytes                   # shading table, wire format


def _w(text: str) -> Write:
    pairs = [(int(r, 16), int(v, 16)) for r, v in (item.split("=") for item in text.split())]
    ext = {r & 0x100 for r, _ in pairs}
    assert len(ext) == 1 and len(pairs) <= init.BATCH_PAIRS, text
    return Write(0x83 | ext.pop(), 0, bytes(b for r, v in pairs for b in (r & 0xFF, v)))


def _afe(first: int, codes) -> list:
    return [Write(*init.write_afe(first + i, code)) for i, code in enumerate(codes)]


def _setup(address: int, length: int, out: bool) -> Write:
    return Write(0x82, 1 if out else 0, address.to_bytes(4, "little") + length.to_bytes(4, "little"))


def _table(address: int, table) -> list:
    data = motor_tables.pack(table)
    return [_setup(address, len(data), True), Bulk(data)]


def _read(length: int) -> list:
    return [_setup(DATA_ADDRESS, length, False), BulkIn(length)]


def _end_access(value: int) -> list:
    return [Write(0x8C, 0x10, bytes([value])), Write(0x8C, 0x13, bytes([value]))]


AFTER_MOVE = ("036=fc", "03a=00", "036=fc", "033=0e")

# Register table written when a scan is requested.
SCAN_MODE_TABLE = (
    "002=78 03d=00 03e=00 03f=01 07d=00 07e=36 07f=b0 01c=00 08a=00 08b=00 08c=00 08d=00 08e=00 08f=00 090=00 091=00 092=00 001=22 004=02 005=48 006=f8 007=00 008=00 009=00 00a=48 00b=4c 00c=00 00d=00 011=00 012=04 013=08 014=01",
    "015=80 016=23 017=0c 018=00 019=00 01a=00 01b=00 01d=00 01e=10 01f=00 020=19 021=00 022=05 023=00 024=0f 025=00 026=00 027=00 02b=20 02c=12 02d=c0 030=ee 032=9f 033=0e 034=80 035=fb 036=fc 037=21 038=60 039=02 03a=10 03b=ff",
    "03c=3f 04f=63 052=0f 053=02 054=05 055=08 056=0a 057=0d 05a=62 05b=22 05c=00 05e=1f 05f=07 060=00 061=00 063=20 067=7f 068=7f 069=01 070=00 071=01 072=01 073=02 074=00 075=00 076=00 077=00 078=00 079=00 07a=00 07b=00 07c=00",
    "080=00 081=22 082=00 083=01 084=18 085=00 086=00 087=00 093=00 094=00 095=00 09d=08 0a0=09 0a4=00 0a5=20 0a6=00 0a7=00 0a8=00 0a9=00 0aa=00 0ab=30 0b8=00 0b9=38 0ba=00 0bd=00 0be=00 0bf=00 003=30 031=80 088=00 089=05",
    "114=80 115=80",
)

# Config "Speed1" (SENSORSPEED 1) where it differs from "Speed2", which every
# mode of this model includes and SCAN_MODE_TABLE therefore holds. The vendor
# never sends it. docs/protocol.md, "Sensor settings the vendor does not use".
SPEED1 = {
    "018=00": "018=10",
    "032=9f": "032=1f",
    "052=0f 053=02 054=05 055=08 056=0a 057=0d": "052=0a 053=0d 054=0f 055=02 056=05 057=08",
    "05a=62 05b=22": "05a=2a 05b=6a",
    "070=00 071=01 072=01 073=02": "070=0a 071=0b 072=0b 073=0c",
}
# The whole line at sensor speed 1: twice the pixels (CScan::MaximizeGain:
# AreaPage 10368 x sensor dpi 7200 / (sensor speed x UnitDPI 7200) from pixel
# 35), MAXWD as CAsic::SetMAXWD gives it (pixels / 2 + 10871) and reg 0x2b for
# one line of 62208 bytes (CAsic::SetBUFSEL).
SPEED1_LINE_PIXELS = 2 * LINE_PIXELS
SPEED1_LINE = {
    "086=14 087=63": "086=28 087=a3",
    "029=34 02a=97 02b=04": "029=3e 02a=b7 02b=08",
}


def swapped(lines, swap: dict) -> tuple:
    """Register lines with every key of `swap` replaced once by its value."""
    left = dict(swap)
    out = []
    for line in lines:
        for old in list(left):
            if old in line:
                line = line.replace(old, left.pop(old))
        out.append(line)
    if left:
        raise RuntimeError("register lines have changed: " + ", ".join(left))
    return tuple(out)


# Registers 0xd0-0xf8, repeated before every scan-type start.
CLOCK_BLOCK = (
    "0d0=0a",
    "0d1=0a",
    "0d2=0a",
    "0e0=00 0e1=48",
    "0e2=0a 0e3=e5",
    "0e4=0a 0e5=e6",
    "0e6=15 0e7=83",
    "0e8=15 0e9=84",
    "0ea=20 0eb=21",
    "0ec=20 0ed=22",
    "0ee=2a 0ef=bf",
    "0f0=2a 0f1=c0",
    "0f2=35 0f3=5d",
    "0f4=35 0f5=5e",
    "0f6=3f 0f7=fb",
    "0f8=05",
)

# 512 pixels, one line: the offset scans.
CAL_SHORT = (
    "003=30 02c=04 02d=b0 080=00 081=23 082=00 083=00 084=23 085=00 086=02 087=23 004=42 001=02 005=40 002=00 0a2=00 0a3=00 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 01d=00 0a4=00 0a5=01 0ac=00 0ad=01 00d=04 025=00 026=00",
    "027=01 028=00 029=2b 02a=77 02b=01",
)
# 5184 pixels, one line: the gain scan.
CAL_LINE = (
    "001=02 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 02c=04 02d=b0 002=00 0a2=00 0a3=00 01d=00 0a4=00 0a5=01 0ac=00 0ad=01 080=00 081=23 082=00 083=00 084=23 085=00 086=14 087=63 025=00 026=00 027=01 028=00",
    "029=34 02a=97 02b=04",
)
CAL_SHORT_WINDOW = "082=00 083=00 084=23 085=00 086=02 087=23"
# 5184 pixels, 128 lines, lamp off.
CAL_DARK = (
    "001=02 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 002=00 080=00 081=23 082=00 083=00 084=23 085=00 086=14 087=63 02c=04 02d=b0 0a2=00 0a3=01 01d=00 0ac=00 0ad=01 00d=07 0a4=00 0a5=01 025=00 026=00 027=80",
    "028=00 029=34 02a=97 02b=04",
)
# 5184 pixels, 128 lines, shading on.
CAL_WHITE = (
    "001=22 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 080=00 081=23 082=00 083=00 084=23 085=00 086=14 087=63 02c=04 02d=b0 002=00 0a2=00 0a3=00 01d=00 0ac=00 0ad=01 00d=07 01c=00 0a4=00 0a5=05 0aa=00 0ab=05",
    "028=00 029=34 02a=97 02b=13 025=00 026=00 027=80",
)
# The pass: 5184 pixels, 36219 lines, motor on.
PASS = (
    "001=22 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=00 0a8=00 0a9=00 07d=00 07e=36 07f=b0 080=00 081=23 082=00 083=00 084=23 085=00 086=14 087=63 02c=04 02d=b0 01d=00 01c=00 0a4=00 0a5=03 0aa=00 0ab=03 002=30 08a=00 08b=00",
    "08c=00 08d=00 08e=00 08f=00 090=00 091=00 092=00 0ae=00 0af=ff 0ac=00 0ad=01 00d=07 028=00 029=34 02a=97 02b=10 025=00 026=8d 027=7b",
)
QUIT_MOVE = "002=18 0ae=00 0af=ff 03d=00 03e=0c 03f=12"


def buffer_layout(banks: int) -> tuple:
    """Regs 0xd0-0xf8 (CLOCK_BLOCK) for `banks` banks of 0x2000 bytes kept for the shading table, as the vendor's
    CScan::SDRAMPreSetting lays the chip's memory out: ten banks of motor tables, the shading table from bank 10,
    then six line buffers of equal length. 8 banks give the 135's block, 32 the 135i's."""
    first = 40 + 4 * banks
    seg = (16384 - first) // 6
    edges = [first + k * seg for k in range(6)]
    lines = ["0d0=0a", "0d1=0a", "0d2=0a"]
    for k, start in enumerate(edges):
        end = start + seg - 1
        lines.append(f"{0xE0 + 4 * k:03x}={start >> 8:02x} {0xE1 + 4 * k:03x}={start & 0xFF:02x}")
        lines.append(f"{0xE2 + 4 * k:03x}={end >> 8:02x} {0xE3 + 4 * k:03x}={end & 0xFF:02x}")
    return (*lines, "0f8=05")


class Shape(NamedTuple):
    """What a session sends differently to each model."""
    line_pixels: int      # a line of the shading scans and of the pass
    access: int           # the second end-of-access value of the scan set-up
    mode_table: tuple
    afe: tuple            # the front end when a scan is requested
    reg32: tuple          # reg 0x32 with the home sensor selected, and with the loader's
    clock_block: tuple
    cal_short: tuple
    cal_line: tuple
    cal_dark: tuple
    cal_white: tuple
    pass_: tuple
    fast_table: tuple     # step periods of the fast moves with the scan clock
    scan_table: tuple
    pass_end: tuple       # register lines after the last read, before the bulk reset (0x8d)
    return_end: tuple     # after the holder is back, before reg 0x02 = 30
    after_return: tuple   # after the registers that follow a move
    lines: int = SCAN_LINES  # of the pass
    read_lines: int = 16     # lines asked for in one read request of the pass
    cal_line_pixels: int = LINE_PIXELS  # a line of the gain shot
    # for the passes and moves that are not the vendor's (optiscan/plustek/sequences/scan.py, optiscan/plustek/sequences/framescan.py): its arithmetic
    tick_ns: int = 400       # the motor counter's tick in the scan table
    fast_tick_ns: int = 400  # and the one the vendor's driver reckons the fast table with
    curve: tuple = motor_tables.CURVE
    back_ratio: int | None = None  # per cent of the curve in fast moves; None: optiscan/plustek/chip/moves.py's (the 135)
    channel_ticks: int = 0   # regs 0x90-0x92 at the vendor's line period (0: the registers stay zero)
    line_periods: int = 1    # line periods a line of the pass lasts (2: a 135i at 7200, reg 0x1d = 01)

    @property
    def line_bytes(self) -> int:
        return self.line_pixels * 6


# The 135i (owner's recordings of 2026-12-17 and 2026-12-18): the clock of 60 MHz (reg 0x0b = 8c), reg 0x15 = 90
# with the shutter bit, `EXPB` 11000 in regs 0x90-0x92, 32 banks of shading, a line of 5256 pixels for the shading
# lines and the pass (the front-end shots keep 5184), front-end gain codes 1c and offsets 80 to begin with. MAXWD
# (regs 0x29-0x2a) is 10807 + pixels / 2 with these buffers; reg 0x2b is the vendor's SetBUFSEL.
_MODE_135I = (
    "01c=00 002=78 03d=00 03e=00 03f=01 07d=00 07e=36 07f=b0 08a=00 08b=00 08c=00 08d=00 08e=00 08f=00 090=00 091=2a 092=f8 001=22 004=02 005=48 006=f8 007=00 008=00 009=00 00a=48 00b=8c 00c=00 00d=00 011=00 012=04 013=08 014=01",
    *swapped(SCAN_MODE_TABLE[1:], {"015=80": "015=90", "03b=ff": "03b=00", "03c=3f": "03c=01"}),
)
_LINE_135I = {"086=14 087=63": "086=14 087=ab", "029=34 02a=97": "029=34 02a=7b"}

SHAPES = {
    models.OF135.product_id: Shape(
        LINE_PIXELS, 0x0C, SCAN_MODE_TABLE, init.AFE_REGS, ("032=9d", "032=9f"), CLOCK_BLOCK,
        CAL_SHORT, CAL_LINE, CAL_DARK, CAL_WHITE, PASS, motor_tables.FAST_AT_SCAN, motor_tables.SCAN, (), (), (),
    ),
    models.OF135I.product_id: Shape(
        5256, 0x0E, _MODE_135I,
        tuple((addr, models.OF135I_AFE.get(addr, value)) for addr, value in init.AFE_REGS),
        ("032=95", "032=97"), buffer_layout(32),
        swapped(CAL_SHORT, {"029=2b 02a=77": "029=2b 02a=37"}),
        swapped(CAL_LINE, {"029=34 02a=97": "029=34 02a=57"}),
        swapped(CAL_DARK, {**_LINE_135I, "01d=00": "01d=01"}),
        swapped(CAL_WHITE, {**_LINE_135I, "01d=00": "01d=01", "0a5=05": "0a5=04", "0ab=05": "0ab=04", "02b=13": "02b=1f"}),
        swapped(PASS, {**_LINE_135I, "0a5=03": "0a5=06", "0ab=03": "0ab=06", "091=00 092=00": "091=2a 092=f8", "02b=10": "02b=1f"}),
        motor_tables.curve_table(532, fast=True, curve=models.OF135I_CURVE, back_ratio=models.OF135I_BACK_RATIO),
        motor_tables.curve_table(266, fast=False, curve=models.OF135I_CURVE, slowest_period=motor_tables.SCAN_PERIOD),
        ("001=22",), ("03a=00", "015=80"), ("003=00",),
        tick_ns=266, fast_tick_ns=532, curve=models.OF135I_CURVE, back_ratio=models.OF135I_BACK_RATIO, channel_ticks=11000,
    ),
}


def _with(lines, values: dict) -> tuple:
    """Register lines with other values in the registers named, each in its place."""
    left, out = dict(values), []
    for line in lines:
        pairs = [pair.split("=") for pair in line.split()]
        out.append(" ".join(f"{reg}={left.pop(reg):02x}" if reg in left else f"{reg}={value}" for reg, value in pairs))
    if left:
        raise RuntimeError("registers not in these lines: " + ", ".join(left))
    return tuple(out)


def _two(high: str, low: str, value: int) -> dict:
    return {high: value >> 8, low: value & 0xFF}


class _Dpi(NamedTuple):
    """What the 135i's recordings have at one resolution, where it differs from the others."""
    across: int       # regs 0x2c-0x2d: pixels to the inch of the line, for a window of 5256 at 1200
    pixels: int
    lines: int
    period: int       # step period of the pass, in ticks of the scan table
    dark: int         # reg 0x2b of the dark lines, in a first scan
    white: tuple      # regs 0xa5 (and 0xab) and 0x2b of the white lines
    pass_: tuple      # and of the pass
    read_lines: int   # as many as fit 0x80000 bytes


# The 135i at every resolution of its vendor's program (three owners' recordings, 2026-12-17 to 2026-12-20; a first scan of
# a session at 600, 1200, 3600 and 7200, a later one at 1800 and 2400, the rest by the same arithmetic). `MAXWD` is
# 10807 + pixels / 4 in every shot below 2400 across (from there on: pixels / 2); regs 0xa5, 0xab and 0x2b are the
# vendor's arithmetic (scan.step_count, scan.buffer_select), but for the white lines, whose reg 0x2b holds at least 8
# lines. At 7200 both rows of the sensor are read (config "Speed1", as optiscan/plustek/sequences/widescan.py reads the 135's): twice the
# pixels, a line lasts two line periods (reg 0x1d = 01 more than at 3600), and the pass is 4 lines longer than
# pass_lines gives. One shading table serves both rows, sent to the same place as at 3600 (128144 bytes).
_DPIS_135I = {
    600: _Dpi(200, 876, 6037, 1166, 0x01, (0x0B, 0x07), (0x75, 0x10), 99),
    1200: _Dpi(400, 1752, 12073, 2333, 0x02, (0x0B, 0x0D), (0x23, 0x14), 49),
    1800: _Dpi(600, 2628, 18110, 3500, 0x02, (0x0B, 0x14), (0x12, 0x18), 33),
    2400: _Dpi(1200, 5256, 24146, 4666, 0x04, (0x04, 0x1F), (0x0B, 0x27), 16),
    3600: _Dpi(1200, 5256, 36219, 7000, 0x04, (0x04, 0x1F), (0x06, 0x1F), 16),
    7200: _Dpi(1200, 10512, 72441, 28000, 0x08, (0x03, 0x3E), (0x02, 0x2F), 8),
}
LINES_7200_135I = _DPIS_135I[7200].lines


def _shape_135i(dpi: int) -> Shape:
    m, d = SHAPES[models.OF135I.product_id], _DPIS_135I[dpi]
    both_rows, fine = dpi > 3600, dpi >= 2400
    line = SPEED1_LINE_PIXELS if both_rows else LINE_PIXELS

    def window(pixels: int) -> dict:  # 5256 of the sensor's pixels from the 35th on, whatever is made of them
        return _two("086", "087", 35 + pixels * (2 if both_rows else 1))

    def maxwd(pixels: int) -> dict:
        return _two("029", "02a", 10807 + pixels // (2 if fine else 4))

    lines = {**_two("02c", "02d", d.across), **window(m.line_pixels), **maxwd(d.pixels)}
    still = {**lines, "01d": 2 if both_rows else 1 if fine else 0}
    mode, reg32 = m.mode_table, m.reg32
    if dpi == 600:
        mode, reg32 = _with(mode, {"03b": 0x02, "03c": 0x00}), ("032=8d", "032=8f")
    if both_rows:
        mode, reg32 = swapped(mode, SPEED1), ("032=15", "032=17")
    return m._replace(
        line_pixels=d.pixels, cal_line_pixels=line, mode_table=mode, reg32=reg32,
        cal_short=_with(m.cal_short, maxwd(CAL_PIXELS)),
        cal_line=_with(m.cal_line, {**window(LINE_PIXELS), **maxwd(line), "02b": 0x08 if both_rows else 0x04}),
        cal_dark=_with(m.cal_dark, {**still, "02b": d.dark}),
        cal_white=_with(m.cal_white, {**still, "0a5": d.white[0], "0ab": d.white[0], "02b": d.white[1]}),
        pass_=_with(m.pass_, {**lines, "01d": 1 if both_rows else 0, "0a5": d.pass_[0], "0ab": d.pass_[0], "02b": d.pass_[1],
                              **dict(zip(("025", "026", "027"), d.lines.to_bytes(3, "big")))}),
        scan_table=motor_tables.curve_table(266, fast=False, curve=models.OF135I_CURVE, slowest_period=d.period),
        lines=d.lines, read_lines=d.read_lines, line_periods=2 if both_rows else 1,
    )


SHAPES_BY_DPI = {(models.OF135I.product_id, dpi): _shape_135i(dpi) for dpi in _DPIS_135I if dpi != 3600}


# The 135i's scan with infrared, "Toggle" (one recording of the vendor's Mac program, 2026-12-18; docs/protocol.md,
# "The 135i recordings worked through"): reg 0x0c = 01 and reg 0x19 bit 3 make the chip take an infrared line and
# a colour line in turn, each with a shading table of its own (64 banks; the second at bank 26, reg 0xd1 = 1a).
# Every shot is two lines, the dark and white lines 256, the pass 2 x 36219 - 40; `MAXWD` follows the buffers
# (4 x 2681 - 1 + pixels / 2); a pair of lines is one line of 3600 on the holder, so the step period is 14000.
_MAXWD_TOGGLE = {"029=34 02a=7b": "029=34 02a=27"}
TOGGLE_LINES = 2 * SCAN_LINES - 40


def _shape_135i_toggle() -> Shape:
    m = SHAPES[models.OF135I.product_id]
    return m._replace(
        mode_table=swapped(m.mode_table, {"00c=00": "00c=01", "019=00": "019=08", "032=9f": "032=bf"}),
        clock_block=("0d0=0a", "0d1=1a", *buffer_layout(64)[3:]),
        cal_short=(m.cal_short[0].replace(" 00d=04", "") + " 027=02", "028=00 029=2a 02a=e3 02b=01"),
        cal_line=swapped(m.cal_line, {"027=01": "027=02", "029=34 02a=57": "029=34 02a=03"}),
        cal_dark=swapped(m.cal_dark, {**_MAXWD_TOGGLE, "026=00 027=80": "026=01 027=00"}),
        cal_white=swapped(m.cal_white, {**_MAXWD_TOGGLE, "026=00 027=80": "026=01 027=00"}),
        pass_=swapped(m.pass_, {**_MAXWD_TOGGLE, "0a5=06": "0a5=03", "0ab=06": "0ab=03", "02b=1f": "02b=1b",
                                "025=00 026=8d 027=7b": "025=%02x 026=%02x 027=%02x" % tuple(TOGGLE_LINES.to_bytes(3, "big"))}),
        scan_table=motor_tables.curve_table(266, fast=False, curve=models.OF135I_CURVE, slowest_period=2 * motor_tables.SCAN_PERIOD),
        lines=TOGGLE_LINES,
    )


SHAPES_TOGGLE = {models.OF135I.product_id: _shape_135i_toggle()}


def shape(model=models.OF135, dpi: int = 3600, toggle: bool = False) -> Shape:
    """What `model` is sent in a scan at `dpi`, the first of its session (`later`). Other than 3600 only where a
    recording has it. `toggle`: the scan with infrared lines in turn (a 135i at 3600)."""
    if toggle:
        if dpi != 3600 or model.product_id not in SHAPES_TOGGLE:
            raise ValueError(f"no recording of an {model.name} has a scan with infrared at {dpi} dpi")
        return SHAPES_TOGGLE[model.product_id]
    if dpi == 3600:
        return SHAPES[model.product_id]
    try:
        return SHAPES_BY_DPI[model.product_id, dpi]
    except KeyError:
        raise ValueError(f"no recording of an {model.name} has a scan at {dpi} dpi") from None


STILL_LINES_LATER = 8
# The last registers of the table in a later scan, and the ones it leaves out (EXPR and EXPG, zero from the first on).
_LAST, _LEFT_OUT = ("090", "091", "092", "003", "031", "088", "089"), ("08a", "08b", "08c", "08d", "08e", "08f")


def _rising(table) -> tuple:
    """The register table as the vendor's program sends it when the last thing it wrote was a pass."""
    pairs = {pair[:3]: pair for line in table[:-1] for pair in line.split() if not pair.startswith(_LEFT_OUT)}
    order = [reg for reg in sorted(pairs) if reg not in _LAST] + list(_LAST)
    return (*(" ".join(pairs[reg] for reg in order[i:i + init.BATCH_PAIRS]) for i in range(0, len(order), init.BATCH_PAIRS)), table[-1])


def later(m: Shape, after_pass: bool = True) -> Shape:
    """What a 135i is sent in a scan that is not the first of its session, calibrated anew: the values of `m` but for
    reg 0x2b of the shots before the white lines, reckoned for 8 lines (1 in a first scan). So in every such scan
    on record: three units, both of the vendor's programs and VueScan, plain and with infrared, also where the
    holder went out and was loaded again in between (2026-12-19, "empty" and "cancel" of the second unit).
    `after_pass`: straight from the state a pass leaves, and then the register table comes in another order, whether
    the pass was whole (reg 0x101 = f8) or stopped (e8; the second unit, 2026-12-17, "plain" at 28.1 s). The order is
    the driver's list of registers to write and means nothing to the chip; it is kept so that nothing is sent that a
    recording does not have."""
    def lines_8(pixels: int) -> dict:
        return {"02b": (STILL_LINES_LATER * pixels * 6 + 0x1FFF) // 0x2000}

    return m._replace(
        mode_table=_rising(m.mode_table) if after_pass else m.mode_table,
        cal_short=_with(m.cal_short, lines_8(CAL_PIXELS)),
        cal_line=_with(m.cal_line, lines_8(m.cal_line_pixels)),
        cal_dark=_with(m.cal_dark, lines_8(m.line_pixels)),
    )


def scan_setup(model=models.OF135, dpi: int = 3600) -> list:
    """Scan requested: lamp on, scan-mode registers, front end reset."""
    m = shape(model, dpi)
    ops: list = _end_access(0x0D) + [_w("003=30"), _w("003=30"), _w("031=f7")] + _end_access(m.access)
    ops += [_w(t) for t in m.mode_table]
    ops += [Write(*init.write_afe(addr, value)) for addr, value in m.afe]
    ops += [_w(m.reg32[0])]
    return ops


def _clock(model=models.OF135) -> list:
    return [_w(t) for t in shape(model).clock_block]


def _shot(length: int, mode: str = "001=03", after: str = "001=02") -> list:
    return [_w(mode), START] + _read(length) + [_w(after)]


def calibrate_front_end(cal: Calibration, model=models.OF135, dpi: int = 3600) -> list:
    """Five single-line scans: offsets, gains, offsets again."""
    m, short = shape(model, dpi), CAL_PIXELS * 6
    ops: list = _clock(model) + [_w(t) for t in m.cal_short] + _afe(2, (0, 0, 0)) + _afe(5, (0x80,) * 3)
    ops += [_w("00d=05"), _w("00d=05"), _w("00d=07")] + _shot(short)
    ops += _afe(5, (0xFF,) * 3) + [_w("00d=07")] * 3 + _shot(short)
    ops += _afe(5, cal.pre_offsets)
    ops += _clock(model) + [_w(t) for t in m.cal_line] + _afe(2, (0, 0, 0)) + [_w("00d=07")] * 2 + _shot(m.cal_line_pixels * 6)
    ops += _afe(2, cal.gains) + [_w(CAL_SHORT_WINDOW)] + _afe(5, (0x80,) * 3) + [_w("00d=07")] * 3 + _shot(short)
    ops += _afe(5, (0xFF,) * 3) + [_w("00d=07")] * 3 + _shot(short)
    ops += _afe(5, cal.offsets)
    return ops


def _upload_shading(wire: bytes) -> list:
    announced = shading.pack(shading.unpack(wire))[1]
    split = len(wire) - 512  # the driver sends the last block on its own
    return [_setup(shading.ADDRESS, announced, True), Bulk(wire[:split]), Bulk(wire[split:])]


def calibrate_shading(cal: Calibration, model=models.OF135, dpi: int = 3600) -> list:
    """128 dark lines, dark table up, 128 white lines, final table up."""
    m = shape(model, dpi)
    block = SHADING_LINES * m.line_bytes
    ops: list = [_w("003=20"), Wait("0.3 s for the lamp to go dark")]
    ops += _clock(model) + [_w(t) for t in m.cal_dark] + _afe(5, cal.dark_offsets) + _shot(block)
    ops += _upload_shading(cal.dark_table)
    ops += [_w("003=30")] + _afe(5, cal.white_offsets)
    ops += _clock(model) + [_w(t) for t in m.cal_white] + _shot(block, mode="001=23", after="001=22")
    ops += _upload_shading(cal.final_table)
    return ops


def scan_pass(model=models.OF135, dpi: int = 3600) -> list:
    """Motor tables, start, read 36219 lines, lamp off, holder back home."""
    m = shape(model, dpi)
    ops: list = [_w("00a=48")] + _clock(model)
    for address in TABLE_FAST:
        ops += _table(address, m.fast_table)
    for address in TABLE_SCAN:
        ops += _table(address, m.scan_table)
    ops += [_w("003=30")] + [_w(t) for t in m.pass_] + [_w("001=23"), START]
    left = m.lines * m.line_bytes
    while left:
        n = min(left, m.read_lines * m.line_bytes)
        ops += _read(n)
        left -= n
    ops += [_w(t) for t in m.pass_end]
    ops += [Write(0x8D, 0, b"\x00"), _w("003=20"), _w("001=22")]
    ops += [Wait("holder back at the loader sensor, motor stopped (about 12 s)")]
    ops += [_w(t) for t in m.return_end]
    ops += [_w("002=30")] + [_w(t) for t in AFTER_MOVE] + [_w(t) for t in m.after_return]
    return ops


def quit_move(model=models.OF135, dpi: int = 3600) -> list:
    """What the driver does when the application quits: 3090 steps."""
    m = shape(model, dpi)
    ops: list = [_w("003=00"), _w("003=00"), _w("031=77")]
    ops += [_w(m.reg32[0]), _w("036=fc"), _w("033=8e"), _w(m.reg32[1]), _w("009=08"), _w(QUIT_MOVE)]
    for address in TABLE_FAST:
        ops += _table(address, m.fast_table)
    ops += [START, Wait("motor stopped, feed finished"), _w("009=00"), _w("031=77")]
    return ops


def after_load(cal: Calibration, model=models.OF135, dpi: int = 3600) -> list:
    """From the end of the holder load (optiscan/plustek/sequences/load.py) to quit, as in the
    traces (the SPI requests left out)."""
    ops: list = scan_setup(model, dpi) + calibrate_front_end(cal, model, dpi) + calibrate_shading(cal, model, dpi) + scan_pass(model, dpi)
    ops += quit_move(model, dpi)
    return ops
