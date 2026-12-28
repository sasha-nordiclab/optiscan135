"""Recordings of an SP-500's USB traffic read back: what Fujifilm's program said to the scanner and the scanner to it.

    python -m optiscan.sp500 read RECORDING [--blocks FOLDER] [--json FILE]
    python -m optiscan.sp500 compare RECORDING RECORDING

A recording is what Wireshark saves with USBPcap on Windows or usbmon on Linux (pcapng or pcap, also gzipped), or the bytes.txt of a
session of this driver (transcript.py), so one can be laid beside the other. `read` lists every message; `--blocks` writes out the
pictures and files that went over, a fine scan also as a TIFF; `--json` writes the messages in the form of tests/sp500/sp500_trace.json.
`compare` says which numbers of which requests differ: the way to find the field that a setting of Fujifilm's program goes into.

Only the files are read. They hold the unit's number and calibration, and so does what is written from them: `local/` is the place."""

from __future__ import annotations

import argparse
import contextlib
import gzip
import json
import re
import struct
import sys
from collections import deque
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path

from . import blocks
from . import message as m
from . import requests as r
from .link import (
    ANNOUNCED,
    ANSWER,
    ANSWER_SHORT,
    CONTROL,
    DATA,
    DATA_IN,
    HEADER,
    INLINE,
    MESSAGE_IN,
    MESSAGE_OUT,
    MESSAGES,
    PACKET,
    Header,
    LinkError,
)

LONG_OUT = 0x01              # the pipe this driver never writes to: files and programs for the scanner
USB_ID = struct.pack("<HH", 0x04CB, 0x6121)
USBPCAP, USBMON = 249, 220   # link types
CONTROL_TRANSFER, BULK = 2, 3
LARGEST_BLOCK = 1 << 28      # of a pcapng file; more is a broken one


class NotARecording(Exception):
    pass


@dataclass(frozen=True)
class Transfer:
    """What went over one endpoint at once. `missing`: bytes that went over and are not in the file."""
    time: float
    device: tuple[int, int]
    endpoint: int
    kind: int
    data: bytes
    missing: int = 0


@dataclass(frozen=True)
class Seen:
    """One message, put together. `body` ends early when `missing` is not 0."""
    number: int
    time: float
    host: bool
    channel: int
    kind: int
    count: int
    length: int
    body: bytes
    missing: int = 0


# ---- files

def _take(file, size: int) -> bytes:
    data = file.read(size)
    if len(data) != size:
        raise EOFError
    return data


def _pcapng(file) -> Iterator[tuple[int, float, bytes, int]]:
    """Link type, time, the packet, bytes cut off it."""
    order, interfaces = "<", []
    while True:
        head = file.read(8)
        if not head:
            return
        if len(head) < 8:
            raise EOFError
        if head[:4] == b"\n\r\r\n":  # a section, which says the order of the bytes
            magic = _take(file, 4)
            order = {b"\x4d\x3c\x2b\x1a": "<", b"\x1a\x2b\x3c\x4d": ">"}.get(magic)
            if order is None:
                raise NotARecording("a pcapng file with a broken section")
            interfaces = []
            size = struct.unpack(order + "I", head[4:])[0] - 12
            kind = None
        else:
            kind, size = struct.unpack(order + "2I", head)
            size -= 8
        if not 4 <= size <= LARGEST_BLOCK:
            raise NotARecording(f"a pcapng file with a block of {size} bytes")
        body = _take(file, size)[:-4]
        if kind == 1:
            link, = struct.unpack_from(order + "H", body)
            tick, begin, at = 1e-6, 0, 8
            while at + 4 <= len(body):
                option, length = struct.unpack_from(order + "2H", body, at)
                value = body[at + 4:at + 4 + length]
                if option == 0:
                    break
                if option == 9 and value:
                    tick = 2.0 ** -(value[0] & 0x7F) if value[0] & 0x80 else 10.0 ** -value[0]
                elif option == 14 and length == 8:
                    begin, = struct.unpack(order + "q", value)
                at += 4 + (length + 3 & ~3)
            interfaces.append((link, tick, begin))
        elif kind == 6:
            which, high, low, kept, whole = struct.unpack_from(order + "5I", body)
            if which >= len(interfaces):
                raise NotARecording("a pcapng file with a packet of no interface")
            link, tick, begin = interfaces[which]
            yield link, begin + (high << 32 | low) * tick, body[20:20 + kept], whole - kept


