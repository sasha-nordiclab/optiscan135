"""Frames and the holder found by the picture (optiscan/film/framefind.py).

Drawn maps always; the stored passes of local/ (not in the repository) when they are there: our 135 with the strip
holder, and a 135i owner's VueScan preview of a strip holder with its bars cut and three panoramic frames in it.
"""

import json
import mmap
import tempfile
import unittest
from pathlib import Path

import numpy as np

from optiscan.film import framefind, frames, meter
from optiscan.plustek import models
from optiscan.plustek.chip import session

ROOT = Path(__file__).resolve().parents[2]
SCANS = ROOT / "local" / "scans"
PANORAMA = ROOT / "local" / "owners" / "135i-alfonscarpio" / "panorama"
TOGETHER = PANORAMA.parent / "run4" / "pano" / "20261225-171228" / "pass.raw"

MM = 300 / 25.4      # lines of the map in a mm
ACROSS = 225 / 25.4  # columns in a mm
HOLDER, BASE, LIGHT = 60.0, 20000.0, 65535.0


def a_map(openings, length=255.0, holes=4, channel=(6.6, 31.2), seed=1):
    """A map of a pass: the tab with its holes and the open light past the holder, then the holder, and in its
    channel what `openings` say: (from mm, to mm, what), what being a level, "light", or a list of (mm, level) pieces
    laid one after another."""
    rng = np.random.default_rng(seed)
    lines, columns = round(length * MM), round(36.6 * ACROSS)
    m = rng.uniform(0.5, 1.5, (lines, columns)).astype(np.float32) * HOLDER
    c0, c1 = round(channel[0] * ACROSS), round(channel[1] * ACROSS)
    if holes is not None:
        m[: round(5 * MM)] = LIGHT                               # past the end of the holder
        m[: round(14 * MM), : round(3 * ACROSS)] = LIGHT         # and along its side
        for i in range(holes):
            y = round((8 + i * 5.5) * ACROSS)
            m[round(7 * MM) : round(12 * MM), y : y + round(3 * ACROSS)] = LIGHT
    for a, b, what in openings:
        pieces = what if isinstance(what, list) else [(b - a, what)]
        at = a
        for size, level in pieces:
            x0, x1 = round(at * MM), round((at + size) * MM)
            if level == "light":
                m[x0:x1, c0:c1] = LIGHT
            else:
                m[x0:x1, c0:c1] = level * rng.uniform(0.55, 1.0, (x1 - x0, c1 - c0))
            at += size
    return m


def picture(mm):
    return (mm, BASE * 0.6)


def gap(mm=2.0):
    return (mm, BASE * 1.7)  # clear film: above every picture sample (BASE * 0.6 * 1.0 at most)


STRIP = [(25 + i * 38.0, 25 + i * 38.0 + 36, BASE * 0.6) for i in range(6)]


def lengths(found):
    return [round((f.last - f.first) / MM) for f in found.frames]


