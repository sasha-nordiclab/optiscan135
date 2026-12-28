"""The layers of the Frontier SP-500 driver (optiscan/sp500) one by one, and together on a scanner made of code
(optiscan/sp500/simulated.py). No scanner is needed; the exchange of Fujifilm's own program: test_sp500_trace.py."""

import errno
import io
import struct
import tempfile
import threading
import time
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

import usb.core

from optiscan.sp500 import __main__ as command
from optiscan.sp500 import blocks, guard
from optiscan.sp500 import link as l
from optiscan.sp500 import message as m
from optiscan.sp500 import requests as r
from optiscan.sp500 import usb as u
from optiscan.sp500.client import Client, Undelivered
from optiscan.sp500.message import Message
from optiscan.sp500.simulated import (
    COUNTERS,
    MEMORY,
    NUMBER,
    SET_UP,
    Protest,
    Scanner,
    unit_file,
)
from optiscan.sp500.transcript import Transcript

NOON = datetime(2026, 12, 27, 12, 0, 5)
UNIT = r.UnitRecord(COUNTERS, SET_UP, NUMBER)


class Pipes:
    """What the scanner sends, laid ready by the test; what this side wrote."""

    def __init__(self, *messages: bytes, data: tuple = ()):
        self.messages, self.data, self.written, self.time = list(messages), list(data), [], 0.0

    def clock(self):
        return self.time

    def write(self, endpoint, data, seconds):
        self.written.append((endpoint, bytes(data)))

    def read(self, endpoint, size, seconds):
        waiting = self.messages if endpoint == l.MESSAGE_IN else self.data
        if not waiting:
            self.time += seconds
            raise l.Timeout("nothing")
        return waiting.pop(0)

    def link(self):
        return l.Link(self, self.clock)


def header(channel, kind, number, length):
    return l.Header(channel, kind, number, length).pack()


class Framing(unittest.TestCase):
    def test_a_message_is_answered_with_its_number_and_length(self):
        pipes = Pipes(header(0, l.INLINE, 7, 3) + b"abc")
        self.assertEqual(pipes.link().receive((0,), 1), (0, b"abc"))
        self.assertEqual(pipes.written, [(l.MESSAGE_OUT, bytes.fromhex("0003070000000003"))])

    def test_numbers_go_up_by_channel_and_begin_again_after_255(self):
        pipes = Pipes(header(0, l.ANSWER, 255, 1), header(1, l.ANSWER, 1, 1), header(0, l.ANSWER, 0, 1))
        link = pipes.link()
        link.numbers[0] = 255
        for channel in (0, 1, 0):
            link.send(channel, b"x")
        self.assertEqual([data[2] for _, data in pipes.written], [255, 1, 0])

    def test_a_message_that_comes_before_the_answer_is_kept(self):
        pipes = Pipes(header(0, l.INLINE, 1, 1) + b"a", header(2, l.INLINE, 1, 1) + b"b", header(0, l.ANSWER, 1, 1))
        link = pipes.link()
        link.send(0, b"x")
        self.assertEqual(link.receive((2,), 0.1), (2, b"b"))
        self.assertEqual(link.receive((0,), 0.1), (0, b"a"))

    def test_no_answer_ends_in_time(self):
        pipes = Pipes(header(0, l.ANSWER, 9, 1))  # to something else
        with self.assertRaises(l.Timeout):
            pipes.link().send(0, b"x")
        self.assertAlmostEqual(pipes.time, l.ANSWER_TIME)

    def test_a_scanner_with_no_room_is_an_error(self):
        with self.assertRaisesRegex(l.LinkError, "took only 0 of 1"):
            Pipes(header(0, l.ANSWER_SHORT, 1, 0)).link().send(0, b"x")

    def test_a_long_message_in_pieces(self):
        body = bytes(range(256)) * 8
        pipes = Pipes(header(2, l.ANNOUNCED, 1, len(body)), data=(body[:1024], body[1024:]))
        self.assertEqual(pipes.link().receive((2,), 1), (2, body))
        self.assertEqual(len(pipes.written), 1)

    def test_an_empty_packet_and_stray_bytes_before_a_long_message_do_not_shift_it(self):
        body = bytes(range(256)) * 4
        for before in ((b"",), (b"\x7b\x00",), (b"", b"\x7b\x00"), (b"\x7b\x00", b"")):
            with self.subTest(before):
                link = Pipes(header(2, l.ANNOUNCED, 1, len(body)), data=(*before, body)).link()
                self.assertEqual(link.receive((2,), 1), (2, body))
                self.assertEqual(link.dropped, [(2, 1, b"\x7b\x00")] if b"\x7b\x00" in before else [])

    def test_a_long_message_that_stops_is_an_error_and_not_a_picture(self):
        for rest in ((bytes(512),), (bytes(512), b""), (b"", b"")):
            with self.subTest(len(rest)), self.assertRaises(l.LinkError):
                Pipes(header(2, l.ANNOUNCED, 1, 1024), data=rest).link().receive((2,), 1)

    def test_a_short_message_cut_by_the_end_of_a_wait_is_put_together(self):
        pipes = Pipes(header(0, l.INLINE, 1, 6) + b"abc", b"def")
        self.assertEqual(pipes.link().receive((0,), 1), (0, b"abcdef"))

    def test_what_is_not_a_header_is_not_guessed_at(self):
        for data in (b"\x00\x01", header(0, 9, 1, 0), bytes([4, 1, 0, 0, 0, 0, 0, 0]), header(0, l.ANNOUNCED, 1, l.LONGEST + 1)):
            with self.subTest(data.hex()), self.assertRaises(l.LinkError):
                Pipes(data).link().receive((0,), 1)

    def test_two_messages_in_one_transfer(self):
        first, second = header(0, l.INLINE, 1, 504) + bytes(504), header(0, l.INLINE, 2, 3) + b"abc"
        pipes = Pipes(first + second + header(1, l.ANSWER, 1, 1))
        link = pipes.link()
        self.assertEqual([link.receive((0,), 1), link.receive((0,), 1)], [(0, bytes(504)), (0, b"abc")])
        self.assertEqual([data[2] for _, data in pipes.written], [1, 2])
        link.send(1, b"x")  # its answer came with them

    def test_bytes_after_a_message_are_remembered_and_do_no_harm(self):
        link = Pipes(header(0, l.INLINE, 1, 3) + b"abc\0").link()
        self.assertEqual((link.receive((0,), 1), link.dropped), ((0, b"abc"), [(0, 1, b"\0")]))

    def test_the_kinds_fujifilms_program_only_notes(self):
        for kind in (l.WAITING, l.KIND_6):
            pipes = Pipes(header(0, kind, 1, 0), header(0, l.INLINE, 1, 1) + b"a")
            self.assertEqual(pipes.link().receive((0,), 1), (0, b"a"))
            self.assertEqual(len(pipes.written), 1)

    def test_a_long_message_is_never_sent(self):
        pipes = Pipes()
        with self.assertRaises(l.LinkError):
            pipes.link().send(0, bytes(l.SEND_MAX + 1))
        self.assertEqual(pipes.written, [])