def _pcap(file, magic: bytes) -> Iterator[tuple[int, float, bytes, int]]:
    order, tick = {b"\xd4\xc3\xb2\xa1": ("<", 1e-6), b"\xa1\xb2\xc3\xd4": (">", 1e-6), b"\x4d\x3c\xb2\xa1": ("<", 1e-9), b"\xa1\xb2\x3c\x4d": (">", 1e-9)}[magic]
    link = struct.unpack(order + "5I", _take(file, 20))[4] & 0xFFFF
    while head := file.read(16):
        if len(head) < 16:
            raise EOFError
        seconds, parts, kept, whole = struct.unpack(order + "4I", head)
        if kept > LARGEST_BLOCK:
            raise NotARecording(f"a pcap file with a packet of {kept} bytes")
        yield link, seconds + parts * tick, _take(file, kept), whole - kept


def _usbpcap(time: float, packet: bytes) -> Transfer | None:
    """Data to the scanner is in the record of the request, data from it in that of its end."""
    if len(packet) < 27:
        return None
    size, _, _, _, info, bus, device, endpoint, kind, length = struct.unpack_from("<HQIHBHHBBI", packet)
    if size < 27 or bool(endpoint & 0x80 or kind == CONTROL_TRANSFER) != bool(info & 1):
        return None
    data = packet[size:size + length]
    return Transfer(time, (bus, device), endpoint, kind, data, length - len(data))


def _usbmon(time: float, packet: bytes) -> Transfer | None:
    if len(packet) < 64:
        return None
    _, event, kind, endpoint, device, bus = struct.unpack_from("=Q4BH", packet)
    length, = struct.unpack_from("=I", packet, 32)
    if chr(event) != ("C" if endpoint & 0x80 or kind == CONTROL_TRANSFER else "S"):
        return None
    data = packet[64:64 + length]
    return Transfer(time, (bus, device), endpoint, kind, data, length - len(data))


def _transcript(path: Path) -> Iterator[Transfer]:
    """A session of this driver. A new file begins when the scanner comes back to USB, so each is one device."""
    bulk = path.with_name(path.name + ".bulk")
    with path.open(encoding="utf-8") as lines, (bulk.open("rb") if bulk.exists() else contextlib.nullcontext()) as long:
        for line in lines:
            time, way, *rest = line.split(None, 4)
            if way not in "<>" or len(rest) < 2:
                continue
            endpoint, length, what = int(rest[0], 16), int(rest[1]), rest[2].strip() if len(rest) > 2 else ""
            if what.startswith("@"):
                data = b""
                if long is not None:
                    long.seek(int(what[1:]))
                    data = long.read(length)
            else:
                data = bytes.fromhex(what)
            yield Transfer(float(time), (0, 0), endpoint, BULK, data, length - len(data))


