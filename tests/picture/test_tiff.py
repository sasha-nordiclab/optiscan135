"""optiscan/core/tiff.py: the header parsed back (the directory, strip offsets and byte counts, resolution, an ICC
profile of odd or even length) and the files `write` makes, with the errors it raises. No scanner."""

import struct
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree

import numpy as np

from optiscan.core import dng, tiff

TYPE_SIZE = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 7: 1, 10: 8, 11: 4}


def parse(data: bytes) -> dict:
    """{tag: (type, count, value)} of the first directory; the values that do not fit the entry are read where
    the entry points (a rational as (numerator, denominator))."""
    order, magic, first = struct.unpack("<2sHL", data[:8])
    assert (order, magic) == (b"II", 42)
    return parse_at(data, first)


def parse_at(data: bytes, first: int) -> dict:
    (n,) = struct.unpack("<H", data[first : first + 2])
    tags, at = {}, first + 2
    for _ in range(n):
        tag, kind, count = struct.unpack("<HHL", data[at : at + 8])
        raw = data[at + 8 : at + 12]
        size = TYPE_SIZE[kind] * count
        where = struct.unpack("<L", raw)[0] if size > 4 else None
        body = data[where : where + size] if where is not None else raw[:size]
        if kind == 3:
            value = struct.unpack("<%dH" % count, body)
        elif kind in (5, 10):
            value = struct.unpack("<%dL" % (2 * count), body)
        elif kind == 11:
            value = struct.unpack("<%df" % count, body)
        elif kind in (1, 2):
            value = body
        elif kind == 7:
            value = (where, body)
        else:
            value = struct.unpack("<%dL" % count, body)
        tags[tag] = (kind, count, value)
        at += 12
    assert struct.unpack("<L", data[at : at + 4]) == (0,)    # one directory only
    return tags


class Header(unittest.TestCase):
    def test_a_directory_without_a_profile(self):
        w, h = 7, 5
        head = tiff.header(w, h, 3600)
        tags = parse(head)
        self.assertEqual(sorted(tags), [256, 257, 258, 259, 262, 273, 277, 278, 279, 282, 283, 284, 296])
        self.assertEqual(tags[256][2], (w,))
        self.assertEqual(tags[257][2], (h,))
        self.assertEqual(tags[258][2], (16, 16, 16))
        self.assertEqual((tags[259][2], tags[262][2], tags[277][2], tags[284][2], tags[296][2]), ((1,), (2,), (3,), (1,), (2,)))
        self.assertEqual(tags[278][2], (h,))
        self.assertEqual(tags[279][2], (w * h * 6,))                       # byte count of the one strip
        self.assertEqual(tags[273][2], (len(head),))                       # the strip starts where the header ends
        self.assertEqual((tags[282][2], tags[283][2]), ((3600, 1), (3600, 1)))
        self.assertEqual(len(head) % 2, 0)

    def test_a_different_resolution_down_the_picture(self):
        tags = parse(tiff.header(4, 4, 3600, 1800))
        self.assertEqual((tags[282][2], tags[283][2]), ((3600, 1), (1800, 1)))
        self.assertEqual(parse(tiff.header(4, 4, 3600, None))[283][2], (3600, 1))
        # what the code does: a resolution of 0 down is "not given" (falsy), so it is the one across
        self.assertEqual(parse(tiff.header(4, 4, 3600, 0))[283][2], (3600, 1))

    def test_with_a_profile_of_even_and_of_odd_length(self):
        for size in (10, 11, 128, 129):   # (a profile is 128 bytes or more; one of up to 4 would have to sit in the entry itself, which the code does not do)
            with self.subTest(size=size):
                icc = bytes(range(1, size + 1))
                head = tiff.header(3, 2, 300, icc=icc)
                tags = parse(head)
                kind, count, (where, body) = tags[tiff.ICC_PROFILE]
                self.assertEqual((kind, count, body), (7, size, icc))
                self.assertEqual(head[where : where + size], icc)
                self.assertEqual(tags[273][2], (len(head),))
                self.assertEqual(tags[273][2][0] % 2, 0)                  # the pixels start on an even byte
                self.assertEqual(len(head), where + size + size % 2)       # at most one byte of padding

    def test_the_entries_stay_in_order_of_tag(self):
        data = tiff.header(2, 2, 100, icc=b"abc")
        first = struct.unpack("<L", data[4:8])[0]
        n = struct.unpack("<H", data[first : first + 2])[0]
        tags = [struct.unpack("<H", data[first + 2 + 12 * i : first + 4 + 12 * i])[0] for i in range(n)]
        self.assertEqual(tags, sorted(tags))                              # a TIFF requires it

    def test_the_words_of_the_maker(self):
        for icc in (None, b"abcde"):
            head = tiff.header(3, 2, 300, icc=icc, made={**tiff.made_by("OpticFilm 135i"), 0x0132: "x"})
            tags = parse(head)
            self.assertEqual([tags[t][2] for t in (0x010F, 0x0110, 0x0131, 0x0132)], [b"Plustek\0", b"OpticFilm 135i\0", b"NordicLab OptiScan 135\0", b"x\0\0\0\0"])
            self.assertEqual((tags[273][2], len(head) % 2, list(tags)), ((len(head),), 0, sorted(tags)))
            if icc:
                self.assertEqual(tags[tiff.ICC_PROFILE][2][1], icc)
        self.assertEqual(list(tiff.made_by(None)), [0x0131])

    def test_an_empty_profile_is_no_profile(self):
        self.assertEqual(tiff.header(2, 2, 100, icc=b""), tiff.header(2, 2, 100))

    def test_a_picture_of_more_than_4_gib_does_not_fit_a_long(self):
        # the byte count is an unsigned 32-bit number
        with self.assertRaisesRegex(ValueError, "4 GB"):
            tiff.header(30000, 30000, 100)    # 5.4e9 bytes


