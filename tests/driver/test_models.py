"""Two models: which is found, what may be written to it, and the settings
of a mode as resolved from the vendor's files (skipped where those files are
not at hand; they are not part of the repository)."""

import contextlib
import io
import plistlib
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from optiscan import __main__ as cli
from optiscan.plustek import models
from optiscan.plustek.chip import session, tables, usbio
from tests.helpers.locked import locked

FILES = Path(__file__).resolve().parents[2] / "local/vendor-copy/OpticFilm135i-2.8.8.2"
HAVE_FILES = all((FILES / m.config).exists() for m in models.MODELS.values())


class Dev:
    idVendor, bcdDevice = 0x07B3, 0x0100

    def __init__(self, product):
        self.idProduct, self.sent = product, []

    def ctrl_transfer(self, kind, request, value, index, data, timeout=None):
        self.sent.append((kind, value, index, data))
        if kind == 0xC0:
            home = value & 0x100 and index == 0x0122 and self.idProduct in (0x1825, 0x181F)  # reg 0x101 of one just switched on
            return [0x4C if home else 0x00, 0x55][:data]
        return len(data)

    def write(self, endpoint, data, timeout=None):
        self.sent.append(("bulk", data))
        return len(data)

    def set_configuration(self, n):
        self.sent.append(("configuration", n))


