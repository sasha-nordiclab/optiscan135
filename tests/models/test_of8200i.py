"""The scan of an OpticFilm 8200i Ai (optiscan/plustek/model8200i/of8200i.py) against the owner's recordings of VueScan on Windows: every
whole scan rebuilt transfer for transfer, and the codes and shading tables worked out of the recorded image data. The
logs are in recordings/; the image data only in local/owners/ (not in git), so the codes and the whole scans are
checked only where it is (tests/helpers/owners.py)."""

import re
import struct
import unittest
from pathlib import Path

from optiscan.plustek import models
from optiscan.plustek.chip import afe, shading
from optiscan.plustek.chip.sequence import START, Bulk
from optiscan.plustek.model8200i import of8200i as m
from tests.helpers.owners import owner

OWNER = owner("8200i-banenaa") / "windows/scanner-test-1825-20261220-172052"
LOGS = sorted(OWNER.glob("*.log")) if OWNER.exists() else []
recorded = unittest.skipUnless(LOGS, "the 8200i owner's recordings are not here")
FIRST = m._w(m.SCAN_TABLE[0]).data
LINE = re.compile(r"t=([\d.]+) (CTL|BULK) (IN|OUT) (.*)")


class Scan:
    """One scan of a recording: what was written from the set-up table on, and the shots it read."""

    def __init__(self):
        self.ops, self.shots, self.regs = [], [], {}

    @property
    def whole(self) -> bool:
        return bool(self.shots) and self.shots[-1][0][0x02] == 0x30 and self.shots[-1][1] == self.window.lines * self.window.line_bytes

    @property
    def window(self) -> m.Window:
        r = self.shots[-1][0]
        feed = [regs for op, regs in self.starts if regs[0x02] == 0x18][-1]
        n = lambda regs, *a: int.from_bytes(bytes(regs[x] for x in a), "big")  # noqa: E731
        return m.Window(n(r, 0x2C, 0x2D) * 6, n(r, 0x83, 0x84), n(r, 0x86, 0x87), n(feed, 0x3D, 0x3E, 0x3F), n(r, 0x25, 0x26, 0x27))

    @property
    def infrared(self) -> bool:
        return bool(self.shots[-1][0][0x37] & 0x04)

    @property
    def exposure(self) -> int:
        r = self.shots[-1][0]
        return int.from_bytes(bytes((r[0x7D], r[0x7E], r[0x7F])), "big") // m.LINE_PERIOD


def scans(path: Path, images: bool = False) -> list[Scan]:
    out, bulk, regs = [], Path(str(path) + ".bulk"), {}
    raw = bulk.open("rb") if bulk.exists() else None
    for text in path.read_text(errors="replace").splitlines():
        got = LINE.match(text)
        if not got:
            continue
        f = dict(re.findall(r"(\w+)=(\S*)", got[4]))
        if got[2] == "CTL" and got[3] == "OUT" and f["rt"] == "40":
            value, index, data = int(f["val"], 16), int(f["idx"], 16), bytes.fromhex(f["data"])
            if value == 0x83:
                if data == FIRST:
                    out.append(Scan())
                    out[-1].starts = []
                regs.update(zip(data[::2], data[1::2]))
                if data == START.data and out:
                    out[-1].starts.append((len(out[-1].ops), dict(regs)))
            if out:
                out[-1].ops.append((value, index, data))
        elif got[2] == "BULK" and f["pipe"] == "2" and out:
            raw.seek(int(f["off"])) if raw else None
            data = raw.read(int(f["len"])) if raw else b""
            out[-1].ops.append(("bulk", data))
        elif got[2] == "BULK" and got[3] == "IN" and f["pipe"] == "1" and out and int(f["len"]):
            scan = out[-1]
            if not scan.shots or scan.shots[-1][2] != len(scan.starts):
                scan.shots.append([dict(regs), 0, len(scan.starts), bytearray()])
            scan.shots[-1][1] += int(f["len"])
            if images and raw and regs[0x02] != 0x30:
                raw.seek(int(f["off"]))
                scan.shots[-1][3] += raw.read(int(f["len"]))
    if raw:
        raw.close()
    return out


