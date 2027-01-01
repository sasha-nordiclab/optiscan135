"""The scanner tester (tools/tester) on its made-up scanner: the steps, the recordings, the archive, the server."""

import json
import os
import struct
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

import optiscan
from optiscan.plustek import models
from tests.helpers.locked import locked
from tests.helpers.owners import owner
from tools.tester import drive, entry, infrared, pcap, plan, run as run_module, server, windows
from tools.tester.mac import Mac, Pretend, Problem, Unread, devices_of
from tools.tester.run import Run, measure

ROOT = Path(__file__).resolve().parents[2]


def every(run):
    """Every check ticked, not only the usual ones."""
    run.choose_checks([s.id for s in plan.trials(run.model())], "")


class TesterCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.system = Pretend(0x181F, seconds=0.2)
        disk = mock.patch("tools.tester.run.shutil.disk_usage", return_value=mock.Mock(free=10**12))
        disk.start()
        self.addCleanup(disk.stop)
        self.run_ = self.fresh()

    def fresh(self):
        return Run(self.system, self.home, self.home, off_seconds=0.3)

    def wait(self, run, seconds=10):
        end = time.time() + seconds
        while run.busy:
            self.assertLess(time.time(), end, "the job did not finish")
            time.sleep(0.02)

    def begin(self):
        self.run_.choose_scanner(0x181F)
        self.run_.choose_program("/Pretend/VueScan.app")
        return self.run_


class TestPlan(unittest.TestCase):
    def test_infrared_step_follows_the_model(self):
        def ids(product):
            return [s.id for s in plan.checks(plan.model(product), "SilverFast")]
        self.assertNotIn("infrared", ids(0x1422))
        self.assertIn("infrared", ids(0x1436))
        self.assertIn("infrared", ids(0xFFFF))   # not known: asked

    def test_the_usual_checks_follow_what_is_known(self):
        def usual(product):
            return {s.id for s in plan.steps(plan.model(product)) if s.kind == "record"}
        self.assertLessEqual({"open", "plain", "infrared", "top", "medium", "exposure"}, usual(0x1B00))   # 120 Pro: nothing known
        self.assertNotIn("medium", usual(0x181F))
        self.assertNotIn("exposure", [s.id for s in plan.checks(plan.model(0x1B00), "QuickScan Plus")])   # it has none

    def test_panorama_and_whole_strip_follow_the_holder(self):
        def ids(product):
            return {s.id for s in plan.checks(plan.model(product), "VueScan")} & {"panorama", "strip"}
        self.assertEqual([ids(p) for p in (0x1422, 0x1436, 0x1406, 0x1B00, 0x181F)],
                         [{"panorama"}, {"panorama"}, {"strip"}, {"strip"}, set()])

    def test_two_machines_under_one_id(self):
        self.assertEqual(plan.model(0x0C3B, 0x0400).name, "OpticFilm 7600i (v1)")
        self.assertEqual(plan.model(0x0C3B, 0x0605).chip, "GL845")
        self.assertEqual(plan.model(0x0C3B, 0x9999).name, "OpticFilm 7600i")

    def test_every_model_is_described(self):
        self.assertFalse(set(plan.MODELS) & plan.PAPER)
        for m in plan.MODELS.values():
            self.assertTrue(m.known and m.level in plan.LEVELS, m.name)

    def test_programs(self):
        self.assertEqual(plan.program_kind("SilverFast 9"), "SilverFast")
        self.assertIsNone(plan.program_kind("Safari"))
        self.assertEqual({plan.program_kind(n) for n in ("CyberView X-MF", "PfsLoader.exe")}, {"CyberView X"})

    def test_a_small_scan_of_a_primefilm_counts(self):
        steps = {s.id: s for s in plan.checks(plan.model(0x0119), "VueScan", True)}
        told = {"commands": 5000, "image_bytes": 852 * 1240 * 3}   # 900 dpi, 8 bits
        self.assertTrue(run_module.good(steps["low"], told))
        self.assertFalse(run_module.good(steps["plain"], told))
        self.assertIn("lock", steps)
        self.assertNotIn("lock", {s.id for s in plan.checks(plan.model(0x0119), "CyberView X", True)})

    def test_the_steps_of_an_rps_10m(self):
        m = plan.model(0x0144)
        self.assertEqual((plan.vendor_of(0x0144), m.infrared, m.strip, m.windows_only), (0x05E3, True, True, False))
        for program, more in (("CyberView X", []), ("VueScan", ["lock"])):
            found = plan.checks(m, program)
            self.assertEqual([s.id for s in found if s.usual], ["open", "load", "preview", "plain", "infrared", "low", "top", "frames", *more])
            self.assertEqual([s.id for s in found if not s.usual], ["exposure", "slides", "ladder", "cancel"])
            self.assertEqual([s.title for s in found if s.id in ("plain", "low", "top")], ["Scan at 5000 dpi", "Scan at 2500 dpi", "Scan at 10000 dpi"])
            self.assertTrue(all(s.infrared is None for s in found))   # the 135i's reading of its registers does not fit it
            texts = " ".join(" ".join(s.todo) for s in found)
            self.assertIn("Cmd+Q", texts)
            for word in ("holder", "Windows", "Finish the recording", "Preparing film scanner", "1800", "900 dpi"):
                self.assertNotIn(word, texts)
        by_hand = " ".join(" ".join(s.todo) for s in plan.checks(m, "CyberView X", True))
        self.assertIn("press Finish the recording", by_hand)
        self.assertNotIn("Cmd+Q", by_hand)

    def test_devices_without_the_serial_number(self):
        tree = {"IORegistryEntryChildren": [
            {"idVendor": 0x07B3, "idProduct": 0x1436, "bcdDevice": 256, "USB Serial Number": "SECRET"}, {"idVendor": 1, "idProduct": 2}]}
        found = devices_of(tree)
        self.assertEqual([d["product"] for d in found], [0x1436])
        others = {"IORegistryEntryChildren": [{"idVendor": 0x05E3, "idProduct": 0x0608}, {"idVendor": 0x05E3, "idProduct": 0x0144}, {"idVendor": 0x2770, "idProduct": 0x0144}]}
        self.assertEqual([d["product"] for d in devices_of(others)], [0x0144])   # a hub of Genesys's is no scanner
        self.assertNotIn("SECRET", str(found))


class TestRun(TesterCase):
    def test_a_whole_test_to_the_archive(self):
        run = self.begin()
        run.record("plain")
        self.wait(run)
        self.assertEqual(run.error, "")
        self.assertEqual(run.data["results"]["plain"]["status"], "check")
        run.answer("plain", False, f"saved in {Path.home()}/x")
        run.pack([])
        self.wait(run)
        self.assertEqual(run.error, "")
        with zipfile.ZipFile(run.data["archive"]["path"]) as z:
            names = [n.split("/", 1)[1] for n in z.namelist()]
            report = z.read(next(n for n in z.namelist() if n.endswith("report.md"))).decode()
        self.assertIn("state.json", names)
        self.assertTrue(any(n.endswith("-plain.log") for n in names))
        self.assertIn("OpticFilm 8300i", report)
        self.assertNotIn(str(Path.home()), report)

    def test_choice_of_checks_and_the_name(self):
        run = self.begin()
        run.choose_checks(["low", "cancel", "nonsense"], "OpticFilm 8300i Ai")
        self.assertEqual([s.id for s in run.steps() if s.kind == "record"], ["low", "cancel"])
        self.assertIn("Written on it: OpticFilm 8300i Ai", run.report())
        with self.assertRaisesRegex(Problem, "at least one"):
            run.choose_checks([], "")
        with self.assertRaisesRegex(Problem, "no such step"):
            run.record("plain")

    def test_a_recorded_check_stays_in_the_report_when_unticked(self):
        run = self.begin()
        run.record("plain")
        self.wait(run)
        run.choose_checks(["low"], "")
        self.assertIn("Scan at 3600 dpi", run.report())

    def test_paper_scanners_are_refused(self):
        self.system.product = 0x1801
        with self.assertRaisesRegex(Problem, "paper"):
            self.run_.choose_scanner(0x1801)

    def test_goes_on_after_the_window_was_closed(self):
        self.begin().record("plain")
        self.wait(self.run_)
        again = self.fresh()
        again.choose_scanner(0x181F)
        self.assertIn("measured", again.data["results"]["plain"])
        self.assertEqual(again.folder, self.run_.folder)

    def test_a_recording_without_a_scan_does_not_count(self):
        run = self.begin()
        self.system.seconds = 60
        run.record("plain")
        while run.busy == "prepare":
            time.sleep(0.01)
        run.stop()
        self.wait(run)
        self.assertEqual(run.data["results"]["plain"]["status"], "empty")

    def test_not_while_a_scanning_program_is_open(self):
        run = self.begin()
        self.system.running = lambda: ["SilverFast"]
        with self.assertRaisesRegex(Problem, "SilverFast is open"):
            run.record("plain")

    def test_a_fresh_start_waits_for_off_and_on(self):
        run = self.begin()
        run.cycle()
        self.assertEqual(run.phase, "off")
        self.system.unplugged_until = time.time() + 1.5
        self.wait(run)
        self.assertEqual((run.error, run.data["results"]["cycle"]["status"]), ("", "done"))

    def test_switched_on_too_early(self):
        run = self.begin()
        run.off_seconds = 5
        self.system.unplugged_until = time.time() + 1
        run.cycle()
        self.wait(run)
        self.assertIn("too early", run.error)
        self.assertNotIn("cycle", run.data["results"])

    def names(self, run):
        with zipfile.ZipFile(run.data["archive"]["path"]) as z:
            return sorted(n.split("/", 1)[1] for n in z.namelist())

    def test_only_the_last_whole_recording_of_a_step_is_packed(self):
        run = self.begin()
        for _ in range(2):
            run.record("plain")
            self.wait(run)
            time.sleep(1.1)   # the name of a recording holds the second it began
        first, second = run.data["results"]["plain"]["files"]
        self.assertEqual(run.data["results"]["plain"]["kept"], second)
        (run.folder / "usb-20260101-000000-plain.log").write_text("half written, named by no result")
        self.assertEqual(run.snapshot()["earlier"]["files"], 1)
        run.pack([])
        self.wait(run)
        self.assertEqual(self.names(run), ["report.md", "state.json", second])
        run.data["archive"] = None
        time.sleep(1.1)
        run.pack([], every=True)
        self.wait(run)
        self.assertEqual(self.names(run), ["report.md", "state.json", first, second])

    def test_a_failed_attempt_does_not_replace_a_whole_one(self):
        run = self.begin()
        run.record("plain")
        self.wait(run)
        whole = run.data["results"]["plain"]["kept"]
        time.sleep(1.1)
        self.system.seconds = 60
        run.record("plain")
        while run.busy != "record":
            time.sleep(0.01)
        run.stop()
        self.wait(run)
        result = run.data["results"]["plain"]
        self.assertEqual((result["status"], result["kept"], len(result["files"])), ("empty", whole, 2))
        self.assertEqual([p.name for p in run._attempts()], [whole])

    def test_a_program_that_does_not_quit_is_stopped(self):
        run = self.begin()
        self.system.deaf = True
        with mock.patch.object(run_module, "END_SECONDS", 0.3):
            run.record("plain")
            while run.busy != "record":
                time.sleep(0.01)
            started = time.time()
            run.stop()
            self.wait(run)
        self.assertLess(time.time() - started, 5)
        self.assertEqual((run.error, run.data["results"]["plain"]["killed"]), ("", True))

    def test_a_program_that_cannot_be_stopped_does_not_hold_the_tester(self):
        run = self.begin()
        self.system.deaf = True
        self.system.kill = lambda process: None
        with mock.patch.object(run_module, "END_SECONDS", 0.2):
            run.record("plain")
            while run.busy != "record":
                time.sleep(0.01)
            process = run.process
            run.stop()
            self.wait(run, 15)
        self.assertIn("does not quit", run.error)
        process.kill()

    def test_a_recording_that_waits_for_disk_space_is_read_again(self):
        run = self.begin()
        finish, calls = self.system.finish, []

        def full(log, product):
            calls.append(log)
            if len(calls) == 1:
                raise Unread("The disk is too full to read the recording.")
            return finish(log, product)
        self.system.finish = full
        run.record("plain")
        self.wait(run)
        result = run.data["results"]["plain"]
        self.assertEqual((result["status"], "measured" in result), ("unread", False))
        self.assertIn("too full", run.error)
        self.assertEqual(run._attempts(), [])
        with self.assertRaisesRegex(Problem, "Record this step first"):
            run.answer("plain", False, "")
        run.reread("plain")
        self.wait(run)
        self.assertEqual((run.error, run.data["results"]["plain"]["status"], calls[0]), ("", "check", calls[1]))
        with self.assertRaisesRegex(Problem, "no recording here"):
            run.reread("plain")

    def test_a_recording_that_ended_by_itself_is_not_a_whole_one(self):
        run = self.begin()
        self.system.ended = lambda process: "The recording stopped by itself because the disk was almost full."
        self.system.finish = lambda log, product: {"clipped": 3}
        run.record("plain")
        self.wait(run)
        result = run.data["results"]["plain"]
        self.assertNotIn("kept", result)
        self.assertEqual(len(result["warnings"]), 2)
        self.assertEqual(result["measured"]["clipped"], 3)
        self.assertIn("3 transfers are shorter", run.report())

    def test_names_and_addresses_are_taken_out(self):
        home = Path.home()
        text = Run._private(f"licence of jane.doe@example.org, file://{home}/x, /Volumes/a/{home.name}/b")
        self.assertEqual(text, "licence of (e-mail), file://~/x, /Volumes/a/user/b")
        with mock.patch("tools.tester.run.Path.home", return_value=Path("/Users/scanner")):
            if sys.platform != "win32":   # there the home folder is written with other strokes
                self.assertEqual(Run._private('"scanner": 1, "/Users/scanner/x", "/Volumes/scanner"', words=False), '"scanner": 1, "~/x", "/Volumes/user"')
            self.assertEqual(Run._private("the scanner of scanner"), "the user of user")

    def test_what_a_crashed_tester_left_is_swept_at_the_start(self):
        calls = []
        self.system.sweep = lambda home, spare=frozenset(): calls.append(spare) or 2
        self.system.leftovers = lambda copies: [{"key": "abc", "name": "SilverFast 9", "kind": "SilverFast", "bytes": 5}]
        waiting = self.home / "test-181f-1"
        waiting.mkdir()
        (waiting / "state.json").write_text(json.dumps({"results": {"top": {"status": "unread", "raw": "usb-1-top.log"}, "low": {"status": "done"}}}))
        run = self.fresh()
        run.start()
        self.assertEqual(calls, [{waiting / "raw-usb-1-top"}])
        self.assertIn("deleted", run.notes[0])
        self.assertEqual(run.snapshot()["leftovers"][0]["kind"], "SilverFast")

    def test_measure_tells_buttons_errors_and_a_cut_line(self):
        log = self.home / "x.log"
        log.write_text("t=0.1 CTL OUT rt=40 rq=04 val=0083 idx=0 len=2 ret=0 data=01\n"
                       "t=0.2 BULK IN pipe=3 len=1 ret=0 off=0\n"
                       "t=0.3 BULK IN pipe=1 len=512 ret=0 off=1\n"
                       "t=0.4 BULK IN pipe=1 len=512 ret=e00002d8 off=-\n"
                       "t=0.5 BULK IN pipe=3 len=1 ret=e00002c0 off=-\n"
                       "t=0.6 BULK IN pipe=1 len=\n")
        m = measure(log)
        self.assertEqual((m["commands"], m["signals"], m["image_bytes"], m["errors"], m["disconnects"]), (1, 1, 512, 1, 1))