class Recording:
    """`notes` fills with what is odd in the file while `messages` is gone through."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self.notes: list[str] = []
        with self._opened() as file:
            self._magic = file.read(4)
        known = self._magic in (b"\n\r\r\n", b"\xd4\xc3\xb2\xa1", b"\xa1\xb2\xc3\xd4", b"\x4d\x3c\xb2\xa1", b"\xa1\xb2\x3c\x4d")
        if not known and not re.fullmatch(rb"\d+\.\d*", self._magic):
            raise NotARecording(f"{self.path.name} is neither pcapng nor pcap nor the bytes of a session")
        self._ours = not known

    def _opened(self):
        with self.path.open("rb") as file:
            packed = file.read(2) == b"\x1f\x8b"
        return gzip.open(self.path) if packed else self.path.open("rb")

    def _note(self, words: str) -> None:
        if words not in self.notes:
            self.notes.append(words)

    def _all(self) -> Iterator[Transfer]:
        if self._ours:
            yield from _transcript(self.path)
            return
        with self._opened() as file:
            packets = _pcapng(file) if self._magic == b"\n\r\r\n" else _pcap(file, file.read(4))
            try:
                for link, time, packet, cut in packets:
                    if link not in (USBPCAP, USBMON):
                        self._note(f"packets of another kind (link type {link}) are passed over")
                        continue
                    transfer = (_usbpcap if link == USBPCAP else _usbmon)(time, packet)
                    if transfer is not None:
                        yield transfer
                    if cut:
                        self._note("packets were cut when they were recorded: Snapshot length in USBPcap's options has to be larger (docs/sp500.md, Recordings read back)")
            except (EOFError, struct.error):
                self._note("the file ends in the middle of a packet")

    def devices(self) -> set[tuple[int, int]]:
        """Those that are an SP-500: they said so, or, where the recording began later, they talk like one."""
        if self._ours:
            return {(0, 0)}
        said, talk = {}, set()
        for transfer in self._all():
            if transfer.kind == CONTROL_TRANSFER:
                if _descriptor(transfer):
                    said[transfer.device] = transfer.data[8:12] == USB_ID
            elif transfer.kind == BULK and transfer.endpoint in (MESSAGE_OUT, MESSAGE_IN) and _header(transfer.data):
                talk.add(transfer.device)
        return {device for device in {*said, *talk} if said.get(device, device in talk)}

    def transfers(self) -> Iterator[Transfer]:
        """The scanner's: what went over its pipes, and each time it told Windows what it is, which it does on coming to USB."""
        scanner = self.devices()
        if not scanner:
            raise NotARecording(f"no SP-500 in {self.path.name}: was the root hub recorded that it hangs on?")
        for transfer in self._all():
            if transfer.device in scanner and (_descriptor(transfer) or transfer.kind == BULK and len(transfer.data) + transfer.missing):
                yield transfer

    def messages(self) -> Iterator[Seen]:
        begin, device, number, pipes = None, None, 0, {}
        for transfer in self.transfers():
            begin = transfer.time if begin is None else begin
            if transfer.device != device or transfer.kind == CONTROL_TRANSFER:  # the scanner has come to USB, anew perhaps
                self._unfinished(pipes)
                device, pipes = transfer.device, {}
            if transfer.kind == CONTROL_TRANSFER:
                continue
            host = not transfer.endpoint & 0x80
            pipe = pipes.setdefault(host, _Pipe(self._note))
            if transfer.endpoint not in (MESSAGE_OUT, MESSAGE_IN, DATA_IN, LONG_OUT):
                self._note(f"{'the program wrote to' if host else 'data came from'} endpoint {transfer.endpoint:#04x}, which nobody was seen to use")
                continue
            if transfer.endpoint == LONG_OUT:
                self._note("THE PROGRAM SENT SOMETHING LONG TO THE SCANNER (endpoint 0x01): a file, or a new program for it")
            at = transfer.time - begin
            for time, header, body, missing in (pipe.short if transfer.endpoint in (MESSAGE_OUT, MESSAGE_IN) else pipe.long)(at, transfer):
                number += 1
                yield Seen(number, time, host, header.channel, header.kind, header.number, header.length, body, missing)
        self._unfinished(pipes)

    def _unfinished(self, pipes: dict[bool, _Pipe]) -> None:
        for pipe in pipes.values():
            for time, header, body, _ in (*([pipe.open] if pipe.open else []), *pipe.announced):
                self._note(f"a message of {header.length} bytes begun at {time:.3f} s did not end: {len(body)} came")


