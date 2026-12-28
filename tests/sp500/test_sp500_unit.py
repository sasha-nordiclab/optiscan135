"""A unit's whole record taken apart (optiscan/sp500/unit.py), the command that shows it, and the service menu (service.py). The record here is made up: a real
unit's never goes into the repository. No scanner is needed."""

import io
import json
import os
import struct
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path

from optiscan.sp500 import __main__ as command
from optiscan.sp500 import guard, service, unit
from optiscan.sp500 import message as m
from optiscan.sp500 import requests as r
from optiscan.sp500.simulated import unit_file

PROFILE = bytes(range(256)) * 3 + bytes(136)


def made_up(leds=(60, 140, 120, 131, 8, 15, 8), leds_day=(2005, 11, 21)) -> bytes:
    """A record as a scanner keeps it: ff where nothing was written."""
    data = bytearray(b"\xff" * r.UNIT_FILE_SIZE)
    struct.pack_into(">IHBB", data, 0, 0x112233, 2005, 11, 25)
    struct.pack_into(">IHBB", data, 0x14, 584, 2005, 11, 20)
    struct.pack_into(">HBB", data, 0x1C, 2006, 4, 3)
    struct.pack_into(">7HHBB", data, 0x24, *leds, *leds_day)
    struct.pack_into(">HBBBBH", data, 0x38, 2006, 5, 1, 9, 30, 0x1543)
    struct.pack_into(">HBBBBH", data, 0x40, 2006, 5, 2, 17, 5, 0xF016)
    struct.pack_into(">HBB", data, 0x358, 2005, 11, 22)
    struct.pack_into(">4H", data, 0x35C, 12, 1388, 14, 492)
    struct.pack_into(">2H", data, 0x35C + 4 * 500, 166, 1010)
    struct.pack_into(">2H", data, 0x35C + 4 * 800, 103, 1414)
    for at in (0x148C, 0x1818):
        struct.pack_into(">HBB", data, at, 2005, 11, 23)
        data[at + 4:at + 908] = PROFILE
    struct.pack_into(">4I", data, 0x1BA4, 1200, 340, 5, 678)
    struct.pack_into(">I", data, 0x1BB4, 0)
    struct.pack_into(">2HHBB", data, 0x1BB8, 104, 163, 2005, 11, 24)
    struct.pack_into(">2HHBB", data, 0x1BC0, 0, 166, 2005, 11, 16)
    return bytes(data)


def carrier_files(newest=1, faults=((0x1388, 7), (0x1543, 2), (0x1558, 30))) -> tuple[bytes, bytes]:
    """The carrier's two files, with three faults in the ring: the place `newest` holds the last."""
    adjustment = bytearray(388)
    adjustment[:0x20] = struct.pack(">IHH", 388, 0x20, 0x1600) + b"Aj" + bytes(6) + struct.pack(">IHHH", 5, 1, 0xAAAA, 0x7857) + bytes(6)
    adjustment[0x20:0x2A] = bytes.fromhex("12345678") + bytes(5) + b"A"
    kept = bytearray(2272)
    kept[:0x20] = struct.pack(">IHH", 2272, 0x20, 0x1200) + b"Err" + bytes(5) + struct.pack(">IHHH", 39, 1, 0xAAAA, 0x2963) + bytes(6)
    for place, (code, times) in enumerate(faults):
        struct.pack_into(">2H", kept, 0x20 + 4 * place, code, times)
    ring = 0x20 + 4 * 259
    struct.pack_into(">2H", kept, ring, newest, newest + 1)
    for place, (when, code) in {newest + 1: ("20061101120933", 0x1558), 0: ("20061102080000", 0x1543), newest: ("20061102080115", 0x1388)}.items():
        kept[ring + 4 + 12 * place:ring + 16 + 12 * place] = bytes.fromhex(when) + bytes(1) + struct.pack(">HH", code, 0)
    return bytes(adjustment), bytes(kept)