def write(at, *pairs, value="0083"):
    """A register write as the recorder logs it."""
    data = "".join(f"{r:02x}{v:02x}" for r, v in pairs)
    return f"t={at:.6f} CTL OUT rt=40 rq=04 val={value} idx=0000 len={len(data) // 2} ret=0 data={data}"


def image(at, size=200_000):
    return f"t={at:.6f} BULK IN pipe=1 len={size} ret=0 off=0"


TOGGLE = (write(1, (0x0C, 0), (0x19, 0), (0x32, 0x1F)), write(2, (0x0C, 1), (0x19, 8)), write(2.1, (0x32, 0xBF)), image(3), image(4), write(5, (0x19, 0)))


class TestInfrared(unittest.TestCase):
    def passes(self, *lines):
        with tempfile.TemporaryDirectory() as d:
            Path(d, "x.log").write_text("\n".join(lines) + "\n")
            return infrared.passes(Path(d, "x.log"))

    def test_toggle_is_both_registers_and_image_data(self):
        self.assertEqual(self.passes(*TOGGLE), {"toggle": 1, "separate": 0})
        self.assertEqual(self.passes(write(1, (0x0C, 1)), image(2)), {"toggle": 0, "separate": 0})          # the line counter is off
        self.assertEqual(self.passes(write(1, (0x19, 8)), image(2)), {"toggle": 0, "separate": 0})
        self.assertEqual(self.passes(write(1, (0x0C, 1), (0x19, 8)), write(2, (0x19, 0)), image(3)), {"toggle": 0, "separate": 0})   # set, never scanned
        self.assertEqual(self.passes(write(1, (0x0C, 1), (0x19, 8), value="0183"), image(2)), {"toggle": 0, "separate": 0})   # other registers

    def test_a_pass_of_its_own_is_bit_5_without_the_line_counter(self):
        self.assertEqual(self.passes(write(1, (0x19, 0), (0x32, 0xB5)), image(2), write(3, (0x32, 0x95)), image(4)), {"toggle": 0, "separate": 1})
        self.assertEqual(self.passes(write(1, (0x32, 0x95)), image(2)), {"toggle": 0, "separate": 0})
        self.assertEqual(self.passes(write(1, (0x32, 0xB5)), image(2, 500)), {"toggle": 0, "separate": 0})   # too little for a scan

    def test_a_missing_or_cut_log(self):
        self.assertFalse(infrared.present(Path("/nonexistent/x.log")))
        self.assertEqual(self.passes("t=1.0 CTL OUT rt=40 rq=04 val=0083 idx=0000 len=2 ret=0 data=0c0", "t=2 BULK IN pipe=1 len="), {"toggle": 0, "separate": 0})

    OWNERS = owner("135i-alfonscarpio") / "logs"

    @unittest.skipUnless(OWNERS.is_dir(), "an owner's recordings are not here")
    def test_recordings_of_an_owner(self):
        seen = {p.name[4:-4]: infrared.present(p) for p in self.OWNERS.glob("usb-*.log")}
        self.assertTrue(seen["20261217-230855-infrared"])
        self.assertFalse(seen["20261217-230706-plain"])
        self.assertEqual([k for k, v in seen.items() if v and k > "20261217-23"], ["20261217-230855-infrared"])   # the clean sitting

    FIRST_RUN = owner("135i-schabert68") / "logs"   # the first archive of that owner, unpacked

    @unittest.skipUnless(FIRST_RUN.is_dir(), "an owner's recordings are not here")
    def test_a_scan_called_infrared_that_has_none(self):
        logs = sorted(self.FIRST_RUN.glob("usb-*.log"))
        self.assertIn("usb-20261217-175840-infrared.log", [p.name for p in logs])
        for path in logs:
            self.assertEqual(infrared.passes(path), {"toggle": 0, "separate": 0}, path.name)


