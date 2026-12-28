"""The bodies of the SP-500's requests, and what its replies and notices say.

Every number is big-endian, and every body begins with the sender and the object it is for: the carrier (0x3401) and the
engine (0x3301) are reached through the main object, so there the address inside is not the one outside. The bodies here
are those of Fujifilm's program on a strip of six frames, byte for byte (tests/sp500/test_sp500_trace.py); a number whose
meaning nobody knows is a constant and says so."""

from __future__ import annotations

import math
import struct
import sys
from array import array
from dataclasses import dataclass
from datetime import date

from . import message as m
from .blocks import Area, areas

UNIT_FILE = "Luke_U_idfile.bin"
SETUP_FILE, COUNTERS_FILE = "SETUP_INFO.BIN", "SCAN_OPE_TIME.BIN"  # what Fujifilm's program makes of it, in PARAM\\SCAN\\Luke<number>
UNIT_FILE_SIZE = 7112


class ScannerError(Exception):
    """The scanner answered a request with a status other than 0."""


def _body(to: int, layout: str = "", *values: int) -> bytes:
    return struct.pack(">HH" + layout, m.SCAN_PROGRAM, to, *values)


# ---- power, carrier, light

def plain() -> bytes:
    """Of the requests that say nothing but who asks: power on and off, take film, set the frame, live picture, eject."""
    return _body(m.MAIN)


def carrier_on() -> bytes:
    """Switch the carrier on. Fujifilm's program lists the carrier programs it has here, for the carrier to ask for a newer
    one; the list stays empty, always (guard.py)."""
    return _body(m.CARRIER) + bytes(0x50)


def carrier_feed(full: int = 3810, half: int = 1940) -> bytes:
    """How far the film goes for a frame, full and half, in 0.01 mm."""
    return _body(m.CARRIER, "HHI", full, half, 0)


NEGATIVE, POSITIVE, BLACK_AND_WHITE = 1, 2, 3  # kinds of film. [code]; only the first is in a recording


def mode(film: int) -> bytes:
    """`film` is 0 before INITIALISE, and a kind of film after the calibration; the other words are Fujifilm's for the 135 mask."""
    return _body(m.MAIN, "IIHH", film, 1, 1, 0)


@dataclass(frozen=True)
class UnitRecord:
    """What the scanner is handed back in INITIALISE: its own four counters and the day it was set up. They are in the file
    the scanner gives at every start (UNIT_FILE), so a unit's record comes from its last file, or from the two that
    Fujifilm's program makes of it (SETUP_FILE, COUNTERS_FILE). What it does with zeros is not known, and they are not sent.
    `number` is the unit's own, for telling whose record it is."""
    counters: tuple[int, int, int, int]
    set_up: date
    number: int | None = None

    @classmethod
    def from_file(cls, data: bytes) -> UnitRecord:
        if len(data) != UNIT_FILE_SIZE:
            raise ValueError(f"{UNIT_FILE} has {UNIT_FILE_SIZE} bytes, this has {len(data)}")
        year, month, day = struct.unpack_from(">HBB", data, 0x1C)
        try:
            set_up = date(year, month, day)
        except ValueError:
            raise ValueError(f"no day of setting up in this {UNIT_FILE}: {data[0x1C:0x20].hex()}") from None
        return cls(struct.unpack_from(">4I", data, 0x1BA4), set_up, int.from_bytes(data[:4], "big"))

    @classmethod
    def from_program(cls, setup: bytes, counters: bytes) -> UnitRecord:
        """Out of the two files of Fujifilm's program: the same fields, with the bytes in the order of a PC. The layout is
        sp500-native's (its page UNIT_IDFILE), who laid the files of three units beside the scanner's own."""
        if len(setup) < 16 or len(counters) != 16:
            raise ValueError(f"{SETUP_FILE} has 16 bytes and {COUNTERS_FILE} 16, these have {len(setup)} and {len(counters)}")
        number, *days = struct.unpack_from("<I4s4s4s", setup)  # sent from the factory, set up, first used
        dates = []
        for day in days:
            try:
                dates.append(None if day in (bytes(4), b"\xff" * 4) else date(*struct.unpack("<HBB", day)))
            except ValueError:
                raise ValueError(f"no date in {SETUP_FILE}: {day.hex()}; it is laid out otherwise than is known") from None
        if dates[1] is None:
            raise ValueError(f"no day of setting up in this {SETUP_FILE}")
        if counters in (bytes(16), b"\xff" * 16):
            raise ValueError(f"no counters in this {COUNTERS_FILE}")
        return cls(struct.unpack("<4I", counters), dates[1], number)