def _descriptor(transfer: Transfer) -> bool:
    return transfer.kind == CONTROL_TRANSFER and len(transfer.data) >= 12 and transfer.data[:2] == b"\x12\x01"


def _header(data: bytes) -> Header | None:
    try:
        return Header.unpack(data)
    except LinkError:
        return None


class _Pipe:
    """The messages of one side out of its transfers."""

    def __init__(self, note):
        self._note = note
        self.open = None            # a short message of which more is to come: time, header, body, missing
        self.announced = deque()    # long ones: the same
        self._stray = False
        self._numbers: dict[int, int] = {}  # by channel: of the last message begun

    def short(self, at: float, transfer: Transfer):
        data, missing = transfer.data, transfer.missing
        while data or missing:
            if self.open is None:
                header = _header(data)
                if header is None:
                    self._note(f"not a header at {at:.3f} s: {data[:16].hex()}")
                    return
                data = data[HEADER.size:]
                if header.kind in (INLINE, ANNOUNCED):
                    self._counted(at, header)
                    yield from self._given_up(at, header.channel)
                if header.kind == ANNOUNCED:
                    self.announced.append([at, header, bytearray(), 0])
                    continue
                if header.kind != INLINE:
                    if header.kind != ANSWER:
                        self._note(f"a header of kind {header.kind}{' (no room for a message)' if header.kind == ANSWER_SHORT else ''} at {at:.3f} s")
                    continue
                self.open = [at, header, bytearray(), 0]
            data, missing = self._fill(self.open, data, missing)
            time, header, body, lost = self.open
            if len(body) + lost < header.length:
                return
            self.open = None
            yield time, header, bytes(body), lost

    def _counted(self, at: float, header: Header) -> None:
        """USBPcap leaves out what finds no room in its buffer and writes nothing about it; the numbers of the messages tell."""
        last = self._numbers.get(header.channel)
        self._numbers[header.channel] = header.number
        if last is not None and header.number not in (last + 1 & 0xFF, 1):  # 1: the other side began anew
            self._note(f"messages are missing before {at:.3f} s: number {header.number} follows {last} on channel {header.channel}")

    def _given_up(self, at: float, channel: int):
        """A side ends one message of a channel before it begins the next: what a long one still wants by then was not recorded.
        Waiting on for it would put what comes next in its place."""
        for message in [message for message in self.announced if message[1].channel == channel]:
            time, header, body, _ = message
            if message is self.announced[0]:
                self._stray = False
            self.announced.remove(message)
            self._note(f"a long message of {header.length} bytes begun at {time:.3f} s has holes: {len(body)} were recorded")
            yield time, header, bytes(body), header.length - len(body)

    def long(self, at: float, transfer: Transfer):
        data, missing = transfer.data, transfer.missing
        while data or missing:
            if not self.announced:
                self._note(f"{len(data) + missing} bytes that nobody announced at {at:.3f} s")
                return
            message = self.announced[0]
            time, header, body, _ = message
            if not body and not self._stray and not missing and len(data) < PACKET <= header.length:  # as link.py does
                self._stray = True
                self._note(f"{len(data)} stray bytes before a long message at {at:.3f} s")
                return
            data, missing = self._fill(message, data, missing)
            if len(body) + message[3] < header.length:
                return
            self.announced.popleft()
            self._stray = False
            yield time, header, bytes(body), message[3]

    @staticmethod
    def _fill(message: list, data: bytes, missing: int) -> tuple[bytes, int]:
        """Put what belongs to a message into it; what is left over. Bytes cut off a transfer are its last."""
        _, header, body, lost = message
        room = header.length - len(body) - lost
        body += data[:room]
        gone = min(missing, room - len(data[:room]))
        message[3] += gone
        return data[room:], missing - gone


# ---- what they say

def _known(code: int) -> bool:
    return code in m.CODES or m.asked_by(code) != 0 or m.is_code(code, m.NOTIFY) or m.is_code(code, m.RESOLVE)


