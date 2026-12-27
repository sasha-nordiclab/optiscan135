"""The OpticFilm 8200i Ai (07b3:1825) and its sister the 8300i (07b3:181f): what a scan of them sends, as functions of
the measured values. The values below are the 8200i's; what the 8300i has of its own is in its `Profile`.

Nothing here talks to a scanner: optiscan/plustek/model8200i/driver8200i.py sends these lists, with its limits and stops. It is the same chip family as the 135 (the same registers, buffers, front end, shading table and
motor tables) in another machine: the holder is pushed by hand and a carriage moves inside, so the 135's moves
(start, load, quit, eject) must never be sent to it.

Written from one owner's recordings of VueScan 9.8.60 on Windows (GitHub issue 15, 2026-12-20; the logs in
recordings/). tests/models/test_of8200i.py rebuilds every whole scan of them from this module, transfer for transfer, and
works the codes and tables out of the recorded image data. docs/protocol.md, "The OpticFilm 8200i Ai", says what is
known, what the Mac program does otherwise, and what is missing for a driver.

A scan: the set-up table; a move of one step; five lines for offsets and gains and 128 dark lines with the motor still;
128 white lines while the carriage sets off from home (reg 0x101 bit 3 goes out); the carriage to its reference, where the interrupt endpoint gives 04 (REFERENCE_SIGNAL) and the
program stops the motor; the carriage to the top of the window; the pass; the chip brings the carriage back and 04
comes again. Infrared is a second scan of the same window with the lamp off and reg 0x37 bit 2 set.

The 8300i takes the same scan on another clock (0x8c = 0e, 0d; a tick of 250 ns), with a sensor timing and motor curves
of its own. Its values are read from one owner's logs of pyopticfilm (issue 2, 2026-12-20; attached there, the numbers in
tests/models/of8300i.json); that is no recording of a vendor's program, so where the two orders differ the 8300i gets the one
its logs show: the start-up block whole before every scan, no motor before the white lines, the carriage home after
them, the pass read in short requests. tests/models/test_of8300i.py compares every motor start with the logs.
docs/protocol.md, "The OpticFilm 8300i".
"""

from __future__ import annotations

from typing import NamedTuple

from optiscan.plustek.chip import afe, motor_tables, shading
from optiscan.plustek.chip.init import write_afe
from optiscan.plustek.chip.sequence import START, Bulk, Write
from optiscan.plustek.chip.session import BulkIn, Wait, _afe, _end_access, _read, _setup, _table, _upload_shading, _w, buffer_layout

NAME, PRODUCT_ID = "OpticFilm 8200i Ai", 0x1825
DPIS = (600, 1200, 1800, 2400, 3600, 7200)  # recorded passes
SENSOR_DPI = 7200
STEPS_PER_INCH = 14400                # of the carriage, in reg 0x3d-0x3f
LINE_PERIOD = 14000                   # regs 0x7d-0x7f; a longer exposure is a multiple
LONGEST = 8                           # the longest a pass is asked for; besides the recorded ones 1.7, 3.7 and 6.8 ran (an Ai, 2026-12-22)
PERIOD_STEP = 16                      # ticks a line period is a multiple of, so that a line stays a whole number of step periods
TICK_NS = 400

REFERENCE_SIGNAL = 0x04               # interrupt endpoint 0x83: the carriage at its reference, or back there
BUTTONS = {0x40: "IntelliScan", 0x08: "QuickScan"}  # the same endpoint, one byte a press (the owner's order of pressing)
REFERENCE_FEED = 28292                # asked for, not reached: the signal ends it
LAST_STEP = 28292                     # no window may go past it
FIRST_PIXEL, LAST_PIXEL = 242, 10610  # the widest window recorded, in sensor pixels

# Calibration, worked out of the recorded lines: the rules of the 135's driver (optiscan/plustek/chip/afe.py, shading.py) with
# these values. Codes and the gains of the table come out as recorded. VueScan smooths the dark levels along the line
# before it writes them; dark_entries does not.
BLACK_PIXELS = slice(19, 51)          # covered pixels of a short line
LINE_GAIN = (0xE000,) * 3             # level the gain codes aim the white line at, colour and infrared
DARK_LEVEL, WHITE_LEVEL = 0x500, 0x100  # black level asked for the dark lines, and added for the white ones and the pass
INFRARED_LEVEL = 0x800                # black level of an infrared scan, for the white lines and the pass
UNITY_GAIN = 0x2000                   # of the shading table (the 135: 0x4000)
PIXEL_GAIN = (66846, 66191, 66846)    # level the shading table aims white at: 1.02, 1.01, 1.02 of full scale
PIXEL_GAIN_INFRARED = (0x13000,) * 3
# After the white lines the colour gains are raised by a fixed factor. The recordings only bound it: red 1.064-1.084,
# green 1.089-1.107, blue 1.101-1.120; infrared keeps its gains.
FILM_GAIN = (1.07, 1.10, 1.12)

# step periods in ticks; the curves are the vendor's formula
FAST_TABLE = motor_tables.curve_table(TICK_NS, False, (30, 12000, 260), step_select=0)
REFERENCE_TABLE = motor_tables.curve_table(TICK_NS, False, (60, 2400, 360), step_select=0)
SCAN_CURVE = (30, 20000, 260)
FINE_STEPS = "0a0=13"                 # eighth steps in the pass, 12 as recorded: quarter ones, of both kinds of move
FINE_FROM = 2                         # the shortest exposure they are asked for at: the steps of a slow pass are what is heard

