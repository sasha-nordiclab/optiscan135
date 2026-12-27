"""A whole session with a Frontier SP-500 (optiscan/sp500/session.py) on the scanner made of code, and what becomes of it when
something goes wrong. No scanner is needed."""

import io
import json
import tempfile
import threading
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from optiscan.sp500 import __main__ as command
from optiscan.sp500 import link as l
from optiscan.sp500 import message as m
from optiscan.sp500 import requests as r
from optiscan.sp500.session import NotNow, Session, Stopped, Trouble, converse
from optiscan.sp500.simulated import COUNTERS, SET_UP, Paced, Scanner

UNIT = r.UnitRecord(COUNTERS, SET_UP)
SMALL = (148, 118, 240, 40)
TO_THE_LIGHT = ("start", "power", "init", "calibrate")


class ASession(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder, self.said = Path(folder.name) / "session", []

    def session(self, scanner=None, record=UNIT, begin=True) -> Session:
        self.scanner = scanner or Scanner()
        s = Session(Paced(self.scanner, 20000).open, self.folder, self.said.append, record, sleep=lambda seconds: None)
        self.addCleanup(s.close)
        if begin:
            s.begin()
        return s

    def upto(self, *steps, frames=3, **more) -> Session:
        s = self.session(**more)
        for step in (*TO_THE_LIGHT, *steps):
            if step == "film":
                s.client.aside(lambda: self.scanner.insert(frames))
            s.run(step)
        return s

    def sent(self):
        text = (self.folder / "session.txt").read_text(encoding="utf-8")
        return [line.split("> ", 1)[1] for line in text.splitlines() if " > " in line and "notify" not in line and "reply to time" not in line]

    def heard(self, words):
        return any(words in line for line in self.said)

    def test_from_the_switch_to_the_switch(self):
        s = self.upto("film", "preview", "focus")
        s.run("fine", 3, shots=1, window=SMALL)
        s.run("fine", 3, shots=2, window=SMALL, light=(1, 2, 3))  # the same one again
        s.run("fine", 1, window=SMALL, trial=True, corrections=0x0E)
        for step in ("eject", "off"):
            s.run(step)
        self.assertEqual((self.scanner.errors, self.scanner.memory, self.scanner.power, self.scanner.film), ([], {}, False, 0))
        self.assertEqual([(scan.frame, scan.shots, scan.corrections) for scan in self.scanner.scans], [(3, 1, 15), (3, 2, 15), (1, 4, 14)])
        self.assertEqual(self.scanner.scans[1].light, (1, 2, 3))
        names = {path.name for path in self.folder.iterdir()}
        self.assertLessEqual({r.UNIT_FILE, "bytes.txt", "bytes-2.txt", "bytes-2.txt.bulk", "preview-01.bin", "scan-03-frame-01-shot-4.bin",
                              "scan-03-frame-01-small.bin"}, names)
        self.assertEqual(json.loads((self.folder / "scan-02-frame-03.json").read_text(encoding="utf-8"))["light"], [1, 2, 3])
        s.close()
        self.assertFalse(any(thread.name == "sp500" for thread in threading.enumerate()))

    def test_a_second_strip(self):
        s = self.upto("film", "preview", "focus", "eject")
        s.client.aside(lambda: self.scanner.insert(2))
        for step in ("film", "preview", "focus"):
            s.run(step)
        self.assertEqual(sorted(s.previews), [1, 2])
        self.assertTrue((self.folder / "preview-01-2.bin").exists())

    def test_out_of_turn_nothing_is_sent_and_the_session_goes_on(self):
        s = self.upto()
        before = self.sent()
        for step, *args in (("start",), ("power",), ("init",), ("preview",), ("focus",), ("fine", 1), ("nonsense",)):
            with self.subTest(step), self.assertRaises(NotNow):
                s.run(step, *args)
        self.assertEqual((self.sent(), s.halted), (before, None))

    def test_settings_of_a_fine_scan_that_cannot_be_meant(self):
        s = self.upto("film", "preview", "focus")
        s.run("fine", 2, window=SMALL)
        before = self.sent()
        for frame, settings in ((9, {}), (3, {}), (1, {"shots": 5}), (1, {"shots": 8}), (1, {"kind": 2}), (1, {"light": (0, 0, 9999)})):
            with self.subTest(settings), self.assertRaises(NotNow):
                s.run("fine", frame, **settings)
        self.assertEqual((self.sent(), s.halted), (before, None))

    def test_film_inside_is_in_the_way_of_the_calibration_and_of_switching_off(self):
        s = self.upto()
        s.client.aside(self.scanner.insert)
        s.client.listen(2)
        for step in ("calibrate", "off"):
            with self.subTest(step), self.assertRaisesRegex(NotNow, "eject first"):
                s.run(step)

    def test_no_strip_was_put_in(self):
        s = self.upto()
        with self.assertRaisesRegex(NotNow, "a strip"):
            s.run("film")
        self.assertIsNone(s.halted)

    def test_without_the_units_record_the_light_is_not_reached(self):
        s = self.session(record=None)
        s.run("start")
        s.run("power")
        with self.assertRaisesRegex(NotNow, "--record"):
            s.run("init")
        self.assertIsNone(self.scanner.given)
        s.run("off")
        self.assertFalse(self.scanner.power)

    def test_the_record_of_another_unit(self):
        s = self.session(record=r.UnitRecord(COUNTERS, date(2011, 1, 1)))
        s.run("start")
        s.run("power")
        with self.assertRaisesRegex(Trouble, "another unit"):
            s.run("init")
        s.run("off")

    def test_a_scanner_that_ran_already_is_only_given_its_film_back_and_switched_off(self):
        s = self.session(Scanner(application=True))
        self.assertIn("running before", s.halted)
        for step in TO_THE_LIGHT:
            with self.assertRaises(NotNow):
                s.run(step)
        s.run("eject")
        s.run("off")

    def test_a_complaint_of_the_scanner_halts_and_does_not_keep_the_film_inside(self):
        s = self.upto("film", "preview")
        s.client.aside(lambda: self.scanner._show(0x1550))
        s.client.listen(0.5)
        with self.assertRaisesRegex(Trouble, "jammed"):
            s.run("focus")
        with self.assertRaisesRegex(NotNow, "halted"):
            s.run("fine", 1)
        s.run("eject")
        s.run("off")
        self.assertEqual((self.scanner.film, self.scanner.power), (0, False))

    def test_a_message_taken_back_is_no_complaint(self):
        s = self.upto()
        for code in (m.MESSAGE_SHOW, m.MESSAGE_CLEAR):
            s.client.aside(lambda code=code: self.scanner.say(m.MAIN, m.SCAN_PROGRAM, code, bytes.fromhex("340131013400145b")))
        s.client.listen(0.5)
        self.assertEqual(s.shown, {})
        self.assertTrue(self.heard("cover is open"))
        s._look()

    def test_film_that_does_not_come_out(self):
        s = self.upto("film")
        with mock.patch.dict(Scanner._HANDLERS, {m.EJECT: lambda scanner, message: scanner._status(message)}), \
                self.assertRaisesRegex(Trouble, "take the carrier out"):
            s.run("eject")

    def test_the_cable_is_pulled_out_of_a_scan(self):
        s = self.upto("film", "preview", "focus")
        s.run("fine", 3, window=SMALL)
        real = self.scanner.read

        def pulled(endpoint, size, seconds):
            if endpoint == l.DATA_IN:
                self.scanner.gone_until = 1e9
            return real(endpoint, size, seconds)
        with mock.patch.object(self.scanner, "read", pulled), self.assertRaises(l.Disconnected):
            s.run("fine", 2, window=SMALL)
        self.assertTrue(s.gone and self.heard("gone from USB"))
        for step in ("fine", "eject", "off"):
            with self.assertRaises(NotNow):
                s.run(step)
        s.close()
        self.assertTrue((self.folder / "scan-01-frame-03-shot-4.bin").exists())
        self.assertIn("read failed", (self.folder / "bytes-2.txt").read_text(encoding="utf-8"))

    def test_the_cable_is_pulled_out_while_nothing_is_done(self):
        s = self.upto()
        s.client.aside(lambda: setattr(self.scanner, "gone_until", 1e9))
        with self.assertRaises(l.Disconnected):
            s.run("film")
        self.assertTrue(s.gone)

    def test_a_scanner_that_does_not_come_back(self):
        s = self.session()
        with mock.patch("optiscan.sp500.session.BACK", -1), mock.patch.object(s, "_open_pipes", side_effect=l.LinkError("not there")), \
                self.assertRaisesRegex(l.Disconnected, "did not come back"):
            s.run("start")

    def test_stopped_by_hand_between_two_requests(self):
        s = self.upto()
        s.client.aside(self.scanner.insert)
        real = s.client.ask

        def ask(code, *args):
            if code == m.LIVE_START:
                s.stop()
            return real(code, *args)
        with mock.patch.object(s.client, "ask", ask), self.assertRaises(Stopped):
            s.run("film")
        self.assertNotIn(m.TAKE_FILM, s._last)
        s.run("eject")
        self.assertEqual(self.scanner.film, 0)

    def test_a_file_name_does_not_lead_out_of_the_folder(self):
        s = self.session()
        s._keep("../../elsewhere.bin", b"x")
        s._keep("C:\\elsewhere.bin", b"y")
        self.assertEqual(((self.folder / "elsewhere.bin").read_bytes(), (self.folder / "elsewhere-2.bin").read_bytes()), (b"x", b"y"))


class Typed(unittest.TestCase):
    def typed(self, *lines, code=0, more=()):
        waiting, out = iter(lines), io.StringIO()

        def ask(prompt):
            line = next(waiting, None)
            if line is None:
                raise EOFError
            if isinstance(line, type):
                raise line
            return line
        with tempfile.TemporaryDirectory() as folder:
            self.assertEqual(command.main(["session", "--simulate", "--speed", "20000", "--folder", folder, *more], out, ask), code)
            return out.getvalue()

    def test_a_session(self):
        said = self.typed(*TO_THE_LIGHT, "insert", "film", "preview", "focus", "fine 6 --shots 2 --window 148 118 240 40 --light 1 2 3 --focus-offset -3",
                          "quit", "eject", "off", "quit", "never asked for")
        for words in ("scan-01-frame-06", "light (1, 2, 3)", "eject first, or `quit anyway`", "The scanner is off"):
            self.assertIn(words, said)
        self.assertEqual(said.count("Halted"), 0)

    def test_lines_that_say_nothing_useful(self):
        said = self.typed("", "fine", "fine x", "fine 1 --colour", "start now", "what", "'", "state", "help", KeyboardInterrupt, "quit")
        for words in ("Not now: the following arguments are required: frame", "invalid int", "start takes nothing", "no such step: what", "No closing",
                      "`quit` ends"):
            self.assertIn(words, said)

    def test_nobody_types_any_more(self):
        self.typed(*TO_THE_LIGHT, "insert", "film")

    def test_a_record_that_is_none(self):
        self.assertIn("cannot be read", self.typed(code=1, more=("--record", "nowhere.bin")))

    def test_a_session_that_halted_says_so_when_it_ends(self):
        session = mock.Mock(state=None, gone=True, halted="fine: gone")
        self.assertEqual(converse(session, lambda prompt: "quit"), 1)


if __name__ == "__main__":
    unittest.main()
