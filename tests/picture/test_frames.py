"""Frame cutting and the TIFF writer, on made-up data (no recording needed)."""

import struct
import tempfile
import unittest
from array import array
from pathlib import Path

from optiscan.core import tiff
from optiscan.film import frames

W = frames.WIDTH


def made_up(lines: int) -> memoryview:
    """Sample value = line * 100 + colour for pixel 7, pixel number elsewhere."""
    data = array("H", bytes(lines * W * 6))
    for line in range(lines):
        for p in range(W):
            base = (line * W + p) * 3
            data[base : base + 3] = array("H", [p % 60000] * 3)
        base = (line * W + 7) * 3
        data[base : base + 3] = array("H", [line * 100, line * 100 + 1, line * 100 + 2])
    return frames.words(data.tobytes())


class Rows(unittest.TestCase):
    def test_picture_is_the_pass_turned_with_colours_on_one_line(self):
        s = made_up(30)
        self.assertEqual(frames.line_count(s), 30)
        got = [struct.unpack("<12H", r) for r in frames.rows(s, 2, 6, 6, 9)]
        self.assertEqual(len(got), 3)                 # pixels 6, 7, 8
        self.assertEqual(got[0], (6,) * 12)
        self.assertEqual(got[2], (8,) * 12)
        # pixel 7, lines 2..5: red from 24 lines on, green from 12, blue from the line itself
        self.assertEqual(got[1], (2600, 1401, 202, 2700, 1501, 302, 2800, 1601, 402, 2900, 1701, 502))

    def test_mirrored_picture_has_the_rows_in_the_opposite_order(self):
        s = made_up(30)
        plain = list(frames.rows(s, 2, 6, 6, 9))
        self.assertEqual(list(frames.rows(s, 2, 6, 6, 9, mirror=True)), plain[::-1])
        low = list(frames.rows(s, 2, 4, 12, 36, 300))
        self.assertEqual(list(frames.rows(s, 2, 4, 12, 36, 300, mirror=True)), low[::-1])


