"""The messages of the SP-500's channel 0: from which object to which, a code, a body; and the objects' addresses.

Eight bytes, big-endian: sender, addressee, code, length of the body; then the body, filled up with zeros to a multiple
of four. A reply has the code of its request with 0x4000 set, a notice nobody waits for has 0x8000. Objects are found by
their numbers: whoever does not know the way to one asks (RESOLVE), whoever has it says so (NOTIFY)."""

from __future__ import annotations

import struct
from dataclasses import dataclass
from datetime import datetime

HEAD = struct.Struct(">4H")
BODY_MAX = 0xFF8

# Objects of this side
SCAN_PROGRAM = 0x3101   # Fujifilm's ScanMain: the scanner sends its replies and notices here
CLOCK = 0x1021          # the scanner asks it for the time and fails without an answer (0x14b4, the carrier's link)
HELPER = 0x3800         # a program beside ScanMain that takes the scanner's own logs. Not here, so not announced: a file sent to it would wait
OUR_GATEWAY = 0x1053
# Objects of the scanner
MAIN = 0x3201           # takes every request for a scan, and those for the carrier too
ENGINE = 0x3301         # light and sensor
CARRIER = 0x3401
LOADER = 0x3030         # says the versions, starts and takes programs
LOADER_START = 0x3031
CLOCK_CLIENT = 0x3021
LOGGER = 0x3C01
GATEWAY = 0x3053
ROUTER = 0x0002         # on both sides

EVERYTHING = 0xFFFF     # in a RESOLVE: tell all you have

MAINTENANCE_PROGRAM = 0x3102  # Fujifilm's; the main object sends the replies about frames straight from the sensor there, whoever asked
OBJECTS = {
    MAINTENANCE_PROGRAM: "maintenance program", SCAN_PROGRAM: "scan program", CLOCK: "clock", HELPER: "helper", OUR_GATEWAY: "our gateway", MAIN: "main", ENGINE: "engine",
    CARRIER: "carrier", LOADER: "loader", LOADER_START: "loader start", CLOCK_CLIENT: "clock client", LOGGER: "logger",
    GATEWAY: "gateway", ROUTER: "router",
}

REPLY, NOTICE = 0x4000, 0x8000

RESOLVE, NOTIFY = 0x9020, 0x9021
UNDELIVERED = 0x8020
VERSIONS, START_APPLICATION = 0x1090, 0x1077
TIME, TIME_FOR = 0x1120, 0x1126
POWER_ON, INITIALISE, POWER_OFF, RUNNING_LOG = 0x3101, 0x3102, 0x3103, 0x3104
FOCUS = 0x3106
LIVE_START, LIVE_GET, LIVE_END = 0x3107, 0x3109, 0x310A
PREVIEW, FINE = 0x310C, 0x3110
EJECT, CALIBRATE = 0x3119, 0x311A
TAKE_FILM, SET_FRAME = 0x311B, 0x311D
UPLOAD, FIRMWARE_WANTED = 0x3128, 0x3125
MODE = 0x3130
CARRIER_FEED, CARRIER_ON = 0x3440, 0x3493
STATE, PREVIEW_DONE, STRIP_END, MESSAGE_SHOW, MESSAGE_CLEAR = 0xB105, 0xB10E, 0xB11E, 0xB129, 0xB12A
ENGINE_STOP, ENGINE_START = 0xB389, 0xB38A
MEASURE_LEDS, MEASURE_DRAIN = 0x3384, 0x33C0   # to the engine, handed on by the main object; read out of the programs. The first ran once on a scanner
# The scanner's maintenance mode and frames straight from the sensor in it; read out of the programs, sent to no scanner
MAINTENANCE_MODE, FRAMES_BEGIN, FRAME_GET, FRAMES_END = 0x312B, 0x312C, 0x312E, 0x312F
MEASURE_GREY = 0x338E     # the engine looks for grey pixels and offers the list as a file; read out of the programs, sent to no scanner
MEASURE_OFFSET, MEASURE_DARK = 0x338F, 0x3390   # parts of what CALIBRATE does, asked for one by one; read out of the programs, sent to no scanner
READ_LEDS = 0x3399        # the lights' board tells the currents it flashes with; read out of the programs, sent to no scanner
SET_LEDS = 0x33BC         # to the engine by the main object: LED currents until the next initialising; read out of the programs, sent to no scanner
LOG_NOTICE = 0x7001       # of the logger to Fujifilm's helper, empty; nothing asks for it

