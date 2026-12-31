"""The picture of a scan another model than the 135 made: which scanner it was, what its samples are reckoned with, the film
that comes frame by frame, infrared kept from scan to scan. No scanner and no USB; everything under a temporary directory.
The 135's own numbers are held by test_quality.py, test_meter.py and the tests of the scans themselves."""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import numpy as np

from app.scanning import framesjob, joins, livepicture, scanner
from app.scans import openscan
from optiscan.film import frames, meter
from optiscan.picture import defects, fill, infrared, wide
from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.model135i.driver135i import widened
from optiscan.plustek.model8200i import editor8200i
from optiscan.plustek.sequences import scan

openscan.AUTO_TURN = openscan.BACKGROUND = False
W = frames.WIDTH
LEVEL_135I = [81920, 83968, 87552]
BASE_135I = (37800, 17000, 10300)  # the film base of an owner's frames (2026-12-21) as their files have it


def film_of(peak):
    """Samples whose 99.9th percentile is `peak`."""
    return np.repeat(np.array([peak], "<u2"), 1000, axis=0)


class Fill(unittest.TestCase):
    def scale(self):
        return fill.scale_of(models.OF135I, LEVEL_135I)

    def red(self, exposure, scale):
        return fill.measure_samples(film_of(BASE_135I), exposure, scale=scale)["channels"][0]

    def test_a_135i_brings_open_light_to_half_the_scale_at_every_exposure(self):
        for exposure, share in ((1, 0.231), (2, 0.461), (3.9, 0.900), (5, 1.154)):
            self.assertAlmostEqual(self.red(exposure, self.scale())["peak"], share, places=3)
        self.assertAlmostEqual(self.red(3.9, fill.OF135)["peak"], 0.72, places=3)  # what the 135's numbers made of it

    def test_red_is_told_clipped_where_the_converter_ends(self):
        s = film_of((32768, 9000, 9000))
        self.assertEqual(fill.measure_samples(s, 5, scale=self.scale())["channels"][0]["clipped"], 1.0)
        self.assertEqual(fill.measure_samples(s - 1, 5, scale=self.scale())["channels"][0]["clipped"], 0.0)
        self.assertEqual(fill.measure_samples(s, 5)["channels"][0]["clipped"], 0.0)

    def test_what_nobody_measured_is_said_and_not_filled_in(self):
        r = fill.measure_samples(film_of(BASE_135I), 2, scale=self.scale())
        self.assertEqual((r["well"], r["not_measured"], r["line_gain"]), (None, ["open light", "well"], [32768, 32768]))
        with tempfile.TemporaryDirectory() as tmp:
            white = Path(tmp) / meter.WHITE_LINE
            white.write_bytes(np.full((W, 3), (22300, 30500, 27600), "<u2").tobytes())
            scale = fill.scale_of(models.OF135I, LEVEL_135I, white)
            self.assertEqual(fill.measure_samples(film_of(BASE_135I), 2, scale=scale)["not_measured"], ["well"])
            self.assertAlmostEqual(scale.open_unit[0], 22300 * meter.WHITE_LINE_SCALE[0], delta=1)
            measured = models.OF135I.profile._replace(well=42000)  # the day somebody measures it
            with mock.patch.dict(models.PROFILES, {models.OF135I.product_id: measured}):
                scale = fill.scale_of(models.OF135I, LEVEL_135I, white)
                r = fill.measure_samples(film_of(BASE_135I), 2, scale=scale)
            self.assertNotIn("not_measured", r)
            self.assertAlmostEqual(r["well"][0][0], scale.open_unit[0] * 65536 / (42000 * 32768), places=4)

    def test_the_135_is_told_nothing_new(self):
        self.assertIs(fill.scale_of(models.OF135, LEVEL_135I), fill.OF135)
        r = fill.measure_samples(film_of(BASE_135I), 2)
        self.assertNotIn("not_measured", r)
        self.assertEqual(r["line_gain"], [meter.line_gain(2), meter.line_gain(3)])
        self.assertEqual(r["well"][0], [round(meter.OPEN_UNIT[c] * 65536 / (meter.WELL * meter.line_gain(2)), 4) for c in range(3)])

    def test_the_live_histogram_reckons_as_the_finished_frame(self):
        hist = fill.Histogram(self.scale())
        rows = np.random.default_rng(1).integers(500, 40000, (200, 80, 3), dtype="<u2")
        hist.add(rows, 3.9)
        live, done = hist.result(3.9), fill.measure_samples(rows.reshape(-1, 3), 3.9, scale=self.scale())
        for a, b in zip(live["channels"], done["channels"]):
            self.assertAlmostEqual(a["peak"], b["peak"], places=2)
            self.assertEqual(a["clipped"], b["clipped"])
        self.assertEqual(live["not_measured"], done["not_measured"])