class WhichScanner(unittest.TestCase):
    def test_models(self):
        self.assertEqual(models.by_product(0x1422).name, "OpticFilm 135")
        self.assertTrue(models.OF135.writable)
        self.assertFalse(models.OF135I.writable)
        self.assertEqual(usbio.PRODUCT_ID, 0x1422)

    def test_the_135_is_written_to_as_before(self):
        dev = Dev(0x1422)
        usbio.UsbIo(dev).control_out(0x83, 0, bytes([0x03, 0x20]))
        self.assertEqual(dev.sent, [(0x40, 0x83, 0, bytes([0x03, 0x20]))])

    def test_the_135i_is_read_and_never_written(self):
        dev = Dev(0x1436)
        scanner = usbio.UsbIo(dev)
        self.assertEqual(scanner.model, models.OF135I)
        self.assertEqual(scanner.read_reg(0x101), 0x00)
        for write in (lambda: scanner.control_out(0x83, 0, bytes([0x03, 0x20])),
                      lambda: scanner.bulk_out(b"\x00" * 8),
                      scanner.open_like_vendor):
            with self.assertRaises(usbio.MotionRefused):
                write()
        self.assertEqual([op[0] for op in dev.sent], [0xC0])  # the one read

    def run_cli(self, product, *argv):
        dev = Dev(product)
        saved = cli._vendor_app_running, cli.UsbIo
        scanner = usbio.UsbIo(dev)
        scanner.close = lambda: None
        cli._vendor_app_running = lambda: False
        cli.UsbIo = type("Found", (), {"open": staticmethod(lambda known=None: scanner)})
        out, err = io.StringIO(), io.StringIO()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                code = cli.main(list(argv))
        finally:
            cli._vendor_app_running, cli.UsbIo = saved
        return code, out.getvalue(), err.getvalue(), dev

    @locked
    def test_commands_on_a_135i(self):
        code, out, _, dev = self.run_cli(0x1436, "status")
        self.assertEqual(code, 0)
        self.assertIn("OpticFilm 135i  07b3:1436", out)
        self.assertIn("steps this build may send: none", out)
        self.assertTrue(all(op[0] == 0xC0 for op in dev.sent))
        # its own steps (optiscan/plustek/model135i/of135i.py) only in a build made to try them; the 135's other commands not at all
        for command in (["start"], ["load"], ["init"], ["scan"], ["quit"], ["calibrate"], ["session"],
                        ["sweep"], ["frametest"], ["backtest"], ["prescan"], ["steptest", "half"]):
            code, out, _, dev = self.run_cli(0x1436, *command)
            self.assertEqual((code, dev.sent), (7, []), command)
            self.assertTrue("nothing sent" in out or "is not written for" in out, out)

    def test_what_a_usual_build_sends(self):
        """Without a word of a trial: what has run on an owner's scanner, and nothing else."""
        def may(model):
            return {step for step in models.STEPS if models.step_allowed(model, step, {})}
        self.assertEqual(may(models.OF135I), {"start", "load", "scan", "infrared", "eject", "quit", "out", "preview", "frames", "again", "reload", "ultra"})
        self.assertEqual(may(models.OF8200I), {"8200i-start", "8200i-scan", "8200i-infrared", "8200i-restart", "8200i-home"})
        self.assertEqual(may(models.OF8300I), {"8300i-start", "8300i-scan", "8300i-infrared"})
        for model in (models.OF135I, models.OF8200I, models.OF8300I):
            self.assertFalse(models.step_allowed(model, None, {}))  # the 135's own sequences go to none of them

    @locked
    def test_a_step_belongs_to_one_model(self):
        """A trial build for one model opens nothing on another, whatever it names."""
        self.assertEqual({models.step_model(step) for step in models.STEPS}, {"135i", *models.BY_HAND})
        every = {models.TRIAL_VARIABLE: ",".join(models.STEPS)}
        for model in (models.OF135I, models.OF8200I, models.OF8300I):
            own = [step for step in models.STEPS if models.step_model(step) == model.key]
            self.assertEqual([step for step in models.STEPS if models.step_allowed(model, step, every)], own)
            self.assertTrue(own)
            for step in own:
                self.assertTrue(models.step_allowed(model, step, {models.TRIAL_VARIABLE: step}))
                self.assertFalse(models.step_allowed(model, step, {}))
        self.assertTrue(models.step_allowed(models.OF135, None, {}))
        self.assertFalse(models.step_allowed(models.OF8300I, None, every))
        for product, named in ((0x181F, "8200i-start,start"), (0x1825, "8300i-start,start"), (0x1436, "8200i-start,8300i-start")):
            scanner = usbio.UsbIo(Dev(product))
            with mock.patch.dict("os.environ", {models.TRIAL_VARIABLE: named}):
                for step in named.split(","):
                    scanner.step = step
                    with self.assertRaises(usbio.MotionRefused):
                        scanner.control_out(0x83, 0, bytes([0x03, 0x20]))
            self.assertEqual(scanner.dev.sent, [])

    def test_the_request_of_a_transfer(self):
        dev, asked = Dev(0x1422), []
        dev.ctrl_transfer = lambda kind, request, value, index, data, timeout=None: asked.append(request) or len(data)
        usbio.UsbIo(dev).control_out(0x83, 0, b"\x03\x20")
        usbio.UsbIo(dev).control_out(0x83, 0, b"\x03\x20", brequest=0x04)
        self.assertEqual(asked, [0xA0, 0x04])

    @locked
    def test_commands_on_a_scanner_moved_by_hand(self):
        for product, key in ((0x1825, "8200i"), (0x181F, "8300i")):
            with mock.patch.dict("os.environ", {models.TRIAL_VARIABLE: f"start,scan,{key}-start,8200i-scan"}):
                code, out, _, dev = self.run_cli(product, "status")
            self.assertEqual(code, 0)
            self.assertIn("steps this build may send: " + ("8200i-scan, 8200i-start (" if key == "8200i" else "8300i-start ("), out)
            code, out, _, dev = self.run_cli(product, "stage")
            self.assertEqual(code, 0)
            self.assertIn("stage: not started", out)
            self.assertIn(f"`start` would send {key}-start", out)
            self.assertTrue(all(op[0] == 0xC0 for op in dev.sent))
            with tempfile.TemporaryDirectory() as folder, contextlib.chdir(folder):
                for command in (["start"], ["load"], ["init"], ["scan"], ["scan", "--infrared", "--dpi", "1200"], ["scan", "--plan", "x"], ["quit"], ["eject"],
                                ["calibrate"], ["session"], ["sweep"], ["prescan"], ["steptest", "half"], ["infrared"]):
                    code, out, _, dev = self.run_cli(product, *command)
                    self.assertEqual((code, [op for op in dev.sent if op[0] != 0xC0]), (7, []), command)
                    self.assertRegex(out, "nothing sent|is not written for|not for an")

    def test_status_names_the_135(self):
        code, out, _, _ = self.run_cli(0x1422, "status")
        self.assertEqual(code, 0)
        self.assertIn("OpticFilm 135  07b3:1422", out)
        self.assertNotIn("read only", out)