def initialise(unit: UnitRecord) -> bytes:
    return _body(m.MAIN, "II4IIHBB", 0, 0, *unit.counters, 0, unit.set_up.year, unit.set_up.month, unit.set_up.day)


def initialise_unknown(today: date) -> bytes:
    """For a unit whose record nobody has: Fujifilm's program then sends all ones, a flag and the day. Read out of that
    program by sp500-native, not seen on the wire."""
    return _body(m.MAIN, "II4IIHBB", 0, 0, *(0xFFFFFFFF,) * 4, 1, today.year, today.month, today.day)


def engine_start() -> bytes:
    """Light the lamp for the mask of whole 135 frames (1)."""
    return _body(m.ENGINE, "HH", 1, 0)


def engine_stop() -> bytes:
    return _body(m.ENGINE)


def calibrate() -> bytes:
    """With the mask of whole 135 frames (1) and no film."""
    return _body(m.MAIN, "HH", 1, 0)


# ---- the scanner's own measurements

# What is asked for, the code, how many numbers come back, the seconds Fujifilm's maintenance program waits. Read out of that
# program and the scanner's own (docs/sp500.md, "Measuring again"). The LEDs' ran twice on a scanner, 2026-12-28: its reply came
# after 21.6 and 22.4 s with the same numbers, and the record the scanner gave after its switch was the same as before. The drain voltage's ran twice the same day and was
# refused both times: status ffff after 21.0 s, and the scanner's message 0xf4b5, which it also put into the list of faults of its record. A third, the sensor's sampling
# (0x33be), Fujifilm's program runs only with the carrier taken off, which a session here cannot be: it is not among them.
MEASURES = {"leds": (m.MEASURE_LEDS, 7, 60.0), "drain": (m.MEASURE_DRAIN, 2, 300.0),  # the last: how long each is waited for.
            "offset": (m.MEASURE_OFFSET, 1, 60.0), "dark": (m.MEASURE_DARK, 0, 60.0), "grey": (m.MEASURE_GREY, 0, 180.0)}
# The grey pixels' search (read 2026-12-28, sent to no scanner) takes a dark table, moves the lens to the magnification 0x244, sets a
# light to 1.0 mA and has the table of currents read again; before its reply the engine offers the list as the file GREY_FILE.
# Fujifilm's program waits 60 s; the engine's own steps may add up to more.
GREY_FILE = "GRAY_PIX.BIN"
# The last two are parts of the session's calibration, read 2026-12-28 and sent to no scanner: the offset shuts the shutter and
# gives one number, its unit not found; the dark table is taken anew for the session (30 s allowed by the engine) and gives none.
ASKED_WITH = {m.MEASURE_OFFSET: (0, 0), m.MEASURE_DARK: (0x1F, 0), m.MEASURE_GREY: (1, 0)}  # the words Fujifilm's program adds: for the dark table, which of its parts; for the grey pixels 1 with the automatic carrier (the engine does not read it)
# Fujifilm's program waits 300 s for the drain voltage; the scanner's own search of it may take 90 s.
# Its service manual has the masks taken out of the carrier for it; ours were in both times


def measure(code: int = m.MEASURE_LEDS) -> bytes:
    """Who asks, and the engine; for the offset and the dark table two words more (ASKED_WITH). The main object hands the request on to the engine as it is, and the
    engine's reply back to whoever the first of the two is."""
    words = ASKED_WITH.get(code, ())
    return _body(m.ENGINE, f"{len(words)}H", *words) if words else _body(m.ENGINE)


