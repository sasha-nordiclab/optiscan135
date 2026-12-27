"""The Frontier SP-500 driver (optiscan/sp500) against the exchange of Fujifilm's own program with a real scanner
(tests/sp500/sp500_trace.json): the scanner's side is played from the recording, and what this driver sends has to be the
same bytes in the same order on each channel. Two things differ on purpose and are named in DIFFERENT."""

import itertools
import json
import unittest
from pathlib import Path

from optiscan.sp500 import message as m
from optiscan.sp500 import requests as r
from optiscan.sp500.blocks import Area
from optiscan.sp500.client import Client
from optiscan.sp500.link import (
    ANNOUNCED,
    ANSWER,
    CONTROL,
    DATA,
    DATA_IN,
    HEADER,
    INLINE,
    LONGEST,
    MESSAGE_IN,
    MESSAGE_OUT,
    MESSAGES,
    SEND_MAX,
    Header,
    Link,
    Timeout,
)
from optiscan.sp500.message import Message
from optiscan.sp500.simulated import COUNTERS, SET_UP

RECORDED = json.loads((Path(__file__).parent / "sp500_trace.json").read_text(encoding="utf-8"))["messages"]
CARRIER_ON = 60  # Fujifilm's program lists the carrier program it has; this driver's list is empty (guard.py)
DIFFERENT = {CARRIER_ON: Message(m.SCAN_PROGRAM, m.MAIN, m.CARRIER_ON, r.carrier_on()).pack()}


class Recording:
    """`pipes` for link.Link, played from messages `first` to `last`. A message of the scanner's comes once this side has
    sent everything that stands before it on the same channels: the two sides did not wait for each other between channels."""

    def __init__(self, first: int, last: int):
        rows = [row for row in RECORDED if first <= row[0] <= last]
        self.time = 0.0
        self.ours = [[row for row in rows if row[2] == "host" and row[3] == channel] for channel in range(3)]
        self.theirs = [row for row in rows if row[2] == "scanner"]
        self.answers, self.data, self.unanswered = [], [], []
        self.sent = []

    def clock(self) -> float:
        return self.time

    def link(self) -> Link:
        link = Link(self, self.clock)
        for channel, rows in enumerate(self.ours):
            if rows:
                link.numbers[channel] = rows[0][5]
        return link

    def write(self, endpoint, data, seconds):
        assert endpoint == MESSAGE_OUT
        header = Header.unpack(data)
        if header.kind == ANSWER:
            assert self.unanswered.pop(0) == (header.channel, header.number, header.length) and len(data) == HEADER.size
            return
        assert self.ours[header.channel], f"more than was recorded: {data.hex()}"
        number, _, _, _, kind, count, length, body = self.ours[header.channel].pop(0)
        body = DIFFERENT.get(number, bytes.fromhex(body))
        wanted = Header(header.channel, kind, count, length).pack() + body
        assert data == wanted, f"message {number}:\n  sent     {data.hex()}\n  recorded {wanted.hex()}"
        self.sent.append(number)
        self.answers.append(Header(header.channel, ANSWER, header.number, header.length).pack())

    def _next(self):
        for i, row in enumerate(self.theirs):
            group = (MESSAGES,) if row[3] == MESSAGES else (CONTROL,)
            if any(ours[0][0] < row[0] for channel in group if (ours := self.ours[channel])):
                continue
            if row[3] != MESSAGES and any(earlier[3] != MESSAGES for earlier in self.theirs[:i]):
                continue
            return self.theirs.pop(i)
        return None

    def read(self, endpoint, size, seconds):
        if endpoint == DATA_IN:
            data = self.data[0][:size]
            self.data[0] = self.data[0][size:]
            if not self.data[0]:
                self.data.pop(0)
            return data
        assert endpoint == MESSAGE_IN
        if self.answers:
            return self.answers.pop(0)
        row = self._next()
        if row is None:
            self.time += seconds
            raise Timeout("nothing more was recorded")
        _, _, _, channel, kind, count, length, body = row
        self.unanswered.append((channel, count, length))
        header = Header(channel, kind, count, length).pack()
        if kind == ANNOUNCED:
            self.data.append(bytes(length))
            return header
        return header + (bytes(length) if body is None else bytes.fromhex(body))

    def told_time(self):
        """The time in the next answer to the scanner's question, so that the same one is given."""
        return next(m.unpack_time(bytes.fromhex(row[7])[-12:]) for row in self.ours[MESSAGES]
                    if bytes.fromhex(row[7])[4:6] in (b"\x51\x20", b"\x51\x26"))


def client(recording: Recording) -> tuple[Client, dict]:
    files = {}
    c = Client(recording.link(), now=recording.told_time, keep=files.__setitem__)
    c.HOSTED = (*Client.HOSTED, m.HELPER)  # Fujifilm's program has it, this driver does not
    return c, files


