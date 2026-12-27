"""Blocks: how the SP-500 hands over a picture or a file. A message names a tag, a size and a number of blocks; each block
is asked for on channel 1, comes on channel 2, and is let go on channel 1, which frees the scanner's memory.

The requests are rows of u32, big-endian: kind, number of the exchange, status, bytes to come, then the kind's own. Every
area named has to be fetched and let go, wanted or not: what is left behind stays in the scanner's memory until a scan no
longer fits there (0x3205; docs/sp500.md, "Blocks")."""

from __future__ import annotations

import struct
from dataclasses import dataclass

READ, READ_DONE, RELEASE = 4, 5, 6
_BY_CHANNEL_2, _WHOLE = 2, 2  # the words Fujifilm's program sends in every request it was seen to make


class BlockError(Exception):
    pass


@dataclass(frozen=True)
class Area:
    """Where a block lies, as a message names it: tag, number of blocks, bytes set aside for each, bytes used."""
    tag: int
    blocks: int
    size: int
    used: int
    words: tuple[int, int, int] = (0, 0, 0)  # what stands after it in a notice or a reply about a picture

    def __post_init__(self):
        if not self.tag or not 1 <= self.blocks <= 64 or not 0 < self.used <= self.size <= 0x2000000:
            raise BlockError(f"not an area: tag {self.tag:#010x}, {self.blocks} blocks of {self.size}, {self.used} used")


def areas(body: bytes, *places: int) -> tuple[Area, ...]:
    """The areas a notice names at `places`, seven numbers each, without those that are all zeros: not every scan fills each."""
    found = []
    for at in places:
        tag, blocks, size, used, *more = struct.unpack_from(">4I3i", body, at)
        if tag or blocks or size or used:
            found.append(Area(tag, blocks, size, used, tuple(more)))
    return tuple(found)


def words(*values: int) -> bytes:
    return struct.pack(f">{len(values)}I", *values)


def read_request(number: int, area: Area, block: int) -> bytes:
    """Ask for `block`, counted from 1."""
    return words(READ, number, 0, 0x18, area.tag, area.size, area.blocks, block, _BY_CHANNEL_2, _WHOLE)


def release_request(number: int, area: Area, block: int) -> bytes:
    return words(RELEASE, number, 0, 0x10, area.tag, area.blocks, block, _BY_CHANNEL_2)


def check_done(answer: bytes, number: int) -> None:
    """The scanner's answer to a release: raise unless it is the one to `number` and all is well."""
    if len(answer) < 12 or len(answer) % 4:
        raise BlockError(f"not an answer about a block: {answer.hex()}")
    kind, about, status = struct.unpack_from(">3I", answer)
    if (kind, about) != (READ_DONE, number):
        raise BlockError(f"an answer of kind {kind} about exchange {about}, expected one about {number}")
    if status:
        raise BlockError(f"the scanner did not release a block: status {status:#x}")