class Taken(unittest.TestCase):
    def test_every_field_is_read_from_its_place(self):
        record = unit.Record.of(made_up())
        self.assertEqual((record.number, record.shipped, record.set_up), (0x112233, date(2005, 11, 25), date(2006, 4, 3)))
        self.assertEqual((record.optics, record.optics_day), (584, date(2005, 11, 20)))
        self.assertEqual((record.leds, record.leds_day), ((60, 140, 120, 131, 8, 15, 8), date(2005, 11, 21)))
        self.assertEqual(record.faults, (unit.Fault(datetime(2006, 5, 1, 9, 30), 0x1543), unit.Fault(datetime(2006, 5, 2, 17, 5), 0xF016)))
        self.assertEqual((record.grey, record.grey_day), ((((12, 1388), (14, 492)), ((166, 1010),), ((103, 1414),)), date(2005, 11, 22)))
        self.assertEqual((record.negative, record.negative_day, record.positive), (PROFILE, date(2005, 11, 23), PROFILE))
        self.assertEqual(record.counters, (1200, 340, 5, 678))
        self.assertEqual((record.drain, record.drain_day), ((104, 163), date(2005, 11, 24)))
        self.assertEqual((record.sampling, record.sampling_day), ((0, 166), date(2005, 11, 16)))

    def test_the_pieces_fill_the_file_to_its_end(self):
        self.assertEqual(unit.GREY + 4 + 4 * sum(unit.GREY_LISTS), unit.NEGATIVE)
        self.assertEqual(unit.NEGATIVE + 4 + unit.PROFILE, unit.POSITIVE)
        self.assertEqual(unit.POSITIVE + 4 + unit.PROFILE, unit.COUNTERS)
        self.assertEqual(unit.FAULT_LIST + 8 * unit.FAULTS, unit.GREY)
        self.assertEqual(unit.SAMPLING + 8, r.UNIT_FILE_SIZE)

    def test_it_agrees_with_what_goes_back_to_the_scanner(self):
        whole, part = unit.Record.of(made_up()), r.UnitRecord.from_file(made_up())
        self.assertEqual((whole.counters, whole.set_up, whole.number), (part.counters, part.set_up, part.number))

    def test_a_file_of_another_size_is_not_a_record(self):
        with self.assertRaisesRegex(ValueError, "7112 bytes, this has 7111"):
            unit.Record.of(made_up()[:-1])

    def test_a_record_with_nothing_in_it_reads_as_nothing(self):
        record = unit.Record.of(unit_file())  # the made-up scanner's: zeros but for the places a session reads
        self.assertEqual((record.optics_day, record.faults, record.grey), (None, (), ((), (), ())))
        self.assertIn("Colour, negative       none", "\n".join(unit.sheet(record)))

    def test_the_sheet_has_a_line_for_every_setting(self):
        sheet = "\n".join(unit.sheet(unit.Record.of(made_up())))
        for line in ("Unit 1122867: sent out 2005-11-25, set up 2006-04-03", "Optics                 0.584",
                     "LED currents           R G B IR 60 140 120 131 | live 8 15 8", "of 2005-11-21", "Sensor, drain voltage  104 163",
                     "Sensor, sampling       feed-through 0 data 166", "Grey pixels            2 + 1 + 1 of 500 + 300 + 300", "Colour, slide          904 bytes",
                     "Counters               1200 340 5 678", "Faults kept            2 of 100", "2006-05-02 17:05 f016"):
            self.assertIn(line, sheet)
        self.assertNotIn("Not read", sheet)

    def test_a_stretch_nobody_reads_is_shown_when_something_is_in_it(self):
        data = bytearray(made_up())
        data[0x20:0x24] = bytes.fromhex("00010203")
        self.assertIn("Not read, and not empty: +0x20 00010203", "\n".join(unit.sheet(unit.Record.of(bytes(data)))))

    def test_what_changed_between_two_records(self):
        before = unit.Record.of(made_up())
        after = unit.Record.of(made_up(leds=(67, 155, 140, 131, 9, 16, 9), leds_day=(2024, 8, 7)))
        self.assertEqual(unit.changes(before, before), [])
        self.assertEqual(unit.changes(before, after), ["the LED currents: 60 140 120 131 8 15 8 -> 67 155 140 131 9 16 9",
                                                       "the LED currents, its day: 2005-11-21 -> 2024-08-07"])


class OfTheCarrier(unittest.TestCase):
    def test_its_number_and_its_faults(self):
        carrier = unit.Carrier.of(*carrier_files())
        self.assertEqual((carrier.number, carrier.letter, carrier.written), ("12345678", "A", 39))
        self.assertEqual(carrier.counts, ((0x1558, 30), (0x1388, 7), (0x1543, 2)))
        self.assertEqual([(str(fault.when), fault.code) for fault in carrier.recent],
                         [("2006-11-01 12:09:33", 0x1558), ("2006-11-02 08:00:00", 0x1543), ("2006-11-02 08:01:15", 0x1388)])
        sheet = "\n".join(carrier.sheet())
        self.assertIn("Carrier 12345678, kind A", sheet)
        self.assertIn("   30 x 0x1558: the film is jammed in the carrier", sheet)
        self.assertTrue(sheet.endswith("2006-11-02 08:01:15 0x1388: the carrier was taken out"), sheet)

    def test_either_file_alone(self):
        adjustment, faults = carrier_files()
        self.assertEqual(unit.Carrier.of(adjustment, None).sheet(), ["Carrier 12345678, kind A"])
        self.assertEqual(unit.Carrier.of(None, faults).sheet()[0], "Carrier (its adjustment file is not here)")

    def test_other_files_are_refused(self):
        adjustment, faults = carrier_files()
        for pair in ((faults, None), (None, adjustment), (adjustment[:-1], None), (None, faults + bytes(1))):
            with self.assertRaisesRegex(ValueError, "not a carrier's file"):
                unit.Carrier.of(*pair)