def _in_words(message: m.Message) -> str:
    """What this driver understands of a body, "" for nothing."""
    code, body = message.code, message.body
    if m.is_code(code, m.NOTIFY) or m.is_code(code, m.RESOLVE):
        return " ".join(m.OBJECTS.get(n, f"{n:04x}") for n in m.unpack_objects(body))
    if code == m.FINE:
        scan = r.Fine.unpack(body)
        usual = r.Fine(scan.frame, scan.light)
        return f"frame {scan.frame}, light {scan.light}" + "".join(
            f", {name} {value}" for name, value in asdict(scan).items() if name not in ("frame", "light") and value != getattr(usual, name))
    if code == m.STATE:
        state = r.State.unpack(body)
        return (f"stage {state.stage}, film {r.FILM.get(state.film, state.film)}, light {'warm' if state.ready else 'not warm'}"
                f"{', calibration wanted' if state.calibration_wanted else ''}{', carrier lost' if state.carrier_lost else ''}")
    if code in (m.MESSAGE_SHOW, m.MESSAGE_CLEAR):
        return r.in_words(r.shown(message)[1])
    if code == m.PREVIEW_DONE:
        done = r.PreviewDone.unpack(body)
        return f"frame {done.frame} at {done.place}, density {done.density}, {len(done.areas)} pictures{', the last' if done.last else ''}"
    if code == m.UPLOAD:
        return r.Upload.unpack(body).name
    if code == m.reply_to(m.VERSIONS):
        said = r.Versions.unpack(body)
        return f"application {'running' if said.application else 'not started'}: {said.main} | {said.signal} | {said.mechanics}"
    if code == m.reply_to(m.FINE):
        done = r.FineDone.unpack(message)
        return f"frame {done.frame}, {done.picture.blocks if done.picture else 0} shots, light {done.light}"
    if code == m.INITIALISE:
        return f"counters {struct.unpack_from('>4I', body, 12)}, flag {struct.unpack_from('>I', body, 28)[0]}, day {body[32:36].hex()}"
    return ""


def describe(seen: Seen) -> str:
    """A message in one line, or two with its body."""
    line = f"{seen.number:5} {seen.time:9.3f} {'>' if seen.host else '<'} "
    lost = f" [{seen.missing} bytes were not recorded]" if seen.missing else ""
    if seen.channel == CONTROL and not seen.missing and len(seen.body) >= 12:
        words = struct.unpack(f">{len(seen.body) // 4}I", seen.body[:len(seen.body) & ~3])
        about = {blocks.READ: "read", blocks.READ_DONE: "done", blocks.RELEASE: "let go"}.get(words[0], f"kind {words[0]}")
        where = {blocks.READ: lambda: f", tag {words[4]:#010x}, {words[5]} bytes, block {words[7]} of {words[6]}",
                 blocks.RELEASE: lambda: f", tag {words[4]:#010x}, block {words[6]} of {words[5]}"}.get(words[0])
        with contextlib.suppress(IndexError):
            about += where() if where else ""
        return f"{line}block: {about}, exchange {words[1]}, status {words[2]}{lost}"
    if seen.channel != MESSAGES:
        return f"{line}{'block' if seen.channel == DATA else f'channel {seen.channel}'}: {seen.length} bytes{lost}"
    try:
        message = m.Message.unpack(seen.body)
    except ValueError as e:
        return f"{line}{e}{lost}"
    try:
        words = _in_words(message)
    except (ValueError, struct.error, r.ScannerError, blocks.BlockError) as e:
        words = f"not as expected: {e}"
    strange = "" if _known(message.code) else "  ??? not known to this driver"
    return f"{line}{message}{strange}{f': {words}' if words else ''}{lost}" + (f"\n{'':18}{message.body.hex(' ', -4)}" if message.body else "")


