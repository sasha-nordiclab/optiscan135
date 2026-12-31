"""TIFF Pack: one frame as one TIFF, the finished picture first and what it was made of inside. Standard library only.

The first image is an ordinary picture, so any program that opens a TIFF shows it. The other images hang from it by the
tag SubIFDs (330), as the raw picture of a DNG does, and a program that knows nothing of them passes them by. What they are
is said in the notes, a JSON text in the XMP packet of the first image (`optiscan:Settings`, the namespace of dng.py):
"tiff_pack" is the number of the layout, "inside" names the inner images in their order. What else the notes hold is
the editor's (app/scans/pack.py); docs/editor.md has the whole layout.

Every image is written in strips of ROWS rows, deflate (Compression 8), whole numbers with the horizontal predictor: each
sample less the one of the pixel before it. Lossless. Not LZW, which the TIFF 6.0 specification names and deflate it does not
(exiftool -validate remarks on that): the standard library does not write it, and the data of a frame came to
125 MB with it against 106 (191 as they are) when it was tried. The inner images are not marked as reduced (NewSubFileType 0): they are as
large as the scanner gave them.
"""

from __future__ import annotations

import json
import os
import struct
import zlib
from collections import deque
from collections.abc import Iterable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import NamedTuple

from . import atomic, dng, tiff

LAYOUT = 1
ROWS = 64  # rows of a strip
LEVEL = 6  # of zlib
WORKERS = min(8, os.cpu_count() or 1)  # strips packed or unpacked at once: zlib works outside the interpreter's lock
DEFLATE, OLD_DEFLATE = 8, 32946  # the second is the same under its first number: some programs write it
MOST_TAGS = 200  # of a directory: more is no file of ours
_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1}


class Refused(ValueError):
    """The file is not a TIFF Pack this version can open; the text says why, for the person."""


class Plane(NamedTuple):
    """An image to be written. `rows`: `height` byte strings of `width` pixels, each `channels` little-endian samples of
    `bits` (8 or 16: whole numbers, 32: float). `dpi`: across and down. `about`: its ImageDescription."""

    width: int
    height: int
    channels: int
    bits: int
    rows: Iterable[bytes]
    dpi: tuple[int, int]
    about: str


