"""The SP-500's framing: four channels over two pairs of USB pipes, an 8-byte header before everything, every message answered.

Header: channel, kind, number, 0, length (u32, big-endian). A message of up to 0x1000 bytes follows its header in the
same transfer (kind 1). A longer one is announced by a header alone (kind 2), answered, and then comes by the pipe for
data. The answer (kind 3) repeats the channel, the number and the length; kind 4 says the receiver had room for less.
Each side numbers its own messages, each channel by itself (docs/sp500.md, "Framing").

This side only ever sends short messages. The pipe a long one would go by, 0x01, is the one new firmware would take:
it is not written to anywhere in this package.
"""

from __future__ import annotations

import struct
import time
from collections import deque
from dataclasses import dataclass

DATA_IN, MESSAGE_OUT, MESSAGE_IN = 0x82, 0x03, 0x84  # endpoints
PACKET = 512  # of a bulk pipe at high speed

MESSAGES, CONTROL, DATA = 0, 1, 2  # channels: messages, requests for blocks, the blocks; 3 is not used by Fujifilm's program either
CHANNELS = 4

INLINE, ANNOUNCED, ANSWER, ANSWER_SHORT = 1, 2, 3, 4  # kinds
WAITING, KIND_6 = 5, 6  # Fujifilm's program knows both and answers neither; never seen on the wire
HEADER = struct.Struct(">4BI")
INLINE_MAX = 0x1000
LONGEST = 0x2000000    # Fujifilm's own limit for a message
SEND_MAX = 0x100       # the longest request there is has 108 bytes; with this a transfer is always one packet, and never firmware
CHUNK = 0x100000       # a long message is read in pieces of this size, as Fujifilm's program reads it

ANSWER_TIME = 5.0      # seconds for the other side to answer a message
LONG_TIME = 15.0       # the least given to a long message


class LinkError(Exception):
    """The exchange did not go as it should."""


class Timeout(LinkError):
    """Nothing came in the time given."""


class Disconnected(LinkError):
    """The scanner is gone from USB (it also goes for some five seconds when its application starts)."""


@dataclass(frozen=True)
class Header:
    channel: int
    kind: int
    number: int
    length: int

    def pack(self) -> bytes:
        return HEADER.pack(self.channel, self.kind, self.number, 0, self.length)

    @classmethod
    def unpack(cls, data: bytes) -> Header:
        if len(data) < HEADER.size:
            raise LinkError(f"a header of {len(data)} bytes: {data.hex()}")
        channel, kind, number, _, length = HEADER.unpack_from(data)
        if channel >= CHANNELS or kind not in (INLINE, ANNOUNCED, ANSWER, ANSWER_SHORT, WAITING, KIND_6) or length > LONGEST:
            raise LinkError(f"not a header: {data[:HEADER.size].hex()}")
        return cls(channel, kind, number, length)


