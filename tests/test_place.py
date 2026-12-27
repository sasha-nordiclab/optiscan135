"""The passes of a frame put on each other to a fraction of a line and of a pixel, with the tilt, before they are joined
(tools/place.py).

    python -m unittest tests.test_place
"""
import contextlib
import io
import sys
import unittest
from unittest import mock
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).parent.parent / "tools"), str(Path(__file__).parent.parent)]
import merge  # noqa: E402
import place  # noqa: E402
from optiscan.picture import threads  # noqa: E402

W, H = 3072, 1700


def film(seed=1, h=H):
    """A picture with fine structure everywhere, smooth enough to be resampled: (h + 400, W + 40, 3) float."""
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(h + 400, W + 40))
    f = np.fft.fft2(a)
    fy, fx = np.meshgrid(np.fft.fftfreq(a.shape[0]), np.fft.fftfreq(a.shape[1]), indexing="ij")
    a = np.fft.ifft2(f * np.exp(-(fy ** 2 + fx ** 2) / (2 * 0.12 ** 2))).real
    a = 20000 + 4000 * a / a.std()
    return np.stack([a, a * 0.6, a * 0.3], axis=-1)


def seen(picture, dy, tilt, dx, h=H, wider=0.0):
    """The pass that sees `picture` moved by dy lines (one number, or one per line; and tilt lines per 1000 pixels) and dx
    pixels, `wider` by so many pixels per 1000, as uint16 of h lines."""
    m = [np.broadcast_to(np.asarray(v, float), h) for v in (200.0 + dy, tilt, 20.0 + dx, wider)]
    return np.clip(np.rint(place.warp(picture, m, h)[0]), 0, 65535).astype("<u2")


def left(got, ref, lines, pixels=(700, 2300)):
    """What is left between the two in that part, as a share of the structure of `ref`."""
    part = slice(*lines), slice(*pixels)
    return (got[part].astype(float) - ref[part]).std() / ref[part].std()


def joined(ref, other, exposures=(8, 8)):
    """(the frame, its entry, what the log said) of the two joined."""
    said = []
    recs = [{"number": n, "raw": raw, "exposure": e, "backward": False, "window": None, "width": W} for n, raw, e in zip((1, 2), (ref, other), exposures)]
    return (*merge.join_group(1, recs, log=said.append)[:2], said)


