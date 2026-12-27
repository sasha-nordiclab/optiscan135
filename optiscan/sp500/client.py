"""This side of an SP-500's exchange: requests and their replies, blocks, and what the scanner asks for on its own.

The scanner is not a device that only answers. It asks the way to objects, asks the time, offers its files, and gives up
on what it wanted after some seconds, so whenever this side waits for anything it answers those at once (`_arrived`).
Notices and replies nobody waited for are kept in `notices`."""

from __future__ import annotations

import struct
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime

from . import blocks, guard, requests
from . import message as m
from .blocks import Area
from .link import CONTROL, DATA, MESSAGES, Link, LinkError, Timeout
from .message import Message

REPLY_TIME = 5.0
UNDELIVERED_TIME = 6.0   # the scanner looks for an object four times, a second apart, before it says there is none
BLOCK_TIME = 12.0        # the scanner itself gives up on a file after 15 s
LOADING, RUNNING = "waiting to be started", "running"


class Undelivered(LinkError):
    """The scanner has no such object now: the application is not started, or the loader is not there."""


class Client:
    """`now` gives the clock the scanner is told, in local time as Fujifilm's program tells it. `log` takes a line for
    every message; `keep(name, data)` takes the files the scanner offers, and the scanner is told a file is safe only
    after it returned."""

    HOSTED = (m.SCAN_PROGRAM, m.CLOCK, m.HELPER)

    def __init__(self, link: Link, now: Callable[[], datetime] = datetime.now, log: Callable[[str], None] | None = None,
                 keep: Callable[[str, bytes], None] | None = None):
        self.link = link
        self.objects: set[int] = set()     # what the scanner said it has
        self.notices: deque[Message] = deque(maxlen=200)
        self.exchange = 0                  # number of the next exchange about a block
        self._now, self._log, self._keep = now, log or (lambda line: None), keep
        self._steps: set[str] = set()
        self._queue: deque[Message] = deque()

    # ---- sending

    @contextmanager
    def step(self, name: str) -> Iterator[None]:
        """Open one of guard.STEPS for as long as the block lasts."""
        if name not in guard.STEPS:
            raise ValueError(f"no such step: {name}")
        opened = name not in self._steps
        self._steps.add(name)
        try:
            yield
        finally:
            if opened:
                self._steps.discard(name)

    def send(self, message: Message) -> None:
        guard.check(message, self._steps)
        self._log(f"> {message}")
        self.link.send(MESSAGES, message.pack())

    def notify(self, *objects: int) -> None:
        self.send(Message(m.ROUTER, m.OUR_GATEWAY, m.NOTIFY, m.pack_objects(*objects)))

    def resolve(self, *objects: int) -> None:
        self.send(Message(m.ROUTER, m.OUR_GATEWAY, m.RESOLVE, m.pack_objects(*objects)))

    def tell(self, to: int, code: int, body: bytes = b"") -> None:
        """Send what has no reply."""
        self.send(Message(m.SCAN_PROGRAM, to, code, body))

    def request(self, to: int, code: int, body: bytes = b"", seconds: float = REPLY_TIME) -> Message:
        """Send a request and wait for its reply; what else comes in between goes to `notices`."""
        self.tell(to, code, body)
        wanted, until = m.reply_to(code), self.link.clock() + seconds
        while True:
            try:
                got = self.receive(until - self.link.clock())
            except Timeout:
                raise Timeout(f"no reply in {seconds:.0f} s to {m.called(code)}") from None
            if got.code == wanted and got.sender == to:
                return got
            if got.code == m.UNDELIVERED and got.sender == to and len(got.body) >= 6 and struct.unpack_from(">H", got.body, 2)[0] == code:
                raise Undelivered(f"the scanner has no {m.OBJECTS.get(to, f'object {to:04x}')} now")
            self.notices.append(got)

    def ask(self, code: int, body: bytes | None = None, seconds: float = REPLY_TIME) -> bytes:
        """A request to the main object whose reply begins with a status; the reply's body when the status is 0."""
        return requests.check_status(self.request(m.MAIN, code, requests.plain() if body is None else body, seconds))

    # ---- receiving

    def receive(self, seconds: float) -> Message:
        """The next message that is for the caller. Raises Timeout."""
        until = self.link.clock() + seconds
        while True:
            while not self._queue:
                _, body = self.link.receive((MESSAGES,), until - self.link.clock())
                self._arrived(body)
            message = self._queue.popleft()
            if message.code == m.UPLOAD and message.sender == m.MAIN:
                self._take_file(message)
            else:
                return message

    def listen(self, seconds: float) -> int:
        """Answer the scanner for this long; the number of messages kept in `notices`."""
        until, count = self.link.clock() + seconds, 0
        while True:
            try:
                self.notices.append(self.receive(until - self.link.clock()))
            except Timeout:
                return count
            count += 1

    def _arrived(self, data: bytes) -> None:
        """Answer the scanner's own questions, queue the rest."""
        try:
            message = Message.unpack(data)
        except ValueError as e:
            raise LinkError(str(e)) from None
        self._log(f"< {message}")
        if m.is_code(message.code, m.NOTIFY):
            self.objects.update(m.unpack_objects(message.body))
        elif m.is_code(message.code, m.RESOLVE):
            for wanted in m.unpack_objects(message.body):
                if wanted == m.EVERYTHING:
                    self.notify(*self.HOSTED)
                elif wanted in self.HOSTED:
                    self.notify(wanted)
                else:  # silence is the answer of a side that does not have it
                    self._log(f"  the scanner looks for {wanted:04x}, which is not here")
        elif message.to == m.CLOCK and message.code in (m.TIME, m.TIME_FOR):
            asked = message.body[:8].ljust(8, b"\0") if message.code == m.TIME_FOR else b""
            self.send(Message(m.CLOCK, message.sender, m.reply_to(message.code), asked + m.pack_time(self._now())))
        else:
            if message.code == m.FIRMWARE_WANTED:
                self._log("  the carrier asks for a program: not answered, on purpose (guard.py)")
            self._queue.append(message)

    # ---- blocks

    def _block_message(self, channel: int, seconds: float) -> bytes:
        until = self.link.clock() + seconds
        while True:
            came, body = self.link.receive((channel, MESSAGES), until - self.link.clock())
            if came == channel:
                return body
            self._arrived(body)

    def read(self, area: Area, seconds: float = BLOCK_TIME) -> bytes:
        """Fetch every block of an area and let it go. The bytes the scanner set aside, not only those it used, come."""
        whole = []
        for block in range(1, area.blocks + 1):
            number, self.exchange = self.exchange, (self.exchange + 1) & 0xFFFFFFFF
            self.link.send(CONTROL, blocks.read_request(number, area, block))
            data = self._block_message(DATA, seconds)
            self.link.send(CONTROL, blocks.release_request(number, area, block))
            blocks.check_done(self._block_message(CONTROL, REPLY_TIME), number)
            if len(data) != area.size:
                raise blocks.BlockError(f"{len(data)} bytes in a block of {area.size}, tag {area.tag:#010x}")
            self._log(f"  block {block} of {area.blocks}, tag {area.tag:#010x}: {len(data)} bytes")
            whole.append(data[:area.used])
        return b"".join(whole)

    def _take_file(self, message: Message) -> None:
        """A file the scanner offers. The scanner waits for the answer, and with one of failure it ends its start as failed."""
        offered = requests.Upload.unpack(message.body)
        data = self.read(offered.area)
        status = 0
        if self._keep is not None:
            try:
                self._keep(offered.name, data)
            except OSError as e:
                status = 1
                self._log(f"  {offered.name} could not be kept: {e}")
        self.send(Message(m.SCAN_PROGRAM, m.MAIN, m.reply_to(m.UPLOAD), offered.answer(status)))

    # ---- what the scanner is doing, without moving it

    def greet(self, seconds: float = 1.5) -> None:
        """Say who is here and ask who is there. A scanner lists its objects by itself only to the first who comes after it was switched on."""
        self.notify(*self.HOSTED)
        self.resolve(m.EVERYTHING)
        self.listen(seconds)

    def versions(self) -> requests.Versions:
        """What the loader says: whether the application runs, and the versions of the programs in the scanner. Only reads."""
        return requests.Versions.unpack(self.request(m.LOADER, m.VERSIONS, seconds=UNDELIVERED_TIME).body)
