"""A Frontier SP-500 made of code, for the tests and for trying a command without the scanner.

It behaves as the recorded one did (docs/sp500.md) from the switch to the end of INITIALISE: it waits in its loader until
the application is started, drops off USB while it starts, names its objects once, asks for the time and gives up on the
carrier without an answer, offers its three files and goes on only when they were taken. What a strip does is not here
yet. It objects (`Protest`) to whatever a real one would choke on: a message without an answer, an answer to nothing, a
request out of turn, a block asked for twice. Time is its own: a wait takes none."""

from __future__ import annotations

import heapq
import struct
from collections import deque
from collections.abc import Callable
from datetime import date
from typing import ClassVar

from . import message as m
from . import requests
from .link import (
    ANNOUNCED,
    ANSWER,
    CONTROL,
    DATA,
    DATA_IN,
    HEADER,
    INLINE,
    INLINE_MAX,
    MESSAGE_IN,
    MESSAGE_OUT,
    MESSAGES,
    Disconnected,
    Header,
    Timeout,
)
from .message import Message

IN_LOADER = (0x3020, m.CLOCK_CLIENT, 0x3305, 0x3032, 0x3012, 0x3013, 0x3014, m.LOADER_START, m.LOADER, 0x3040, m.LOGGER)
IN_APPLICATION = IN_LOADER + (m.MAIN, 0x3202, m.ENGINE, 0x3302, 0x3303, 0x3304, m.CARRIER, 0x3402)
RESTART = 5.0       # seconds off USB
TRIES, BETWEEN = 4, 1.01
FILE_TIME = 15.0
NO_LINK = 0x14B4
COUNTERS, SET_UP = (1200, 340, 5, 678), date(2006, 4, 3)  # of this made-up unit


class Protest(AssertionError):
    pass


def unit_file(counters=COUNTERS, set_up=SET_UP) -> bytes:
    """A file of the size and with the two places this driver reads; the rest, a real unit's calibration, is zeros."""
    data = bytearray(requests.UNIT_FILE_SIZE)
    struct.pack_into(">HBB", data, 0x1C, set_up.year, set_up.month, set_up.day)
    struct.pack_into(">4I", data, 0x1BA4, *counters)
    return bytes(data)