class Lanes:
    """The predictor on a row at a time, the row taken as one long number of `bits` wide lanes: the additions and
    subtractions of all its samples in a few operations, with no carry from one into the next."""

    def __init__(self, width: int, channels: int, bits: int):
        self.width, self.step, self.size = width, channels * bits, width * channels * bits // 8
        self.top = int.from_bytes((b"\x00" * (bits // 8 - 1) + b"\x80") * (width * channels), "little")  # the highest bit of each lane
        self.all = (1 << 8 * self.size) - 1
        self.low = self.all ^ self.top

    def differences(self, row: bytes) -> bytes:
        """Every sample less the same one of the pixel before; the first pixel as it is."""
        a = int.from_bytes(row, "little")
        b = (a << self.step) & self.all
        return (((a | self.top) - (b & self.low)) ^ ((a ^ b ^ self.all) & self.top)).to_bytes(self.size, "little")

    def sums(self, row: bytes) -> bytes:
        """`differences` taken back: sums over 1, 2, 4, 8 ... pixels, until they reach over the row."""
        a, reach = int.from_bytes(row, "little"), 1
        while reach < self.width:
            b = (a << self.step * reach) & self.all
            a = ((a & self.low) + (b & self.low)) ^ ((a ^ b) & self.top)
            reach *= 2
        return a.to_bytes(self.size, "little")


def _in_order(work, items) -> Iterator:
    """work(item) of every item, in their order, WORKERS at once and only a few ahead of the one that is asked for."""
    with ThreadPoolExecutor(WORKERS, thread_name_prefix="pack-") as pool:
        waiting: deque = deque()
        for item in items:
            waiting.append(pool.submit(work, item))
            if len(waiting) > 2 * WORKERS:
                yield waiting.popleft().result()
        while waiting:
            yield waiting.popleft().result()


def _strips(p: Plane) -> Iterator[bytes]:
    """The rows of an image, ROWS together, with the predictor."""
    lanes, size = Lanes(p.width, p.channels, p.bits) if p.bits < 32 else None, p.width * p.channels * p.bits // 8
    n, strip = 0, []
    for row in p.rows:
        if len(row) != size:
            raise ValueError(f"{p.about}: row {n} has {len(row)} bytes, not {size}")
        strip.append(lanes.differences(row) if lanes else bytes(row))
        n += 1
        if len(strip) == ROWS:
            yield b"".join(strip)
            strip = []
    if strip:
        yield b"".join(strip)
    if n != p.height:
        raise ValueError(f"{p.about}: {n} rows written, not {p.height}")


def _image(f, p: Plane, more: list = ()) -> int:
    """Writes an image and, after it, its directory with the tags `more`; returns where the directory is."""
    places, sizes = [], []
    for packed in _in_order(lambda strip: zlib.compress(strip, LEVEL), _strips(p)):
        places.append(f.tell())
        sizes.append(len(packed))
        f.write(packed + b"\x00" * (len(packed) % 2))
    at = f.tell()
    whole = p.bits < 32
    tags = [
        (254, dng._LONG, 0), (256, dng._LONG, p.width), (257, dng._LONG, p.height), (258, dng._SHORT, [p.bits] * p.channels),
        (259, dng._SHORT, DEFLATE), (262, dng._SHORT, 2 if p.channels == 3 else 1), (270, dng._ASCII, p.about), (273, dng._LONG, places),
        (277, dng._SHORT, p.channels), (278, dng._LONG, ROWS), (279, dng._LONG, sizes), (282, dng._RATIONAL, [p.dpi[0]]),
        (283, dng._RATIONAL, [p.dpi[1]]), (284, dng._SHORT, 1), (296, dng._SHORT, 2), (317, dng._SHORT, 2 if whole else 1),
        (339, dng._SHORT, [1 if whole else 3] * p.channels), *more,
    ]
    directory = dng.directory(tags, at)[0]
    if at + len(directory) > tiff.MOST:
        raise ValueError("a TIFF holds 4 GB at the most, and this frame with all that belongs into a TIFF Pack is larger")
    f.write(directory)
    return at


def write(path, picture: Plane, inside: dict[str, Plane], notes: dict, icc: bytes | None = None, made: dict | None = None) -> None:
    """The file `path`, there whole or not at all: `picture` with the profile `icc`, the images of `inside` by their names, and
    `notes` (what JSON takes) with the number of the layout and those names added. `made`: tiff.made_by; its ImageDescription takes the
    place of what `picture` is said to be."""
    made = dict(made or {})
    film = made.pop(tiff.DESCRIPTION, "")
    picture = picture._replace(about=film or picture.about)
    text = json.dumps({"tiff_pack": LAYOUT, "inside": list(inside), **notes}, separators=(",", ":"))
    with atomic.writing(path) as f:
        f.write(struct.pack("<2sHL", b"II", 42, 0))
        places = [_image(f, p) for p in inside.values()]
        more = [(tag, dng._ASCII, words) for tag, words in made.items()] + [(dng.XMP, dng._BYTE, dng.xmp_packet(text, film))]
        more += [(dng.SUB_IFDS, dng._LONG, places)] if places else []
        more += [(tiff.ICC_PROFILE, dng._UNDEFINED, icc)] if icc else []
        first = _image(f, picture, more)
        f.seek(4)
        f.write(struct.pack("<L", first))


class Stored:
    """An image of a file that was read: its measures, and its rows on demand."""

    def __init__(self, path: Path, tags: dict, size: int):
        def number(tag, default=None):
            values = tags.get(tag, default)
            if not values or not all(isinstance(v, int) for v in values):
                raise Refused(DAMAGED)
            return values

        self.path = path
        self.width, self.height, self.channels = number(256)[0], number(257)[0], number(277, [1])[0]
        bits, self.each = set(number(258)), min(number(278, [self.height])[0], self.height)
        self.predictor, compression = number(317, [1])[0], number(259, [1])[0]
        self.places, self.sizes = number(273), number(279)
        self.bits = bits.pop()
        about = tags.get(270, b"")
        self.about = about.rstrip(b"\x00").decode("utf-8", "replace") if isinstance(about, bytes) else ""
        if (compression not in (DEFLATE, OLD_DEFLATE) or bits or self.bits not in (8, 16, 32) or self.channels not in (1, 3)
                or number(284, [1])[0] != 1 or self.predictor not in (1, 2) or self.predictor == 2 and self.bits == 32):
            raise Refused(SAVED_AGAIN)
        if not (0 < self.width < 1 << 20 and 0 < self.height < 1 << 24 and self.each > 0
                and len(self.places) == len(self.sizes) == -(-self.height // self.each)
                and all(at + n <= size for at, n in zip(self.places, self.sizes))):
            raise Refused(DAMAGED)

    def rows(self) -> Iterator[bytes]:
        """The rows as they were given to `write`. Refused when the file does not give them."""
        size = self.width * self.channels * self.bits // 8
        lanes = Lanes(self.width, self.channels, self.bits) if self.predictor == 2 else None

        def packed():
            with open(self.path, "rb") as f:
                for i, (at, n) in enumerate(zip(self.places, self.sizes)):
                    f.seek(at)
                    yield f.read(n), size * min(self.each, self.height - i * self.each)

        def unpacked(strip):
            data, wanted = strip
            try:
                out = zlib.decompressobj().decompress(data, wanted + 1)  # no more than a strip holds, whatever the file says
            except zlib.error:
                raise Refused(DAMAGED) from None
            if len(out) != wanted:
                raise Refused(DAMAGED)
            return out

        for strip in _in_order(unpacked, packed()):
            for at in range(0, len(strip), size):
                yield lanes.sums(strip[at:at + size]) if lanes else strip[at:at + size]


class Pack(NamedTuple):
    notes: dict
    picture: Stored
    inside: dict[str, Stored]


NO_PACK = "This is not a TIFF Pack: there are no notes of OptiScan in it. A program that saved the file again may have left them out."
SAVED_AGAIN = "This TIFF Pack was saved again by another program, and what it holds inside is not as OptiScan wrote it."
DAMAGED = "This TIFF Pack is damaged or cut short."


def _tags(f, at: int, size: int) -> dict:
    """{tag: numbers, or the bytes of a text} of the directory at `at`."""
    if not 8 <= at <= size - 2:
        raise Refused(DAMAGED)
    f.seek(at)
    (count,) = struct.unpack("<H", f.read(2))
    entries = f.read(12 * count)
    if count > MOST_TAGS or len(entries) != 12 * count:
        raise Refused(DAMAGED)
    out = {}
    for tag, kind, many, value in (struct.unpack_from("<HHL4s", entries, 12 * i) for i in range(count)):
        if kind not in _SIZES:
            continue  # nothing of ours
        length = _SIZES[kind] * many
        if length > 4:
            (where,) = struct.unpack("<L", value)
            if where + length > size:
                raise Refused(DAMAGED)
            f.seek(where)
            value = f.read(length)
        value = value[:length]
        out[tag] = list(struct.unpack(f"<{many}{'H' if kind == 3 else 'L'}", value)) if kind in (3, 4) else value
    return out


def read(path) -> Pack:
    """What the file holds; the pictures themselves are read by Stored.rows. Refused, with words for the person, for a file that is no
    TIFF Pack, one of a layout this version does not know, or one that is damaged."""
    path = Path(path)
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(8)
        if len(head) < 8 or head[:4] != b"II*\x00":
            raise Refused(NO_PACK)
        try:
            first = _tags(f, struct.unpack("<L", head[4:])[0], size)
        except struct.error:
            raise Refused(DAMAGED) from None
        packet = first.get(dng.XMP)
        try:
            notes = json.loads(dng.settings_in(packet) or "null") if isinstance(packet, bytes) else None
        except ValueError:
            raise Refused(DAMAGED) from None
        if not isinstance(notes, dict) or "tiff_pack" not in notes:
            raise Refused(NO_PACK)
        if notes["tiff_pack"] != LAYOUT:
            raise Refused(f"This TIFF Pack has the layout {notes['tiff_pack']!r}, and this version of OptiScan knows only {LAYOUT}. A newer version may open it.")
        names, places = notes.get("inside"), first.get(dng.SUB_IFDS, [])
        if not (isinstance(names, list) and all(isinstance(name, str) for name in names) and isinstance(places, list)):
            raise Refused(DAMAGED)
        if len(names) != len(places):
            raise Refused(SAVED_AGAIN)
        try:
            inner = [_tags(f, at, size) for at in places]
        except struct.error:
            raise Refused(DAMAGED) from None
    return Pack(notes, Stored(path, first, size), {name: Stored(path, tags, size) for name, tags in zip(names, inner)})
