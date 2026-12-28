"""The picture of a Frontier SP-500 from its shots (optiscan/picture/honeycomb.py), without a scanner: a made-up scene is taken
apart where the samples of each shot lie, and has to come back."""

import struct
import unittest

try:
    import numpy as np

    from optiscan.picture import honeycomb as h
except ImportError:
    np = None

W, H = 48, 20


def samples(scene, shot, shots):
    """One shot of `scene(x, y)`, which is given in half pixels of the sensor's grid: from the geometry alone, not from the
    tables of the module. Of four, shot 0 lies up, 1 left, 2 down, 3 right of one point; of two, 1 lies a whole pixel left."""
    dx, dy = {1: [(0, 0)], 2: [(0, 0), (-2, 0)], 4: [(0, -1), (-1, 0), (0, 1), (1, 0)]}[shots][shot]
    column, row = np.meshgrid(np.arange(W), np.arange(H))
    return np.stack([scene(2 * column + dx, 2 * (2 * row - (column & 1)) + dy) + channel for channel in (0, 10, 20, 30)]).astype(np.uint16)


def pixels(shots):
    """Where the pixels of the finished picture lie, in the same units."""
    x, y = {1: (np.arange(W - 1) * 2 + 1, np.arange(2 * H - 1) * 2 - 1),
            2: (np.arange(W - 1) * 2, np.arange(2 * H) * 2 - 2),
            4: (np.arange(2 * W - 2) + 0.5, np.arange(4 * H - 2) - 1.5)}[shots]
    return np.meshgrid(x, y)


@unittest.skipIf(np is None, "numpy is not installed")
class Honeycomb(unittest.TestCase):
    def test_a_scene_taken_apart_comes_back(self):
        scenes = {"slope": lambda x, y: 300 + 2 * x + 3 * y, "waves": lambda x, y: np.rint(500 + 150 * np.sin(x / 13) * np.cos(y / 11))}
        for name, scene in scenes.items():
            for shots in (1, 2, 4):
                with self.subTest(name, shots=shots):
                    out = h.join([samples(scene, shot, shots) for shot in range(shots)])
                    wanted = scene(*pixels(shots))
                    for channel in range(4):
                        off = np.abs(out[channel].astype(float) - wanted - 10 * channel)
                        self.assertLessEqual(off[1:-1, 1:-1].max(), {1: 2, 2: 0, 4: 2}[shots])
                        self.assertLessEqual(off.max(), 12)  # the edge is the mean of two samples beside it

    def test_an_edge_is_no_saw_when_the_shots_are_in_order_and_one_when_they_are_not(self):
        def scene(x, y):
            return np.where(x < W, 200, 800)
        shots = [samples(scene, shot, 2) for shot in range(2)]
        self.assertTrue((h.join(shots)[0] == h.join(shots)[0][:1]).all())
        self.assertFalse((h.join(shots[::-1])[0] == h.join(shots[::-1])[0][:1]).all())
        shots = [samples(scene, shot, 4) for shot in range(4)]
        inside = h.join(shots)[0][4:-4].astype(int)
        self.assertLess(np.ptp(inside, axis=0).max(), np.ptp(h.join([shots[i] for i in (0, 3, 2, 1)])[0][4:-4].astype(int), axis=0).max())

    def test_sizes(self):
        for shots, size in ((1, (39, 47)), (2, (40, 47)), (4, (78, 94))):
            self.assertEqual(h.join([np.zeros((4, H, W), np.uint16)] * shots).shape, (4, *size))
        with self.assertRaises(ValueError):
            h.join([np.zeros((4, H, W), np.uint16)] * 3)

    def test_the_numbers_stay_within_ten_bits(self):
        noise = np.random.default_rng(1).choice(np.array([0, 1023], np.uint16), (4, 4, H, W))
        for shots in (1, 2, 4):
            self.assertLessEqual(h.join(list(noise[:shots])).max(), 1023)

    def test_a_block_of_the_sensor(self):
        words = struct.pack("<I", 1 | 2 << 10 | 3 << 20) + struct.pack("<I", 0xC0000000)  # a row of an infrared plane; two bits not used
        shot = words + bytes(8) + struct.pack("<I", 9) + bytes(4) + struct.pack("<I", 7) + bytes(4)
        out = h.unpack(shot, 6, 1)
        self.assertEqual(out[3].tolist(), [[1, 2, 3, 0, 0, 0]])
        self.assertEqual(out[:3, 0, 0].tolist(), [7, 9, 0])
        noise = np.random.default_rng(2).integers(0, 1024, (4, H, W), np.uint16)
        self.assertTrue((h.unpack(h.pack(noise), W, H) == noise).all())
        with self.assertRaises(ValueError):
            h.unpack(shot[:-4], 6, 1)

    def test_the_light_from_a_preview(self):
        data = bytearray(struct.pack("<3H", 900, 900, 900) * (241 * 384))  # the mask
        for y in range(28, 28 + 326):
            data[6 * (241 * y + 11):6 * (241 * y + 11 + 218)] = struct.pack("<3H", 136, 226, 322) * 218
        data[6 * (241 * 200 + 100):6 * (241 * 200 + 110)] = bytes(60)  # ten dead pixels are fewer than 0.08 %
        seen = h.preview(bytes(data))
        self.assertEqual(seen.shape, (3, 384, 241))
        self.assertEqual(h.light_for(seen), (411, 763, 1138))
        self.assertEqual(h.light_for(np.full((3, 384, 241), 5)), (0, 0, 0))
        self.assertEqual(h.light_for(np.full((3, 384, 241), 1023)), (3876, 3876, 3876))


if __name__ == "__main__":
    unittest.main()
