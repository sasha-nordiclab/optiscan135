"""tools/trials/speedtest.py on synthetic sensors: no real pass of sensor speed 1
exists yet. Sign convention of the tool: d > 0 means the even pixels read at
line y + d what the odd pixels read at line y."""

import contextlib
import importlib.util
import io
import json
import re
import tempfile
import unittest
from pathlib import Path

import numpy as np

spec = importlib.util.spec_from_file_location("speedtest_tool", Path(__file__).resolve().parents[2] / "tools" / "trials" / "speedtest.py")
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)

LINES, WIDTH, BLADE = 140, 4096, 24
BLACK = 768


def scene(rng, lines: int, width: int) -> np.ndarray:
    """Light on a 7200 grid: fine random texture with edges along and across."""
    t = rng.normal(size=(lines, width))
    t = 0.1 * np.roll(t, 1, 1) + 0.8 * t + 0.1 * np.roll(t, -1, 1)
    taps = np.array([1, 2, 3, 4, 5, 4, 3, 2, 1]) / 5.0  # film detail goes on over several lines; the noise does not
    t = sum(w * np.roll(t, k - 4, 0) for k, w in enumerate(taps)) / np.sqrt((taps**2).sum())
    steps_x = np.cumsum(rng.random(width) < 0.01) % 2
    steps_y = np.cumsum(rng.random(lines) < 0.05) % 2
    s = 20000 + 4000 * t + 8000 * steps_x[None, :] + 5000 * steps_y[:, None]
    s[:BLADE] = 0  # a blade over the first lines: no light
    return s


def write(directory: Path, mode: str, d: int = 2, seed: int = 1, noise: float = 12.0) -> None:
    """`mode`: "two rows" (even pixels at line y read what odd pixels read at y - d, half a pixel
    between them), "mean" (even pixels the mean of the odd neighbours, own noise)."""
    rng = np.random.default_rng(seed)
    out = {}
    for c in range(3):
        s = scene(rng, LINES, WIDTH + 2) * (0.8 + 0.1 * c)
        gain = 1 + 0.02 * rng.uniform(-1, 1, size=WIDTH)
        odd_pos = np.arange(1, WIDTH, 2)       # sensor pixels 1, 3, ...
        even_pos = np.arange(2, WIDTH, 2)
        first = np.zeros((LINES, WIDTH))
        first[:, odd_pos] = s[:, odd_pos]
        if mode == "two rows":
            shifted = np.roll(s, d, axis=0)
            if d > 0:
                shifted[:d] = 0
            else:
                shifted[d:] = 0
            first[:, even_pos] = shifted[:, even_pos]
        else:
            first[:, even_pos] = (s[:, even_pos - 1] + s[:, even_pos + 1]) / 2
        first[:, 0] = s[:, 0]
        first[:, even_pos] *= 1.01
        out[c] = (first * gain + BLACK + rng.normal(0, noise, first.shape), s)
    frame1 = np.stack([out[c][0] for c in range(3)], axis=2)
    second = np.stack([out[c][1][:, 1 : WIDTH : 2] * (1 + 0.02 * rng.uniform(-1, 1, WIDTH // 2)[None, :])
                       + BLACK + rng.normal(0, noise, (LINES, WIDTH // 2)) for c in range(3)], axis=2)
    frame1.clip(0, 65535).astype("<u2").tofile(directory / "frame-1.raw")
    second.clip(0, 65535).astype("<u2").tofile(directory / "frame-2.raw")
    (directory / "passes.json").write_text(json.dumps({"line_pixels": [WIDTH, WIDTH // 2]}))


def run_tool(directory: Path, *more) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = tool.main([str(directory), *more])
    assert code == 0
    return out.getvalue()


class TheTool(unittest.TestCase):
    def numbers(self, text, pattern):
        return [float(v) for v in re.findall(pattern, text)]

    def test_a_sensor_of_two_rows(self):
        with tempfile.TemporaryDirectory() as t:
            write(Path(t), "two rows", d=2)
            text = run_tool(Path(t))
            ds = self.numbers(text, r"best d = (-?\d+)")
            ss = self.numbers(text, r"best s = ([+-][\d.]+)")
            self.assertEqual(ds, [2.0] * 3)
            self.assertTrue(all(abs(abs(s) - 0.5) < 0.1 for s in ss), ss)
            self.assertTrue((Path(t) / "speedtest.txt").exists())
            for name in ("speedtest-7200.png", "speedtest-3600.png"):
                self.assertTrue((Path(t) / name).exists())
            summary = re.findall(r"above 2x floor up to (\d+) cy/in \((\d+) counting only .*?up to (\d+)", text)
            self.assertEqual(len(summary), 3)
            for full, added, odd in summary:
                self.assertGreater(int(added), int(odd))
                self.assertLessEqual(int(odd), 1800)

    def test_the_other_way_round(self):
        with tempfile.TemporaryDirectory() as t:
            write(Path(t), "two rows", d=-2, seed=3)
            ds = self.numbers(run_tool(Path(t)), r"best d = (-?\d+)")
            self.assertEqual(ds, [-2.0] * 3)

    def test_even_pixels_that_are_only_the_mean_add_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            write(Path(t), "mean")
            text = run_tool(Path(t))
            summary = re.findall(r"above 2x floor up to (\d+) cy/in \((\d+) counting only .*?up to (\d+)", text)
            for full, added, odd in summary:
                self.assertLessEqual(int(added), 1800)

    def test_options(self):
        with tempfile.TemporaryDirectory() as t:
            write(Path(t), "two rows")
            text = run_tool(Path(t), "--row", "2", "--no-flat", "--at", "10,100")
            self.assertIn("used: d = 2 (given)", text)
            self.assertIn("from line", text)


if __name__ == "__main__":
    unittest.main()
