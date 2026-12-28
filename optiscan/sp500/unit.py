"""A unit's whole record taken apart: what an SP-500 keeps of its own adjustment and hands over at every start.

`requests.UnitRecord` is the part of it that goes back to the scanner in INITIALISE. This is all of it, for reading: the service
sheet of a unit, and what changed between two of its records. Nothing here is sent anywhere.

The layout was worked out on 2026-12-28 by laying one unit's record beside the files Fujifilm's program cuts out of it
(`PARAM\\SCAN\\Luke<number>\\<number>_*.BIN`): every one of them is a stretch of the record, the numbers the other way round.
What the numbers are is from Fujifilm's maintenance program, read the same day: the LEDs' currents are red, green, blue and
infrared for film, then red, green, blue for the live picture; the sensor's sampling is the feed-through and the data point, its
drain voltage two of them. What the four counters count is not known.

The carrier's two files come with it: what it keeps of its own adjustment (`CyA<number>Aj.dat`; only its head is read here) and of
its faults (`CyA<number>Err.dat`): how often each message came up, and the last hundred with their time, which is the computer's."""

from __future__ import annotations

import struct
from dataclasses import dataclass, fields
from datetime import date, datetime
from pathlib import Path

from .requests import UNIT_FILE, UNIT_FILE_SIZE, fujifilm, in_words

GREY_LISTS = (500, 300, 300)  # places in the three lists of grey pixels
FAULTS = 100                  # places in the list of faults
PROFILE = 904                 # bytes of a colour profile, after its day
LED_NAMES = ("red", "green", "blue", "infrared", "live red", "live green", "live blue")
LED_LIMITS = (300, 200, 200, 300, 300, 200, 200)  # tenths of a mA: the most the scanner's own search gives a light; for the live ones taken to be the same

SHIPPED, OPTICS, SET_UP, LEDS, FAULT_LIST, GREY, NEGATIVE, POSITIVE, COUNTERS, DRAIN, SAMPLING = (
    0x04, 0x14, 0x1C, 0x24, 0x38, 0x358, 0x148C, 0x1818, 0x1BA4, 0x1BB8, 0x1BC0)
NOT_READ = ((0x08, 12), (0x20, 4), (0x36, 2), (0x1BB4, 4))  # stretches nothing is known of; all ff or zero on the unit seen


def _day(data: bytes, at: int) -> date | None:
    year, month, day = struct.unpack_from(">HBB", data, at)
    try:
        return date(year, month, day)
    except ValueError:  # ff ff ff ff where nothing was written, zeros in a made-up record
        return None


@dataclass(frozen=True)
class Fault:
    when: datetime | None
    code: int

    def __str__(self) -> str:
        return f"{self.when:%Y-%m-%d %H:%M} {self.code:04x}" if self.when else f"(no time) {self.code:04x}"

    def as_data(self) -> dict:
        return {"when": self.when.isoformat(timespec="seconds") if self.when else None, "code": self.code,
                "words": in_words(self.code).split(": ", 1)[1], "fujifilm": fujifilm(self.code)}


def grey_lists(data: bytes, at: int = 0) -> tuple[tuple[tuple[int, int], ...], ...]:
    """The three lists of grey pixels that begin four bytes (a day) after `at`: in the unit's record, and in the file the
    scanner offers after its own search (requests.GREY_FILE), which by Fujifilm's program is that stretch of the record."""
    grey, at = [], at + 4
    for places in GREY_LISTS:
        pairs = struct.unpack_from(f">{2 * places}H", data, at)
        listed = zip(pairs[::2], pairs[1::2], strict=True)
        grey.append(tuple(pair for pair in listed if pair not in ((0xFFFF, 0xFFFF), (0, 0))))
        at += 4 * places
    return tuple(grey)