class TestOurDriverOnA135i(TesterCase):
    """The trials of OptiScan's own driver (tools/tester/drive.py) on a made-up 135i."""

    def setUp(self):
        super().setUp()
        self.system = Pretend(0x1436, seconds=0.05)
        self.run_ = self.fresh()
        self.run_.choose_scanner(0x1436)
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        every(self.run_)

    def drive(self, step, command):
        self.run_.drive(step, command)
        self.wait(self.run_)
        self.assertEqual(self.run_.error, "")
        return self.run_.data["results"][step]

    def test_it_is_offered_for_a_135i_on_a_mac_only(self):
        for product in plan.DRIVEN:
            self.assertIn(plan.OWN, [p["kind"] for p in Run(Pretend(product), self.home, self.home).look()["programs"]])
        other = Run(Pretend(0x1824), self.home, self.home)
        self.assertNotIn(plan.OWN, [p["kind"] for p in other.look()["programs"]])
        windows = Run(Pretend(0x1436, windows=True), self.home, self.home)
        self.assertNotIn(plan.OWN, [p["kind"] for p in windows.look()["programs"]])
        with self.assertRaises(Problem):
            windows.choose_scanner(0x1436) or windows.choose_program(plan.OWN_PROGRAM["path"])

    def test_the_steps(self):
        steps = self.run_.steps()
        self.assertEqual([s.id for s in steps], ["scanner", "program", "checks", "cycle", "state", "moves", "again", "backin", "slot", "slotted", "ejected", "cancel", "low", "twice", "stopagain", "next",
                                                 "plain", "infrared", "strip", "previews", "frames", "six", "sweeps", "light", "stopstrip", "deep", "ultra", "stuck", "pack"])
        self.assertEqual([s.id for s in steps if s.kind == "drive" and s.usual],
                         ["state", "again", "backin", "slotted", "ejected", "cancel", "twice", "stopagain", "next", "previews", "frames", "six", "sweeps", "deep", "ultra"])
        commands = {s.id: s.commands for s in steps if s.kind == "drive"}
        self.assertEqual(commands["state"], ("stage",))
        self.assertEqual(commands["infrared"], ("start", "load", "infrared", "quit"))
        for names in commands.values():   # every command is one the driver has, behind a step of its lock
            self.assertTrue(all(c == "stage" or drive.GATE[c] in models.STEPS for c in names))
        try:   # the tester for Windows is built without pyusb, and has no trials of the driver
            from optiscan.plustek.model135i import of135i
        except ImportError:
            of135i = None
        if of135i:
            from optiscan.plustek.model8200i import driver8200i
            self.assertEqual(drive.STARTS_FROM, {**of135i.STARTS_FROM, **driver8200i.STARTS_FROM})
            self.assertEqual(drive.STARTS_ALSO_FROM, of135i.STARTS_ALSO_FROM)
        self.assertEqual(self.run_.snapshot()["own"], True)

    def test_reading_the_state_sends_nothing(self):
        result = self.drive("state", "stage")
        self.assertEqual((result["status"], result["stage"]["stage"]), ("done", "cold"))
        self.assertNotIn("runs", result)
        self.assertEqual(list(self.run_.folder.glob("own-*")), [])

    def test_a_round_of_commands(self):
        self.drive("low", "stage")
        self.assertEqual(self.run_.data["results"]["low"]["status"], "part")
        for command, after in (("start", "started"), ("load", "loaded"), ("scan:1200", "after scan")):
            result = self.drive("low", command)
            self.assertEqual((result["runs"][-1]["result"], result["stage"]["stage"], result["status"]), ("done", after, "part"))
        self.assertEqual(result["runs"][-1]["small"][0]["lines"], 2)
        result = self.drive("low", "quit")
        self.assertEqual((result["status"], result["stage"]["stage"]), ("part", "warm, holder"))   # one strip of two
        for command in ("start", "load", "scan:1200", "quit"):
            self.assertEqual(result["status"], "part")
            result = self.drive("low", command)
        self.assertEqual(result["status"], "check")
        with self.assertRaises(Problem):
            self.run_.drive("low", "infrared")   # not a command of this step
        self.run_.answer("low", False, "as usual")
        self.assertEqual(self.run_.data["results"]["low"]["status"], "done")
        self.assertIn("Two strips in a row at 1200 dpi, scan:1200: done", self.run_.report())

    def test_a_scan_that_stops_early(self):
        for _ in range(2):
            for command, after in (("start", "started"), ("load", "loaded"), ("scan:cancel", "scan stopped"), ("quit", "warm, holder")):
                result = self.drive("cancel", command)
                self.assertEqual((result["runs"][-1]["result"], result["stage"]["stage"]), ("done", after))
        self.assertEqual(result["status"], "check")
        for command in ("scan:1200", "scan:3600", "infrared", "scan8200:600", "load", "strip:preview", "strip:frames", "again:1200", "again:preview", "reload", "scan8300:cancel"):
            self.assertTrue(command.startswith(drive.STOPPABLE))
        for command in ("start", "quit", "eject", "out", "start8200", "restart8200", "home8200", "start8300"):
            self.assertFalse(command.startswith(drive.STOPPABLE))

    def test_a_stop_pressed_by_the_person_counts_where_a_stop_is_wanted(self):
        """schabert68 pressed Stop before the tester did, and the step was never whole (2026-12-22)."""
        wish = "ended at the person's wish"
        for command in ("scan:cancel", "strip:cancel", "scan8200:cancel", "scan8300:cancel"):
            self.assertEqual(drive._ended(wish, "scan stopped", command)["result"], "done")
            self.assertEqual(drive._ended(drive.FULL, "scan stopped", command, no_room=True)["result"], "ended")
        self.assertEqual(drive._ended(wish, "scan stopped", "scan:3600")["result"], "ended")

    def test_the_rounds_over_a_strip(self):
        for step, command, small in (("strip", "strip:preview", ["small-preview.raw"]), ("frames", "strip:frames", ["small-frame-1.raw", "small-preview.raw"]),
                                     ("six", "strip:six", ["small-frame-1.raw", "small-preview.raw"]), ("sweeps", "strip:sweeps", ["small-frame-1.raw", "small-preview.raw"])):
            for c in ("start", "load", command, "quit"):
                result = self.drive(step, c)
                self.assertEqual(result["runs"][-1]["result"], "done")
            self.assertEqual(result["status"], "check")
            scan = next(r for r in result["runs"] if r["command"] == command)
            self.assertEqual(sorted(s["file"] for s in scan["small"]), small)
            sent = {p.relative_to(self.run_.folder / scan["folder"]).as_posix() for p in self.run_._own() if scan["folder"] in p.parts}
            self.assertTrue({"strip.json", "preview/pass.json", *small} <= sent)
            self.assertFalse([p for p in sent if p.endswith(".raw") and not p.startswith("small-")])   # the scans stay

    def test_three_rounds_without_switching_off(self):
        for n in range(3):
            for command in ("start", "load", "quit"):
                result = self.drive("again", command)
            self.assertEqual(result["status"], "check" if n == 2 else "part")

    def test_a_command_from_the_wrong_place_sends_nothing(self):
        result = self.drive("moves", "load")   # the scanner is cold
        self.assertEqual((result["runs"][-1]["result"], result["status"]), ("refused", "part"))
        self.assertEqual(list(self.run_.folder.glob("own-*")), [])

    def test_a_command_that_stops_asks_for_an_answer(self):
        self.system.driver.stops = {"load"}
        self.assertEqual(self.drive("stuck", "out")["runs"][-1]["result"], "refused")   # no holder was left inside
        self.system.driver.stage = "cold, holder"
        for _ in range(2):   # an inch each time
            self.assertEqual(self.drive("stuck", "out")["runs"][-1]["after"], "started, holder")
        self.system.driver.stage = "cold"
        self.drive("moves", "start")
        result = self.drive("moves", "load")
        self.assertEqual((result["runs"][-1]["result"], result["status"], result["stage"]["stage"]), ("stopped", "check", "other"))
        self.run_.answer("moves", True, "the holder went in and came out again")

    def dying(self, step, command):
        """A command that ends with an error of the tester's page. Returns the step's result."""
        self.run_.drive(step, command)
        self.wait(self.run_)
        self.assertNotEqual(self.run_.error, "")
        return self.run_.data["results"][step]

    def packed(self):
        self.run_.pack([])
        self.wait(self.run_)
        self.assertEqual(self.run_.error, "")
        with zipfile.ZipFile(self.run_.data["archive"]["path"]) as z:
            return {n.split("/", 1)[1]: z.read(n).decode(errors="replace") for n in z.namelist()}

    def test_a_command_that_dies_keeps_its_log_and_says_what_happened(self):
        self.drive("moves", "start")
        self.system.driver.fails = {"load": OSError(5, "pipe error", f"{Path.home()}/x")}
        result = self.dying("moves", "load")
        run = result["runs"][-1]
        self.assertEqual((run["result"], run["failed"], run["after"], result["status"]), ("stopped", "OSError", "other", "check"))
        self.assertIn("pipe error", self.run_.error)
        self.assertIn("switch the scanner off", self.run_.error)   # no command starts from there
        held = self.packed()
        error = next(text for name, text in held.items() if name.endswith("-load/error.txt"))
        self.assertIn("Traceback", error)
        self.assertIn(f"OptiScan {optiscan.__version__}", error)
        self.assertTrue(any(name.startswith(run["folder"]) and name.endswith(".log") for name in held))
        self.assertIn("load: stopped (failed: OSError)", held["report.md"])
        self.assertIn(f"- Its driver: OptiScan {optiscan.__version__}", held["report.md"])
        self.assertNotIn(str(Path.home()), "".join(held.values()))
        self.run_.answer("moves", True, "")   # and the step goes on to the next
        self.assertEqual(self.run_.data["results"]["moves"]["status"], "done")

    def test_after_a_failure_the_scanner_says_where_to_go_on(self):
        self.assertIn("Go on with Take the holder in", drive.next_step(("start", "load", "quit"), "started"))
        self.assertIn('in the step "Stuck"', drive.next_step(("start", "load"), "cold, holder", (("Stuck", "out"),)))
        self.assertIn(drive.AFRESH, drive.next_step(("start", "load"), "other"))
        self.assertIn("does not answer", drive.next_step(("start", "load"), None))
        for stage in drive.STAGES:
            self.assertIn("The scanner reads as", drive.next_step(("start",), stage))

    def test_a_scanner_that_cannot_be_reached_is_in_the_file_too(self):
        class Gone(drive.Pretend):
            def look(self):
                raise OSError("no device")

            def run(self, command, out, progress=None, cancelled=None):
                raise OSError("no device")   # opening it: before any log
        self.run_.driver = Gone()
        self.assertIsNone(self.dying("state", "stage")["stage"]["stage"])
        self.assertIn("could not be reached", self.run_.error)
        result = self.dying("moves", "start")
        self.assertEqual((result["runs"][-1]["result"], result["runs"][-1]["failed"], result["status"]), ("refused", "OSError", "part"))
        held = self.packed()
        self.assertTrue(any(name.endswith("-start/error.txt") for name in held))
        self.assertIn("no device", held["report.md"])

    def test_a_tester_closed_in_a_command_still_has_its_log(self):
        self.drive("moves", "start")
        seen = []

        class Killed(drive.Pretend):
            def run(self, command, out, progress=None, cancelled=None):
                out.mkdir(parents=True)
                (out / "usb-1-load.log").write_text("NOTE begun\n")
                seen.append(json.loads(state.read_text()))   # what a tester killed here leaves on the disk
                return {"result": "done", "text": "", "after": "loaded", "seconds": 0.0}
        state = self.run_.folder / "state.json"
        self.run_.driver = Killed()
        self.drive("moves", "load")
        self.assertEqual(seen[0]["results"]["moves"]["runs"][-1]["result"], "running")
        state.write_text(json.dumps(seen[0]))
        self.run_ = self.fresh()
        self.run_.choose_scanner(0x1436)
        result = self.run_.data["results"]["moves"]
        self.assertEqual((result["runs"][-1]["result"], result["runs"][-1]["failed"], result["status"]), ("stopped", "closed", "check"))
        self.assertNotIn("stage", result)   # to be read again
        self.assertIn(f"{result['runs'][-1]['folder']}/usb-1-load.log", self.packed())

    def test_small_copies_that_cannot_be_made_do_not_lose_the_scan(self):
        with mock.patch.object(drive, "smalls", side_effect=OSError(28, "No space left on device")):
            result = self.drive("moves", "start")
        self.assertEqual(result["runs"][-1]["result"], "done")
        self.assertIn("No space", result["runs"][-1]["small_error"])

    def test_our_driver_dying_on_the_usb(self):
        """drive.Real with a scanner that is gone in the first transfer of a start: optiscan/plustek/model135i/of135i.py writes its log and
        its report and passes the error on."""
        try:
            import usb.core

            from optiscan.plustek.model135i import of135i  # noqa: F401
        except ImportError:
            self.skipTest("no pyusb")

        class Io:
            model, step = models.OF135I, None

            def open_like_vendor(self):
                raise usb.core.USBError("Pipe error", errno=32)

            def close(self):
                pass
        cold = {"001": 0x20, "101": 0xE8}
        with mock.patch.object(drive.Real, "_open", lambda real: Io()), mock.patch("optiscan.plustek.model135i.of135i.read_state", lambda io: dict(cold)), \
                mock.patch("optiscan.plustek.model135i.of135i.stage", lambda state: ("cold", "")):
            self.run_.driver = drive.Real()
            result = self.dying("moves", "start")
        run = result["runs"][-1]
        self.assertEqual((run["result"], run["failed"], run["after"]), ("stopped", "USBError", "cold"))
        self.assertIn("Go on with Start the scanner", self.run_.error)
        held = self.packed()
        self.assertEqual(sorted(Path(n).suffix for n in held if n.startswith(run["folder"])), [".bulk", ".json", ".log", ".txt"])
        self.assertNotIn(models.TRIAL_VARIABLE, os.environ)

    def test_a_round_over_a_strip_dying_on_the_usb(self):
        try:
            from optiscan.plustek.chip import sequence  # noqa: F401
            from optiscan.plustek.model135i import strip135i  # noqa: F401
        except ImportError:
            self.skipTest("no pyusb or numpy")

        class Io:
            model = models.OF135I

            def close(self):
                pass

        def dies(io, what, out, *more):   # in its second pass, with the first one's files written
            (out / "preview").mkdir(parents=True)
            (out / "preview" / "pass.raw").write_bytes(bytes(600))
            (out / "usb-1-frames.log").write_text("NOTE begun\n")
            (out / "strip.json").write_text('{"stopped": null}')
            raise sequence.UsbFailed("USB error at 'pass': Pipe error")
        self.drive("strip", "start")
        self.drive("strip", "load")
        with mock.patch.object(drive.Real, "_open", lambda real: Io()), mock.patch("optiscan.plustek.model135i.strip135i.run", dies), \
                mock.patch.object(drive.Real, "look", lambda real: {"stage": "other", "why": "", "registers": {}}):
            self.run_.driver = drive.Real()
            result = self.dying("strip", "strip:preview")
        self.assertEqual((result["runs"][-1]["result"], result["runs"][-1]["failed"], result["status"]), ("stopped", "UsbFailed", "check"))
        held = {name.rpartition("/")[2] for name in self.packed() if name.startswith(result["runs"][-1]["folder"])}
        self.assertEqual(held, {"strip.json", "usb-1-frames.log", "error.txt", "small.json"})   # and not the scan

    def test_the_file_holds_the_logs_and_small_copies_not_the_scans(self):
        for command in ("start", "load", "infrared", "quit"):
            self.drive("infrared", command)
        self.run_.pack([])
        self.wait(self.run_)
        self.assertEqual(self.run_.error, "")
        with zipfile.ZipFile(self.run_.data["archive"]["path"]) as z:
            names = [n.split("/", 1)[1] for n in z.namelist()]
        self.assertTrue(any(n.endswith("-infrared/small-infrared.raw") for n in names))
        self.assertTrue(any(n.endswith("-infrared/small-colour.raw") for n in names))
        self.assertTrue(any(n.endswith("-start/start.json") for n in names))
        self.assertEqual(sum(n.endswith(".log") for n in names), 4)
        self.assertFalse(any(n.endswith(("toggle.raw", "pass.raw")) for n in names))

    def test_the_small_copy(self):
        raw = self.home / "pass.raw"
        raw.write_bytes(b"".join(struct.pack("<3H", line, pixel, 7) for line in range(30) for pixel in range(26)))
        about = drive.small(raw, 26, self.home / "small.raw", first=1)
        self.assertEqual((about["pixels"], about["lines"], about["of_lines"]), (3, 3, 30))
        got = struct.unpack("<27H", (self.home / "small.raw").read_bytes())
        self.assertEqual(got[:9], (1, 0, 7, 1, 12, 7, 1, 24, 7))
        self.assertEqual(got[9], 13)


