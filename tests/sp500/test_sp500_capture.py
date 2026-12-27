"""Recordings of an SP-500's traffic read back (optiscan/sp500/capture.py). The files are made here, of the transfers of a session
with the scanner made of code and of the recorded exchange (tests/sp500/sp500_trace.json), in the forms USBPcap and usbmon write. One file
of Wireshark 2.2.6 and USBPcap, of another device, was read by hand on 2026-12-27 and gave the bytes tcpdump gives; what was seen in
it is made here too: a status that means nothing in every request, and the three stages of a control transfer."""

import gzip
import io
import json
import struct
import tempfile
import unittest
from pathlib import Path

from optiscan.sp500 import __main__ as command
from optiscan.sp500 import capture as c
from optiscan.sp500 import message as m
from optiscan.sp500 import requests as r
from optiscan.sp500.link import (
    ANNOUNCED,
    CONTROL,
    DATA,
    DATA_IN,
    INLINE,
    MESSAGE_IN,
    MESSAGE_OUT,
    MESSAGES,
    Header,
)
from optiscan.sp500.session import Session
from optiscan.sp500.simulated import COUNTERS, NUMBER, SET_UP, Paced, Scanner

TRACE = json.loads((Path(__file__).parent / "sp500_trace.json").read_text(encoding="utf-8"))["messages"]
DESCRIPTOR = bytes.fromhex("120100020000004b") + struct.pack("<HH", 0x04CB, 0x6121) + bytes(6)
SMALL = (148, 118, 240, 40)
# What the published exchange lacks: some of its first moments, and the fine scans, for which VMware wrote no log
GAPS = [f"messages are missing before {time} s: number {number} follows {last} on channel {channel}" for time, number, last, channel in (
    ("0.003", 6, 2, 0), ("350.362", 90, 30, 1), ("350.363", 45, 15, 1), ("350.374", 59, 52, 0), ("350.979", 67, 59, 0))]


def usbpcap(device, endpoint, kind, data, end, cut=0, size=27):
    head = struct.pack("<HQIHBHHBBI", size, 7, 0 if end else 0x899AADE0, 9, int(end), 1, device, endpoint, kind, len(data))
    return head + bytes(size - 27) + data[:len(data) - cut]


def usbmon(device, endpoint, kind, data, end, cut=0, size=0):
    return struct.pack("=QBBBBHBBqiiII", 7, ord("C" if end else "S"), kind, endpoint, device, 1, 0, 0, 0, 0, 0, len(data),
                       len(data) - cut).ljust(64, b"\0") + data[:len(data) - cut]


def pcapng(packets, link=249, order="<", tick=6):
    def block(kind, body):
        body += bytes(-len(body) % 4)
        return struct.pack(order + "2I", kind, len(body) + 12) + body + struct.pack(order + "I", len(body) + 12)
    out = [block(0x0A0D0D0A, struct.pack(order + "IHHq", 0x1A2B3C4D, 1, 0, -1)),
           block(1, struct.pack(order + "HHI", link, 0, 0x40000) + struct.pack(order + "HHB3x", 9, 1, tick) + struct.pack(order + "HH", 0, 0))]
    for time, packet, cut in packets:
        when = round(time * 10 ** tick)
        out.append(block(6, struct.pack(order + "5I", 0, when >> 32, when & 0xFFFFFFFF, len(packet), len(packet) + cut) + packet))
    return b"".join(out)