def strip_pass(left, right, dpi=300):
    """A whole pass at `dpi` over the strip holder with the film between the pixels `left` and `right`."""
    data = np.full((session.pass_lines(dpi), W, 3), 620, "<u2")
    for x0, x1 in frames._windows(dpi):
        data[x0 : x1 + max(frames.shift(dpi)), left:right] = (30000, 14000, 8000)
    return data


class Meter(unittest.TestCase):
    def test_seconds_of_a_line(self):
        self.assertEqual(meter.seconds_per_line(), meter.SECONDS_PER_LINE)
        for lines, exposure, seconds in ((5364, 2, 40.07), (5388, 1, 20.13)):  # an owner's frames, 2026-12-21
            self.assertAlmostEqual(lines * exposure * meter.seconds_per_line(models.OF135I), seconds, delta=0.05)

    def test_the_windows_are_looked_for_where_the_model_has_its_film(self):
        samples = frames.words(strip_pass(1008, 4400).tobytes())  # an owner's film lay from 984; 24 pixels on
        self.assertEqual({w[2] for w in frames.find_windows(samples, 300)}, {942})
        windows, about = meter.frame_windows(samples, 300, model=models.OF135I)
        self.assertEqual({w[2:] for w in windows}, {(1008, 4400)})
        self.assertEqual(len(windows), len(about["frames"]))

    def test_a_holder_window_that_lies_elsewhere_on_a_unit(self):
        """An owner's 135i has it at 870 to 4297 (issue 26, 2026-12-23): the profile's edges are too far off to be searched from."""
        data = strip_pass(870, 4297)
        x0, x1 = frames._windows(300)[2]
        data[x0 : x1 + 2, 870:1100] = 700  # a frame dark along its edge does not move the place of the others
        samples = frames.words(data.tobytes())
        across = models.OF135I.profile.across
        self.assertEqual(frames.film_place(samples, 300, film=across), (870, 4297))
        windows, _ = meter.frame_windows(samples, 300, model=models.OF135I)
        self.assertEqual([w[2:] for w in windows][:2], [(870, 4297)] * 2)
        self.assertEqual(windows[2][2:], (870, 4297))
        wide = frames.words(np.repeat(data, 2, axis=1).tobytes(), 2 * W)
        self.assertEqual(frames.film_place(wide, 300, 2 * W, across), (870, 4297))

    def test_the_place_of_the_window_when_there_is_nothing_to_tell_it_by(self):
        samples, across = frames.words(strip_pass(870, 4297).tobytes()), models.OF135I.profile.across
        self.assertEqual(frames.film_place(samples, 300, film=frames.ACROSS), frames.ACROSS)  # the 135's stays as it is
        self.assertEqual(frames.film_place(samples, 300), frames.ACROSS)
        self.assertEqual(frames.film_place(frames.words(np.full((3019, W, 3), 620, "<u2").tobytes()), 300, film=across), across)
        self.assertEqual(frames.film_place(frames.words(np.full((9, W, 3), 620, "<u2").tobytes()), 300, film=across), across)

    def test_a_plan_by_the_models_own_numbers(self):
        samples = frames.words(strip_pass(984, 4440).tobytes())
        ours, plain = meter.measure(samples, 300, model=models.OF135I), meter.measure(samples, 300)
        self.assertEqual((ours["model"], ours["not_measured"]), ("135i", ["open light", "well"]))
        self.assertTrue(ours["frames"][0]["converter"][2][0] > plain["frames"][0]["converter"][2][0])  # a lower table level: more light
        self.assertFalse({"model", "not_measured"} & set(plain))
        said = []
        meter.report(ours, said.append)
        self.assertTrue(any("not measured on this model" in line for line in said))

    def test_the_well_a_plan_is_made_with(self):
        peak = (20000, 9000, 5000)
        self.assertEqual(meter.frame_plan(peak), meter.frame_plan(peak, well=meter.WELL))
        self.assertLess(meter.channel_limits(peak, well=25000)[1], meter.channel_limits(peak)[1])


