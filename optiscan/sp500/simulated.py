"""A Frontier SP-500 made of code, for the tests and for trying a command without the scanner.

It behaves as the recorded one did (docs/sp500.md) from the switch to the strip given back: it waits in its loader until
the application is started, drops off USB while it starts, names its objects once, asks for the time and gives up on the
carrier without an answer, offers its three files and goes on only when they were taken, warms up, calibrates, takes a strip
in (`insert`), previews and scans its frames, and keeps every picture in its memory until it is let go. It objects
(`Protest`) to whatever a real one would choke on: a message without an answer, an answer to nothing, a block asked for
twice. A request out of turn it refuses with a status, as a real one does. The pictures are made up, and so is what light
does to them. Time is its own: a wait takes none."""

from __future__ import annotations

import heapq
import struct
import time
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
NO_LINK, OUT_OF_TURN, MEMORY_FULL = 0x14B4, 0x3201, 0x3205
MEMORY = 24         # areas held before a scan finds no room; a real one's room is not known
PULSES = 345        # of the carrier's motor from frame to frame
COUNTERS, SET_UP, NUMBER = (1200, 340, 5, 678), date(2006, 4, 3), 0x112233  # of this made-up unit


class Protest(AssertionError):
    pass


REFUSED_IN_MAINTENANCE = (m.CALIBRATE, m.TAKE_FILM, m.PREVIEW, m.FOCUS, m.FINE, m.POWER_OFF, m.RUNNING_LOG)
LEDS, DRAIN = (70, 150, 130, 120, 10, 14, 10), (100, 160)   # made up, as kept in the record; a measurement finds each one higher


def unit_file(counters=COUNTERS, set_up=SET_UP, number=NUMBER) -> bytes:
    """A file of the size and with the places this driver reads; the rest, a real unit's calibration, is zeros."""
    data = bytearray(requests.UNIT_FILE_SIZE)
    struct.pack_into(">I", data, 0, number)
    struct.pack_into(">HBB", data, 0x1C, set_up.year, set_up.month, set_up.day)
    struct.pack_into(">7HHBB", data, 0x24, *LEDS, set_up.year, set_up.month, set_up.day)
    struct.pack_into(">4I", data, 0x1BA4, *counters)
    struct.pack_into(">2HHBB", data, 0x1BB8, *DRAIN, set_up.year, set_up.month, set_up.day)
    return bytes(data)


def flat_shots(scan: requests.Fine) -> list[bytes]:
    """A frame of one tone, 10 bits of density each: infrared, blue, green, red; the light asked for takes its density off."""
    red, green, blue = (max(0, density - round(light * 0.256)) for density, light in zip((400, 500, 600), scan.light, strict=True))
    plane = scan.shot_bytes // 16
    return [b"".join(struct.pack("<I", code * 0x100401) * plane for code in (100, blue, green, red))] * scan.shots


class Paced:
    """A made-up scanner whose time goes `speed` times as fast as that of whoever types: for trying a session. As many `pipes`
    for link.Link as are asked for (`open`): it is found again after it went from USB."""

    def __init__(self, scanner: Scanner, speed: float = 20.0):
        self.scanner, self.speed = scanner, speed

    def open(self) -> tuple[Paced, Callable[[], float]]:
        if self.scanner.gone_until is not None:
            self.scanner.reopen()
        return self, self.scanner.clock

    def write(self, endpoint: int, data: bytes, seconds: float) -> None:
        self.scanner.write(endpoint, data, seconds)

    def read(self, endpoint: int, size: int, seconds: float) -> bytes:
        before = self.scanner.time
        try:
            return self.scanner.read(endpoint, size, seconds)
        finally:
            time.sleep((self.scanner.time - before) / self.speed)


