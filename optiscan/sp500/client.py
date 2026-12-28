"""This side of an SP-500's exchange: requests and their replies, blocks, and what the scanner asks for on its own.

The scanner is not a device that only answers. It asks the way to objects, asks the time, offers its files, and gives up
on what it wanted after some seconds, so whenever this side waits for anything it answers those at once (`_arrived`).
Notices and replies nobody waited for are kept in `notices`. Between the caller's requests nobody would answer, so a session
runs inside `attended()`, where a thread does it."""

from __future__ import annotations

import struct
import threading
from collections import deque
from collections.abc import Callable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from datetime import datetime

from . import blocks, guard, requests
from . import message as m
from .blocks import Area
from .link import CONTROL, DATA, MESSAGES, Disconnected, Link, LinkError, Timeout
from .message import Message

REPLY_TIME = 5.0
UNDELIVERED_TIME = 6.0   # the scanner looks for an object four times, a second apart, before it says there is none
BLOCK_TIME = 12.0        # the scanner itself gives up on a file after 15 s
FINE_TIME = 300.0        # sp500-native's; four shots took 15 s
ATTEND = 0.05            # the longest a request waits for the thread of `attended`
LOADING, RUNNING = "waiting to be started", "running"


class Undelivered(LinkError):
    """The scanner has no such object now: the application is not started, or the loader is not there."""


@dataclass(frozen=True)
class FineScan:
    """A frame as it came: the shots packed as the sensor gave them (optiscan/picture/honeycomb.py), the small picture that comes with
    them, and the light the scanner says it used, in the order red, green, blue."""
    scan: requests.Fine
    shots: list[bytes]
    small: bytes
    light: tuple[int, int, int]


