"""The init block must equal, byte for byte, what the vendor driver sent."""

import re
import unittest
from pathlib import Path

from optiscan.plustek.chip import init
from optiscan.plustek.chip.usbio import MotionRefused, check_no_motion

TRACE = Path(__file__).resolve().parents[2] / "captures/2026-12-06-usbtrace-3600/usb.log"
_LINE = re.compile(
    r"t=(\S+) CTL OUT rt=40 rq=a0 val=(\w+) idx=(\w+) len=\d+ ret=0 data=(\w*)"
)


def vendor_block(t0: float, t1: float) -> list[tuple[int, int, bytes]]:
    out = []
    for line in TRACE.read_text().splitlines():
        m = _LINE.match(line)
        if m and t0 <= float(m.group(1)) <= t1:
            value = int(m.group(2), 16)
            if value & 0xFF == 0x8B:  # SPI flash access, deliberately not reproduced
                continue
            out.append((value, int(m.group(3), 16), bytes.fromhex(m.group(4))))
    return out


class InitMatchesTrace(unittest.TestCase):
    def test_same_transfers_as_vendor(self):
        ours = [tuple(t) for t in init.init_transfers()]
        self.assertEqual(ours, vendor_block(0.727, 0.847))

    def test_every_transfer_passes_the_guard(self):
        for t in init.init_transfers() + init.idle_transfers():
            check_no_motion(t.value, t.data)


class MotionGuard(unittest.TestCase):
    def test_refuses_motor_start(self):
        with self.assertRaises(MotionRefused):
            check_no_motion(0x83, bytes([0x0F, 0x01]))

    def test_refuses_scan_start(self):
        with self.assertRaises(MotionRefused):
            check_no_motion(0x83, bytes([0x01, 0x23]))

    def test_refuses_flash_and_reset_requests(self):
        with self.assertRaises(MotionRefused):
            check_no_motion(0x8B, b"\x01")

    def test_refuses_motor_start_inside_a_batch(self):
        with self.assertRaises(MotionRefused):
            check_no_motion(0x83, bytes([0x02, 0x18, 0x0F, 0x01]))


if __name__ == "__main__":
    unittest.main()