class Folder(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name).resolve()
        self.addCleanup(self.tmp.cleanup)
        patch = mock.patch.object(scanner, "SCANS", self.dir)
        patch.start()
        self.addCleanup(patch.stop)

    def write(self, name, **values):
        (self.dir / name).write_text(json.dumps(values))


class WhichScanner(Folder):
    def test_a_scan_that_says_nothing_is_a_135s(self):
        self.assertIs(joins.model_of(self.dir), models.OF135)
        self.write("scan.json", dpi=3600, model="something else")
        self.write("passes.json", table_level=list(scan.FLAT[1]))
        self.assertIs(joins.model_of(self.dir), models.OF135)

    def test_by_its_name_and_by_the_level_of_its_table(self):
        self.write("pass.json", table_level=LEVEL_135I)  # as the driver leaves a preview
        self.assertIs(joins.model_of(self.dir), models.OF135I)
        for model in (models.OF135I, models.OF8200I, models.OF8300I):
            self.write("scan.json", model=model.key)
            self.assertIs(joins.model_of(self.dir), model)

    def test_the_exposure_a_preview_was_made_with(self):
        self.assertEqual([joins.made_at(models.OF135I, 300, e) for e in (1, 2, None)], [1.5, 2, None])
        self.assertEqual((joins.made_at(models.OF135I, 3600, 1), joins.made_at(models.OF135, 300, 1)), (1, 1))

    def test_a_scan_of_frames_names_its_scanner_unless_it_is_a_135(self):
        for level, more in ((LEVEL_135I, {"model": "135i", "table_level": LEVEL_135I}), (list(scan.FLAT[1]), {})):
            out = self.dir / f"scan{level[0]}"
            out.mkdir()
            passes = [{"frame": 1, "pass_of_frame": 0, "lines": 400, "exposure": 1, "at_line": 300}]
            (out / "passes.json").write_text(json.dumps({"dpi": 300, "passes": passes, "table_level": level}))
            np.full((400, W, 3), 9000, "<u2").tofile(out / "frame-1.raw")
            chosen = [{"number": 1, "window": [310, 690, 984, 4440], "first_line": 300, "lines": 400, "exposure": 1, "sweep": [1]}]
            job = framesjob.FramesJob(out, chosen, chosen, False, True, False, False, False, "", passes=passes)
            about = framesjob.put_together(job, self.dir)["about"]
            self.assertEqual(about, {"dpi": 300, "exposure": 1, "mirror": False, **more})
            (out / "scan.json").write_text(json.dumps(about))
            self.assertEqual(joins.model_of(out).key, more.get("model", "135"))

    def test_a_calibration_is_laid_over_scans_of_its_own_model_only(self):
        result = {"width": W, "lit": [0, W], "dark_lines": 2, "white_lines": 2, "summary": {},
                  "columns": [{"x": 300, "channel": "green", "reasons": ["hot"]}]}
        path = self.dir / scanner.CALIBRATION_FILE
        self.assertEqual(defects.save(path, result, {"id": "07b3:1422"})["model"], "135")
        self.assertEqual(defects.save(path, result, {"id": "07b3:1436"})["model"], "135i")
        self.assertEqual(defects.save(path, result, None, model="135i")["model"], "135i")
        folder = self.dir / "scan"
        folder.mkdir()
        (folder / "pass.raw").write_bytes(b"")
        for stored, model, used in (({"model": "135i"}, None, False), ({"model": "135i"}, "135i", True), ({}, None, True), ({}, "135i", False),
                                    ({"scanner": {"id": "07b3:1436"}}, "135i", True), ({}, "8200i", False), ({"model": "8200i"}, "8200i", False)):
            path.write_text(json.dumps({"date": "2026-12-08", **result, **stored}))
            (folder / "scan.json").write_text(json.dumps({"model": model} if model else {}))
            self.assertEqual(openscan.Scan(folder, False).calibration is not None, used, (stored, model))