class Write(unittest.TestCase):
    def written(self, width, height, rows, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.tif"
            tiff.write(path, width, height, rows, 3600, **kw)
            return path.read_bytes()

    def test_the_strip_is_the_rows_as_given(self):
        rows = [bytes([y] * 12) for y in (1, 2, 3)]
        data = self.written(2, 3, iter(rows))                             # any iterable of rows
        tags = parse(data)
        (offset,), (count,) = tags[273][2], tags[279][2]
        self.assertEqual(data[offset:], b"".join(rows))
        self.assertEqual(len(data) - offset, count)

    def test_the_strip_with_a_profile_of_odd_length(self):
        rows = [bytes(range(6))] * 2
        data = self.written(1, 2, rows, icc=b"profile")
        tags = parse(data)
        (offset,) = tags[273][2]
        self.assertEqual(offset % 2, 0)
        self.assertEqual(data[offset:], b"".join(rows))
        self.assertEqual(tags[tiff.ICC_PROFILE][2][1], b"profile")

    def test_a_row_of_the_wrong_length(self):
        for bad in (b"\x00" * 11, b"\x00" * 13, b""):
            with self.subTest(len=len(bad)):
                with self.assertRaises(ValueError) as raised:
                    self.written(2, 2, [bytes(12), bad])
                self.assertIn("row 1", str(raised.exception))

    def test_too_few_and_too_many_rows(self):
        with self.assertRaises(ValueError) as raised:
            self.written(2, 3, [bytes(12)] * 2)
        self.assertIn("2 rows written, not 3", str(raised.exception))
        # what the code does: the surplus rows are written to the file before the count is looked at
        with self.assertRaises(ValueError) as raised:
            self.written(2, 1, [bytes(12)] * 3)
        self.assertIn("3 rows written, not 1", str(raised.exception))

    def test_a_file_that_was_not_finished_leaves_the_one_before(self):
        """A disk that is full, or an export stopped, half way: no half of a picture under the picture's name."""
        def stopped():
            yield bytes(12)
            raise OSError(28, "No space left on device")

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "frame-1.tif"
            with self.assertRaises(OSError):
                tiff.write(path, 2, 2, stopped(), 3600)
            self.assertEqual(list(Path(folder).iterdir()), [])
            tiff.write(path, 2, 2, [bytes(12)] * 2, 3600)
            whole = path.read_bytes()
            with self.assertRaises(OSError):
                tiff.write(path, 2, 2, stopped(), 3600)
            with self.assertRaises(OSError):
                dng.write(path, 2, 2, stopped(), 3600, (1, 1, bytes(3)))
            self.assertEqual((path.read_bytes(), len(list(Path(folder).iterdir()))), (whole, 1))


class TheFilm(unittest.TestCase):
    """The name of the film in a DNG: ImageDescription, dc:description, and UserComment of the EXIF directory."""

    def said(self, film, notes='{"a": 1}'):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "a.dng"
            dng.write(path, 2, 2, [bytes(range(12))] * 2, 3600, (1, 1, b"rgb"), notes, film=film)
            data, kept = path.read_bytes(), dng.read_notes(path)
        whole = parse_at(data, struct.unpack("<L", data[4:8])[0])
        raw = parse_at(data, whole[330][2][0])
        self.assertEqual(data[whole[273][2][0]:][:3], b"rgb")  # the pictures are where the directories say
        self.assertEqual(data[raw[273][2][0]:], bytes(range(12)) * 2)
        self.assertEqual(kept, notes or None)
        return data, whole

    def test_it_is_said_in_the_three_places(self):
        for film, comment in (("Kodak Gold <200> & more", b"ASCII\0\0\0" + b"Film: Kodak Gold <200> & more"),
                              ("Свема 64", b"UNICODE\0" + "Film: Свема 64".encode("utf-16-le"))):
            for notes in ('{"a": 1}', ""):
                data, whole = self.said(film, notes)
                self.assertEqual(whole[270][2], film.encode() + b"\0")
                exif = parse_at(data, whole[34665][2][0])
                self.assertEqual((exif[0x9000][2][1], exif[0x9286][2][1]), (b"0230", comment))
                packet = bytes(whole[700][2])
                (said,) = [e.text for e in ElementTree.fromstring(packet).iter("{http://purl.org/dc/elements/1.1/}description") for e in e.iter() if (e.text or "").strip()]
                self.assertEqual((said, dng.settings_in(packet)), (film, notes or None))

    def test_a_developed_picture_brings_a_profile_that_leaves_it_as_it_is(self):
        """What Lightroom needs to show the samples as they are (seen in Camera Raw on 2026-12-31): their colours, no curve, no black point, no sharpening."""
        from optiscan.picture import colour

        with tempfile.TemporaryDirectory() as folder:
            files = []
            for developed in (True, False):
                path = Path(folder) / "a.dng"
                dng.write(path, 2, 2, [bytes(range(12))] * 2, 3600, (1, 1, b"rgb"), "", developed=developed)
                files.append(path.read_bytes())
        one, scan = (parse_at(data, struct.unpack("<L", data[4:8])[0]) for data in files)
        self.assertEqual(one[50940][2], (0.0, 0.0, 1.0, 1.0))
        self.assertEqual((one[50936][2], one[50934][2]), (b"OptiScan\0",) * 2)
        packet = bytes(one[700][2]).decode()
        for words in ('crs:CameraProfile="OptiScan"', 'crs:Sharpness="0"', 'crs:ColorNoiseReduction="0"', 'crs:AlreadyApplied="False"'):
            self.assertIn(words, packet)
        ElementTree.fromstring(packet)
        self.assertFalse({700, 50936, 50940, 50964, 51110} & set(scan))  # the scan as it is says nothing of a look
        np.testing.assert_allclose(np.reshape(dng.XYZ_FROM_PROPHOTO, (3, 3)), colour.PROPHOTO_TO_XYZ50, atol=1e-6)
        np.testing.assert_allclose(np.reshape(dng.PROPHOTO_FROM_XYZ, (3, 3)), np.linalg.inv(colour.PROPHOTO_TO_XYZ50), atol=1e-6)

    def test_without_one_the_file_has_none_of_them(self):
        data, whole = self.said("")
        self.assertFalse({270, 34665} & set(whole))
        self.assertNotIn(b"purl.org", data)


if __name__ == "__main__":
    unittest.main()