class Messages(unittest.TestCase):
    def test_the_body_is_filled_up_and_its_length_is_kept(self):
        message = Message(0x3101, 0x3201, 0x3103, b"abcde")
        self.assertEqual(message.pack().hex(), "31013201310300056162636465000000")
        self.assertEqual(Message.unpack(message.pack()), message)
        with self.assertRaises(ValueError):
            Message.unpack(message.pack()[:12])

    def test_lists_of_objects(self):
        self.assertEqual(m.pack_objects(0x3101).hex(), "31010000")
        self.assertEqual(m.unpack_objects(bytes.fromhex("3101102100000055")), [0x3101, 0x1021])
        self.assertEqual(m.unpack_objects(bytes.fromhex("31011021")), [0x3101, 0x1021])

    def test_the_time_counts_days_from_sunday(self):
        self.assertEqual(m.pack_time(NOON).hex(), "07ea0c1b" + "00" + "000000" + "0c0005" + "00")  # a Sunday
        self.assertEqual(m.unpack_time(m.pack_time(NOON)), NOON)

    def test_a_code_in_words(self):
        self.assertEqual(m.called(0x7101), "reply to power on (0x7101)")
        self.assertEqual(m.called(0x3555), "0x3555")


class Guard(unittest.TestCase):
    ALL = frozenset(guard.STEPS)

    def refused(self, message, steps=ALL):
        with self.assertRaises(guard.Refused):
            guard.check(message, steps)

    def test_only_reading_goes_without_a_step(self):
        allowed = {code for code, (to, _) in guard._REQUESTS.items() if self.goes(Message(m.SCAN_PROGRAM, to, code, b"\0\0\0\0"), ())}
        self.assertEqual(allowed, {m.VERSIONS})

    def goes(self, message, steps):
        try:
            guard.check(message, frozenset(steps))
        except guard.Refused:
            return False
        return True

    def test_switching_off_is_not_reading(self):
        off = Message(m.SCAN_PROGRAM, m.MAIN, m.POWER_OFF, r.plain())
        self.refused(off, self.ALL - {"off"})
        self.assertTrue(self.goes(off, {"off"}))

    def test_nothing_of_a_program_for_the_scanner_goes_whatever_is_open(self):
        for to, code in ((m.LOADER, 0x1071), (m.LOADER, 0x3000), (0x3032, 0x1071), (m.MAIN, m.reply_to(m.FIRMWARE_WANTED)), (m.MAIN, 0x7124),
                         (m.LOADER, m.START_APPLICATION), (m.LOADER_START, m.VERSIONS), (m.MAIN, 0x3555), (m.CARRIER, m.CARRIER_ON)):
            with self.subTest(f"{to:04x} {code:04x}"):
                self.refused(Message(m.SCAN_PROGRAM, to, code))

    def test_the_carrier_is_never_told_of_a_program(self):
        body = r.carrier_on()
        self.assertTrue(self.goes(Message(m.SCAN_PROGRAM, m.MAIN, m.CARRIER_ON, body), {"power"}))
        self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.CARRIER_ON, body[:5] + b"\1" + body[6:]))

    def test_a_unit_is_not_given_zeros_for_its_counters(self):
        self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.INITIALISE, r.plain() + bytes(32)))
        self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.INITIALISE, r.initialise_unknown(date(2026, 12, 27))))

    def test_what_nobody_was_seen_to_ask_of_a_fine_scan_is_a_trial(self):
        def scan(**more):
            return Message(m.SCAN_PROGRAM, m.MAIN, m.FINE, r.Fine(1, (400, 700, 1100), **more).pack())
        for fields in ({}, {"shots": 1}, {"shots": 2}, {"shift": -100, "focus_offset": 5, "refocus": False, "infrared_cleaning": False}, {"window": r.WHOLE_GATE}):
            with self.subTest(fields):
                self.assertTrue(self.goes(scan(**fields), {"frames"}))
        for fields in ({"shots": 8}, {"corrections": 0x0E}, {"kind": 2}, {"slot": 1}, {"infrared_light": 1}):
            with self.subTest(fields):
                self.refused(scan(**fields), self.ALL - {"trial"})
                self.refused(scan(**fields), {"trial"})
                self.assertTrue(self.goes(scan(**fields), {"frames", "trial"}))
        self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.FINE, r.plain()))

    def test_a_measurement_goes_in_its_own_step_and_says_nothing_but_who_asks(self):
        for code in (m.MEASURE_LEDS, m.MEASURE_DRAIN):
            with self.subTest(m.called(code)):
                asked = Message(m.SCAN_PROGRAM, m.MAIN, code, r.measure())
                self.assertEqual(asked.body.hex(), "31013301")
                self.assertTrue(self.goes(asked, {"measure"}))
                self.refused(asked, self.ALL - {"measure"})
                self.refused(Message(m.SCAN_PROGRAM, m.ENGINE, code, r.measure()))
                self.refused(Message(m.SCAN_PROGRAM, m.MAIN, code, r.measure() + bytes(4)))
                self.refused(Message(m.SCAN_PROGRAM, m.MAIN, code, r.plain()))
        for code in (0x33BE, 0x33BF, 0x33C1, 0x33C6, 0x33BB, 0x338C, 0x3391, 0x312D):
            with self.subTest(f"{code:04x}"):  # what would keep, set or move: no step has them
                self.refused(Message(m.SCAN_PROGRAM, m.MAIN, code, r.measure()))

    def test_the_offset_the_dark_table_and_the_table_of_currents_are_asked_for_as_fujifilm_does(self):
        for code, step, body in ((m.MEASURE_OFFSET, "measure", "3101330100000000"), (m.MEASURE_DARK, "measure", "31013301001f0000"), (m.MEASURE_GREY, "measure", "3101330100010000"), (m.READ_LEDS, "table", "31013301")):
            asked = Message(m.SCAN_PROGRAM, m.MAIN, code, r.measure(code))
            self.assertEqual(asked.body.hex(), body)
            self.assertTrue(self.goes(asked, {step}))
            self.refused(asked, self.ALL - {step})
            self.refused(Message(m.SCAN_PROGRAM, m.MAIN, code, r.measure(code) + bytes(2)), {step})
        reply = Message(m.MAIN, m.SCAN_PROGRAM, m.reply_to(m.READ_LEDS), struct.pack(">14H", m.ENGINE, m.SCAN_PROGRAM, 4, 3, 2, 1, 8, 7, 6, 5, 11, 10, 9, 0))
        self.assertEqual(r.table(reply), {"negative": (1, 2, 3, 4), "slide": (5, 6, 7, 8), "live": (9, 10, 11)})

    def test_frames_from_the_sensor_go_in_their_own_step_and_the_mode_can_always_be_left(self):
        begin = Message(m.SCAN_PROGRAM, m.MAIN, m.FRAMES_BEGIN, r.frames("blue", 18))
        self.assertEqual(begin.body.hex(), "31013201" + "".join(f"{w:08x}" for w in (0, 0, 0, 2100, 1548, 1, 0, 0, 1, 0, 0, 18, 0, 2)))
        enter, leave = (Message(m.SCAN_PROGRAM, m.MAIN, m.MAINTENANCE_MODE, r.maintenance(on)) for on in (True, False))
        self.assertEqual((enter.body.hex(), leave.body.hex()), ("3101320100000002", "3101320100000000"))
        for asked in (begin, enter, Message(m.SCAN_PROGRAM, m.MAIN, m.FRAME_GET, r.plain()), Message(m.SCAN_PROGRAM, m.MAIN, m.FRAMES_END, r.plain())):
            self.assertTrue(self.goes(asked, {"sensor"}))
            self.refused(asked, self.ALL - {"sensor"})
        for steps in ({"sensor"}, {"eject"}, {"off"}):
            self.assertTrue(self.goes(leave, steps))
        self.refused(leave, {"film"})
        self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.MAINTENANCE_MODE, struct.pack(">2HI", m.SCAN_PROGRAM, m.MAIN, 1)), {"sensor"})
        words = list(struct.unpack(">14I", begin.body[4:]))
        for at, wrong in ((0, 16), (3, 2000), (4, 387), (5, 0), (8, 0), (11, 512), (11, 0), (13, 5)):
            changed = [*words]
            changed[at] = wrong
            self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.FRAMES_BEGIN, struct.pack(">2H14I", m.SCAN_PROGRAM, m.MAIN, *changed)), {"sensor"})
        for wrong in (("blue", 0), ("blue", 512)):
            with self.assertRaises(ValueError):
                r.frames(*wrong)

    def test_the_samples_of_a_frame(self):
        word = struct.pack(">I", 5 | 1023 << 10 | 512 << 20)
        self.assertEqual([list(line) for line in r.frame_samples(word * 4, 2, width=6)], [[5, -1, -512, 5, -1, -512]] * 2)
        self.assertEqual(list(r.frame_samples(word * 2, 1, signed=False, width=5)[0]), [5, 1023, 512, 5, 1023])
        with self.assertRaisesRegex(r.ScannerError, "need 8"):
            r.frame_samples(word, 1, width=6)
        with self.assertRaisesRegex(r.ScannerError, "top bits"):
            r.frame_samples(b"\xff" * 8, 1, width=6)

    def test_currents_go_in_their_own_step_and_never_over_fujifilms_limits(self):
        body = r.currents(negative=(127, None, 200, None), live=(10, 11, None))
        self.assertEqual(body.hex(), "31013301" + "007fffff00c8ffff" + "ffff" * 4 + "000a000bffff0000")
        asked = Message(m.SCAN_PROGRAM, m.MAIN, m.SET_LEDS, body)
        self.assertTrue(self.goes(asked, {"currents"}))
        self.refused(asked, self.ALL - {"currents"})
        self.refused(Message(m.SCAN_PROGRAM, m.ENGINE, m.SET_LEDS, body), {"currents"})
        for words in ((301, *[0xFFFF] * 10, 0), (0xFFFF, 201, *[0xFFFF] * 9, 0), (*[0xFFFF] * 9, 201, 0xFFFF, 0), (*[0xFFFF] * 11, 0), (1, *[0xFFFF] * 10, 1)):
            self.refused(Message(m.SCAN_PROGRAM, m.MAIN, m.SET_LEDS, struct.pack(">14H", m.SCAN_PROGRAM, m.ENGINE, *words)), {"currents"})
        for wrong in ({"negative": (301, None, None, None)}, {"slide": (None, None, 201, None)}, {"live": (1, 2, 3, 4)}, {"negative": (None,) * 4}):
            with self.assertRaises(ValueError):
                r.currents(**wrong)

    def test_every_request_belongs_to_a_step_that_is_explained(self):
        self.assertLessEqual({step for _, step in guard._REQUESTS.values()}, {guard.ALWAYS, *guard.STEPS})


