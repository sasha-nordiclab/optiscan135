"""TIFF Pack (optiscan/core/tiffpack.py): what is written is read back bit for bit, any program sees the finished picture first,
and a file that is no pack, of another layout or damaged is refused with words."""

import struct
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from optiscan.core import dng, tiffpack

NOTES = {"frame": 6, "settings": {"exposure": -0.5, "words": 'a < b & "c" ü'}}


def plane(a, about="", dpi=(300, 400)):
    a = np.asarray(a)
    channels = a.shape[2] if a.ndim == 3 else 1
    return tiffpack.Plane(a.shape[1], a.shape[0], channels, a.dtype.itemsize * 8, (row.tobytes() for row in a), dpi, about)


def array(stored):
    kind = {8: "u1", 16: "<u2", 32: "<f4"}[stored.bits]
    shape = (stored.height, stored.width, stored.channels) if stored.channels > 1 else (stored.height, stored.width)
    return np.frombuffer(b"".join(stored.rows()), kind).reshape(shape)


class Bed(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.path = self.dir / "a.tif"
        rng = np.random.default_rng(1)
        self.picture = rng.integers(0, 65536, (131, 77, 3), dtype="<u2")
        self.data = rng.integers(0, 65536, (200, 93, 3), dtype="<u2")
        self.infrared = np.broadcast_to(np.array([0, 65535, 1, 65534, 32768, 32767, 0], "<u2"), (64, 7)).copy()  # every carry of a lane
        self.dust = (rng.random((65, 1)) > 0.5).astype(np.uint8) * 255  # one pixel wide, one row more than a strip
        self.streaks = rng.random((1, 93, 3)).astype("<f4")
        self.streaks[0, 5] = np.nan

    def write(self, inside=("data", "infrared", "dust", "streaks"), notes=NOTES, **more):
        tiffpack.write(self.path, plane(self.picture, "finished"), {name: plane(getattr(self, name), name) for name in inside}, notes, **more)
        return self.path.read_bytes()


class ThereAndBack(Bed):
    def test_every_image_comes_back_as_it_was(self):
        self.write()
        pack = tiffpack.read(self.path)
        self.assertEqual(list(pack.inside), ["data", "infrared", "dust", "streaks"])
        self.assertEqual({k: pack.notes[k] for k in NOTES}, NOTES)
        self.assertEqual((pack.notes["tiff_pack"], pack.notes["inside"]), (tiffpack.LAYOUT, list(pack.inside)))
        self.assertEqual(array(pack.picture).tobytes(), self.picture.tobytes())
        for name, stored in pack.inside.items():
            self.assertEqual(array(stored).tobytes(), getattr(self, name).tobytes(), name)
            self.assertEqual(stored.about, name)

    def test_without_an_inner_image_the_others_keep_their_names(self):
        self.write(("data", "dust"))
        self.assertEqual({k: v.bits for k, v in tiffpack.read(self.path).inside.items()}, {"data": 16, "dust": 8})

    def test_other_programs_see_the_finished_picture(self):
        profile = b"not a real profile, only carried"
        self.write(icc=profile, made={271: "NordicLab"})
        self.assertTrue(np.array_equal(read_tiff_deflated(self.path), self.picture))
        with Image.open(self.path) as shown:
            self.assertEqual((shown.size, shown.n_frames), ((77, 131), 1))
            self.assertEqual((shown.info["icc_profile"], shown.tag_v2[271], shown.info["dpi"]), (profile, "NordicLab", (300, 400)))

    def test_no_image_is_marked_as_a_smaller_copy(self):
        raw = self.write()
        with open(self.path, "rb") as f:
            first = tiffpack._tags(f, struct.unpack_from("<L", raw, 4)[0], len(raw))
            for tags in (first, *(tiffpack._tags(f, at, len(raw)) for at in first[dng.SUB_IFDS])):
                self.assertEqual((tags[254], tags[259]), ([0], [tiffpack.DEFLATE]))

    def test_a_writing_that_fails_leaves_what_was_there(self):
        self.path.write_bytes(b"before")

        def stopped():
            yield self.data[0].tobytes()
            raise InterruptedError

        with self.assertRaises(InterruptedError):
            tiffpack.write(self.path, plane(self.picture), {"data": plane(self.data)._replace(rows=stopped())}, NOTES)
        with self.assertRaisesRegex(ValueError, "rows"):
            tiffpack.write(self.path, plane(self.picture)._replace(height=132), {}, NOTES)
        self.assertEqual([(p.name, p.read_bytes()) for p in self.dir.iterdir()], [("a.tif", b"before")])


def read_tiff_deflated(path):
    """The first image as another reader gives it: Pillow has no 16-bit colour, so its strips are undone with NumPy."""
    raw = path.read_bytes()
    with open(path, "rb") as f:
        tags = tiffpack._tags(f, struct.unpack_from("<L", raw, 4)[0], len(raw))
    words = b"".join(zlib.decompress(raw[at:at + n]) for at, n in zip(tags[273], tags[279]))
    return np.cumsum(np.frombuffer(words, "<u2").reshape(tags[257][0], tags[256][0], 3), axis=1, dtype="<u2")


class Refusals(Bed):
    def refused(self, words):
        with self.assertRaises(tiffpack.Refused) as caught:
            pack = tiffpack.read(self.path)
            for stored in (pack.picture, *pack.inside.values()):
                for _ in stored.rows():
                    pass
        self.assertIn(words, str(caught.exception))

    def test_a_layout_it_does_not_know(self):
        self.write(notes={**NOTES, "tiff_pack": 2})
        self.refused("has the layout 2, and this version of OptiScan knows only 1")

    def test_what_is_no_pack(self):
        self.path.write_bytes(b"\xff\xd8 a JPEG")
        self.refused("not a TIFF Pack")
        Image.new("RGB", (4, 4)).save(self.path, "TIFF")
        self.refused("not a TIFF Pack")
        self.path.write_bytes(b"")
        self.refused("not a TIFF Pack")

    def test_a_file_cut_short_or_changed(self):
        raw = self.write()
        self.path.write_bytes(raw[:len(raw) // 2])
        self.refused("damaged or cut short")
        self.path.write_bytes(raw[:40] + bytes(200) + raw[240:])  # in the first strip
        self.refused("damaged or cut short")

    def test_a_file_whose_inner_images_were_taken_out(self):
        raw = self.write()
        tag = struct.pack("<HH", dng.SUB_IFDS, 4)
        self.assertEqual(raw.count(tag), 1)
        self.path.write_bytes(raw.replace(tag, struct.pack("<HH", dng.SUB_IFDS + 1, 4)))
        self.refused("saved again by another program")

    def test_notes_that_are_no_notes(self):
        for packet in (b"<x", dng.xmp_packet("{not JSON"), b'<!DOCTYPE x [<!ENTITY a "a">]><x>&a;</x>'):
            with mock.patch.object(dng, "xmp_packet", return_value=packet):
                self.write()
            with self.assertRaises(tiffpack.Refused, msg=packet):
                tiffpack.read(self.path)


if __name__ == "__main__":
    unittest.main()