class Drawn(unittest.TestCase):
    def test_the_strip_holder_shows_six_windows_and_four_holes(self):
        found = framefind.find(a_map(STRIP))
        self.assertEqual((found.holder, found.holes, len(found.frames)), (framefind.STRIP, 4, 6))
        self.assertEqual(lengths(found), [36] * 6)
        self.assertTrue(all(f.start == f.end == "holder" and f.confidence >= 0.8 for f in found.frames))
        self.assertGreaterEqual(found.holder_confidence, 0.8)
        self.assertEqual(found.gaps, [])

    def test_the_channel_is_where_the_film_lies_across(self):
        found = framefind.find(a_map(STRIP))
        self.assertAlmostEqual(found.channel[0] / ACROSS, 6.6, delta=0.3)
        self.assertAlmostEqual(found.channel[1] / ACROSS, 31.2, delta=0.3)

    def test_an_open_channel_is_cut_at_the_gaps_of_the_film(self):
        film = [(25, 0, [picture(58), gap(), picture(58), gap(1.5), picture(58)])]
        film[0] = (25, 25 + 58 * 3 + 3.5, film[0][2])
        found = framefind.find(a_map(film))
        self.assertEqual(found.holder, framefind.OPEN)
        self.assertEqual(lengths(found), [58, 58, 58])
        self.assertEqual([(f.start, f.end) for f in found.frames], [("holder", "gap"), ("gap", "gap"), ("gap", "holder")])
        self.assertEqual(len(found.gaps), 2)
        self.assertTrue(any("panorama holder" in n for n in found.notes))

    def test_frames_of_different_lengths_in_an_open_channel(self):
        film = [(25, 25 + 65 + 2 + 36 + 2 + 65, [picture(65), gap(), picture(36), gap(), picture(65)])]
        found = framefind.find(a_map(film))
        self.assertEqual((found.holder, lengths(found)), (framefind.OPEN, [65, 36, 65]))

    def test_where_the_film_ends_the_channel_is_open_light_and_no_frame(self):
        film = [(25, 225, [(5, "light"), picture(58), gap(), picture(58), (77, "light")])]
        found = framefind.find(a_map(film))
        self.assertEqual(lengths(found), [58, 58])
        self.assertEqual((found.frames[0].start, found.frames[-1].end), ("light", "light"))
        self.assertEqual(found.holder, framefind.OPEN)

    def test_a_gap_that_clipped_is_still_a_gap(self):
        film = [(25, 25 + 58 + 2 + 58, [picture(58), (2, "light"), picture(58)])]
        found = framefind.find(a_map(film))
        self.assertEqual(len(found.openings), 1)
        self.assertEqual(found.holder, framefind.OPEN)

    def test_half_frames_in_the_windows_of_the_strip_holder(self):
        halves = [(a, b, [picture(17.5), gap(1.0), picture(17.5)]) for a, b, _ in STRIP]
        found = framefind.find(a_map(halves))
        self.assertEqual((found.holder, len(found.frames)), (framefind.STRIP, 12))
        self.assertTrue(all(abs(v - 17.5) <= 1 for v in lengths(found)))

    def test_a_dark_place_clear_from_side_to_side_does_not_cut_a_picture(self):
        # the first picture has a clear band 17 mm in: with it two odd pieces, without it the film's own length
        first = [picture(17), gap(2.0), picture(39)]
        film = [(25, 25 + 58 * 3 + 4, first + [gap(), picture(58), gap(), picture(58)])]
        found = framefind.find(a_map(film))
        self.assertEqual(lengths(found), [58, 58, 58])
        self.assertLess(found.frames[0].confidence, found.frames[1].confidence)

    def test_a_clear_band_near_the_end_of_an_opening_is_not_a_gap(self):
        windows = [(a, b, [gap(0.4), picture(35.2), gap(0.4)]) for a, b, _ in STRIP]
        found = framefind.find(a_map(windows))
        self.assertEqual((len(found.frames), found.gaps), (6, []))

    def cut(self, *pieces, start=20, **how):
        return framefind.find(a_map([(start, start + sum(p[0] for p in pieces), list(pieces))]), **how)

    def assertCut(self, want, *pieces, **how):
        got = lengths(self.cut(*pieces, **how))
        self.assertEqual(len(got), len(want), got)
        self.assertTrue(all(abs(g - w) <= 1 for g, w in zip(got, want)), got)

    def test_the_length_and_the_number_of_the_frames_follow_from_the_breaks(self):
        def row(length, count, between=2.0):
            return [p for _ in range(count) for p in (picture(length), gap(between))][:-1]
        for name, want, pieces in (
            ("six 36", [36] * 6, row(36, 6, 1.5)),
            ("five 24", [24] * 5, row(24, 5)),
            ("eight half frames", [17.6] * 8, row(17.6, 8, 1.2)),
            ("three 65", [65] * 3, row(65, 3)),
            ("a length no camera is known for", [45] * 4, row(45, 4)),
            ("two of 100", [100, 100], row(100, 2)),
            ("mixed", [36, 65, 36], [picture(36), gap(), picture(65), gap(), picture(36)]),
            ("cut through at both ends", [22, 36, 36, 25], [picture(22), gap(), *row(36, 2), gap(), picture(25)]),
        ):
            with self.subTest(name):
                self.assertCut(want, *pieces)

    def test_film_without_a_break_is_one_frame_up_to_the_whole_holder(self):
        for length in (65, 130, 200):
            with self.subTest(length=length):
                self.assertCut([length], picture(length))
        self.assertCut([180], picture(180), (40, "light"))
        self.assertCut([200], picture(60), gap(12), picture(128))  # with a clear band across, wider than a gap

    def test_a_clear_band_in_a_lone_panorama_is_no_break(self):
        self.assertCut([65], picture(31), gap(3), picture(31))
        self.assertCut([65, 65], picture(65), gap(), picture(31), gap(3), picture(31))

    def test_a_gap_of_a_few_lines_is_a_break_where_it_leaves_known_lengths(self):
        self.assertCut([65, 65], picture(65), gap(0.4), picture(65))
        self.assertCut([200], picture(90), gap(0.4), picture(109.6))

    def test_a_dark_side_of_a_picture_beside_the_gap_belongs_to_it(self):
        self.assertCut([65, 65], picture(55), gap(12), picture(65))

    def test_blank_film_is_no_frame(self):
        self.assertCut([36] * 4, picture(36), gap(), picture(36), gap(40), picture(36), gap(), picture(36))
        self.assertCut([65, 65], gap(14), picture(65), gap(), picture(65), gap(20))

    def test_blank_film_longer_than_the_pictures_is_no_frame_either(self):
        """The usual line was the blank film itself then, nothing stood out as clear, and all of it came out as one frame."""
        for blank in (60, 90, 120):
            with self.subTest(blank=blank):
                self.assertCut([36, 36], picture(36), gap(), picture(36), gap(blank))
                self.assertCut([36, 36], gap(blank), picture(36), gap(), picture(36))
        self.assertCut([180], picture(80), gap(100))  # no break beside it: it may be the dark side of the picture
        self.assertCut([200], gap(200))

    def test_a_piece_of_a_neighbour_at_the_end_is_left_out(self):
        self.assertCut([65, 65], picture(7), gap(), picture(65), gap(), picture(65), gap(), picture(9))

    def test_a_dark_place_with_ragged_edges_does_not_cut_a_long_picture(self):
        """Its edges are not straight, those of a break are (_straight)."""
        def film(ragged):
            m = a_map([(20, 220, [picture(90), gap(2.0), picture(108)])])
            if ragged:
                rng, c0, c1 = np.random.default_rng(4), round(6.6 * ACROSS), round(31.2 * ACROSS)
                for c in range(c0, c1):
                    m[round(110 * MM) - rng.integers(0, 30) : round(112 * MM) + rng.integers(0, 30), c] = BASE * 1.6
            return lengths(framefind.find(m))
        self.assertEqual(len(film(False)), 2)
        self.assertEqual(len(film(True)), 1)

    def test_a_dark_band_across_a_panorama_on_slide_film(self):
        self.assertCut([65], picture(31), (3, HOLDER), picture(31), negative=False)
        self.assertCut([65, 65], picture(65), (2, HOLDER), picture(65), negative=False)

    def test_light_brighter_than_the_film_at_its_ends_is_not_taken_for_clear_film(self):
        """A preview put together frame by frame has such lines: four frames came out as one of 160 mm (2026-12-25)."""
        m = a_map([(20, 200, [(30, "light"), picture(36), gap(), picture(36), gap(), picture(36), (38, "light")])])
        c0, c1 = round(6.6 * ACROSS), round(31.2 * ACROSS)
        for a, b in ((47, 50), (162, 165)):
            m[round(a * MM) : round(b * MM), c0:c1] = 52000
        found = framefind.find(m)
        self.assertEqual(lengths(found), [36] * 3)
        self.assertEqual((found.frames[0].start, found.frames[-1].end), ("light", "light"))

    def test_slide_film_needs_no_gap_search(self):
        film = [(25 + i * 38.0, 25 + i * 38.0 + 36, BASE * 0.6) for i in range(5)]  # the gaps are as dark as a bar
        found = framefind.find(a_map(film), negative=False)
        self.assertEqual(len(found.frames), 5)

    def test_one_hole_is_the_slide_holder(self):
        mounts = [(30 + i * 52.0, 30 + i * 52.0 + 34.5, BASE * 0.3) for i in range(4)]
        found = framefind.find(a_map(mounts, holes=1), negative=False)
        self.assertEqual((found.holder, found.holes, len(found.frames)), (framefind.SLIDES, 1, 4))

    def test_wide_spaced_openings_without_a_tab_are_taken_for_slides_with_little_confidence(self):
        mounts = [(30 + i * 52.0, 30 + i * 52.0 + 34.5, BASE * 0.3) for i in range(4)]
        found = framefind.find(a_map(mounts, holes=None), negative=False)
        self.assertEqual((found.holder, found.holes), (framefind.SLIDES, None))
        self.assertLess(found.holder_confidence, 0.5)

    def test_a_dense_frame_is_still_film(self):
        dense = [(a, b, BASE * (0.07 if i == 0 else 0.6)) for i, (a, b, _) in enumerate(STRIP)]
        found = framefind.find(a_map(dense))
        self.assertEqual(lengths(found), [36] * 6)

    def test_nothing_in_the_holder(self):
        found = framefind.find(a_map([]))
        self.assertEqual((found.frames, found.openings), ([], []))

    def test_an_empty_strip_holder_is_open_light_in_every_window(self):
        found = framefind.find(a_map([(a, b, "light") for a, b, _ in STRIP]))
        self.assertEqual(found.frames, [])


