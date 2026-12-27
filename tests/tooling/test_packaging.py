"""The package: its version, how the USB backend is found, and the guards of the command line."""
import contextlib
import importlib.util
import io
import os
import re
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from optiscan import __main__ as cli, __version__
from optiscan.core import libusb
from optiscan.plustek import models

ROOT = Path(__file__).resolve().parents[2]


class VersionTests(unittest.TestCase):
    def test_version_option(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as cm:
            cli.main(["--version"])
        self.assertEqual(cm.exception.code, 0)
        self.assertEqual(out.getvalue().strip(), "optiscan " + __version__)


class FindBackendTests(unittest.TestCase):
    def run_find(self, bundled, results):
        """results: backends returned by successive get_backend calls."""
        get = mock.Mock(side_effect=results)
        pkg = mock.Mock(find_library=mock.Mock()) if bundled else None
        with mock.patch.object(libusb, "libusb_package", pkg), \
                mock.patch.object(libusb.usb.backend.libusb1, "get_backend", get):
            try:
                return libusb.find_backend(), get
            except libusb.LibusbNotFound as e:
                return e, get

    def test_bundled_first(self):
        got, get = self.run_find(True, ["B"])
        self.assertEqual(got, "B")
        self.assertTrue(callable(get.call_args.kwargs["find_library"]))
        self.assertEqual(get.call_count, 1)

    def test_default_lookup_without_bundle(self):
        got, get = self.run_find(False, ["D"])
        self.assertEqual(got, "D")
        self.assertEqual(get.call_args.kwargs, {})

    def test_bundle_without_backend_falls_back(self):
        got, get = self.run_find(True, [None, "D"])
        self.assertEqual(got, "D")

    def test_homebrew_candidates(self):
        got, get = self.run_find(False, [None, None, "H"])
        self.assertEqual(got, "H")
        self.assertEqual(get.call_args.kwargs["find_library"]("usb-1.0"), libusb._LIBUSB_CANDIDATES[1])

    def test_nothing_found(self):
        got, _ = self.run_find(False, [None] * 4)
        self.assertIsInstance(got, libusb.LibusbNotFound)
        self.assertIn("brew install libusb", str(got))


class BuildTests(unittest.TestCase):
    """packaging/build.py with everything it runs left out: what it would build, and where."""

    def setUp(self):
        spec = importlib.util.spec_from_file_location("optiscan_build", ROOT / "packaging" / "build.py")
        self.build = importlib.util.module_from_spec(spec)
        with mock.patch.object(sys, "path", list(sys.path)):
            spec.loader.exec_module(self.build)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.ran = []

        def run(args, **options):
            self.ran.append([str(a) for a in args])
            return SimpleNamespace(stdout="0123456+\n")
        libusb = SimpleNamespace(get_library_path=lambda: str(self.folder / "libusb-1.0.so"))
        for patch in (mock.patch.object(self.build, "BUILD", self.folder), mock.patch.object(self.build.subprocess, "run", run),
                      mock.patch.dict(sys.modules, {"libusb_package": libusb}), mock.patch.object(sys, "path", list(sys.path)),
                      mock.patch.object(sys, "platform", "linux"), mock.patch.object(self.build, "WINDOWS", False),
                      mock.patch.dict(os.environ), contextlib.redirect_stdout(io.StringIO())):
            patch.__enter__()
            self.addCleanup(patch.__exit__, None, None, None)
        os.environ.pop("TRIAL", None)

    def main(self, *args):
        """Runs it without the packing. Returns the arguments of PyInstaller and what is packed."""
        with mock.patch.object(self.build, "pack") as pack:
            self.assertEqual(self.build.main(list(args)), 0)
        return next(a for a in self.ran if "PyInstaller" in a), pack.call_args.args

    def test_a_usual_build_is_no_trial(self):
        args, packed = self.main()
        self.assertEqual(packed, (self.folder / "dist" / self.build.NAME, ""))
        self.assertFalse((self.folder / "trial.txt").exists())
        self.assertNotIn("trial", " ".join(args))
        self.assertEqual((self.folder / "commit.txt").read_text(), "0123456+\n")
        self.assertIn(f"{self.folder / 'commit.txt'}{os.pathsep}.", args)

    def test_a_trial_names_its_steps_and_lies_beside_the_usual_one(self):
        args, packed = self.main("--trial", "8200i-start, 8200i-scan")
        self.assertEqual(packed, (self.folder / "dist-trial" / self.build.NAME, "8200i-start,8200i-scan"))
        self.assertEqual((self.folder / "trial.txt").read_text(), "8200i-start,8200i-scan\n")
        self.assertIn(f"{self.folder / 'trial.txt'}{os.pathsep}.", args)
        self.assertEqual(args[args.index("--distpath") + 1], str(self.folder / "dist-trial"))
        self.assertEqual(args[args.index("--workpath") + 1], str(self.folder / "work-trial"))

    def test_the_steps_come_from_the_environment_as_on_the_mac(self):
        os.environ["TRIAL"] = "start,load"
        self.assertEqual(self.main()[1][1], "start,load")

    def test_a_step_that_does_not_exist_ends_the_build(self):
        with self.assertRaises(SystemExit) as cm:
            self.build.main(["--trial", "start,laod"])
        self.assertIn("no step is called laod", str(cm.exception))
        self.assertEqual(self.ran, [])

    def test_the_archive_is_named_as_a_trial(self):
        for trial, name in (("", __version__), ("start", f"{__version__}-trial")):
            folder = self.build.dist(trial) / self.build.NAME
            folder.mkdir(parents=True)
            self.assertTrue(self.build.pack(folder, trial).name.startswith(f"OptiScan-135-{name}-linux-"))

    def test_the_application_reads_the_same_file(self):
        src = (ROOT / "packaging" / "optiscan_app.py").read_text(encoding="utf-8")
        self.assertIn("asleep = desktop.on_sleep(server.Handler.station.falls_asleep)", src)  # a Mac put to sleep in the middle of a pass
        self.assertIn('BUNDLE / "trial.txt"', src)


class NamedInTheBuilds(unittest.TestCase):
    """What the build scripts name is there: a module PyInstaller does not find is only a warning in its log."""

    SCRIPTS = ("packaging/build.py", "packaging/macos/build.sh", "tools/tester/build.sh", "tools/tester/build_windows.py")

    def test_the_modules(self):
        named = {m for s in self.SCRIPTS for m in re.findall(r"""--hidden-import[",\s]+((?:app|optiscan|tools)[\w.]*)""", (ROOT / s).read_text())}
        self.assertIn("optiscan.plustek.model135i.of135i", named)
        for module in named:
            with self.subTest(module):
                self.assertIsNotNone(importlib.util.find_spec(module))

    def test_the_files(self):
        for script in self.SCRIPTS:
            for name in re.findall(r"(?<![\w/.])(?:app|packaging|tools)/[\w./-]*[\w]", (ROOT / script).read_text()):
                with self.subTest(f"{script}: {name}"):
                    self.assertTrue((ROOT / name).exists())


class ListsOfScanners(unittest.TestCase):
    """What a person installs by hand names every scanner the driver knows."""

    def test_the_udev_rule(self):
        rules = [line for line in (ROOT / "packaging" / "linux" / "60-optiscan.rules").read_text().splitlines() if not line.startswith("#")]
        self.assertEqual(rules, [f'SUBSYSTEM=="usb", ATTRS{{idVendor}}=="07b3", ATTRS{{idProduct}}=="{product:04x}", MODE="0660", TAG+="uaccess"'
                                 for product in models.KEYS])   # sysfs writes the ids in small letters

    def test_the_way_to_winusb(self):
        text = (ROOT / "packaging" / "windows" / "README.txt").read_text()
        for product in models.KEYS:
            self.assertIn(f"07B3 {product:04X}", text)


if __name__ == "__main__":
    unittest.main()


class Guards(unittest.TestCase):
    def test_half_step_moves_only_from_half_steps(self):
        from optiscan import __main__ as cli

        self.assertIsNone(cli.half_step_moves_problem(0x09))
        self.assertIsNone(cli.half_step_moves_problem(0x0B))  # the pass in eighth steps, the moves in half
        for left in (0x19, 0x1B, 0x11):
            self.assertIn("0x0a0 reads %02x" % left, cli.half_step_moves_problem(left))

    def test_no_libusb_is_said_plainly(self):
        import contextlib
        import io
        from unittest import mock

        from optiscan import __main__ as cli
        from optiscan.plustek.chip import usbio

        err = io.StringIO()
        with mock.patch.object(cli, "_vendor_app_running", return_value=False), \
                mock.patch.object(cli.UsbIo, "open", side_effect=usbio.LibusbNotFound("no libusb: brew install libusb")), \
                contextlib.redirect_stderr(err):
            self.assertEqual(cli.main(["status"]), 2)
        self.assertIn("brew install libusb", err.getvalue())