class TestEveryTrial(TesterCase):
    """Each trial of each model on the made-up scanners of the tester, by the button the page makes the main one."""

    def begin_with(self, product):
        self.system = Pretend(product, seconds=0)
        self.run_ = self.fresh()
        self.run_.choose_scanner(product)
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        every(self.run_)
        return self.run_

    def drive(self, step, command):
        self.run_.drive(step, command)
        self.wait(self.run_)
        self.assertEqual(self.run_.error, "")
        return self.run_.data["results"][step]

    def test_the_main_button_leads_through_every_step(self):
        for product, before in ((0x1436, "cold"), (0x1825, "not started"), (0x181F, "not started")):
            run = self.begin_with(product)
            for step in [s for s in run.steps() if s.kind == "drive"]:
                with self.subTest(product=hex(product), step=step.id):
                    self.system.driver.stage = "cold, holder" if step.id in ("slotted", "stuck") else before
                    result, pressed = self.drive(step.id, "stage"), []
                    while result["status"] == "part":
                        if step.id == "deep" and pressed == ["start", "load"]:   # switched off with the holder inside
                            self.system.driver.stage = "cold, holder"
                            self.drive(step.id, "stage")
                        pressed.append(run.snapshot()["due"][step.id])
                        self.assertIn(pressed[-1], step.commands)
                        result = self.drive(step.id, pressed[-1])
                        self.assertEqual(result["runs"][-1]["result"], "done")
                    self.assertEqual(pressed, [] if step.commands == ("stage",) else [*step.commands] * step.rounds)
                    if pressed:
                        run.answer(step.id, False, "")
            run.pack([])
            self.wait(run)
            self.assertEqual(run.error, "")
            with zipfile.ZipFile(run.data["archive"]["path"]) as z:
                held = {n.split("/", 1)[1] for n in z.namelist()}
                report = next(z.read(n).decode() for n in z.namelist() if n.endswith("report.md"))
            runs = [r for result in run.data["results"].values() for r in result.get("runs", [])]
            self.assertEqual({r["command"] for r in runs}, {c for s in run.steps() for c in s.commands if c != "stage"})
            for r in runs:   # the logs of every command, what a scan left small, never a scan
                files = {n for n in held if n.startswith(r["folder"] + "/")}
                self.assertTrue(any(n.endswith(".log") for n in files), r["folder"])
                self.assertIn(r["folder"], report)
                self.assertEqual(bool(drive.COMMANDS[r["command"]].room) and r["command"] != "scan8200:halt", any("/small-" in n for n in files), r["command"])
            self.assertFalse([n for n in held if n.endswith(".raw") and "/small-" not in n])

    def test_an_8300i_from_reading_to_the_longest_scan(self):
        run = self.begin_with(0x181F)
        self.assertEqual([(s.id, s.commands) for s in run.steps() if s.kind == "drive"], [
            ("state", ("stage",)), ("begin", ("start8300",)), ("low", ("start8300", "scan8300:1200")), ("cancel", ("start8300", "scan8300:cancel")),
            ("longer", ("start8300", "scan8300:exposure2", "scan8300:1200")), ("infraredlow", ("start8300", "scan8300:infrared1200")), ("plain", ("start8300", "scan8300:3600"))])
        for step in [s for s in run.steps() if s.kind == "drive"][1:]:
            self.assertIn("cut the power at once", " ".join(step.todo))
        self.assertIn("Only if Scan at 1200 dpi went well", " ".join(run.step("cancel").todo))
        self.assertEqual(self.drive("low", "scan8300:1200")["runs"][-1]["result"], "refused")   # not started
        self.system.driver.stops = {"scan8300:1200"}
        self.drive("low", "start8300")
        run_ = self.drive("low", "scan8300:1200")["runs"][-1]
        self.assertEqual((run_["result"], run_["after"]), ("stopped", "away"))
        self.assertIn("switch the scanner off", run_["next"])   # nothing brings its carriage home

    def test_what_is_said_after_a_command_that_did_not_go_through(self):
        run = self.begin_with(0x1825)
        self.drive("low", "start8200")
        self.system.driver.stops = {"scan8200:1200"}
        self.assertIn("Go on with Bring the carriage home in the step \"Bring the carriage home\"", self.drive("low", "scan8200:1200")["runs"][-1]["next"])
        self.assertEqual(run.snapshot()["due"]["home"], "")   # its own state was not read yet
        self.drive("home", "stage")
        self.assertEqual(run.snapshot()["due"]["home"], "home8200")
        self.assertEqual(self.drive("home", "home8200")["stage"]["stage"], "ready")
        self.assertNotIn("next", run.data["results"]["home"]["runs"][-1])
        self.assertIn("Wait ten seconds", drive.next_step(("home8200",), "moving"))
        self.assertEqual(drive.due(("home8200",), [], "moving"), "")
        # what the driver refused where the scanner stands is not asked for again; a load nobody pushed the holder in for is
        self.assertIn("Bring the holder out", drive.way_on({"command": "scan:1200", "result": "refused"}, ("scan:1200", "quit"), "loaded"))
        self.assertIn("Take the holder in", drive.way_on({"command": "load", "result": "refused"}, ("start", "load", "quit"), "started"))
        said = drive.way_on({"command": "scan:7200", "result": "ended", "no_room": True}, ("start", "load", "scan:7200", "quit"), "scan stopped")
        self.assertTrue(said.startswith("Free some space"))
        self.assertIn("Go on with Bring the holder out", said)

    def test_the_step_for_a_holder_that_stays_inside_is_always_there(self):
        run = self.begin_with(0x1436)
        for chosen in (None, ["six"]):
            if chosen is None:
                run.data["chosen"] = None
            else:
                run.choose_checks(chosen, "")
            ids = [s.id for s in run.steps()]
            self.assertIn("stuck", ids)
            self.assertLess(len(ids), len(plan.trials(run.model())))
            self.assertIn((run.step("stuck").title, "out"), run._ways_out(run.step("six")))

    def test_room_is_asked_for_a_scan_and_never_for_the_way_out(self):
        run = self.begin_with(0x1436)
        for command in ("start", "load"):
            self.drive("ultra", command)
        with mock.patch("tools.tester.run.shutil.disk_usage", return_value=mock.Mock(free=3 * 10**9)):
            with self.assertRaises(Problem) as e:
                run.drive("ultra", "scan:7200")
            self.assertIn("Scan at 7200 dpi needs 5.6 GB of free disk space, and 3.0 GB are free. Nothing was sent", str(e.exception))
        with mock.patch("tools.tester.run.shutil.disk_usage", return_value=mock.Mock(free=0)):
            self.assertEqual(self.drive("ultra", "quit")["stage"]["stage"], "warm, holder")
        for name, command in drive.COMMANDS.items():   # every scan has its room, nothing else has
            self.assertEqual(command.room > 0, name.startswith(("scan", "again", "infrared", "strip")), name)

    def test_a_full_disk_is_named_as_one(self):
        run = self.begin_with(0x1436)
        for command in ("start", "load"):
            self.drive("low", command)
        self.system.driver.fails = {"scan:1200": OSError(28, "No space left on device")}
        run.drive("low", "scan:1200")
        self.wait(run)
        self.assertIn("The disk of this computer is full", run.error)
        self.assertIn("Free some space on the disk first", run.error)
        self.assertNotIn("does not know", run.error)

    def test_the_page_has_what_it_draws(self):
        run = self.begin_with(0x1436)
        page = (ROOT / "tools/tester/static/tester.js").read_text(encoding="utf-8")
        snapshot = run.snapshot()
        for key in ("due", "asks", "scans", "stoppable", "command_names", "stages"):
            self.assertIn(key, snapshot)
            self.assertIn(f"state.{key}", page)
        self.assertEqual(set(snapshot["due"]), {s.id for s in run.steps() if s.kind == "drive"})
        for stage in {at for places in drive.starts().values() for at in places}:
            self.assertIn(stage, snapshot["stages"])


