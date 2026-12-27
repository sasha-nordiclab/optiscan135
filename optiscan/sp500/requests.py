"""The bodies of the SP-500's requests, and what its replies and notices say.

Every number is big-endian, and every body begins with the sender and the object it is for: the carrier (0x3401) and the
engine (0x3301) are reached through the main object, so there the address inside is not the one outside. The bodies here
are those of Fujifilm's program on a strip of six frames, byte for byte (tests/test_sp500_trace.py); a number whose
meaning nobody knows is a constant and says so."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import date

from . import message as m
from .blocks import Area

UNIT_FILE = "Luke_U_idfile.bin"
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


def mode(first: int) -> bytes:
    """`first` is 0 before INITIALISE and 1 after the calibration; the other words are Fujifilm's for the 135 mask."""
    return _body(m.MAIN, "IIHH", first, 1, 1, 0)


@dataclass(frozen=True)
class UnitRecord:
    """What the scanner is handed back in INITIALISE: its own four counters and the day it was set up. They are in the file
    the scanner gives at every start (UNIT_FILE), so a unit's record comes from its last file. What it does with zeros is
    not known, and they are not sent."""
    counters: tuple[int, int, int, int]
    set_up: date

    @classmethod
    def from_file(cls, data: bytes) -> UnitRecord:
        if len(data) != UNIT_FILE_SIZE:
            raise ValueError(f"{UNIT_FILE} has {UNIT_FILE_SIZE} bytes, this has {len(data)}")
        year, month, day = struct.unpack_from(">HBB", data, 0x1C)
        try:
            set_up = date(year, month, day)
        except ValueError:
            raise ValueError(f"no day of setting up in this {UNIT_FILE}: {data[0x1C:0x20].hex()}") from None
        return cls(struct.unpack_from(">4I", data, 0x1BA4), set_up)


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


# ---- a strip

LIVE_SIZE = (121, 181)      # pixels, one byte each
PREVIEW_SIZE = (241, 384)   # pixels, red, green, blue, two bytes each


def live_start() -> bytes:
    return _body(m.MAIN, "9I", 0x110, 1, 4, 6, *LIVE_SIZE, 58, 7, 0)


def preview() -> bytes:
    return _body(m.MAIN, "15I", 0x207, 1, 8, 0, *PREVIEW_SIZE, 148, 30, 1752, 325, 0x0F, 571, 30, 906, 325)


def focus(frames: int) -> bytes:
    """Before the fine scans, on frame `frames`, the last one: the strip then goes back frame by frame."""
    return _body(m.MAIN, "6I", 58, 0x0F, 1, frames, 0, 0)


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


@dataclass(frozen=True)
class State:
    """A STATE notice: 1 waiting, 2 film being placed, 3 strip previewed (`stage`); the carrier's own six bytes; whether the
    light is warm (`ready`)."""
    stage: int
    carrier: bytes
    ready: bool

    @classmethod
    def unpack(cls, body: bytes) -> State:
        if len(body) != 0x44:
            raise ScannerError(f"a state of {len(body)} bytes: {body.hex()}")
        return cls(struct.unpack_from(">I", body, 0x38)[0], bytes(body[8:14]), struct.unpack_from(">H", body, 0x28)[0] == 1)

    @property
    def carrier_known(self) -> bool:
        """The carrier has told what it is; until then the first bits say so."""
        return self.carrier[1] & 0xC0 != 0x40

    @property
    def carrier_lost(self) -> bool:
        return self.carrier[5] >> 4 == 3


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
    """One frame previewed: its picture, its place on the strip (0.01 mm from where the count began), whether it is the last."""
    frame: int
    area: Area
    place: int
    last: bool

    @classmethod
    def unpack(cls, body: bytes) -> PreviewDone:
        if len(body) != 0x188:
            raise ScannerError(f"a preview notice of {len(body)} bytes")
        status, _, frame, tag, blocks, size, used = struct.unpack_from(">7I", body, 4)
        if status:
            raise ScannerError(f"status {status:#x} for the preview of frame {frame}")
        return cls(frame, Area(tag, blocks, size, used), struct.unpack_from(">H", body, 0x184)[0], bool(struct.unpack_from(">I", body, 0x180)[0]))


def shown(notice: m.Message) -> tuple[int, int]:
    """Of MESSAGE_SHOW and MESSAGE_CLEAR: which object has something to say, and the number of the message."""
    source, _, _, number = struct.unpack_from(">4H", notice.body)
    return source, number


MESSAGES = {  # what the numbers mean, for the ones a start and a strip can bring; the rest is in docs/sp500.md
    0x0FB8: "the mask for half frames is not in the carrier", 0x0FB9: "the mask was not recognised", 0x0FBA: "the mask was not recognised",
    0x1388: "the carrier was taken out", 0x13C8: "the carrier did not start", 0x13CC: "the carrier's upper part is not locked",
    0x1452: "no mask in the carrier", 0x145B: "the carrier's cover is open", 0x14B4: "no link to the carrier",
    0x15E7: "the carrier is not in its place", 0x15ED: "the carrier is being given its calibration", 0x15EE: "the carrier is giving its data",
    0x3201: "the scanner cannot do this now", 0x3205: "the scanner's memory is full: blocks were left in it", 0x3206: "the scanner's memory is faulty",
    0x3210: "a file was not taken in time",
}