def pcap(packets, link=249, order="<"):
    out = [struct.pack(order + "IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 0xFFFF, link)]
    for time, packet, cut in packets:
        out.append(struct.pack(order + "4I", int(time), round(time % 1 * 1e6), len(packet), len(packet) + cut) + packet)
    return b"".join(out)


def packets(transfers, form=usbpcap, device=5, begin=1000.0):
    """`transfers`: time, endpoint, data. With the other half of each request, which has no data, and the descriptor."""
    yield begin, form(device, 0x00, 2, bytes.fromhex("8006000100001200"), False, size=28), 0
    yield begin, form(device, 0x80, 2, DESCRIPTOR, True, size=28), 0
    yield begin, form(device, 0x80, 2, b"", True, size=28), 0
    for time, endpoint, data in transfers:
        there = bool(endpoint & 0x80)
        if there:
            yield begin + time, form(device, endpoint, 3, b"", False), 0
        yield begin + time, form(device, endpoint, 3, data, there), 0
        if not there:
            yield begin + time, form(device, endpoint, 3, b"", True), 0


def inline(body, number=1, channel=MESSAGES):
    return Header(channel, INLINE, number, len(body)).pack() + body


def asked(code, body):
    return inline(m.Message(m.SCAN_PROGRAM, m.MAIN, code, body).pack())


class Files(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def file(self, data, name="a.pcapng"):
        path = self.folder / name
        path.write_bytes(data)
        return path

    def read(self, data):
        recording = c.Recording(self.file(data))
        return list(recording.messages()), recording.notes

    def run_it(self, *args):
        out = io.StringIO()
        code = command.main([str(arg) for arg in args], out)
        return code, out.getvalue()


class TheRecordedExchange(Files):
    """Every message published of the real one, put into each kind of file and read out of it."""

    def setUp(self):
        super().setUp()
        self.rows = [row for row in TRACE if row[7] is not None and row[4] == INLINE]
        self.transfers = [(row[1], MESSAGE_OUT if row[2] == "host" else MESSAGE_IN, inline(bytes.fromhex(row[7]), row[5], row[3])) for row in self.rows]

    def test_in_every_form(self):
        a, b = list(packets(self.transfers)), list(packets(self.transfers, usbmon))
        forms = {"pcapng": pcapng(a), "big-endian": pcapng(a, order=">"), "nanoseconds": pcapng(a, tick=9), "pcap": pcap(a), "pcap big-endian": pcap(a, order=">"),
                 "usbmon": pcapng(b, 220), "packed": gzip.compress(pcapng(a))}
        for name, data in forms.items():
            with self.subTest(name):
                seen, notes = self.read(data)
                self.assertEqual([[s.time, s.host, s.channel, s.count, s.length, s.body.hex()] for s in seen],
                                 [[self.approx(row[1], s.time), row[2] == "host", row[3], row[5], row[6], row[7]] for row, s in zip(self.rows, seen, strict=True)])
                self.assertEqual(notes, GAPS)

    def approx(self, wanted, got):
        self.assertAlmostEqual(wanted, got, 3)
        return got

    def test_everything_in_it_is_known_and_understood(self):
        code, said = self.run_it("read", self.file(pcapng(packets(self.transfers))), "--json", self.folder / "out.json")
        self.assertEqual(code, 0)
        for words in ("???", "not as expected", "not known"):
            self.assertNotIn(words, said)
        self.assertEqual([line[2:] for line in said.splitlines() if line.startswith("! ")], GAPS)
        for words in ("counters (1200, 340, 5, 678)", "application running", "film frames found", "block: let go"):
            self.assertIn(words, said)
        rows = json.loads((self.folder / "out.json").read_text(encoding="utf-8"))["messages"]
        self.assertEqual([row[2:] for row in rows], [row[2:] for row in self.rows])


class ASession(Files):
    def setUp(self):
        super().setUp()
        self.session = Session(Paced(Scanner(), 1e6).open, self.folder / "s", lambda words: None, r.UnitRecord(COUNTERS, SET_UP, NUMBER), sleep=lambda seconds: None)
        self.addCleanup(self.session.close)
        self.session.begin()

    def upto(self, *steps):
        for step in ("start", "power", "init", "calibrate", *steps):
            if step == "film":
                self.session.client.aside(lambda: self.session._pipes.scanner.insert(2))
            self.session.run(step)

    def test_its_own_bytes_and_wiresharks_say_the_same_and_the_pictures_come_out_whole(self):
        self.upto("film", "preview", "focus")
        self.session.run("fine", 2, window=SMALL)
        self.session.close()
        kept = self.folder / "s"
        ours = c.Recording(kept / "bytes-2.txt")
        first = list(ours.messages())
        self.assertEqual(ours.notes, [])
        transfers = [(t.time, t.endpoint, t.data) for t in ours.transfers()]
        theirs, notes = self.read(pcapng(packets(transfers)))
        self.assertEqual(notes, [])
        self.assertEqual([(s.host, s.channel, s.count, s.body) for s in first], [(s.host, s.channel, s.count, s.body) for s in theirs])

        code, said = self.run_it("read", self.folder / "a.pcapng", "--blocks", self.folder / "out")
        self.assertEqual(code, 0)
        self.assertNotIn("! ", said)
        out = {path.name.split("-", 1)[1]: path.read_bytes() for path in (self.folder / "out").iterdir()}
        for name, same in (("Luke_U_idfile.bin", "Luke_U_idfile.bin"), ("preview-02.bin", "preview-02.bin"), ("fine-02-small.bin", "scan-01-frame-02-small.bin"),
                           ("fine-02-shot-1.bin", "scan-01-frame-02-shot-1.bin"), ("fine-02-shot-4.bin", "scan-01-frame-02-shot-4.bin"),
                           ("fine-02.tif", "scan-01-frame-02.tif")):
            with self.subTest(name):
                self.assertEqual(out[name], (kept / same).read_bytes())
        self.assertEqual(json.loads(out["fine-02.json"])["window"], list(SMALL))
        self.assertFalse([name for name in out if name.startswith("tag-")])


class OddFiles(Files):
    def test_two_devices_and_the_scanner_come_back(self):
        hello = [(0.0, MESSAGE_OUT, inline(b"first"))]
        again = [(9.0, MESSAGE_OUT, inline(b"again"))]
        other = [(1.0, usbpcap(9, 0x80, 2, DESCRIPTOR[:8] + b"\1\2\3\4" + bytes(6), True, size=28), 0), (1.0, usbpcap(9, MESSAGE_OUT, 3, inline(b"a disk"), False), 0)]
        for device in (6, 5):  # Windows may give it the address it had
            seen, notes = self.read(pcapng([*packets(hello), *other, *packets(again, device=device)]))
            self.assertEqual(([s.body for s in seen], notes), ([b"first", b"again"], []))

    def test_what_was_under_way_when_it_went_does_not_shift_what_comes_after(self):
        lost = [(0.0, MESSAGE_IN, Header(DATA, ANNOUNCED, 1, 5000).pack()), (0.1, DATA_IN, bytes(512))]
        after = [(9.0, MESSAGE_IN, Header(DATA, ANNOUNCED, 1, 6000).pack()), (9.1, DATA_IN, b"b" * 4096), (9.2, DATA_IN, b"b" * 1904)]
        seen, notes = self.read(pcapng([*packets(lost), *packets(after)]))
        self.assertEqual([s.body for s in seen], [b"b" * 6000])
        self.assertEqual(notes, ["a message of 5000 bytes begun at 0.000 s did not end: 512 came"])

    def test_a_recording_begun_late_has_no_descriptor(self):
        late = list(packets([(0.0, MESSAGE_OUT, inline(b"late"))]))[3:]
        self.assertEqual([s.body for s in self.read(pcapng(late))[0]], [b"late"])

    def test_packets_cut_by_the_limit_of_wireshark(self):
        announced, block = Header(DATA, ANNOUNCED, 1, 6000).pack(), b"x" * 6000
        seen, notes = self.read(pcapng([*packets([(0.0, MESSAGE_IN, announced)]), (1001.0, usbpcap(5, DATA_IN, 3, block, True, cut=5000), 5000),
                                        *list(packets([(2.0, MESSAGE_IN, inline(b"next", 2))]))[3:]]))
        self.assertEqual([(len(s.body), s.missing) for s in seen], [(1000, 5000), (4, 0)])
        self.assertIn("Snapshot length", notes[0])

    def test_pieces_usbpcap_had_no_room_for_do_not_shift_what_comes_after(self):
        def block(at, number, letter, pieces):
            return [(at, MESSAGE_IN, Header(DATA, ANNOUNCED, number, 6000).pack()), *((at + 0.1, DATA_IN, letter * size) for size in pieces)]
        for pieces in ((2048, 1904), ()):
            with self.subTest(pieces):
                seen, notes = self.read(pcapng(packets([*block(0, 1, b"a", pieces), *block(1, 2, b"b", (2048, 2048, 1904))])))
                self.assertEqual([(s.body, s.missing) for s in seen], [(b"a" * sum(pieces), 6000 - sum(pieces)), (b"b" * 6000, 0)])
                self.assertEqual(notes, [f"a long message of 6000 bytes begun at 0.000 s has holes: {sum(pieces)} were recorded"])

    def test_messages_left_out_are_told_by_their_numbers(self):
        numbers = (254, 255, 0, 1, 2, 5, 1)
        _, notes = self.read(pcapng(packets([(i, MESSAGE_IN, inline(b"x", n)) for i, n in enumerate(numbers)])))
        self.assertEqual(notes, ["messages are missing before 5.000 s: number 5 follows 2 on channel 0"])

    def test_a_file_that_ends_in_the_middle(self):
        whole = pcapng(packets([(0.0, MESSAGE_OUT, inline(b"one")), (1.0, MESSAGE_OUT, inline(b"two"))]))
        for cut in (3, 40, 150):
            with self.subTest(cut):
                seen, notes = self.read(whole[:-cut])
                self.assertEqual(seen[0].body, b"one")
                self.assertIn("the file ends in the middle of a packet", notes)

    def test_something_long_sent_to_the_scanner_is_shouted_about_and_kept(self):
        program = b"p" * 9000
        path = self.file(pcapng(packets([(0.0, MESSAGE_OUT, Header(MESSAGES, ANNOUNCED, 1, 9000).pack()), (0.1, c.LONG_OUT, program)])))
        _, said = self.run_it("read", path, "--blocks", self.folder / "out")
        self.assertIn("THE PROGRAM SENT SOMETHING LONG", said)
        self.assertEqual([p.read_bytes() for p in (self.folder / "out").iterdir()], [program])

    def test_files_that_are_none(self):
        no_scanner = pcapng([(0.0, usbpcap(3, 0x81, 3, b"mouse", True), 0)])
        broken = pcapng([])[:28] + struct.pack("<2I", 6, 5) + bytes(40)
        for data, words in ((b"", "neither"), (b"PK\3\4zip", "neither"), (no_scanner, "root hub"), (pcapng([]), "no SP-500"), (broken, "a block of")):
            with self.subTest(words):
                code, said = self.run_it("read", self.file(data))
                self.assertEqual(code, 1)
                self.assertIn(words, said)
        self.assertEqual(self.run_it("read", self.folder / "nowhere")[0], 1)

    def test_a_code_nobody_knows_is_named(self):
        _, said = self.run_it("read", self.file(pcapng(packets([(0.0, MESSAGE_OUT, asked(0x3177, bytes(8)))]))))
        self.assertIn("Codes not known to this driver: 0x3177 (1)", said)

    def test_a_block_that_did_not_come_does_not_name_the_next(self):
        pictures = c.Pictures(self.folder / "out")
        words = lambda *n: struct.pack(f">{len(n)}I", *n)
        for number, host, channel, body in ((1, True, CONTROL, words(4, 1, 0, 24, 0xA, 8, 1, 1, 2, 2)), (2, True, CONTROL, words(6, 1, 0, 16, 0xA, 1, 1, 2)),
                                            (3, True, CONTROL, words(4, 2, 0, 24, 0xB, 8, 1, 1, 2, 2)), (4, False, DATA, b"8 bytes.")):
            names = pictures.take(c.Seen(number, 0.0, host, channel, INLINE, 1, len(body), body))
        self.assertEqual(names, ["00004-tag-0000000b.bin"])


class Compared(Files):
    def both(self, one, other):
        paths = [self.file(pcapng(packets([(i, MESSAGE_OUT, asked(*request)) for i, request in enumerate(side)])), name)
                 for name, side in (("one.pcapng", one), ("two.pcapng", other))]
        return self.run_it("compare", *paths)[1].splitlines()

    def test_the_field_of_a_setting(self):
        one, two = (r.Fine(3, (400, 500, 600), focus_offset=offset).pack() for offset in (0, 7))
        lines = self.both([(m.FINE, one)], [(m.FINE, two)])
        self.assertEqual(len(lines), 1)
        self.assertRegex(lines[0], r"\+0x[0-9a-f]+: 00000000 -> 00000007$")

    def test_a_request_of_one_side_only_and_none_at_all(self):
        self.assertIn("only in two.pcapng", self.both([(m.EJECT, bytes(8))], [(m.EJECT, bytes(8)), (m.POWER_OFF, bytes(8))])[0])
        self.assertEqual(self.both([(m.EJECT, bytes(8))], [(m.EJECT, bytes(8))] * 2), ["The program asked for the same in both"])


if __name__ == "__main__":
    unittest.main()