class Scanner:
    """`pipes` for link.Link. `application`: found with its application running, as after another program was there."""

    def __init__(self, application: bool = False):
        self.time = 0.0
        self.application = application
        self.gone_until: float | None = None
        self.carrier_on = self.initialised = False
        self.errors: list[int] = []        # numbers of the messages it showed
        self.told_time: list = []
        self.unit = requests.UnitRecord(COUNTERS, SET_UP)
        self.given: requests.UnitRecord | None = None
        self.memory: dict[int, bytes] = {}  # tag: a block not let go yet
        self.stray = b""                   # to come before the next long message
        self._tag = 0x01000000
        self._begin()
        self._later: list = []
        self._order = 0
        self._after(0.0, self._announce)

    def clock(self) -> float:
        return self.time

    # ---- the pipes

    def write(self, endpoint: int, data: bytes, seconds: float) -> None:
        self._present()
        if endpoint != MESSAGE_OUT:
            raise Protest(f"written to endpoint {endpoint:#04x}")
        header = Header.unpack(data)
        if header.kind == ANSWER:
            if len(data) != HEADER.size or not self._unanswered or self._unanswered.popleft() != (header.channel, header.number, header.length):
                raise Protest(f"an answer to nothing: {header}")
            if self._long:
                self._data.append(self._long.popleft())
            return
        if header.kind != INLINE or len(data) != HEADER.size + header.length:
            raise Protest(f"not a message: {header}, {len(data)} bytes")
        if self._unanswered:
            raise Protest(f"messages left without an answer: {list(self._unanswered)}")
        if header.number != self._expected[header.channel]:
            raise Protest(f"number {header.number} on channel {header.channel}, expected {self._expected[header.channel]}")
        self._expected[header.channel] = (header.number + 1) & 0xFF
        self._out.append(Header(header.channel, ANSWER, header.number, header.length).pack())
        body = data[HEADER.size:]
        if header.channel == MESSAGES:
            self._message(Message.unpack(body))
        elif header.channel == CONTROL:
            self._control(struct.unpack(f">{len(body) // 4}I", body))
        else:
            raise Protest(f"a message on channel {header.channel}")

    def read(self, endpoint: int, size: int, seconds: float) -> bytes:
        self._present()
        waiting = {MESSAGE_IN: self._out, DATA_IN: self._data}[endpoint]
        until = self.time + seconds
        while not waiting:
            if not self._later or self._later[0][0] > until:
                self.time = until
                raise Timeout("nothing")
            when, _, what = heapq.heappop(self._later)
            self.time = max(self.time, when)
            what()
            self._present()
        if endpoint == MESSAGE_IN:
            return waiting.popleft()
        data = waiting.popleft()
        if len(data) > size:
            waiting.appendleft(data[size:])
        return data[:size]

    def reopen(self) -> None:
        """What a program does after the scanner dropped off USB: wait, and find it again."""
        if self.gone_until is None:
            raise Protest("it is not gone")
        self.time = max(self.time, self.gone_until)
        self.gone_until = None
        self._begin()
        self._after(0.0, self._announce)

    def _present(self) -> None:
        if self.gone_until is not None:
            raise Disconnected("the scanner is gone from USB")

    def _begin(self) -> None:
        self._out, self._data, self._long, self._unanswered = deque(), deque(), deque(), deque()
        self._number, self._expected = [1, 1, 1, 1], [1, 1, 1, 1]
        self._ways: set[int] = set()
        self._held: dict[int, list[tuple[Message, Callable[[], None] | None]]] = {}
        self._file: tuple[str, Callable[[], None]] | None = None

    def _after(self, seconds: float, what: Callable[[], None]) -> None:
        self._order += 1
        heapq.heappush(self._later, (self.time + seconds, self._order, what))

    # ---- saying

    def _put(self, channel: int, body: bytes) -> None:
        number = self._number[channel]
        self._number[channel] = (number + 1) & 0xFF
        self._unanswered.append((channel, number, len(body)))
        if len(body) <= INLINE_MAX:
            self._out.append(Header(channel, INLINE, number, len(body)).pack() + body)
            return
        self._out.append(Header(channel, ANNOUNCED, number, len(body)).pack())
        if self.stray:
            self._data.append(self.stray)
            self.stray = b""
        self._long.append(body)

    def say(self, sender: int, to: int, code: int, body: bytes = b"", undelivered: Callable[[], None] | None = None) -> None:
        """Send a message, asking the way to its object first when nobody has told it."""
        message = Message(sender, to, code, body)
        if to == m.GATEWAY or to in self._ways:
            self._put(MESSAGES, message.pack())
            return
        first = to not in self._held
        self._held.setdefault(to, []).append((message, undelivered))
        if first:
            self._look_for(to, TRIES)

    def _look_for(self, wanted: int, tries: int) -> None:
        if wanted not in self._held:
            return
        if tries:
            self.say(m.ROUTER, m.GATEWAY, m.RESOLVE, m.pack_objects(wanted))
            self._after(BETWEEN, lambda: self._look_for(wanted, tries - 1))
            return
        for _, undelivered in self._held.pop(wanted):
            if undelivered is not None:
                undelivered()

    def _reply(self, to: Message, body: bytes) -> None:
        self.say(to.to, to.sender, m.reply_to(to.code), body)

    def _announce(self) -> None:
        self.say(m.ROUTER, m.GATEWAY, m.NOTIFY, m.pack_objects(*(IN_APPLICATION if self.application else IN_LOADER)))
        self.say(m.CLOCK_CLIENT, m.CLOCK, m.TIME_FOR, struct.pack(">HHI", m.CLOCK_CLIENT, 0x3000, 0))

    def _show(self, number: int) -> None:
        self.errors.append(number)
        self.say(m.MAIN, m.SCAN_PROGRAM, m.MESSAGE_SHOW, struct.pack(">4H", m.CARRIER, m.SCAN_PROGRAM, 0x3400, number))

    def _state(self, carrier: str, ready: int = 0) -> None:
        body = bytearray(0x44)
        struct.pack_into(">HH", body, 0, m.MAIN, m.SCAN_PROGRAM)
        body[8:14] = bytes.fromhex(carrier)
        struct.pack_into(">H", body, 0x28, ready)
        struct.pack_into(">I", body, 0x38, 1)
        self.say(m.MAIN, m.SCAN_PROGRAM, m.STATE, bytes(body))

    # ---- hearing

    def _message(self, message: Message) -> None:
        code, body = message.code, message.body
        if code == m.NOTIFY:
            for known in m.unpack_objects(body):
                self._ways.add(known)
                for held, _ in self._held.pop(known, []):
                    self._put(MESSAGES, held.pack())
        elif code == m.RESOLVE:
            mine = IN_APPLICATION if self.application else IN_LOADER
            for wanted in m.unpack_objects(body):
                if wanted == m.EVERYTHING or wanted in mine:
                    self.say(m.ROUTER, m.GATEWAY, m.NOTIFY, m.pack_objects(*(mine if wanted == m.EVERYTHING else (wanted,))))
        elif message.sender == m.CLOCK:
            self.told_time.append(m.unpack_time(body[-12:]))
        elif message.to not in (IN_APPLICATION if self.application else IN_LOADER):
            missing = struct.pack(">3H", m.ROUTER, code, 1)
            self._after(TRIES * BETWEEN, lambda: self.say(message.to, message.sender, m.UNDELIVERED, missing))
        else:
            handler = self._HANDLERS.get(code)
            if handler is None:
                raise Protest(f"nothing is known to happen on {message}")
            handler(self, message)

    def _versions(self, message: Message) -> None:
        texts = (b"000000012006/01/20 10:57:02", b"Luke SST2 2006/01/20 14:46:44", b"H8S060113222335")
        self._reply(message, struct.pack(">I32s32s32s", self.application, *texts))

    def _start(self, message: Message) -> None:
        if self.application:
            raise Protest("the application runs already")
        self._reply(message, b"")
        self._after(0.7, self._drop)

    def _drop(self) -> None:
        self.application, self.gone_until = True, self.time + RESTART
        self._later.clear()

    def _status(self, message: Message, status: int = 0) -> None:
        self._reply(message, struct.pack(">HHI", m.MAIN, m.SCAN_PROGRAM, status))

    def _power_on(self, message: Message) -> None:
        self.say(m.CARRIER, m.CLOCK, m.TIME, undelivered=lambda: self._show(NO_LINK))
        self._after(5.5, lambda: self._reply(message, struct.pack(">HHI", m.MAIN, m.SCAN_PROGRAM, 0) + bytes(68)))

    def _carrier_on(self, message: Message) -> None:
        if any(message.body[4:]):
            raise Protest("a table of versions: the carrier would ask for its program")
        self.carrier_on = True
        self._after(2.0, lambda: self._state("024110000020"))
        self._after(2.1, lambda: self._reply(message, struct.pack(">HHI", m.CARRIER, m.SCAN_PROGRAM, 0) + bytes(12)))

    def _carrier_feed(self, message: Message) -> None:
        self._reply(message, struct.pack(">HHI", m.CARRIER, m.SCAN_PROGRAM, 0) + bytes(16))

    def _initialise(self, message: Message) -> None:
        if not self.carrier_on:
            raise Protest("initialised before the carrier was on")
        body = message.body
        year, month, day = struct.unpack_from(">HBB", body, 0x20)
        self.given = requests.UnitRecord(struct.unpack_from(">4I", body, 12), date(year, month, day))
        files = deque([("CyA00000000Aj.dat", b"Aj" + bytes(386)), ("CyA00000000Err.dat", b"Err" + bytes(2269)),
                       (requests.UNIT_FILE, unit_file(self.unit.counters, self.unit.set_up))])

        def next_file():
            if files:
                self._offer(*files.popleft(), next_file, lambda: self._status(message, 1))
                return
            self.initialised = True
            self._state("120110040210")
            self._status(message)
        self._after(25.0, next_file)

    def _offer(self, name: str, data: bytes, taken: Callable[[], None], failed: Callable[[], None]) -> None:
        self._tag += 1
        tag = self._tag
        self.memory[tag] = data
        self._file = (name, taken)
        self.say(m.MAIN, m.SCAN_PROGRAM, m.UPLOAD, struct.pack(">HH32s6I", m.MAIN, m.SCAN_PROGRAM, name.encode(), tag, len(data), len(data), 1, 0, 0))

        def too_late():
            if self._file is not None and self._file[0] == name:
                self._file = None
                self._show(0x3210)
                failed()
        self._after(FILE_TIME, too_late)

    def _file_taken(self, message: Message) -> None:
        status, name, _ = struct.unpack_from(">I32sI", message.body, 4)
        if self._file is None or name.rstrip(b"\0").decode() != self._file[0]:
            raise Protest(f"an answer about a file not offered: {name}")
        taken, self._file = self._file[1], None
        if status:
            self._show(0x3210)
        else:
            taken()

    def _engine_start(self, message: Message) -> None:
        if not self.initialised:
            raise Protest("the light asked for before the scanner was initialised")
        self._after(130.0, lambda: self._state("120110040210", ready=1))

    _HANDLERS: ClassVar = {
        m.VERSIONS: _versions, m.START_APPLICATION: _start, m.POWER_ON: _power_on, m.CARRIER_ON: _carrier_on,
        m.CARRIER_FEED: _carrier_feed, m.MODE: _status, m.INITIALISE: _initialise, m.reply_to(m.UPLOAD): _file_taken,
        m.ENGINE_START: _engine_start,
    }

    def _control(self, words: tuple[int, ...]) -> None:
        kind, number, _, length, tag = words[:5]
        if len(words) != 4 + length // 4 or tag not in self.memory:
            raise Protest(f"not a request about a block here: {words}")
        if kind == 4:
            if words[5] > len(self.memory[tag]) or words[7] != 1:
                raise Protest(f"more than the block holds: {words}")
            self._put(DATA, self.memory[tag])
        elif kind == 6:
            del self.memory[tag]
            self._put(CONTROL, struct.pack(">5I", 5, number, 0, 4, 2))
        else:
            raise Protest(f"a request of kind {kind}")