SCAN_TABLE = (
    "001=22 002=78 004=02 005=48 006=f0 007=00 008=00 009=00 00a=40 00b=4c 00c=00 00d=00 011=00 012=04 013=08 014=01 015=80 016=27 017=0c 018=10 019=02 01a=00 01b=00 01c=20 01d=80 01e=20 01f=00 020=0c 021=00 022=1a 023=00 024=1a",
    "025=00 026=00 027=00 02b=20 02c=12 02d=c0 030=6f 031=00 032=22 034=80 035=2f 036=1c 037=c0 038=44 039=00 03a=00 03b=01 03c=ff 03d=00 03e=00 03f=01 04f=03 052=0b 053=0d 054=0f 055=01 056=05 057=07 05a=31 05b=79 05c=40 05e=1f",
    "05f=05 060=00 061=00 063=20 067=7f 068=7f 069=01 070=0a 071=0b 072=0c 073=0d 074=00 075=00 076=00 077=00 078=00 079=0f 07a=ff 07b=ff 07c=ff 07d=00 07e=36 07f=b0 080=00 081=22 082=00 083=01 084=18 085=00 086=00 087=00 093=00",
    "094=00 095=00 09d=08 0a0=12 0a4=00 0a5=20 0a6=00 0a7=00 0a8=00 0a9=00 0aa=00 0ab=30 0b8=00 0b9=38 0ba=00 0bd=00 0be=00 0bf=00 003=20 033=04",
)
AFE_REGS = ((0, 0xF8), (1, 0x80), (2, 0), (3, 0), (4, 0), (5, 0), (6, 0), (7, 0))
LAMP_LINES = ("003=00", "003=20", "003=20", "003=30", "003=20", "003=30")
CLOCK_BLOCK = buffer_layout(16)
NO_CHANNEL_PERIODS = "08a=00 08b=00 08c=00 08d=00 08e=00 08f=00 090=00 091=00 092=00"
SHORT_WINDOW = "082=00 083=00 084=40 085=00 086=02 087=40"
SHORT_PIXELS, LINE_PIXELS = 512, 10378
SHADING_LINES = 128


# What the sender waits for (session.Wait), and what the recordings show of it
DATA = "data in the buffer"
LINES_END = "the lines to end"                # regs 0x100 and 0x101, bit 0 out
AFTER_WHITE = "0.1 s after the white lines"
LAMP_DARK = "0.3 s for the light to go out"
LAMP_SETTLES = "0.5 s for the light to settle"  # the 8300i, on and off: 0.53 and 0.54 s in 04-1200.log at 1.918 and 0.688 s
STOPPED = "the one step to end"
AT_REFERENCE = "04, the carriage at its reference"  # 0.93-1.00 s after the start
REFERENCE_STOP = "the motor to stop at the reference"
FED = "the feed to end"                       # 1.17 s for 13124 steps, 1.70 s for 19512
HOME = "the carriage to come home"            # about 2 s; 1.3 s after the cancelled pass
COMES_HOME = "the carriage to come home from the start-up block"  # 6.0 s from near the far end (way_home)
BEFORE_FRONT_END, BEFORE_SECOND = "0.1 s before the front end", "0.05 s before the block again"  # in way_home
PAUSES = {AFTER_WHITE: 0.1, LAMP_DARK: 0.3, LAMP_SETTLES: 0.5, BEFORE_FRONT_END: 0.1, BEFORE_SECOND: 0.05}

# The first thing sent after the scanner is switched on and each time the program opens it; nothing moves. The program
# also keeps 34 bytes of its own in the scanner's memory (0x000fff00), which are not sent here.
POWER_ON = (
    "001=22 002=78 003=20 004=02 005=48 006=18 007=00 008=00 009=00 00a=40 00b=6c 00c=00 00d=00 011=00 012=04 013=08 014=01 015=80 016=27 017=0c 018=10 019=02 01a=00 01b=00 01c=00 01d=00 01e=10 01f=00 020=0c 021=00 022=1a 023=00",
    "024=1a 025=00 026=00 027=00 02b=20 02c=12 02d=c0 030=6f 031=00 032=22 033=04 034=80 035=2f 036=1c 037=c0 038=44 039=00 03a=00 03b=ff 03c=ff 03d=00 03e=00 03f=01 04f=03 052=07 053=09 054=0b 055=01 056=03 057=05 05a=12 05b=00",
    "05c=40 05e=1f 05f=05 060=00 061=00 063=20 067=7f 068=7f 069=01 070=01 071=02 072=03 073=04 074=00 075=00 076=00 077=00 078=00 079=0f 07a=ff 07b=ff 07c=ff 07d=00 07e=2a 07f=f8 080=00 081=22 082=00 083=01 084=18 085=00 086=00",
    "087=00 093=00 094=00 095=00 09d=08 0a0=12 0a4=00 0a5=20 0a6=00 0a7=00 0a8=00 0a9=00 0aa=00 0ab=30 0b8=00 0b9=38 0ba=00 0bd=00 0be=00 0bf=00",
)
LAMP_ON = ("003=20", "003=30", "003=20", "003=30")