class LowerResolution(unittest.TestCase):
    def test_resolution_is_told_from_the_line_count(self):
        self.assertEqual(frames.dpi_of(array("H", bytes(3019 * W * 6))), 300)
        self.assertEqual(frames.dpi_of(array("H", bytes(1000 * W * 6))), 3600)

    def test_colour_rows_lie_closer_and_pixels_are_averaged(self):
        self.assertEqual(frames.shift(300), (2, 1, 0))
        self.assertEqual(frames.shift(1800), (12, 6, 0))
        s = made_up(8)
        got = [struct.unpack("<6H", r) for r in frames.rows(s, 2, 4, 12, 36, 300)]
        self.assertEqual(len(got), 2)                       # 24 pixels across make two rows
        self.assertEqual(got[0], (17,) * 6)                 # pixels 12..23 average to 17
        got = [struct.unpack("<6H", r) for r in frames.rows(s, 2, 4, 0, 12, 300)]
        # pixel 7 holds line * 100 + colour, the other eleven their number: red from 2 lines on, green from 1
        rest = sum(range(12)) - 7
        self.assertEqual(got[0], tuple((rest + v) // 12 for v in (400, 301, 202, 500, 401, 302)))

    def test_windows_are_looked_for_at_their_scaled_places(self):
        lines = 3019
        data = array("H", [620]) * (lines * W * 3)
        lit = [(288, 714), (736, 1161), (1184, 1609), (1632, 2056), (2080, 2503), (2526, 2950)]
        a, b = frames.ACROSS
        for first, last in lit:
            for line in range(first + 1, last + 1):  # green lags one line
                data[(line * W + a) * 3 + 1 : (line * W + b) * 3 + 1 : 3] = array("H", [9000]) * (b - a)
        found = frames.find_windows(frames.words(data.tobytes()), 300)
        self.assertEqual([w[:2] for w in found], lit)
        self.assertEqual({w[2:] for w in found}, {frames.ACROSS})


def doubled(samples) -> memoryview:
    """The pass with every pixel repeated across: what a pass of 10368 pixels
    a line would hold if the sensor saw the same in both."""
    out = array("H", bytes(frames.line_count(samples) * 2 * W * 6))
    for line in range(frames.line_count(samples)):
        for c in range(3):
            one = array("H", samples[line * W * 3 + c : (line + 1) * W * 3 : 3].tobytes())
            for j in (0, 1):
                first = line * 2 * W * 3 + j * 3 + c
                out[first : first + 6 * W - 5 : 6] = one
    return frames.words(out.tobytes(), 2 * W)


class WidePass(unittest.TestCase):
    def test_width_is_read_from_the_json_beside_the_pass(self):
        with tempfile.TemporaryDirectory() as d:
            raw = Path(d) / "pass.raw"
            self.assertEqual(frames.pass_width(raw), W)
            (Path(d) / "pass.json").write_text('{"line_pixels": 10368}')
            self.assertEqual(frames.pass_width(raw), 2 * W)
            (Path(d) / "pass.json").write_text("not json")
            self.assertEqual(frames.pass_width(raw), W)

    def test_pictures_have_square_pixels_at_the_lower_resolution(self):
        steps = frames.picture_steps
        self.assertEqual([steps(3600), steps(7200), steps(300)], [(1, 1), (1, 2), (12, 1)])
        self.assertEqual([steps(3600, 2 * W), steps(7200, 2 * W), steps(300, 2 * W)], [(2, 1), (1, 1), (24, 1)])

    def test_rows_of_pairs_equal_to_the_normal_pass_are_the_normal_rows(self):
        s = made_up(30)
        wide = doubled(s)
        self.assertEqual(frames.line_count(wide, 2 * W), 30)
        self.assertEqual(list(frames.rows(wide, 2, 6, 12, 18, width=2 * W)), list(frames.rows(s, 2, 6, 6, 9)))
        self.assertEqual(list(frames.rows(wide, 2, 6, 12, 18, mirror=True, width=2 * W)), list(frames.rows(s, 2, 6, 6, 9, mirror=True)))

    def test_windows_lie_at_twice_the_pixels(self):
        lines = 9000
        data = array("H", [620]) * (lines * W * 3)
        x0, x1 = frames.WINDOWS[0]
        a, b = frames.ACROSS
        for line in range(x0 + frames.SHIFT[1], x1 + frames.SHIFT[1]):
            data[(line * W + a) * 3 + 1 : (line * W + b) * 3 + 1 : 3] = array("H", [9000]) * (b - a)
        s = frames.words(data.tobytes())
        (first,) = frames.find_windows(s)
        (wide_first,) = frames.find_windows(doubled(s), width=2 * W)
        self.assertEqual(wide_first, (*first[:2], 2 * first[2], 2 * first[3]))


class Edges(unittest.TestCase):
    def level(self, lit):
        return lambda i: 9000 if i in lit else 620

    def test_edges_are_taken_from_the_data(self):
        self.assertEqual(frames._edges(self.level(range(1010, 1990)), 1000, 2000, 50), (1010, 1990))
        self.assertEqual(frames._edges(self.level(range(980, 2030)), 1000, 2000, 50), (980, 2030))

    def test_an_edge_that_is_not_found_keeps_its_place(self):
        self.assertEqual(frames._edges(self.level(()), 1000, 2000, 50), (1000, 2000))           # dark film
        self.assertEqual(frames._edges(self.level(range(0, 3000)), 1000, 2000, 50), (1000, 2000))  # no bars seen
        self.assertEqual(frames._edges(self.level(range(1010, 3000)), 1000, 2000, 50), (1010, 2000))


class Tiff(unittest.TestCase):
    def test_file_layout(self):
        rows = [struct.pack("<6H", 1, 2, 3, 4, 5, 6), struct.pack("<6H", 7, 8, 9, 10, 11, 12)]
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "t.tif"
            tiff.write(path, 2, 2, rows, 3600)
            data = path.read_bytes()
            with self.assertRaises(ValueError):
                tiff.write(path, 2, 3, rows, 3600)
            with self.assertRaises(ValueError):
                tiff.write(path, 3, 2, rows, 3600)
        order, magic, at = struct.unpack_from("<2sHL", data)
        self.assertEqual((order, magic, at), (b"II", 42, 8))
        (count,) = struct.unpack_from("<H", data, at)
        tags = {}
        for i in range(count):
            tag, kind, n, value = struct.unpack_from("<HHLL", data, at + 2 + 12 * i)
            tags[tag] = (kind, n, value & 0xFFFF if kind == 3 and n == 1 else value)
        self.assertEqual(list(tags), sorted(tags))  # TIFF wants them in order
        self.assertEqual([tags[t][2] for t in (256, 257, 259, 262, 277, 278, 279, 284, 296)], [2, 2, 1, 2, 3, 2, 24, 1, 2])
        self.assertEqual(struct.unpack_from("<3H", data, tags[258][2]), (16, 16, 16))
        self.assertEqual(struct.unpack_from("<2L", data, tags[282][2]), (3600, 1))
        self.assertEqual(struct.unpack_from("<2L", data, tags[283][2]), (3600, 1))
        self.assertEqual(data[tags[273][2] :], b"".join(rows))
        self.assertEqual(struct.unpack_from("<L", data, at + 2 + 12 * count), (0,))


class StripEdges(unittest.TestCase):
    def test_a_strip_of_too_few_lines_is_refused(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ValueError):
                frames.save_strip(made_up(2), Path(directory), report=lambda text: None)


if __name__ == "__main__":
    unittest.main()