class TestOnOurOwnDrivers(TesterCase):
    """drive.Real over the made-up scanners of the drivers' own tests: what the tester sends, and what it does not."""

    def setUp(self):
        try:   # the tester for Windows is built and tested without pyusb and numpy
            import numpy as np

            from tests.models import test_driver135i, test_driver8200i, test_of8300i
        except ImportError as e:
            self.skipTest(f"no {e.name}")
        super().setUp()

        class Unit(test_driver135i.Unit):
            """The made-up 135i, at 1200 dpi too: a third of the pixels, and the status of a whole scan of the vendor's on its way home."""

            def narrow(self):
                return self.regs[0x2C] << 8 | self.regs[0x2D] == 400

            def bulk_in(self, length, timeout_ms=None):
                every = 3 if self.narrow() else 1
                return np.frombuffer(super().bulk_in(length * every, timeout_ms), "<u2").reshape(-1, 3)[::every].tobytes()

            def status(self):
                return super().status() | (0x20 if self.returning and not self.cut and self.narrow() else 0)

            @property
            def sent(self):
                return self.written

        self.Unit, self.Hand, self.Hand8300i = Unit, test_driver8200i.FakeScanner, test_of8300i.Fake8300i
        for windows in (test_driver8200i.d.WINDOWS, test_of8300i.OF.windows):
            short = mock.patch.dict(windows, {dpi: w._replace(lines=48) for dpi, w in windows.items()})
            short.start()
            self.addCleanup(short.stop)
        low = mock.patch.object(drive, "_low", lambda folder: False)
        low.start()
        self.addCleanup(low.stop)

    def real(self, io):
        """The tester's driver on `io`; the person pushes the holder in when asked to."""
        real = drive.Real(io.sleep, io.clock)
        real._open = lambda: io

        def hand(io):
            if real.asks:
                if io.holder:
                    io.take()
                io.push()
        io.hand = hand
        return real

    def at(self, stage):
        """(a made-up 135i that reads as `stage`, the tester's driver on it)."""
        io = self.Unit(-3090 if stage == "cold, holder" else None)
        real, folder = self.real(io), self.home / f"at-{time.time_ns()}"
        for command in {"started": ("start",), "loaded": ("start", "load"), "after scan": ("start", "load", "scan:1200"),
                        "ejected": ("start", "load", "scan:1200", "eject")}.get(stage, ()):
            self.assertEqual(real.run(command, folder / command)["result"], "done")
        self.assertEqual(real.look()["stage"], stage)
        return io, real

    def by_hand(self, command):
        """The same for a by-hand scanner, at a stage the command starts from."""
        kind = self.Hand if "8200" in command else self.Hand8300i
        io = kind(started=drive.COMMANDS[command].scan is not None or command == "restart8200")
        real = self.real(io)
        if command == "home8200":
            io = kind(started=True)
            io.sensor, real = 0.5, self.real(io)
            self.assertEqual(real.run("scan8200:halt", self.home / "halt")["after"], "away")
        return io, real

    def test_every_command_opens_what_the_driver_says_it_needs(self):
        from optiscan.plustek.model135i import of135i
        for name, c in drive.COMMANDS.items():
            opened = drive.opens(name).split(",")
            self.assertTrue(set(opened) <= set(models.STEPS), name)
            self.assertEqual({models.step_model(step) for step in opened}, {"8200i" if "8200" in name else "8300i" if "8300" in name else "135i"})
            if not drive.by_hand(name):
                self.assertEqual(set(opened), {*of135i.steps_needed(c.step, c.at or None, c.dpi), *c.more}, name)
            self.assertEqual({"again", "reload", "ultra"} & set(opened), {"again:1200": {"again"}, "again:preview": {"again"}, "reload": {"reload"}, "scan:7200": {"ultra"}}.get(name, set()))

    @locked
    def test_a_command_whose_step_is_not_opened_sends_nothing(self):
        stands = {}
        for name, c in drive.COMMANDS.items():
            if drive.by_hand(name):
                io, real = self.by_hand(name)
            else:
                stage = c.at or {"start": "cold", "load": "started", "out": "cold, holder", "eject": "loaded", "quit": "loaded"}.get(c.step, "loaded")
                io, real = stands[stage] = stands.get(stage) or self.at(stage)
            for step in drive.opens(name).split(","):
                with self.subTest(name, without=step):
                    others = ",".join(s for s in models.STEPS if s != step)
                    before = len(io.sent)
                    with mock.patch.object(drive, "opens", lambda command: others):
                        r = real.run(name, self.home / f"{name}-{step}".replace(":", "-"))
                    self.assertEqual((r["result"], len(io.sent)), ("refused", before), r["text"])
                    if name != "again:preview" or step != "again":   # the editor's driver says it in the words of its page
                        self.assertIn(f"`{step}` has not run", r["text"])
        self.assertNotIn(models.TRIAL_VARIABLE, os.environ)

    def test_a_command_of_another_model_or_another_place_sends_nothing(self):
        cold = self.at("cold")
        for name in drive.COMMANDS:
            if drive.by_hand(name):
                self.assertIn("not for an OpticFilm 135i", cold[1].run(name, self.home / "x")["text"])
        for io, theirs in ((self.Hand(started=True), "8200"), (self.Hand8300i(started=True), "8300")):
            for name in drive.COMMANDS:
                if theirs not in name:
                    self.assertIn("not for an", self.real(io).run(name, self.home / "x")["text"])
            self.assertEqual(io.sent, [])
        io, real = self.at("loaded")
        before = len(io.sent)
        for name in ("again:1200", "again:preview", "reload"):   # the driver would go on from here, as another trial
            r = real.run(name, self.home / "y")
            self.assertEqual((r["result"], len(io.sent)), ("refused", before))
            self.assertIn("reads as \"loaded\"; this starts from", r["text"])
        io = self.Hand(started=True)
        self.assertIn("this starts from away or moving", self.real(io).run("home8200", self.home / "z")["text"])
        self.assertEqual(io.sent, [])
        plain = self.Unit()
        plain.model = models.OF135    # which is not asked for a permission by the driver
        self.assertEqual(self.real(plain).run("start", self.home / "o")["result"], "refused")
        self.assertEqual(plain.sent, [])

    def through(self, product, step, io, real):
        """The step from its first button to its last, on the tester's page. Returns its runs."""
        self.system = Pretend(product, seconds=0)
        self.run_ = Run(self.system, self.home / step, self.home, off_seconds=0, driver=real)
        self.run_.choose_scanner(product)
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        every(self.run_)
        command, pressed = "stage", []
        while command and len(pressed) < 12:
            self.run_.drive(step, command)
            self.wait(self.run_, 60)
            self.assertEqual(self.run_.error, "")
            result = self.run_.data["results"][step]
            if result["status"] == "check":
                break
            command = self.run_.snapshot()["due"][step]
            pressed.append(command)
        self.assertEqual([(r["command"], r["result"]) for r in result["runs"]], [(c, "done") for c in pressed])
        self.assertEqual(result["status"], "check")
        return result["runs"]

    def test_the_new_trials_of_a_135i(self):
        for step, holder in (("twice", None), ("stopagain", None), ("next", None), ("previews", None), ("slotted", -3090)):
            with self.subTest(step):
                io = self.Unit(holder)
                runs = self.through(0x1436, step, io, self.real(io))
                self.assertEqual(tuple(r["command"] for r in runs), next(s.commands for s in plan.trials(plan.model(0x1436)) if s.id == step))
                self.assertEqual((io.step, io.where()), (None, -3090))   # the gate is closed, the holder is at the slot
        self.assertNotIn(models.TRIAL_VARIABLE, os.environ)

    def test_the_state_of_an_8300i_is_shown_with_what_it_answers(self):
        for answers in (True, False):
            io = self.Hand8300i(answers=answers)
            seen = self.real(io).look()
            self.assertEqual((seen["stage"], seen["registers"]["product"], "index18" in seen["registers"], io.sent), ("not started", "181f", answers, []))

    def test_a_holder_deep_inside_comes_out(self):
        io, real = self.at("loaded")
        io.switched()
        real = self.real(io)
        self.assertEqual(real.look()["stage"], "cold, holder")
        for n in range(10):
            if io.where() <= -3090:
                break
            self.assertEqual(real.run("out", self.home / f"out{n}")["result"], "done")
        self.assertEqual(io.where(), -3090)

    def test_the_new_trials_of_an_8200i_and_an_8300i(self):
        for product, kind, steps in ((0x1825, self.Hand, ("restart", "middle", "longer", "home", "infraredlow")),
                                     (0x181F, self.Hand8300i, ("begin", "low", "cancel", "longer", "infraredlow", "plain"))):
            for step in steps:
                with self.subTest(product=hex(product), step=step):
                    io = kind()
                    io.sensor = 0.5 if step == "home" else io.sensor   # the one step of the dark lines leaves it, as on both owners' scanners
                    runs = self.through(product, step, io, self.real(io))
                    self.assertEqual(tuple(r["command"] for r in runs), next(s.commands for s in plan.trials(plan.model(product)) if s.id == step))
                    self.assertEqual((runs[-1]["after"], io.step), ("ready", None))
                    if step == "home":
                        self.assertEqual([r["after"] for r in runs], ["ready", "away", "ready", "ready"])
                        self.assertEqual(runs[1]["text"], drive.HALTED)

    def test_the_tester_sends_what_the_application_sends(self):
        from optiscan.plustek import driver
        from optiscan.plustek.chip import moves
        from optiscan.plustek.model8200i import editor8200i
        mine, real = self.at("loaded")
        for command in ("strip:preview", "eject", "reload", "again:preview"):
            if command == "again:preview":
                self.assertEqual(real.run("strip:preview", self.home / "second")["result"], "done")
            self.assertEqual(real.run(command, self.home / command.replace(":", "-"))["result"], "done")
        with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: "start,load,preview,frames,eject,quit,again,reload"}), \
                moves.chosen(fine=False):   # as app/scanning/scanner.py does around every job
            io = self.Unit()
            app = driver.Driver(open_io=lambda: io, app_running=lambda: False, sleep=io.sleep, clock=io.clock)
            app.connect()
            app.log_dir = self.home / "app"
            app.start()
            io.hand = lambda io: io.push() if not io.holder else None
            app.load(5)

            def preview(name):
                app.strip_preview(self.home / name)
                app.strip_home()
            preview("a")
            app.eject()
            asked = []
            app._report = lambda e: asked.append(e) if e.get("event") == "waiting" else None
            io.hand = lambda io: (io.take(), io.push()) if asked else None
            app.load(5, after_eject=True)
            preview("b")
            preview("c")
        self.assertEqual(mine.written, io.written)

        for name, options in (("scan8200:1200", {}), ("scan8200:1800", {}), ("scan8200:exposure2", {"exposure": 2}), ("scan8200:infrared1200", {"infrared": True}),
                              ("scan8300:1200", {}), ("scan8300:exposure2", {"exposure": 2}), ("scan8300:infrared1200", {"infrared": True}), ("scan8300:3600", {})):
            with self.subTest(name):
                kind, key = (self.Hand, "8200i") if "8200" in name else (self.Hand8300i, "8300i")
                mine, io = kind(), kind()
                real = self.real(mine)
                self.assertEqual([real.run(c, self.home / f"mine-{c}-{name}".replace(":", "-"))["result"] for c in (f"start{name[4:8]}", name)], ["done"] * 2)
                with mock.patch.dict(os.environ, {models.TRIAL_VARIABLE: f"{key}-start,{key}-scan,{key}-infrared"}):
                    app = editor8200i.Driver8200i(open_io=lambda: io, app_running=lambda: False, sleep=io.sleep, clock=io.clock)
                    app.connect()
                    app.log_dir = self.home / f"app-{name}".replace(":", "-")
                    app.start()
                    app.frame(drive.COMMANDS[name].scan["dpi"], **options)
                self.assertEqual(mine.sent, io.sent)

    def test_what_a_command_asks_the_driver_for(self):
        """The scans too large to be made here."""
        asked = []

        class Asked:
            start = eject = quit = out_ = None

            def __init__(self, io, out, sleep, clock, say):
                pass

            def scan(self, dpi, on_data, infrared=False, cancelled=None, stop_at=None):
                asked.append((dpi, infrared, stop_at, os.environ[models.TRIAL_VARIABLE], cancelled()))
                return {"cancelled": "ended at the person's wish" if cancelled() else "", "stage_after": "scan stopped"}
        real = self.real(self.Unit())
        with mock.patch("optiscan.plustek.model135i.of135i.Run", Asked):
            for name in ("scan:3600", "scan:cancel", "infrared"):
                self.assertEqual(real.run(name, self.home)["result"], "done")
            with mock.patch.object(drive, "_low", lambda folder: True):   # the disk fills while the scan comes in
                r = real.run("scan:7200", self.home)
        self.assertEqual(asked, [(3600, False, None, "scan", False), (3600, False, drive.STOP_AT, "scan", False), (3600, True, None, "infrared", False),
                                 (7200, False, None, "scan,ultra", True)])
        self.assertEqual((r["result"], r["text"], r["no_room"]), ("ended", drive.FULL, True))
        with mock.patch("optiscan.plustek.model135i.strip135i.run", return_value={"cancelled": "ended on purpose", "stage_after": "scan stopped"}):
            self.assertEqual([real.run(c, self.home).get("no_room", False) for c in ("strip:cancel", "strip:six")], [False, True])

    def test_a_disk_that_fills_and_a_cable_that_is_pulled(self):
        io = self.Hand(started=True)
        written = mock.patch("optiscan.plustek.model8200i.driver8200i.written", side_effect=driver_full())
        with written:
            r = self.real(io).run("scan8200:1200", self.home / "full")
        self.assertEqual((r["result"], r["text"], r["no_room"], r["after"]), ("ended", drive.FULL, True, "ready"))
        with mock.patch("optiscan.plustek.model8200i.driver8200i.room_problem", return_value="not enough room on the disk for this scan"):
            self.assertTrue(self.real(io).run("scan8200:1200", self.home / "none")["no_room"])
        io.gone_after = 0
        self.system = Pretend(0x1825, seconds=0)
        self.run_ = Run(self.system, self.home / "gone", self.home, off_seconds=0, driver=self.real(io))
        self.run_.choose_scanner(0x1825)
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        every(self.run_)
        self.run_.drive("low", "scan8200:1200")
        self.wait(self.run_)
        run = self.run_.data["results"]["low"]["runs"][-1]
        self.assertEqual(run["result"], "stopped")
        self.assertIn("The scanner does not answer now. Check its cable.", run["next"])

    def test_a_stop_while_the_holder_is_waited_for(self):
        io, real = self.at("started")
        io.hand, before = None, len(io.sent)
        r = real.run("load", self.home / "wait", cancelled=lambda: True)
        self.assertEqual((r["result"], len(io.sent)), ("refused", before))
        self.assertIn("cancelled", r["text"])
        self.assertIn("Go on with Take the holder in", drive.way_on({"command": "load", **r}, ("start", "load", "quit"), "started"))
        real = self.real(io)
        push, pressed = io.hand, []

        def hand(io):   # a button of the scanner pressed meanwhile: let pass, as the application does
            if real.asks and not pressed:
                pressed.append(io.bytes.append(0x48))
            else:
                push(io)
        io.hand = hand
        self.assertEqual(real.run("load", self.home / "button")["result"], "done")