class AsFujifilmsProgram(unittest.TestCase):
    def all_sent(self, recording: Recording):
        self.assertEqual([row[0] for rows in recording.ours for row in rows], [], "recorded and not sent")
        self.assertEqual(recording.unanswered, [])

    def test_the_loader_and_the_start_of_the_application(self):
        recording = Recording(30, 35)
        c, _ = client(recording)
        c.listen(0.1)  # the scanner asks for the time first
        versions = c.versions()
        self.assertEqual((versions.application, versions.mechanics), (False, "H8S060113222335"))
        with c.step("start"):
            self.assertEqual(c.request(m.LOADER_START, m.START_APPLICATION).body, b"")
        self.all_sent(recording)

    def test_from_the_started_application_to_six_previews(self):
        recording = Recording(36, 188)
        c, files = client(recording)
        self.assertTrue(c.versions().application)
        self.assertIn(m.CARRIER, c.objects)
        with c.step("power"):
            c.ask(m.POWER_ON, seconds=30)
            requests = [(m.CARRIER_ON, r.carrier_on()), (m.CARRIER_FEED, r.carrier_feed()), (m.MODE, r.mode(0)),
                        (m.INITIALISE, r.initialise(r.UnitRecord(COUNTERS, SET_UP)))]
            for code, body in requests:
                c.ask(code, body, seconds=60)
            self.assertEqual({name: len(data) for name, data in files.items()},
                             {"CyA00000000Aj.dat": 388, "CyA00000000Err.dat": 2272, r.UNIT_FILE: r.UNIT_FILE_SIZE})
            c.tell(m.MAIN, m.ENGINE_START, r.engine_start())
            states = self.states(c, until=lambda s: s.ready)
            self.assertFalse(any(s.carrier_lost for s in states))
        with c.step("calibrate"):
            c.ask(m.CALIBRATE, r.calibrate(), seconds=90)
        with c.step("power"):
            c.ask(m.MODE, r.mode(1))
        self.states(c, until=lambda s: s.carrier.hex() == "120110143210")  # a strip was put in
        with c.step("film"):
            c.ask(m.LIVE_START, r.live_start())
            self.assertIsNone(self.live(c))
            c.tell(m.MAIN, m.TAKE_FILM, r.plain())  # its reply comes while the live pictures are fetched
            for _ in range(6):
                self.assertEqual(len(c.read(self.live(c))), 121 * 181)
            self.assertEqual([n.code for n in c.notices if n.code == m.reply_to(m.TAKE_FILM)], [m.reply_to(m.TAKE_FILM)])
            c.ask(m.SET_FRAME)
            c.ask(m.LIVE_END)
            c.tell(m.MAIN, m.PREVIEW, r.preview())
            done = []
            while not done or not done[-1].last:
                notice = c.receive(10)
                if notice.code == m.PREVIEW_DONE:
                    done.append(r.PreviewDone.unpack(notice.body))
                    if not done[-1].last:
                        self.assertEqual(len(c.read(done[-1].area)), 241 * 384 * 6)
            self.assertEqual([d.frame for d in done], [1, 2, 3, 4, 5, 6])
            self.assertEqual([b.place - a.place for a, b in itertools.pairwise(done)], [344, 346, 346, 347, 347])
        with c.step("frames"):
            c.tell(m.MAIN, m.FOCUS, r.focus(6))  # sent before the last picture was let go
            c.read(done[-1].area)
        self.all_sent(recording)

    def test_the_strip_given_back_and_the_scanner_switched_off(self):
        recording = Recording(191, 199)
        c, _ = client(recording)
        with c.step("eject"):
            c.ask(m.EJECT)
            c.tell(m.MAIN, m.ENGINE_STOP, r.engine_stop())
            c.ask(m.EJECT)
        with c.step("off"):
            c.ask(m.POWER_OFF, seconds=30)
        self.all_sent(recording)

    def states(self, c: Client, until) -> list:
        seen = []
        while not seen or not until(seen[-1]):
            notice = c.receive(10)
            if notice.code == m.STATE:
                seen.append(r.State.unpack(notice.body))
        return seen

    def live(self, c: Client) -> Area | None:
        return r.live_area(c.request(m.MAIN, m.LIVE_GET, r.plain()))


class TheRecordingItself(unittest.TestCase):
    def test_every_message_comes_out_of_this_code_as_it_went_in(self):
        for number, _, _, channel, kind, _, length, body in RECORDED:
            if body is None or channel != MESSAGES:
                continue
            data = bytes.fromhex(body)
            with self.subTest(number):
                self.assertEqual((kind, len(data)), (INLINE, length))
                self.assertEqual(Message.unpack(data).pack(), data)

    def test_nothing_this_side_sends_is_longer_than_the_driver_allows(self):
        self.assertLessEqual(max(row[6] for row in RECORDED if row[2] == "host"), SEND_MAX)
        self.assertLess(max(row[6] for row in RECORDED), LONGEST)
        self.assertEqual({row[3] for row in RECORDED if row[2] == "host"}, {MESSAGES, CONTROL})
        self.assertEqual({row[3] for row in RECORDED if row[2] == "scanner"}, {MESSAGES, CONTROL, DATA})


if __name__ == "__main__":
    unittest.main()