class Window(NamedTuple):
    """The part of the film a scan takes: sensor pixels across, carriage steps from the reference along."""
    dpi: int
    first: int      # sensor pixels (7200 per inch)
    last: int
    feed: int       # steps from the reference to the first line
    lines: int

    @property
    def pixels(self) -> int:
        return (self.last - self.first) * self.dpi // SENSOR_DPI

    @property
    def line_bytes(self) -> int:
        return self.pixels * 6


# VueScan's windows: the preview, and the scans of the owner's frame
PREVIEW = Window(600, 242, 10610, 13124, 605)
FRAME_3600 = Window(3600, 410, 10370, 13524, 3439)
FRAME_7200 = Window(7200, 410, 10370, 13524, 6881)   # the owner's frame at 7200, as VueScan scanned it


class Profile(NamedTuple):
    """What each of the two models has of its own in this scan."""
    name: str
    product_id: int
    windows: dict                    # dpi: the Window scanned
    recorded: frozenset              # (dpi, infrared, exposure) of the passes on record
    line_period: int
    period_step: int
    clock: int                       # request 0x8c through a scan
    tick_ns: int
    scan_curve: tuple
    fast_table: tuple
    reference_table: tuple
    most_bytes: int                  # of a line that a pass sends in one line period
    started: tuple                   # reg 0x0b once the scanner was started, and after a scan
    first_feed: int                  # no window may lie before it
    last_step: int                   # nor go past it
    pixel_gain: tuple                # levels the shading table aims white at
    pixel_gain_infrared: tuple
    film_gain: tuple | None          # None: the pass keeps the gains of the white lines
    requests: tuple = (0xA0, 0xA0)   # bRequest of the register transfers, and of the one-byte ones (0x8c, the interrupt's byte)
    # the order of the 8300i's logs instead of VueScan's
    anew: bool = False               # a scan begins with the whole start-up block; nothing moves before its white lines
    request: int = 0                 # bytes the pass is read by, whole lines; 0: all of it in one request
    judged: bool = True              # what index 18 and reg 0x100 answer is known
    place: int = 0                   # carriage steps to the first line, whatever the ramp before it (`placed`)
    white_blocks: dict = {}          # dpi: reg 0x2b of the white lines, where the rule does not give it
    # what the editor makes of the frames (optiscan/plustek/model8200i/editor8200i.py)
    preview_dpi: int = 600           # the pass its Preview is made of
    black: int = 400                 # the level of a sample that does not grow with the exposure


OF8200I = Profile(
    NAME, PRODUCT_ID,
    windows={
        600: PREVIEW,
        1200: Window(1200, 410, 10370, 13524, 1147),
        1800: Window(1800, 410, 10370, 13528, 1720),  # with 2400 in usb-20261220-171525-ladder.log; the editor offers 1800 and cannot keep 2400
        2400: Window(2400, 410, 10370, 13524, 2293),
        3600: FRAME_3600,
        7200: FRAME_7200,
    },
    # exposure 2: the second pass of VueScan's multi-exposure on Windows
    recorded=frozenset({(dpi, False, 1) for dpi in DPIS} | {(600, True, 1), (3600, True, 1), (1200, False, 2), (3600, False, 2)}),
    line_period=LINE_PERIOD, period_step=PERIOD_STEP, clock=0x0C, tick_ns=TICK_NS,
    scan_curve=SCAN_CURVE, fast_table=FAST_TABLE, reference_table=REFERENCE_TABLE,
    most_bytes=29880, started=(0x4C,), first_feed=PREVIEW.feed, last_step=LAST_STEP,
    pixel_gain=PIXEL_GAIN, pixel_gain_infrared=PIXEL_GAIN_INFRARED, film_gain=FILM_GAIN,
)
# The logs named here are the owner's of 2026-12-20. The windows are the sensor's whole width: at 1200 and 3600 from
# 04-1200.log (4.458 s) and 09-3600.log (5.80 s); 600 and 7200 ran in none of them. Theirs are worked out by the same
# rules, which give what pyopticfilm's notes list for SilverFast at 600 to 7200, reg 0x2b of the white lines at 7200
# aside: that one is the notes' (the rule gives 1f). At 600 one line is left out of their 605, so that a long exposure,
# which sets off later, ends inside the travel the logs have.
OF8300I = Profile(
    "OpticFilm 8300i", 0x181F,
    windows={
        600: Window(600, FIRST_PIXEL, LAST_PIXEL, 13040, 604),
        1200: Window(1200, FIRST_PIXEL, LAST_PIXEL, 13112, 1209),
        3600: Window(3600, FIRST_PIXEL, LAST_PIXEL, 13126, 3625),
        7200: Window(7200, FIRST_PIXEL, LAST_PIXEL, 13128, 7253),
    },
    # exposure 2 at 1200: a pass of our own driver on an owner's scanner (2026-12-26)
    recorded=frozenset({(dpi, *kind) for dpi in (1200, 3600) for kind in ((False, 1), (False, 4), (True, 1))} | {(1200, False, 2)}),
    line_period=15000, period_step=8, clock=0x0D, tick_ns=250,   # 3625 lines in 13.6 s (09-3600.log)
    scan_curve=(10, 10000, 240),
    fast_table=motor_tables.curve_table(500, False, (10, 6000, 240), step_select=0),
    reference_table=motor_tables.curve_table(250, False, (60, 2400, 360), step_select=0),
    most_bytes=31104, started=(0x8C, 0x6C), first_feed=13040, last_step=27636,  # the last line of 08-1200-long.log
    # white at full scale and the gains left alone, as in the logs. Infrared aims at 1.02: through this film it passes
    # 0.81 of open light, and at VueScan's 1.19 some 2 % of the samples would be full
    pixel_gain=(0xFFFF,) * 3, pixel_gain_infrared=(66846,) * 3, film_gain=None,
    requests=(0x04, 0x0C), anew=True, request=61440, judged=False, place=13128, white_blocks={7200: 0x26},
    preview_dpi=1200, black=250,   # 1200 has run on one and 600 has not, for 2 s more a frame; the level: editor8200i, "the exposure"
)
PROFILES = {of.product_id: of for of in (OF8200I, OF8300I)}

