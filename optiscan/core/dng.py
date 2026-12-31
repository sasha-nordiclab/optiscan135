"""A frame as a DNG: the samples of the scanner as they are or the developed picture (linear, 16 bit), a small preview, and notes of the program inside. Standard library only.

The file is a TIFF with two directories, as the DNG specification (1.4) lays a raw file out:

- the first holds a small 8-bit RGB picture for programs that only show a file (NewSubFileType 1), the tags that
  say what the file is (DNGVersion, UniqueCameraModel, ColorMatrix1, AsShotNeutral) and the notes;
- its SubIFD holds the raw picture: three 16-bit samples a pixel, PhotometricInterpretation 34892 (LinearRaw: no
  colour filter mosaic, nothing to demosaic), uncompressed, one strip.

The notes (`notes`, any JSON text) are stored twice, so that they survive programs that keep one and drop the other:
as an XMP packet (tag 700) with the text in `optiscan:Settings`, and in DNGPrivateData (tag 50740) after the bytes
"NordicLab\\0". `read_notes` gives them back.

The film (`film`, its name), when it is known, is said where programs show words about a picture: ImageDescription and dc:description
of the XMP packet, which are the caption, and UserComment of an EXIF directory. EXIF has no field for a film. UserComment is its field for
words of the user about the picture; the fields of the camera, the lens or the sensitivity are not taken for it, they say something else.

A developed picture (`developed`) is told apart by its tags alone: its samples are linear ProPhoto RGB, so ColorMatrix1 and ForwardMatrix1
are the matrices of ProPhoto RGB for D50, and the file brings a camera profile of its own (ProfileName "OptiScan") that leaves the
picture as it is: a straight ProfileToneCurve in place of the program's own curve, DefaultBlackRender 1 (no black point put on it),
BaselineExposure 0. The XMP packet has the settings Camera Raw and Lightroom keep in a file (`crs:`): that profile, the white balance
as shot, no sharpening and no noise reduction, which they put on every raw file otherwise.

ASSUMPTIONS, not measured, of the samples of the scanner: the scanner has no colour characterisation, so ColorMatrix1 is the matrix of sRGB primaries
for D65 and AsShotNeutral is 1, 1, 1: a raw converter shows the samples as if they were linear sRGB. For a negative
that is what converters of negatives expect to start from; it is not a calibrated colour.
"""

from __future__ import annotations

import struct
from xml.etree import ElementTree
from xml.sax.saxutils import escape, quoteattr

from . import atomic
from .tiff import DESCRIPTION

_BYTE, _ASCII, _SHORT, _LONG, _RATIONAL, _UNDEFINED, _SRATIONAL, _FLOAT = 1, 2, 3, 4, 5, 7, 10, 11
_SIZE = {_BYTE: 1, _ASCII: 1, _SHORT: 2, _LONG: 4, _RATIONAL: 8, _UNDEFINED: 1, _SRATIONAL: 8, _FLOAT: 4}
LINEAR_RAW = 34892
XMP, SUB_IFDS, DNG_PRIVATE, EXIF, USER_COMMENT, EXIF_VERSION = 700, 330, 50740, 34665, 0x9286, 0x9000
PRIVATE_HEAD = b"NordicLab\x00"
NAMESPACE = "https://github.com/sasha-nordiclab/optiscan135/ns/1.0/"
SRGB_FROM_XYZ = (3.2404542, -1.5371385, -0.4985314, -0.9692660, 1.8760108, 0.0415560, 0.0556434, -0.2040259, 1.0572252)
# linear ProPhoto RGB and XYZ, both for D50 (optiscan/picture/colour.py makes the same ones from the primaries)
XYZ_FROM_PROPHOTO = (0.7977605, 0.1351858, 0.0313493, 0.2880711, 0.7118432, 0.0000857, 0.0, 0.0, 0.8251046)
PROPHOTO_FROM_XYZ = (1.3457990, -0.2555801, -0.0511063, -0.5446225, 1.5082327, 0.0205360, 0.0, 0.0, 1.2119675)
PROFILE = "OptiScan"
CAMERA_RAW = {"Version": "15.4", "ProcessVersion": "15.4", "WhiteBalance": "As Shot", "CameraProfile": PROFILE, "ToneCurveName2012": "Linear",
              "Sharpness": "0", "LuminanceSmoothing": "0", "ColorNoiseReduction": "0", "HasSettings": "True", "AlreadyApplied": "False"}