def measured(reply: m.Message, count: int) -> tuple[int, ...]:
    """The numbers of the engine's reply: the engine and who asked, a status of two bytes, then the numbers, two bytes each."""
    if len(reply.body) < 6 + 2 * count:
        raise ScannerError(f"a reply too short to hold {count} numbers: {reply}, {reply.body.hex()}")
    engine, asker, status, *numbers = struct.unpack_from(f">{3 + count}H", reply.body)
    if (engine, asker) != (m.ENGINE, m.SCAN_PROGRAM):
        raise ScannerError(f"not the engine's reply to this program: {reply}, {reply.body.hex()}")
    if status:
        raise ScannerError(f"status {status:#x} in {reply}")
    return tuple(numbers)


# ---- LED currents for a session

# The engine's board keeps a table of currents in its working memory: four for negatives (red, green, blue, infrared), four for
# slides, three for the live picture; every flash of a light reads it. Initialising fills it from what the scanner keeps for good
# (the slides' from the negatives' by fixed ratios), and so do the end of the LEDs' own measurement and the switch. 0x33bc writes
# into that table and nowhere else: none of the board's writes to its permanent memory takes the table as its source, and the
# main program's copy of the unit's record is not touched. Words of all ones are left as they are. Nothing checks a value; over
# 29.8 mA for red and infrared and 19.9 mA for green and blue the board's converter is at its end. Fujifilm's maintenance program
# lets 0 to 30, 20, 20, 30 mA be typed. Read 2026-12-28 out of that program, the main program and the board's own
# (docs/sp500.md, "Currents for a session"); sent to no scanner.
SETS = {"negative": (0, 4), "slide": (4, 4), "live": (8, 3)}  # where a set begins among the twelve words, and how many lights
MOST = (300, 200, 200, 300)                                   # tenths of a mA, by light: red, green, blue, infrared
KEEP = 0xFFFF


def currents(**sets: tuple[int | None, ...]) -> bytes:
    """0x33bc: who asks, the engine, twelve words in tenths of a mA. `negative=(127, None, 200, None)` sets the red and the blue
    for negatives and leaves everything else. The twelfth word is 0, as Fujifilm sends it; the board does not read it."""
    words = [KEEP] * 11 + [0]
    for name, values in sets.items():
        at, count = SETS[name]
        if len(values) != count:
            raise ValueError(f"the {name} set has {count} lights, not {len(values)}")
        for light, value in enumerate(values):
            if value is None:
                continue
            if not 0 <= value <= MOST[light]:
                raise ValueError(f"{value / 10:g} mA is outside 0 to {MOST[light] / 10:g}")
            words[at + light] = value
    if words[:11] == [KEEP] * 11:
        raise ValueError("no current to set")
    return _body(m.ENGINE, "12H", *words)


def table(reply: m.Message) -> dict[str, tuple[int, ...]]:
    """The board's reply to 0x3399, by the names of SETS and in the order of `currents`: the engine, who asked, eleven words, a
    word of 0, and no status. The board gives each set from its last light to its first; they are turned round here."""
    if len(reply.body) != 28 or struct.unpack_from(">2H", reply.body) != (m.ENGINE, m.SCAN_PROGRAM):
        raise ScannerError(f"not the table of currents for this program: {reply}, {reply.body.hex()}")
    words = struct.unpack_from(">11H", reply.body, 4)
    return {"negative": words[3::-1], "slide": words[7:3:-1], "live": words[10:7:-1]}


def currents_set(reply: m.Message) -> None:
    """The engine's reply to 0x33bc: itself, who asked, a status, a word of nothing."""
    measured(reply, 0)


# ---- frames straight from the sensor

# Read 2026-12-28 out of Fujifilm's maintenance program, the scanner's main program and, with gaps, its signal processor's
# (docs/sp500.md, "The maintenance mode from end to end"); sent to no scanner. The main object takes them only in its maintenance
# mode and sends its replies to Fujifilm's maintenance program, so that object has to be named as ours first. Frames are then
# taken one after another until the end is asked for; a frame is one plane without a header.
LIGHTS = {"red": 4, "green": 3, "blue": 2, "infrared": 1, "all": 7}
CURRENT_SETS = {"negative": 1, "slide": 2, "live": 3}
SENSOR_WIDTH = 2100
SENSOR_LINES = (1548, 387, 194)  # by the sensor's mode
LONGEST_SHOT = 511               # ms: the signal processor cuts the time to nine bits