class Client:
    """`now` gives the clock the scanner is told, in local time as Fujifilm's program tells it. `log` takes a line for
    every message; `keep(name, data)` takes the files the scanner offers, and the scanner is told a file is safe only
    after it returned: without `keep` it is told that the file was not taken.
    `heard` is given every message for the caller as it comes, in whichever thread takes it."""

    HOSTED = (m.SCAN_PROGRAM, m.CLOCK)

    def __init__(self, link: Link, now: Callable[[], datetime] = datetime.now, log: Callable[[str], None] | None = None,
                 keep: Callable[[str, bytes], None] | None = None, heard: Callable[[Message], None] | None = None):
        self.link = link
        self.objects: set[int] = set()     # what the scanner said it has
        self.notices: deque[Message] = deque(maxlen=200)
        self.exchange = 0                  # number of the next exchange about a block
        self._now, self._log, self._keep, self._heard = now, log or (lambda line: None), keep, heard or (lambda message: None)
        self._steps: set[str] = set()
        self._queue: deque[Message] = deque()
        self._offered: deque[Message] = deque()             # files to be fetched
        self._open: set[tuple[int, int]] = set()            # requests whose reply did not come in time
        self._lock = threading.RLock()     # the pipes and all of the above belong to one thread at a time
        self._callers = 0                  # threads that wait for the lock or hold it, without that of `attended`
        self._free = threading.Condition()
        self._fault: Exception | None = None                # what ended the thread of `attended`

    @contextmanager
    def _mine(self) -> Iterator[None]:
        """The exchange for this thread alone. The one of `attended` steps back at once."""
        with self._free:
            self._callers += 1
        try:
            with self._lock:
                if self._fault is not None:
                    raise self._fault
                yield
        finally:
            with self._free:
                self._callers -= 1
                self._free.notify_all()

    @contextmanager
    def attended(self) -> Iterator[None]:
        """Answer the scanner also while the caller does something else: it asks the time when it likes, and four seconds
        without an answer cost it the carrier."""
        ending = threading.Event()

        def attend():
            while not ending.is_set():
                with self._free:
                    self._free.wait_for(lambda: not self._callers or ending.is_set())
                try:
                    with self._lock:
                        self._pump(ATTEND)
                except Timeout:
                    pass
                except Exception as e:  # noqa: BLE001 whatever it is, the next request of the caller has to hear of it
                    self._log(f"  the exchange ended: {e}")
                    self._fault = e
                    return

        thread = threading.Thread(target=attend, name="sp500", daemon=True)
        thread.start()
        try:
            yield
        finally:
            ending.set()
            with self._free:
                self._free.notify_all()
            thread.join()

    def aside(self, what: Callable[[], None]) -> None:
        """Do something with the pipes while nobody else is at them."""
        with self._mine():
            what()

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
        with self._mine():
            self._say(message)

    def _say(self, message: Message) -> None:
        guard.check(message, self._steps)
        self._log(f"> {message}")
        self.link.send(MESSAGES, message.pack())

    def host(self, wanted: int) -> None:
        """Tell the scanner that one more object is on this side, and answer for it from now on."""
        if wanted not in self.HOSTED:
            self.HOSTED = (*self.HOSTED, wanted)  # this client's own, not the class's
            self.notify(wanted)

    def notify(self, *objects: int) -> None:
        self.send(Message(m.ROUTER, m.OUR_GATEWAY, m.NOTIFY, m.pack_objects(*objects)))

    def resolve(self, *objects: int) -> None:
        self.send(Message(m.ROUTER, m.OUR_GATEWAY, m.RESOLVE, m.pack_objects(*objects)))

    def tell(self, to: int, code: int, body: bytes = b"") -> None:
        """Send what has no reply."""
        self.send(Message(m.SCAN_PROGRAM, to, code, body))

    def request(self, to: int, code: int, body: bytes = b"", seconds: float = REPLY_TIME) -> Message:
        """Send a request and wait for its reply; what else comes in between goes to `notices`.

        A reply does not say which request it is to. So one that did not come in time is not asked for again by sending
        the same request: the first may still be moving the film, and its late reply would pass for the second's. The code
        is refused until that reply has come (`listen`)."""
        with self._mine():
            self.notices.extend(self._queue)
            self._queue.clear()
            if (to, code) in self._open:
                raise LinkError(f"{m.called(code)} was sent before and has no reply yet: it is not sent twice")
            self.tell(to, code, body)
            wanted, until = m.reply_to(code), self.link.clock() + seconds
            while True:
                try:
                    got = self.receive(until - self.link.clock())
                except Timeout:
                    self._open.add((to, code))
                    raise Timeout(f"no reply in {seconds:.0f} s to {m.called(code)}") from None
                except KeyboardInterrupt:
                    self._open.add((to, code))
                    raise
                if got.code == wanted and got.sender == to:
                    return got
                if got.code == m.UNDELIVERED and got.sender == to and len(got.body) >= 6 and struct.unpack_from(">H", got.body, 2)[0] == code:
                    raise Undelivered(f"the scanner has no {m.OBJECTS.get(to, f'object {to:04x}')} now")
                self.notices.append(got)

    def ask(self, code: int, body: bytes | None = None, seconds: float = REPLY_TIME) -> bytes:
        """A request to the main object whose reply begins with a status; the reply's body when the status is 0."""
        return requests.check_status(self.request(m.MAIN, code, requests.plain() if body is None else body, seconds))

    def ask_carrier(self, code: int, body: bytes, seconds: float = REPLY_TIME) -> requests.Carrier:
        """CARRIER_ON or CARRIER_FEED: the reply is what the carrier says of itself, and one that is still starting or has lost
        its link is no failure of the request."""
        return requests.Carrier.unpack(self.request(m.MAIN, code, body, seconds).body)

    # ---- receiving

    def receive(self, seconds: float) -> Message:
        """The next message that is for the caller. Raises Timeout."""
        with self._mine():
            until = self.link.clock() + seconds
            while True:
                self._take_files()
                if self._queue:
                    return self._queue.popleft()
                self._pump(until - self.link.clock())

    def _pump(self, seconds: float) -> None:
        """Take one message, and answer it if that is for this side to do. Raises Timeout."""
        _, body = self.link.receive((MESSAGES,), seconds)
        self._arrived(body)
        self._take_files()

    def _take_files(self) -> None:
        while self._offered:
            self._take_file(self._offered.popleft())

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
            self._say(Message(m.CLOCK, message.sender, m.reply_to(message.code), asked + m.pack_time(self._now())))
        elif message.code == m.UPLOAD and message.sender == m.MAIN:
            self._offered.append(message)
        else:
            self._open.discard((message.sender, m.asked_by(message.code)))
            if message.code == m.FIRMWARE_WANTED:
                self._log("  the carrier asks for a program: not answered, on purpose (guard.py)")
            self._heard(message)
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
        """The blocks of an area, one after the other."""
        return b"".join(self.read_blocks(area, seconds))

    def read_blocks(self, area: Area, seconds: float = BLOCK_TIME) -> list[bytes]:
        """Fetch every block of an area and let it go. The bytes the scanner set aside, not only those it used, come. When one
        fails the rest are let go unread, as far as the scanner still answers: nothing else would free its memory."""
        with self._mine():
            whole = []
            for block in range(1, area.blocks + 1):
                try:
                    whole.append(self._read_block(area, block, seconds))
                except Disconnected:
                    raise
                except (LinkError, blocks.BlockError):
                    for left in range(block + 1, area.blocks + 1):
                        with suppress(LinkError, blocks.BlockError):
                            self._let_go(area, left)
                    raise
            return whole

    def read_all(self, areas: tuple[Area, ...], seconds: float = BLOCK_TIME) -> list[list[bytes]]:
        """The blocks of several areas. Each is let go also when one before it failed; the first failure is raised."""
        came, failed = [], None
        for area in areas:
            try:
                came.append(self.read_blocks(area, seconds))
            except Disconnected:
                raise
            except (LinkError, blocks.BlockError) as e:
                failed = failed or e
        if failed is not None:
            raise failed
        return came

    def _read_block(self, area: Area, block: int, seconds: float) -> bytes:
        # A block does not say whose it is: one that a session cut short had asked for must not pass for this one.
        stale = self.link.discard((CONTROL, DATA))
        if stale:
            self._log(f"  {stale} left from an exchange before, dropped")
        self.link.send(CONTROL, blocks.read_request(self._next_exchange(), area, block))
        try:
            data = self._block_message(DATA, seconds)
        except Disconnected:
            raise
        except LinkError:
            with suppress(LinkError, blocks.BlockError):
                self._let_go(area, block)
            raise
        self._let_go(area, block, self.exchange - 1)
        if len(data) != area.size:
            raise blocks.BlockError(f"{len(data)} bytes in a block of {area.size}, tag {area.tag:#010x}")
        self._log(f"  block {block} of {area.blocks}, tag {area.tag:#010x}: {len(data)} bytes")
        return data[:area.used]

    def _next_exchange(self) -> int:
        number, self.exchange = self.exchange, (self.exchange + 1) & 0xFFFFFFFF
        return number

    def _let_go(self, area: Area, block: int, number: int | None = None) -> None:
        """`number`: that of the request the block was read by; none for a block nobody read."""
        number = self._next_exchange() if number is None else number & 0xFFFFFFFF
        self.link.send(CONTROL, blocks.release_request(number, area, block))
        blocks.check_done(self._block_message(CONTROL, REPLY_TIME), number)

    def _take_file(self, message: Message) -> None:
        """A file the scanner offers. The scanner waits for the answer, and with one of failure it ends its start as failed."""
        offered = requests.Upload.unpack(message.body)
        data, status = self.read(offered.area), 0
        if self._keep is None:
            status = 1
            self._log(f"  {offered.name}: this program has no place for files")
        else:
            try:
                self._keep(offered.name, data)
            except OSError as e:
                status = 1
                self._log(f"  {offered.name} could not be kept: {e}")
        self._say(Message(m.SCAN_PROGRAM, m.MAIN, m.reply_to(m.UPLOAD), offered.answer(status)))

    # ---- pictures

    def preview_pictures(self, done: requests.PreviewDone) -> list[bytes]:
        """The picture of a frame previewed and, for a dense frame, the second one with more light (honeycomb.preview)."""
        return [b"".join(parts) for parts in self.read_all(done.areas)]

    def fine(self, scan: requests.Fine, seconds: float = FINE_TIME) -> FineScan:
        """Scan one frame of a strip that was previewed, and fetch it."""
        done = requests.FineDone.unpack(self.request(m.MAIN, m.FINE, scan.pack(), seconds))
        came = self.read_all(tuple(area for area in (done.picture, done.small) if area is not None))
        if done.picture is None:
            raise LinkError(f"frame {done.frame} was scanned, and the reply names no picture")
        shots = came[0]
        if done.frame != scan.frame or len(shots) != scan.shots or any(len(shot) != scan.shot_bytes for shot in shots):
            raise LinkError(f"asked for frame {scan.frame} in {scan.shots} of {scan.shot_bytes} bytes, "
                            f"came frame {done.frame} in {[len(shot) for shot in shots]}")
        return FineScan(scan, shots, b"".join(came[1]) if len(came) > 1 else b"", done.light)

    # ---- what the scanner is doing, without moving it

    def greet(self, seconds: float = 1.5) -> None:
        """Say who is here and ask who is there. A scanner lists its objects by itself only to the first who comes after it was switched on."""
        self.notify(*self.HOSTED)
        self.resolve(m.EVERYTHING)
        self.listen(seconds)

    def versions(self) -> requests.Versions:
        """What the loader says: whether the application runs, and the versions of the programs in the scanner. Only reads."""
        return requests.Versions.unpack(self.request(m.LOADER, m.VERSIONS, seconds=UNDELIVERED_TIME).body)