SYNTHETIC = {"Plustek": {
    "0": bytes([0x01, 0x11, 0x02, 0x22, 0x35, 0xF0]),    # the base table: (register, value) pairs
    "@": bytes([0x02, 0x1C, 0x05, 0x80]),                # the front end
    "7d": bytes([0xA1, 0xA2]),                           # top level: 0x7d and the next one
    "Colour": "Yes",                                      # a named setting, any case
    "Speed1": {"0b": bytes([0x6C]), "Mode": "fast"},     # included by name, as the vendor's files do
    "Negative": {
        "0f": bytes([0x07]),
        "Color": {
            "#INCLUDE": "Settings\\Speed1",
            "3600": {
                "35.80": bytes([0xFF]),                   # only the bit of the mask
                "90": bytes([0x00, 0x2A, 0xF8]),          # three registers from 0x90
                "SHADING": "0,0,10400",
                "Ignored": bytes([1, 2]),                 # not a register: dropped
            },
        },
    },
}}


class FromASyntheticFile(unittest.TestCase):
    """models.load, resolve and _apply on a file built here, so that they are tested where the vendor's files
    (local/vendor-copy) are not at hand."""

    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        path = Path(cls.tmp.name) / "model.plist"
        path.write_bytes(plistlib.dumps(SYNTHETIC))
        cls.config = models.load(path)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_load_gives_the_one_section(self):
        self.assertEqual(self.config, SYNTHETIC["Plustek"])

    def test_start_up_tables_and_the_top_level(self):
        got = models.resolve(self.config)
        self.assertEqual(got.regs, {0x01: 0x11, 0x02: 0x22, 0x35: 0xF0, 0x7D: 0xA1, 0x7E: 0xA2})
        self.assertEqual(got.afe, {0x02: 0x1C, 0x05: 0x80})
        self.assertEqual(got.named, {"COLOUR": "Yes"})

    def test_a_mode_takes_its_include_then_its_own_keys(self):
        got = models.resolve(self.config, "Negative", "Color", "3600")
        self.assertEqual(got.regs[0x0B], 0x6C)                           # from the included section
        self.assertEqual(got.regs[0x0F], 0x07)                           # from Negative
        self.assertEqual({r: got.regs[r] for r in (0x90, 0x91, 0x92)}, {0x90: 0x00, 0x91: 0x2A, 0x92: 0xF8})
        self.assertEqual(got.regs[0x35], 0xF0 & ~0x80 | 0xFF & 0x80)     # 0xF0: the bit 7 was set already
        self.assertEqual(got.named, {"COLOUR": "Yes", "MODE": "fast", "SHADING": "0,0,10400"})
        self.assertNotIn("IGNORED", got.named)

    def test_a_mask_changes_only_its_bits(self):
        config = {"0": bytes([0x35, 0x0F]), "35.80": bytes([0xFF]), "36.0f": bytes([0x05])}
        got = models.resolve(config)
        self.assertEqual(got.regs, {0x35: 0x8F, 0x36: 0x05})   # a mask on a register not set before starts from 0
        self.assertEqual(models.resolve({"0": bytes([0x35, 0xFF]), "35.80": bytes([0x00])}).regs, {0x35: 0x7F})

    def test_names_of_sections_do_not_depend_on_case(self):
        self.assertEqual(models.resolve(self.config, "negative", "COLOR", "3600").regs,
                         models.resolve(self.config, "Negative", "Color", "3600").regs)

    def test_the_path_does_not_change_the_start_up_result(self):
        before = models.resolve(self.config)
        models.resolve(self.config, "Negative")
        self.assertEqual(models.resolve(self.config), before)
        self.assertEqual(self.config, SYNTHETIC["Plustek"])    # the file's dict is not changed

    def test_a_mode_that_is_not_there(self):
        # what the code does: next() on nothing, so StopIteration (not a KeyError or a message)
        with self.assertRaises(StopIteration):
            models.resolve(self.config, "Positive")

    def test_an_odd_table_drops_its_last_byte(self):
        out = models.Settings({}, {}, {})
        models._apply(out, {"0": bytes([1, 2, 3]), "@": bytes([9, 8])})   # an odd table: the last register has no value
        self.assertEqual((out.regs, out.afe), ({1: 2}, {9: 8}))


