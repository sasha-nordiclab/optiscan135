"""The layers of the Frontier SP-500 driver (optiscan/sp500) one by one, and together on a scanner made of code
(optiscan/sp500/simulated.py). No scanner is needed; the exchange of Fujifilm's own program: test_sp500_trace.py."""

import errno
import io
import struct
import unittest
from datetime import date, datetime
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
from optiscan.sp500.simulated import COUNTERS, SET_UP, Protest, Scanner, unit_file

NOON = datetime(2026, 12, 27, 12, 0, 5)
UNIT = r.UnitRecord(COUNTERS, SET_UP)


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

    def test_every_request_belongs_to_a_step_that_is_explained(self):
        self.assertLessEqual({step for _, step in guard._REQUESTS.values()}, {guard.ALWAYS, *guard.STEPS})


class Bodies(unittest.TestCase):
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
        self.assertEqual((scanner.given, scanner.errors, scanner.memory), (UNIT, [], {}))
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
