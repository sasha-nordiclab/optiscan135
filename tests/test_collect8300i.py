"""The owner's data collection for the 8300i (tools/collect8300i.py): what it records, what it leaves out, and that it writes
nothing before the cold state is read and moves nothing in the part with the motor off."""

import argparse
import contextlib
import io
import json
import struct
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import collect8300i as collect  # noqa: E402
import tracelog  # noqa: E402

try:
    from pyopticfilm.usb.fake import MockScannerTransport
    SIMULATOR = hasattr(MockScannerTransport, "home_field")  # without it the simulator fails its own calibration
except ImportError:
    SIMULATOR = False


def block(kind, body):
    body += b"\0" * (-len(body) % 4)
    size = struct.pack("<I", len(body) + 12)
    return struct.pack("<I", kind) + size + body + size


def packet(device, transfer, payload, bus=1):
    head = struct.pack("<HQIHBHHBBI", 28 if transfer == 2 else 27, 0, 0, 0, 0, bus, device, 0, transfer, len(payload)) + (b"\0" if transfer == 2 else b"")
    data = head + payload
    return block(6, struct.pack("<IIIII", 0, 0, 0, len(data), len(data)) + data)


HEAD = block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1)) + block(1, struct.pack("<HHI", 249, 0, 0))
COMMAND = packet(5, 2, bytes.fromhex("4004830000000200") + b"\x01\x22")
KEY = packet(3, 1, b"SECRETS!")