class Shown(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def run_command(self, *words) -> tuple[int, str]:
        out = io.StringIO()
        return command.main([str(word) for word in words], out), out.getvalue()

    def test_the_sheet_of_a_file(self):
        (self.folder / r.UNIT_FILE).write_bytes(made_up())
        code, said = self.run_command("service", self.folder / r.UNIT_FILE)
        self.assertEqual(code, 0)
        self.assertIn("LED currents           R G B IR 60 140 120 131 | live 8 15 8", said)

    def test_a_sessions_folder_gives_the_last_record_the_scanner_gave(self):
        first, last = self.folder / r.UNIT_FILE, self.folder / "Luke_U_idfile-2.bin"
        first.write_bytes(made_up())
        last.write_bytes(made_up(leds=(67, 155, 140, 131, 9, 16, 9)))
        os.utime(first, ns=(1_000_000_000, 1_000_000_000))
        os.utime(last, ns=(2_000_000_000, 2_000_000_000))
        self.assertEqual(unit.find(self.folder), last)
        code, said = self.run_command("service", self.folder, "--against", first)
        self.assertEqual(code, 0)
        self.assertIn("the LED currents: 60 140 120 131 8 15 8 -> 67 155 140 131 9 16 9", said)
        self.assertIn(": the same", self.run_command("service", self.folder, "--against", last)[1])

    def test_the_carriers_files_beside_the_record_are_shown_with_it(self):
        adjustment, faults = carrier_files()
        (self.folder / "CyA12345678Aj.dat").write_bytes(adjustment)
        (self.folder / "CyA12345678Err.dat").write_bytes(faults)
        code, said = self.run_command("service", self.folder)  # as in a session that went on from an earlier one: no record of the unit
        self.assertEqual(code, 0)
        self.assertIn("The record cannot be read: no Luke_U_idfile.bin", said)
        self.assertIn("Carrier 12345678, kind A", said)
        (self.folder / r.UNIT_FILE).write_bytes(made_up())
        code, said = self.run_command("service", self.folder / r.UNIT_FILE)
        self.assertEqual(code, 0)
        self.assertLess(said.index("Unit 1122867"), said.index("Carrier 12345678"))

    def test_without_a_path_it_is_the_menu(self):
        code, said = self.run_command("service")
        self.assertEqual(code, 0)
        self.assertIn("This command sends nothing", said)
        for tool in (*service.SCANNER, *service.CARRIER_TOOLS):
            self.assertIn(f"  {tool.number:>3}  {tool.name}\n", said)
        numbers = [tool.number for tool in (*service.SCANNER, *service.CARRIER_TOOLS)]
        self.assertEqual(len(numbers), len(set(numbers)))

    def test_of_the_menus_requests_only_the_calibration_two_measurements_and_the_sessions_currents_can_be_sent(self):
        """What keeps or moves is not in the guard's list, so none of it can go out by a slip."""
        named = {0x3390, 0x3391, 0x33BB, 0x3384, 0x33C6, 0x33BE, 0x33BF, 0x33C0, 0x33C1, 0x338F, 0x338E, 0x312C, 0x312E, 0x312F, 0x33BC, 0x338C}
        frames = {m.FRAMES_BEGIN, m.FRAME_GET, m.FRAMES_END}
        sent = {m.MEASURE_LEDS, m.MEASURE_DRAIN, m.SET_LEDS, m.MEASURE_OFFSET, m.MEASURE_DARK, m.MEASURE_GREY, *frames}
        self.assertEqual(set(guard._REQUESTS) & named, sent)
        self.assertIn(m.CALIBRATE, guard._REQUESTS)
        for code in sorted(named - sent):
            for to in (m.MAIN, m.ENGINE):
                with self.assertRaisesRegex(guard.Refused, "no use for the code"):
                    guard.check(m.Message(m.SCAN_PROGRAM, to, code, bytes(8)), set(guard.STEPS))

    def test_the_menu_and_a_units_values_as_data(self):
        code, said = self.run_command("service", "--json")
        sheet = json.loads(said)
        self.assertEqual((code, sheet["unit"], sheet["state"]), (0, None, None))
        self.assertEqual([tool["number"] for tool in sheet["tools"]], [tool.number for tool in (*service.SCANNER, *service.CARRIER_TOOLS)])
        (self.folder / r.UNIT_FILE).write_bytes(made_up())
        adjustment, faults = carrier_files()
        (self.folder / "CyA12345678Aj.dat").write_bytes(adjustment)
        (self.folder / "CyA12345678Err.dat").write_bytes(faults)
        sheet = json.loads(self.run_command("service", "--json", self.folder)[1])
        self.assertEqual((sheet["unit"]["number"], sheet["carrier"]["number"]), (1122867, "12345678"))
        leds = next(tool for tool in sheet["tools"] if tool["number"] == 104)
        self.assertEqual(leds["values"]["leds"]["mA"], [6.0, 14.0, 12.0, 13.1, 0.8, 1.5, 0.8])
        self.assertEqual([action["step"] for action in leds["actions"]], ["measure leds", "currents", "table"])
        self.assertEqual((leds["actions"][0]["ready"], leds["actions"][0]["found"]), (None, None))  # no scanner says anything here
        self.assertEqual(self.run_command("service", "--json", self.folder / "elsewhere" / "none.bin")[0], 1)

    def test_what_is_not_a_record_is_said_and_nothing_else(self):
        (self.folder / "short.bin").write_bytes(bytes(10))
        for path in (self.folder / "short.bin", self.folder / "none.bin", self.folder):
            code, said = self.run_command("service", path)
            self.assertEqual((code, said.startswith("The record cannot be read: ")), (1, True), said)


if __name__ == "__main__":
    unittest.main()


class AsData(unittest.TestCase):
    def test_every_value_a_tool_shows_is_in_the_record(self):
        data = unit.Record.of(made_up()).as_data()
        json.dumps(data)
        for tool in (*service.SCANNER, *service.CARRIER_TOOLS):
            for name in tool.shows:
                self.assertIn(name, data, tool.name)

    def test_a_fault_has_its_words_and_fujifilms_number(self):
        self.assertEqual(unit.Fault(datetime(2026, 12, 1, 15, 27), 0xF019).as_data(),
                         {"when": "2026-12-01T15:27:00", "code": 0xF019, "words": "the mask was not found in a correction", "fujifilm": "SP-4425"})
        self.assertEqual([r.fujifilm(number) for number in (0xF001, 0xF015, 0xF016, 0xF4B5, 0x1543)], ["SP-4401", "SP-4421", "SP-4422", None, None])

    def test_a_light_at_its_limit_is_named_and_nothing_kept_is_none(self):
        self.assertEqual(unit.Record.of(made_up(leds=(300, 190, 200, 131, 300, 18, 17))).as_data()["leds"]["at_limit"], ["red", "blue", "live red"])
        blank = unit.Record.of(b"\xff" * r.UNIT_FILE_SIZE).as_data()
        self.assertEqual((blank["leds"]["mA"], blank["leds"]["at_limit"], blank["drain"]["values"]), ([None] * 7, [], [None, None]))

    def test_what_a_step_needs_against_what_a_carrier_says(self):
        def state(carrier: str, ready: int = 1) -> r.State:
            body = bytearray(0x44)
            body[8:14] = bytes.fromhex(carrier)
            struct.pack_into(">H", body, 0x28, ready)
            return r.State.unpack(bytes(body))

        ready, bare, none, new = state("120110040210"), state("120110040010"), state("004000000000"), state("024110000020", 0)  # the middle two as units said
        self.assertEqual([(c.automatic, c.seated, c.mask) for c in (r.Carrier(s.carrier) for s in (ready, bare, none, new))],
                         [(True, True, 2), (True, True, 0), (False, False, 0), (False, False, 0)])
        drain, leds = service.ACTIONS["measure drain"].needs, service.ACTIONS["measure leds"].needs
        self.assertEqual([need for need in drain if service.met(need, ready, True) is False], [service.MASKS_OUT])
        self.assertEqual([need for need in drain if service.met(need, bare, True) is not True], [])
        self.assertEqual([service.met(need, none, True) for need in drain], [True, True, True, False, None])
        self.assertEqual([need for need in leds if service.met(need, new, False) is False], [service.JUST_ON, service.WARM, service.CARRIER])
        self.assertEqual({service.met(need, None) for need in drain}, {None})
        told = {action["step"]: action["ready"] for tool in service.sheet(state=ready, just_on=True)["tools"] for action in tool["actions"]}
        self.assertEqual(told, {"calibrate": True, "measure dark": True, "measure leds": True, "currents": None, "table": None, "measure drain": False, "measure grey": True, "measure offset": True, "sensor": None})

