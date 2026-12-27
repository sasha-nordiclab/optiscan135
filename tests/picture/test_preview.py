"""optiscan/film/preview.py on made-up numbers: the tone table, the PNG it writes (signature, chunk checksums, size, the
refusal of rows that do not fill it) and the picture of a tiny synthetic pass. No scanner."""

import struct
import tempfile
import unittest
import zlib
from array import array
from pathlib import Path

from optiscan.film import frames, preview

W = frames.WIDTH


def chunks(data: bytes) -> list:
    """(kind, body) of every chunk of a PNG, the checksum of each one checked."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    out, at = [], 8
    while at < len(data):
        (size,) = struct.unpack(">L", data[at : at + 4])
        kind, body = data[at + 4 : at + 8], data[at + 8 : at + 8 + size]
        (crc,) = struct.unpack(">L", data[at + 8 + size : at + 12 + size])
        assert crc == zlib.crc32(kind + body), kind
        out.append((kind, body))
        at += 12 + size
    return out


def flat(levels, lines=40):
    """Samples of `lines` lines (all W pixels of each) with the level of each colour constant."""
    samples = array("H", [0]) * (lines * W * 3)
    for c, level in enumerate(levels):
        samples[c::3] = array("H", [level]) * (lines * W)
    return frames.words(samples.tobytes())


class Table(unittest.TestCase):
    def test_monotonic_and_pinned_at_the_ends(self):
        t = preview.table(48000, 3000)
        self.assertEqual(len(t), 65536)
        self.assertTrue(all(t[v] >= t[v + 1] for v in range(1, 65535)))   # darker film, brighter picture
        self.assertEqual((t[0], t[1], t[48000], t[65535], t[3000], t[2999]), (255, 255, 0, 0, 255, 255))

    def test_the_middle_follows_the_curve(self):
        base, dense = 40000, 1000
        t = preview.table(base, dense)
        v = round((base * dense) ** 0.5)       # halfway in density
        self.assertEqual(t[v], round(255 * 0.5 ** preview.CURVE))

    def test_degenerate_ends_do_not_divide_by_zero(self):
        for base, dense in ((1000, 1000), (1, 1), (0, 0), (500, 4000)):   # no span, tiny, none, dense above the base
            t = preview.table(base, dense)
            self.assertEqual(len(t), 65536, (base, dense))
            self.assertTrue(all(0 <= x <= 255 for x in t))


class Png(unittest.TestCase):
    def test_signature_chunks_checksums_and_size(self):
        rows = [bytes([y * 10 + x for x in range(12)]) for y in range(3)]
        data = preview.png(4, 3, rows)
        found = chunks(data)
        self.assertEqual([k for k, _ in found], [b"IHDR", b"IDAT", b"IEND"])
        self.assertEqual(struct.unpack(">LLBBBBB", found[0][1]), (4, 3, 8, 2, 0, 0, 0))
        raw = zlib.decompress(found[1][1])
        self.assertEqual(len(raw), 3 * (4 * 3 + 1))
        self.assertEqual(raw, b"".join(b"\x00" + r for r in rows))   # every row with filter byte 0
        self.assertEqual(found[2][1], b"")

    def test_rows_may_be_any_kind_of_bytes(self):
        data = preview.png(2, 2, [bytearray(6), memoryview(bytes(range(6)))])
        self.assertEqual(zlib.decompress(chunks(data)[1][1]), b"\x00" + bytes(6) + b"\x00" + bytes(range(6)))

    def test_rows_that_do_not_fill_the_picture(self):
        row = bytes(6)
        for width, height, rows in ((2, 3, [row, row]), (2, 1, [row, row]), (3, 1, [row]), (2, 0, [row])):
            with self.subTest(width=width, height=height, rows=len(rows)):
                with self.assertRaises(ValueError):
                    preview.png(width, height, rows)

    def test_no_picture_at_all(self):
        # what the code does: zero rows of zero width are a PNG of no pixels, written without complaint
        self.assertEqual(chunks(preview.png(0, 0, []))[0][0], b"IHDR")


class Picture(unittest.TestCase):
    """Two frames of 8 lines and 24 pixels across at 300 dpi (12 pixels across make one pixel of the picture:
    two rows), each of one level in every colour."""

    def result(self, dpi=300, **extra):
        found = [{"lines": (4, 12), "pixels": (900, 924), "dense": (10000, 8000, 6000)},
                 {"lines": (14, 22), "pixels": (900, 924), "dense": (20000, 4000, 12000)}]
        return {"dpi": dpi, "frames": found, "base": (40000, 30000, 20000), **extra}

    def test_the_frames_side_by_side_turned_with_one_table_each_colour(self):
        s = flat((40000, 30000, 20000))      # the film base everywhere
        width, height, rows = preview.picture(s, self.result())
        self.assertEqual((width, height, len(rows)), (8 + preview.GAP + 8, 2, 2))
        for row in rows:
            self.assertEqual(len(row), width * 3)
            self.assertEqual(bytes(row[: 8 * 3]), bytes(8 * 3))                          # base: black
            self.assertEqual(bytes(row[8 * 3 : (8 + preview.GAP) * 3]), bytes([40]) * (preview.GAP * 3))
            self.assertEqual(bytes(row[-8 * 3 :]), bytes(8 * 3))

    def test_the_densest_place_of_the_strip_is_white_in_each_colour(self):
        # the dense levels are the lowest of the frames: (10000, 4000, 6000)
        s = flat((10000, 4000, 6000))
        width, _, rows = preview.picture(s, self.result())
        self.assertEqual(bytes(rows[0][:3]), b"\xff\xff\xff")
        self.assertEqual(bytes(rows[1][-3:]), b"\xff\xff\xff")

    def test_the_height_is_that_of_the_shortest_frame(self):
        r = self.result()
        r["frames"][1] = {**r["frames"][1], "pixels": (900, 912)}    # one row only
        _, height, rows = preview.picture(flat((30000, 20000, 10000)), r)
        self.assertEqual((height, len(rows)), (1, 1))

    def test_a_pass_of_more_than_600_dpi(self):
        with self.assertRaises(ValueError) as raised:
            preview.picture(flat((1, 1, 1)), self.result(dpi=preview.MOST_DPI + 1))
        self.assertIn("600", str(raised.exception))

    def test_no_frames(self):
        # what the code does: min() of nothing
        with self.assertRaises(ValueError):
            preview.picture(flat((1, 1, 1)), self.result(frames=[]))

    def test_write_makes_a_png_of_the_picture(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "preview.png"
            preview.write(path, flat((40000, 30000, 20000)), self.result())
            found = chunks(path.read_bytes())
        self.assertEqual(struct.unpack(">LL", found[0][1][:8]), (22, 2))


if __name__ == "__main__":
    unittest.main()
