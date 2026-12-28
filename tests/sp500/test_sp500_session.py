"""A whole session with a Frontier SP-500 (optiscan/sp500/session.py) on the scanner made of code, and what becomes of it when
something goes wrong. No scanner is needed."""

import contextlib
import io
import json
import shutil
import struct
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
from optiscan.sp500.session import (
    NotNow,
    Session,
    Stopped,
    Trouble,
    converse,
    find_record,
)
from optiscan.sp500.simulated import (
    COUNTERS,
    DRAIN,
    LEDS,
    NUMBER,
    SET_UP,
    Paced,
    Scanner,
    unit_file,
)

UNIT = r.UnitRecord(COUNTERS, SET_UP, NUMBER)


def of_program(folder, number=NUMBER, prefix=f"{NUMBER}_", days=((2005, 11, 25), (SET_UP.year, SET_UP.month, SET_UP.day), None), counters=COUNTERS):
    """The two files Fujifilm's program would make of this unit's record, in a PC's order of bytes."""
    folder.mkdir(parents=True)
    dates = b"".join(struct.pack("<HBB", *day) if day else b"\xff" * 4 for day in days)
    (folder / f"{prefix}{r.SETUP_FILE}").write_bytes(struct.pack("<I", number) + dates)
    (folder / f"{prefix}{r.COUNTERS_FILE}").write_bytes(struct.pack("<4I", *counters))
    return folder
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

    def test_the_scanner_measures_and_only_eject_and_off_are_left(self):
        s = self.upto(scanner=self.masks_out())
        before = self.sent()
        s.run("measure", "leds")
        s.run("measure", "drain")
        asked = self.sent()[len(before):]
        self.assertEqual(len(asked), 2)
        self.assertIn("measure LEDs", asked[0])
        self.assertIn("measure drain", asked[1])
        self.assertEqual(self.scanner.measures, [m.MEASURE_LEDS, m.MEASURE_DRAIN])
        self.assertEqual(s.measured, {"leds": tuple(value + 1 for value in LEDS), "drain": tuple(value + 1 for value in DRAIN)})
        for words in ("Found:   red 71, green 151, blue 131, infrared 121; for the live picture red 11, green 15, blue 11",
                      f"It kept: red 70, green 150, blue 130, infrared 120; for the live picture red 10, green 14, blue 10, of {SET_UP}",
                      "Found:   101 and 161", f"It kept: 100 and 160, of {SET_UP}", "was not told to keep"):
            self.assertTrue(self.heard(words), words)
        for step, *args in (("calibrate",), ("film",), ("preview",), ("fine", 1)):
            with self.subTest(step), self.assertRaisesRegex(NotNow, "measure, eject and off are left"):
                s.run(step, *args)
        self.assertEqual(len(self.sent()), len(before) + 2)
        s.run("off")
        self.assertEqual(s.halted, "it is off")

    def test_a_measurement_needs_the_warm_light_and_not_the_calibration(self):
        s = self.session()
        for step in ("start", "power"):
            s.run(step)
        with self.assertRaisesRegex(NotNow, "first: init"):
            s.run("measure", "leds")
        s.run("init")
        self.scanner.masks = False
        s.client.aside(self.scanner._state)
        s.client.listen(1)
        s.run("measure", "drain")
        self.assertEqual((s.halted, self.scanner.measures), (None, [m.MEASURE_DRAIN]))

    def masks_out(self) -> Scanner:
        scanner = Scanner()
        scanner.masks = False
        return scanner

    def test_the_drain_voltage_is_not_asked_for_with_the_masks_in(self):
        s = self.upto()
        before = self.sent()
        with self.assertRaisesRegex(NotNow, "masks taken out .the automatic carrier, in its place, mask: 135F.. `measure drain anyway`"):
            s.run("measure", "drain")
        self.assertEqual((self.sent(), s.halted), (before, None))
        sheet = s.sheet()
        drain = next(action for tool in sheet["tools"] for action in tool["actions"] if action["step"] == "measure drain")
        self.assertEqual((drain["ready"], sheet["state"]["carrier"]["mask_name"], sheet["unit"]["number"]), (False, "135F", NUMBER))
        with self.assertRaisesRegex(r.ScannerError, "status 0xffff"):  # as a scanner did, twice
            s.run("measure", "drain", anyway=True)
        self.assertEqual((self.scanner.errors, s.measured), ([0xF4B5], {}))
        s.run("table")  # a reading, in a halted session too: the blue is what the search left
        self.assertEqual((s.table["negative"], bool(s.halted)), ((LEDS[0], LEDS[1], 87, LEDS[3]), True))
        with self.assertRaisesRegex(NotNow, "halted"):
            s.run("currents", "negative", 100, None, None, None)
        self.assertTrue(self.heard("0xf4b5: the sensor's drain voltage was not found"))

    def test_currents_for_the_session_and_the_calibration_wanted_again(self):
        s = self.session()
        for step in ("start", "power"):
            s.run(step)
        with self.assertRaisesRegex(NotNow, "first: init"):
            s.run("currents", "negative", 100, None, None, None)
        s.run("init")
        s.run("calibrate")
        for wrong, why in ((("both", 1), "currents negative R G B IR"), (("negative", 301, None, None, None), "outside 0 to 30"),
                           (("live", 1, 2, 3, 4), "3 lights"), (("slide", None, None, None, None), "no current")):
            with self.assertRaisesRegex(NotNow, why):
                s.run("currents", *wrong)
        before = list(self.scanner.table)
        s.run("currents", "negative", 127, None, 200, None)
        s.run("currents", "negative", None, 115, None, None)
        self.assertEqual(self.scanner.table, [127, 115, 200, *before[3:]])
        self.assertEqual((s.currents, "calibrate" in s.done), ({"negative": (127, 115, 200, None)}, False))
        self.assertEqual(s.sheet()["state"]["currents_set"], {"negative": [12.7, 11.5, 20.0, None]})
        s.run("table")
        self.assertEqual(s.sheet()["state"]["currents_read"]["negative"], [12.7, 11.5, 20.0, LEDS[3] / 10])
        self.assertTrue(self.heard("negative red 12.7, green 11.5, blue 20, infrared"))
        self.assertTrue(self.heard("red 12.7 mA, green as it was, blue 20 mA, infrared as it was. The scanner keeps nothing of it; the calibration"))
        with self.assertRaisesRegex(NotNow, "first: calibrate"):
            s.run("film")
        s.run("calibrate")
        s.run("off")

    def test_the_offset_and_the_dark_table_alone(self):
        s = self.upto()
        s.run("measure", "offset")
        s.run("measure", "dark")
        self.assertEqual((s.measured["offset"], s.measured["dark"], self.scanner.measures), ((64,), (), [m.MEASURE_OFFSET, m.MEASURE_DARK]))
        found = {a["step"]: a["found"] for tool in s.sheet()["tools"] for a in tool["actions"]}
        self.assertEqual((found["measure offset"], found["measure dark"]), ({"values": [64]}, {"values": []}))
        with self.assertRaisesRegex(NotNow, "the scanner measured"):
            s.run("calibrate")

    def test_the_grey_pixels_come_as_a_file_and_are_counted(self):
        s = self.upto()
        s.run("measure", "grey")
        self.assertEqual((s.measured["grey"], (self.folder / r.GREY_FILE).stat().st_size), ((3, 1, 0), 4404))
        self.assertTrue(self.heard("Found:   3 + 1 + 0 grey pixels"))
        found = next(a["found"] for tool in s.sheet()["tools"] for a in tool["actions"] if a["step"] == "measure grey")
        self.assertEqual(found, {"values": [3, 1, 0]})

    def test_a_frame_straight_from_the_sensor_and_the_mode_left_after_it(self):
        s = self.upto("calibrate")
        s.run("sensor", "blue", 20)
        s.run("currents", "negative", None, None, 65, None)
        s.run("sensor", "blue", 20)
        self.assertEqual((s.maintenance, self.scanner.maintenance, self.scanner.frames, "calibrate" in s.done), (False, 0, None, False))
        first, second = (r.frame_samples((self.folder / f"sensor-0{n}-blue-20ms.bin").read_bytes(), 1548) for n in (1, 2))
        self.assertEqual((len(first), len(first[0]), first[774][1050], second[774][1050]), (1548, 2100, LEDS[2], 65))  # the current times 20 ms / 20
        self.assertEqual((self.folder / "sensor-02-blue-20ms.pgm").stat().st_size, len(b"P5 2100 1548 1023\n") + 2 * 2100 * 1548)
        self.assertTrue(self.heard(f"the middle 600 x 120: mean {LEDS[2]:.1f}"))
        for wrong, why in ((("white", 20), "sensor red"), (("blue", 600), "1 to 511")):
            with self.assertRaisesRegex(NotNow, why):
                s.run("sensor", *wrong)
        s.run("calibrate")
        s.run("off")

    def test_the_mode_is_left_when_a_frame_fails_and_before_the_switch(self):
        s = self.upto()
        self.scanner._HANDLERS = {**self.scanner._HANDLERS, m.FRAME_GET: lambda scanner, message: scanner._to_maintenance(message, 3)}
        with self.assertRaisesRegex(r.ScannerError, "status 0x3"):
            s.run("sensor", "red", 10)
        self.assertEqual((s.maintenance, self.scanner.maintenance, self.scanner.frames), (False, 0, None))
        self.scanner.maintenance = s.maintenance = 2  # as if leaving had failed
        s.run("off")
        self.assertEqual((s.maintenance, self.scanner.maintenance, self.scanner.power), (False, 0, False))

    def test_what_was_measured_is_in_the_sheet(self):
        s = self.upto(scanner=self.masks_out())
        s.run("measure", "leds")
        found = next(action["found"] for tool in s.sheet()["tools"] for action in tool["actions"] if action["step"] == "measure leds")
        self.assertEqual((found["mA"][0], found["against_kept_mA"], found["at_limit"]), ((LEDS[0] + 1) / 10, [0.1] * 7, []))
        json.dumps(s.sheet())

    def test_no_measurement_but_the_two_and_none_once_film_was_in(self):
        s = self.upto()
        before = self.sent()
        for what in ((), ("sampling",), ("LEDS",)):
            with self.subTest(what), self.assertRaisesRegex(NotNow, "measure leds` or `measure drain"):
                s.run("measure", *what)
        s.client.aside(self.scanner.insert)
        s.client.listen(2)
        with self.assertRaisesRegex(NotNow, "eject first"):
            s.run("measure", "leds")
        self.assertEqual(self.sent(), before)
        s.run("film")
        s.run("eject")
        with self.assertRaisesRegex(NotNow, "took no film in"):
            s.run("measure", "leds")
        self.assertEqual((s.halted, self.scanner.measures), (None, []))

    def test_no_measurement_in_a_session_that_goes_on_from_another(self):
        first = self.upto()
        first.close()
        one, self.folder = self.folder, self.folder.with_name("second")
        self.scanner.another_program()
        s = self.session(self.scanner, begin=False)
        s.begin(one)
        with self.assertRaisesRegex(NotNow, "just switched on"):
            s.run("measure", "leds")
        self.assertEqual((s.halted, self.scanner.measures), (None, []))

    def test_a_measurement_the_scanner_fails_halts_the_session(self):
        s = self.upto()
        self.scanner.measure_fails = 0x154
        with self.assertRaisesRegex(r.ScannerError, "status 0x154"):
            s.run("measure", "leds")
        self.assertEqual(s.measured, {})
        with self.assertRaisesRegex(NotNow, "halted"):
            s.run("measure", "drain")
        s.run("off")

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
        """Told by its number before anything is sent; and by the scanner's own file, should the number be right and the day not."""
        for number in (NUMBER + 1, None):
            with self.subTest(number):
                s = self.session(record=r.UnitRecord(COUNTERS, SET_UP, number))
                s.run("start")
                s.run("power")
                with self.assertRaisesRegex(NotNow, f"and this is unit {NUMBER}"):
                    s.run("init")
                self.assertEqual((self.scanner.given, s.halted), (None, None))
                s.run("off")
                s.close()
                shutil.rmtree(self.folder)
        s = self.session(record=r.UnitRecord(COUNTERS, date(2011, 1, 1), NUMBER))
        s.run("start")
        s.run("power")
        with self.assertRaisesRegex(Trouble, "another unit"):
            s.run("init")
        s.run("off")

    def test_a_roll_whose_last_frame_is_not_called_the_last(self):
        self.scanner = Scanner()
        self.scanner.marks_last = False
        s = self.upto("film", "preview", "focus", scanner=self.scanner, frames=5)
        self.assertEqual((s.halted, len(s.previews)), (None, 5))
        s.run("fine", 5, shots=1)

    def test_a_second_preview_opens_the_last_frames_again(self):
        s = self.upto("film", "preview", "focus", frames=4)
        s.run("fine", 1, shots=1)
        with self.assertRaises(NotNow):
            s.run("fine", 4, shots=1)
        with self.assertRaises(NotNow):
            s.run("preview")
        s.run("preview", again=True)
        with self.assertRaises(NotNow):  # the focus is to be found anew
            s.run("fine", 4, shots=1)
        s.run("focus")
        s.run("fine", 4, shots=1)
        self.assertEqual((s.halted, sorted(s.previews)), (None, [1, 2, 3, 4]))

    def test_a_strip_put_in_too_early_is_taken_once_the_message_has_gone(self):
        s = self.upto()
        scanner = self.scanner
        s.client.aside(lambda: (scanner.insert(2), scanner._after(0.95, lambda: scanner._show(0xF016)),
                                scanner._after(8, lambda: scanner.say(m.MAIN, m.SCAN_PROGRAM, m.MESSAGE_CLEAR, struct.pack(">4H", m.CARRIER, m.SCAN_PROGRAM, 0x3400, 0xF016)))))
        for _ in range(20):
            s.client.listen(0.1)
        s.run("film")
        self.assertEqual((s.halted, s.shown), (None, {}))

    def test_a_strip_that_was_there_before_the_session(self):
        first = self.upto("film", "eject")
        first.close()
        self.scanner.film, self.scanner.frames = 3, 2
        one, self.folder = self.folder, self.folder.with_name("second")
        self.scanner.another_program()
        s = self.session(self.scanner, begin=False)
        s.begin(one)
        s.run("film", there=True)
        s.run("preview")
        self.assertEqual((s.halted, sorted(s.previews)), (None, [1, 2]))

    def test_the_next_session_knows_the_last_state_and_calibrates(self):
        first = self.upto("film", "eject")
        first.close()
        one, last = self.folder, first.state
        for name in ("second", "third"):  # the second hears nothing, and the third asks further back
            self.folder = self.folder.with_name(name)
            self.scanner.another_program()
            s = self.session(self.scanner, begin=False)
            s.begin(one)
            self.assertEqual((s.halted, s.state), (None, last))
            if name == "second":
                s.close()
                one = self.folder
        s.run("calibrate")
        self.assertIsNone(s.halted)

    def test_black_and_white_is_told_and_taken_back(self):
        s = self.upto()
        told = []
        ask = s.client.ask
        with mock.patch.object(s.client, "ask", side_effect=lambda code, body=None, *more: told.append((code, body)) or ask(code, body, *more)):
            for kind in (r.BLACK_AND_WHITE, r.NEGATIVE):
                s.client.aside(lambda: self.scanner.insert(2))
                s.run("film", kind=kind)
                s.run("preview")
                s.run("eject")
        self.assertEqual([body for code, body in told if code == m.MODE], [r.mode(3), r.mode(1)])
        self.assertEqual([body for code, body in told if code == m.LIVE_START], [r.live_start(3), r.live_start(1)])

    def test_another_session_goes_on_with_the_film_inside(self):
        first = self.upto("film", "preview", frames=4)
        first.halted = "preview: a fault of this side"
        first.close()
        one, self.folder = self.folder, self.folder.with_name("second")
        self.scanner.another_program()
        second = self.session(self.scanner, begin=False)
        second.begin(one)
        self.assertEqual((second.halted, second.number, sorted(second.previews)), (None, NUMBER, [1, 2, 3, 4]))
        second.run("focus")
        second.run("fine", 4, shots=1)
        second.close()
        two, self.folder = self.folder, self.folder.with_name("third")
        self.scanner.another_program()
        third = self.session(self.scanner, begin=False)
        third.begin(two)
        with self.assertRaises(NotNow):
            third.run("fine", 99)
        third.run("fine", 3, shots=1)
        third.run("eject")
        third.client.aside(lambda: self.scanner.insert(2))
        third.run("film")
        third.run("preview")
        self.assertEqual(sorted(third.previews), [1, 2])
        third.run("eject")
        third.run("off")
        third.close()
        three, self.folder = self.folder, self.folder.with_name("fourth")
        self.scanner.another_program()
        fourth = self.session(self.scanner, begin=False)
        fourth.begin(three)
        self.assertIn("did not leave the scanner on", fourth.halted)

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