class Pictures:
    """The blocks of a recording as files, named by the message that offered them."""

    def __init__(self, folder: Path):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        self._names: dict[int, tuple[str, int]] = {}  # by tag: name, and how much of a block is used
        self._asked: deque[tuple[int, int]] = deque()
        self._scans: dict[int, r.Fine] = {}
        self._fines: dict[int, tuple[r.Fine | None, int, dict[int, bytes], str]] = {}  # tag: scan, shots, those that came, name

    def take(self, seen: Seen) -> list[str]:
        """The names of the files written for this message."""
        if seen.missing:
            if seen.channel == DATA and not seen.host and self._asked:
                self._asked.popleft()
            return []
        if seen.channel == DATA or seen.host and seen.kind == ANNOUNCED:
            return self._block(seen)
        if seen.channel == CONTROL:
            words = struct.unpack(f">{len(seen.body) // 4}I", seen.body[:len(seen.body) & ~3])
            if seen.host and len(words) >= 8 and words[0] == blocks.READ:
                self._asked.append((words[4], words[7]))
            elif seen.host and len(words) >= 7 and words[0] == blocks.RELEASE and (words[4], words[6]) in self._asked:
                self._asked.remove((words[4], words[6]))  # it was asked for and did not come
            return []
        if seen.channel == MESSAGES:
            with contextlib.suppress(ValueError, struct.error, r.ScannerError, blocks.BlockError):
                self._message(seen.number, m.Message.unpack(seen.body))
        return []

    def _message(self, number: int, message: m.Message) -> None:
        code, body = message.code, message.body
        if code == m.FINE:
            self._scans.pop(struct.unpack_from(">I", body, 8)[0], None)  # an earlier one, should this not be understood
            scan = r.Fine.unpack(body)
            self._scans[scan.frame] = scan
        elif code == m.UPLOAD:
            offered = r.Upload.unpack(body)
            self._name(offered.area, re.sub(r"[^\w.-]", "_", offered.name))
        elif code == m.PREVIEW_DONE:
            done = r.PreviewDone.unpack(body)
            for area, which in zip(done.areas, ("", "-second"), strict=False):
                self._name(area, f"preview-{done.frame:02}{which}")
        elif code == m.reply_to(m.LIVE_GET):
            area = r.live_area(message)
            if area is not None:
                self._name(area, "live")
        elif code == m.reply_to(m.FINE):
            done = r.FineDone.unpack(message)
            name = f"fine-{done.frame:02}"
            if done.small is not None:
                self._name(done.small, f"{name}-small")
            if done.picture is not None:
                self._name(done.picture, f"{name}-shot")
                self._fines[done.picture.tag] = (self._scans.get(done.frame), done.picture.blocks, {}, f"{number:05}-{name}")

    def _name(self, area: blocks.Area, name: str) -> None:
        self._names[area.tag] = name, area.used

    def _block(self, seen: Seen) -> list[str]:
        if seen.host:
            name = f"{seen.number:05}-to-the-scanner.bin"
            (self.folder / name).write_bytes(seen.body)
            return [name]
        tag, block = self._asked.popleft() if self._asked else (0, 0)
        name, used = self._names.get(tag, (f"tag-{tag:08x}", seen.length))
        body = seen.body[:used]
        name = f"{seen.number:05}-{name}" + (f"-{block}" if name.endswith("-shot") or block > 1 else "") + ("" if "." in name else ".bin")
        (self.folder / name).write_bytes(body)
        scan, shots, came, picture = self._fines.get(tag, (None, 0, {}, ""))
        if scan is None:
            return [name]
        came[block] = body
        if len(came) < shots:
            return [name]
        del self._fines[tag]
        (self.folder / f"{picture}.json").write_text(json.dumps(asdict(scan), indent=1), encoding="utf-8")
        from .session import write_picture
        return [name, f"{picture}.json", write_picture(self.folder / f"{picture}.tif", scan, [came[n] for n in sorted(came)])]


