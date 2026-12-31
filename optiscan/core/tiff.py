"""Uncompressed 16-bit RGB TIFF, written row by row. Standard library only."""

from __future__ import annotations

import struct

from . import atomic

_ASCII, _SHORT, _LONG, _RATIONAL, _UNDEFINED = 2, 3, 4, 5, 7
ICC_PROFILE = 34675


def header(width: int, height: int, dpi: int, dpi_down: int | None = None, icc: bytes | None = None,
           made: dict | None = None) -> bytes:
    """Everything before the pixel data: little-endian, one strip. `dpi_down`
    is the resolution down the picture where it differs from the one across.
    `icc` is an ICC profile to embed (tag 34675), `made` words by their tag (made_by); without them the header is as
    it always was."""
    if width * height * 6 > MOST - (1 << 20):
        raise ValueError(f"a TIFF holds 4 GB at the most, and {width} x {height} pixels are {width * height * 6 / 1e9:.1f} GB: "
                         "export the frames one by one, or at 3600 dpi")
    tags = [  # (tag, type, count, value or None for "stored after the directory")
        (256, _LONG, 1, width),
        (257, _LONG, 1, height),
        (258, _SHORT, 3, None),      # bits per sample
        (259, _SHORT, 1, 1),         # no compression
        (262, _SHORT, 1, 2),         # RGB
        (273, _LONG, 1, None),       # strip offset
        (277, _SHORT, 1, 3),         # samples per pixel
        (278, _LONG, 1, height),     # rows per strip
        (279, _LONG, 1, width * height * 6),
        (282, _RATIONAL, 1, None),   # x resolution
        (283, _RATIONAL, 1, None),   # y resolution
        (284, _SHORT, 1, 1),         # samples of a pixel stored together
        (296, _SHORT, 1, 2),         # resolution in inches
    ]
    if icc:
        tags.append((ICC_PROFILE, _UNDEFINED, len(icc), None))
    extra = struct.pack("<3H", 16, 16, 16) + b"\x00\x00" + struct.pack("<4L", dpi, 1, dpi_down or dpi, 1)
    icc_at = len(extra)
    if icc:
        extra += icc + b"\x00" * (len(icc) % 2)  # the pixel data starts on an even byte
    words = {tag: text.encode("utf-8") + b"\x00" for tag, text in (made or {}).items()}
    words = {tag: word.ljust(5, b"\x00") for tag, word in words.items()}  # one of four bytes or less would lie in the entry itself
    tags = sorted([*tags, *((tag, _ASCII, len(word), None) for tag, word in words.items())])
    extra_at, words_at = 8 + 2 + 12 * len(tags) + 4, {}
    for tag, word in words.items():
        words_at[tag] = extra_at + len(extra)
        extra += word + b"\x00" * (len(word) % 2)
    stored = {**words_at, 258: extra_at, 282: extra_at + 8, 283: extra_at + 16, 273: extra_at + len(extra), ICC_PROFILE: extra_at + icc_at}
    out = struct.pack("<2sHL", b"II", 42, 8) + struct.pack("<H", len(tags))
    for tag, kind, count, value in tags:
        value = stored[tag] if value is None else value
        packed = struct.pack("<H", value) + b"\x00\x00" if kind == _SHORT and count == 1 else struct.pack("<L", value)
        out += struct.pack("<HHL", tag, kind, count) + packed
    return out + struct.pack("<L", 0) + extra


DESCRIPTION = 0x010E


def made_by(scanner: str | None, film: str = "") -> dict:
    """The words a picture says of itself, as in the JPEGs (picture/develop.py save_jpeg): Software, Make and Model of the scanner, and as
    its ImageDescription the film it is of, when that is known."""
    return {0x0131: "NordicLab OptiScan 135", **({0x010F: "Plustek", 0x0110: scanner} if scanner else {}), **({DESCRIPTION: film} if film else {})}


MOST = 0xFFFFFFFF  # bytes: the offsets of a TIFF have 32 bits


def write(path, width: int, height: int, rows, dpi: int, dpi_down: int | None = None, icc: bytes | None = None,
          made: dict | None = None) -> None:
    """`rows`: `height` byte strings of `width` pixels, each three
    little-endian 16-bit samples (red, green, blue). `icc`: a profile to embed. `made`: made_by. The file is there whole or not at all."""
    with atomic.writing(path) as f:
        f.write(header(width, height, dpi, dpi_down, icc, made))
        n = 0
        for row in rows:
            if len(row) != width * 6:
                raise ValueError(f"row {n} has {len(row)} bytes, not {width * 6}")
            f.write(row)
            n += 1
        if n != height:
            raise ValueError(f"{n} rows written, not {height}")
