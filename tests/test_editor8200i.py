"""The editor's side of an OpticFilm 8200i and an 8300i (optiscan/editor8200i.py, Station.frame in app/scanner.py): the
rows of the sensor laid over each other, the frame laid into a pass as the editor reads a 135's, the driver on the made-up
scanners of test_driver8200i and test_of8300i, and a film of frames scanned through the Station on the simulated 8200i.
What is measured on the owners' passes is skipped where their image data is not. No scanner."""

import functools
import json
import re
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np
import usb.core

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import scanner  # noqa: E402
import joins  # noqa: E402
import simulated  # noqa: E402
from optiscan import driver, driver8200i as d8, editor8200i as e, frames, models, of8200i as m  # noqa: E402
from test_driver8200i import ALL, FRAME, FakeScanner  # noqa: E402
from test_of8200i import OWNER  # noqa: E402
from test_of8300i import LOGS as OWNER_8300I, Fake8300i  # noqa: E402
from test_scanner import wait  # noqa: E402
from locked import locked  # noqa: E402  (tests/locked.py)


OWN_8300I = OWNER_8300I.parent / "scanner-test-181f-20261226-202103"  # our own driver on an owner's 8300i


def film(lines: int, pixels: int, seed: int = 1) -> np.ndarray:
    return np.random.default_rng(seed).integers(1000, 60000, (lines, pixels, 3), dtype="<u2")