def maintenance(on: bool) -> bytes:
    """0x312b: 2 enters with the engine alone told, which is what Fujifilm's scanning program sends for most of its service
    menu; 0 leaves. (1 would tell the carrier too.)"""
    return _body(m.MAIN, "I", 2 if on else 0)


def frames(light: str, ms: int, currents: str = "negative", corrections: int = 0, mode: int = 0) -> bytes:
    """0x312c, as the maintenance program's window of the sensor's data fills it: the scanner's own corrections (1 dark, 2 grey
    pixels, 4 density table, 8 bright), the whole window, which set of currents, no averaging, 1 for "what follows counts", the
    sensor's mode, the sampler's mode 0, the time of a shot in ms, the light."""
    if not 1 <= ms <= LONGEST_SHOT:
        raise ValueError(f"a shot of {ms} ms: it is 1 to {LONGEST_SHOT}")
    if not 0 <= corrections <= 15:
        raise ValueError(f"corrections {corrections}: they are four bits")
    return _body(m.MAIN, "14I", corrections, 0, 0, SENSOR_WIDTH, SENSOR_LINES[mode], CURRENT_SETS[currents], 0, 0, 1, mode, 0, ms, 0, LIGHTS[light])


def frame_area(reply: m.Message) -> Area | None:
    """Where a frame lies, by the reply to 0x312e; None while none is there yet (status 1). A reply of failure may be short."""
    if len(reply.body) < 24:
        check_status(reply)
        raise ScannerError(f"a reply too short to name a frame: {reply}, {reply.body.hex()}")
    return live_area(reply)


