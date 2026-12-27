"""The signal to noise figure of a frame (optiscan/picture/noise.py)."""

import unittest

import numpy as np

from optiscan.picture import noise


class SignalToNoise(unittest.TestCase):
    def frame(self, levels=(20000, 10000, 5000), spread=(200, 200, 200), dense=0.5):
        """Plain film with noise, the upper tenth of the lines denser by `dense`."""
        rng = np.random.default_rng(1)
        data = np.zeros((1280, 640, 3))
        for c in range(3):
            data[:, :, c] = levels[c] + rng.normal(0, spread[c], data.shape[:2])
            data[:128, :, c] = levels[c] * dense + rng.normal(0, spread[c] * np.sqrt(dense), (128, 640))
        return np.clip(data, 0, 65535).astype("<u2")

    def test_level_over_noise_per_colour(self):
        r = noise.measure(self.frame(), (0, 1280, 0, 640))
        self.assertEqual([c["name"] for c in r["channels"]], ["red", "green", "blue"])
        for c, want in zip(r["channels"], (100, 50, 25)):
            self.assertAlmostEqual(c["snr"], want, delta=want * 0.1)

    def test_the_dense_film_has_its_own_figure(self):
        r = noise.measure(self.frame(), (0, 1280, 0, 640))
        red = r["channels"][0]
        self.assertAlmostEqual(red["dense_level"], 10000, delta=300)
        self.assertAlmostEqual(red["dense_snr"], 10000 / (200 * np.sqrt(0.5)), delta=8)
        self.assertLess(red["dense_snr"], red["snr"])

    def test_picture_detail_does_not_pass_for_noise(self):
        data = self.frame().astype(np.float64)
        data[:, ::64] += 8000  # sharp lines through every other block
        r = noise.measure(np.clip(data, 0, 65535).astype("<u2"), (0, 1280, 0, 640))
        self.assertAlmostEqual(r["channels"][0]["snr"], 100, delta=15)

    def test_a_window_smaller_than_a_block_gives_nothing(self):
        self.assertEqual(noise.measure(self.frame(), (0, 20, 0, 640))["channels"], [])


if __name__ == "__main__":
    unittest.main()