class Scanner:
    """`pipes` for link.Link. `application`: found with its application running, as after another program was there."""

    def __init__(self, application: bool = False):
        self.time = 0.0
        self.application = application
        self.gone_until: float | None = None
        self.carrier_on = self.initialised = False
        self.errors: list[int] = []        # numbers of the messages it showed
        self.told_time: list = []
        self.unit = requests.UnitRecord(COUNTERS, SET_UP, NUMBER)
        self.given: requests.UnitRecord | None = None
        self.memory: dict[int, dict[int, bytes]] = {}  # tag: the blocks not let go yet, by their numbers from 1
        self.power = self.ready = self.calibrated = self.live = self.placed = self.focused = False
        self.previewed = 0                 # frames
        self.film, self.stage = 0, 1       # requests.FILM; State.stage
        self.frames = 0                    # on the strip put in
        self.dense: set[int] = set()       # frames whose preview has a second picture
        self.marks_last = True             # a real one did not with a whole roll
        self.scans: list[requests.Fine] = []
        self.measures: list[int] = []      # the codes of the measurements it made
        self.measure_fails = 0             # the status of the next measurement
        self.masks = True                  # in the carrier
        self.maintenance = 0               # its maintenance mode, as it was entered
        self.frames: tuple | None = None   # what frames straight from the sensor were asked for
        self.table = [*LEDS[:4], *LEDS[:4], *LEDS[4:]]  # the currents its lights flash with: negatives, slides, the live picture
        self.shots: Callable[[requests.Fine], list[bytes]] = flat_shots
        self.left: bytes | None = None     # a block a program that is gone had asked for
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
            if len(data) != HEADER.size or not self._unanswered or self._unanswered[0][0] != (header.channel, header.number, header.length):
                raise Protest(f"an answer to nothing: {header}")
            _, long = self._unanswered.popleft()
            if long is not None:
                if self.stray:
                    self._data.append(self.stray)
                    self.stray = b""
                self._data.append(long)
            return
        if header.kind != INLINE or len(data) != HEADER.size + header.length:
            raise Protest(f"not a message: {header}, {len(data)} bytes")
        if self._unanswered:
            raise Protest(f"messages read and left without an answer: {[about for about, _ in self._unanswered]}")
        if header.number != self._expected[header.channel]:
            raise Protest(f"number {header.number} on channel {header.channel}, expected {self._expected[header.channel]}")
        self._expected[header.channel] = (header.number + 1) & 0xFF
        self._out.append((Header(header.channel, ANSWER, header.number, header.length).pack(), None))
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
            message, about = waiting.popleft()
            if about is not None:
                self._unanswered.append(about)
            return message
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

    def another_program(self) -> None:
        """The program at the other end begins anew and counts its messages from 1; the scanner goes on with its own count. A real one
        took that, 2026-12-27."""
        self._expected = [1, 1, 1, 1]

    def _begin(self) -> None:
        self._out, self._data, self._unanswered = deque(), deque(), deque()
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
        about = (channel, number, len(body))
        if len(body) <= INLINE_MAX:
            self._out.append((Header(channel, INLINE, number, len(body)).pack() + body, (about, None)))
        else:
            self._out.append((Header(channel, ANNOUNCED, number, len(body)).pack(), (about, body)))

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
        if self.left is not None:
            self._put(DATA, self.left)
            self.left = None
        self.say(m.ROUTER, m.GATEWAY, m.NOTIFY, m.pack_objects(*(IN_APPLICATION if self.application else IN_LOADER)))
        self.say(m.CLOCK_CLIENT, m.CLOCK, m.TIME_FOR, struct.pack(">HHI", m.CLOCK_CLIENT, 0x3000, 0))

    def _show(self, number: int, source: int = m.CARRIER) -> None:
        self.errors.append(number)
        self.say(m.MAIN, m.SCAN_PROGRAM, m.MESSAGE_SHOW, struct.pack(">4H", source, m.SCAN_PROGRAM, 0x3400, number))

    def _state(self, carrier: str | None = None) -> None:
        if carrier is None:  # known: what it is, whether film is in it, where the film is
            carrier = f"120110{0x18 if self.placed else 0x14 if self.film else 0x04:02x}{self.film:x}{2 * self.masks}10"
        body = bytearray(0x44)
        struct.pack_into(">HH", body, 0, m.MAIN, m.SCAN_PROGRAM)
        body[8:14] = bytes.fromhex(carrier)
        struct.pack_into(">H", body, 0x28, self.ready)
        struct.pack_into(">II", body, 0x38, self.stage, 2 if self.calibrated else 0)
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
            if self.maintenance and code in REFUSED_IN_MAINTENANCE:
                self._status(message, 1)  # the main object does nothing of it in the mode
                return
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

    def _refuse(self, message: Message, number: int = OUT_OF_TURN) -> None:
        self._status(message, 1)
        self._show(number, m.MAIN)

    def _power_on(self, message: Message) -> None:
        if self.power:
            self._refuse(message)
            return
        self.power = True
        self.say(m.CARRIER, m.CLOCK, m.TIME, undelivered=lambda: self._show(NO_LINK))
        self._after(5.5, lambda: self._reply(message, struct.pack(">HHII", m.MAIN, m.SCAN_PROGRAM, 0, NUMBER) + bytes(64)))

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
            self._state()
            self._status(message)
        self._after(25.0, next_file)

    def _offer(self, name: str, data: bytes, taken: Callable[[], None], failed: Callable[[], None]) -> None:
        tag = self._store([data])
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

        def warm():
            self.ready = True
            self._state()
        self._after(130.0, warm)

    def _engine_stop(self, message: Message) -> None:
        self.ready = False

    def _calibrate(self, message: Message) -> None:
        if not self.ready or self.film:
            self._refuse(message)
            return

        def done():
            self.calibrated = True
            self._state()
            self._status(message)
        self._after(44.5, done)

    def _measure(self, message: Message) -> None:
        """Handed on to the engine, whose reply comes back by the main object: the engine and who asked, a status and the numbers
        in two bytes each. That the engine refuses without a warm light or with film inside is this simulation's guess. The drain
        voltage with the masks in goes as on a scanner, twice, 2026-12-28: after 21 s the engine's message f4b5 and status ffff;
        that it is found with the masks out is Fujifilm's word, not seen."""
        if message.body != requests.measure(message.code):
            raise Protest(f"a measurement not asked for as Fujifilm's program does: {message}")
        kept = {m.MEASURE_LEDS: LEDS, m.MEASURE_DRAIN: DRAIN, m.MEASURE_OFFSET: (63,), m.MEASURE_DARK: (-1,), m.MEASURE_GREY: (-1,)}[message.code]
        refused = message.code == m.MEASURE_DRAIN and self.masks and self.ready and not self.film and not self.measure_fails
        status = 0xFFFF if refused else self.measure_fails or int(not self.ready or bool(self.film))
        found = [0] * len(kept) if status else [value + 1 for value in kept]

        def done():
            self.measures.append(message.code)
            if not status and message.code == m.MEASURE_LEDS:
                self.table = [*LEDS[:4], *LEDS[:4], *LEDS[4:]]  # the engine has its board read the kept ones again
            if refused:
                self.table[2] = 87  # the search set the blue by itself and does not put it back when it fails
                self._show(0xF4B5, m.ENGINE)
            answer = struct.pack(f">{3 + len(found)}H", m.ENGINE, m.SCAN_PROGRAM, status, *found) + bytes(2 * (len(found) == 2))
            if not status and message.code == m.MEASURE_GREY:  # the list goes up as a file before the reply
                self.table = [*LEDS[:4], *LEDS[:4], *LEDS[4:]]
                listed = struct.pack(">4x6H", 10, 20, 30, 40, 50, 60).ljust(4 + 4 * 500, b"\xff") + struct.pack(">2H", 7, 8).ljust(4 * 600, b"\xff")
                self._offer(requests.GREY_FILE, listed, lambda: self._reply(message, answer), lambda: self._reply(message, answer[:4] + b"\xff\xff\0\0"))
                return
            self._reply(message, answer)
        self._after(21.0 if refused else 0.1 if status else 21.6 if len(kept) > 1 else 3.0, done)  # as the LEDs' took on a scanner

    def _maintenance(self, message: Message) -> None:
        """Taken while it is on with no film taken in; the reply goes to the scanning program whoever asked."""
        wanted, = struct.unpack(">I", message.body[4:])
        if not self.power or self.film:
            self._refuse(message)
            return
        if not wanted:
            self.frames = None
        self.maintenance = wanted
        self._after(0.3, lambda: self._status(message))

    def _to_maintenance(self, message: Message, status: int, more: bytes = b"") -> None:
        """A reply about frames: to Fujifilm's maintenance program, whoever asked. With nobody there it is dropped."""
        self.say(m.MAIN, m.MAINTENANCE_PROGRAM, m.reply_to(message.code), struct.pack(">HHI", m.MAIN, m.MAINTENANCE_PROGRAM, status) + more)

    def _frames_begin(self, message: Message) -> None:
        words = struct.unpack(">14I", message.body[4:])
        if not self.maintenance or not self.initialised or self.frames is not None:
            self._to_maintenance(message, 1)
            return
        self.frames = words
        self._after(1.0, lambda: self._to_maintenance(message, 0))

    def _frame_get(self, message: Message) -> None:
        """One plane: three samples of ten bits in a word, signed without the density table. The level here is the current
        of the light times the time, so that what `currents` sets shows."""
        if self.frames is None:
            self._to_maintenance(message, 1)
            return
        lines, which, ms, light = self.frames[4], self.frames[5], self.frames[11], self.frames[13]
        table = {1: self.table[:4], 2: self.table[4:8], 3: [*self.table[8:], 0]}[which]
        current = sum(table) if light == 7 else table[4 - light]
        level = min(500, current * ms // 20)
        line = struct.pack(">I", level | level << 10 | level << 20) * (self.frames[3] // 3)
        self._to_maintenance(message, 0, self._area([line * lines]))

    def _frames_end(self, message: Message) -> None:
        self.frames = None
        self._to_maintenance(message, 0)

    def _read_leds(self, message: Message) -> None:
        """The board's table, each set from its last light to its first, and no status."""
        if message.body != requests.measure(message.code):
            raise Protest(f"the table asked for with more than who asks and the engine: {message}")
        if not self.initialised:
            self._refuse(message)
            return
        t = self.table
        self._reply(message, struct.pack(">14H", m.ENGINE, m.SCAN_PROGRAM, *t[3::-1], *t[7:3:-1], *t[10:7:-1], 0))

    def _set_leds(self, message: Message) -> None:
        """Words that are not all ones go into the table; no value is checked. Before initialising the real one says nothing at
        all, by its program; here that is a refusal."""
        if len(message.body) != 28 or message.body[:4] != struct.pack(">2H", m.SCAN_PROGRAM, m.ENGINE):
            raise Protest(f"currents not as who asks, the engine and twelve words: {message}")
        if not self.initialised:
            self._refuse(message)
            return
        for at, word in enumerate(struct.unpack(">11H", message.body[4:26])):
            if word != 0xFFFF:
                self.table[at] = word
        self._after(0.1, lambda: self._reply(message, struct.pack(">4H", m.ENGINE, m.SCAN_PROGRAM, 0, 0)))

    def _power_off(self, message: Message) -> None:
        self.power = self.carrier_on = self.initialised = self.ready = self.calibrated = False
        self._status(message)

    # ---- a strip

    def insert(self, frames: int = 6) -> None:
        """Somebody puts a strip into the carrier."""
        if self.film:
            raise Protest("there is a strip in it")
        self.frames = frames
        for seconds, film in ((0.1, 1), (0.9, 3)):
            self._after(seconds, lambda film=film: self._film(film))

    def _film(self, film: int) -> None:
        self.film = film
        self._state()

    def _store(self, data: list[bytes]) -> int:
        self._tag += 1
        self.memory[self._tag] = dict(enumerate(data, 1))
        return self._tag

    def _area(self, data: list[bytes], used: int | None = None, words: tuple = (0, 0, 0)) -> bytes:
        return struct.pack(">4I3i", self._store(data), len(data), len(data[0]), used or len(data[0]), *words)

    def _live_start(self, message: Message) -> None:
        if self.film != 3 or not self.calibrated:
            self._refuse(message)
            return
        self.live = True
        self._status(message)

    def _live_get(self, message: Message) -> None:
        if not self.live:
            self._refuse(message)
        elif self.film < 5:  # none yet
            self._reply(message, struct.pack(">HHI", m.MAIN, m.SCAN_PROGRAM, 1) + bytes(28))
        else:
            width, height = requests.LIVE_SIZE
            self._reply(message, struct.pack(">HHI", m.MAIN, m.SCAN_PROGRAM, 0) + self._area([bytes(-(-width * height // 16) * 16)], width * height))

    def _live_end(self, message: Message) -> None:
        self.live = False
        self._status(message)

    def _take_film(self, message: Message) -> None:
        if self.film != 3:
            self._refuse(message)
            return

        def taken():
            self.stage = 2
            self._film(5)
            self._reply(message, struct.pack(">HH6I", m.MAIN, m.SCAN_PROGRAM, 0, 0, 1, 0, 0, 0))
        self._after(0.3, taken)

    def _set_frame(self, message: Message) -> None:
        if self.film != 5:
            self._refuse(message)
            return
        self.placed = True
        self._film(7)
        self._reply(message, struct.pack(">HH4I", m.MAIN, m.SCAN_PROGRAM, 0, 1, 1, 77))

    def _preview(self, message: Message) -> None:
        if not self.placed or self.live:
            self._refuse(message)
            return
        width, height = requests.PREVIEW_SIZE

        def frame(number):
            if len(self.memory) >= MEMORY:
                self._refuse(message, MEMORY_FULL)
                return
            pixel = struct.pack("<3H", 151, 241, 336)
            body = bytearray(0x188)
            struct.pack_into(">HH3I", body, 0, m.MAIN, m.SCAN_PROGRAM, 0, 1, number)
            for at in (0x10, 0x2C) if number in self.dense else (0x10,):
                body[at:at + 28] = self._area([pixel * (width * height)], words=(496, 299, -2))
            struct.pack_into(">I", body, 0x16C, 2 if number in self.dense else 0)
            struct.pack_into(">IH", body, 0x180, self.marks_last and number == self.frames, 1647 + PULSES * (number - 1))
            self.previewed = number
            self.say(m.MAIN, m.SCAN_PROGRAM, m.PREVIEW_DONE, bytes(body))
            if number < self.frames:
                self._after(0.6, lambda: frame(number + 1))
                return
            self.stage = 3
            self._state()
            self.say(m.MAIN, m.SCAN_PROGRAM, m.STRIP_END, struct.pack(">HHHH", m.MAIN, m.SCAN_PROGRAM, 0x8E7D, 2))
            self._reply(message, struct.pack(">HH4I", m.MAIN, m.SCAN_PROGRAM, 0, 22793, 77, 77))
        self._after(0.4, lambda: frame(1))

    def _focus(self, message: Message) -> None:
        if not self.previewed or struct.unpack_from(">I", message.body, 16)[0] > self.previewed:
            self._refuse(message)
            return
        self.focused = True
        self._film(9)
        self._after(3.0, lambda: self._reply(message, struct.pack(">HHII", m.MAIN, m.SCAN_PROGRAM, 0, 0xFD)))

    def _fine(self, message: Message) -> None:
        try:
            scan = requests.Fine.unpack(message.body)
        except ValueError as e:
            raise Protest(str(e)) from None
        if not self.previewed or self.stage != 3 or scan.frame > self.previewed:
            self._refuse(message)
            return
        self._after(2.0 * scan.shots, lambda: self._scanned(message, scan))

    def _scanned(self, message: Message, scan: requests.Fine) -> None:
        if len(self.memory) + 2 > MEMORY:
            self._refuse(message, MEMORY_FULL)
            return
        self.film = 9
        self.scans.append(scan)
        width, height = scan.window[2:]
        small = -(-width // 8 * (height // 4) * 6 // 4) * 4
        light = tuple(light - 97 for light in reversed(scan.light))
        self._reply(message, struct.pack(">HH3I", m.MAIN, m.SCAN_PROGRAM, 0, 0, scan.frame) + self._area([bytes(small)])
                    + self._area(self.shots(scan), words=light) + bytes(4))

    def _eject(self, message: Message) -> None:
        if self.film:
            self._film(11)

            def out():
                self.stage, self.placed, self.previewed, self.focused = 1, False, 0, False
                self._film(0)
            self._after(6.0, out)
        self._status(message)

    _HANDLERS: ClassVar = {
        m.VERSIONS: _versions, m.START_APPLICATION: _start, m.POWER_ON: _power_on, m.CARRIER_ON: _carrier_on,
        m.CARRIER_FEED: _carrier_feed, m.MODE: _status, m.INITIALISE: _initialise, m.reply_to(m.UPLOAD): _file_taken,
        m.ENGINE_START: _engine_start, m.ENGINE_STOP: _engine_stop, m.CALIBRATE: _calibrate, m.POWER_OFF: _power_off,
        m.MEASURE_LEDS: _measure, m.MEASURE_DRAIN: _measure, m.SET_LEDS: _set_leds, m.READ_LEDS: _read_leds, m.MAINTENANCE_MODE: _maintenance,
        m.FRAMES_BEGIN: _frames_begin, m.FRAME_GET: _frame_get, m.FRAMES_END: _frames_end,
        m.MEASURE_OFFSET: _measure, m.MEASURE_DARK: _measure, m.MEASURE_GREY: _measure,
        m.LIVE_START: _live_start, m.LIVE_GET: _live_get, m.LIVE_END: _live_end, m.TAKE_FILM: _take_film, m.SET_FRAME: _set_frame,
        m.PREVIEW: _preview, m.FOCUS: _focus, m.FINE: _fine, m.EJECT: _eject,
    }

    def _control(self, words: tuple[int, ...]) -> None:
        kind, number, _, length, tag = words[:5]
        if len(words) != 4 + length // 4 or tag not in self.memory:
            raise Protest(f"not a request about a block here: {words}")
        if kind == 4:
            block = self.memory[tag].get(words[7])
            if block is None or words[5] > len(block):
                raise Protest(f"more than the block holds, or no such block: {words}")
            self._put(DATA, block)
        elif kind == 6:
            if self.memory[tag].pop(words[6], None) is None:
                raise Protest(f"let go twice: {words}")
            if not self.memory[tag]:
                del self.memory[tag]
            self._put(CONTROL, struct.pack(">5I", 5, number, 0, 4, 2))
        else:
            raise Protest(f"a request of kind {kind}")
