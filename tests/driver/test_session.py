"""The whole session must equal, transfer for transfer, both vendor traces."""

import re
import unittest
from pathlib import Path

from optiscan.plustek.chip import session, shading
from optiscan.plustek.chip.sequence import Bulk, Write
from optiscan.plustek.chip.usbio import MotionRefused, check_no_motion
from optiscan.plustek.sequences import load, start
from tests.helpers.trace_io import TraceIo, interrupts

CAPTURES = Path(__file__).resolve().parents[2] / "captures"
_CTL = re.compile(r"t=\S+ CTL OUT rt=40 rq=a0 val=(\w+) idx=(\w+) len=\d+ ret=0 data=(\w*)")
_BULK = re.compile(r"t=\S+ BULK (IN|OUT) pipe=([12]) len=(\d+) ret=0")


def trace(name: str) -> list[tuple]:
    """OUT transfers, bulk OUT payloads and image-read sizes of a trace, in
    order. Left out: reads, the SPI flash requests (wValue 0x8b) and the
    standard requests on quit."""
    folder = CAPTURES / name
    payloads = iter(sorted((folder / "bulk-out").glob("out-*.bin")))
    out: list[tuple] = []
    for line in (folder / "usb.log").read_text().splitlines():
        m = _CTL.match(line)
        if m:
            value = int(m.group(1), 16)
            if value & 0xFF != 0x8B:
                out.append(("OUT", value, int(m.group(2), 16), bytes.fromhex(m.group(3))))
            continue
        m = _BULK.match(line)
        if not m:
            continue
        if m.group(1) == "OUT":
            out.append(("BULKOUT", next(payloads).read_bytes()))
        elif out[-1][0] == "BULKIN":
            out[-1] = ("BULKIN", out[-1][1] + int(m.group(3)))
        else:
            out.append(("BULKIN", int(m.group(3))))
    return out


def flatten(ops) -> list[tuple]:
    out = []
    for op in ops:
        if isinstance(op, Write):
            out.append(("OUT", op.value, op.index, op.data))
        elif isinstance(op, Bulk):
            out.append(("BULKOUT", op.data))
        elif isinstance(op, session.BulkIn):
            out.append(("BULKIN", op.length))
    return out


def table(name: str, first: str, second: str) -> bytes:
    folder = CAPTURES / name / "bulk-out"
    return (folder / first).read_bytes() + (folder / second).read_bytes()


FIRST = "2026-12-06-usbtrace-3600"
SECOND = "2026-12-07-full-strip-3600"
# What the driver measured in each trace (front-end codes, shading tables).
CAL = {
    FIRST: session.Calibration(
        pre_offsets=(0x00D, 0x00E, 0x010),
        gains=(0x2E, 0x25, 0x2B),
        offsets=(0x002, 0x002, 0x004),
        dark_offsets=(0x010, 0x015, 0x014),
        white_offsets=(0x019, 0x021, 0x01E),
        dark_table=table(FIRST, "out-06-t00039.648-62976.bin", "out-07-t00039.648-512.bin"),
        final_table=table(FIRST, "out-08-t00040.627-62976.bin", "out-09-t00040.627-512.bin"),
    ),
    SECOND: session.Calibration(
        pre_offsets=(0x003, 0x107, 0x104),
        gains=(0x2F, 0x25, 0x2B),
        offsets=(0x003, 0x003, 0x004),
        dark_offsets=(0x011, 0x016, 0x014),
        white_offsets=(0x01A, 0x022, 0x01E),
        dark_table=table(SECOND, "out-06-t00036.356-62976.bin", "out-07-t00036.356-512.bin"),
        final_table=table(SECOND, "out-08-t00037.312-62976.bin", "out-09-t00037.313-512.bin"),
    ),
}


class SessionMatchesTraces(unittest.TestCase):
    def check(self, name: str, lamp_on_at_load: bool):
        path = CAPTURES / name / "usb.log"
        io = TraceIo(path)
        start.cold_start(io, sleep=io.sleep, clock=io.clock)
        io.seek(interrupts(path)[1])
        load.load(io, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on_at_load)
        ours = io.sent + flatten(session.after_load(CAL[name]))
        theirs = trace(name)
        for i, (a, b) in enumerate(zip(ours, theirs)):
            if a != b:
                self.fail(f"{name}: transfer {i} differs:\n ours   {str(a)[:200]}\n theirs {str(b)[:200]}")
        self.assertEqual(len(ours), len(theirs))

    def test_first_trace(self):
        self.check(FIRST, lamp_on_at_load=False)

    def test_second_trace(self):
        self.check(SECOND, lamp_on_at_load=True)

    def test_pass_reads_every_line(self):
        total = sum(op.length for op in session.scan_pass() if isinstance(op, session.BulkIn))
        self.assertEqual(total, 36219 * 31104)


class SessionAndGuard(unittest.TestCase):
    def test_guard_refuses_exactly_the_motion_transfers(self):
        starts = scan_enables = 0
        for op in session.after_load(CAL[FIRST]):
            if not isinstance(op, Write):
                continue
            try:
                check_no_motion(op.value, op.data)
            except MotionRefused:
                if op == session.START:
                    starts += 1
                elif op.value == 0x83 and op.data[0] == 0x01 and op.data[1] & 1:
                    scan_enables += 1
                else:
                    self.fail(f"guard refuses {op}")
        # seven calibration scans, the pass, quit
        self.assertEqual(starts, 9)
        self.assertEqual(scan_enables, 8)  # seven calibration scans and the pass

    def test_shading_tables_have_one_entry_per_sample(self):
        for cal in CAL.values():
            self.assertEqual(len(shading.unpack(cal.final_table)), session.LINE_PIXELS * 3)


if __name__ == "__main__":
    unittest.main()