@dataclass(frozen=True)
class Record:
    """Every field of `Luke_U_idfile.bin`. A day is None where the scanner holds none."""
    number: int
    shipped: date | None
    optics: int                      # the magnification in thousandths: 585 is 0.585
    optics_day: date | None
    set_up: date | None
    leds: tuple[int, ...]            # the LEDs' currents: red, green, blue, infrared for film; red, green, blue for the live picture
    leds_day: date | None
    faults: tuple[Fault, ...]
    grey: tuple[tuple[tuple[int, int], ...], ...]  # three lists of sensor places, as the two numbers the scanner keeps
    grey_day: date | None
    negative: bytes                  # the colour profile for negatives, as it lies there
    negative_day: date | None
    positive: bytes
    positive_day: date | None
    counters: tuple[int, int, int, int]
    drain: tuple[int, int]           # the sensor's overflow drain voltage, two numbers
    drain_day: date | None
    sampling: tuple[int, int]        # where the converter samples the sensor's signal, two numbers
    sampling_day: date | None
    not_read: tuple[bytes, ...]      # the stretches of NOT_READ

    @classmethod
    def of(cls, data: bytes) -> Record:
        if len(data) != UNIT_FILE_SIZE:
            raise ValueError(f"{UNIT_FILE} has {UNIT_FILE_SIZE} bytes, this has {len(data)}")
        faults = []
        for at in range(FAULT_LIST, FAULT_LIST + 8 * FAULTS, 8):
            entry = data[at:at + 8]
            if entry in (bytes(8), b"\xff" * 8):
                continue
            year, month, day, hour, minute, code = struct.unpack(">HBBBBH", entry)
            try:
                when = datetime(year, month, day, hour, minute)
            except ValueError:
                when = None
            faults.append(Fault(when, code))
        return cls(
            number=int.from_bytes(data[:4], "big"), shipped=_day(data, SHIPPED),
            optics=struct.unpack_from(">I", data, OPTICS)[0], optics_day=_day(data, OPTICS + 4), set_up=_day(data, SET_UP),
            leds=struct.unpack_from(">7H", data, LEDS), leds_day=_day(data, LEDS + 14),
            faults=tuple(faults), grey=grey_lists(data, GREY), grey_day=_day(data, GREY),
            negative=data[NEGATIVE + 4:NEGATIVE + 4 + PROFILE], negative_day=_day(data, NEGATIVE),
            positive=data[POSITIVE + 4:POSITIVE + 4 + PROFILE], positive_day=_day(data, POSITIVE),
            counters=struct.unpack_from(">4I", data, COUNTERS),
            drain=struct.unpack_from(">2H", data, DRAIN), drain_day=_day(data, DRAIN + 4),
            sampling=struct.unpack_from(">2H", data, SAMPLING), sampling_day=_day(data, SAMPLING + 4),
            not_read=tuple(data[at:at + size] for at, size in NOT_READ))

    def as_data(self) -> dict:
        """The record as plain data, for a page or a file: days as text, currents in mA, None where the scanner keeps nothing."""
        def day(value: date | None) -> str | None:
            return value.isoformat() if value else None

        def kept(values) -> list:
            return [None if value == 0xFFFF else value for value in values]

        return {
            "number": self.number, "shipped": day(self.shipped), "set_up": day(self.set_up),
            "optics": {"magnification": self.optics / 1000, "day": day(self.optics_day)},
            "leds": {"names": list(LED_NAMES), "mA": [None if value == 0xFFFF else value / 10 for value in self.leds],
                     "at_limit": [name for name, value, limit in zip(LED_NAMES, self.leds, LED_LIMITS, strict=True) if limit <= value < 0xFFFF],
                     "day": day(self.leds_day)},
            "drain": {"values": kept(self.drain), "day": day(self.drain_day)},
            "sampling": {"feed_through": kept(self.sampling)[0], "data": kept(self.sampling)[1], "day": day(self.sampling_day)},
            "grey": {"found": [len(listed) for listed in self.grey], "places": list(GREY_LISTS), "day": day(self.grey_day)},
            "colour": {"negative": not _blank(self.negative), "negative_day": day(self.negative_day),
                       "slide": not _blank(self.positive), "slide_day": day(self.positive_day)},
            "counters": list(self.counters), "faults": [fault.as_data() for fault in self.faults]}