# The 8300i's own registers. The sensor timing before every still line (04-1200.log 0.325 s):
TIMING_8300I = ("004=42 005=40 006=10 00b=6c 01c=20 01d=80 01e=20 03b=01 052=08 053=0a 054=00 055=02 056=04 057=06 05a=22 05b=4a 070=06 071=07 072=07 073=08 081=40 "
                + NO_CHANNEL_PERIODS)
START_REST_8300I = "0a2=00 0a3=00 0a4=00 0a6=00 0a7=00 0a8=00 0a9=00 0aa=00 0ac=00 0ad=01 0ae=00"
# 34 bytes at two places of the scanner's memory; VueScan writes the same to an 8200i, which runs without them
MEMORY_8300I = ((0x000FFF00, bytes(34)), (0x000FFF01, bytes(32) + b"\x33\x00"))


class Change(NamedTuple):
    """A register written back as it reads, the bits `on` set and the bits `off` cleared."""
    reg: int
    on: int = 0
    off: int = 0


class Calibration(NamedTuple):
    """What is worked out while calibrating; front-end codes as raw register values."""
    pre_offsets: tuple
    gains: tuple          # for the dark and white lines
    offsets: tuple        # black at zero
    dark_offsets: tuple | None   # for the dark lines; None (infrared): they keep `offsets`
    white_offsets: tuple
    pass_gains: tuple | None     # None (infrared): the pass keeps `gains`
    dark_table: bytes
    final_table: bytes


def line_period(exposure, of: Profile = OF8200I) -> int:
    """Ticks of a line of a pass at `exposure`."""
    return round(of.line_period * exposure / of.period_step) * of.period_step