CODES = {
    RESOLVE: "resolve", NOTIFY: "notify", UNDELIVERED: "undelivered", VERSIONS: "versions", START_APPLICATION: "start application",
    TIME: "time", TIME_FOR: "time for", POWER_ON: "power on", INITIALISE: "initialise", POWER_OFF: "power off",
    RUNNING_LOG: "running log", FOCUS: "focus", LIVE_START: "live start", LIVE_GET: "live get", LIVE_END: "live end",
    PREVIEW: "preview", FINE: "fine scan", EJECT: "eject", CALIBRATE: "calibrate", TAKE_FILM: "take film", SET_FRAME: "set frame",
    UPLOAD: "upload", FIRMWARE_WANTED: "firmware wanted", MODE: "mode", CARRIER_FEED: "carrier feed", CARRIER_ON: "carrier on",
    STATE: "state", PREVIEW_DONE: "preview done", STRIP_END: "strip end", MESSAGE_SHOW: "message", MESSAGE_CLEAR: "message cleared",
    ENGINE_STOP: "engine stop", ENGINE_START: "engine start", LOG_NOTICE: "log notice",
    MEASURE_LEDS: "measure LEDs", MEASURE_DRAIN: "measure drain", SET_LEDS: "set LED currents", READ_LEDS: "read LED currents",
    MAINTENANCE_MODE: "maintenance mode", FRAMES_BEGIN: "sensor frames begin", FRAME_GET: "sensor frame", FRAMES_END: "sensor frames end",
    MEASURE_GREY: "measure grey pixels", MEASURE_OFFSET: "measure offset", MEASURE_DARK: "measure dark",
}


def reply_to(code: int) -> int:
    return code & 0x3FFF | REPLY


def asked_by(reply: int) -> int:
    """The request a reply is to; 0 for what is no reply."""
    return next((code for code in CODES if not code & 0xC000 and reply_to(code) == reply), 0)


def is_code(code: int, routing: int) -> bool:
    """Whether `code` is RESOLVE or NOTIFY: both are sent as a notice and, between objects, without its mark."""
    return code in (routing, routing & 0x3FFF)


def called(code: int) -> str:
    """A code in words for a log, with the number."""
    if code in CODES:
        return f"{CODES[code]} ({code:#06x})"
    if code & 0xC000 == REPLY:
        asked = next((name for known, name in CODES.items() if reply_to(known) == code and not known & 0xC000), None)
        if asked:
            return f"reply to {asked} ({code:#06x})"
    return f"{code:#06x}"


@dataclass(frozen=True)
class Message:
    sender: int
    to: int
    code: int
    body: bytes = b""

    def pack(self) -> bytes:
        if len(self.body) > BODY_MAX:
            raise ValueError(f"a body of {len(self.body)} bytes")
        return HEAD.pack(self.sender, self.to, self.code, len(self.body)) + self.body + bytes(-len(self.body) % 4)

    @classmethod
    def unpack(cls, data: bytes) -> Message:
        if len(data) < HEAD.size:
            raise ValueError(f"a message of {len(data)} bytes: {data.hex()}")
        sender, to, code, length = HEAD.unpack_from(data)
        if len(data) < HEAD.size + length:
            raise ValueError(f"a body of {length} bytes of which {len(data) - HEAD.size} came: {data[:32].hex()}")
        return cls(sender, to, code, data[HEAD.size:HEAD.size + length])

    def __str__(self) -> str:
        return (f"{OBJECTS.get(self.sender, f'{self.sender:04x}')} -> {OBJECTS.get(self.to, f'{self.to:04x}')}: "
                f"{called(self.code)}, {len(self.body)} bytes")


def pack_objects(*objects: int) -> bytes:
    return struct.pack(f">{len(objects) + 1}H", *objects, 0)


def unpack_objects(body: bytes) -> list[int]:
    """The numbers up to the 0 that ends the list."""
    numbers = [n for n, in struct.iter_unpack(">H", body[:len(body) & ~1])]
    return numbers[:numbers.index(0)] if 0 in numbers else numbers


def pack_time(when: datetime) -> bytes:
    """Twelve bytes: year (u16), month, day, day of the week with Sunday 0, three zeros, hour, minute, second, 0."""
    return struct.pack(">H10B", when.year, when.month, when.day, when.isoweekday() % 7, 0, 0, 0, when.hour, when.minute, when.second, 0)


def unpack_time(data: bytes) -> datetime:
    year, month, day, _, _, _, _, hour, minute, second, _ = struct.unpack(">H10B", data)
    return datetime(year, month, day, hour, minute, second)