CARRIER_HEAD, FAULT_KINDS, RECENT = 0x20, 259, 100  # of the carrier's files: bytes before the data, places for counts, for faults


@dataclass(frozen=True)
class Carrier:
    """What the carrier's two files say. Either may be missing."""
    number: str | None = None                    # eight digits, as in the files' names
    letter: str | None = None                    # A in the files of the carrier for strips, B in one of the carrier for mounts
    written: int | None = None                   # how often the faults were written down
    counts: tuple[tuple[int, int], ...] = ()     # message and how often, the most frequent first
    recent: tuple[Fault, ...] = ()               # the oldest first

    @classmethod
    def of(cls, adjustment: bytes | None, faults: bytes | None) -> Carrier:
        number = letter = written = None
        counts, recent = [], []
        if adjustment is not None:
            if len(adjustment) < CARRIER_HEAD + 10 or adjustment[8:10] != b"Aj" or int.from_bytes(adjustment[:4], "big") != len(adjustment):
                raise ValueError("this is not a carrier's file of its adjustment")
            number, letter = adjustment[CARRIER_HEAD:CARRIER_HEAD + 4].hex(), chr(adjustment[CARRIER_HEAD + 9])
        if faults is not None:
            size = CARRIER_HEAD + 4 * FAULT_KINDS + 4 + 12 * RECENT
            if len(faults) != size or faults[8:11] != b"Err" or int.from_bytes(faults[:4], "big") != size:
                raise ValueError("this is not a carrier's file of its faults")
            written = struct.unpack_from(">I", faults, 0x10)[0]
            pairs = struct.unpack_from(f">{2 * FAULT_KINDS}H", faults, CARRIER_HEAD)
            counts = sorted((pair for pair in zip(pairs[::2], pairs[1::2], strict=True) if pair[1] and pair[0] != 0xFFFF), key=lambda pair: -pair[1])
            ring = CARRIER_HEAD + 4 * FAULT_KINDS
            oldest = struct.unpack_from(">2H", faults, ring)[1] % RECENT
            for place in (*range(oldest, RECENT), *range(oldest)):
                entry = faults[ring + 4 + 12 * place:ring + 16 + 12 * place]
                if entry[:7] in (bytes(7), b"\xff" * 7):
                    continue
                try:
                    when = datetime.strptime(entry[:7].hex(), "%Y%m%d%H%M%S")  # written as digits: 20 26 12 27 20 49 50
                except ValueError:
                    when = None
                recent.append(Fault(when, int.from_bytes(entry[8:10], "big")))
        return cls(number, letter, written, tuple(counts), tuple(recent))

    def as_data(self) -> dict:
        return {"number": self.number, "letter": self.letter, "written": self.written,
                "counts": [{"code": code, "words": in_words(code).split(": ", 1)[1], "times": times} for code, times in self.counts],
                "recent": [fault.as_data() for fault in self.recent]}

    def sheet(self, last: int = 10) -> list[str]:
        lines = [f"Carrier {self.number or '(its adjustment file is not here)'}" + (f", kind {self.letter}" if self.letter else "")]
        if self.written is not None:
            lines.append(f"  Faults written down {self.written} times; by message, the most frequent first:")
            lines += [f"    {times:>5} x {in_words(code)}" for code, times in self.counts[:last]]
            lines.append(f"  The last {min(last, len(self.recent))} of {len(self.recent)} kept:")
            lines += [f"    {fault.when:%Y-%m-%d %H:%M:%S} {in_words(fault.code)}" if fault.when else f"    (no time) {in_words(fault.code)}" for fault in self.recent[-last:]]
        return lines


def carrier(folder: Path) -> Carrier | None:
    """Out of a session's folder: the carrier's files as the scanner gave them last. None when there are none."""
    def last(pattern: str) -> bytes | None:
        kept = sorted(folder.glob(pattern), key=lambda one: one.stat().st_mtime_ns)
        return kept[-1].read_bytes() if kept else None

    adjustment, faults = last("Cy*Aj*.dat"), last("Cy*Err*.dat")
    return None if adjustment is None and faults is None else Carrier.of(adjustment, faults)