def recorded(folder: Path, name: str, dpi: int, part=slice(None)) -> list:
    """The image passes at `dpi` of an owner's log (the reads announced with index 8), of each the lines `part`:
    [array (lines, pixels, 3)]; the test is skipped where the log or its image data is not here."""
    log = next(folder.glob(f"*{name}.log"), None) if folder.exists() else None
    bulk = Path(str(log) + ".bulk")
    if log is None or not bulk.exists():
        raise unittest.SkipTest("the image data of the owners' recordings is not here")
    regs, passes, ours = {}, [], False
    for line in log.read_text(errors="replace").splitlines():
        f = dict(re.findall(r"(\w+)=(\S*)", line))
        if " CTL OUT " in line and f.get("val") == "0083":
            data = bytes.fromhex(f["data"])
            regs.update(zip(data[::2], data[1::2]))
            if data == b"\x0f\x01":
                ours, new = False, True
        elif " CTL OUT " in line and f.get("val") == "0082":
            ours = f["idx"] == "0008"
            if ours and new:
                n = lambda *a: int.from_bytes(bytes(regs[x] for x in a), "big")  # noqa: E731
                at = n(0x2C, 0x2D) * 6
                passes.append((at, (n(0x86, 0x87) - n(0x83, 0x84)) * at // m.SENSOR_DPI, []))
                new = False
        elif " BULK IN " in line and ours and int(f["len"]):
            passes[-1][2].append((int(f["off"]), int(f["len"])))
    out = []
    with bulk.open("rb") as raw:
        for at, pixels, pieces in passes:
            if at != dpi:
                continue
            size = pixels * 6
            first, end, _ = part.indices(sum(n for _, n in pieces) // size)
            data, place = bytearray(), 0
            for off, n in pieces:
                a, b = max(first * size, place), min(end * size, place + n)
                if a < b:
                    raw.seek(off + a - place)
                    data += raw.read(b - a)
                place += n
            out.append(np.frombuffer(bytes(data), "<u2").reshape(-1, pixels, 3))
    return out


class Rows(unittest.TestCase):
    def test_rows_apart(self):
        self.assertEqual([e.rows_apart(d) for d in (600, 1200, 3600, 7200)], [2, 4, 12, 24])

    def test_a_place_read_by_three_rows_is_one_line(self):
        """Red row i reads what green row i + k and blue row i + 2 k read (the owners' passes, issues 15 and 16)."""
        for dpi in (600, 3600):
            k, place = e.rows_apart(dpi), film(200, 8)[:, :, 0]
            raw = np.zeros((200 + 2 * k, 8, 3), dtype="<u2")
            raw[:200, :, 0], raw[k: k + 200, :, 1], raw[2 * k: 2 * k + 200, :, 2] = place, place, place
            out = e.aligned(raw, dpi)
            self.assertEqual(out.shape, (200, 8, 3))
            for c in range(3):
                np.testing.assert_array_equal(out[:, :, c], place)

    def test_an_edge_at_7200_is_no_comb(self):
        """The even pixels of the sensor read a place 4 lines after the odd ones, whichever pixel the window begins with."""
        k, late = e.rows_apart(7200), e.comb(7200)
        self.assertEqual((k, late, e.lines_lost(7200), e.lines_lost(3600)), (24, 4, 52, 24))
        place = np.zeros((120, 9), dtype="<u2")
        place[50:] = 40000
        for first in (242, 411):
            with self.subTest(first=first):
                raw = np.zeros((120 + e.lines_lost(7200), 9, 3), dtype="<u2")
                for c in range(3):
                    for x in range(9):
                        at = c * k + (late if (first + x) % 2 == 0 else 0)
                        raw[at: at + 120, x, c] = place[:, x]
                out = e.aligned(raw, 7200, first)
                self.assertEqual(out.shape, (120, 9, 3))
                for c in range(3):
                    np.testing.assert_array_equal(out[:, :, c], place)

    def test_the_two_rows_of_a_recorded_pass(self):
        """VueScan's pass at 7200 on an 8200i, 900 lines of it: aligned, even and odd pixels show one picture; as the scanner
        gave them they do not."""
        (raw,) = recorded(OWNER, "-top", 7200, slice(3000, 3900))
        first = m.FRAME_7200.first

        def best(picture) -> int:
            x = picture[:, 4000:5200].astype(np.float32)
            x = (x - (np.roll(x, 6, 0) + np.roll(x, -6, 0)) / 2)[20:-20]
            even, odd = x[:, 0::2], x[:, 1::2]
            return max(range(-7, 8), key=lambda s: np.corrcoef(np.roll(even, -s, 0)[10:-10].ravel(), odd[10:-10].ravel())[0, 1])

        for c in range(3):
            self.assertEqual((best(raw[..., c]), best(e.aligned(raw, 7200, first)[..., c])), (4, 0))


class AsPass(unittest.TestCase):
    def test_the_editor_reads_the_frame_back(self):
        """What negative.window reads of the window: the frame turned, each colour where the 135's lag puts it."""
        for dpi, lines, pixels in ((600, 601, 864), (1200, 1139, 1660), (1800, 1708, 2490), (3600, 3415, 4980), (7200, 6829, 9960)):
            with self.subTest(dpi=dpi):
                frame = film(lines, pixels)
                block, (x0, x1, y0, y1) = e.as_pass(frame, dpi)
                self.assertEqual(block.shape[1], frames.WIDTH * (2 if dpi > 3600 else 1))
                self.assertEqual(x1 - x0, pixels)
                self.assertLessEqual(x1 + max(frames.shift(dpi)), len(block))
                across = 3600 // dpi if dpi < 3600 else 1
                self.assertEqual(y1 - y0, min(lines * across, block.shape[1]))
                for c, s in enumerate(frames.shift(dpi)):
                    read = block[x0 + s: x1 + s, y0:y1, c].T  # rows across, columns along: the frame as scanned
                    np.testing.assert_array_equal(read[::across], frame[: (y1 - y0) // across, :, c])
                self.assertTrue((block[:, :y0] == e.HOLDER).all())

    def test_an_8300i_shows_its_film_without_the_holder(self):
        """Its windows are the whole sensor: the frame is stored whole and the window put on what the holder leaves open."""
        for dpi, window in m.OF8300I.windows.items():
            with self.subTest(dpi=dpi):
                frame = np.full((window.lines - e.lines_lost(dpi), window.pixels, 3), 300, "<u2")
                x0, y0, x1, y1 = (v * dpi / m.SENSOR_DPI for v in e.OPENING[m.OF8300I.product_id])
                frame[int(np.ceil(y0)): int(y1), int(np.ceil(x0)): int(x1)] = 9000
                block, (a, b, p, q) = e.as_pass(frame, dpi, m.OF8300I)
                for c, s in enumerate(frames.shift(dpi)):
                    self.assertTrue((block[a + s: b + s, p:q, c] == 9000).all())
                    self.assertEqual(int((block[..., c] == 9000).sum()), (b - a) * (q - p))
                self.assertEqual(len(block), window.pixels + 2 * e.BAR + max(frames.shift(dpi)))
                self.assertAlmostEqual((b - a) / dpi, 9952 / 7200, delta=2 / dpi)

    def holder(self, dpi: int, x0: int, y0: int, x1: int, y1: int, film=(18000, 6000, 3300)) -> np.ndarray:
        """A frame of an 8300i, its holder open there (in 7200ths of an inch): on the left its shadow has a step, as the real
        ones; the film has a clear rim and grain."""
        w, per, rng = m.OF8300I.windows[dpi], 7200 // dpi, np.random.default_rng(2)
        y, x = np.mgrid[0: w.lines - e.lines_lost(dpi), 0: w.pixels] * per
        level = np.where(x < x0, np.where(x < x0 - 80, 500, 1300), 330).astype(float)
        at = (x >= x0) & (x < x1) & (y >= y0) & (y < y1)
        clear = np.minimum.reduce([x - x0, x1 - x, y - y0, y1 - y]) < 60
        shade = np.where(clear, 2.2, np.kron(rng.uniform(0.3, 1.5, (at.shape[0] // 20 + 1, at.shape[1] // 20 + 1)), np.ones((20, 20)))[: at.shape[0], : at.shape[1]])
        return np.stack([np.where(at, shade * c, level) for c in film], 2).astype("<u2")

    def test_the_opening_is_found_in_the_picture(self):
        """The two holders known, one with the light up to the window's rim on the right."""
        for dpi in (600, 1200, 3600):
            for want in ((211, 130, 10210, 7012), (256, 188, 10368, 7070), (330, 60, 10100, 6950)):
                with self.subTest(dpi=dpi, want=want):
                    for got, edge in zip(e._opening(self.holder(dpi, *want), dpi, m.OF8300I), want):
                        self.assertAlmostEqual(got, edge, delta=1.6 * 7200 / dpi)

    def test_the_dark_edge_of_a_picture_is_not_the_holder(self):
        """A dark subject along a side of the frame: with the light up to the window's rim there (the first holder's right),
        behind the holder's edge (the left), and a picture that grows darker towards the rim."""
        first = (256, 188, 10368, 7070)
        for want, cut, how in ((first, slice(-20, None), 0.125), ((222, 132, 10206, 7008), slice(37, 51), 0.125), (first, slice(-47, None), None)):
            with self.subTest(want=want, how=how):
                frame, (x0, y0, x1, y1) = np.full((1201, 1728, 3), 330.0), (v // 6 for v in want)
                frame[y0: y1, x0: x1] = 12000
                frame[y0: y1, cut] *= np.linspace(1, 0.4, 47)[:, None] if how is None else how
                for got, edge in zip(e._opening(frame.astype("<u2"), 1200, m.OF8300I), want):
                    self.assertAlmostEqual(got, edge, delta=10)

    def test_a_glint_on_the_holders_edge(self):
        """The first holder's, at four times the light: up to 17 % of the frame's light and back into the shadow."""
        frame = self.holder(1200, 258, 192, 10368, 7068)
        frame[:, 27: 30], frame[:, 36: 38] = 0.1 * 27300, 0.16 * 27300
        self.assertAlmostEqual(e._opening(frame, 1200, m.OF8300I)[0], 258, delta=8)

    def test_an_opening_the_picture_does_not_tell(self):
        """Film as dark as the holder, no holder and no film, and a piece of a frame: the numbers both holders agree on."""
        known = e.OPENING[m.OF8300I.product_id]
        for frame in (self.holder(1200, *known, film=(160, 160, 160)), np.full((1201, 1728, 3), 65535, "<u2")):
            self.assertEqual(e._opening(frame, 1200, m.OF8300I), known)
        self.assertEqual(e._opening(self.holder(1200, *known)[:300], 1200, m.OF8300I), known)

    def test_the_opening_of_another_owners_holder(self):
        """The passes of 2026-12-26 at 1200, and halved as the preview is: the same place in all of them."""
        found = [e._opening(e.coarser(e.aligned(small_copy(name), 1200, m.FIRST_PIXEL), k), 1200 // k, m.OF8300I)
                 for name in ("own-low-", "own-longer-20261226-201729", "own-plain-") for k in (1, 2)]
        for one in found:
            np.testing.assert_allclose(one, (222, 134, 10206, 7008), atol=9)

    def test_the_opening_on_the_recorded_passes(self):
        for name, dpi in (("04-1200", 1200), ("09-3600", 3600)):
            with self.subTest(name):
                (raw,) = recorded(OWNER_8300I, name, dpi)
                frame = e.aligned(raw, dpi, m.FIRST_PIXEL)
                block, (a, b, p, q) = e.as_pass(frame, dpi, m.OF8300I)
                blue, n, k = block[..., 2], dpi // 1200, 18  # its lag is 0; along the frame 1/1200", across it 18 pixels of 3600
                for rim in (blue[a: a + n, p:q], blue[b - n: b, p:q], blue[a:b, p: p + k], blue[a:b, q - k: q]):
                    self.assertGreater(np.percentile(rim, 90), 5000)   # film to the edge, and 1/200" beside it the holder
                for rim in (blue[a - 10 * n: a - 6 * n, p:q], blue[a:b, p - 2 * k: p - k], blue[a:b, q + k: q + 2 * k]):
                    self.assertLess(np.percentile(rim, 90), 1500)

    def test_2400_is_refused_by_name(self):
        with self.assertRaises(ValueError) as caught:
            e.as_pass(film(100, 100), 2400)
        self.assertIn("2400", str(caught.exception))

    def test_in_the_middle_of_the_135s_film(self):
        _, (_, _, y0, y1) = e.as_pass(film(3415, 40), 3600)
        self.assertLessEqual(frames.ACROSS[0], y0)
        self.assertLessEqual(y1, frames.ACROSS[1])


class Infrared(unittest.TestCase):
    def test_the_shift_between_the_dark_places(self):
        """ir[y + dy, x + dx] is the place of colour[y, x]: found from the specks of dust both show."""
        rng = np.random.default_rng(3)
        colour = (30000 + rng.normal(0, 300, (1200, 900, 3))).astype("<u2")  # grain: the threshold is set on it
        ys, xs = rng.integers(20, 1170, 400), rng.integers(20, 870, 400)
        colour[ys, xs] = 2000
        infra = (62000 + rng.normal(0, 300, (1200, 900, 3))).astype("<u2")
        infra[ys + 2, xs + 1] = 8000
        layer, moved = e.infrared_layer(infra, colour)
        self.assertEqual(moved, (2, 1))
        self.assertTrue((layer[ys, xs] == 8000).all())

    def test_a_pass_of_a_lower_resolution(self):
        """Specks of three pixels of a fine frame, one of the infrared at 1200: on their places at 3600 and at 7200."""
        rng = np.random.default_rng(4)
        for per in (3, 6):
            with self.subTest(per=per):
                low = np.full((420, 600), 60000.0)
                ys, xs = rng.integers(10, 400, 300), rng.integers(10, 580, 300)
                low[ys, xs] = 20000
                colour = np.kron(np.where(low < 30000, 3000, 30000), np.ones((per, per)))
                colour = (colour[: 420 * per - 5, :, None] + rng.normal(0, 200, (420 * per - 5, 600 * per, 3))).astype("<u2")
                layer, moved = e.infrared_layer(np.repeat(low[..., None], 3, 2).astype("<u2"), colour, per)
                self.assertEqual((layer.shape, moved), (colour.shape[:2], (0, 0)))
                middle = layer[ys * per + per // 2, xs * per + per // 2]
                self.assertLess(np.median(middle), 30000)
                self.assertGreater(np.median(layer), 59000)

    def test_a_frame_at_1800(self):
        """One and a half times as fine as the infrared: the factor comes from the widths."""
        rng = np.random.default_rng(7)
        big = np.full((900, 900), 60000.0)   # both are made from one picture of 3600 dpi
        ys, xs = rng.integers(5, 140, 200) * 6, rng.integers(5, 140, 200) * 6
        for y in range(6):
            for x in range(6):
                big[ys + y, xs + x] = 20000
        coarser = lambda n: big.reshape(900 // n, n, 900 // n, n).mean((1, 3))  # noqa: E731
        colour = (coarser(2)[..., None] / 2 + rng.normal(0, 100, (450, 450, 3))).astype("<u2")
        layer, moved = e.infrared_layer(np.repeat(coarser(3)[..., None], 3, 2).astype("<u2"), colour)
        self.assertEqual((layer.shape, moved), ((450, 450), (0, 0)))
        self.assertLess(np.median(layer[ys // 2 + 1, xs // 2 + 1]), 25000)
        self.assertGreater(np.corrcoef(layer.ravel(), coarser(2).ravel())[0, 1], 0.95)

    def test_on_the_lines_of_the_picture(self):
        for dpi in (1200, 1800, 3600, 7200):
            with self.subTest(dpi=dpi):
                frame, layer = film(300, 500), film(300, 500, 2)[..., 0]
                block, (x0, x1, y0, y1) = e.as_pass(frame, dpi)
                stored = e.as_infrared(layer, dpi)
                self.assertEqual(stored.shape, block.shape[:2])
                across = 3600 // dpi if dpi < 3600 else 1
                np.testing.assert_array_equal(stored[x0:x1, y0:y1].T[::across], layer)


def small_copy(name: str) -> np.ndarray:
    """The pass of our own driver on an owner's 8300i, at 1200 dpi (of the one at 3600 every third pixel and line)."""
    folder = next(OWN_8300I.glob(name + "*"), None) if OWN_8300I.exists() else None
    if folder is None:
        raise unittest.SkipTest("the owner's archive is not here")
    return np.fromfile(folder / "small-colour.raw", "<u2").reshape(-1, 1728, 3)


def negative(lines: int, pixels: int, base=(32000, 15000, 8600), seed: int = 5, of=m.OF8200I) -> np.ndarray:
    """A frame of negative film at exposure 1: the film base in its thinnest places, structure the join finds."""
    rng = np.random.default_rng(seed)
    coarse = np.kron(rng.uniform(0.1, 1, (lines // 12 + 1, pixels // 12 + 1)), np.ones((12, 12)))[:lines, :pixels]
    light = np.clip(coarse * rng.uniform(0.9, 1, (lines, pixels)), 0.08, 1)[..., None]
    return light * (np.array(base) - of.black) + of.black


def exposed(frame: np.ndarray, exposure, noise: float = 0, seed: int = 6, of=m.OF8200I) -> np.ndarray:
    light = e._light(frame - of.black) * exposure
    got = light * (1 + e.GROWS / 65535 * light) + of.black + (np.random.default_rng(seed).normal(0, noise, frame.shape) if noise else 0)
    return np.clip(np.rint(got), 0, 65535).astype("<u2")


class Exposure(unittest.TestCase):
    def test_the_longest_the_film_takes(self):
        got = e.advise(exposed(negative(1139, 1660), 1), 1200)
        for limit, base in zip(got["limits"], (32000, 15000, 8600)):
            self.assertAlmostEqual(limit, e._light(0.9 * 65535 - m.OF8200I.black) / e._light(base - m.OF8200I.black), delta=0.25)
        self.assertEqual(got["advised"], min(got["limits"]))
        self.assertEqual(got["sweep"], got["limits"])  # every colour a pass of its own
        self.assertEqual(e.advise(np.full((1139, 1660, 3), 700, "<u2"), 1200)["advised"], m.LONGEST)  # nothing let through

    def test_the_first_pass_tells_the_same_as_the_preview(self):
        frame = negative(1139, 1660)
        first = e.advise(exposed(frame, 1), 1200)["advised"]
        again = e.advise(exposed(frame, first), 1200, first)
        self.assertAlmostEqual(again["advised"], first, delta=0.11)
        self.assertTrue(e.fits(again, first, 1200))
        self.assertFalse(e.fits(e.advise(exposed(frame, 4), 1200, 4), 4, 1200))    # thinner film than advised for: full
        self.assertFalse(e.fits(again, 1.2, 1200))                                 # denser

    def test_the_frames_of_a_film_stay_on_one_scale(self):
        frame = negative(600, 500)
        for of in (m.OF8200I, m.OF8300I):
            np.testing.assert_allclose(e.at_one(exposed(frame, 1.8, of=of), 1.8, of), exposed(frame, 1, of=of), atol=1)

    def test_an_8300i_at_two_exposures(self):
        """Our own passes of one frame at 1 and at 2 (2026-12-26): the longer brought to 1 is the shorter, the densest film too."""
        one, two = (e.aligned(small_copy(f"own-longer-20261226-{at}"), 1200, m.FIRST_PIXEL) for at in ("201756", "201729"))
        small = lambda a: a[48: 1128, 72: 1632].reshape(135, 8, 195, 8, 3)  # noqa: E731
        x, y, full = small(one).astype(np.float32), small(e.at_one(two, 2, m.OF8300I)).mean((1, 3)), small(two).mean((1, 3))
        mean = x.mean((1, 3))
        even = x.std((1, 3)) < 0.12 * mean
        for c in range(3):
            here = np.flatnonzero((even[..., c] & (full[..., c] < 60000)).ravel())
            here = here[np.argsort(mean[..., c].ravel()[here])]
            for part in (here[:200], here[200:1000], here[1000: len(here) // 2], here[len(here) // 2:]):
                self.assertLess(abs(np.median(y[..., c].ravel()[part] / mean[..., c].ravel()[part]) - 1), 0.016, c)

    def test_a_recorded_frame_at_two_exposures(self):
        """The longer pass brought to exposure 1 against the pass made at 1, by levels: an 8200i's at 2 (VueScan), an 8300i's at
        4, whose black pyopticfilm had put near zero (ours does not)."""
        cases = (((OWNER, "-exposure", 1200), m.OF8200I, 2, 0.017), ((OWNER_8300I, "08-1200-long", 1200), m.OF8300I._replace(black=30), 4, 0.017))
        for which, of, exposure, most in cases:
            black = of.black
            with self.subTest(of.name):
                one, long = recorded(*which)
                got = e.at_one(long, exposure, of)
                small = lambda a: a[20: 1140, 40: 1640].reshape(280, 4, 400, 4, 3).mean((1, 3), dtype=np.float32)  # noqa: E731
                x, y, full = small(one), small(got), small(long)
                for c in range(3):
                    for low, high in ((2000, 4000), (4000, 8000), (8000, 16000), (16000, 30000)):
                        here = (x[..., c] >= low) & (x[..., c] < high) & (full[..., c] < 59000)
                        if here.sum() > 500:
                            self.assertLess(abs(np.median((y[..., c][here] - black) / (x[..., c][here] - black)) - 1), most, (c, low))
                limits = [e.advise(e.aligned(a, 1200), 1200, x, of)["limits"] for a, x in ((one, 1), (long, exposure))]
                for a, b, full in zip(*limits, np.percentile(long.reshape(-1, 3)[::50], 99, axis=0)):
                    if full < 59000:
                        self.assertAlmostEqual(a, b, delta=0.15)

    def test_the_passes_joined(self):
        frame = negative(1139, 1660)
        passes = [(x, exposed(frame, x, 60, i)) for i, x in enumerate((1.8, 3.9, 7))]
        joined, said = joins.join_hand(passes, 1200)
        self.assertEqual(said["joined"], 3)
        off = [np.std(e.at_one(p, 1.8)[100:-100, 100:-100, 2] - exposed(frame, 1)[100:-100, 100:-100, 2].astype(float)) for p in (passes[0][1], joined)]
        self.assertLess(off[1], 0.7 * off[0])  # blue has the light of all three
        fill = e.fill_of([p for _, p in passes], [1.8, 3.9, 7])
        self.assertEqual(fill["each"], [1.8, 3.9, 7])
        self.assertTrue(all(0.8 < c["peak"] < 0.98 for c in fill["channels"]))


def on_both(test):
    """The test (self, *self.made(key)) on each model."""
    @functools.wraps(test)
    def run(self):
        for key in models.BY_HAND:
            with self.subTest(key):
                test(self, *self.made(key))
    return run


class OnTheMadeUpScanner(unittest.TestCase):
    """Driver8200i over driver8200i.Run on the made-up scanners of the two models."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.enterContext(mock.patch.object(d8, "WINDOWS", {dpi: w._replace(lines=FRAME) for dpi, w in d8.WINDOWS.items()}))
        self.enterContext(mock.patch.dict(m.OF8300I.windows, {dpi: w._replace(lines=FRAME) for dpi, w in m.OF8300I.windows.items()}))

    def connect(self, io, environ=None, **more):
        # an 8200i through Driver, which becomes its driver; an 8300i with its driver from the start
        make = driver.Driver if io.model is models.OF8200I else e.Driver8200i
        drv = make(**{"open_io": lambda: io, "app_running": lambda: False, "sleep": io.sleep, "clock": io.clock, **more})
        drv.connect()
        drv.log_dir, drv.environ = self.out, {}  # a usual build: what models.PROVEN lets through
        if environ is not None:
            drv.environ = {models.TRIAL_VARIABLE: environ}
        return drv

    def made(self, key: str):
        io, of = (FakeScanner(), m.OF8200I) if key == "8200i" else (Fake8300i(), m.OF8300I)
        return io, self.connect(io), of

    def left(self) -> list:
        return [p for p in self.out.rglob("pass.raw")]

    @on_both
    def test_a_scanner_gets_its_own_driver(self, io, drv, of):
        self.assertIsInstance(drv, e.Driver8200i)
        self.assertEqual(drv.status()["usb"], {"id": "07b3:%04x" % of.product_id, "model": of.name})
        self.assertEqual((drv.key, drv.name, drv.of), (io.model.key, of.name, of))
        self.assertEqual(drv.stage()["stage"], "cold")

    def test_what_the_page_asks(self):
        a, b = (self.made(key)[1].offers() for key in models.BY_HAND)
        self.assertEqual((a["model"], a["dpis"], b["model"], b["dpis"]), ("8200i", [1200, 1800, 3600, 7200], "8300i", [1200, 3600, 7200]))
        self.assertEqual((a["longest"]["7200"], a["longest"]["3600"], b["longest"]["7200"]), (4.6, 8, 4.3))
        self.assertEqual((a["not_recorded"]["7200"], b["not_recorded"]["7200"], b["not_recorded"]["3600"]), ("", "7200 dpi", ""))
        json.dumps((a, b))

    @on_both
    def test_start_then_a_frame(self, io, drv, of):
        drv.prepare()
        self.assertEqual(drv.stage()["stage"], "ready")
        got = drv.frame(600)
        k = of.preview_dpi // 600  # an 8300i's preview is a pass at 1200, two pixels and lines of it made one
        self.assertEqual(got["frame"].shape, ((FRAME - e.lines_lost(of.preview_dpi)) // k, of.windows[600].pixels, 3))
        self.assertEqual((got["dpi"], got["black"], got["not_recorded"]), (600, of.black, ""))
        self.assertEqual(json.loads((Path(got["folder"]) / "pass.json").read_text())["dpi"], {"8200i": 600, "8300i": 1200}[drv.key])
        self.assertEqual(drv.live_shape(600), e.Live.shape(drv.windows[of.preview_dpi]))
        self.assertEqual(self.left(), [])
        self.assertTrue(list(Path(got["folder"]).glob("usb-*.log")))
        self.assertEqual(drv.stage()["stage"], "ready")
        self.assertEqual(drv.frame(1200, infrared=True)["infrared"], True)
        self.assertEqual(drv.frame(7200)["frame"].shape[0], FRAME - 52)
        sent = len(io.sent)
        drv.prepare()  # ready, and started by this driver: Connect again sends nothing
        self.assertEqual(len(io.sent), sent)

    @locked
    @on_both
    def test_no_trial_no_writes(self, io, drv, of):
        drv.environ = {}
        for call in (drv.start, drv.prepare):
            with self.assertRaises(driver.Refused) as caught:
                call()
            self.assertEqual(caught.exception.kind, "model")
        self.assertEqual([op for op in io.sent if op[0] == 0x83], [])

    # Connect

    @locked
    def test_started_by_another_program(self):
        """An 8200i that is ready before this driver started it: it is started again where that step may be sent, else nothing
        is scanned until it was switched off and on."""
        io = FakeScanner(started=True)
        drv = self.connect(io, "8200i-start,8200i-scan")
        self.assertEqual(drv.stage()["stage"], "ready")
        for call in (lambda: drv.frame(600), drv.prepare):
            with self.assertRaises(driver.Refused) as caught:
                call()
            self.assertEqual((str(caught.exception), caught.exception.kind), (e.STARTED_ELSEWHERE, "state"))
        self.assertEqual(io.sent, [])
        drv.environ = ALL
        drv.prepare()
        self.assertTrue(drv.started_here)
        self.assertEqual(drv.frame(600)["dpi"], 600)
        drv.close()
        self.assertFalse(drv.started_here)

    def test_an_8300i_needs_no_start_of_its_own(self):
        """Its scans begin with the whole start-up block."""
        io = Fake8300i(started=True)
        drv = self.connect(io)
        drv.prepare()
        self.assertEqual(io.sent, [])
        self.assertEqual(drv.frame(1200)["dpi"], 1200)

    @locked
    def test_a_carriage_away_from_home(self):
        said = []
        io = FakeScanner(started=True)
        drv = self.connect(io, "8200i-start,8200i-scan,8200i-restart")
        io.at = 5000.0
        with self.assertRaises(driver.Refused) as caught:
            drv.prepare(said.append)
        self.assertEqual((str(caught.exception), said, io.sent, drv.way_out), (e.AWAY, [], [], e.SWITCH))
        drv.environ = ALL
        self.assertEqual(drv.way_out, e.CONNECT)
        drv.prepare(said.append)
        self.assertEqual((said, io.at, drv.stage()["stage"]), ([e.HOMING], 0.0, "ready"))
        self.assertEqual(drv.frame(600)["dpi"], 600)

        io = Fake8300i(started=True)  # no way home of an 8300i is on record
        drv = self.connect(io)
        io.at = 5000.0
        with self.assertRaises(driver.Refused) as caught:
            drv.prepare()
        self.assertEqual((str(caught.exception), io.sent, drv.way_out), (e.AWAY, [], e.SWITCH))

    def test_a_carriage_that_does_not_come_is_not_sent_for_again(self):
        io = FakeScanner(started=True)
        drv = self.connect(io)
        io.at, io.no_home = 5000.0, True
        with self.assertRaises(driver.Stopped) as caught:
            drv.prepare()
        self.assertFalse(caught.exception.home)
        self.assertEqual(drv.way_out, e.SWITCH)
        sent = len(io.sent)
        io.at, io.run = 5000.0, None
        with self.assertRaises(driver.Refused) as caught:
            drv.prepare()
        self.assertEqual((str(caught.exception), len(io.sent)), (e.AWAY, sent))
        for _ in range(3):     # nor by any press of Connect, which opens the scanner anew
            drv.close()
            drv.io = None
            drv._open_io = lambda: io
            drv.connect()
            with self.assertRaises(driver.Refused):
                drv.prepare()
        self.assertEqual((drv.way_out, len(io.sent)), (e.SWITCH, sent))
        fresh = FakeScanner()  # switched off and on, which the old handle does not live through
        io.gone_after, drv._open_io, drv._sleep, drv._clock = "now", lambda: fresh, fresh.sleep, fresh.clock
        fresh.at = 5000.0
        drv.connect()
        drv.prepare()
        self.assertEqual((fresh.at, drv.way_out), (0.0, e.CONNECT))

    def test_a_scanner_switched_off_and_on_answers_the_first_connect(self):
        dead, fresh = FakeScanner(started=True), FakeScanner()
        given = iter((dead, fresh))
        drv = self.connect(dead, open_io=lambda: next(given))
        dead.gone_after = "now"
        self.assertEqual(drv.connect()["stage"], "not started")
        self.assertIs(drv.io, fresh)
        fresh.gone_after = "now"  # and one that does not answer after that is told
        drv._open_io = lambda: fresh
        with self.assertRaises(usb.core.USBError):
            drv.connect()

    # a pass that does not reach its end

    @on_both
    def test_refused(self, io, drv, of):
        for call in (lambda: drv.frame(2400), lambda: drv.frame(900), lambda: drv.frame(1200, exposure=9), lambda: drv.frame(7200, exposure=5),
                     lambda: drv.frame(1200, 2, infrared=True), lambda: drv.load(10), drv.eject):
            with self.assertRaises(driver.Refused) as caught:
                call()
            self.assertNotIn("8200i", str(caught.exception).replace(drv.name, ""))

    def test_what_is_refused_by_name(self):
        self.assertIn("1800 or 3600", FakeDriver(m.OF8200I).frame_problem(2400))
        self.assertIsNone(FakeDriver(m.OF8200I).frame_problem(1800))
        self.assertIn("1200, 3600, 7200", FakeDriver(m.OF8300I).frame_problem(1800))

    @on_both
    def test_cancelled(self, io, drv, of):
        drv.prepare()
        said = []
        with self.assertRaises(driver.Stopped) as caught:
            drv.frame(600, progress=lambda part: drv.cancel())
        stopped = caught.exception
        self.assertTrue(stopped.cancelled and stopped.home)
        self.assertIsNone(stopped.__cause__)
        self.assertEqual(self.left(), [])
        drv.reset_cancel()
        before = len(io.sent)
        clock, drv._clock = drv._clock, lambda: (len(io.sent) > before + 40 and drv.cancel(), clock())[1]  # a Stop in the calibration
        with self.assertRaises(driver.Stopped):
            drv.frame(600, say=said.append)
        self.assertEqual(said, [d8.STOPPING])

    @on_both
    def test_a_pass_that_broke_and_came_home(self, io, drv, of):
        """The next frame is scanned from there: nothing has to be switched off."""
        drv.prepare()
        io.cut_after = io.passed + 20000 + (d8.m.SHADING_LINES * 864 * 6 if io.model is models.OF8300I else 0)
        with self.assertRaises(driver.Stopped) as caught:
            drv.frame(600)
        self.assertTrue(caught.exception.home)
        self.assertFalse(caught.exception.cancelled)
        self.assertEqual(caught.exception.of_lines, FRAME)
        self.assertEqual(self.left(), [])
        io.cut_after = None
        self.assertEqual(drv.frame(600)["dpi"], 600)

    def test_a_scan_that_broke_on_its_way(self):
        io = FakeScanner()
        drv = self.connect(io)
        drv.prepare()
        io.no_signal = True
        with self.assertRaises(driver.Stopped) as caught:
            drv.frame(600)
        self.assertFalse(caught.exception.home)
        io.no_signal = False
        drv.close()
        drv.connect()
        drv.prepare()
        self.assertEqual(drv.frame(600)["dpi"], 600)

    @on_both
    def test_a_disk_that_fills(self, io, drv, of):
        def full(f, data):
            raise driver.DiskFull("cancelled; the disk is full (No space left on device)")
        drv.prepare()
        with mock.patch.object(d8, "written", full), self.assertRaises(driver.Stopped) as caught:
            drv.frame(600)
        stopped = caught.exception
        self.assertTrue(stopped.cancelled and stopped.home)
        self.assertIsInstance(stopped.__cause__, driver.DiskFull)
        self.assertEqual(self.left(), [])
        sent = len(io.sent)
        with mock.patch.object(d8, "room_problem", driver.room_problem), \
                mock.patch.object(driver.shutil, "disk_usage", return_value=mock.Mock(free=1000)), self.assertRaises(driver.Refused) as caught:
            drv.frame(600)
        self.assertEqual((caught.exception.kind, len(io.sent)), ("disk", sent))

    # what the page shows meanwhile

    @on_both
    def test_the_picture_while_the_lines_come(self, io, drv, of):
        drv.prepare()
        for dpi in (600, 1200):
            got = []
            frame = drv.frame(dpi, live=lambda first, rows: got.append((first, rows)))["frame"]
            rows = np.concatenate([r for _, r in got])
            self.assertEqual([first for first, _ in got], list(np.cumsum([0] + [len(r) for _, r in got[:-1]])))
            self.assertEqual(rows.shape, (*drv.live_shape(dpi), 3))
            step = dpi // e.LIVE_DPI
            self.assertEqual(rows.shape[:2], tuple(-(-n // step) for n in frame.shape[:2]))
            want = frame[::step].reshape(len(rows), -1, step, 3).mean(2)
            np.testing.assert_allclose(rows, want, atol=1)

        def broken(first, rows):
            raise RuntimeError("the page is gone")
        self.assertEqual(drv.frame(600, live=broken)["dpi"], 600)

    def test_the_colours_of_that_picture_lie_on_each_other(self):
        for dpi in (600, 3600, 7200):
            with self.subTest(dpi=dpi), tempfile.TemporaryDirectory() as tmp:
                window = m.OF8200I.windows[dpi]._replace(lines=20 * dpi // 300 + 5)
                raw = film(window.lines, window.pixels)
                got, path = [], Path(tmp) / "pass.raw"
                live = e.Live(path, window, lambda first, rows: got.append(rows))
                with path.open("wb") as f:
                    for part in np.array_split(np.frombuffer(raw.tobytes(), "u1"), 7):  # pieces that are no whole lines
                        f.write(part.tobytes())
                        f.flush()
                        live.more()
                live.close()
                step, k = dpi // 300, e.rows_apart(dpi)
                self.assertEqual(np.concatenate(got).shape, (*e.Live.shape(window), 3))
                for r, row in enumerate(np.concatenate(got)):
                    for c in range(3):
                        line = raw[r * step + c * k, : len(row) * step, c].reshape(-1, step).mean(1)
                        np.testing.assert_allclose(row[:, c], line, atol=1)

    def test_the_buttons_and_the_carriage(self):
        io = FakeScanner()
        drv = self.connect(io)
        self.assertEqual(drv.buttons, {0x08: "quickscan", 0x40: "intelliscan"})
        self.assertEqual({e.BUTTON_ROUND[name] for name in drv.buttons.values()}, {"preview", "scan"})
        io.signals = [(0.0, 0x04), (0.0, 0x08), (0.0, 0x40)]
        self.assertEqual([drv.button(50) for _ in range(4)], [None, 0x08, 0x40, None])
        self.assertEqual(FakeDriver(m.OF8300I).buttons, drv.buttons)


class FakeDriver(e.ByHand):
    def __init__(self, of):
        self.of = of


class Simulated(unittest.TestCase):
    """The simulated scanner of both models against the calls of the real driver."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.raw = Path(tmp.name) / "stored.raw"
        size = 48
        self.raw.write_bytes(film(10200 // size + 1, frames.WIDTH // size).repeat(size, 0).repeat(size, 1).tobytes())

    def made(self, key: str):
        drv = simulated.SimulatedDriver8200i(self.raw, seconds=0.02, model=key)
        drv.connect()
        return (drv,)

    def test_it_has_the_calls_of_the_driver(self):
        import inspect
        for name in ("frame", "prepare", "start", "stage", "status", "button"):
            real, played = (list(inspect.signature(getattr(c, name)).parameters) for c in (e.Driver8200i, simulated.SimulatedDriver8200i))
            self.assertEqual(real, played, name)

    @on_both
    def test_frames(self, drv):
        self.assertEqual(drv.stage()["stage"], "cold")
        drv.prepare()
        of, got = drv.of, {}
        for dpi in (d for d in (600, 1200, 1800, 3600) if d in drv.windows):
            rows = []
            got[dpi] = drv.frame(dpi, live=lambda first, r, rows=rows: rows.append(r))["frame"]
            self.assertEqual(got[dpi].shape, (drv.windows[dpi].lines - e.lines_lost(dpi), drv.windows[dpi].pixels, 3))
            self.assertEqual(np.concatenate(rows).shape, (*drv.live_shape(dpi), 3))
        infra = drv.frame(1200, infrared=True)["frame"]
        self.assertTrue(e.stands(got[600], got[3600], 3600, of))
        quick, first = (e.advise(got[dpi], dpi, 1, of)["advised"] for dpi in (600, 1200))
        self.assertAlmostEqual(quick, first, delta=0.1)
        block, window = e.as_pass(got[1200], 1200, of)
        inside = block[window[0]: window[1], window[2]: window[3]]
        self.assertGreater(np.percentile(inside[:, :6, 2], 50), 1000)   # film to the edges
        self.assertEqual(e.infrared_layer(infra, got[3600])[0].shape, got[3600].shape[:2])
        longer = drv.frame(1200, 1.5)["frame"]
        clear = longer < 60000
        np.testing.assert_allclose(e.at_one(longer, 1.5, of)[clear], got[1200][clear], atol=2)

    @on_both
    def test_failures_asked_for(self, drv):
        drv.prepare()
        drv.fail("stopped", infrared=True)
        drv.fail("home")
        drv.fail("disk")
        for cancelled, cause in ((False, type(None)), (True, driver.DiskFull)):
            with self.assertRaises(driver.Stopped) as caught:
                drv.frame(1200)
            self.assertEqual((caught.exception.cancelled, caught.exception.home, type(caught.exception.__cause__)), (cancelled, True, cause))
        self.assertEqual(drv.frame(1200)["dpi"], 1200)
        with self.assertRaises(driver.Stopped) as caught:
            drv.frame(1200, infrared=True)
        self.assertTrue(caught.exception.cancelled and caught.exception.home)
        drv.fail("away")
        with self.assertRaises(driver.Stopped) as caught:
            drv.frame(1200)
        self.assertFalse(caught.exception.home)
        drv.close()  # the scanner stays as it is
        drv.connect()
        drv.comes_home = False
        with self.assertRaises(driver.Refused) as caught:
            drv.prepare()
        self.assertEqual((str(caught.exception), drv.way_out), (e.AWAY, e.SWITCH))
        drv.switch()
        drv.prepare()
        self.assertEqual(drv.frame(1200)["dpi"], 1200)


class AFilmThroughTheStation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        (self.dir / "stored.raw").write_bytes(film(12000, frames.WIDTH).tobytes())
        self.station = scanner.Station(lambda report: simulated.SimulatedDriver8200i(self.dir / "stored.raw", report, 0.05),
                                       self.dir / "scans")

    def scan(self, dpi, exposure=1):
        self.assertTrue(self.station.frame({"dpi": dpi, "exposure": exposure, "mirror": False}))
        return wait(self.station)

    def test_connect_preview_and_three_frames(self):
        (self.dir / "scans").mkdir()
        (self.dir / "scans" / scanner.PREFS_FILE).write_text(json.dumps({"infrared": False}))
        self.station.prepare()
        s = wait(self.station)
        self.assertTrue(s["by_hand"])
        self.assertIs(s["holder"], True)
        preview = Path(self.scan(600)["last_scan"])
        folders = [Path(self.scan(1200)["last_scan"]) for _ in range(3)]
        self.assertNotEqual(preview, folders[0])
        self.assertEqual(len(set(folders)), 1)
        out = folders[0]
        windows = json.loads((out / "cut.json").read_text())["windows"]
        about = json.loads((out / "pass.json").read_text())
        listed = json.loads((out / "scan.json").read_text())
        self.assertEqual(len(windows), 3)
        self.assertEqual((about["line_pixels"], about["dpi"]), (frames.WIDTH, 1200))
        self.assertEqual((out / "pass.raw").stat().st_size, about["lines"] * frames.WIDTH * 6)
        self.assertEqual([f["number"] for f in listed["frames"]], [1, 2, 3])
        self.assertEqual(listed["model"], "8200i")
        for a, b in zip(windows, windows[1:]):
            self.assertLessEqual(a[1] + max(frames.shift(1200)), b[0])
        # another resolution, or New strip: a scan of its own; back at the one before, the film goes on
        fine = Path(self.scan(3600)["last_scan"])
        self.assertNotEqual(fine, out)
        self.assertEqual([Path(self.scan(dpi)["last_scan"]) for dpi in (1200, 3600)], [out, fine])
        self.station.new_strip()
        self.assertNotEqual(Path(self.scan(1200)["last_scan"]), out)

    def ready(self, **stored):
        """The Station on a film of `stored` frames, connected, without infrared; every pass asked of the scanner is noted."""
        (self.dir / "scans").mkdir()
        (self.dir / "scans" / scanner.PREFS_FILE).write_text(json.dumps({"infrared": False}))
        self.station.prepare()
        wait(self.station)
        drv, asked = self.station._driver, []
        real = drv.frame

        def frame(dpi, exposure=1, progress=None, infrared=False, **more):
            asked.append((dpi, exposure))
            got = real(dpi, exposure, progress, infrared, **more)
            lines, pixels = got["frame"].shape[:2]
            base = stored["bases"][min(drv.at, len(stored["bases"]) - 1)]
            return {**got, "frame": exposed(negative(lines, pixels, base, seed=drv.at), exposure, 20)}
        drv.frame = frame
        return drv, asked

    def go(self, **options):
        self.assertTrue(self.station.frame({"dpi": 1200, "exposure": "auto", **options}))
        s = wait(self.station)
        self.assertIsNone(s["error"])
        return s

    def test_auto_takes_the_exposure_of_the_preview(self):
        _, asked = self.ready(bases=[(32000, 15000, 8600)])
        s = self.go(dpi=600, exposure=1)
        advised = s["advice"]["advised"]
        self.assertGreater(advised, 1.5)
        s = self.go()
        self.assertEqual(asked, [(600, 1), (1200, advised)])
        self.assertIsNone(s["advice"])  # it was that frame's
        listed = json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"]
        self.assertEqual((listed[0]["exposure"], listed[0]["passes"]), (advised, [advised]))

    def test_auto_without_a_preview_measures_first(self):
        _, asked = self.ready(bases=[(32000, 15000, 8600), (16000, 9000, 6000)])
        self.go()
        self.go()
        self.assertEqual([dpi for dpi, _ in asked], [600, 1200, 600, 1200])
        self.assertGreater(asked[3][1], 1.5 * asked[1][1])

    def test_the_holder_pushed_on_after_the_preview(self):
        """The exposure was another frame's: seen on the first pass, measured anew, the frame scanned again."""
        drv, asked = self.ready(bases=[(12000, 9000, 6000), (32000, 15000, 8600)])
        self.go(dpi=600, exposure=1)
        drv.pushed()
        s = self.go()
        self.assertEqual([dpi for dpi, _ in asked], [600, 1200, 600, 1200])
        self.assertLess(asked[3][1], asked[1][1])
        self.assertEqual(s["last_frames"], 1)

    def test_optiscan(self):
        _, asked = self.ready(bases=[(32000, 15000, 8600)])
        self.go(dpi=600, exposure=1)
        s = self.go(colours=True)
        self.assertEqual(len(asked), 4)
        entry = json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"][0]
        self.assertEqual(entry["passes"], [x for _, x in asked[1:]])
        self.assertEqual(entry["joined"], 3)
        self.assertEqual(entry["fill"]["each"], entry["passes"])
        self.assertIn("OptiScan", s["message"])

    def test_an_exposure_typed_is_kept(self):
        _, asked = self.ready(bases=[(32000, 15000, 8600)])
        self.go(exposure=1.2)
        self.assertEqual(asked, [(1200, 1.2)])

    def test_infrared_beside_the_frames(self):
        """Infrared capture on (the setting's default): infrared.raw as long as pass.raw; off: none, and a frame without
        one in a scan that has it is clear film there."""
        (self.dir / "scans").mkdir()
        prefs = self.dir / "scans" / scanner.PREFS_FILE
        self.station.prepare()
        wait(self.station)
        out = Path(self.scan(1200)["last_scan"])
        ir = out / "infrared.raw"
        self.assertEqual(ir.stat().st_size, (out / "pass.raw").stat().st_size // 3)
        entry = json.loads((out / "scan.json").read_text())["frames"][0]
        self.assertIn("infrared_moved", entry)
        self.assertEqual(entry["infrared_dpi"], 1200)
        prefs.write_text(json.dumps({"infrared": False}))
        self.scan(1200)
        self.assertEqual(ir.stat().st_size, (out / "pass.raw").stat().st_size // 3)
        about = json.loads((out / "pass.json").read_text())
        stored = np.fromfile(ir, dtype="<u2").reshape(about["lines"], frames.WIDTH)
        second = json.loads((out / "cut.json").read_text())["windows"][1]
        self.assertTrue((stored[second[0]:second[1]] == 65535).all())

    def test_black_and_white_film_gets_no_infrared_pass(self):
        """Neither after the preview nor with the scan, and the infrared of a preview made before Film was set is not used."""
        _, asked = self.infrared_asked()
        prefs = self.dir / "scans" / scanner.PREFS_FILE
        prefs.parent.mkdir(exist_ok=True)
        self.assertTrue(self.scan(600)["infrared_ready"])
        prefs.write_text(json.dumps({"film": "bw"}))
        s = self.scan(1200)
        self.assertFalse((Path(s["last_scan"]) / "infrared.raw").exists())
        self.assertNotIn("infrared", self.entry(s))  # not "missing": none was wanted
        self.assertNotIn("without infrared", s["message"] or "")
        self.assertFalse(self.scan(600)["infrared_ready"])
        self.assertEqual(asked, [(600, False), (1200, True), (1200, False), (600, False)])
        prefs.write_text(json.dumps({"film": "positive"}))  # a slide is dyes, as a colour negative
        self.scan(1200)
        self.assertEqual(asked[-2:], [(1200, False), (1200, True)])

    def test_the_infrared_pass_is_at_1200_whatever_the_frame(self):
        self.station.prepare()
        wait(self.station)
        drv, asked = self.station._driver, []
        real = drv.frame
        drv.frame = lambda dpi, exposure=1, progress=None, infrared=False, **more: asked.append((dpi, infrared)) or real(dpi, exposure, progress, infrared, **more)
        for dpi in (1200, 3600):
            out = Path(self.scan(dpi)["last_scan"])
            self.assertEqual((out / "infrared.raw").stat().st_size, (out / "pass.raw").stat().st_size // 3)
        self.assertEqual(asked, [(1200, False), (1200, True), (3600, False), (1200, True)])

    def infrared_asked(self):
        self.station.prepare()
        wait(self.station)
        drv, asked = self.station._driver, []
        real = drv.frame

        def frame(dpi, exposure=1, progress=None, infrared=False, **more):
            asked.append((dpi, infrared))
            return real(dpi, exposure, progress, infrared, **more)
        drv.frame = frame
        return drv, asked

    def entry(self, s):
        return json.loads((Path(s["last_scan"]) / "scan.json").read_text())["frames"][-1]

    def test_the_infrared_of_the_preview_serves_the_scan(self):
        # a film with something to tell it by: noise of single pixels is another picture at every resolution
        size = 48
        blocks = film(12000 // size, frames.WIDTH // size).repeat(size, 0).repeat(size, 1)
        (self.dir / "stored.raw").write_bytes(blocks.tobytes())
        _, asked = self.infrared_asked()
        self.assertTrue(self.scan(600)["infrared_ready"])
        s = self.scan(3600)
        self.assertEqual(asked, [(600, False), (1200, True), (3600, False)])
        self.assertEqual(self.entry(s)["infrared_from"], "preview")
        out = Path(s["last_scan"])
        self.assertEqual((out / "infrared.raw").stat().st_size, (out / "pass.raw").stat().st_size // 3)
        self.assertFalse(s["infrared_ready"])  # it was that frame's
        self.assertEqual(self.entry(self.scan(3600))["infrared_from"], "scan")

    def test_the_holder_moved_after_the_preview_needs_another_infrared(self):
        drv, asked = self.infrared_asked()
        self.scan(600)
        drv.pushed()
        s = self.scan(1200)
        self.assertEqual(asked, [(600, False), (1200, True), (1200, False), (1200, True)])
        self.assertEqual(self.entry(s)["infrared_from"], "scan")

    def test_a_stop_in_the_infrared_keeps_the_preview(self):
        drv, _ = self.infrared_asked()
        real = drv.frame

        def stopped(dpi, exposure=1, progress=None, infrared=False, **more):
            if infrared:
                raise scanner.Stopped("cancelled in the pass", cancelled=True, home=True, lines=1, of_lines=2)
            return real(dpi, exposure, progress, infrared, **more)
        drv.frame = stopped
        s = self.scan(600)
        self.assertTrue((Path(s["last_scan"]) / "pass.raw").exists())
        self.assertIsNotNone(s["advice"])
        self.assertIsNone(s["error"])
        self.assertFalse(s["infrared_ready"])

    def test_a_holder_that_was_moved_is_told(self):
        rng = np.random.default_rng(8)
        w, p = d8.WINDOWS[1200], d8.WINDOWS[600]
        coarse = np.kron(rng.uniform(4000, 30000, (180, 260)), np.ones((8, 8)))  # the film at 1200
        top, left = (w.feed - p.feed) * 1200 // 14400, (w.first - p.first) * 1200 // 7200
        for moved, same in ((0, True), (6, False), (300, False)):
            with self.subTest(moved=moved):
                fine = coarse[100 + top + moved:, 100 + left:][:1140, :1660]
                seen = coarse[100:, 100:][:1200, :1728].reshape(600, 2, 864, 2).mean((1, 3))
                three = lambda x: np.repeat(x[..., None], 3, 2).astype("<u2")  # noqa: E731
                self.assertEqual(e.stands(three(seen), three(fine), 1200), same)

    def test_refused_options(self):
        self.station.prepare()
        wait(self.station)
        for options in ({"dpi": 2400}, {"dpi": 1200, "exposure": 9}, {"dpi": 7200, "exposure": 5}, {"dpi": 1200, "exposure": "long"},
                        {"dpi": 600, "exposure": 2}, {"dpi": 1200, "mirror": 1}, {"dpi": 1200, "colours": 1}, {"dpi": 7200, "colours": True}):
            with self.subTest(**options):
                self.assertTrue(self.station.frame(options))
                self.assertEqual(self.station.snapshot()["error"]["kind"], "refused")
        self.assertFalse((self.dir / "scans").exists() and any((self.dir / "scans").iterdir()))

    def test_a_scanner_started_elsewhere_is_not_scanned(self):
        class Elsewhere(simulated.SimulatedDriver8200i):
            closed = 0

            def prepare(self, say=None):  # as Driver8200i.prepare in a build without the step that starts it again
                if self.state == "started" and not self.started_here:
                    raise driver.Refused(e.STARTED_ELSEWHERE, "state")
                return super().prepare(say)

            def close(self):
                self.closed += 1
                super().close()
        station = scanner.Station(lambda report: Elsewhere(self.dir / "stored.raw", report, 0.05), self.dir / "s3")
        station.connect()
        wait(station)
        station._driver.state = "started"  # as another program left it
        station.prepare()
        s = wait(station)
        self.assertEqual(s["error"], {"kind": "refused", "text": e.STARTED_ELSEWHERE})
        self.assertIsNot(s["holder"], True)
        station._driver.switch()  # what it asks for: the next Connect opens the scanner anew
        station.prepare()
        s = wait(station)
        self.assertEqual((s["error"], s["holder"], station._driver.closed), (None, True, 1))

    def test_another_scanning_program_runs(self):
        for program in ("VueScan", "SilverFast", "QuickScan Plus"):
            with self.subTest(program):
                d = driver.Driver(open_io=lambda: self.fail("opened"), app_running=lambda p=program: p)
                with self.assertRaises(driver.VendorAppRunning) as caught:
                    d.connect()
                self.assertEqual(caught.exception.program, program)

    def test_process_names(self):
        from unittest import mock
        for output, want in (("launchd\nVueScan\n", "VueScan"), ("/Applications/SilverFast 9/SilverFast 9.app/x\n", "SilverFast"),
                             ("QuickScan Plus\n", "QuickScan Plus"), ("launchd\nPython\n", "")):
            with self.subTest(output), mock.patch.object(driver.subprocess, "run", return_value=mock.Mock(stdout=output)):
                self.assertEqual(driver.scan_app_running(), want)

    def test_a_scanner_that_takes_a_strip_is_asked_for_no_frame(self):
        station = scanner.Station(lambda report: simulated.SimulatedDriver(self.dir / "stored.raw", report, 0.05, 0.01), self.dir / "s2")
        station.prepare()
        wait(station)
        station.frame({"dpi": 1200})
        self.assertEqual(station.snapshot()["error"]["text"], "This scanner takes a strip of film: Preview, then Scan these frames.")


if __name__ == "__main__":
    unittest.main()