def joined(ops) -> list:
    """Transfers with the bulk payloads of one upload put together, and reg 0x37 without bits 6 and 7."""
    out = []
    for op in ops:
        if op[0] == "bulk":
            if out and out[-1][0] == "bulk":
                out[-1] = ("bulk", out[-1][1] + op[1])
            else:
                out.append(op)
        elif op[0] == 0x83 and op[2][0] == 0x37 and len(op[2]) == 2:
            out.append((op[0], op[1], bytes([0x37, op[2][1] & 0x3F])))
        else:
            out.append(tuple(op))
    return out


def ours(ops) -> list:
    out = []
    for op in ops:
        if isinstance(op, Bulk):
            out.append(("bulk", op.data))
        elif hasattr(op, "value"):
            out.append((op.value, op.index, bytes(op.data)))
    return out


def measured(scan: Scan) -> m.Calibration:
    """The values the program worked out, taken from what it wrote."""
    codes = {a: [] for a in range(8)}
    tables, last = [], None
    for op in scan.ops:
        if op[0] == 0x83 and op[2][0] == 0x51:
            codes[op[2][1]].append(op[2][3] << 8 | op[2][5])
        elif op[0] == 0x82 and int.from_bytes(op[2][:4], "little") == shading.ADDRESS:
            tables.append(b"")
        elif op[0] == "bulk" and last == shading.ADDRESS:
            tables[-1] += op[1]
        if op[0] == 0x82:
            last = int.from_bytes(op[2][:4], "little")
    gain, offset = ([tuple(codes[a][i] for a in regs) for i in range(len(codes[regs[0]]))] for regs in ((2, 3, 4), (5, 6, 7)))
    # gains: rest, zero, zero, code (, pass); offsets: rest, 80, ff, pre, 80, ff, zeroed (, dark), white
    return m.Calibration(offset[3], gain[3], offset[6], None if scan.infrared else offset[7], offset[-1],
                         None if scan.infrared else gain[4], tables[0], tables[1])


def pixels(data) -> list:
    return list(struct.iter_unpack("<HHH", data))


class NoScanner(unittest.TestCase):
    def test_the_transport_does_not_open_one(self):
        self.assertNotIn(m.PRODUCT_ID, models.MODELS)

    def test_windows(self):
        for window in (m.PREVIEW, m.FRAME_3600):
            m.check(window)
        for wrong in (m.PREVIEW._replace(dpi=900), m.PREVIEW._replace(first=0), m.PREVIEW._replace(last=20000),
                      m.PREVIEW._replace(feed=0), m.PREVIEW._replace(lines=2000), m.PREVIEW._replace(lines=0)):
            with self.assertRaises(ValueError):
                m.check(wrong)
        with self.assertRaises(ValueError):
            m.check(m.PREVIEW, 9)

    def test_tables(self):
        self.assertEqual(m.FAST_TABLE[:4], (5854, 1755, 1344, 1150))
        self.assertEqual((*m.REFERENCE_TABLE[:3], m.REFERENCE_TABLE[-1]), (8116, 4863, 4006, 1041))
        self.assertEqual(m.scan_table(m.FRAME_3600)[:3], (3516, 3500, 3500))

    def test_eighth_steps(self):
        """The same speed of the carriage from steps of half the size, and nothing else of the pass is changed."""
        for window, exposure in ((m.FRAME_3600, 3.7), (m.FRAME_3600, 2), (m.FRAME_7200, 2)):
            as_is, fine = m.scan_table(window, exposure), m.scan_table(window, exposure, fine=True)
            self.assertAlmostEqual(as_is[-1] / fine[-1], 2, delta=0.001)
            self.assertEqual(tuple(fine), tuple(sorted(fine, reverse=True)))
            plain, small = m.image_pass(window, exposure), m.image_pass(window, exposure, fine=True)
            writes = [op for op in small if op not in plain and op[0] != "bulk"]
            self.assertIn(m._w(m.FINE_STEPS), writes)
            self.assertEqual(len(small), len(plain) + 1)
        self.assertEqual([m.fine_allowed(e) for e in (1, 1.7, 2, 3.7)], [False, False, True, True])
        self.assertFalse(m.fine_allowed(3.7, m.OF8300I))