class TheRecord(unittest.TestCase):
    """What Fujifilm's program keeps of a unit, read out of its folder."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.scan = Path(folder.name) / "SCAN"

    def test_the_folder_says_the_same_as_the_scanners_own_file(self):
        self.assertEqual(find_record(of_program(self.scan / f"Luke{NUMBER}")), UNIT)
        self.assertEqual(find_record(self.scan), UNIT)  # the one unit in it
        (self.scan / r.UNIT_FILE).write_bytes(unit_file())
        self.assertEqual(find_record(self.scan / r.UNIT_FILE), UNIT)

    def test_names_without_the_number_and_in_small_letters(self):
        folder = of_program(self.scan / "copy", prefix="")
        for path in list(folder.iterdir()):
            path.rename(path.with_name(path.name.lower()))
        self.assertEqual(find_record(folder), UNIT)

    def test_several_units_are_not_chosen_between(self):
        for number in (NUMBER, NUMBER + 1):
            of_program(self.scan / f"Luke{number}", number, f"{number}_")
        with self.assertRaisesRegex(ValueError, f"several units.*Luke{NUMBER}, Luke{NUMBER + 1}"):
            find_record(self.scan)

    def test_what_is_not_taken(self):
        ones, zeros = (0xFFFFFFFF,) * 4, (0,) * 4
        named = {"named for another": {"number": NUMBER + 1}, "laid out otherwise": {"days": ((2005, 25, 11), (2006, 4, 3), None)},
                 "no day of setting up": {"days": ((2005, 11, 25), None, None)}, "no counters": {"counters": zeros}, "no counters in": {"counters": ones}}
        for i, (words, more) in enumerate(named.items()):
            with self.subTest(words), self.assertRaisesRegex(ValueError, words):
                find_record(of_program(self.scan / f"{i}", **more))
        cut = of_program(self.scan / "cut")
        (cut / f"{NUMBER}_{r.COUNTERS_FILE}").write_bytes(bytes(12))
        with self.assertRaisesRegex(ValueError, "these have 16 and 12"):
            find_record(cut)
        (cut / f"{NUMBER}_{r.COUNTERS_FILE}").unlink()
        with self.assertRaisesRegex(ValueError, "no SETUP_INFO.BIN with"):
            find_record(cut)

    def test_the_command(self):
        folder, out = of_program(self.scan / f"Luke{NUMBER}"), io.StringIO()
        self.assertEqual(command.main(["record", str(folder)], out), 0)
        self.assertEqual(out.getvalue(), f"Unit {NUMBER}, set up 2006-04-03, counters (1200, 340, 5, 678)\n")
        self.assertEqual(command.main(["record", str(self.scan / "nowhere")], out), 1)
        with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
            command.main(["record"], out)

    def test_a_session_begun_with_the_folder_reaches_the_light(self):
        folder, out, lines = of_program(self.scan / f"Luke{NUMBER}"), io.StringIO(), iter(("start", "power", "init", "off", "quit"))
        code = command.main(["session", "--simulate", "--speed", "20000", "--folder", str(self.scan.parent / "s"), "--record", str(folder)], out, lambda prompt: next(lines))
        self.assertEqual(code, 0)
        self.assertIn("Ready. Next: calibrate", out.getvalue())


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

    def test_a_measurement_is_typed_with_its_word(self):
        said = self.typed("start", "power", "init", "measure", "measure leds drain", "measure leds", "state", "film", "off", "quit")
        for words in ("Not now: it is `measure leds` or `measure drain`", "Not now: measure takes one word", "Found:   red 71",
                      "Not now: the scanner measured", "light warm, film: none; the automatic carrier, in its place, mask: 135F", "The scanner is off"):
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