@unittest.skipUnless(HAVE_FILES, "the vendor's settings files are not at hand")
class FromTheVendorFiles(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.of135 = models.load(FILES / models.OF135.config)
        cls.of135i = models.load(FILES / models.OF135I.config)

    def test_start_up_tables_of_the_135(self):
        got = models.resolve(self.of135)
        self.assertEqual(sorted((r, v) for r, v in got.regs.items() if r < 0x100), sorted(tables.BASE_REGS))
        self.assertEqual(sorted((r, v) for r, v in got.regs.items() if r >= 0x100), sorted(tables.EXT_REGS))
        self.assertEqual(sorted(got.afe.items()), sorted(tables.AFE_REGS))

    def test_scan_mode_of_the_135_is_what_the_recordings_send(self):
        got = models.resolve(self.of135, "Negative", "Color", "3600").regs
        sent = {int(k, 16): int(v, 16) for line in session.SCAN_MODE_TABLE for k, v in (w.split("=") for w in line.split())}
        self.assertEqual(set(got) - set(sent), set())
        differ = {r: (got.get(r), v) for r, v in sent.items() if got.get(r) != v}
        # the driver itself clears the exposure registers and bit 5 of reg 0x0b
        self.assertEqual(differ, {0x0B: (0x6C, 0x4C), **{r: (None, 0) for r in range(0x8A, 0x93)}})

    def test_what_the_135i_has_different(self):
        ours, theirs = models.resolve(self.of135), models.resolve(self.of135i)
        self.assertEqual({r: v for r, v in theirs.regs.items() if ours.regs.get(r) != v}, models.OF135I_START)
        self.assertEqual(set(theirs.regs), set(ours.regs))
        self.assertEqual(ours.afe, theirs.afe)
        mode = "Negative", "Color", "3600"
        ours, theirs = models.resolve(self.of135, *mode), models.resolve(self.of135i, *mode)
        self.assertEqual({r: v for r, v in theirs.regs.items() if ours.regs.get(r) != v}, models.OF135I_SCAN_MODE)
        self.assertEqual({r: v for r, v in theirs.afe.items() if ours.afe.get(r) != v}, models.OF135I_AFE)
        names = set(ours.named) | set(theirs.named)
        self.assertEqual({n: (ours.named.get(n), theirs.named.get(n)) for n in names
                          if ours.named.get(n) != theirs.named.get(n)}, models.OF135I_NAMED)
        self.assertEqual((self.of135["Motor"]["Curve"], self.of135i["Motor"]["Curve"]), models.OF135I_MOTOR_CURVE)

    def test_7200_across_is_a_mode_of_the_135i(self):
        got = models.resolve(self.of135i, "Negative", "Color", "7200")
        self.assertEqual(got.named["SENSORSPEED"], "1")
        speed1 = {int(k, 16): int(v, 16) for swap in session.SPEED1.values() for k, v in (w.split("=") for w in swap.split())}
        speed1[0x32] = 0x1F
        self.assertEqual({r: got.regs[r] for r in speed1}, speed1)


class Infrared(unittest.TestCase):
    def test_only_the_135i_has_infrared(self):
        self.assertFalse(models.OF135.infrared)
        self.assertTrue(models.OF135I.infrared)
        self.assertTrue(models.has_infrared("OpticFilm 135i"))
        self.assertFalse(models.has_infrared("OpticFilm 135"))
        self.assertFalse(models.has_infrared(None))


if __name__ == "__main__":
    unittest.main()