def a_pass(windows, dpi=300):
    """Samples of a whole pass at `dpi` with film in the given windows of frames.WINDOWS."""
    lines = session.pass_lines(dpi)
    data = np.full((lines, frames.WIDTH, 3), 60, dtype="<u2")
    lag = frames.shift(dpi)
    rng = np.random.default_rng(2)
    for i in windows:
        a, b = (round(v * dpi / frames.DPI + frames.late(dpi)) for v in frames.WINDOWS[i])
        film = (12000 * rng.uniform(0.6, 1.0, (b - a, frames.ACROSS[1] - frames.ACROSS[0]))).astype("<u2")
        for c in range(3):
            data[a + lag[c] : b + lag[c], frames.ACROSS[0] : frames.ACROSS[1], c] = film
    return frames.words(data.tobytes())


class APass(unittest.TestCase):
    def test_the_windows_are_those_of_find_windows(self):
        samples = a_pass(range(6))
        found = framefind.find_frames(samples, 300)
        old = frames.find_windows(samples, 300)
        self.assertEqual((found.holder, found.fallback, len(found.frames)), (framefind.STRIP, False, 6))
        for new, was in zip(found.windows(), old):
            self.assertLessEqual(max(abs(new[0] - was[0]), abs(new[1] - was[1])), 2)
            self.assertLessEqual(max(abs(new[2] - was[2]), abs(new[3] - was[3])), 16)

    def test_a_holder_that_lies_off_along_the_film_takes_its_frames_with_it(self):
        """find_windows looks 0.85 mm to either side; farther off the frames kept the usual lines (issue 29)."""
        samples = a_pass(range(6))
        usual = frames.find_windows(samples, 300)
        for mm in (-2.0, 0.6, 1.3, 2.6):
            with self.subTest(mm=mm):
                n = round(mm * 300 / 25.4)
                moved = np.roll(np.asarray(samples).reshape(-1, frames.WIDTH, 3), n, axis=0).ravel()
                windows, about = framefind.frame_windows(frames.words(memoryview(np.ascontiguousarray(moved))), 300)
                self.assertEqual(len(windows), 6)
                self.assertEqual("along" in about, abs(mm) > 1)
                for new, was in zip(windows, usual):
                    self.assertLessEqual(max(abs(new[0] - n - was[0]), abs(new[1] - n - was[1])), 2)

    def test_the_frames_of_a_135i_and_of_the_command_go_with_the_holder_too(self):
        samples, n = a_pass(range(6)), 15
        moved = np.ascontiguousarray(np.roll(np.asarray(samples).reshape(-1, frames.WIDTH, 3), n, axis=0).ravel())
        for windows, was in ((meter.frame_windows(frames.words(memoryview(moved)), 300, model=models.OF135I)[0],
                              meter.frame_windows(samples, 300, model=models.OF135I)[0]),):
            self.assertEqual(len(windows), 6)
            for new, old in zip(windows, was):
                self.assertLessEqual(max(abs(new[0] - n - old[0]), abs(new[1] - n - old[1])), 2)
        said = []
        with tempfile.TemporaryDirectory() as t:
            frames.save(frames.words(memoryview(moved)), Path(t), report=said.append, dpi=300)
        for text, old in zip(said, frames.find_windows(samples, 300)):
            first = int(text.split("lines ")[1].split("-")[0])
            self.assertLessEqual(abs(first - n - old[0]), 2)
        self.assertEqual(len(said), 6)

    def test_a_window_too_dark_to_see_is_put_at_its_known_place(self):
        found = framefind.find_frames(a_pass([0, 1, 3, 4, 5]), 300)
        self.assertEqual(len(found.frames), 6)
        self.assertEqual([f.start for f in found.frames].count("grid"), 1)
        self.assertEqual(found.frames[2].start, "grid")
        self.assertLess(found.frames[2].confidence, 0.5)

    def test_a_dark_window_is_kept_on_a_strip_that_ends_inside_a_window(self):
        for share in (0.25, 0.5, 0.8):
            data = np.frombuffer(a_pass([0, 1, 3, 4, 5]), dtype="<u2").reshape(-1, frames.WIDTH, 3).copy()
            a, b = (round(v * 300 / frames.DPI + frames.late(300)) for v in frames.WINDOWS[5])
            ends = round(a + share * (b - a))
            for c, lag in enumerate(frames.shift(300)):
                data[ends + lag : b + lag, frames.ACROSS[0] : frames.ACROSS[1], c] = 65535
            with self.subTest(share=share):
                found = framefind.find_frames(frames.words(data.tobytes()), 300)
                self.assertEqual(len(found.frames), 6)
                self.assertEqual(found.frames[2].start, "grid")
                self.assertAlmostEqual(found.frames[5].last, ends, delta=4)

    def test_the_open_light_of_empty_windows_is_no_film_base(self):
        data = np.frombuffer(a_pass(range(6)), dtype="<u2").reshape(-1, frames.WIDTH, 3).copy()
        spans = [[round(v * 300 / frames.DPI + frames.late(300)) for v in w] for w in frames.WINDOWS]
        whole = meter.measure(frames.words(data.tobytes()), 300)
        for c, lag in enumerate(frames.shift(300)):
            for a, b in spans[4:]:
                data[a + lag : b + lag, frames.ACROSS[0] : frames.ACROSS[1], c] = 65535
        got = meter.measure(frames.words(data.tobytes()), 300)
        self.assertEqual([bool(m.get("empty")) for m in got["found"]["frames"]], [False] * 4 + [True] * 2)
        self.assertLess(max(got["base"]), 13000)
        self.assertEqual(got["exposure"], whole["exposure"])

    def test_nothing_found_gives_the_fixed_windows_and_says_so(self):
        samples = a_pass([])
        found = framefind.find_frames(samples, 300)
        self.assertTrue(found.fallback)
        self.assertEqual(found.windows(), [tuple(w) for w in frames.find_windows(samples, 300)])