class Captures(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def through(self, data):
        (self.folder / "in.pcapng").write_bytes(data)
        found = collect.scanner_packets(self.folder / "in.pcapng", self.folder / "out.pcapng")
        return found, (self.folder / "out.pcapng").read_bytes()

    def test_only_the_scanner_stays(self):
        data = packet(5, 3, b"IMAGE DATA")
        found, out = self.through(HEAD + KEY + COMMAND + KEY + data + block(4, b"names of hosts  "))
        self.assertEqual(out, HEAD + COMMAND + data)
        self.assertEqual((found["packets"], found["other_devices_removed"]), (2, 1))

    def test_a_last_packet_cut_off_is_left_out(self):
        self.assertEqual(self.through(HEAD + COMMAND + COMMAND[:-6])[1], HEAD + COMMAND)

    def test_what_cannot_be_judged_is_refused(self):
        for data in (b"not a capture", HEAD + KEY, block(0x0A0D0D0A, struct.pack("<IHHq", 0x1A2B3C4D, 1, 0, -1)) + block(1, struct.pack("<HHI", 1, 0, 0)) + COMMAND):
            with self.assertRaises(collect.Failed):
                self.through(data)

    def test_the_archive_holds_the_cleaned_file_only(self):
        (self.folder / "my scan.pcapng").write_bytes(HEAD + KEY + COMMAND)
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(collect.main(["--capture", str(self.folder / "my scan.pcapng"), "--out", str(self.folder)]), 0)
        with zipfile.ZipFile(next(self.folder.glob("*.zip"))) as z:
            self.assertEqual(len(z.namelist()), 1)
            self.assertNotIn(b"SECRETS", z.read(z.namelist()[0]))


    def test_a_keyboard_at_the_address_of_the_scanner_is_taken_out(self):
        button = packet(5, 1, b"\x08")
        found, out = self.through(HEAD + COMMAND + packet(5, 1, b"SECRETS!") + button)
        self.assertEqual(out, HEAD + COMMAND + button)


class Recording(unittest.TestCase):
    class Device:
        def control_msg(self, request_type, request, value, index, data_or_length, *, timeout_ms=None):
            return b"\xd8\x55" if isinstance(data_or_length, int) else b""

        def bulk_read(self, size, *, timeout_ms=None):
            if size == 13:
                raise OSError("gone")
            return bytes(range(size))

        def bulk_write(self, data, *, timeout_ms=None):
            return len(data)

    def test_the_log_reads_as_a_usbtrace_log(self):
        with tempfile.TemporaryDirectory() as d:
            r = collect.Recorder(self.Device(), Path(d))
            r.control_msg(0x40, 0x04, 0x83, 0, b"\x0f\x01")  # before begin: not recorded, not refused
            r.begin("01-x")
            r.control_msg(0x40, 0x04, 0x83, 0, b"\x0f\x01")
            self.assertEqual(r.control_msg(0xC0, 0x04, 0x18E, 0x0122, 2), b"\xd8\x55")
            r.bulk_write(b"abc")
            r.bulk_read(4)
            with self.assertRaises(OSError):
                r.bulk_read(13)
            r.end()
            lines = [tracelog.describe(kind, f) for _, kind, f in tracelog.parse(Path(d) / "01-x.log")]
            self.assertEqual(lines[:4], ["W 00f=01", "R 101=d8", "BULK OUT pipe=2 len=3", "BULK IN pipe=1 len=4"])
            self.assertIn("gone", lines[-1])
            self.assertEqual((Path(d) / "01-x.log.bulk").read_bytes(), b"abc\x00\x01\x02\x03")

    def test_a_serial_that_is_no_firmware_date_is_not_kept(self):
        self.assertEqual(collect.firmware_of("20241113"), "20241113")
        self.assertNotIn("A2K00123", collect.firmware_of("A2K00123"))
        self.assertEqual(collect.firmware_of(None), "none")

    def test_the_noise_of_a_strip_is_that_from_line_to_line(self):
        rng = np.random.default_rng(1)
        shape = (collect.STRIP_LINES, collect.STRIP_PIXELS, 3)
        pattern = rng.integers(-3000, 3000, (1, collect.STRIP_PIXELS, 3))  # the pixels' own differences are no noise
        m = collect.strip_measures((20000 + pattern + rng.normal(0, 50, shape)).astype("<u2").tobytes())
        for level, noise in zip(m["level"], m["noise"]):
            self.assertAlmostEqual(level, 20000, delta=200)
            self.assertAlmostEqual(noise, 50, delta=2)


def registers_at_starts(log):
    """The registers as written whenever an operation is started (reg 0x0f)."""
    registers, starts = {}, []
    for _, kind, f in tracelog.parse(log):
        if kind != "CTL" or f["dir"] != "OUT" or int(f["val"], 16) & 0xFF != 0x83:
            continue
        data = bytes.fromhex(f["data"])
        for at in range(0, len(data) - 1, 2):
            registers[(int(f["val"], 16) & 0x100) | data[at]] = data[at + 1]
            if data[at] == 0x0F:
                starts.append(dict(registers))
    return starts


@unittest.skipUnless(SIMULATOR, "needs a pyopticfilm whose simulated 8300i passes its calibration")
class Simulated(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def collector(self):
        c = collect.Collect(argparse.Namespace(out=self.folder, simulate=True, yes=True, full=False, no_pictures=True, only=None))
        self.addCleanup(c.close)
        return c

    def quietly(self, fn, *args):
        with contextlib.redirect_stdout(io.StringIO()):
            return fn(*args)

    def test_cold_state_and_motor_off(self):
        c = self.collector()
        c.open_scanner()
        self.assertTrue(self.quietly(c.recorded, "cold", "cold", c.cold), c.steps)
        self.assertTrue(self.quietly(c.recorded, "warm", "warm", c.warm), c.steps)
        self.quietly(c.standing_parts)
        self.assertEqual([s["result"] for s in c.steps[2:]], ["passed"] * 3, c.steps)
        sent = [f for _, kind, f in tracelog.parse(c.out / "01-cold.log") if kind != "NOTE" and f["dir"] == "OUT"]
        self.assertEqual(sent, [])
        starts = [s for n, light in ((3, "lamp"), (4, "dark"), (5, "infrared"))
                  for s in registers_at_starts(c.out / f"{n:02d}-standing-{light}.log")]
        self.assertEqual({s[0x02] for s in starts}, {0})  # no motor power, no way home, no fast feed
        exposures = {s[0x7D] << 16 | s[0x7E] << 8 | s[0x7F] for s in starts}
        self.assertEqual(exposures, set(collect.LADDER))
        rows = json.loads((c.out / "standing.json").read_text())
        self.assertEqual([r["light"] for r in rows], ["lamp"] * 8 + ["dark"] * 2 + ["infrared"] * 5)
        self.assertEqual([r["exposure"] for r in rows if r["light"] == "lamp" and not any(r["gains"])][:-1], list(collect.LADDER))
        self.assertEqual(c.scanner.asic.model.exposure_lperiod, 15000)  # put back

    def test_the_chip_is_set_up_anew_before_each_light(self):
        """The 8300i SE of issue 2 hung (status 0xc9) at strips that followed others with no set-up between."""
        c = self.collector()
        c.open_scanner()
        asic, called = c.scanner.asic, []
        real = asic.reinit_before_stationary_strips
        asic.reinit_before_stationary_strips = lambda: (called.append(asic.image_pass_since_init), real())
        self.quietly(c.recorded, "warm", "warm", c.warm)
        self.quietly(c.standing_parts)
        self.assertEqual(called.count(True), 3)  # pyopticfilm asks again inside its strips: done already then

    def test_only_the_part_with_the_motor_off(self):
        c = collect.Collect(argparse.Namespace(out=self.folder, simulate=True, yes=True, full=False, no_pictures=True, only="standing"))
        self.addCleanup(c.close)
        c.wait = lambda *_: None
        self.quietly(c.parts, c.args)
        self.assertEqual([s["step"] for s in c.steps][-3:], ["Motor off: the lamp at other exposures and gains",
                                                            "Motor off: the dark at other exposures and gains",
                                                            "Motor off: the infrared at other exposures and gains"])
        self.assertFalse(any("dpi" in s["step"] for s in c.steps))

    def test_an_error_of_the_scanner_ends_all_motion(self):
        c = self.collector()
        c.open_scanner()

        def broken():
            raise RuntimeError("motor timeout")

        self.assertFalse(self.quietly(c.recorded, "a", "a", broken))
        self.assertFalse(self.quietly(c.recorded, "b", "b", lambda: self.fail("it moved")))
        self.assertEqual([s["result"] for s in c.steps], [collect.FAILED, collect.SKIPPED])

    def test_ctrl_c_as_a_scan_ends_starts_no_other(self):
        c = self.collector()
        c.open_scanner()
        with self.assertRaises(KeyboardInterrupt):
            self.quietly(c.recorded, "a", "a", lambda: setattr(c, "stopping", True))

    def test_a_serial_stays_out_of_the_messages(self):
        c = self.collector()
        c.serial = "A2K 00123"
        self.assertEqual(c.clean("firmware 'A2K 00123' is not 20241113"), "firmware '<serial>' is not 20241113")
        c.serial = "20241113"
        self.assertEqual(c.clean("firmware 20241113"), "firmware 20241113")

    def test_the_lamp_goes_off_and_the_files_are_packed_after_ctrl_c(self):
        c = self.collector()
        c.buttons = lambda: (_ for _ in ()).throw(KeyboardInterrupt())
        self.assertEqual(self.quietly(c.run), 1)
        self.assertIsNone(c.scanner)
        names = zipfile.ZipFile(next(self.folder.glob("*-report.zip"))).namelist()
        self.assertTrue(any(n.endswith("registers-cold.json") for n in names))
        self.assertIn("Ctrl-C", (c.out / "report.md").read_text())


if __name__ == "__main__":
    unittest.main()