@recorded
class MatchesTheRecordings(unittest.TestCase):
    def test_every_whole_scan(self):
        seen = set()
        for path in LOGS:
            if not Path(str(path) + ".bulk").exists():  # the measured levels are in the image data (recordings/ has none)
                continue
            for n, scan in enumerate(s for s in scans(path) if s.shots and s.starts and s.shots[-1][0][0x02] == 0x30 and s.whole):
                with self.subTest(path.name, scan=n):
                    built = ours(m.scan(scan.window, measured(scan), scan.exposure, scan.infrared))
                    built = joined(built)[2:]  # the recording is cut at the set-up table, after the two end-access writes
                    theirs = joined(scan.ops)[: len(built)]
                    for i, (a, b) in enumerate(zip(built, theirs)):
                        self.assertEqual(a, b, f"transfer {i}")
                    self.assertEqual(len(built), len(theirs))
                seen.add((scan.window.dpi, scan.exposure, scan.infrared))
        if not seen:
            self.skipTest("the 8200i owner's bulk data is not here")
        self.assertLessEqual({(d, 1, False) for d in m.DPIS} | {(600, 1, True), (3600, 1, True), (1200, 2, False), (3600, 2, False)}, seen)

    def test_a_cancelled_scan(self):
        (path,) = [p for p in LOGS if p.name.endswith("-cancel.log")]
        scan = scans(path)[-1]
        end = joined(ours(m.pass_end(stopped=True)))
        at = [op[0] for op in scan.ops].index(0x8D)
        self.assertEqual(joined(scan.ops)[-len(joined(scan.ops[at:])):][: len(end)], end)

    def test_codes_and_tables_from_the_image_data(self):
        checked = 0
        for path in LOGS:
            if not Path(str(path) + ".bulk").exists():
                continue
            for n, scan in enumerate(s for s in scans(path, images=True) if len(s.shots) == 8):
                cal, data = measured(scan), [shot[3] for shot in scan.shots]
                raw = lambda codes: [afe.offset_register(c) for c in codes]  # noqa: E731
                with self.subTest(path.name, scan=n):
                    offsets, _ = m.zero_offsets(pixels(data[0]), pixels(data[1]))
                    self.assertEqual(tuple(raw(offsets)), cal.pre_offsets)
                    self.assertEqual(tuple(m.gain_codes(pixels(data[2]))), cal.gains)
                    offsets, spans = m.zero_offsets(pixels(data[3]), pixels(data[4]))
                    self.assertEqual(tuple(raw(offsets)), cal.offsets)
                    if scan.infrared:
                        self.assertEqual(tuple(raw(m.infrared_offsets(offsets, spans))), cal.white_offsets)
                    else:
                        dark, white = m.film_offsets(offsets, spans)
                        self.assertEqual((tuple(raw(dark)), tuple(raw(white))), (cal.dark_offsets, cal.white_offsets))
                        self.assertEqual(tuple(m.film_gains(cal.gains)), cal.pass_gains)
                    if scan.window.dpi > 1200:
                        continue  # the same rule on more data
                    size = scan.window.pixels * 3
                    levels = [shading.level([struct.unpack_from(f"<{size}H", block, i * size * 2) for i in range(128)]) for block in data[5:7]]
                    theirs = [d for d, _ in shading.unpack(cal.dark_table)]  # smoothed along the line
                    for c in range(3):
                        self.assertAlmostEqual(sum(levels[0][c::3]) / scan.window.pixels, sum(theirs[c::3]) / scan.window.pixels, delta=20)
                    self.assertEqual(shading.unpack(cal.dark_table), m.dark_entries(theirs))
                    self.assertEqual(m.final_entries(theirs, levels[1], scan.infrared), shading.unpack(cal.final_table))
                checked += 1
        if not checked:
            self.skipTest("the image data of the recordings is not unpacked")


if __name__ == "__main__":
    unittest.main()
