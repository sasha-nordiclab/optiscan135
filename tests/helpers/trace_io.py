"""A stand-in for the scanner that answers from a usbtrace recording.

Each transfer the driver makes must be the next one in the recording; reads get
the bytes the scanner returned then. Pauses must sit where the vendor's did.
Skipped in the recording: the SPI flash requests (wValue 0x8b and the reads
that go with them), the interrupt endpoint (pipe 3) and failed transfers.
"""

import re
from pathlib import Path

from optiscan.plustek.chip.usbio import check_no_motion

_CTL = re.compile(r"t=(\S+) CTL (IN|OUT) rt=\w+ rq=(\w+) val=(\w+) idx=(\w+) len=(\d+) ret=0 data=(\w*)")
_BULK = re.compile(r"t=(\S+) BULK (IN|OUT) pipe=(\d) len=(\d+) ret=0")
_GPIO_INDEX = 0x26FE


def load(path: Path) -> list[tuple]:
    items = []
    for line in path.read_text().splitlines():
        m = _CTL.match(line)
        if m:
            t, way, value, index = float(m.group(1)), m.group(2), int(m.group(4), 16), int(m.group(5), 16)
            base = value & 0xFF
            if base == 0x8B or (base == 0x8A and index != _GPIO_INDEX):
                continue
            items.append((t, way, value, index, bytes.fromhex(m.group(7))))
            continue
        m = _BULK.match(line)
        if m and m.group(3) != "3":
            items.append((float(m.group(1)), "BULK" + m.group(2), int(m.group(4))))
    return items


def interrupts(path: Path) -> list[float]:
    """Times of the bytes that came in on the interrupt endpoint."""
    return [
        float(m.group(1))
        for m in map(_BULK.match, path.read_text().splitlines())
        if m and m.group(3) == "3"
    ]


class TraceIo:
    def __init__(self, path: Path):
        self.items = load(path)
        self.pos = 0
        self.now = None  # time of the last transfer, or of the last seek
        self.slept = 0.0
        self.sent: list[tuple] = []    # what the driver sent: ("OUT", value, index, data) / ("BULKOUT", data)
        self.pauses: list[tuple] = []  # (vendor gap, our pause) wherever either is 5 ms or more
        self.image_data: list[bytes] = []  # what bulk_in returns, one item per call

    def clock(self) -> float:
        return self.now if self.now is not None else self.items[0][0]

    def seek(self, t: float) -> None:
        """Jump to the first transfer at or after time t (over the vendor's idle
        polls); the time is t, so a pause from there is measured too."""
        self.pos = next(i for i, item in enumerate(self.items) if item[0] >= t)
        self.now, self.slept = t, 0.0

    def sleep(self, seconds: float) -> None:
        self.slept += seconds

    def _next(self, *want) -> tuple:
        item = self.items[self.pos]
        if item[1 : 1 + len(want)] != want:
            raise AssertionError(
                f"transfer {self.pos} at t={item[0]:.3f}: driver sends {want}, recording has {item[1:]}"
            )
        if self.now is not None:
            gap = item[0] - self.now
            if gap >= 0.005 or self.slept >= 0.005:
                self.pauses.append((gap, self.slept))
        self.pos += 1
        self.now, self.slept = item[0], 0.0
        return item

    def control_out(self, value, index, data, allow_motor_start=False, allow_scan_start=False):
        check_no_motion(value, data, allow_motor_start, allow_scan_start)
        self._next("OUT", value, index, bytes(data))
        self.sent.append(("OUT", value, index, bytes(data)))

    def control_in(self, value, index, length, brequest=0xA0):
        assert brequest == 0xA0, "the vendor macOS driver sends bRequest 0xa0"
        item = self._next("IN", value, index)
        assert len(item[4]) == length
        return item[4]

    def read_gpio(self, brequest=0xA0):
        assert brequest == 0xA0
        return self._next("IN", 0x8A, _GPIO_INDEX)[4][0]

    def bulk_out(self, data):
        self._next("BULKOUT", len(data))
        self.sent.append(("BULKOUT", bytes(data)))

    def bulk_in(self, length, timeout_ms=None):
        """One image read of the driver: the recording has it in several pieces."""
        left = length
        while left:
            left -= self._next("BULKIN")[2]
            assert left >= 0, "the recording reads less at this point"
        if not self.image_data:
            return bytes(length)
        data = self.image_data.pop(0)
        assert len(data) == length
        return data
