"""The passes of a frame put on each other to a fraction of a line and of a pixel, with the tilt, before they are joined
(tools/place.py).

    python -m unittest tests.test_place
"""
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path[:0] = [str(Path(__file__).parent.parent / "tools"), str(Path(__file__).parent.parent)]
import merge  # noqa: E402
import place  # noqa: E402

W, H = 3072, 1700


def film(seed=1):
    """A picture with fine structure everywhere, smooth enough to be resampled: (H + 400, W + 40, 3) float."""
    rng = np.random.default_rng(seed)
    a = rng.normal(size=(H + 400, W + 40))
    f = np.fft.fft2(a)
    fy, fx = np.meshgrid(np.fft.fftfreq(a.shape[0]), np.fft.fftfreq(a.shape[1]), indexing="ij")
    a = np.fft.ifft2(f * np.exp(-(fy ** 2 + fx ** 2) / (2 * 0.12 ** 2))).real
    a = 20000 + 4000 * a / a.std()
    return np.stack([a, a * 0.6, a * 0.3], axis=-1)


def seen(picture, dy, tilt, dx):
    """The pass that sees `picture` moved by dy lines (and tilt lines per 1000 pixels) and dx pixels, as uint16 (H, W, 3)."""
    m = [np.full(H, 200.0 + dy), np.full(H, tilt), np.full(H, 20.0 + dx), np.zeros(H)]
    return np.clip(np.rint(place.warp(picture, m, H)[0]), 0, 65535).astype("<u2")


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

    def test_nothing_alike_is_not_placed(self):
        with self.assertRaises(place.NotPlaced):
            place.fine(self.ref, seen(film(seed=2), 0, 0, 0))

    def test_a_short_picture_is_left_to_the_blocks(self):
        with self.assertRaises(place.NotPlaced):
            place.fine(self.ref[:1000], self.other[:1000])


if __name__ == "__main__":
    unittest.main()