def _value(kind: int, value) -> bytes:
    if kind in (_BYTE, _UNDEFINED):
        return bytes(value)
    if kind == _ASCII:
        return value.encode("utf-8") + b"\x00"  # ASCII by the letter of TIFF; the programs read UTF-8, and a name may have other letters
    values = value if isinstance(value, (list, tuple)) else [value]
    if kind == _SHORT:
        return struct.pack(f"<{len(values)}H", *values)
    if kind == _FLOAT:
        return struct.pack(f"<{len(values)}f", *values)
    if kind == _LONG:
        return struct.pack(f"<{len(values)}L", *values)
    pairs = [(round(v * 10000), 10000) if isinstance(v, float) else (v, 1) for v in values]
    return b"".join(struct.pack("<ll" if kind == _SRATIONAL else "<LL", a, b) for a, b in pairs)


def directory(tags: list, at: int) -> tuple[bytes, dict]:
    """The directory of `tags` [(tag, type, value)] placed at offset `at`, with the values that do not fit in four bytes
    after it. Returns (bytes, {tag: the offset of its four value bytes}), for offsets that are known only later."""
    tags = sorted(tags)
    after = at + 2 + 12 * len(tags) + 4
    body, extra, slots = struct.pack("<H", len(tags)), b"", {}
    for i, (tag, kind, value) in enumerate(tags):
        data = _value(kind, value)
        slots[tag] = at + 2 + 12 * i + 8
        if len(data) <= 4:
            inline = data + b"\x00" * (4 - len(data))
        else:
            inline = struct.pack("<L", after + len(extra))
            extra += data + b"\x00" * (len(data) % 2)
        body += struct.pack("<HHL", tag, kind, len(data) // _SIZE[kind]) + inline
    return body + struct.pack("<L", 0) + extra, slots


def user_comment(text: str) -> bytes:
    """The value of UserComment: eight bytes that name the letters, then the text; UTF-16 in the byte order of our files unless ASCII does."""
    return b"ASCII\x00\x00\x00" + text.encode("ascii") if text.isascii() else b"UNICODE\x00" + text.encode("utf-16-le")


def xmp_packet(notes: str, description: str = "", camera_raw: dict | None = None) -> bytes:
    """`camera_raw`: settings for Camera Raw and Lightroom, by their names without the "crs:"."""
    crs = "".join([' xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"', *(f" crs:{k}={quoteattr(v)}" for k, v in camera_raw.items())]) if camera_raw else ""
    said = (' xmlns:dc="http://purl.org/dc/elements/1.1/"', f'><dc:description><rdf:Alt><rdf:li xml:lang="x-default">{escape(description)}</rdf:li></rdf:Alt>'
            '</dc:description></rdf:Description>') if description else ("", "/>")
    return ('<?xpacket begin="﻿" id="W5M0MpCehiHzreSzNTczkc9d"?>'
            '<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
            f'<rdf:Description rdf:about="" xmlns:optiscan="{NAMESPACE}"{said[0]}{crs} optiscan:Settings={quoteattr(notes)}{said[1]}'
            '</rdf:RDF></x:xmpmeta><?xpacket end="w"?>').encode("utf-8")


def settings_in(packet: bytes) -> str | None:
    """The text `xmp_packet` put into a packet, also when a program that wrote the packet anew made an element of the attribute;
    None when there is none in it."""
    name = f"{{{NAMESPACE}}}Settings"
    if b"<!DOCTYPE" in packet or b"<!ENTITY" in packet:  # no packet has one, and it could say anything
        return None
    try:
        for part in ElementTree.fromstring(packet.rstrip(b"\x00")).iter():
            if part.get(name) or part.tag == name and part.text:
                return part.get(name) or part.text
    except (ElementTree.ParseError, ValueError):
        pass
    return None


def write(path, width: int, height: int, rows, dpi: int, preview: tuple, notes: str = "", model: str = "OpticFilm 135",
          software: str = "NordicLab OptiScan 135", film: str = "", developed: bool = False) -> None:
    """`rows`: `height` byte strings of `width` pixels, each three little-endian 16-bit samples (red, green, blue) as the
    scanner gave them. `preview`: (width, height, bytes of 8-bit RGB). `notes`: text (JSON) kept inside the file. `film`: its name.
    `developed`: the rows are the finished picture in linear ProPhoto RGB, to be shown as it is."""
    pw, ph, pixels = preview
    if len(pixels) != pw * ph * 3:
        raise ValueError("the preview is not width x height x 3 bytes")
    first = [
        (254, _LONG, 1), (256, _LONG, pw), (257, _LONG, ph), (258, _SHORT, [8, 8, 8]), (259, _SHORT, 1), (262, _SHORT, 2),
        (271, _ASCII, "Plustek"), (272, _ASCII, model), (273, _LONG, 0), (274, _SHORT, 1), (277, _SHORT, 3), (278, _LONG, ph),
        (279, _LONG, pw * ph * 3), (284, _SHORT, 1), (305, _ASCII, software), (SUB_IFDS, _LONG, 0),
        (50706, _BYTE, [1, 4, 0, 0]), (50707, _BYTE, [1, 1, 0, 0]), (50708, _ASCII, f"Plustek {model}"),
        (50728, _RATIONAL, [1, 1, 1]),
    ]
    if developed:
        first += [
            (50721, _SRATIONAL, list(PROPHOTO_FROM_XYZ)), (50778, _SHORT, 23), (50964, _SRATIONAL, list(XYZ_FROM_PROPHOTO)),  # D50
            (50730, _SRATIONAL, [0.0]), (50934, _ASCII, PROFILE), (50936, _ASCII, PROFILE), (50940, _FLOAT, [0.0, 0.0, 1.0, 1.0]),
            (50941, _LONG, 0), (51110, _LONG, 1),
        ]
    else:
        first += [(50721, _SRATIONAL, list(SRGB_FROM_XYZ)), (50778, _SHORT, 21)]  # D65
    if notes:
        first += [(DNG_PRIVATE, _BYTE, PRIVATE_HEAD + notes.encode("utf-8"))]
    if notes or film or developed:
        first += [(XMP, _BYTE, xmp_packet(notes, film, CAMERA_RAW if developed else None))]
    if film:
        first += [(DESCRIPTION, _ASCII, film), (EXIF, _LONG, 0)]
    raw = [
        (254, _LONG, 0), (256, _LONG, width), (257, _LONG, height), (258, _SHORT, [16, 16, 16]), (259, _SHORT, 1),
        (262, _SHORT, LINEAR_RAW), (273, _LONG, 0), (277, _SHORT, 3), (278, _LONG, height), (279, _LONG, width * height * 6),
        (282, _RATIONAL, [dpi]), (283, _RATIONAL, [dpi]), (284, _SHORT, 1), (296, _SHORT, 2), (50717, _LONG, [65535, 65535, 65535]),
    ]
    one, slots = directory(first, 8)
    exif = directory([(EXIF_VERSION, _UNDEFINED, b"0230"), (USER_COMMENT, _UNDEFINED, user_comment(f"Film: {film}"))], 8 + len(one))[0] if film else b""
    preview_at = 8 + len(one) + len(exif)
    raw_at = preview_at + len(pixels) + len(pixels) % 2
    two, raw_slots = directory(raw, raw_at)
    data_at = raw_at + len(two)
    head = bytearray(struct.pack("<2sHL", b"II", 42, 8) + one)
    struct.pack_into("<L", head, slots[273], preview_at)
    struct.pack_into("<L", head, slots[SUB_IFDS], raw_at)
    if film:
        struct.pack_into("<L", head, slots[EXIF], 8 + len(one))
    two = bytearray(two)
    struct.pack_into("<L", two, raw_slots[273] - raw_at, data_at)
    with atomic.writing(path) as f:  # whole or not at all
        f.write(head + exif + pixels + b"\x00" * (len(pixels) % 2) + two)
        n = 0
        for row in rows:
            if len(row) != width * 6:
                raise ValueError(f"row {n} has {len(row)} bytes, not {width * 6}")
            f.write(row)
            n += 1
        if n != height:
            raise ValueError(f"{n} rows written, not {height}")


def read_notes(path) -> str | None:
    """The notes `write` put into the file (from DNGPrivateData), or None."""
    with open(path, "rb") as f:
        head = f.read(8)
        if head[:4] != b"II*\x00":
            return None
        f.seek(struct.unpack("<L", head[4:])[0])
        for _ in range(struct.unpack("<H", f.read(2))[0]):
            tag, kind, count, value = struct.unpack("<HHLL", f.read(12))
            if tag == DNG_PRIVATE:
                f.seek(value)
                data = f.read(count)
                return data[len(PRIVATE_HEAD):].decode("utf-8") if data.startswith(PRIVATE_HEAD) else None
    return None