class Placing(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.picture = film()
        cls.ref = seen(cls.picture, 0, 0, 0)
        cls.other = seen(cls.picture, 127.4, 1.2, 4.6)

    def test_a_pass_far_off_and_turned_is_found_and_put_back(self):
        placed, valid, found = place.fine(self.ref, self.other)
        self.assertGreater(found["tiles_matching"], 0.9 * found["tiles"])
        self.assertLess(found["shift_lines"][0], -125)  # other[y + dy] ~ ref[y]: the other saw the picture 127 lines later
        inside = (slice(400, 1000), slice(700, 2300))
        left = (placed[inside] - self.ref[inside]).std() / self.ref[inside].std()
        self.assertLess(left, 0.05, "the pass put back differs from the reference by %.3f of its structure" % left)

    def test_the_join_uses_it_for_the_two_exposures_of_a_frame(self):
        recs = [{"number": 1, "raw": self.ref, "exposure": 8, "backward": False, "window": None, "width": W},
                {"number": 2, "raw": np.minimum(self.other.astype(np.uint32) * 2, 65535).astype("<u2"), "exposure": 16, "backward": False, "window": None, "width": W}]
        merged, entry, _ = merge.join_group(1, recs, log=lambda text: None)
        self.assertEqual([p.get("placed") for p in entry["passes"]], ["fine"])
        inside = (slice(400, 1000), slice(700, 2300))
        self.assertLess((merged[inside].astype(float) - self.ref[inside]).std() / self.ref[inside].std(), 0.05)

    def test_a_pass_further_off_than_a_tile_is_looked_for_is_found_as_a_whole_first(self):
        """At 7200 a 135's later passes lay 203 and 397 lines late: further than any tile is looked for."""
        h = 2600
        tall = film(seed=3, h=h)
        ref, late = seen(tall, -200, 0, 0, h), seen(tall, 197.4, 0.8, 3.2, h)  # the other saw the picture 397 lines later
        self.assertIn(place.whole(ref, late), (-397, -398))  # whole lines, where the strip of the blocks lies
        placed, valid, found = place.fine(ref, late)
        self.assertGreater(found["tiles_matching"], 0.9 * found["tiles"])
        self.assertTrue(-400 < found["shift_lines"][0] < found["shift_lines"][1] < -395, found["shift_lines"])
        inside = (slice(900, 1500), slice(700, 2300))
        self.assertLess((placed[inside] - ref[inside]).std() / ref[inside].std(), 0.05)

    def test_a_pass_not_found_as_a_whole_is_looked_for_as_widely_as_before(self):
        with mock.patch.object(place, "whole", return_value=None):
            found = place.fine(self.ref, self.other)[2]
        self.assertGreater(found["tiles_matching"], 0.9 * found["tiles"])

    def test_a_pass_turned_as_at_the_end_of_the_holders_way_keeps_its_tiles(self):
        """The last frame of a 135i, forward against backward: 9 lines per 1000 pixels, 27 lines from edge to edge."""
        turned = seen(self.picture, 127.4, 9.0, 4.6)
        placed, valid, found = place.fine(self.ref, turned)
        self.assertGreater(found["tiles_matching"], 0.8 * found["tiles"])
        self.assertGreater(found["shift_lines"][1] - found["shift_lines"][0], 12)  # across the tiles, 1500 pixels from the first to the last
        inside = (slice(400, 1000), slice(700, 2300))
        self.assertLess((placed[inside] - self.ref[inside]).std() / self.ref[inside].std(), 0.08)

    def test_tiles_that_found_something_else_are_left_out_of_their_row(self):
        x = np.arange(13) * 256.0
        row = np.column_stack([np.full(13, 300.0), x, 130 + x * 0.009, 0.5 + x * 0.0001, np.ones(13)])
        row[[2, 7, 11], 2] += [40, -200, 6]  # three tiles off the line of the others
        row[5, 3] += 9
        self.assertEqual(list(np.flatnonzero(~place.together(row, np.ones(13, bool)))), [2, 5, 7, 11])
        self.assertFalse(place.together(row, np.zeros(13, bool)).any())  # nothing matched: nothing to go by

    def test_nothing_alike_is_not_placed(self):
        with self.assertRaises(place.NotPlaced):
            place.fine(self.ref, seen(film(seed=2), 0, 0, 0))

    def test_a_short_picture_is_left_to_the_blocks(self):
        with self.assertRaises(place.NotPlaced), mock.patch.object(place, "field", side_effect=AssertionError("tiles were looked for")):
            place.fine(self.ref[:1000], self.other[:1000])

    def test_a_shift_that_wanders_along_the_frame_is_followed(self):
        """12 lines from end to end, turned, and a pass a little wider than the other."""
        other = seen(self.picture, 60 + 6 * np.sin(np.arange(H) / 250), 1.2, 4.6, wider=1.5)
        placed, valid, found = place.fine(self.ref, other)
        self.assertLess(left(placed, self.ref, (350, 1500), (560, 2500)), 0.08)
        self.assertGreater(found["shift_lines"][1] - found["shift_lines"][0], 8)
        self.assertEqual(found["rows_of"], len(place.starts(H)))
        self.assertTrue(valid[350:1500, 560:2500].all())
        self.assertFalse(valid[:, 0].any())  # past the side of the pass there is no data

    def test_the_end_of_the_pass_is_placed_by_its_own_tiles(self):
        """The shift goes on wandering to the last line: 4 lines in the last 300, as on a 135i."""
        dy = np.interp(np.arange(H), [H - 380, H - 260], [0, 4.0])
        self.assertLess(left(place.fine(self.ref, seen(self.picture, dy, 0, 0))[0], self.ref, (H - 260, H - 120)), 0.5)

    def test_lines_that_are_missing_match_nothing(self):
        zeros = np.zeros((place.TILE, place.TILE))
        self.assertEqual(place.shift_of(place.spec(zeros), place.spec(zeros))[2], 0)

    def test_threads_change_nothing(self):
        many = place.fine(self.ref, self.other)
        with mock.patch.object(threads, "WORKERS", 1):
            one = place.fine(self.ref, self.other)
        self.assertEqual((many[0].tobytes(), many[1].tobytes(), many[2]), (one[0].tobytes(), one[1].tobytes(), one[2]))


class Joining(unittest.TestCase):
    """What the join does with a pass that is placed (tools/merge.py)."""

    def test_the_report_says_how_it_was_placed(self):
        picture = film(seed=5)
        merged, entry, _ = joined(seen(picture, 0, 0, 0), seen(picture, 60, 1.2, 4), (4, 8))
        got = entry["passes"][0]
        self.assertEqual((got["placed"], got["rows"]), ("fine", got["rows_of"]))
        with contextlib.redirect_stdout(io.StringIO()) as out:
            merge.report(entry)
        self.assertIn("tiles in %d of %d rows match" % (got["rows"], got["rows_of"]), out.getvalue())

    def test_a_pass_without_a_scale_is_dropped_and_the_frame_kept(self):
        with mock.patch.object(merge, "fit_scale", side_effect=np.linalg.LinAlgError("SVD did not converge")):
            merged, entry, _ = joined(*[seen(film(seed=5), 0, 0, 0)] * 2)
        self.assertTrue(entry["reference_only"])
        self.assertEqual(entry["dropped"], [{"pass": 2, "reason": "SVD did not converge"}])


if __name__ == "__main__":
    unittest.main()