def driver_full():
    from optiscan.plustek.driver import DiskFull
    return DiskFull("cancelled; the disk is full (No space left on device)")


class TestThe8200i(TesterCase):
    """The trials on a made-up 8200i, and the recordings still wanted of one."""

    def setUp(self):
        super().setUp()
        self.system = Pretend(0x1825, seconds=0.05)
        self.run_ = self.fresh()
        self.run_.choose_scanner(0x1825)

    def drive(self, step, command):
        self.run_.drive(step, command)
        self.wait(self.run_)
        self.assertEqual(self.run_.error, "")
        return self.run_.data["results"][step]

    def test_the_trials(self):
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        every(self.run_)
        steps = [s for s in self.run_.steps() if s.kind == "drive"]
        self.assertEqual([s.id for s in steps], ["state", "preview", "low", "cancel", "plain", "infrared", "restart", "middle", "longer", "home", "infraredlow", "quiet", "top"])
        self.assertEqual([s.id for s in steps if s.usual], ["state", "quiet", "top"])
        for s in steps:
            for c in s.commands:
                self.assertTrue(c == "stage" or ("8200" in c and c in drive.NAMES and drive.GATE[c] in models.STEPS), c)
        self.assertEqual(self.drive("state", "stage")["stage"]["stage"], "not started")
        self.assertEqual(self.drive("preview", "scan8200:600")["runs"][-1]["result"], "refused")   # not started yet
        self.drive("preview", "start8200")
        result = self.drive("preview", "scan8200:600")
        self.assertEqual((result["status"], result["stage"]["stage"]), ("check", "ready"))
        self.assertEqual(result["runs"][-1]["small"][0]["lines"], 24)   # whole
        self.assertEqual(self.drive("low", "scan8200:1200")["status"], "check")   # no second start
        self.system.driver.stops = {"scan8200:3600"}
        result = self.drive("plain", "scan8200:3600")
        self.assertEqual((result["status"], result["stage"]["stage"]), ("check", "away"))
        self.assertIn("Scan at 3600 dpi, scan8200:3600: stopped", self.run_.report())

    def test_only_what_is_needed_is_shown_until_more_is_ticked(self):
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        self.assertEqual([s.id for s in self.run_.steps()], ["scanner", "program", "checks", "cycle", "state", "quiet", "top", "pack"])
        self.assertEqual({c["id"] for c in self.run_.snapshot()["checks"] if c["on"]}, {"state", "quiet", "top"})
        self.run_.choose_checks(["state", "low"], "")
        self.assertEqual([s.id for s in self.run_.steps()][4:-1], ["state", "low"])

    def test_a_carriage_that_came_home_by_itself_is_sent_out_again(self):
        self.run_.choose_program(plan.OWN_PROGRAM["path"])
        every(self.run_)
        commands = self.run_.step("home").commands
        done = ["start8200", "scan8200:halt"]
        self.assertEqual(drive.due(commands, done, "ready"), "scan8200:halt")
        self.assertEqual(drive.due(commands, done, "away"), "home8200")
        self.assertEqual(drive.due(commands, [*done, "home8200"], "ready"), "scan8200:1200")

    def test_the_recordings_still_wanted(self):
        self.run_.choose_program("/Pretend/VueScan.app")
        self.assertEqual([s.id for s in self.run_.steps()][4:-1], ["state", "noholder", "killed", "killedstate", "recover"])
        self.assertEqual(self.drive("state", "stage")["status"], "done")
        by_hand = [s.id for s in plan.checks(plan.model(0x1825), "VueScan", True) if s.usual]
        self.assertEqual(by_hand, ["noholder", "killed", "recover"])
        self.assertNotIn("noholder", [s.id for s in plan.checks(plan.model(0x181F), "VueScan")])


class TestThe135i(TesterCase):
    def setUp(self):
        super().setUp()
        self.system = Pretend(0x1436, seconds=0.1)
        self.run_ = self.fresh()
        self.run_.choose_scanner(0x1436)
        self.run_.choose_program("/Pretend/QuickScan Plus.app")
        self.run_.choose_checks(["open", "plain", "infrared", "irpreview", "low", "buttons"], "")   # infrared is on record and no longer ticked by itself

    def record(self, step, *lines):
        self.system.lines = lines
        self.run_.record(step)
        self.wait(self.run_)
        self.assertEqual(self.run_.error, "")
        return self.run_.data["results"][step]

    def test_the_steps(self):
        def ids(program, usual=None):
            return [s.id for s in plan.checks(plan.model(0x1436), program) if usual is None or s.usual == usual]
        # ticked: what no owner has sent yet with that program; what is on record is offered unticked
        self.assertEqual(ids("VueScan", True), ["open", "plain", "irpreview", "lock"])
        self.assertEqual(ids("QuickScan Plus", True), ["open", "plain", "irpreview", "top", "panorama", "ladder", "empty", "cancel"])
        self.assertIn("infrared", ids("QuickScan Plus", False))
        self.assertNotIn("lock", ids("QuickScan Plus"))
        self.assertIn("bw", ids("QuickScan Plus", False))
        told = {s.id: s.infrared for s in plan.checks(plan.model(0x1436), "VueScan")}
        self.assertEqual((told["plain"], told["infrared"], told["bw"], told["open"]), (False, True, True, None))
        self.assertIn("Filter tab", " ".join(plan.checks(plan.model(0x1436), "VueScan")[2].todo))
        self.assertTrue(all(s.infrared is None for s in plan.checks(plan.model(0x181F), "VueScan")))   # only the 135i is read
        self.assertNotIn("SilverFast", str(plan.checks(plan.model(0x1436), "VueScan")))

    def test_a_scan_with_infrared_that_has_none_is_told(self):
        result = self.record("infrared")
        self.assertEqual((result["status"], result["infrared"]), ("check", {"toggle": 0, "separate": 0}))
        self.assertIn("Infrared did not switch on", result["warnings"][0])
        self.assertIn("Preference", result["warnings"][0])
        self.assertIn("Infrared did not switch on", self.run_.report())
        self.assertIn("| no |", self.run_.report())
        result = self.record("infrared", *TOGGLE)
        self.assertEqual(result["infrared"]["toggle"], 1)
        self.assertNotIn("warnings", result)
        self.assertIn("toggle 1", self.run_.report())

    def test_infrared_left_on_is_told(self):
        self.assertIn("Infrared was on", self.record("plain", *TOGGLE)["warnings"][0])
        self.assertNotIn("warnings", self.record("plain"))
        self.assertNotIn("infrared", self.record("buttons", *TOGGLE))


def usb(irp, device, endpoint, transfer, data=b"", back=0, stage=None, status=0):
    """A USBPcap packet in its pcap record."""
    length = 27 + (stage is not None)
    packet = pcap.HEADER.pack(length, irp, status, 0, back, 1, device, endpoint, transfer, len(data))
    packet += (bytes([stage]) if stage is not None else b"") + data
    return struct.pack("<IIII", 100, irp, len(packet), len(packet)) + packet


def descriptor(irp, device, vendor, product):
    body = bytes([18, 1]) + bytes(6) + struct.pack("<HH", vendor, product) + bytes(6)
    return usb(irp, device, 0x80, 2, b"\x80\x06\x00\x01\x00\x00\x12\x00", stage=0) + usb(irp, device, 0x80, 2, body, back=1, stage=3)