def _asked_for(recording: Recording) -> dict[tuple[int, int], list[bytes]]:
    """The bodies of the program's requests, by addressee and code, each different one once."""
    found: dict[tuple[int, int], list[bytes]] = {}
    for seen in recording.messages():
        if not seen.host or seen.channel != MESSAGES or seen.missing:
            continue
        with contextlib.suppress(ValueError):
            message = m.Message.unpack(seen.body)
            if message.sender == m.SCAN_PROGRAM and not message.code & 0x4000:
                bodies = found.setdefault((message.to, message.code), [])
                if message.body not in bodies:
                    bodies.append(message.body)
    return found


def compare(one: Recording, other: Recording) -> Iterator[str]:
    """What the program asked for in one and not in the other, number by number: a line for each that differs."""
    first, second = _asked_for(one), _asked_for(other)
    for key in sorted({*first, *second}):
        to, code = key
        name = f"{m.called(code)} to {m.OBJECTS.get(to, f'{to:04x}')}"
        if key not in first or key not in second:
            yield f"{name}: only in {(one if key in first else other).path.name}"
            continue
        lengths = [sorted({len(body) for body in side[key]}) for side in (first, second)]
        if lengths[0] != lengths[1]:
            yield f"{name}: {lengths[0]} bytes in the first, {lengths[1]} in the second"
        for at in range(0, max(lengths[0][-1], lengths[1][-1]), 4):
            had, has = ({body[at:at + 4].hex() for body in side[key] if len(body) > at} for side in (first, second))
            if had != has and had and has:
                yield f"{name} +{at:#04x}: {' '.join(sorted(had))} -> {' '.join(sorted(has))}"


def main(argv: list[str], out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="python -m optiscan.sp500", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    read = commands.add_parser("read", help="list the messages of a recording")
    read.add_argument("recording", type=Path)
    read.add_argument("--blocks", type=Path, metavar="FOLDER", help="write the pictures and files that went over")
    read.add_argument("--json", type=Path, metavar="FILE", help="write the messages in the form of tests/sp500/sp500_trace.json")
    beside = commands.add_parser("compare", help="which numbers of the program's requests differ between two recordings")
    beside.add_argument("recording", type=Path)
    beside.add_argument("other", type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "compare":
            both = Recording(args.recording), Recording(args.other)
            count = 0
            for line in compare(*both):
                count += 1
                print(line, file=out)
            if not count:
                print("The program asked for the same in both", file=out)
            for recording in both:
                for note in recording.notes:
                    print(f"! {recording.path.name}: {note}", file=out)
            return 0
        recording = Recording(args.recording)
        pictures = Pictures(args.blocks) if args.blocks else None
        rows, strange, count = [], {}, 0
        for seen in recording.messages():
            count += 1
            print(describe(seen), file=out)
            if pictures is not None:
                for name in pictures.take(seen):
                    print(f"{'':18}{name}", file=out)
            if args.json:
                rows.append([seen.number, round(seen.time, 3), "host" if seen.host else "scanner", seen.channel, seen.kind, seen.count, seen.length,
                             None if seen.kind == ANNOUNCED or seen.missing else seen.body.hex()])
            if seen.channel == MESSAGES and len(seen.body) >= m.HEAD.size:
                code = m.HEAD.unpack_from(seen.body)[2]
                if not _known(code):
                    strange[code] = strange.get(code, 0) + 1
        if args.json:
            text = ",\n".join(json.dumps(row) for row in rows)
            args.json.write_text(f'{{"about": {json.dumps([f"Read from {args.recording.name}"])},\n"messages": [\n{text}\n]}}\n', encoding="utf-8")
        print(f"{count} messages", file=out)
        if strange:
            print("Codes not known to this driver: " + ", ".join(f"{code:#06x} ({n})" for code, n in sorted(strange.items())), file=out)
        for note in recording.notes:
            print(f"! {note}", file=out)
        return 0
    except (NotARecording, OSError) as e:
        print(e, file=out)
        return 1