def long_time(length: int) -> float:
    """Seconds a long message may take: Fujifilm's formula for high speed, and never less than LONG_TIME."""
    return max(LONG_TIME, (length // 0x4000 + 0x1450) / 1000)


class Link:
    """`pipes` has write(endpoint, data, seconds) and read(endpoint, size, seconds) -> bytes, which raises Timeout when
    nothing came (usb.Usb, simulated.Scanner). `clock` is the time those waits are measured by."""

    def __init__(self, pipes, clock=time.monotonic):
        self.pipes = pipes
        self.clock = clock
        self.numbers = [1] * CHANNELS  # of the next message sent; Fujifilm's program and the scanner both begin with 1
        self.dropped = []              # what came where nothing should: (channel, number, its first bytes), kept to be reported
        self._rest = b""               # what a transfer held after a whole message: the next one
        self._came = [deque() for _ in range(CHANNELS)]

    def send(self, channel: int, body: bytes) -> None:
        """Send one message and wait until the scanner has taken it."""
        if len(body) > SEND_MAX:
            raise LinkError(f"a message of {len(body)} bytes is not one this driver sends")
        number = self.numbers[channel]
        self.numbers[channel] = (number + 1) & 0xFF
        self.pipes.write(MESSAGE_OUT, Header(channel, INLINE, number, len(body)).pack() + body, ANSWER_TIME)
        until = self.clock() + ANSWER_TIME
        while True:
            left = until - self.clock()
            if left <= 0:
                raise Timeout(f"the scanner did not take message {number} of channel {channel} in {ANSWER_TIME:.0f} s")
            header = self._read_one(left)
            if header is None or (header.channel, header.number) != (channel, number):
                continue  # a message of the scanner's own, kept for receive(); or an answer to something given up on
            if header.kind == ANSWER_SHORT:
                raise LinkError(f"the scanner took only {header.length} of {len(body)} bytes of message {number}, channel {channel}")
            return

    def receive(self, channels: tuple[int, ...], seconds: float) -> tuple[int, bytes]:
        """The next message on any of `channels`, with its channel. What comes on another one is kept for its turn."""
        until = self.clock() + seconds
        while True:
            for channel in channels:
                if self._came[channel]:
                    return channel, self._came[channel].popleft()
            left = until - self.clock()
            if left <= 0:
                raise Timeout(f"nothing on channel {'/'.join(map(str, channels))} in {seconds:.1f} s")
            self._read_one(left)

    def discard(self, channels: tuple[int, ...]) -> int:
        """Drop what waits on `channels`, and say how many messages it was."""
        count = 0
        for channel in channels:
            while self._came[channel]:
                self.dropped.append((channel, None, self._came[channel].popleft()[:16]))
                count += 1
        return count

    def _read_one(self, seconds: float) -> Header | None:
        """Read one header and what belongs to it. An answer is returned; a message is answered and kept, and None says so
        (as it does when nothing came)."""
        data, self._rest = self._rest, b""
        if not data:
            try:
                data = self.pipes.read(MESSAGE_IN, HEADER.size + INLINE_MAX, seconds)
            except Timeout:
                return None
        if not data:
            return None  # the empty packet that ends a transfer of whole packets
        header = Header.unpack(data)
        body = data[HEADER.size:]
        if header.kind in (ANSWER, ANSWER_SHORT):
            self._keep_rest(header, body)
            return header
        if header.kind in (WAITING, KIND_6):
            self.dropped.append((header.channel, header.number, data[:HEADER.size]))
            self._keep_rest(header, body)
            return None
        if header.kind == INLINE:
            while len(body) < header.length:  # a wait that ran out in the middle of a message gives its beginning
                body += self._more(MESSAGE_IN, header, len(body), ANSWER_TIME)
            self._keep_rest(header, body[header.length:])
            body = body[:header.length]
            self._answer(header)
        else:
            self._keep_rest(header, body)
            self._answer(header)
            body = self._long(header)
        self._came[header.channel].append(body)
        return None

    def _keep_rest(self, header: Header, rest: bytes) -> None:
        """A message that ends on the edge of a packet does not end its transfer, and the next one may come with it."""
        if len(rest) >= HEADER.size:
            self._rest = rest
        elif rest:
            self.dropped.append((header.channel, header.number, rest))

    def _answer(self, header: Header) -> None:
        self.pipes.write(MESSAGE_OUT, Header(header.channel, ANSWER, header.number, header.length).pack(), ANSWER_TIME)

    def _more(self, endpoint: int, header: Header, have: int, seconds: float) -> bytes:
        try:
            data = self.pipes.read(endpoint, min(CHUNK, header.length - have), seconds)
        except Timeout:
            raise LinkError(f"a message of {header.length} bytes on channel {header.channel} stopped after {have}") from None
        if not data and have:
            raise LinkError(f"a message of {header.length} bytes on channel {header.channel} ended after {have}")
        return data

    def _long(self, header: Header) -> bytes:
        """What an announced message holds. Before it the pipe may give an empty packet, left from the last one when that
        was a whole number of packets, and on a real scanner a stray couple of bytes was seen there, which would shift
        every pixel by a colour (docs/sp500.md, "Framing"): a message of a packet or more never begins with a short one,
        so one of each is dropped and remembered."""
        seconds = long_time(header.length)
        body, empty, stray = bytearray(), False, False
        while len(body) < header.length:
            data = self._more(DATA_IN, header, len(body), seconds)
            if not body and not data:
                if empty:
                    raise LinkError(f"nothing came of a message of {header.length} bytes on channel {header.channel}")
                empty = True
            elif not body and len(data) < PACKET <= header.length and not stray:
                stray = True
                self.dropped.append((header.channel, header.number, bytes(data)))
            else:
                body += data
        return bytes(body)