class TestMac(unittest.TestCase):
    def test_silverfast_is_neither_offered_nor_copied(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("SilverFast 9", "VueScan"):
                Path(d, "Applications", f"{name}.app").mkdir(parents=True)
            mac = Mac(Path(d, "recorder"))
            with mock.patch("tools.tester.mac.Path.home", return_value=Path(d)):
                kinds = {p["kind"] for p in mac.programs()}
            self.assertIn("VueScan", kinds)
            self.assertNotIn("SilverFast", kinds)
            with self.assertRaisesRegex(Problem, "cannot be used for the test"):   # a test begun with an older tester
                mac.prepare({"path": f"{d}/Applications/SilverFast 9.app", "kind": "SilverFast", "version": "9"}, Path(d, "copies"))
            self.assertFalse(Path(d, "copies").exists())
            with self.assertRaisesRegex(Problem, "cannot be used for the test"):
                windows.Windows().prepare({"path": "SilverFast", "kind": "SilverFast", "version": "9"}, Path(d, "copies"))


class TestCopies(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.home = Path(self.tmp.name)
        self.copies = self.home / "OptiScan Scanner Tester" / "programs"
        for key, name in (("aaa", "SilverFast 9"), ("bbb", "VueScan")):
            (self.copies / key / f"{name}.app" / "Contents").mkdir(parents=True)
            (self.copies / key / f"{name}.app" / "Contents" / "Info.plist").write_bytes(b"x" * 100)
        # what belongs to the installed programs and must never be touched
        self.theirs = [self.home / "Library/Preferences/LaserSoft Imaging/licence", self.home / "Library/Application Support/LaserSoft Imaging/x"]
        for path in self.theirs:
            path.parent.mkdir(parents=True)
            path.write_text("theirs")

    def test_leftovers_are_found_and_only_they_are_removed(self):
        mac = Mac(self.home / "recorder")
        self.assertEqual([(c["name"], c["kind"], c["bytes"]) for c in mac.leftovers(self.copies)], [("SilverFast 9", "SilverFast", 100), ("VueScan", "VueScan", 100)])
        self.assertEqual(mac.leftovers(self.home / "nothing"), [])
        outside = self.home / "outside"
        outside.mkdir()
        (outside / "kept.txt").write_text("x")
        try:
            (self.copies / "link").symlink_to(outside)
        except OSError:   # Windows without the right to make links
            pass
        with mock.patch("tools.tester.mac._run") as ran:
            mac.remove_copies(self.copies)
        self.assertEqual(list(self.copies.iterdir()), [])
        self.assertTrue((outside / "kept.txt").exists())
        self.assertTrue(all(p.read_text() == "theirs" for p in self.theirs))
        for call in ran.call_args_list:   # nothing but taking the copies off the list of applications
            self.assertEqual(call.args[1], "-u")
            self.assertTrue(str(call.args[2]).startswith(str(self.copies)))

    def test_the_page_removes_them_only_when_asked(self):
        run = Run(Mac(self.home / "recorder"), self.copies.parent, self.home)
        run.start()
        self.assertEqual(len(run.snapshot()["leftovers"]), 2)
        self.assertEqual(len(list(self.copies.iterdir())), 2)   # looking deletes nothing
        with mock.patch("tools.tester.mac._run"):
            run.remove_leftovers()
        self.assertEqual((run.snapshot()["leftovers"], list(self.copies.iterdir())), ([], []))

    def test_a_copy_lives_for_one_recording(self):
        app = self.home / "Applications" / "VueScan.app"
        (app / "Contents/MacOS").mkdir(parents=True)
        recorder = self.home / "libusbtrace-universal.dylib"
        recorder.write_bytes(b"recorder")

        def ran(*command):
            if command[0].endswith("ditto"):
                (Path(command[2]) / "Contents/MacOS").mkdir(parents=True)
                (Path(command[2]) / "Contents/MacOS/VueScan").write_text("program")
            return mock.Mock(returncode=0, stderr=b"")
        mac = Mac(recorder)
        old = self.copies.parent / "recorder" / recorder.name   # an older tester's, perhaps still in use
        old.parent.mkdir(parents=True, exist_ok=True)
        old.write_bytes(b"an older recorder")
        in_use = self.home / "in use"   # a second name of the same file: Windows deletes no file that is open
        os.link(old, in_use)
        with mock.patch("tools.tester.mac._run", side_effect=ran):
            binary = mac.prepare({"path": str(app), "kind": "VueScan", "version": "9"}, self.copies)
            self.assertTrue(binary.is_file() and self.copies in binary.parents)
            self.assertEqual(mac.injected, self.copies.parent / "recorder" / recorder.name)   # outside the downloaded application
            self.assertEqual((old.read_bytes(), in_use.read_bytes()), (b"recorder", b"an older recorder"))   # a new file, not written over
            self.assertEqual(len(list(self.copies.iterdir())), 3)   # the leftovers wait for the person's word
            mac.discard(self.copies)
        self.assertEqual(sorted(p.name for p in self.copies.iterdir()), ["aaa", "bbb"])
        self.assertFalse(binary.exists())


class TestPcap(unittest.TestCase):
    def convert(self, *records):
        with tempfile.TemporaryDirectory() as tmp:
            source, log = Path(tmp, "x.pcap"), Path(tmp, "x.log")
            source.write_bytes(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1 << 24, 249) + b"".join(records))
            count = pcap.convert([source], log, 0x07B3, 0x1B00)
            return count, log.read_text(), Path(f"{log}.bulk").read_bytes(), measure(log)

    WRITE = b"\x40\x04\x83\x00\x00\x00\x02\x00"

    def test_only_the_scanner_is_kept(self):
        count, log, bulk, m = self.convert(
            descriptor(1, 5, 0x07B3, 0x1B00), descriptor(2, 6, 0x046D, 0xC31C),
            usb(3, 6, 0x81, 1, back=0), usb(3, 6, 0x81, 1, b"KEYSTROK", back=1),
            usb(4, 5, 0x00, 2, self.WRITE + b"\x01\x30", stage=0), usb(4, 5, 0x00, 2, back=1, stage=3),
            usb(5, 5, 0x81, 3), usb(5, 5, 0x81, 3, b"IMAGE", back=1),
            usb(6, 5, 0x02, 3, b"TABLE"), usb(6, 5, 0x02, 3, back=1),
            usb(7, 5, 0x83, 1), usb(7, 5, 0x83, 1, b"\x04", back=1),
            usb(8, 5, 0x83, 1), usb(8, 5, 0x83, 1, back=1, status=0xC0010000))
        self.assertIn("CTL OUT rt=40 rq=04 val=0083 idx=0000 len=2 ret=0 data=0130", log)
        self.assertEqual(bulk, b"IMAGETABLE\x04")
        self.assertNotIn(b"KEYSTROK".hex(), log)
        self.assertEqual((m["commands"], m["signals"], m["image_bytes"], m["errors"]), (2, 1, 5, 0))

    def test_an_address_taken_over_by_a_keyboard_is_dropped(self):
        _, log, bulk, _ = self.convert(descriptor(1, 5, 0x07B3, 0x1B00), descriptor(2, 5, 0x046D, 0xC31C),
                                       usb(3, 5, 0x81, 1), usb(3, 5, 0x81, 1, b"K", back=1))
        self.assertEqual((log.count("\n"), bulk), (2, b""))

    def test_without_a_descriptor_nothing_but_a_scanner_command_opens_an_address(self):
        _, log, bulk, _ = self.convert(
            usb(1, 5, 0x81, 3), usb(1, 5, 0x81, 3, b"BEFORE", back=1),
            usb(2, 5, 0x00, 2, self.WRITE + b"\x01\x30", stage=0), usb(2, 5, 0x00, 2, back=1, stage=3),
            usb(3, 5, 0x81, 3), usb(3, 5, 0x81, 3, b"AFTER", back=1))
        self.assertEqual(bulk, b"AFTER")

    def test_the_serial_number_is_left_out_and_a_cut_end_is_no_error(self):
        text = b"\x80\x06\x03\x03\x09\x04\xff\x00"
        _, log, _, _ = self.convert(descriptor(1, 5, 0x07B3, 0x1B00), usb(2, 5, 0x80, 2, text, stage=0),
                                    usb(2, 5, 0x80, 2, b"S3CRET", back=1, stage=3), b"\x00" * 9)
        self.assertNotIn(b"S3CRET".hex(), log)

    def test_what_the_recorder_lost_is_counted(self):
        with tempfile.TemporaryDirectory() as tmp:
            source, log, lost = Path(tmp, "x.pcap"), Path(tmp, "x.log"), {}
            read = pcap.HEADER.pack(27, 5, 0, 0, 1, 1, 5, 0x81, 3, 4096) + b"TAIL"   # says 4096 bytes, holds 4
            source.write_bytes(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1 << 24, 249) + descriptor(1, 5, 0x07B3, 0x1B00)
                               + usb(5, 5, 0x81, 3) + struct.pack("<IIII", 100, 5, len(read), len(read)) + read
                               + usb(6, 5, 0x81, 3) + usb(7, 5, 0x00, 2, self.WRITE + b"\x01\x30", stage=0) + b"\x00" * 9)
            pcap.convert([source], log, 0x07B3, 0x1B00, lost=lost)
            self.assertEqual(lost, {"cut": 1, "clipped": 1, "unanswered": 2})

    def test_another_file_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "x.pcap").write_bytes(b"\x0a\x0d\x0d\x0a" + bytes(40))
            with self.assertRaises(pcap.NotARecording):
                pcap.convert([Path(tmp, "x.pcap")], Path(tmp, "x.log"), 1, 2)