class Infrared(Folder):
    """Lines of 4 pixels: the arithmetic of the lines is what is looked at."""
    WHOLE = session.pass_lines(300)

    def part(self, n, value, lines=10):
        np.full((lines, 4), value, "<u2").tofile(self.dir / (joins.INFRARED_PART % n))

    def stored(self):
        return np.fromfile(self.dir / infrared.FILE, "<u2").reshape(-1, 4)

    def base(self):
        base = self.dir / "before"
        base.mkdir()
        np.full((self.WHOLE, 4), 5, "<u2").tofile(base / infrared.FILE)
        return base

    def test_a_frame_without_infrared_keeps_what_the_scan_before_had(self):
        self.assertTrue(joins.join_infrared(self.dir, self.base(), [100], {}, 300, 4, [10]))
        got = self.stored()
        self.assertEqual(got.shape, (self.WHOLE, 4))
        self.assertTrue((got[100:110] == 65535).all())  # scanned anew without the light: clear film, not the frame before
        self.assertTrue((np.delete(got, range(100, 110), axis=0) == 5).all())

    def test_one_frame_with_it_and_one_without(self):
        self.part(2, 7, lines=8)
        self.assertTrue(joins.join_infrared(self.dir, self.base(), [100, self.WHOLE - 6], {}, 300, 4, [10, 10]))
        got = self.stored()
        self.assertEqual((set(got[100:110].flat), set(got[-6:].flat), len(got)), ({65535}, {7}, self.WHOLE))
        self.assertFalse((self.dir / (joins.INFRARED_PART % 2)).exists())

    def test_nothing_where_there_is_no_infrared_at_all(self):
        self.assertFalse(joins.join_infrared(self.dir, None, [100], {}, 300, 4, [10]))
        self.assertFalse((self.dir / infrared.FILE).exists())
        self.part(1, 7)
        self.assertTrue(joins.join_infrared(self.dir, None, [100, 200], {}, 300, 4, [10, 10]))
        got = self.stored()
        self.assertEqual((set(got[100:110].flat), set(got[200:210].flat), set(got[:100].flat)), ({7}, {65535}, {0}))

    def test_stop_in_a_later_infrared_pass_keeps_the_ones_read_whole(self):
        colour = lambda f: {"frame": f, "pass_of_frame": 0, "lines": 3, "exposure": 2}  # noqa: E731
        light = lambda f: {"frame": f, "pass_of_frame": -1, "lines": 3, "exposure": 1, "infrared": True, "crossing": True, "dpi": 1200}  # noqa: E731
        passes = [colour(1), colour(2), light(2), light(1)]
        for whole, kept in (([1, 2, 3], [(1, None), (2, None), (2, True)]), ([1, 2], [(1, None), (2, None)]), ([1, 3], [(1, None)])):
            out = self.dir / f"whole{len(whole)}{whole[-1]}"
            out.mkdir()
            for n in range(1, 5):
                (out / f"frame-{n}.raw").write_bytes(bytes([n]))
            (out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": passes, "whole": whole, "stopped": True, "sensor_speed": 1}))
            less, chosen = joins.whole_frames(out, passes, [{"number": 4}, {"number": 5}])
            self.assertEqual([(p["frame"], p.get("infrared")) for p in less], kept)
            self.assertEqual(sorted(p.name for p in out.glob("frame-*")), [f"frame-{n}.raw" for n in range(1, len(kept) + 1)])
            self.assertEqual([c["number"] for c in chosen], [4, 5][: len({f for f, _ in kept})])


class Live(Folder):
    """The crop at full size of a frame while its pass runs."""

    def crop(self, model):
        rng = np.random.default_rng(5)
        lines = rng.integers(1000, 60000, (120, 5184, 3), dtype="<u2")
        (self.dir / "frame-1-sensor.raw").write_bytes(widened(lines.tobytes(), 5184))
        chosen = [{"number": 1, "window": [1000, 1100, 984, 4440], "first_line": 990, "lines": 120, "exposure": 2, "sweep": [2]}]
        passes = [{"frame": 1, "pass_of_frame": 0, "lines": 120, "exposure": 2, "at_line": 990}]
        job = framesjob.FramesJob(self.dir, chosen, chosen, False, False, False, False, False, "", passes=passes)
        station = livepicture.LivePicture()
        station.scans, station._driver = self.dir, SimpleNamespace(io=SimpleNamespace(model=model))
        view = framesjob.FramesView(station, job)
        view.open()
        station._raw["got"] = [120]
        return lines, station.raw_window(1000, 50)[0], station

    def test_a_135is_line_is_one_row(self):
        lines, got, station = self.crop(models.OF135I)
        self.assertTrue(np.array_equal(got, lines[10:60]))
        self.assertEqual(station._hist.scale.line_gain, (32768, 32768))
        first = models.OF135I.profile.across[0] + 120
        self.assertTrue((station._columns * livepicture.STRIP_PIXELS >= first).all())

    def test_a_135s_rows_are_brought_together_as_before(self):
        lines, got, station = self.crop(models.OF135)
        self.assertFalse(np.array_equal(got, lines[10:60]))
        self.assertEqual(livepicture.rows_apart(models.OF135, 3600), wide.row_distance(3600))
        self.assertIs(station._hist.scale, fill.OF135)
        self.assertTrue(np.array_equal(station._columns, livepicture.FILM_COLUMNS))

    def test_a_crop_asked_for_while_the_levels_are_read_has_them_too(self):
        _, bare, station = self.crop(models.OF135)  # asked before the still lines were on the disk: once they are, they count
        second = []

        def levels(folder, exposure):
            if not second:
                second.append(None)
                second[0] = station.raw_window(1000, 50)[0]  # the page asks for three crops at a time
            return 0, 0.5, {}

        with mock.patch.object(livepicture.wide, "levels", levels):
            first = station.raw_window(1000, 50)[0]
        self.assertFalse(np.array_equal(first, bare))
        self.assertTrue(np.array_equal(second[0], first))


def negative_frame(seed, dense=1.0, base=(30000, 14000, 8000), size=(560, 840)):
    """A frame of colour negative as the 8200i's lines come (lines, pixels, 3): soft shapes from clear film to `dense`."""
    rng = np.random.default_rng(seed)
    coarse = rng.random((size[0] // 40, size[1] // 40))
    shapes = np.kron(coarse, np.ones((40, 40)))
    shapes = (shapes - shapes.min()) / np.ptp(shapes) * dense
    return np.clip(np.asarray(base) * 10.0 ** -(shapes[..., None] * np.array([0.87, 1.0, 1.06])), 1, 65535).astype("<u2")


class FrameByFrame(Folder):
    """A film of an 8200i (or 8300i) at 600 dpi: the frames appended to one pass, as Station._frame stores them."""

    def setUp(self):
        super().setUp()
        self.film = self.dir / "20261222-100000"
        self.film.mkdir()
        self.lines, self.listed = 0, []

    def add(self, frame, model="8200i", window=True):
        block, w = editor8200i.as_pass(frame, 600)
        with open(self.film / "pass.raw", "ab") as f:
            f.write(block.astype("<u2").tobytes())
        at = [self.lines + w[0], self.lines + w[1], w[2], w[3]]
        self.lines += len(block)
        self.listed.append({"number": len(self.listed) + 1, "exposure": 1, "passes": [1], **({"window": at} if window else {})})
        (self.film / "pass.json").write_text(json.dumps({"line_pixels": W, "dpi": 600, "lines": self.lines}))
        told = json.loads((self.film / "scan.json").read_text()) if (self.film / "scan.json").exists() else {}
        (self.film / "scan.json").write_text(json.dumps({**told, "dpi": 600, "exposure": 1, "model": model, "frames": self.listed}))
        return at

    def open(self):
        s = openscan.Scan(self.film, False)
        s.load()
        self.assertTrue(s.ready, s.error)
        return s

    def told(self):
        return json.loads((self.film / "scan.json").read_text())

    def test_no_streak_is_taken_out_of_a_turned_frame(self):
        for seed in range(2):
            self.add(negative_frame(1))  # the same shapes in both: what the streaks of a 135 are told by
        cache = self.film / "OptiScan data" / "app-cache"
        cache.mkdir(parents=True)
        for name in ("gains.npy", "preview-1-p.npy", "meta-p.json", "strip-p.jpg", "sharpness-1.json", "auto-crop.json"):
            (cache / name).write_bytes(b"of the 135's numbers")
        with mock.patch.object(openscan.stripes, "gains", side_effect=AssertionError("asked for")):
            s = self.open()
            again = self.open()
        self.assertTrue((s.gains == 1).all() and (again.gains == 1).all())
        names = {p.name for p in cache.iterdir()}
        self.assertTrue(names)
        self.assertTrue(all("-8200iv1" in n for n in names), names)

    def test_a_frame_more_leaves_the_frames_before_as_they_were(self):
        self.add(negative_frame(1, dense=0.4))  # a thin frame alone, which has not the range of its film
        one = self.open()
        self.assertEqual((one.info()["base"]["frames"], one.info()["base"]["moved"]), ([1], False))
        self.assertLess(one.numbers["low"][1], one.numbers["high"][1] / 9)  # taken to reach as far as a colour negative does
        self.add(negative_frame(2, dense=0.45, base=(29500, 13800, 7900)))
        two = self.open()
        self.assertEqual(two.info()["base"], {"frames": [1, 2], "moved": False, "edited": [], "note": ""})
        for name in ("low", "high", "balance", "exposure"):
            self.assertEqual(two.numbers[name], one.numbers[name])
        self.assertEqual(two.numbers["frames"][0], one.numbers["frames"][0])
        self.assertTrue(np.array_equal(two.density[1], one.density[1]))
        self.assertEqual(self.told()["base"]["frames"], [1, 2])

    def test_a_clearer_base_takes_its_place_and_the_page_is_told(self):
        self.add(negative_frame(1, base=(24000, 11000, 6200)))
        one = self.open()
        one.edits["1"] = {"exposure": 0.2}
        (self.film / "edit.json").write_text(json.dumps({"frames": one.edits}))
        self.add(negative_frame(2))
        two = self.open()
        base = two.info()["base"]
        self.assertEqual((base["moved"], base["edited"], base["note"]), (True, [1], openscan.BASE_MOVED))
        self.assertAlmostEqual(two.numbers["high"][0], 30000, delta=300)
        self.assertFalse(np.array_equal(two.density[1], one.density[1]))
        third = self.open()  # from the cache, nothing new: the same picture, nothing to tell
        self.assertEqual((third.numbers, third.info()["base"]["moved"]), (two.numbers, False))

    def test_what_somebody_else_wrote_there_does_not_keep_the_film_shut(self):
        at = self.add(negative_frame(1))
        for base in ("clear", {"low": [1, 2], "high": None}, {"low": ["a"] * 3, "high": [1, 2, 3], "frames": [1]}, {"low": [1, 1, 1], "high": [9, 9, 9]}):
            (self.film / "scan.json").write_text(json.dumps({"dpi": 600, "model": "8200i", "exposure": 1, "base": base,
                                                             "frames": [{"number": 1, "window": [at[1], at[0], 0, 9 ** 9]}]}))
            s = self.open()
            self.assertEqual((s.info()["base"]["frames"], s.windows), ([1], [tuple(at)]))

    def test_open_light_is_no_film(self):
        self.add(np.full((560, 840, 3), 65535, "<u2"))
        s = self.open()
        self.assertNotIn("base", s.info())
        self.assertNotIn("base", self.told())
        self.add(negative_frame(2))
        self.assertAlmostEqual(self.open().numbers["high"][0], 30000, delta=300)
        self.assertEqual(self.told()["base"]["frames"], [2])

    def test_find_again_lays_the_frames_where_they_were_scanned(self):
        windows = [self.add(negative_frame(n)) for n in range(3)]
        (self.film / "cut.json").write_text(json.dumps({"windows": [[w[0] + 30, w[1] - 90, w[2] + 60, w[3]] for w in windows[:2]]}))
        s = self.open()
        self.assertEqual(len(s.windows), 2)
        with mock.patch.object(openscan.framefind, "frame_windows", side_effect=AssertionError("searched for")):
            s.auto_cut()
            s.reset_cut()
            self.assertNotIn("base", self.told())
            s = self.open()
        self.assertEqual([list(w) for w in s.windows], windows)
        self.assertEqual((s.found["label"], s.found["notes"], len(s.found["frames"])), ("Scanned frame by frame · 3 frames", [], 3))
        self.assertFalse(s.cut_info()["custom"])

    def test_the_frames_of_a_film_that_kept_no_windows(self):
        windows = [self.add(negative_frame(n), window=False) for n in range(2)]
        self.assertEqual([list(w) for w in self.open().windows], windows)
        (self.film / "scan.json").write_text(json.dumps({"dpi": 600, "model": "8200i", "exposure": 1}))  # a preview: one frame, none listed
        self.assertEqual(len(self.open().windows), 1)
        (self.film / "cut.json").write_text(json.dumps({"windows": windows[:1]}))  # which it wrote itself: nobody set that by hand
        s = self.open()
        self.assertEqual((s.cut_info()["how"], s.cut_info()["custom"]), (["whole"], False))

    def test_an_8300i_is_opened_the_same_way(self):
        self.add(negative_frame(1), model="8300i")
        s = self.open()
        self.assertEqual((s.dpi, s.by_hand, s.info()["by_hand"], s.fill["basis"], len(s.windows)), (600, True, True, "level", 1))

    def test_the_kind_of_film_leaves_the_rest_of_scan_json(self):
        self.add(negative_frame(1))
        s = self.open()
        before = {**self.told(), "somebody": {"else": 1}}
        (self.film / "scan.json").write_text(json.dumps(before))
        self.assertTrue(s.set_film("positive"))
        self.assertEqual(self.told(), {**before, "film": "positive"})
        slide = self.open()  # the base of a negative says nothing of a slide
        self.assertEqual(len(set(slide.numbers["high"])), 1)
        self.assertTrue(self.told()["base"]["positive"])
        self.assertEqual(self.told()["somebody"], {"else": 1})


class A135i(Folder):
    def test_its_scan_is_reckoned_with_its_own_numbers(self):
        strip_pass(984, 4440).tofile(self.dir / "pass.raw")
        self.write("pass.json", line_pixels=W, dpi=300, table_level=LEVEL_135I)
        self.write("scan.json", dpi=300, exposure=1, mirror=False)
        s = openscan.Scan(self.dir, False)
        s.load()
        self.assertTrue(s.ready, s.error)
        self.assertEqual({w[2:] for w in s.windows}, {(984, 4440)})
        self.assertEqual((s.fill["exposure"], s.fill["not_measured"]), (1.5, ["open light", "well"]))  # no preview shorter than 1.5
        self.assertAlmostEqual(s.fill["channels"][0]["peak"], 30000 / 81920 * 1.5 / 2, places=3)
        self.assertAlmostEqual(s.info()["frames"][0]["fill"]["channels"][0]["peak"], 30000 / 81920 * 1.5 / 2, places=3)
        self.assertTrue(all("-135iv1" in p.name for p in (self.dir / "OptiScan data" / "app-cache").iterdir()))
        self.assertNotIn("base", s.info())

    def test_a_fill_kept_from_the_135s_numbers_is_measured_again(self):
        s = openscan.Scan(self.dir, False)
        s.model, s.scale, s.windows, s.used = models.OF135I, fill.scale_of(models.OF135I, LEVEL_135I), [(0, 200, 0, 400)], 2
        data = np.full((200, W, 3), 9000, "<u2")
        stored = {**fill.measure_samples(film_of(BASE_135I), 2), "each": [2, 2, 2]}
        ours = {**fill.measure_samples(film_of(BASE_135I), 2, scale=s.scale), "each": [2, 4, 4]}
        self.assertNotIn("each", s._frame_fill(data, 1, {1: (2, [2, 4], stored)}))
        self.assertEqual(s._frame_fill(data, 1, {1: (2, [2, 4], ours)}), {**ours, "passes": [2, 4]})


if __name__ == "__main__":
    unittest.main()