def stored(raw: Path):
    """(samples, dpi, width, across dpi or None, close) of a stored pass."""
    side = raw.with_suffix(".json")
    info = json.loads(side.read_text()) if side.exists() else {}
    width = int(info.get("line_pixels", frames.WIDTH))
    f = open(raw, "rb")
    mm = mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ)
    samples = frames.words(memoryview(mm), width)
    dpi = info.get("dpi") or frames.dpi_of(samples, width)

    def close():
        samples.release()
        mm.close()
        f.close()

    return samples, dpi, width, info.get("across_dpi"), close


OURS = sorted(p for p in SCANS.glob("2026*/pass.raw")) if SCANS.is_dir() else []


@unittest.skipUnless(OURS, "no stored passes in local/scans")
class StoredStrip(unittest.TestCase):
    def test_every_whole_pass_shows_the_six_windows_where_find_windows_has_them(self):
        tried = 0
        for raw in OURS:
            samples, dpi, width, _, close = stored(raw)
            try:
                if width % frames.WIDTH or frames.line_count(samples, width) < session.pass_lines(dpi) - 2:
                    continue
                if dpi != 300 and tried >= 12:  # the large passes take a second or two each
                    continue
                found = framefind.find_frames(samples, dpi, width)
                old = frames.find_windows(samples, dpi, width)
                tried += 1
                with self.subTest(scan=raw.parent.name):
                    self.assertEqual((found.holder, found.fallback, found.gaps), (framefind.STRIP, False, []))
                    self.assertEqual(len(found.frames), len(old))
                    self.assertIn(found.holes, (4, None))  # None: a pass put together from frames has no tab
                    for new, was in zip(found.windows(), old):
                        near = 3 * dpi // 300
                        self.assertLessEqual(max(abs(new[0] - was[0]), abs(new[1] - was[1])), near)
                        self.assertLessEqual(max(abs(new[2] - was[2]), abs(new[3] - was[3])), 8 * (width // frames.WIDTH))
            finally:
                close()
        self.assertGreater(tried, 0)

    def test_a_preview_shows_the_four_holes_of_the_tab(self):
        raw = SCANS / "20261209-002732" / "pass.raw"
        if not raw.exists():
            self.skipTest("no such scan")
        samples, dpi, width, _, close = stored(raw)
        try:
            self.assertEqual(framefind.find_frames(samples, dpi, width).holes, 4)
        finally:
            close()


@unittest.skipUnless((PANORAMA / "preview-231540.raw").exists(), "no panorama recording in local/owners")
class StoredPanorama(unittest.TestCase):
    @unittest.skipUnless(TOGETHER.exists(), "no such scan")
    def test_four_frames_of_a_preview_put_together(self):
        samples, dpi, width, _, close = stored(TOGETHER)
        try:
            found = framefind.find_frames(samples, dpi, width)
        finally:
            close()
        self.assertEqual((found.holder, len(found.frames)), (framefind.OPEN, 4))
        for f in found.frames:
            self.assertAlmostEqual((f.last - f.first) / dpi * 25.4, 36.5, delta=0.8)
            self.assertLess(f.p0, 1100)  # the dense sky at one side of the last frame is film too

    def test_three_panoramic_frames_in_a_holder_with_its_bars_cut(self):
        for name in ("preview-231540.raw", "preview-222026.raw"):
            samples, dpi, width, across, close = stored(PANORAMA / name)
            try:
                found = framefind.find_frames(samples, dpi, width, across_dpi=across)
            finally:
                close()
            with self.subTest(name=name):
                self.assertEqual((found.holder, found.fallback, len(found.frames)), (framefind.OPEN, False, 3))
                for f in found.frames:  # a swing-lens camera's 24 x 58 mm
                    self.assertAlmostEqual((f.last - f.first) / dpi * 25.4, 59.0, delta=1.0)
                self.assertEqual([(f.start, f.end) for f in found.frames],
                                 [("light", "gap"), ("gap", "gap"), ("gap", "holder")])
                self.assertEqual(len(found.gaps), 2)


if __name__ == "__main__":
    unittest.main()