class TestWindows(TesterCase):
    def test_devices_and_hub(self):
        ids = ["USB\\VID_07B3&PID_1B00\\5&1", "USB\\VID_046D&PID_C31C\\6&2", "USB\\ROOT_HUB30\\4&1&0&0"]
        self.assertEqual([d["product"] for d in windows.devices_of(ids, lambda i: (0x100, "Film Scanner"))], [0x1B00])
        self.assertTrue(windows.same_hub(r"\??\USB#ROOT_HUB30#4&1&0&0#{f18a0e88}", ids[2]))
        self.assertFalse(windows.same_hub(r"\??\USB#ROOT_HUB30#4&9&0&0#{f18a0e88}", ids[2]))
        self.assertFalse(windows.same_hub("anything", ""))

    def test_the_raw_recording_is_deleted_also_when_it_cannot_be_read(self):
        log = self.home / "usb-x.log"
        for content, message in ((b"\x0a\x0d\x0d\x0a" + bytes(40), "cannot be read"),
                                 (struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1 << 24, 249), "nothing of the scanner")):
            raw = windows.Windows.raw(log)
            raw.mkdir()
            (raw / "USBPcap1.pcap").write_bytes(content)
            with self.assertRaisesRegex(Problem, message):
                windows.Windows().finish(log, 0x1B00)
            self.assertFalse(raw.exists())

    def raw_recording(self, log):
        raw = windows.Windows.raw(log)
        raw.mkdir()
        (raw / "USBPcap1.pcap").write_bytes(struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1 << 24, 249) + descriptor(1, 5, 0x07B3, 0x1B00)
                                            + usb(4, 5, 0x00, 2, TestPcap.WRITE + b"\x01\x30", stage=0) + usb(4, 5, 0x00, 2, back=1, stage=3))
        return raw

    def test_a_full_disk_keeps_the_raw_recording_and_leaves_no_half_log(self):
        log = self.home / "usb-x.log"
        raw = self.raw_recording(log)
        with mock.patch("tools.tester.windows.shutil.disk_usage", return_value=mock.Mock(free=1000)):
            with self.assertRaisesRegex(Unread, "too full"):
                windows.Windows().finish(log, 0x1B00)
        self.assertTrue((raw / "USBPcap1.pcap").exists())
        self.assertFalse(log.exists())

        def fills(sources, log, *args, **more):
            log.write_text("half")
            Path(f"{log}.bulk").write_text("half")
            raise OSError(28, "No space left on device")
        with mock.patch("tools.tester.pcap.convert", side_effect=fills):
            with self.assertRaisesRegex(Unread, "Nothing is lost"):
                windows.Windows().finish(log, 0x1B00)
        self.assertTrue((raw / "USBPcap1.pcap").exists())
        self.assertEqual([p.name for p in self.home.glob("usb-*")], [])
        self.assertEqual(windows.Windows().finish(log, 0x1B00), {})   # with room again
        self.assertFalse(raw.exists())
        self.assertEqual(measure(log)["commands"], 2)

    def test_raw_recordings_of_every_test_are_swept_but_not_one_that_waits(self):
        left, waits = self.home / "test-1b00-1" / "raw-usb-1-plain", self.home / "test-1436-2" / "raw-usb-2-top"
        for folder in (left, waits):
            folder.mkdir(parents=True)
            (folder / "USBPcap1.pcap").write_text("keys of a keyboard")
        (left.parent / "usb-1-open.log").write_text("kept")
        self.assertEqual(windows.Windows().sweep(self.home, {waits}), 1)
        self.assertEqual((left.exists(), waits.exists(), (left.parent / "usb-1-open.log").exists()), (False, True, True))

    def test_why_a_recording_ended(self):
        here = windows.Windows()
        self.assertEqual(here.ended(mock.Mock(poll=lambda: 0)), "")
        self.assertIn("disk was almost full", here.ended(mock.Mock(poll=lambda: windows.DISK_LOW)))
        self.assertIn("USBPcap stopped", here.ended(mock.Mock(poll=lambda: windows.RECORDER_QUIT)))

    def test_by_hand(self):
        self.system = Pretend(0x1B00, seconds=0.2, windows=True)
        run = self.run_ = self.fresh()
        run.choose_scanner(0x1B00)
        run.choose_program("/Pretend/VueScan.app")
        self.assertIn("recorder", [s.id for s in run.steps()])
        run.recorder()   # the first time it opens the page
        self.assertNotIn("recorder", run.data["results"])
        run.recorder()
        self.assertEqual(run.data["results"]["recorder"]["status"], "done")
        self.assertIn("Finish the recording", " ".join(run.step("plain").todo))
        self.assertNotIn("Cmd", str(run.snapshot()["steps"]))
        run.record("plain")
        end = time.time() + 20   # the pretend program writes its 200 commands more slowly on Windows
        while (not run.log or measure(run.log)["commands"] < 200) and time.time() < end:
            time.sleep(0.05)
        time.sleep(0.3)
        self.assertEqual(run.busy, "record")   # it goes on until the person ends it
        run.stop()
        self.wait(run)
        self.assertEqual((run.data["results"]["plain"]["status"], run.data["results"]["plain"]["stopped"]), ("check", False))

    def test_a_primefilm_is_found_by_its_vendor_and_product(self):
        ids = ["USB\\VID_2770&PID_0119\\5&1", "USB\\VID_07B3&PID_0119\\5&2", "USB\\VID_2770&PID_9120\\5&3", "USB\\VID_2770&PID_1B00\\5&4"]
        found = windows.devices_of(ids, lambda i: (0x100, i))
        self.assertEqual([d["usb_name"] for d in found], ids[:1])

    def test_a_primefilm_recording_is_read(self):
        """The transfers of its chip as others have described them: a register written with request 04, one read with 0c."""
        log = self.home / "usb-x.log"
        raw = windows.Windows.raw(log)
        raw.mkdir()
        (raw / "USBPcap1.pcap").write_bytes(
            struct.pack("<IHHiIII", 0xA1B2C3D4, 2, 4, 0, 0, 1 << 24, 249) + descriptor(1, 5, 0x2770, 0x0119) + descriptor(2, 6, 0x07B3, 0x1B00)
            + usb(4, 5, 0x00, 2, bytes.fromhex("4004b00000000200") + b"\x97\x00", stage=0) + usb(4, 5, 0x00, 2, back=1, stage=3)
            + usb(5, 6, 0x00, 2, bytes.fromhex("4004b00000000200") + b"\x11\x22", stage=0) + usb(5, 6, 0x00, 2, back=1, stage=3)
            + usb(6, 5, 0x80, 2, bytes.fromhex("c00c070000000100"), stage=0) + usb(6, 5, 0x80, 2, b"\x6f", back=1, stage=3)
            + usb(7, 5, 0x81, 3) + usb(7, 5, 0x81, 3, bytes(500), back=1))
        self.assertEqual(windows.Windows().finish(log, 0x0119), {})
        text = log.read_text()
        self.assertIn("rq=04 val=00b0 idx=0000 len=2 ret=0 data=9700", text)
        self.assertIn("rq=0c val=0007 idx=0000 len=1 ret=0 data=6f", text)
        self.assertNotIn("1122", text)   # another scanner on the same controller
        self.assertEqual(measure(log)["image_bytes"], 500)

    def test_a_primefilm_from_the_choice_to_the_report(self):
        self.system = Pretend(0x0119, seconds=0.2, windows=True)
        run = self.run_ = self.fresh()
        run.choose_scanner(0x0119)
        self.assertEqual([p["kind"] for p in run.look()["programs"]], ["CyberView X"])
        run.choose_program("/Pretend/CyberView X.app")
        run.choose_checks([c["id"] for c in run.snapshot()["checks"]], "")
        texts = " ".join(" ".join((s.title, s.why, *s.todo)) for s in run.steps())
        for word in ("holder", "Cmd", "infrared", "3600"):
            self.assertNotIn(word, texts)
        self.assertEqual(run.snapshot()["slot"], "Leave the film out.")
        self.assertIn("- USB: 2770:0119", run.report())

    def test_an_rps_10m_on_a_mac_from_the_choice_to_the_report(self):
        self.system = Pretend(0x0144, seconds=0.2)
        run = self.run_ = self.fresh()
        run.choose_scanner(0x0144)
        self.assertEqual([p["kind"] for p in run.look()["programs"]], ["CyberView X"])
        run.choose_program("/Pretend/CyberView X.app")
        shot = run.snapshot()
        self.assertEqual((shot["windowsOnly"], shot["slot"], shot["names"][0]), (False, "Leave the film out.", "Reflecta RPS 10M"))
        self.assertIn("infrared", [c["id"] for c in shot["checks"] if c["usual"]])
        self.assertIn("- USB: 05e3:0144", run.report())

    def test_a_primefilm_has_nothing_to_record_on_a_mac(self):
        self.system = Pretend(0x0119)
        run = self.fresh()
        run.choose_scanner(0x0119)
        self.assertEqual(run.look()["programs"], [])
        self.assertTrue(run.snapshot()["windowsOnly"])
        with self.assertRaisesRegex(Problem, "not there any more"):
            run.choose_program("/Pretend/CyberView X.app")

    def test_programs_are_those_that_drive_the_scanner(self):
        here = windows.Windows()
        every = [{"path": k, "name": k, "kind": k, "version": ""} for k in ("QuickScan Plus", "VueScan", "CyberView X")]
        here.programs = lambda: every
        run = Run(here, self.home, self.home)
        for product, kinds in ((0x0119, {"VueScan", "CyberView X"}), (0x0144, {"VueScan", "CyberView X"}), (0x1825, {"VueScan", "QuickScan Plus"})):
            here.devices = lambda p=product: [{"product": p, "version": 0x100, "usb_name": ""}]
            run.choose_scanner(product)
            self.assertEqual({p["kind"] for p in run.look()["programs"]}, kinds)

    @unittest.skipUnless(sys.platform == "win32", "asks Windows itself")
    def test_on_windows(self):
        here = windows.Windows()
        self.assertEqual(here.devices(), [])
        self.assertEqual({p["kind"] for p in here.programs()}, {"QuickScan Plus", "VueScan", "CyberView X"})
        self.assertEqual(here.running(), [])
        self.assertTrue(windows.desktop().is_dir())
        self.assertTrue(windows._present_ids() is not None and isinstance(windows._hubs(), dict))
        self.assertEqual(windows.record(self.home, 0), windows.NO_RECORDER)


class TestStart(TesterCase):
    def test_the_server_does_not_look_up_the_name_of_the_computer(self):
        with mock.patch("socket.getfqdn", side_effect=AssertionError("a name lookup")):
            server.make(self.fresh()).server_close()


class TestBuilds(unittest.TestCase):
    def test_the_windows_build_runs_for_main_too(self):
        text = (ROOT / ".github/workflows/tester.yml").read_text()
        self.assertIn("branches: [scanner-tester, main]", text)
        self.assertIn("tools/tester/**", text)

    def test_the_version_has_its_entry(self):
        self.assertIn(f"**{run_module.VERSION}**", (ROOT / "tools/tester/README.md").read_text())


class TestWindow(unittest.TestCase):
    def test_takes_the_mark_off_libraries_only(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.dll", "b.txt"):
                Path(d, name).write_text("x")
                Path(d, f"{name}:Zone.Identifier").write_text("mark")
            entry.unblock(Path(d))
            entry.unblock(Path(d))   # nothing marked any more
            self.assertEqual(Path(d, "a.dll").read_text(), "x")
            self.assertFalse(Path(d, "a.dll:Zone.Identifier").exists())
            self.assertTrue(Path(d, "b.txt:Zone.Identifier").exists())

    def test_browser_waits_for_a_recording(self):
        run, box = mock.Mock(busy="record"), mock.Mock()
        def press(*args):
            if box.call_count == 2:
                run.busy = None
        box.side_effect = press
        with mock.patch("ctypes.windll", mock.Mock(user32=mock.Mock(MessageBoxW=box)), create=True):
            entry.in_browser(run, "http://127.0.0.1:1/")
        run.system.browse.assert_called_once_with("http://127.0.0.1:1/")
        self.assertEqual(box.call_count, 2)


class TestServer(TesterCase):
    def setUp(self):
        super().setUp()
        self.httpd = server.make(self.run_)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"

    def ask(self, path, body=None, **headers):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(self.url + path, data=data, headers={"Content-Type": "application/json", **headers})
        try:
            with urllib.request.urlopen(request) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read()

    def test_page_and_choice(self):
        for path in server.FILES:
            self.assertEqual(self.ask(path)[0], 200)
        code, body = self.ask("/api/scanner", {"product": 0x181F})
        self.assertEqual((code, json.loads(body)["scanner"]["name"]), (200, "OpticFilm 8300i"))

    def test_other_sites_are_refused(self):
        self.assertEqual(self.ask("/api/state", Host="evil.example")[0], 403)
        self.assertEqual(self.ask("/api/cycle", {}, Origin="http://evil.example")[0], 403)
        self.assertEqual(self.ask("/api/cycle", {}, **{"Content-Type": "text/plain"})[0], 403)

    def test_bad_requests_are_answered(self):
        self.assertEqual(self.ask("/api/scanner", {})[0], 400)
        self.assertEqual(self.ask("/api/record", {"step": "plain"})[0], 409)


if __name__ == "__main__":
    unittest.main()