class Bodies(unittest.TestCase):
    def test_the_numbers_of_a_measurement(self):
        def reply(body):
            return Message(m.MAIN, m.SCAN_PROGRAM, m.reply_to(m.MEASURE_LEDS), bytes.fromhex(body))
        seven = "0043 009b 008c 0083 0009 0010 0009".replace(" ", "")
        self.assertEqual(r.measured(reply("33013101" "0000" + seven), 7), (67, 155, 140, 131, 9, 16, 9))
        self.assertEqual(r.measured(reply("33013101" "0000" "0068" "00a3" "0000"), 2), (104, 163))
        for body, words in (("330131010154" + seven, "status 0x154"), ("3301310100000068", "too short"),
                            ("320131010000" + seven, "not the engine's reply"), ("330131020000" + seven, "not the engine's reply")):
            with self.subTest(words), self.assertRaisesRegex(r.ScannerError, words):
                r.measured(reply(body), 7)

    def test_a_units_record_comes_from_its_file(self):
        self.assertEqual(r.UnitRecord.from_file(unit_file()), UNIT)
        self.assertEqual(r.initialise(UNIT).hex(), "31013201" + "00000000" * 2 + "000004b0" "00000154" "00000005" "000002a6" + "00000000" + "07d60403")
        with self.assertRaises(ValueError):
            r.UnitRecord.from_file(bytes(100))
        with self.assertRaisesRegex(ValueError, "no day"):
            r.UnitRecord.from_file(bytes(r.UNIT_FILE_SIZE))

    def test_a_unit_without_a_record(self):
        self.assertEqual(r.initialise_unknown(date(2026, 12, 27)).hex(), "31013201" + "00000000" * 2 + "ffffffff" * 4 + "00000001" + "07ea0c1b")

    def test_an_area_has_to_make_sense(self):
        for values in ((0, 1, 4, 4), (1, 0, 4, 4), (1, 1, 4, 5), (1, 65, 4, 4), (1, 1, 0, 0), (1, 1, 1 << 30, 4)):
            with self.subTest(values), self.assertRaises(blocks.BlockError):
                blocks.Area(*values)

    def test_a_status_other_than_0_is_an_error(self):
        with self.assertRaisesRegex(r.ScannerError, "status 0x1 in main -> scan program: reply to eject"):
            r.check_status(Message(m.MAIN, m.SCAN_PROGRAM, m.reply_to(m.EJECT), struct.pack(">HHI", m.MAIN, m.SCAN_PROGRAM, 1)))

    def test_the_carrier_in_a_state(self):
        body = bytearray(0x44)
        for carrier, known, lost in (("024110000020", False, False), ("120110040210", True, False), ("120110040230", True, True)):
            body[8:14] = bytes.fromhex(carrier)
            state = r.State.unpack(bytes(body))
            with self.subTest(carrier):
                self.assertEqual((state.carrier_known, state.carrier_lost), (known, lost))


    def test_a_state(self):
        body = bytearray.fromhex("32013101000000001201101432100000ffff000e0000000000520000ffff0000330132010001000000010000000100010000000000000000"
                                 "000000010000000200000001")  # recorded, number 102
        state = r.State.unpack(bytes(body))
        self.assertEqual((state.stage, state.ready, state.calibration_wanted, r.FILM[state.film]), (1, True, False, "put in"))
        body[0x29] = 2
        self.assertEqual((r.State.unpack(bytes(body)).ready, r.State.unpack(bytes(body)).calibration_wanted), (False, True))

    def test_a_preview_with_a_second_picture(self):
        body = bytearray(0x188)
        struct.pack_into(">3I", body, 4, 0, 1, 3)
        struct.pack_into(">4I3i", body, 0x10, 21, 1, 555264, 555264, 496, 299, -2)
        self.assertEqual([area.tag for area in r.PreviewDone.unpack(bytes(body)).areas], [21])
        struct.pack_into(">4I3i", body, 0x2C, 22, 1, 555264, 555264, 0, 0, 0)
        struct.pack_into(">I", body, 0x16C, 2)
        done = r.PreviewDone.unpack(bytes(body))
        self.assertEqual(([area.tag for area in done.areas], done.area.words, done.density), ([21, 22], (496, 299, -2), 2))
        with self.assertRaisesRegex(r.ScannerError, "names no picture"):
            r.PreviewDone.unpack(bytes(0x188))

    def test_a_fine_scan_as_fujifilms_program_asks_for_it(self):
        # Put together by hand from what sp500-native says of a recording it did not publish, not from recorded bytes.
        self.assertEqual(r.Fine(6, (410, 763, 1138)).pack().hex(" ", -4), (
            "31013201 00000001 00000006 0000100f 00000000 00000094 00000076 000006d8 00000514 00000001 0000019a 000002fb 00000472 00000000 "
            "00000000 00000001 00000000 00000001 00000001 0000036c 00000514 00000dae 0000144e 0000003a 00000000"))
        for shots, flags, centre, size in ((1, 0x40F, 1300, (1751, 2599)), (2, 0x80F, 1300, (1751, 2600)), (4, 0x100F, 1300, (3502, 5198))):
            scan = r.Fine(1, (0, 0, 0), shots)
            self.assertEqual((struct.unpack_from(">I", scan.pack(), 0x0C)[0], *struct.unpack_from(">i2I", scan.pack(), 0x50)), (flags, centre, *size))
            self.assertEqual((scan.size, scan.shot_bytes), (size, 12147200))
        self.assertEqual(r.Fine(1, (0, 0, 0), window=r.WHOLE_GATE).size, (3646, 5470))

    def test_every_field_of_a_fine_scan_has_its_place(self):
        scan = r.Fine(2, (1, 2, 3), 2, (1048, 800, 240, 400), -150, False, -7, False, 9, 0x0A, 3, 1)
        self.assertEqual(struct.unpack(">3Ii11Ii2I2i4I", scan.pack()[4:]),
                         (1, 2, 0x80A, -150, 1048, 800, 240, 400, 3, 1, 2, 3, 9, 0, 0, -7, 0, 0, -25, -64, 239, 800, 58, 1))

    def test_a_fine_scan_out_of_range(self):
        for fields in ({"frame": 0}, {"shots": 3}, {"light": (0, 0, 4001)}, {"light": (0, -1, 0)}, {"window": (148, 118, 1750, 1300)},
                       {"window": (148, 118, 1752, 1302)}, {"window": (148, 119, 1752, 1300)}, {"window": (8, 118, 1752, 1300)},
                       {"window": (296, 118, 1752, 1300)}, {"window": (148, 222, 1752, 1300)}, {"shift": 30001}, {"focus_offset": 101},
                       {"corrections": 16}, {"kind": 0}, {"slot": 2}, {"infrared_light": 5000}):
            with self.subTest(fields), self.assertRaises(ValueError):
                r.Fine(**{"frame": 1, "light": (0, 0, 0), **fields})

    def test_messages_in_words(self):
        self.assertEqual(r.in_words(0x14B4), "0x14b4: no link to the carrier")
        self.assertEqual(r.in_words(0x1550), "0x1550: the film is jammed in the carrier")
        self.assertEqual(r.in_words(1), "0x0001: not known")