def longest_exposure(dpi: int, of: Profile = OF8200I) -> float:
    """LONGEST, or less where a step of the carriage would take more ticks than a motor table holds (16 bits): 4.6 at
    7200 dpi (an 8300i: 4.3), where a line is two steps and two line periods long."""
    turns = 2 if dpi > 3600 else 1
    return min(LONGEST, 10 * 0xFFFF * STEPS_PER_INCH // (of.line_period * dpi * turns) / 10)


def exposure_allowed(exposure, dpi: int, of: Profile = OF8200I) -> bool:
    return isinstance(exposure, (int, float)) and not isinstance(exposure, bool) and 1 <= exposure <= longest_exposure(dpi, of)


def not_recorded(dpi: int, exposure: float = 1, infrared: bool = False, of: Profile = OF8200I) -> str:
    """What of such a scan is on no recording of the model, in words for the person; "" when all of it is."""
    out, known = [], (dpi, infrared, 1) in of.recorded
    if not known:
        out.append(f"infrared at {dpi} dpi" if infrared and (dpi, False, 1) in of.recorded else f"{dpi} dpi")
    if exposure != 1 and (dpi, infrared, exposure) not in of.recorded:
        elsewhere = known and any(exposure == e for _, _, e in of.recorded)  # an exposure on record, at another resolution
        out.append(f"exposure {exposure:g}" + (f" at {dpi} dpi" if elsewhere else ""))
    return " and ".join(out)


def check(window: Window, exposure: float = 1, of: Profile = OF8200I) -> None:
    """Raise unless the window lies where the recordings have been."""
    if window.dpi not in (DPIS if of is OF8200I else of.windows):
        raise ValueError(f"no recording has a pass at {window.dpi} dpi")
    if not exposure_allowed(exposure, window.dpi, of):
        raise ValueError(f"exposure must be a number from 1 to {longest_exposure(window.dpi, of)} at {window.dpi} dpi")
    if not FIRST_PIXEL <= window.first < window.last <= LAST_PIXEL or window.lines < 1:
        raise ValueError("the window lies outside the sensor pixels of the recordings")
    if (window.last - window.first) * window.dpi % SENSOR_DPI:
        raise ValueError("the window is not a whole number of pixels")
    travel = -(-window.lines * STEPS_PER_INCH // window.dpi)
    if window.feed < of.first_feed or window.feed + travel > of.last_step:
        raise ValueError("the window lies outside the carriage's travel of the recordings")


def _hex(first: int, value: int, size: int) -> str:
    return " ".join("%03x=%02x" % (first + i, b) for i, b in enumerate(value.to_bytes(size, "big")))


def max_width(pixels: int, dpi: int) -> int:
    """MAXWD, regs 0x28-0x2a."""
    return 10851 + pixels // (2 if dpi >= 3600 else 4)


def _blocks(size: int) -> int:
    return max(1, -(-size // 0x2000))


def line_turns(window: Window, white: bool, of: Profile = OF8200I) -> int:
    """Line periods one line takes, less one (low bits of reg 0x1d): more when a line is too long to be sent in one.
    The recordings bound the limits: still lines fit up to 19920 bytes and not at 29880, a pass up to 29880 (an 8300i:
    up to 31104, its whole width at 3600 dpi)."""
    if white:
        return max(0, -(-window.line_bytes // 19920) - 1)
    return 1 if window.line_bytes > of.most_bytes else 0


def _curve(of: Profile, slowest: int) -> tuple:
    return motor_tables.curve_table(of.tick_ns, False, of.scan_curve, step_select=0, slowest_period=slowest)


def scan_table(window: Window, exposure: float = 1, of: Profile = OF8200I, fine: bool = False) -> tuple:
    """Step periods of the pass: up to the period at which the carriage goes one line in one line time. `fine`: steps of
    half the size, twice as many a second, on the same curve of speed."""
    period = line_period(exposure, of) * window.dpi * (line_turns(window, False, of) + 1) // (STEPS_PER_INCH << fine)
    return motor_tables.curve_table(of.tick_ns, False, of.scan_curve, step_select=int(fine), slowest_period=period)


def still_table(window: Window, of: Profile = OF8200I) -> tuple:
    """Step periods for the white lines."""
    return _curve(of, of.line_period // 4 * (line_turns(window, True, of) + 1))


def _steps(table) -> int:
    return table.index(table[-1]) + 1


def placed(window: Window, exposure: float = 1, of: Profile = OF8200I) -> Window:
    """`window` as a pass at `exposure` is fed to it. The 8300i's logs let the pass set off earlier by the length of its
    ramp, so that its first line lies at the same place: 13112 steps at 1200 dpi, 13126 at 3600, 13128 at exposure 4 at
    both (08-1200-long.log 13.47 s, 10-3600-infrared-long.log 48.19 s)."""
    if not of.place:
        return window
    return window._replace(feed=of.place - 2 * ((_steps(scan_table(window, exposure, of)) - 1) // 2))


def _ramp_blocks(window: Window, table, exposure: float, of: Profile) -> int:
    """Reg 0x2b where the carriage gets up to speed: the buffer holds the lines of the ramp and one more."""
    period = line_period(exposure, of)
    return _blocks((sum(table[: _steps(table)]) + period) // period * window.line_bytes)


def _across(window: Window) -> str:
    return "080=00 081=40 082=00 %s 085=00 %s" % (_hex(0x83, window.first, 2), _hex(0x86, window.last, 2))


def _dpiset(window: Window) -> str:
    return _hex(0x2C, window.dpi // 6, 2)


def _width(window: Window) -> str:
    return _hex(0x28, max_width(window.pixels, window.dpi), 3)


def _clock() -> list:
    return [_w(t) for t in CLOCK_BLOCK]


def _shot(length: int, mode: str = "001=03", after: str = "001=02", pause: str | None = None) -> list:
    return [_w(mode), START, Wait(DATA)] + _read(length) + ([Wait(pause)] if pause else []) + [_w(after), Wait(LINES_END)]


def _clear(of: Profile, *values) -> list:
    """Reg 0x0d before a line: VueScan's writes, or the one of the 8300i's logs."""
    return [_w("00d=%02x" % v) for v in ((0x07,) if of.anew else values)]


def _infrared(on: bool, recorded: str, of: Profile):
    """The infrared light, reg 0x37 bit 2. VueScan's values stand as recorded; an 8300i's register is written back as it
    reads, for its upper bits read b0, f0 and f4 in one session (07-1200-infrared.log 9.70 to 12.90 s)."""
    if not of.anew:
        return _w(recorded)
    return Change(0x37, on=0x04) if on else Change(0x37, off=0x04)


def _start_up(of: Profile) -> list:
    """The 8300i's start-up block whole: 02-warm-up.log 0.023 to 0.044 s, and the same before every calibration after a
    pass (07-1200-infrared.log 9.674 s, 10-3600-infrared-long.log 18.8 and 42.4 s)."""
    ops: list = [op for address, data in MEMORY_8300I for op in (_setup(address, len(data), True), Bulk(data))]
    ops += [_w(t) for t in POWER_ON] + _end_access(0x0E) + [_w("00b=84"), _w("013=0f"), _w("00b=8c")] + _clock()
    ops += [write_afe(addr, value) for addr, value in AFE_REGS] + [_w(START_REST_8300I)]
    for address in motor_tables_fast():
        ops += _table(address, of.fast_table)
    return ops + _scan_tables(_curve(of, of.line_period))


def power_on(of: Profile = OF8200I) -> list:
    if of.anew:  # the logs leave the lamp on here and after every pass; ours is off between the scans, by the writes that end a pass
        return _start_up(of) + [_w("003=10"), _w("003=00")]
    ops: list = [_w(t) for t in POWER_ON] + _end_access(0x0C) + [_w("00b=44"), _w("013=0f"), _w("00b=4c"), _w("003=10"), _w("003=00")]
    ops += [write_afe(addr, value) for addr, value in AFE_REGS]
    return ops + [_w("033=07"), _w("033=07"), _w("033=17"), _w("033=1f")]  # reg 0x33 read before each


def way_home() -> list:
    """An 8200i's carriage home from where a pass was cut off: what VueScan on the Mac sent when it was opened again
    (recordings/8200i-banenaa/vuescan-cut-20261221, usb-20261220-161058-plain.log 3.476 to 3.643 s). With reg 0x02 = 78 and the home
    sensor clear the chip sets off by itself, with no write to reg 0x0f. The table is the start-up table but for reg
    0x36, and it goes out twice; `power_on` has to follow."""
    table = [_w(t.replace("036=1c", "036=04")) for t in POWER_ON] + _end_access(0x0E)
    return ([_w("00e=00")] + table + [_w("00b=84"), _w("013=0f"), _w("00b=8c"), Wait(BEFORE_FRONT_END), _w("00a=40")]
            + [write_afe(addr, value) for addr, value in AFE_REGS] + [Wait(BEFORE_SECOND)] + table)


def wake(reg33: int, of: Profile = OF8200I) -> list:
    """Between the program's idling and a scan: the lamp, and reg 0x33 from what it reads as."""
    if of.anew:
        return []
    first = reg33 | 0x10
    return _end_access(0x0C) + [_w(t) for t in LAMP_ON] + [_w("033=%02x" % first), _w("033=%02x" % (first | 0x08))]


def set_up(infrared: bool = False, of: Profile = OF8200I) -> list:
    """The registers of a scan, the front end at rest, the lamp, one step of the motor (an 8300i: the start-up block
    again, and no step). It stands at the head of every scan: a still line after a pass or still lines of a long
    exposure, with no new set-up between them, left an 8300i's chip hanging (12-standing.log 14.36 s, reg 0x101 = c9 to
    the end), and other owners' 8200i's by pyopticfilm's notes."""
    if of.anew:
        clock = _end_access(0x0E) + _end_access(of.clock) + [_w("00b=6c"), _w("013=08")]
        light = [_w("003=20"), _infrared(True, "", of)] if infrared else [_w("003=30")]
        return clock + _start_up(of) + clock + light + [Wait(LAMP_SETTLES), _w(TIMING_8300I), _w("033=04"), _w("0af=46")]
    ops: list = _end_access(of.clock) + [_w(t) for t in SCAN_TABLE]
    ops += [write_afe(addr, value) for addr, value in AFE_REGS]
    ops += [_w(t) for t in LAMP_LINES]
    if infrared:  # reg 0x37 is read first; bit 7 is written as it reads (bit 2: the infrared light)
        ops += [_w("003=20"), _infrared(True, "037=f4", of)]
    ops += [_w("002=18 0ae=00 0af=46 03d=00 03e=00 03f=01")]
    for address in motor_tables_fast():
        ops += _table(address, of.fast_table)
    return ops + [START, Wait(STOPPED)]


def motor_tables_fast() -> tuple:
    return 0x1000C000, 0x10010000


def motor_tables_scan() -> tuple:
    return 0x10000000, 0x10004000, 0x10008000


def _scan_tables(table) -> list:
    return [op for address in motor_tables_scan() for op in _table(address, table)]


def calibrate_front_end(window: Window, cal: Calibration, of: Profile = OF8200I) -> list:
    """Five single lines: offsets, gains, offsets again."""
    ops: list = []
    for address in () if of.anew else motor_tables_scan():  # four bytes are announced, a block is sent
        ops += [_setup(address, 4, True), Bulk(motor_tables.pack((LINE_PERIOD, LINE_PERIOD)).ljust(512, b"\0"))]
    ops += _clock() + [_w("114=80"), _w("115=80")]
    ops += [_w(f"002=00 03d=00 03e=00 03f=01 {_hex(0x7D, of.line_period, 3)} 01c=20 " + NO_CHANNEL_PERIODS
               + " 02c=04 02d=b0 080=00 081=40 " + SHORT_WINDOW + " 004=42 001=02 005=40 0a2=00 0a3=00"),
            _w("0a6=00 0a7=01 0a8=00 0a9=01 01d=80 0a4=00 0a5=01 0ac=00 0ad=01 " + ("" if of.anew else "00d=04 ") + "025=00 026=00 027=01 "
               + _hex(0x28, max_width(SHORT_PIXELS, window.dpi), 3) + " 02b=02")]
    short = SHORT_PIXELS * 6
    ops += _afe(2, (0, 0, 0)) + _afe(5, (afe.OFFSET_MIN_REF,) * 3)
    ops += _clear(of, 5, 5, 7) + _shot(short)
    ops += _afe(5, (afe.OFFSET_MAX_REF,) * 3) + _clear(of, 7, 7, 7) + _shot(short)
    ops += _afe(5, cal.pre_offsets) + _clock()
    ops += [_w("001=02 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 02c=04 02d=b0 002=00 0a2=00 0a3=00 01d=80 "
               "0a4=00 0a5=01 0ac=00 0ad=01 080=00 081=40 082=00 083=00 084=40 085=00 086=28 087=ca 025=00 026=00 027=01 028=00"),
            _w(_hex(0x28, max_width(LINE_PIXELS, window.dpi), 3)[7:] + " 02b=17")]
    ops += _afe(2, (0, 0, 0)) + _clear(of, 7, 7) + _shot(LINE_PIXELS * 6)
    ops += _afe(2, cal.gains) + [_w(SHORT_WINDOW)] + _afe(5, (afe.OFFSET_MIN_REF,) * 3) + _clear(of, 7, 7, 7) + _shot(short)
    ops += _afe(5, (afe.OFFSET_MAX_REF,) * 3) + _clear(of, 7, 7, 7) + _shot(short)
    return ops + _afe(5, cal.offsets)


def _upload(table: bytes, of: Profile) -> list:
    """A shading table up; the 8300i's logs send the bytes announced and no more, 61440 at a time (09-3600.log 2.616 s)."""
    if not of.anew:
        return _upload_shading(table)
    announced = shading.pack(shading.unpack(table))[1]
    return [_setup(shading.ADDRESS, announced, True)] + [Bulk(table[i: min(i + 61440, announced)]) for i in range(0, announced, 61440)]


def calibrate_shading(window: Window, cal: Calibration, infrared: bool = False, of: Profile = OF8200I) -> list:
    """128 dark lines, their table, 128 white lines through it, the table of the pass. An 8300i's white lines end with
    the carriage home again by itself (reg 0x02 = 30, as in a pass; 0.17 to 0.23 s after the last read)."""
    block, turns = SHADING_LINES * window.line_bytes, "01d=%02x" % (0x80 | line_turns(window, True, of))
    ops: list = [_infrared(False, "037=30", of) if infrared else _w("003=20"), Wait(LAMP_SETTLES if of.anew else LAMP_DARK)] + _clock()
    ops += [_w("001=02 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 002=00 " + _across(window) + " " + _dpiset(window)
               + f" 0a2=00 0a3=01 {turns} 0ac=00 0ad=01 00d=07 0a4=00 0a5=01 025=00 026=00 027=80"),
            _w(_width(window) + " 02b=%02x" % _blocks(3 * window.line_bytes))]
    if cal.dark_offsets is not None:
        ops += _afe(5, cal.dark_offsets)
    ops += _shot(block) + _upload(cal.dark_table, of) + [_infrared(True, "037=b4", of) if infrared else _w("003=30")] + _afe(5, cal.white_offsets)
    ops += _clock()
    table = still_table(window, of)
    ops += _scan_tables(table) + ([Wait(LAMP_SETTLES)] if of.anew else [])
    steps = _steps(table)
    if of.anew:
        buffers = of.white_blocks.get(window.dpi) or _ramp_blocks(window, table, 1, of)
    else:
        buffers = _blocks(window.line_bytes * (2 if line_turns(window, True, of) else 1))
    ops += [_w("001=22 004=42 005=40 03d=00 03e=00 03f=01 0a6=00 0a7=01 0a8=00 0a9=01 " + _across(window) + " " + _dpiset(window)
               + f" 002={'30' if of.anew else '10'} 0a2=00 0a3=00 {turns} 0ac=00 0ad=01 00d=07 03b=00 01c=20 {_hex(0xA4, steps, 2)} 0aa=00"),
            _w(f"0ab={steps:02x} {_width(window)} 02b={buffers:02x} 025=00 026=00 027=80")]
    if of.anew:
        ops += _shot(block, mode="001=23", after="001=22") + [Wait(HOME), _w("002=00")]
    else:
        ops += _shot(block, mode="001=23", after="001=22", pause=AFTER_WHITE)
    ops += _upload(cal.final_table, of) + [_w("00a=40")]
    if cal.pass_gains is not None:
        ops += _afe(2, cal.pass_gains)
    return ops + _clock()


def _feed(table) -> list:
    return [op for address in motor_tables_fast() for op in _table(address, table)] + [START]


def to_window(window: Window, exposure: float = 1, of: Profile = OF8200I) -> list:
    """The carriage to its reference, then to the first line of the window."""
    steps, period = _steps(scan_table(window, exposure, of)), _hex(0x7D, line_period(exposure, of), 3)
    ops: list = [_w("03b=01 001=22 004=42 005=48 " + _hex(0x3D, REFERENCE_FEED, 3) + f" 0a6=00 0a7=00 0a8=00 0a9=00 {period} "
                    + _across(window) + " " + _dpiset(window) + " 01d=%02x 01c=20 " % (0x80 | line_turns(window, False, of))
                    + f"{_hex(0xA4, steps, 2)} {_hex(0xAA, steps, 2)} 002=18 0ae=00"), _w("0af=7f")]
    if of.anew:  # with 0xaf = 7f and ff, on both feeds and through the pass (04-1200.log 3.297, 4.453 and 5.718 s); set_up puts 04 back
        ops += [_w("033=1f")]
    ops += _feed(of.reference_table) + [Wait(AT_REFERENCE)]
    ops += [_w("002=08"), _w("03d=00 03e=00 03f=01"), Wait(REFERENCE_STOP), _w("002=18")]
    ops += [_w(_hex(0x3D, window.feed, 3) + f" 002=18 {period} 01c=20 {NO_CHANNEL_PERIODS} 0ae=00 0af=ff")]
    return ops + _feed(of.fast_table) + [Wait(FED)]


def _requests(window: Window, of: Profile) -> list:
    """The reads of the pass. VueScan's one request for all of it has run on 8200i's only; the 8300i's logs ask for whole
    lines, 51840 bytes at 1200 dpi and a line of 31104 at 3600. (A line at 7200 is 62208 bytes: one a request.)"""
    length = window.lines * window.line_bytes
    one = max(1, of.request // window.line_bytes) * window.line_bytes if of.request else length
    return [op for at in range(0, length, one)
            for op in (_setup(0x10000000, min(one, length - at), False)._replace(index=8), BulkIn(min(one, length - at)))]


def fine_allowed(exposure: float, of: Profile = OF8200I) -> bool:
    """Whether a pass at `exposure` may be asked for in eighth steps: an 8200i's, slow enough (FINE_FROM)."""
    return of is OF8200I and exposure >= FINE_FROM


def image_pass(window: Window, exposure: float = 1, infrared: bool = False, of: Profile = OF8200I, fine: bool = False) -> list:
    """The pass; then the chip takes the carriage back by itself (reg 0x02 = 30). In infrared the 8300i's logs have reg 0x01 =
    03 here, no shading by the chip, for the program flattens the lines itself; ours stays 23, as VueScan scans an 8200i:
    the light falls by a quarter towards the edges (white lines of 07-1200-infrared.log) and the table takes that out.
    `fine`: the pass in eighth steps (reg 0xa0 bits 0-2 = 3 for 2; the moves, bits 3-5, stay as they are; the next scan's set_up
    puts 12 back). No program sends it to an 8200i: it is what made the slow passes of the 135 quiet."""
    table = scan_table(window, exposure, of, fine)
    # reg 0x2b of a long exposure: on the 8300i as at exposure 1 (10 at 3600 and exposure 4, 10-3600-infrared-long.log 49.40 s)
    buffers = _ramp_blocks(window, scan_table(window, 1, of), 1, of) if of.anew else _ramp_blocks(window, table, exposure, of)
    lamp = _w("003=20" if infrared else "003=30")
    ops: list = _scan_tables(table) + ([_w(FINE_STEPS)] if fine else []) + [lamp]
    ops += [_w(f"002=30 03d=00 03e=00 03f=01 {_hex(0x7D, line_period(exposure, of), 3)} 01c=20 {NO_CHANNEL_PERIODS} 0ae=00 0af=ff 0ac=00 0ad=01 "
               f"00d=07 {_width(window)} 02b={buffers:02x} {_hex(0x25, window.lines, 3)} 005=40")]
    ops += [_w("001=23"), START, Wait(DATA)] + _requests(window, of)
    return ops + pass_end(infrared, of=of)


def pass_end(infrared: bool = False, stopped: bool = False, of: Profile = OF8200I) -> list:
    """After the last line; `stopped`: after the read in which the person cancelled (one recording, colour). An 8300i's
    stop is on no recording: it falls between two requests and is the end of a whole pass, with no 0x8d, which its logs
    do not have."""
    ops: list = [Write(0x8D, 0, b"\x00")] if stopped and not of.request else []
    ops += [_w("003=00"), _w("003=20")] if infrared and not of.anew else []
    ops += [_w("003=30"), _w("003=20"), _w("001=22"), _w("002=30"), _w("003=10"), _w("003=00")]
    return ops + [Wait(HOME)]


def scan(window: Window, cal: Calibration, exposure: float = 1, infrared: bool = False, of: Profile = OF8200I, fine: bool = False) -> list:
    """A whole scan, as recorded; the registers a program reads before it writes them back (0x33, 0x37) aside."""
    check(window, exposure, of)
    return (set_up(infrared, of) + calibrate_front_end(window, cal, of) + calibrate_shading(window, cal, infrared, of)
            + to_window(window, exposure, of) + image_pass(window, exposure, infrared, of, fine))


# from levels to codes

def black_level(line) -> list[int]:
    pixels = line[BLACK_PIXELS]
    return [sum(p[c] for p in pixels) // len(pixels) for c in range(3)]


def zero_offsets(at_min, at_max) -> tuple[list[int], list[int]]:
    """Signed offsets that bring black to zero and the span of the offset DAC, from the two short lines."""
    return afe.zero_offsets(black_level(at_min), black_level(at_max))


def gain_codes(line) -> list[int]:
    return afe.gain_codes(afe.white_level(line), LINE_GAIN)


def film_offsets(offsets, spans) -> tuple[list[int], list[int]]:
    """Signed offsets for the dark lines, and for the white lines and the pass, of a colour scan."""
    dark = [afe.adjust_offset(o, DARK_LEVEL, d) for o, d in zip(offsets, spans)]
    return dark, [afe.adjust_offset(o, WHITE_LEVEL, d) for o, d in zip(dark, spans)]


def infrared_offsets(offsets, spans) -> list[int]:
    """Signed offsets for the white lines and the pass of an infrared scan; its dark lines keep black at zero."""
    return [afe.adjust_offset(o, INFRARED_LEVEL, d) for o, d in zip(offsets, spans)]


def film_gains(gains) -> list[int]:
    return [afe.gain_code(afe.code_gain(g) * k) for g, k in zip(gains, FILM_GAIN)]


def dark_entries(dark) -> list[tuple[int, int]]:
    return [(d, UNITY_GAIN) for d in dark]


def final_entries(dark, white, infrared: bool = False, of: Profile = OF8200I) -> list[tuple[int, int]]:
    """The table of the pass; `white` is read through the dark table."""
    targets = of.pixel_gain_infrared if infrared else of.pixel_gain
    return [(d, min(targets[i % 3] * UNITY_GAIN // w, 0xFFFF) if w > 0 else 0xFFFF) for i, (d, w) in enumerate(zip(dark, white))]