def find(path: Path) -> Path:
    """The record itself, or the last one the scanner gave in the folder of a session."""
    if path.is_dir():
        kept = sorted(path.glob(f"{Path(UNIT_FILE).stem}*"), key=lambda one: one.stat().st_mtime_ns)
        if not kept:
            raise ValueError(f"no {UNIT_FILE} in {path}")
        return kept[-1]
    return path


def read(path: Path) -> Record:
    return Record.of(find(path).read_bytes())


def _blank(data: bytes) -> bool:
    return not data.strip(b"\xff") or not data.strip(b"\x00")


def _since(day: date | None) -> str:
    return f"of {day}" if day else "no day kept"


def sheet(record: Record) -> list[str]:
    """The record for a person to read, a line for every setting."""
    def numbers(values) -> str:
        return " ".join(str(value) for value in values)

    lines = [f"Unit {record.number}: sent out {record.shipped or 'on a day not kept'}, set up {record.set_up or 'on a day not kept'}"]
    rows = [
        ("Optics", f"{record.optics / 1000:.3f}", record.optics_day),
        ("LED currents", "R G B IR " + numbers(record.leds[:4]) + " | live " + numbers(record.leds[4:]), record.leds_day),
        ("Sensor, drain voltage", numbers(record.drain), record.drain_day),
        ("Sensor, sampling", "feed-through {} data {}".format(*record.sampling), record.sampling_day),
        ("Grey pixels", " + ".join(str(len(listed)) for listed in record.grey) + " of " + " + ".join(map(str, GREY_LISTS)), record.grey_day),
        ("Colour, negative", "none" if _blank(record.negative) else f"{len(record.negative)} bytes", record.negative_day),
        ("Colour, slide", "none" if _blank(record.positive) else f"{len(record.positive)} bytes", record.positive_day),
    ]
    lines += [f"  {name:<22} {value:<40} {_since(day)}" for name, value, day in rows]
    lines.append(f"  {'Counters':<22} {numbers(record.counters)}")
    lines.append(f"  {'Faults kept':<22} {len(record.faults)} of {FAULTS}" + "".join(f"\n    {fault}" for fault in record.faults[-10:]))
    odd = [f"+{at:#x} {kept.hex()}" for (at, _), kept in zip(NOT_READ, record.not_read, strict=True) if not _blank(kept)]
    if odd:
        lines.append("  Not read, and not empty: " + ", ".join(odd))
    return lines


NAMES = {"optics": "the optics", "leds": "the LED currents", "drain": "the sensor's drain voltage", "sampling": "the sensor's sampling",
         "grey": "the grey pixels", "negative": "the colour profile for negatives", "positive": "the colour profile for slides",
         "counters": "the counters", "faults": "the faults kept", "set_up": "the day of setting up", "shipped": "the day it was sent out",
         "number": "the unit's number", "not_read": "a stretch that is not read"}


def changes(before: Record, after: Record) -> list[str]:
    """What differs between two records of a unit, a line for each setting. The numbers are given where they are few."""
    lines = []
    for field in fields(Record):
        name = field.name.removesuffix("_day")
        old, new = getattr(before, field.name), getattr(after, field.name)
        if old == new:
            continue
        what = NAMES[name] + (", its day" if field.name.endswith("_day") else "")
        if field.name in ("grey", "faults"):
            lines.append(f"{what}: {' + '.join(str(len(o)) for o in old) if name == 'grey' else len(old)}"
                         f" -> {' + '.join(str(len(n)) for n in new) if name == 'grey' else len(new)}")
        elif isinstance(old, bytes) or field.name == "not_read":
            lines.append(f"{what}: other bytes")
        elif isinstance(old, tuple):
            lines.append(f"{what}: {' '.join(map(str, old))} -> {' '.join(map(str, new))}")
        else:
            lines.append(f"{what}: {old} -> {new}")
    return lines