class OnAScanner(unittest.TestCase):
    def client(self, scanner, **more):
        self.lines, self.files = [], {}
        return Client(l.Link(scanner, scanner.clock), now=lambda: NOON, log=self.lines.append, **{"keep": self.files.__setitem__, **more})

    def started(self):
        scanner = Scanner(application=True)
        c = self.client(scanner)
        c.greet()
        return scanner, c

    def test_status_sends_nothing_that_moves(self):
        scanner = Scanner()
        c = self.client(scanner)
        c.greet()
        self.assertFalse(c.versions().application)
        self.assertNotIn(m.CARRIER, c.objects)
        self.assertEqual(scanner.told_time, [NOON])
        sent = {line.split(": ")[1].split(" (")[0] for line in self.lines if line.startswith(">")}
        self.assertEqual(sent, {"notify", "resolve", "reply to time for", "versions"})

    def test_the_application_starts_and_the_scanner_comes_back(self):
        scanner = Scanner()
        c = self.client(scanner)
        c.greet()
        with self.assertRaises(guard.Refused):
            c.request(m.LOADER_START, m.START_APPLICATION)
        with c.step("start"):
            c.request(m.LOADER_START, m.START_APPLICATION)
        with self.assertRaises(l.Disconnected):
            c.listen(2)
        scanner.reopen()
        c = self.client(scanner)
        c.greet()
        self.assertTrue(c.versions().application)
        self.assertIn(m.CARRIER, c.objects)

    def test_a_request_to_what_is_not_there_says_so(self):
        scanner = Scanner()
        c = self.client(scanner)
        c.greet()
        with c.step("power"), self.assertRaisesRegex(Undelivered, "no main now"):
            c.ask(m.POWER_ON, seconds=30)

    def test_from_power_to_a_warm_light(self):
        scanner, c = self.started()
        with c.step("power"):
            c.ask(m.POWER_ON, seconds=30)
            c.ask(m.CARRIER_ON, r.carrier_on(), seconds=60)
            c.ask(m.CARRIER_FEED, r.carrier_feed())
            c.ask(m.MODE, r.mode(0))
            c.ask(m.INITIALISE, r.initialise(UNIT), seconds=60)
            c.tell(m.MAIN, m.ENGINE_START, r.engine_start())
        c.listen(140)
        self.assertEqual((scanner.given, scanner.errors, scanner.memory), (r.UnitRecord(COUNTERS, SET_UP), [], {}))
        self.assertEqual(r.UnitRecord.from_file(self.files[r.UNIT_FILE]), UNIT)
        states = [r.State.unpack(n.body) for n in c.notices if n.code == m.STATE]
        self.assertEqual([(s.carrier_known, s.ready) for s in states], [(False, False), (True, False), (True, True)])

    def test_a_program_without_a_clock_loses_the_carrier(self):
        """Why this driver has one: the scanner's own way to fail (docs/sp500.md, "The clock")."""
        scanner = Scanner(application=True)
        c = self.client(scanner)
        c.HOSTED = (m.SCAN_PROGRAM,)
        c.greet()
        with c.step("power"):
            c.ask(m.POWER_ON, seconds=30)
        c.listen(1)
        self.assertEqual(scanner.errors, [0x14B4])
        self.assertIn((m.CARRIER, 0x14B4), [r.shown(n) for n in c.notices if n.code == m.MESSAGE_SHOW])

    def test_a_file_that_could_not_be_kept_is_not_called_safe(self):
        scanner = Scanner(application=True)
        c = self.client(scanner, keep=mock.Mock(side_effect=OSError("the disk is full")))
        c.greet()
        with c.step("power"):
            c.ask(m.CARRIER_ON, r.carrier_on(), seconds=60)
            with self.assertRaises(l.Timeout):
                c.ask(m.INITIALISE, r.initialise(UNIT), seconds=30)
        self.assertEqual((scanner.errors, scanner.memory, scanner.initialised), ([0x3210], {}, False))

    def test_a_program_without_a_place_for_files_does_not_say_it_kept_one(self):
        scanner = Scanner(application=True)
        c = self.client(scanner, keep=None)
        c.greet()
        with c.step("power"):
            c.ask_carrier(m.CARRIER_ON, r.carrier_on(), seconds=60)
            with self.assertRaises(l.Timeout):
                c.ask(m.INITIALISE, r.initialise(UNIT), seconds=30)
        self.assertEqual((scanner.errors, scanner.memory), ([0x3210], {}))

    def test_the_program_beside_fujifilms_is_not_claimed(self):
        scanner, _ = self.started()
        self.assertNotIn(m.HELPER, scanner._ways)

    def test_a_block_left_by_a_program_that_is_gone_is_not_taken_for_the_one_asked_for(self):
        scanner = Scanner(application=True)
        scanner.left = b"\xee" * 21904
        c = self.client(scanner)
        c.greet()
        tag = scanner._store([bytes(21904)])
        self.assertEqual(c.read(blocks.Area(tag, 1, 21904, 21901)), bytes(21901))
        self.assertEqual([about[:2] for about in c.link.dropped], [(l.DATA, None)])

    def test_a_block_that_stops_is_let_go_and_the_ones_after_it_too(self):
        scanner, c = self.started()
        tag = scanner._store([bytes(8192)] * 3)
        real, stopped = scanner.read, []

        def read(endpoint, size, seconds):
            if endpoint == l.DATA_IN and not stopped:
                stopped.append(real(endpoint, size, seconds))
                raise l.Timeout("nothing")
            return real(endpoint, size, seconds)
        with mock.patch.object(scanner, "read", read), self.assertRaisesRegex(l.LinkError, "stopped after 0"):
            c.read(blocks.Area(tag, 3, 8192, 8192))
        self.assertEqual(scanner.memory, {})
        tag = scanner._store([bytes(100)])  # and the exchange goes on
        self.assertEqual(c.read(blocks.Area(tag, 1, 100, 100)), bytes(100))

    def test_a_request_without_a_reply_is_not_sent_twice(self):
        scanner, c = self.started()
        with c.step("power"):
            with self.assertRaises(l.Timeout):
                c.ask(m.POWER_ON, seconds=2)
            with self.assertRaisesRegex(l.LinkError, "not sent twice"):
                c.ask(m.POWER_ON, seconds=2)
            self.assertEqual(sum(line.startswith("> ") and "power on" in line for line in self.lines), 1)
            c.listen(10)  # the late reply
            with self.assertRaisesRegex(r.ScannerError, "status 0x1"):  # the answer to the second and not to the first
                c.ask(m.POWER_ON)
        self.assertEqual(scanner.errors, [0x3201])

    def test_a_carrier_without_its_link_is_told_from_a_failure(self):
        scanner, c = self.started()
        scanner._HANDLERS = {**Scanner._HANDLERS, m.CARRIER_FEED: lambda self, message: self._reply(
            message, struct.pack(">HHI", m.CARRIER, m.SCAN_PROGRAM, 0x10) + bytes.fromhex("120110040230") + bytes(10))}
        with c.step("power"):
            self.assertTrue(c.ask_carrier(m.CARRIER_FEED, r.carrier_feed()).lost)

    def test_the_scanner_is_answered_while_the_caller_does_something_else(self):
        for attended in (True, False):
            scanner = Scanner(application=True)
            slow, real = threading.Event(), scanner.read

            def read(endpoint, size, seconds, real=real, slow=slow):
                try:
                    return real(endpoint, size, seconds)
                except l.Timeout:
                    slow.wait(0.0005)  # time of its own runs a hundred times as fast
                    raise
            scanner.read = read
            c = self.client(scanner)
            c.greet()
            with self.subTest(attended=attended):
                if not attended:
                    with c.step("power"):
                        c.tell(m.MAIN, m.POWER_ON, r.plain())
                    self.assertEqual(scanner.told_time, [NOON])
                    continue
                with c.attended():
                    with c.step("power"):
                        c.tell(m.MAIN, m.POWER_ON, r.plain())
                    until = time.monotonic() + 10
                    while scanner.time < 12 and time.monotonic() < until:
                        time.sleep(0.005)
                    self.assertGreaterEqual(scanner.time, 12)
                    with c.step("power"):
                        c.ask_carrier(m.CARRIER_ON, r.carrier_on(), seconds=60)
                self.assertEqual((scanner.told_time, scanner.errors), ([NOON, NOON], []))
                self.assertIn(m.reply_to(m.POWER_ON), [n.code for n in c.notices])
                self.assertFalse(any(t.name == "sp500" for t in threading.enumerate()))

    def test_what_ended_the_thread_reaches_the_caller(self):
        scanner, c = self.started()
        with c.attended():
            scanner.gone_until = 99
            until = time.monotonic() + 10
            while c._fault is None and time.monotonic() < until:
                time.sleep(0.002)
            with self.assertRaises(l.Disconnected):
                c.listen(1)

    def test_a_transcript_has_every_byte(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "run.txt"
            scanner = Scanner(application=True)
            transcript = Transcript(scanner, path, scanner.clock)
            c = Client(l.Link(transcript, scanner.clock), now=lambda: NOON)
            c.greet()
            tag = scanner._store([bytes(range(256)) * 80])
            c.read(blocks.Area(tag, 1, 20480, 20480))
            transcript.say("the end")
            transcript.close()
            lines = path.read_text(encoding="utf-8").splitlines()
            self.assertRegex(lines[0], r"^0\.000000 > 03 \d+ 00010100")
            self.assertTrue(any(line.endswith(" < 82 20480 @0") for line in lines))
            self.assertTrue(lines[-1].endswith("# the end"))
            self.assertEqual((Path(folder) / "run.txt.bulk").read_bytes(), bytes(range(256)) * 80)
            with self.assertRaises(FileExistsError):
                Transcript(scanner, path)

    def test_a_transcript_that_cannot_be_written_does_not_end_the_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            transcript = Transcript(Pipes(header(0, l.INLINE, 1, 1) + b"a"), Path(folder) / "run.txt")
            real, transcript._lines = transcript._lines, mock.Mock(write=mock.Mock(side_effect=OSError("full")))
            self.assertEqual(l.Link(transcript).receive((0,), 1), (0, b"a"))
            self.assertIsNotNone(transcript.failed)
            real.close()

    def warm(self, **more):
        scanner, c = self.started()
        for name, value in more.items():
            setattr(scanner, name, value)
        with c.step("power"):
            c.ask(m.POWER_ON, seconds=30)
            c.ask_carrier(m.CARRIER_ON, r.carrier_on(), seconds=60)
            c.ask_carrier(m.CARRIER_FEED, r.carrier_feed())
            c.ask(m.MODE, r.mode(0))
            c.ask(m.INITIALISE, r.initialise(UNIT), seconds=60)
            c.tell(m.MAIN, m.ENGINE_START, r.engine_start())
            c.listen(140)
        with c.step("calibrate"):
            c.ask(m.CALIBRATE, r.calibrate(), seconds=90)
        with c.step("power"):
            c.ask(m.MODE, r.mode(1))
        return scanner, c

    def previewed(self, scanner, c, frames=3):
        """A strip put in and previewed; its frames with their pictures."""
        scanner.insert(frames)
        c.listen(2)
        found = []
        with c.step("film"):
            c.ask(m.LIVE_START, r.live_start())
            self.assertIsNone(r.live_area(c.request(m.MAIN, m.LIVE_GET, r.plain())))
            c.ask(m.TAKE_FILM)
            self.assertEqual(len(c.read(r.live_area(c.request(m.MAIN, m.LIVE_GET, r.plain())))), 121 * 181)
            c.ask(m.SET_FRAME)
            c.ask(m.LIVE_END)
            c.tell(m.MAIN, m.PREVIEW, r.preview())
            while not found or not found[-1][0].last:
                notice = c.receive(10)
                if notice.code == m.PREVIEW_DONE:
                    done = r.PreviewDone.unpack(notice.body)
                    found.append((done, c.preview_pictures(done)))
            c.listen(1)
        return found

    def ejected(self, c):
        with c.step("eject"):
            c.ask(m.EJECT)
        c.listen(10)

    def test_a_strip_from_the_light_to_the_film_given_back(self):
        scanner, c = self.warm(dense={2})
        for _ in range(8):  # what is not let go adds up from strip to strip
            found = self.previewed(scanner, c)
            self.assertEqual([len(pictures) for _, pictures in found], [1, 2, 1])
            self.assertEqual([done.density for done, _ in found], [0, 2, 0])
            with c.step("frames"):
                c.ask(m.FOCUS, r.focus(3), seconds=10)
                for frame, shots in ((3, 1), (2, 2), (1, 4)):
                    scan = r.Fine(frame, (410, 763, 1138), shots, (148, 118, 240, 40))
                    came = c.fine(scan)
                    self.assertEqual(([len(shot) for shot in came.shots], came.light), ([240 // 3 * 40 * 16] * shots, (313, 666, 1041)))
            self.ejected(c)
            self.assertEqual((scanner.memory, scanner.errors), ({}, []))
        self.assertEqual([scan.frame for scan in scanner.scans[:3]], [3, 2, 1])

    def test_a_whole_frame_of_four_shots_and_its_picture(self):
        try:
            from optiscan.picture import honeycomb
        except ImportError:
            self.skipTest("numpy is not installed")
        scanner, c = self.warm()
        found = self.previewed(scanner, c, 1)
        light = honeycomb.light_for(honeycomb.preview(found[0][1][0]))
        with c.step("frames"):
            scan = r.Fine(1, light)
            came = c.fine(scan)
        self.assertEqual(len(came.small), 427052)
        picture = honeycomb.picture(came.shots, *scan.window[2:])
        self.assertEqual(picture.shape, (4, *scan.size[::-1]))
        self.assertEqual([int(channel.max()) for channel in picture], [400 - round(light[0] * 0.256), 500 - round(light[1] * 0.256),
                                                                       600 - round(light[2] * 0.256), 100])

    def test_frames_are_not_scanned_out_of_turn(self):
        scanner, c = self.warm()
        with c.step("frames"), self.assertRaises(r.ScannerError):
            c.fine(r.Fine(1, (0, 0, 0)))
        self.assertEqual((scanner.errors, scanner.memory), ([0x3201], {}))

    def test_a_reply_with_other_shots_than_asked_for_is_an_error_and_is_let_go(self):
        scanner, c = self.warm()
        self.previewed(scanner, c, 1)
        scanner.shots = lambda scan: [bytes(scan.shot_bytes)] * 3
        with c.step("frames"), self.assertRaisesRegex(l.LinkError, "in 4 of"):
            c.fine(r.Fine(1, (0, 0, 0), window=(148, 118, 240, 40)))
        self.assertEqual(scanner.memory, {})

    def test_the_made_up_scanner_runs_out_of_memory(self):
        scanner, c = self.warm()
        self.previewed(scanner, c, 1)
        for _ in range(MEMORY):
            scanner._store([b"left"])
        with c.step("frames"), self.assertRaises(r.ScannerError):
            c.fine(r.Fine(1, (0, 0, 0)))
        self.assertEqual(scanner.errors, [0x3205])

    def test_a_carrier_that_asks_for_a_program_gets_no_answer(self):
        scanner, c = self.started()
        scanner.say(m.CARRIER, m.SCAN_PROGRAM, m.FIRMWARE_WANTED, bytes(0x34))
        sent = len([line for line in self.lines if line.startswith(">")])
        c.listen(5)
        self.assertEqual(len([line for line in self.lines if line.startswith(">")]), sent)
        self.assertIn(m.FIRMWARE_WANTED, [n.code for n in c.notices])

    def test_a_step_is_closed_after_its_block_also_when_it_fails(self):
        _, c = self.started()
        with self.assertRaises(KeyError), c.step("power"), c.step("power"):
            raise KeyError
        with self.assertRaises(guard.Refused):
            c.ask(m.POWER_ON)
        with self.assertRaises(ValueError), c.step("everything"):
            pass

    def test_the_made_up_scanner_objects(self):
        scanner, c = self.started()
        with c.step("power"), self.assertRaises(Protest):
            c.ask(m.INITIALISE, r.initialise(UNIT))
        with self.assertRaises(Protest):
            scanner.write(0x01, b"program", 1)

    def test_the_command(self):
        out = io.StringIO()
        self.assertEqual(command.main(["status", "--simulate"], out), 0)
        self.assertIn("Application: not started", out.getvalue())
        out = io.StringIO()
        with mock.patch.object(u.usb.core, "find", return_value=iter(())), mock.patch.object(u, "find_backend"):
            self.assertEqual(command.main(["status"], out), 1)
        self.assertIn("no Frontier SP-500 on USB", out.getvalue())


class OverUsb(unittest.TestCase):
    def device(self, **more):
        dev = mock.Mock(speed=usb.util.SPEED_HIGH, **more)
        dev.write.side_effect = lambda endpoint, data, timeout: len(data)
        return dev

    def test_nothing_is_written_to_the_pipe_for_long_messages(self):
        dev = self.device()
        for endpoint, data in ((0x01, b"x"), (l.MESSAGE_OUT, b""), (l.MESSAGE_OUT, bytes(512))):
            with self.subTest(endpoint), self.assertRaises(l.LinkError):
                u.Usb(dev).write(endpoint, data, 1)
        dev.write.assert_not_called()
        u.Usb(dev).write(l.MESSAGE_OUT, b"x", 5)
        dev.write.assert_called_once_with(l.MESSAGE_OUT, b"x", 5000)

    def test_a_read_asks_for_whole_packets(self):
        dev = self.device()
        dev.read.return_value = b"abc"
        self.assertEqual(u.Usb(dev).read(l.MESSAGE_IN, 0x1008, 0.0001), b"abc")
        dev.read.assert_called_once_with(l.MESSAGE_IN, 0x1200, 1)
        dev.read.return_value = bytes(512)
        with self.assertRaises(l.LinkError):
            u.Usb(dev).read(l.DATA_IN, 100, 1)

    def test_errors_are_told_apart(self):
        dev = self.device()
        for error, kind in ((usb.core.USBTimeoutError("t", -7, errno.ETIMEDOUT), l.Timeout), (usb.core.USBError("n", -4, errno.ENODEV), l.Disconnected),
                            (usb.core.USBError("p", -9, errno.EPIPE), l.LinkError)):
            dev.read.side_effect = error
            with self.subTest(kind), self.assertRaises(l.LinkError) as raised:
                u.Usb(dev).read(l.MESSAGE_IN, 8, 1)
            self.assertIs(type(raised.exception), kind)

    def opened(self, *devices):
        with mock.patch.object(u.usb.core, "find", return_value=iter(devices)), mock.patch.object(u, "find_backend"), \
                mock.patch.object(u.usb.util, "claim_interface") as claim, mock.patch.object(u.usb.util, "dispose_resources"):
            return u.Usb.open(), claim

    def test_the_configuration_is_set_only_where_there_is_none(self):
        dev = self.device()
        _, claim = self.opened(dev)
        dev.set_configuration.assert_not_called()
        claim.assert_called_once_with(dev, 0)
        dev.get_active_configuration.side_effect = usb.core.USBError("not configured")
        self.opened(dev)
        dev.set_configuration.assert_called_once_with()
        dev.reset.assert_not_called()

    def test_a_scanner_on_a_slow_port_or_two_of_them(self):
        slow = self.device()
        slow.speed = usb.util.SPEED_FULL
        for devices, said in (((slow,), "high speed"), ((self.device(), self.device()), "more than one"), ((), "no Frontier")):
            with self.subTest(said), self.assertRaisesRegex(u.NotFound, said):
                self.opened(*devices)


if __name__ == "__main__":
    unittest.main()