def frame_samples(data: bytes, lines: int, signed: bool = True, width: int = SENSOR_WIDTH) -> list[array]:
    """The lines of a frame: for each a third of its pixels in words of four bytes, three samples of ten bits in each, the
    first in the lowest bits. Signed unless the density table was among the corrections. That the words come with their
    highest byte first is taken from the rest of what the scanner sends; a frame from a scanner will tell (their two top bits
    are then 0)."""
    across = -(-width // 3)
    if len(data) < 4 * across * lines:
        raise ScannerError(f"a frame of {len(data)} bytes, and {lines} lines of {width} need {4 * across * lines}")
    words = array("I", data[:4 * across * lines])
    if sys.byteorder == "little":
        words.byteswap()
    if any(word >> 30 for word in words[:across]):
        raise ScannerError("not samples of ten bits: the top bits of the first line's words are set")
    found = []
    for line in range(lines):
        row = array("h", bytes(2 * width))
        part = words[line * across:(line + 1) * across]
        row[0::3] = array("h", [w & 0x3FF for w in part])[:len(row[0::3])]
        row[1::3] = array("h", [w >> 10 & 0x3FF for w in part])[:len(row[1::3])]
        row[2::3] = array("h", [w >> 20 & 0x3FF for w in part])[:len(row[2::3])]
        if signed:
            row = array("h", [value - 1024 if value > 511 else value for value in row])
        found.append(row)
    return found


# ---- a strip

LIVE_SIZE = (121, 181)      # pixels, one byte each
PREVIEW_SIZE = (241, 384)   # pixels, red, green, blue, two bytes each


def live_start(film: int = NEGATIVE) -> bytes:
    return _body(m.MAIN, "9I", 0x110, film, 4, 6, *LIVE_SIZE, 58, 7, 0)


def preview(film: int = NEGATIVE) -> bytes:
    return _body(m.MAIN, "15I", 0x207, film, 8, 0, *PREVIEW_SIZE, 148, 30, 1752, 325, 0x0F, 571, 30, 906, 325)


def focus(frames: int, film: int = NEGATIVE) -> bytes:
    """Before the fine scans, on frame `frames`, the last one: the strip then goes back frame by frame."""
    return _body(m.MAIN, "6I", 58, 0x0F, film, frames, 0, 0)


FULL_WINDOW = (148, 118, 1752, 1300)   # x, y, width, height on the sensor: Fujifilm's for the 135 mask, 3502 x 5198 pixels of four shots
WHOLE_GATE = (112, 84, 1824, 1368)     # to the edges of the mask's opening
SENSOR, MARGIN = (2048, 1536), 16
_SHOTS = {1: 0x400, 2: 0x800, 4: 0x1000, 8: 0x2000}


def _round(value: float) -> int:
    """Halves away from 0, as Fujifilm's program rounds."""
    return int(math.copysign(math.floor(abs(value) + 0.5), value))


@dataclass(frozen=True)
class Fine:
    """A fine scan of one frame, with every field of the request that has a known meaning (docs/sp500.md, "The fine scan").

    `light`: red, green, blue, 0 to 4000, in thousandths of a density by which the light is raised (honeycomb.light_for gives
    Fujifilm's choice from the preview). `shift`: the film moved for this frame, 0.01 mm; which sign is which way is to be tried.
    `refocus`: focus before the scan; `focus_offset`: from there, 0.01 mm. `infrared_cleaning`: Fujifilm's two flags; the infrared
    plane comes either way.

    The rest is known by name or by a guess only, and with anything but the default the guard wants the step "trial":
    `infrared_light`; `corrections`, four bits that may switch off the scanner's own (dark, pixel, density, light); `kind` 2 and
    3; `slot` 1; and eight shots."""
    frame: int
    light: tuple[int, int, int]
    shots: int = 4
    window: tuple[int, int, int, int] = FULL_WINDOW
    shift: int = 0
    refocus: bool = True
    focus_offset: int = 0
    infrared_cleaning: bool = True
    infrared_light: int = 0
    corrections: int = 0x0F
    kind: int = 1
    slot: int = 0

    def __post_init__(self):
        x, y, width, height = self.window
        for wrong, said in (
            (not 1 <= self.frame <= 99, f"frame {self.frame}"),
            (self.shots not in _SHOTS, f"{self.shots} shots: 1, 2 or 4"),
            (len(self.light) != 3 or not all(0 <= light <= 4000 for light in (*self.light, self.infrared_light)), "light goes from 0 to 4000"),
            (width <= 0 or height <= 0 or width % 24 or height % 4 or y % 2,
             f"window {self.window}: the width divides by 24, the height by 4, y is even"),
            (x < MARGIN or y < MARGIN or x + width > SENSOR[0] - MARGIN or y + height > SENSOR[1] - MARGIN,
             f"window {self.window} leaves the sensor's {SENSOR[0]} x {SENSOR[1]} less {MARGIN} on each side"),
            (abs(self.shift) > 30000, f"a shift of {self.shift / 100} mm"),
            (abs(self.focus_offset) > 100, f"a focus offset of {self.focus_offset / 100} mm: 1 mm is the most until it is measured"),
            (not 0 <= self.corrections <= 0x0F, f"corrections {self.corrections:#x}"),
            (self.kind not in (1, 2, 3), f"kind {self.kind}"),
            (self.slot not in (0, 1), f"slot {self.slot}"),
        ):
            if wrong:
                raise ValueError(said)

    @property
    def shot_bytes(self) -> int:
        """Of one shot: four planes, three samples of 10 bits in four bytes."""
        return self.window[2] // 3 * self.window[3] * 16

    @property
    def size(self) -> tuple[int, int]:
        """Width and height of the picture put together."""
        width, height = self.window[2:]
        return {1: (width - 1, 2 * height - 1), 2: (width - 1, 2 * height), 4: (2 * width - 2, 4 * height - 2),
                8: (2 * width - 2, 4 * height - 1)}[self.shots]

    def pack(self) -> bytes:
        x, y, width, height = self.window
        cleaning = int(self.infrared_cleaning)
        return _body(m.MAIN, "3Ii4I I4I I Ii 2I 2i 4I", 1, self.frame, _SHOTS[self.shots] | self.corrections, self.shift, x, y, width, height,
                     self.kind, *self.light, self.infrared_light, 0, int(self.refocus), self.focus_offset, cleaning, cleaning,
                     _round(1023.5 - x), _round((1535.5 if self.shots == 1 else 1536) - 2 * y), *self.size, 58, self.slot)


    @classmethod
    def unpack(cls, body: bytes) -> Fine:
        """A request read back. ValueError for one this class cannot say."""
        if len(body) != 0x64:
            raise ValueError(f"a fine scan of {len(body)} bytes")
        n = struct.unpack(">3Ii4I5I2Ii2I2i4I", body[4:])
        shots = next((shots for shots, flag in _SHOTS.items() if flag == n[2] & ~0x0F), 0)
        scan = cls(n[1], n[9:12], shots, n[4:8], n[3], bool(n[14]), n[15], bool(n[16]), n[12], n[2] & 0x0F, n[8], n[23])
        if scan.pack() != body:
            raise ValueError(f"a fine scan with something else in it than is known: {body.hex()}")
        return scan


def is_trial(fine: bytes) -> bool:
    """Whether the body of a FINE request has a field set as neither Fujifilm's program nor anybody else was seen to set it."""
    flags, kind, infrared_light, zero, slot = (struct.unpack_from(">I", fine, at)[0] for at in (0x0C, 0x24, 0x34, 0x38, 0x60))
    return flags not in (0x40F, 0x80F, 0x100F) or (kind, infrared_light, zero, slot) != (1, 0, 0, 0)


# ---- replies and notices

def check_status(reply: m.Message) -> bytes:
    """The reply's body, unless the scanner says the request failed."""
    if len(reply.body) < 8:
        raise ScannerError(f"a reply too short to hold a status: {reply}, {reply.body.hex()}")
    status, = struct.unpack_from(">I", reply.body, 4)
    if status:
        raise ScannerError(f"status {status:#x} in {reply}")
    return reply.body


def _text(data: bytes) -> str:
    return data.split(b"\0")[0].decode("latin-1").strip()


@dataclass(frozen=True)
class Versions:
    """What the loader says of itself: `application` is True when the scanner's application runs, False when it waits to be started."""
    application: bool
    main: str
    signal: str
    mechanics: str

    @classmethod
    def unpack(cls, body: bytes) -> Versions:
        if len(body) < 100:
            raise ScannerError(f"versions of {len(body)} bytes: {body.hex()}")
        return cls(bool(struct.unpack_from(">I", body)[0]), _text(body[4:36]), _text(body[36:68]), _text(body[68:100]))


FILM = {0: "none", 1: "at the entrance", 3: "put in", 5: "taken in", 7: "frames found", 9: "being scanned", 11: "on its way out"}
MASKS = {0: "none", 1: "135F", 2: "135F", 3: "135HV", 4: "135P"}  # Fujifilm's names, by its maintenance program; a unit showed 2 with its 135 mask in


@dataclass(frozen=True)
class Carrier:
    """What the carrier says of itself, in a state and in the replies to CARRIER_ON and CARRIER_FEED: six bytes."""
    data: bytes

    @classmethod
    def unpack(cls, body: bytes) -> Carrier:
        if len(body) < 14:
            raise ScannerError(f"a reply of {len(body)} bytes about the carrier: {body.hex()}")
        return cls(bytes(body[8:14]))

    @property
    def known(self) -> bool:
        """It has told what it is; until then the first bits say so."""
        return self.data[1] & 0xC0 != 0x40

    @property
    def lost(self) -> bool:
        """Its link is down: it is to be taken out and put back while this side goes on answering."""
        return self.data[5] >> 4 == 3

    @property
    def film(self) -> int:
        """Where the film is (FILM)."""
        return self.data[4] >> 4

    @property
    def automatic(self) -> bool:
        """It is the carrier that feeds strips by itself. This and the next two are places in the copy of a state that Fujifilm's
        maintenance program keeps, read 2026-12-28; they fit what two units said with such a carrier and its 135 mask in."""
        return self.data[0] >> 4 == 1

    @property
    def seated(self) -> bool:
        """It sits as it should: what Fujifilm's program wants before the scanner adjusts anything."""
        return self.data[5] >> 4 == 1

    @property
    def mask(self) -> int:
        """Which mask is in it (MASKS); 0 with none, which no unit has shown us yet."""
        return self.data[4] & 0x0F


@dataclass(frozen=True)
class State:
    """A STATE notice: 1 waiting, 2 film being placed, 3 strip previewed (`stage`); the carrier's own six bytes; whether the
    light is warm (`ready`) or the scanner wants to be calibrated first; a word that went 3, 2, 0, 2, 0 while the light warmed up."""
    stage: int
    carrier: bytes
    ready: bool
    calibration_wanted: bool = False
    light: int = 0
    box: int = 0  # 1 for the 135's diffusion box, by Fujifilm's maintenance program; a unit said 1 soon after its power came on

    @classmethod
    def unpack(cls, body: bytes) -> State:
        if len(body) != 0x44:
            raise ScannerError(f"a state of {len(body)} bytes: {body.hex()}")
        return cls(struct.unpack_from(">I", body, 0x38)[0], Carrier.unpack(body).data, *_light(body), box=struct.unpack_from(">H", body, 0x24)[0])

    @property
    def carrier_known(self) -> bool:
        """The carrier has told what it is; until then the first bits say so."""
        return Carrier(self.carrier).known

    @property
    def film(self) -> int:
        return Carrier(self.carrier).film

    @property
    def carrier_lost(self) -> bool:
        return Carrier(self.carrier).lost


def _light(body: bytes) -> tuple[bool, bool, int]:
    light, now, calibration = struct.unpack_from(">3H", body, 0x26)
    return now == 1, 2 in (now, calibration), light


@dataclass(frozen=True)
class Upload:
    """The scanner asks to have a file of its own taken over."""
    name: str
    area: Area

    @classmethod
    def unpack(cls, body: bytes) -> Upload:
        if len(body) < 0x34:
            raise ScannerError(f"a file offered in {len(body)} bytes: {body.hex()}")
        tag, size, used, blocks = struct.unpack_from(">4I", body, 0x24)
        return cls(_text(body[4:36]), Area(tag, blocks, size, used))

    def answer(self, status: int = 0) -> bytes:
        return _body(m.MAIN, "I32sI", status, self.name.encode("latin-1"), self.area.tag)


def live_area(reply: m.Message) -> Area | None:
    """Where the live picture lies; None while there is none yet, which is what status 1 says here."""
    status, tag, blocks, size, used = struct.unpack_from(">5I", reply.body, 4)
    if status == 1:
        return None
    check_status(reply)
    return Area(tag, blocks, size, used)


@dataclass(frozen=True)
class PreviewDone:
    """One frame previewed. `areas`: its picture, and for a dense frame a second one with another exposure; all of them have to be
    fetched. `place` on the strip in pulses of the carrier's motor, some 0.11 mm each; `film_edge` is what was read of the
    film's DX code; `passed` the frames the carrier skipped; `density` 0 for normal, 2 dense, 3 fogged."""
    frame: int
    areas: tuple[Area, ...]
    place: int
    last: bool
    film_edge: int = 0
    passed: int = 0
    density: int = 0

    @property
    def area(self) -> Area:
        return self.areas[0]

    @classmethod
    def unpack(cls, body: bytes) -> PreviewDone:
        if len(body) != 0x188:
            raise ScannerError(f"a preview notice of {len(body)} bytes")
        status, _, frame = struct.unpack_from(">3I", body, 4)
        if status:
            raise ScannerError(f"status {status:#x} for the preview of frame {frame}")
        found = areas(body, 0x10, 0x2C)
        if not found:
            raise ScannerError(f"frame {frame} was previewed, and the notice names no picture")
        film_edge, passed, density = struct.unpack_from(">HxxII", body, 0x164)
        last, place = struct.unpack_from(">IH", body, 0x180)
        return cls(frame, found, place, bool(last), film_edge, passed, density)


@dataclass(frozen=True)
class FineDone:
    """The reply to a fine scan: the picture, a block for each shot, and a small one, each None when the reply names none; both
    have to be fetched. `light` red, green, blue as the scanner says it: 97 less than asked for where that was seen."""
    frame: int
    picture: Area | None
    small: Area | None
    light: tuple[int, int, int]

    @classmethod
    def unpack(cls, reply: m.Message) -> FineDone:
        body = check_status(reply)
        if len(body) < 0x4C:
            raise ScannerError(f"a reply of {len(body)} bytes to a fine scan: {body.hex()}")
        small, picture = (next(iter(areas(body, at)), None) for at in (0x10, 0x2C))
        blue, green, red = picture.words if picture else (0, 0, 0)
        return cls(struct.unpack_from(">I", body, 0x0C)[0], picture, small, (red, green, blue))


def shown(notice: m.Message) -> tuple[int, int]:
    """Of MESSAGE_SHOW and MESSAGE_CLEAR: which object has something to say, and the number of the message."""
    source, _, _, number = struct.unpack_from(">4H", notice.body)
    return source, number


MESSAGES = {  # what the numbers mean, in the words of docs/sp500.md; from sp500-native's table, 1.6.0
    0x0FB8: "the mask for half frames is not in the carrier", 0x0FB9: "the mask was not recognised", 0x0FBA: "the mask was not recognised",
    0x0FBB: "the carrier is not in the state it should be in", 0x1388: "the carrier was taken out",
    0x1392: "the carrier's sensors are not calibrated: clean the glass of its lane", 0x13B4: "the carrier's own program failed its check",
    0x13BA: "the film is in the wrong lane", 0x13C8: "the carrier did not start", 0x13CC: "the carrier's upper part is not locked",
    0x1451: "an unknown mask", 0x1452: "no mask in the carrier", 0x145B: "the carrier's cover is open", 0x14B4: "no link to the carrier",
    0x1518: "the mask's motor did not find its place", 0x1519: "the mask's motor did not find its place",
    0x151A: "the strip is too long", 0x151C: "too many frames on the strip", 0x152A: "the film was put in too early",
    0x1536: "the strip is too long", 0x1537: "the strip is too short",
    0x15E0: "the lane's sensors could not be calibrated: clean its glass", 0x15E1: "the lane's sensors could not be calibrated: clean its glass",
    0x15E7: "the carrier is not in its place", 0x15ED: "the carrier is being given its calibration", 0x15EE: "the carrier is giving its data",
    0x1BA6: "the mask and the diffusion box do not belong together",
    0x3201: "the scanner cannot do this now", 0x3205: "the scanner's memory is full: blocks were left in it", 0x3206: "the scanner's memory is faulty",
    0x3210: "a file was not taken in time",
    # The engine's own, named by the messages of Fujifilm's service manual (`fujifilm`); f019 by that rule alone, f4b4 and f4b5 a guess
    0xF001: "the mechanics did not answer in time", 0xF004: "the signal processor did not answer in time",
    0xF015: "an LED would need more than its rated current for the drain voltage", 0xF016: "the dark table is being taken again",
    0xF019: "the mask was not found in a correction",
    0xF4B4: "the sensor's drain voltage was not found", 0xF4B5: "the sensor's drain voltage was not found",
}
_MESSAGE_RANGES = (
    ("the lane's position sensor failed", ((0x15EA, 0x15EC),)),
    ("the film is jammed in the carrier", ((0x13EE, 0x13FF), (0x1402, 0x1402), (0x1411, 0x1411), (0x1415, 0x1415), (0x152C, 0x152F), (0x153A, 0x153B),
                                           (0x154F, 0x1568))),
    ("film is left in the carrier", ((0x13ED, 0x13ED), (0x1408, 0x1408), (0x140B, 0x140C), (0x1526, 0x1529), (0x15E2, 0x15E2), (0x15E4, 0x15E6))),
    ("the film stopped half way, take the carrier out with it", ((0x14D2, 0x14D2), (0x15F0, 0x15F0))),
    ("the film did not go in", ((0x1409, 0x1409), (0x1538, 0x1539))),
    ("the film's perforation is torn", ((0x1406, 0x1407), (0x1540, 0x154A))),
)


def in_words(number: int) -> str:
    """The number of a message shown, with its meaning where that is known."""
    words = MESSAGES.get(number) or next((words for words, ranges in _MESSAGE_RANGES if any(a <= number <= b for a, b in ranges)), "not known")
    return f"{number:#06x}: {words}"


def fujifilm(number: int) -> str | None:
    """The number under which Fujifilm's programs and service manual show a fault of the scanner's engine: f0NN is SP-44NN, NN in
    decimal. It held for the five that could be checked, 2026-12-28 (docs/sp500.md, "Measuring again"). None for other numbers."""
    return f"SP-{4400 + number - 0xF000}" if 0xF000 < number < 0xF064 else None
