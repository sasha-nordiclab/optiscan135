"""The front-end calibration must do, transfer for transfer, what the vendor
driver did in the two recordings of a scan, and work out the same codes from
the same levels."""

import struct
import unittest
from pathlib import Path

from optiscan.plustek.chip import sequence, session
from optiscan.plustek.sequences import calibrate, load, start
from tests.driver.test_afe import TRACES
from tests.driver.test_session import flatten
from tests.helpers import trace_io
from tests.helpers.trace_io import TraceIo, interrupts

CAPTURES = Path(__file__).resolve().parents[2] / "captures"
RECORDINGS = {
    "2026-12-06 one frame": ("2026-12-06-usbtrace-3600/usb.log", False),
    "2026-12-07 full strip": ("2026-12-07-full-strip-3600/usb.log", True),  # lamp on with the load
}


def line(pixels: int, black, white) -> bytes:
    """A line whose covered pixels read `black` and the others `white`."""
    return b"".join(struct.pack("<HHH", *(black if i < 31 else white)) for i in range(pixels))


def image_data(t: dict) -> list[bytes]:
    lit = (30000, 30000, 30000)
    return [
        line(512, t["black_unit"][0], lit), line(512, t["black_unit"][1], lit),
        line(5184, (0, 0, 0), t["white"]),
        line(512, t["black_gain"][0], lit), line(512, t["black_gain"][1], lit),
    ]


class WithTrial:
    """The recording, but for the trial's own transfers: from the write of
    EXPR to the write that clears it the answers are those of a scan of one
    line (data waiting, the read acknowledged, the scan stopped, lamp on)."""

    def __init__(self, io, data: bytes):
        self.io, self.data, self.inside, self.extra = io, data, False, []
        self.busy = True

    def __getattr__(self, name):
        return getattr(self.io, name)

    def control_out(self, value, index, data, **allow):
        data = bytes(data)
        if value == 0x83 and data[:1] == b"\x8a" and any(data[1::2]):
            self.inside = True
        if not self.inside:
            return self.io.control_out(value, index, data, **allow)
        trace_io.check_no_motion(value, data, allow.get("allow_motor_start", False), allow.get("allow_scan_start", False))
        self.extra.append(("OUT", value, index, data))
        if value == 0x83 and data[:1] == b"\x8a":
            self.inside = len(self.extra) == 1

    def control_in(self, value, index, length, brequest=0xA0):
        if not self.inside:
            return self.io.control_in(value, index, length, brequest)
        if (value, index) == (0x8E, 0x0018):
            return b"\x02"
        reg = (value & 0x100) | index >> 8
        if reg == sequence.REG_STATUS:
            self.busy = not self.busy
            return bytes([0x9D if not self.busy and self.data else calibrate.STATUS_IDLE | sequence.LAMP, 0x55])
        return bytes([{0x105: 3, 0x100: 0}.get(reg, 0), 0x55])

    def bulk_in(self, length):
        if not self.inside:
            return self.io.bulk_in(length)
        data, self.data = self.data, b""
        assert len(data) == length
        return data


def run(name: str, channel_exposure=None):
    log, lamp_on = RECORDINGS[name]
    path = CAPTURES / log
    io = TraceIo(path)
    start.cold_start(io, sleep=io.sleep, clock=io.clock)
    io.seek(interrupts(path)[1])
    io.sleep(load.PAUSE_AFTER_SIGNAL)
    load.load(io, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on)
    # the scan request: three status reads, then the read of 0x8e index 0
    request = next(i for i in range(io.pos, len(io.items)) if io.items[i][1:4] == ("IN", 0x8E, 0))
    io.seek(io.items[request - 3][0])
    before = len(io.sent)
    io.image_data = image_data(TRACES[name])
    if channel_exposure:  # one more white line, at 0.6 of the first
        trial = WithTrial(io, line(5184, (0, 0, 0), tuple(v * 6 // 10 for v in TRACES[name]["white"])))
        result = calibrate.front_end(trial, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on, channel_exposure=channel_exposure)
        return trial, result, io.sent[before:]
    result = calibrate.front_end(io, sleep=io.sleep, clock=io.clock, lamp_on=lamp_on)
    return io, result, io.sent[before:]


class MatchesRecordings(unittest.TestCase):
    def test_transfers_and_codes(self):
        for name, t in TRACES.items():
            with self.subTest(name):
                io, result, sent = run(name)
                self.assertEqual(result["pre_offsets"], t["coarse"])
                self.assertEqual(result["gains"], t["gains"])
                self.assertEqual(result["offsets"], t["zero"])
                self.assertEqual(io.image_data, [])
                reg = lambda v: v if v >= 0 else 0x100 | -v
                cal = session.Calibration(
                    tuple(map(reg, t["coarse"])), tuple(t["gains"]), tuple(map(reg, t["zero"])),
                    (0, 0, 0), (0, 0, 0), b"", b"",
                )
                want = flatten(session.scan_setup() + session.calibrate_front_end(cal))
                want = [op for op in want if op[0] == "OUT"] + [("OUT", 0x83, 0, b"\x03\x20")]
                self.assertEqual(sent, want)
                # next in the recording: the vendor's 0.3 s wait for the lamp to go dark
                self.assertGreater(io.items[io.pos][0] - io.clock(), 0.29)

    def test_pauses_are_the_vendors(self):
        for name in TRACES:
            with self.subTest(name):
                io, _, _ = run(name)
                ours = [(gap, pause) for gap, pause in io.pauses if pause][-10:]
                self.assertEqual(len(ours), 10)
                for gap, pause in ours:
                    self.assertAlmostEqual(pause, gap, delta=0.005)

    def test_five_scans_one_line_each(self):
        io, result, sent = run("2026-12-07 full strip")
        self.assertEqual(sent.count(("OUT", *sequence.START)), 5)
        self.assertEqual([len(d) for d in result["lines"].values()], [3072, 3072, 31104, 3072, 3072])


class Refusals(unittest.TestCase):
    def test_no_scan_unless_motor_power_was_written_off(self):
        class Io:
            sent = []

            def control_out(self, *a, **k):
                self.sent.append(a)

        run = calibrate.FrontEnd(Io())
        with self.assertRaises(sequence.Aborted):
            run.scan_line("x", 3072)
        self.assertEqual(Io.sent, [])

    def test_state_after_load(self):
        ok = (0x22, 0x1C, 0x00, 0xF7, 0x9D, 0x0E, 0xF0)
        self.assertIsNone(calibrate.after_load_problem(ok, 0x00, 0xD8))
        self.assertIsNone(calibrate.after_load_problem(ok, 0x30, 0xDC))
        self.assertIn("0x101", calibrate.after_load_problem(ok, 0x00, 0xD0))
        self.assertIn("0x101", calibrate.after_load_problem(ok, 0x00, 0xDC))
        after_start = (0x22, 0x58, 0x00, 0xF7, 0x9F, 0x8E, 0xF0)
        self.assertIn("0x002 = 58 (want 1c)", calibrate.after_load_problem(after_start, 0x00, 0xD8))


if __name__ == "__main__":
    unittest.main()
