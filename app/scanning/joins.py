"""The files of a scan of frames once its passes are read: joined, placed on the strip, cut, and carried from scan to scan.

What the Station (app/scanning/scanner.py) does with the folder of a job after the scanner is done with it: the passes of a frame
joined by optiscan/picture/merge.py (infrared passes too), the frames put into one pass.raw of the strip, the windows of the cut, and
the settings and the dust marks of the scan before taken over. No USB, no HTTP.
"""

from __future__ import annotations

import json
import os
import shutil
import sys
from pathlib import Path

import numpy as np

from app.system import jsonfile, scanfolder
from optiscan.core import atomic, stored
from optiscan.film import frames, meter
from optiscan.picture import fill, infrared, merge, negative
from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.driver import develop_whole
from optiscan.plustek.sequences import framescan, scan

CUT_FILE = "cut.json"  # the frame windows beside pass.raw (app/scans/openscan.py reads it)
EXPOSURES = (1, 2, 3)

PREVIEW_JOIN = (24, 64, 24)  # for passes at 300 dpi: tools/trials/backtest.py's SKIP_LINES, BLOCK and BLOCK_REACH (made for 3600: 100, 200, 130)
PREVIEW_REACH = 32  # lines of the preview either way within which a frame of a strip is looked for in it (384 lines of 3600 dpi: a backward pass from the far end lay 227 lines late against its cut, 2026-12-13)
PLACE_REACH = 24  # lines either way within which a frame of a preview is looked for in the preview before (PREVIEW_MARGIN is more)


def table_level(folder: Path) -> list | None:
    """The shading table's level the pass in `folder` was made with, as the driver noted it (driver.table_level: passes.json
    of a run of frames, pass.json of a preview); None where nothing says it."""
    for name in ("scan.json", "passes.json", "pass.json"):
        level = jsonfile.read(folder / name).get("table_level")
        if isinstance(level, list) and len(level) == 3 and all(isinstance(v, (int, float)) and v > 0 for v in level):
            return level
    return None


def model_of(folder: Path) -> models.Model:
    """The scanner that made the scan in `folder`: as scan.json names it ("model"), else by the level of the shading
    table its pass was made with (the 135i has its own, scan.flat), else the 135, whose scans say nothing of it."""
    named = meter.model_named(jsonfile.read(folder / "scan.json").get("model"))
    if named is not None:
        return named
    level = table_level(folder)
    return next((m for m in models.MODELS.values() if level == list(scan.flat(m)[1])), models.OF135)


def station_model(station) -> models.Model:
    """The scanner the station is connected to, a simulated one (app/scanning/simulated.py) by the model it plays; the 135 where
    nothing says it."""
    driver = getattr(station, "_driver", None)
    model = getattr(getattr(driver, "io", None), "model", None)
    if model is None and getattr(driver, "by_hand", False):
        model = models.TRIAL_MODELS.get(driver.of.product_id)
    elif model is None and hasattr(driver, "_model"):
        model = driver._model()
    return model if isinstance(model, models.Model) else models.OF135


def scale_for(model, *folders) -> fill.Scale:
    """What the samples of `model`'s passes are reckoned with (fill.scale_of): the level and the white line from the
    first of `folders` that has them."""
    if model.key in models.BY_HAND:
        return fill.OF135  # not reckoned with it: their samples are plain levels (openscan.Scan._reckoned)
    white = next((f / meter.WHITE_LINE for f in folders if (f / meter.WHITE_LINE).exists()), None)
    return fill.scale_of(model, next(filter(None, map(table_level, folders)), None), white, model.profile.across)


def made_at(model, dpi: int, exposure):
    """The exposure a pass planned with `exposure` was made with: a 135i makes no preview pass shorter than 1.5
    (models.Profile.preview_exposure), and scan.json has the plan's 1."""
    return max(exposure, model.profile.preview_exposure) if exposure and dpi == framescan.PREVIEW_DPI else exposure


# The film's own two ends for the frames of a film that comes frame by frame. A dense frame scanned first has no clear film
# to go by and is stretched to the whole scale (a mean of 155, 83, 61 where the same frame in its strip comes to 175, 112,
# 81), and with the ends measured over all the frames there are, every new frame moved the pictures of those before it. So
# they are kept with the film (scan.json "base") and move only when a frame shows them wrong: by more than BASE_CLEARER or
# BASE_DENSER, past what the frames of one strip differ by (3 per cent of the base, the scan of 2026-12-09).
BASE_CLEARER, BASE_DENSER = 1.05, 0.9
OPEN_LIGHT = 0.95  # of the scale: a negative's base lets through half of the light in red at the most; this is no film
# How far the densest place of a strip of colour negative lies above its base, as density of red, green, blue: 0.88, 1.00,
# 1.06 (a 135's strip, 2026-12-09) and 0.85, 1.05, 1.19 (an owner's 135i, 2026-12-21). A film is taken to reach that
# far until a frame goes further: with the six frames of either strip coming in any order, a frame seen first was 2 of
# 255 off its place in the strip on the average and 10 at the most, against 24.
FILM_RANGE = (0.87, 1.0, 1.06)


def _sound_base(kept, positive: bool) -> bool:
    """Whether `kept` is a base film_base left, of a film of this kind (scan.json may be someone else's file)."""
    number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and v > 0  # noqa: E731
    three = lambda v: isinstance(v, list) and len(v) == 3 and all(map(number, v))  # noqa: E731
    return (isinstance(kept, dict) and three(kept.get("low")) and three(kept.get("high")) and isinstance(kept.get("frames"), list)
            and number(kept.get("exposure", 1)) and bool(kept.get("positive")) == positive)


def film_base(kept: dict | None, pictures: dict, positive: bool = False) -> dict | None:
    """The ends of a film after the frames of `pictures` ({number on the film, or the folder's name of a preview:
    picture}, samples of the film only, either way round): {"low": densest, "high": base, both per channel, "frames":
    those that were asked, "positive" for a slide, "exposure" of `kept` while the ends stand}. `kept`: what was found
    before; the frames named in it are not asked again, so a cut moved a little moves nothing. Of a frame the film ends in
    its film is asked, not the light. None when no picture shows a base (nothing but light in the window) and none is kept. The exposure is added by who shows the frames
    (openscan.Scan._hand_numbers)."""
    kept = kept if _sound_base(kept, positive) else None
    asked, ends = list(kept["frames"]) if kept else [], {}
    for name, picture in pictures.items():
        if name not in asked:
            picture, share = negative.film_only(picture), 1.0
            if not positive:
                picture, share = negative.without_light(picture)  # the film ends in it: its film alone
            low, high = negative.levels([picture])
            if positive:
                high = np.full(3, float(high.max()))  # develop.measure_slide: one white for the three colours
            elif not share or (high >= OPEN_LIGHT * 65535).any():
                continue
            ends[name] = low, high
    if not ends:
        return kept
    if kept is None:
        low, high, moved = np.min([e[0] for e in ends.values()], axis=0), np.max([e[1] for e in ends.values()], axis=0), True
    else:
        low, high, moved = np.array(kept["low"], float), np.array(kept["high"], float), False
        for a, b in ends.values():
            if (b > BASE_CLEARER * high).any():
                high, moved = np.maximum(high, b), True
            if (a < BASE_DENSER * low).any():
                low, moved = np.minimum(low, a), True
    if moved and not positive:
        low = np.minimum(low, high * 10.0 ** -np.array(FILM_RANGE))
    return {**({} if moved else {"exposure": kept["exposure"]} if "exposure" in kept else {}), "low": low.tolist(), "high": high.tolist(),
            "frames": asked + list(ends), **({"positive": True} if positive else {})}


def across_window(window, across: int) -> list:
    """A window [line0, line1, pixel0, pixel1] of the plan (pixels of 5184 a line) in the pixels of a line `across` times as wide."""
    return [*window[:2], *(v * across for v in window[2:])]


SHOWN_CLIPPED = 0.001  # the share of a colour's samples at the top above which a pass is not that colour's own (quality.js: SHOW_CLIPPED)


SENSOR_FULL = 0.98  # the share of the pixel's well at the thinnest film from which a colour counts as run full in a pass


def ran_full(measured: dict, c: int, exposure: float) -> bool:
    """Colour `c` of a pass measured by optiscan/picture/fill.py ran full: the converter clipped, or the pixel's well
    was full, which the converter does not show at the gain of the long exposures (quality.js shows the bars the same
    way: red at exposure 10.7 read 94 % of the scale with no sample clipped and 108 % of the well, 2026-12-12)."""
    ch = measured["channels"][c]
    well = measured.get("well")
    share = max(1.0, well[1 if exposure > 2 else 0][c]) if well and measured.get("basis") == "film" else 1.0
    return ch.get("clipped", 0) > SHOWN_CLIPPED or ch["peak"] * share >= SENSOR_FULL


def own_fills(out: Path, passes: list, chosen: list, width: int, preview: bool, ultra: bool, across: int, seen=None,
              but: set = frozenset(), model: models.Model = models.OF135) -> dict:
    """For every frame of `chosen` (place from 1) scanned by several passes (OptiScan): how full the sensor was,
    each colour measured in its own pass, the longest one in which it did not run full. As optiscan/picture/fill.py
    measures a frame, on the passes themselves (frame-N.raw in `out`, before the join); "each" has the exposure of
    every colour's pass. Scan quality shows these: the joined picture is brought to the first pass and would show
    the same bars whatever the further passes gave. A frame that cannot be measured is left out. `seen`: the
    preview the frames of a strip are placed by (preview_place), each pass where its own picture lies in it (a
    pass that turned round lies some 80 lines off one that did not); else each pass at the frame's "first_line".
    `but`: the frames measured already (app/scanning/ahead.py). `model`: the scanner that made the passes."""
    said, scale = {}, scale_for(model, out)
    for n, f in enumerate(chosen, 1):
        mine = [(i, p) for i, p in enumerate(passes, 1) if p["frame"] == n and not p.get("crossing")]
        if len(mine) < 2 or n in but:
            continue
        window = list(f["window"]) if preview else across_window(f.get("cut", f["window"]), across)
        if ultra and not preview:
            window = [window[0] * 2, window[1] * 2, *window[2:]]
        got = []
        try:
            for i, p in mine:
                lines = stored.mapped(out / f"frame-{i}.raw").reshape(-1, width, 3)
                if p.get("reverse"):
                    lines = lines[::-1]
                at = f["first_line"] if seen is None else preview_place(lines, seen, f, ultra)
                inside = [max(0, window[0] - at), min(len(lines), window[1] - at), *window[2:]]
                if inside[1] - inside[0] < 8:
                    raise ValueError("the window is not in the pass")
                exposure = made_at(model, framescan.PREVIEW_DPI if preview else frames.DPI, p["exposure"])
                got.append((exposure, fill.measure_samples(fill.window_samples(lines, inside), exposure, "film", EXPOSURES, scale)))
                del lines
        except (OSError, ValueError):
            continue
        channels, each = [], []
        for c in range(3):
            exposure, measured = got[0]
            for e, m in got[1:]:
                if e > exposure and not ran_full(m, c, e):
                    exposure, measured = e, m
            channels.append(measured["channels"][c])
            each.append(exposure)
        said[n] = json.loads(json.dumps({**got[0][1], "channels": channels, "each": each}, default=float))
    return said


def join_passes(out: Path, passes: list, count: int, dpi: int = frames.DPI, width: int = frames.WIDTH, made: dict | None = None) -> list:
    """The passes of `out` (frame-N.raw, N the place in `passes`) made into one file per frame, part-F.raw: the
    only pass of a frame as it is, several joined by optiscan/picture/merge.py. Returns per frame what the join says: {} for
    one pass, else {"joined": passes used, "noise": {colour: noise of the dense film against the first pass alone}}.
    `made`: {frame: what this said of it} of the frames whose part-F.raw is there already (app/scanning/ahead.py)."""
    recs, said, bt = merge.read_passes(out, width), [], merge.bt
    made_for = bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH
    if dpi == framescan.PREVIEW_DPI:  # a frame is some 450 lines there: the blocks of 3600 dpi would not fit three times
        bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = PREVIEW_JOIN
    try:
        return _join_passes(out, passes, count, merge, recs, made or {})
    finally:
        bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = made_for


def _join_passes(out: Path, passes: list, count: int, merge, recs: list, made: dict) -> list:
    said = []
    for frame in range(1, count + 1):
        if frame in made:
            said.append(made[frame])
            continue
        mine = [r for r in recs if passes[r["number"] - 1]["frame"] == frame and not passes[r["number"] - 1].get("crossing")]
        if len(mine) == 1:
            if mine[0].get("backward"):  # the only pass of the frame ran backwards: its lines turned round along the holder
                size = mine[0]["path"].stat().st_size // max(1, passes[mine[0]["number"] - 1]["lines"])
                lines = np.fromfile(mine[0]["path"], dtype="u1").reshape(-1, size)
                lines[::-1].tofile(out / f"part-{frame}.raw")
                atomic.remove(mine[0]["path"])
            else:
                atomic.replace(mine[0]["path"], out / f"part-{frame}.raw")
            said.append({})
            continue
        merged, entry = merge.join_group(frame, mine, log=lambda text: None)[:2]  # the third holds the first pass open: Windows would not remove it
        merged.astype("<u2").tofile(out / f"part-{frame}.raw")
        said.append(_said(entry))
        for r in mine:
            atomic.remove(r["path"])
    for r in recs:
        if passes[r["number"] - 1].get("crossing"):
            atomic.remove(r["path"], missing_ok=True)  # the holder only passed there
            atomic.remove(out / f"frame-{r['number']}-sensor.raw", missing_ok=True)  # kept by an ultra scan, not of a frame
    return said


def _said(entry: dict) -> dict:
    """What scan.json keeps of a joined frame. "placed", for each pass put on the first: "fine" (optiscan/picture/place.py), "blocks" (the
    plain way) or "dropped"."""
    noise = entry["stats"].get("noise", {})
    return {"joined": 1 + sum(1 for p in entry["passes"] if p["used"]),
            "placed": [p.get("placed", "blocks") if p["used"] else "dropped" for p in entry["passes"]],
            "noise": {c: round(v["ratio"], 3) for c, v in noise.items() if isinstance(v, dict) and v.get("ratio") is not None}}


def join_hand(made: list, dpi: int) -> tuple:
    """The passes of one frame of an 8200i, [(exposure, frame as scanned)], joined by optiscan/picture/merge.py on the lines and the
    scale of the first (the shortest): (the frame, {"joined", "noise", "dropped"} as join_passes says it). The carriage
    stops a fraction of a line off from pass to pass, which the join finds along the lines; across nothing moves."""
    bt, middle = merge.bt, made[0][1].shape[1] // 2
    made_for = bt.STRIP, bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH
    bt.STRIP = slice(middle - 300, middle + 300)
    bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = (100, 200, 24) if dpi >= 3600 else (40, 100, 24)
    try:
        recs = [{"number": i, "raw": frame, "exposure": e, "backward": False, "frame": 1, "pass_of_frame": i - 1, "window": None}
                for i, (e, frame) in enumerate(made, 1)]
        merged, entry, _ = merge.join_group(1, recs, log=lambda text: None)
    finally:
        bt.STRIP, bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = made_for
    return merged.astype("<u2"), {**_said(entry), **({"dropped": len(entry["dropped"])} if entry["dropped"] else {})}


INFRARED_PART = "infrared-part-%d.raw"  # of a frame: its infrared lines on the lines of its part-F.raw, until laid


def infrared_parts(out: Path, passes: list, width: int) -> None:
    """The infrared passes of `out` (frame-N.raw of the passes with "infrared", N the place in `passes`: lines of
    `width` pixels at the pass's own dpi along) made into one picture per frame on the lines of the frame's colour
    part (optiscan.picture.infrared.of_pass), INFRARED_PART. A pass cut short gives none."""
    for n, p in enumerate(passes, 1):
        path = out / f"frame-{n}.raw"
        if not p.get("infrared") or not path.exists() or path.stat().st_size != p["lines"] * width * 6:
            continue
        lines = stored.mapped(path).reshape(p["lines"], width, 3)
        one = infrared.of_pass(lines, frames.shift(p["dpi"]), frames.DPI // p["dpi"], bool(p.get("reverse")))
        one.tofile(out / (INFRARED_PART % p["frame"]))


def infrared_by_dust(out: Path, count: int, width: int, dpi: int = frames.DPI, near: int | None = None, skip=()) -> dict:
    """The infrared parts of `out` laid on their colour parts by the dust both show (infrared.dust_place), along and across:
    INFRARED_PART is rewritten. {frame: what was found} for those where it was sure; the others are left as they are.
    `near`: only within NEIGHBOUR lines of being so late, which leaves less to be mistaken for the place."""
    seen = {}
    for n in range(1, count + 1):
        if n in skip:
            continue
        try:
            one = np.fromfile(out / (INFRARED_PART % n), dtype="<u2").reshape(-1, width)
            part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
        except (OSError, ValueError):
            continue
        if near is None:
            place = infrared.dust_place(one, part, frames.shift(dpi)[0])
        else:
            place = infrared.dust_place(infrared.moved_along(one, (near, 0.0)), part, frames.shift(dpi)[0], NEIGHBOUR)
            if place:
                place["late"] = (place["late"][0] + near, place["late"][1])
        if place is None:
            continue
        path = place["path"]
        infrared.moved_across(infrared.moved_along(one, place["late"], path), place["shifts"]).tofile(out / (INFRARED_PART % n))
        middle = round(place["late"][0] + place["late"][1] * len(one) / 2)
        seen[n] = {"shifts": place["shifts"], "late": middle, "drift": place["late"][1], "by": "dust", "sure": place["sure"], "places": place["places"],
                   **({"wander": round(max(float(np.abs(v).max()) for v in path["late"]), 1), "aside": round(float(np.abs(path["aside"]).max()), 1)} if path else {})}
    return seen


NEIGHBOUR = 40  # lines: how far the bars may put a frame from where the dust put the other frames of the run


def infrared_ways(passes: list) -> dict:
    """{frame: whether its infrared pass ran the way of its first colour pass}, on which hangs how late the infrared lies: a
    pass the other way lies about a hundred lines off (framescan.ahead_of). Frames of one run differ in it when they were scanned with
    other numbers of exposures: the infrared pass goes the way the next exposure would have gone."""
    first, light = {}, {}
    for p in passes:
        if p.get("infrared"):
            light[p["frame"]] = bool(p.get("reverse"))
        elif not p.get("crossing") and p.get("pass_of_frame", 0) == 0:
            first.setdefault(p["frame"], bool(p.get("reverse")))
    return {n: way == first[n] for n, way in light.items() if n in first}


SLIP_REACH = 1000  # lines: how far off its place the dust of a frame is looked for in the infrared of the frame beside it
SLIP_PLACES = 12   # ... and how many places of the film must bear it out: eight frames of an owner had 31 to 224 in their own
                   # infrared, and nothing sure at all in that of another frame (alfonscarpio, 2026-12-23 and 25)

SLIP_ENDS = 200    # lines at an end of a part whose middle value stands for the film past it


def infrared_slipped(out: Path, count: int, width: int, dpi: int, own: dict) -> tuple:
    """The infrared of a run whose holder was not where the passes were planned, put right: ({frame: what was found}, [frames
    left without]), both empty for a run that kept its place. On an owner's 135i the computer took the lines of the first
    infrared pass too slowly, the holder turned back halfway, and the five passes after it each read the frame beyond their own
    (issue 37); the holder's bars look alike at every frame, so nothing told of it and the dust of one frame was marked on another.
    `own`: the frames that lie by their own dust (infrared_by_dust). The part of any other is looked at beside the two frames next
    to it: where it shows the dust of one of them surely, it is that frame's, laid on its lines, also in place of a part of its own that
    shows less of it (the pass the holder turned in). Once one is found so, a part that shows nobody's dust is not believed
    either, and removed: the frame then has clear film there, and no marks."""
    red, found = frames.shift(dpi)[0], {}
    free = [m for m in range(1, count + 1) if m not in own and (out / (INFRARED_PART % m)).exists()]
    for m in free:
        one = np.fromfile(out / (INFRARED_PART % m), dtype="<u2").reshape(-1, width)
        for n in (m - 1, m + 1):
            try:
                part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
            except (OSError, ValueError):
                continue
            place = infrared.dust_place(one, part, red, min(SLIP_REACH, min(len(one), len(part) - red) // 4))
            before = max(own.get(n, {}).get("places", 0), found[n][1]["places"] if n in found else 0)
            if place and place["places"] >= SLIP_PLACES and place["places"] > before:
                found[n] = (m, place, len(part))
    if not found:
        return {}, []
    for n, (m, place, lines) in found.items():  # beside the parts first: one frame's is where another's comes from
        one = np.fromfile(out / (INFRARED_PART % m), dtype="<u2").reshape(-1, width)
        # The part may lie far off. Past its ends goes the film near them without its dust: the last line over and over would draw
        # a speck in it as a scratch, and a step to clear film (65535) is marked itself, 60 lines of the whole width
        before, after = (np.median(end, axis=0).astype("<u2")[None] for end in (one[:SLIP_ENDS], one[-SLIP_ENDS:]))
        one = np.concatenate([before, one, np.repeat(after, max(lines - len(one), 0) + 1, axis=0)])
        late, more = place["late"]
        infrared.moved_across(infrared.moved_along(one, (late + 1, more), place["path"]), place["shifts"])[:lines].tofile(out / (INFRARED_PART % n + ".new"))
    lost = [m for m in free if m not in found]
    for m in lost:
        atomic.remove(out / (INFRARED_PART % m))
    for n in found:
        atomic.replace(out / (INFRARED_PART % n + ".new"), out / (INFRARED_PART % n))
    return {n: {"shifts": p["shifts"], "late": round(p["late"][0] + p["late"][1] * lines / 2), "by": "dust", "of": m, "sure": p["sure"],
                "places": p["places"]} for n, (m, p, lines) in found.items()}, lost


def slip_note(found: dict, lost: list, numbers: list) -> str:
    """What infrared_slipped did, for the person; `numbers`: the film numbers of the frames in order."""
    named = lambda places: frames_text([numbers[n - 1] for n in places])  # noqa: E731
    return " ".join(["The holder was not where the infrared passes were planned.",
                     *([f"{named(found)}: the infrared was found in the pass of the frame beside and put in its place."] if found else []),
                     *([f"{named(lost)}: no infrared, so no dust is marked from it. Scan again for that."] if lost else [])])


def infrared_place(out: Path, count: int, width: int, dpi: int = frames.DPI, ways: dict | None = None, slip: dict | None = None) -> dict:
    """Every infrared part of `out` laid on its colour part: by the dust where it is sure (or sure near
    the place of the other frames of the run), else by the holder's bars
    (infrared_along, infrared_across). A holder without bars gives those nothing or something wrong: next to frames laid
    by their dust such a frame is laid as the middle one of them, of those that were scanned the same way (`ways`, infrared_ways;
    all, when not said). Infrared of another frame is put right or left out (infrared_slipped), which `slip` is told: {"found", "lost"}.
    Returns {frame: lines it still lies late by}, and keeps what was done in infrared.json of `out`."""
    dust = infrared_by_dust(out, count, width, dpi)
    way = lambda n: (ways or {}).get(n)  # noqa: E731
    usual = {w: round(float(np.median([d["late"] for n, d in dust.items() if way(n) == w]))) for w in {way(n) for n in dust}}
    for w, lines in usual.items():
        others = {n for n in range(1, count + 1) if way(n) != w}
        dust.update(infrared_by_dust(out, count, width, dpi, near=lines, skip=set(dust) | others))
    found, lost = infrared_slipped(out, count, width, dpi, dust)
    dust.update(found)
    if slip is not None and found:
        slip.update(found=found, lost=lost)
    late = infrared_along(out, count, width, dpi, skip=dust)
    late = {n: d if abs(d - usual.get(way(n), d)) <= NEIGHBOUR else usual[way(n)] for n, d in late.items()}
    seen = {**infrared_across(out, count, width, late), **dust}
    if seen:
        atomic.write(out / "infrared.json", json.dumps({"frames": {n: seen[n] for n in sorted(seen)}, **({"lost": lost} if lost else {})}, indent=1))
    return {**late, **{n: 0 for n in dust}}


def infrared_along(out: Path, count: int, width: int, dpi: int = frames.DPI, skip=()) -> dict:
    """{frame: lines by which its infrared part lies after its colour part} for the frames of `out` that have both
    (infrared.along_shift: by the holder's bars; a pass the other way, or at another speed, lies a little off)."""
    late = {}
    for n in range(1, count + 1):
        if n in skip:
            continue
        try:
            one = stored.mapped(out / (INFRARED_PART % n)).reshape(-1, width)
            part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
        except (OSError, ValueError):
            continue
        late[n] = infrared.along_shift(one, part, green=frames.shift(dpi)[1])
    return late


def infrared_across(out: Path, count: int, width: int, late: dict) -> dict:
    """The infrared parts of `out` moved across onto their colour parts where the pictures say by how much
    (infrared.across_shifts: by the two edges of the holder's window; no edges found, nothing moved). Rewrites
    INFRARED_PART; {frame: {"shifts", "late"}} is returned and kept in infrared.json of `out`."""
    seen = {}
    for n in range(1, count + 1):
        try:
            one = np.fromfile(out / (INFRARED_PART % n), dtype="<u2").reshape(-1, width)
            part = stored.mapped(out / f"part-{n}.raw").reshape(-1, width, 3)
        except (OSError, ValueError):
            continue
        if n not in late:
            continue
        d = late[n]
        a, b = max(0, -d), min(len(part), len(one) - d)
        if b - a < 64:
            continue
        shifts = infrared.across_shifts(one[a + d:b + d], part[a:b])
        seen[n] = {"shifts": shifts, "late": d}
        if shifts:
            infrared.moved_across(one, shifts).tofile(out / (INFRARED_PART % n))
    if seen:
        atomic.write(out / "infrared.json", json.dumps({"frames": seen}, indent=1))
    return seen


def staying(kept: list, new: list) -> list:
    """[(first line, line after)] of the frames that stay (`kept`, windows) outside the windows of the frames laid over them
    (`new`). The pass of a frame is wider than the frame, and its margins lie over the edge of the one beside it."""
    out = [(int(w[0]), int(w[1])) for w in kept]
    for lo, hi in ((int(w[0]), int(w[1])) for w in new):
        out = [part for a, b in out for part in ((a, min(b, lo)), (max(a, hi), b)) if part[0] < part[1]]
    return out


def put_back(dst, before, spans: list, size: int) -> None:
    """The lines of `spans` (staying) in the file `dst` as the pass `before` has them, `size` bytes a line."""
    for lo, hi in spans:
        for at in range(max(0, lo), min(hi, len(before)), 512):
            dst.seek(at * size)
            dst.write(before[at : min(at + 512, hi)].tobytes())


def join_infrared(out: Path, base: Path | None, at: list, late: dict, dpi: int = frames.DPI, width: int = frames.WIDTH,
                  lines: list | None = None, stay: list = ()) -> bool:
    """infrared.raw in `out` beside its pass.raw: the infrared parts of the frames (INFRARED_PART, removed here),
    each on the lines its colour part was laid at (`at`, one per frame in order) less the lines it lies late by
    (`late`); the rest as `base` has it (the scan the frames were added to) or zeros (holes of the file). `lines`: how
    many lines each colour part has; those a frame has no infrared for are 65535 there, clear film, and not what the
    frame scanned before it at that place left (the 8200i's frames are kept so: Station._frame). `stay`: lines that stay as
    `base` has them (staying). Nothing is written,
    and False returned, when neither a frame nor `base` has infrared: a scan without infrared has no such file."""
    parts = {n: out / (INFRARED_PART % n) for n in range(1, len(at) + 1) if (out / (INFRARED_PART % n)).exists()}
    whole, size = session.pass_lines(dpi), width * 2
    before = base / infrared.FILE if base is not None else None
    there = before is not None and before.exists() and before.stat().st_size == whole * size
    if not there and not parts:
        return False
    with atomic.changing(before, out / infrared.FILE, copy) if there else atomic.writing(out / infrared.FILE) as dst:
        dst.truncate(whole * size)
        for n, first in enumerate(at, 1):
            one = np.fromfile(parts[n], dtype="<u2").reshape(-1, width) if n in parts else np.zeros((0, width), "<u2")
            rows = np.clip(np.arange(len(one)) + late.get(n, 0), 0, len(one) - 1)  # row i of the frame: infrared line i + late
            block = np.full((max(len(one), lines[n - 1] if lines else 0), width), 65535, dtype="<u2")
            block[: len(one)] = one[rows]
            lo, hi = max(0, -first), min(len(block), whole - first)
            if hi > lo:
                dst.seek((first + lo) * size)
                dst.write(block[lo:hi].tobytes())
        if there and stay:
            put_back(dst, stored.mapped(before).reshape(whole, width), stay, size)
    for path in parts.values():
        atomic.remove(path)
    return True


def write_width(out: Path, width: int, dpi: int) -> None:
    """pass.json beside a pass.raw made of frames: frames.pass_width reads the width of a line from it (5184 when it
    is missing, so a pass of 10368 pixels without it would be read as twice the lines)."""
    atomic.write(out / "pass.json", json.dumps({"line_pixels": width, "dpi": dpi, "lines": session.pass_lines(dpi)}, indent=1))


def join_frames(out: Path, chosen: list, dpi: int = frames.DPI, width: int = frames.WIDTH) -> None:
    """pass.raw in `out` from its part-F.raw files (one per entry of `chosen`, in order): a whole pass at `dpi`
    with each frame's lines at their place and zeros where no pass went (holes of the file: they take no room on the
    disk). The windows of the plan go to cut.json; the part files are removed, their bytes being in pass.raw."""
    size = width * 6
    with atomic.writing(out / "pass.raw") as dst:  # a pass.raw is there whole or not at all: the editor opens any it finds
        dst.truncate(session.pass_lines(dpi) * size)
        for n, f in enumerate(chosen, 1):
            dst.seek(f["first_line"] * size)
            room = (session.pass_lines(dpi) - f["first_line"]) * size  # lines past the end of the pass are left out
            with open(out / f"part-{n}.raw", "rb") as src:
                while room > 0 and (block := src.read(min(1 << 24, room))):
                    dst.write(block)
                    room -= len(block)
    atomic.write(out / CUT_FILE, json.dumps({"windows": [f["window"] for f in chosen]}))
    write_width(out, width, dpi)
    for n in range(1, len(chosen) + 1):
        atomic.remove(out / f"part-{n}.raw")


def late_lines(part, before, at: int, reach: int = PLACE_REACH) -> int:
    """Lines by which the picture of `part` (lines x pixels x 3) comes later than `before` (a whole pass) has it,
    were its first line put at line `at`: the best match of the green of every fourth pixel within `reach` lines
    either way. 0 when nothing matches well (another film, an empty frame), and when the best match is at the end of
    the reach: the picture lies further off, and a match there is no place (the author's scan 20261213-002819 was
    moved by 24, the reach, against a frame of the pass before that lay 113 lines early itself)."""
    n = len(part)
    if n < 4 * reach:
        return 0
    cols = slice(part.shape[1] // 5, part.shape[1] * 4 // 5, 4)
    x = part[reach : n - reach, cols, 1].astype(np.float64)
    x -= x.mean()
    best, late = 0.5, 0
    for s in range(-reach, reach + 1):
        lo = at + reach - s
        if lo < 0 or lo + len(x) > len(before):
            continue
        y = before[lo : lo + len(x), cols, 1].astype(np.float64)
        y -= y.mean()
        c = float((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum() + 1e-12))
        if c > best:
            best, late = c, s
    return 0 if abs(late) == reach else late


def _preview_green(part, pixels: int, per: int) -> np.ndarray:
    """The green of `part` at the pixels late_by_preview compares (every eighth of the middle three fifths of a line of
    `pixels`), as floats in lines of 3600 dpi: a part twice as wide as the preview (ultra resolution) has each pair of
    pixels (2i, 2i+1) averaged, and `per` lines of it (2 at 7200 dpi) are averaged into one."""
    lo, hi = pixels // 5, pixels * 4 // 5
    if part.shape[1] == 2 * pixels:
        g = (part[:, 2 * lo : 2 * hi : 16, 1].astype(np.float64) + part[:, 2 * lo + 1 : 2 * hi : 16, 1]) / 2
    else:
        g = part[:, lo:hi:8, 1].astype(np.float64)
    if per > 1:
        g = g[: len(g) // per * per].reshape(-1, per, g.shape[1]).mean(axis=1)
    return g


def late_by_preview(part, preview, at: int, reach: int = PREVIEW_REACH, per: int = 1) -> int:
    """Lines (of 3600 dpi) by which the picture of `part` (a frame at 3600 dpi, lines x pixels x 3) comes later than the
    preview (a whole pass at 300 dpi, lines of the same pixels) has it, were its first line put at line `at`: a pass
    that starts where the pass before stopped (the strip from the far end) is not at the line the arithmetic gives it,
    and one that ran backwards lies some 80 lines off a forward one. The best match of the green of every eighth
    pixel, of the frame thinned to the preview's lines at each of the 12 places within a line of it, `reach` lines of
    the preview either way. `per` 2: a part at 7200 dpi (ultra resolution, lines of 10368 pixels), its pairs of lines
    and of pixels averaged first; `at` and the answer are in lines of 3600 still. 0 when nothing matches well, and when
    the best match is at the end of the reach.

    For each lateness L = 12 s + sub the blocks of 12 lines of `part` start where a line of the preview begins once the
    part is moved by L: (at + first - sub) is a whole number of lines of the preview. (Before 2026-12-13 every place
    within a line compared the blocks of place 0 a line of the preview over and was told as another lateness: the
    places came out up to 9 lines off and in steps of 12; the author's scan 20261213-001225 read -129 for -114.)"""
    scale = frames.DPI // framescan.PREVIEW_DPI
    pixels = preview.shape[1]
    cols = slice(pixels // 5, pixels * 4 // 5, 8)
    g = _preview_green(part, pixels, per)
    if (len(g) - scale) // scale < 4 * reach:
        return 0
    seen = np.asarray(preview[:, cols, 1], dtype=np.float64)
    best, late = 0.5, 0
    for sub in range(scale):
        first = (sub - at) % scale  # the first line of `part` that begins a line of the preview when the part is sub lines late
        count = (len(g) - first) // scale
        x = g[first : first + count * scale].reshape(count, scale, -1).mean(axis=1)[reach : count - reach]
        x = x - x.mean()
        xx = (x * x).sum()
        row = (at + first - sub) // scale + reach  # the line of the preview the first of them would be, with no lateness
        for s in range(-reach, reach + 1):
            if s * scale + sub > reach * scale:  # the same reach either way
                break
            lo = row - s
            if lo < 0 or lo + len(x) > len(seen):
                continue
            y = seen[lo : lo + len(x)]
            y = y - y.mean()
            c = float((x * y).sum() / np.sqrt(xx * (y * y).sum() + 1e-12))
            if c > best:
                best, late = c, s * scale + sub
    return 0 if abs(late) == reach * scale else late


def preview_place(part, preview, f: dict, ultra: bool = False) -> int:
    """The line of the pass made here at which the first line of `part` (a pass or the joined passes of frame `f` of a
    plan, sent to its "first_line") lies, by where its picture lies in the preview that found the frame
    (late_by_preview), in the lines of the frame's cut, which is its window in the pass made here. The plan puts the
    cut (cut - window) lines off 12 lines a line of the preview (its window there: meter.to_3600), so the part is
    looked for in the preview that much the other way from "first_line", and moved by what it comes late by from
    there: picture and window agree whatever that offset is. Nothing matching, the part stays at "first_line".
    `ultra`: `part` and "first_line" at 7200 dpi, the answer too."""
    per = 2 if ultra else 1
    at = f["first_line"] // per
    off = f["cut"][0] - f["window"][0] if f.get("cut") else 0
    return per * (at - late_by_preview(part, preview, at - off, per=per))


def copy(src: Path, dst: Path) -> None:
    """A copy of `src` (a pass of a gigabyte and more): a clone on APFS, which takes no time and no room until it is
    written to; a plain copy elsewhere."""
    import subprocess
    if sys.platform == "darwin" and subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True).returncode == 0:
        return
    shutil.copyfile(src, dst)


def frames_text(numbers: list, capital: bool = True) -> str:
    """The film numbers of frames as the page says them: "Frames 1-4", "Frame 3", "5 and 6" (`capital` False: the
    numbers alone, after frames were named already); three and more in a row as a range."""
    runs = []
    for n in sorted(numbers):
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    said = [str(a) if a == b else f"{a}-{b}" if b - a > 1 else f"{a}|{b}" for a, b in runs]
    said = [part for text in said for part in text.split("|")]
    text = said[0] if len(said) == 1 else ", ".join(said[:-1]) + " and " + said[-1]
    if not capital:
        return text
    return ("Frame " if len(numbers) == 1 else "Frames ") + text


def whole_frames(out: Path, passes: list, chosen: list) -> tuple | None:
    """After a chain of frames cut short (Stop, Eject, a failure; the driver's record of it in passes.json of `out`,
    Driver._note_whole): the frames every pass of which was read to its last line (each exposure, each OptiScan pass,
    forward and backward, wherever in the chain it lies), as a chain of their own. Returns (passes, chosen) of these
    frames alone, the passes numbered anew with their files (frame-N.raw, developed first where only the sensor's
    lines are there) and passes.json, as if only they had been asked for; the files of the other passes (the frame
    that was being read, crossings) are removed. An infrared pass read whole stays with its frame; one that is not
    does not take the frame with it. None, and nothing touched, when no frame is whole or `out` holds no
    record of a run cut short. Nothing is sent to the scanner."""
    try:
        about = json.loads((out / "passes.json").read_text())
        whole = {int(n) for n in about["whole"]}
    except (OSError, ValueError, KeyError, TypeError):
        return None
    if not isinstance(about.get("passes"), list) or len(about["passes"]) != len(passes):
        return None
    of, light = {}, {}  # frame -> its passes (from 1), and its infrared ones: to the join these are crossings
    for n, p in enumerate(passes, 1):
        if p.get("infrared") and n in whole:
            light.setdefault(p["frame"], []).append(n)
        elif not p.get("crossing") and p.get("pass_of_frame", 0) >= 0:
            of.setdefault(p["frame"], []).append(n)
    frames_kept = [f for f in range(1, len(chosen) + 1) if of.get(f) and all(n in whole for n in of[f])]
    if not frames_kept:
        return None
    place = {f: i for i, f in enumerate(frames_kept, 1)}
    colour = {n for f in frames_kept for n in of[f]}
    keep = sorted(colour | {n for f in frames_kept for n in light.get(f, ())})
    files = lambda n: [out / f"frame-{n}.raw", out / f"frame-{n}.json", out / f"frame-{n}-sensor.raw"]  # noqa: E731
    for n in range(1, len(passes) + 1):
        if n not in keep:
            for path in files(n):
                atomic.remove(path, missing_ok=True)
    develop_whole(out)  # frame-N.raw of the passes kept (the sensor files of the others are gone)
    keep = [n for n in keep if (out / f"frame-{n}.raw").exists()]
    if not colour <= set(keep):
        raise OSError("a pass read whole has no frame file")
    for new, n in enumerate(keep, 1):  # down to the numbers free now, the lowest first
        if new != n:
            for src, dst in zip(files(n), files(new)):
                if src.exists():
                    atomic.replace(src, dst)
    less = [{**passes[n - 1], "frame": place[passes[n - 1]["frame"]]} for n in keep]
    about.pop("whole", None)
    atomic.write(out / "passes.json", json.dumps({**about, "passes": less}, indent=1) + "\n")
    return less, [chosen[f - 1] for f in frames_kept]


def film_numbers(windows: list, listed) -> list[int]:
    """told_numbers, and for a window no entry names the lowest number not taken."""
    out = told_numbers(windows, listed)
    taken = {n for n in out if n}
    free = (n for n in range(1, 10 ** 6) if n not in taken)
    return [n if n else next(free) for n in out]


def told_numbers(windows: list, listed) -> list:
    """The number on the film of the frame in each of `windows` (x0, x1, y0, y1 of the pass), from the frames scan.json
    lists (`listed`): a scan made frame by frame has frames 2, 3 and 5 of the holder where its windows are 1, 2, 3.
    An entry with a "window" names the window that overlaps it along the pass by more than half; without windows, the
    numbers in order when there are as many. None for a window no entry names."""
    listed = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    num = lambda f: f.get("number") if isinstance(f.get("number"), int) and not isinstance(f.get("number"), bool) and f.get("number") > 0 else None  # noqa: E731
    placed = [(num(f), f["window"]) for f in listed if num(f) and isinstance(f.get("window"), list) and len(f["window"]) == 4]
    if placed:
        out = []
        for w in windows:
            best, most = None, 0
            for n, k in placed:
                o = min(w[1], k[1]) - max(w[0], k[0])
                if o > most and o > 0.5 * min(w[1] - w[0], k[1] - k[0]) and n not in out:
                    best, most = n, o
            out.append(best)
    elif len(listed) == len(windows) and all(num(f) for f in listed) and len({num(f) for f in listed}) == len(listed):
        out = [num(f) for f in listed]
    else:
        out = [None] * len(windows)
    return out


def cut_windows(base: Path, before: dict) -> dict:
    """{film number: window} of the frames of the scan in `base` as the person cut them in the Cut tab (cut.json there,
    which the scan's own join wrote first and the Cut tab writes over; `before`: its scan.json). Empty when cut.json
    is missing or has another count of frames than the scan (a frame was taken out or put in on the Cut table: which
    window is whose is not known here)."""
    numbers = [f.get("number") for f in before.get("frames", []) if isinstance(f, dict)]
    try:
        windows = json.loads((base / CUT_FILE).read_text())["windows"]
        if len(windows) != len(numbers) or not all(len(w) == 4 for w in windows):
            return {}
        return {n: [int(v) for v in w] for n, w in zip(numbers, windows)}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def cut_ways(base: Path, before: dict) -> dict:
    """{film number: how its window in cut.json came to be} beside cut_windows ("whole", "auto", "hand": openscan.Scan._ways)."""
    numbers = [f.get("number") for f in before.get("frames", []) if isinstance(f, dict)]
    how = jsonfile.read(base / CUT_FILE).get("how")
    return dict(zip(numbers, how)) if isinstance(how, list) and len(how) == len(numbers) else {}


def with_cut(entry: dict, window, way: str | None = None) -> dict:
    """The entry of a frame in scan.json with the window the person cut it to; the one it was scanned with stays beside it as
    "whole", the way back for "Without crop" (openscan.reset_cut), and `way` ("auto", "hand") says how it was cut."""
    window, whole = list(window), entry.get("whole") or entry.get("window")
    if window == entry.get("window"):
        return entry
    return {**{k: v for k, v in entry.items() if k != "way"}, "window": window, **({"whole": whole} if whole else {}), **({"way": way} if way in ("auto", "hand") else {})}


def without(window: list, other) -> list:
    """What is left of a window (first line, line after, first pixel, pixel after) beside another: up to four windows."""
    lo, hi, left, right = max(window[0], other[0]), min(window[1], other[1]), max(window[2], other[2]), min(window[3], other[3])
    if lo >= hi or left >= right:
        return [window]
    out = [[window[0], lo, *window[2:]], [hi, window[1], *window[2:]], [lo, hi, window[2], left], [lo, hi, right, window[3]]]
    return [w for w in out if w[0] < w[1] and w[2] < w[3]]


def carry_settings(base: Path, out: Path, was: list, now: list, again=()) -> None:
    """edit.json and turns.json of the scan in `base` into `out`: the settings are kept by the place of a frame in the
    scan, which moves when a frame is added, so each goes to where its frame (film number) lies now. The frame
    scanned again keeps its settings too. Dust: carry_marks."""
    carry_marks(base, out, was, now, again)
    place = {n: i for i, n in enumerate(now, 1)}
    for file, key in (("edit.json", "frames"), ("turns.json", None)):
        try:
            doc = json.loads((base / file).read_text())
            kept = doc.get(key, {}) if key else doc
            moved = {str(place[was[int(i) - 1]]): v for i, v in kept.items() if 0 < int(i) <= len(was) and was[int(i) - 1] in place}
        except (OSError, ValueError, AttributeError, KeyError):
            continue
        if moved:
            atomic.write(out / file, json.dumps({key: moved} if key else moved, indent=1))


def carry_marks(base: Path, out: Path, was: list, now: list, again=()) -> None:
    """The dust marked in the Dust tab (marks.json, app/scans/dust.py) follows the same way, of the frames that
    stay only: a frame scanned again (`again`, film numbers) has other pixels and starts without marks, and the
    records put aside of an earlier cut stay behind (all of them are still in `base`), but not the marks that wait for a
    frame to reach them again ("left", dust.Marks.follow), and those of a frame of the Cut table that has no number in the
    scan wait too. The records say which windows were scanned again ("rescanned", dust.Marks.settle): nothing of the old pass
    is to come into those, whatever frame it was marked in, and no infrared was looked through there. A repair that was made goes
    along as carried-* files (carry_repair): the Dust page takes it for the frame of the new scan when that frame is
    developed to the very same picture (dust.Marks.adopt), else Repair makes it again from the marks."""
    place = {n: i for i, n in enumerate(now, 1)}
    try:  # where the frames scanned again lie now: a record of such a window is theirs whatever its number says
        cut = json.loads((out / CUT_FILE).read_text())["windows"]  # (the numbers of marks.json are those of the Cut table)
        anew, told = {tuple(int(v) for v in cut[place[n] - 1]) for n in again if n in place}, True
    except (OSError, ValueError, KeyError, TypeError, IndexError):
        anew, told = set(), False
    try:
        doc = json.loads((scanfolder.dust(base) / "marks.json").read_text())
        moved = {int(i): place[was[int(i) - 1]] for i, e in doc["frames"].items()
                 if 0 < int(i) <= len(was) and was[int(i) - 1] in place and was[int(i) - 1] not in again and isinstance(e, dict)
                 and not (isinstance(e.get("window"), list) and tuple(e["window"]) in anew)}

        def since(e):
            w, said = e.get("window"), e.get("rescanned", [])
            new = [list(a) for a in sorted(anew) if isinstance(w, list) and list(a) not in said
                   and min(a[1], w[1]) > max(a[0], w[0]) and min(a[3], w[3]) > max(a[2], w[2])]
            e = {**e, "rescanned": said + new} if new else dict(e)
            found = e.get("infrared")  # the search may have been of a larger cut than the record is
            full = found.get("window", w) if isinstance(found, dict) else None
            if full and any(without(full, a) != [full] for a in anew):
                del e["infrared"]
                e["searched"] = [*e.get("searched", []), full]
            if e.get("searched"):
                for a in anew:
                    e["searched"] = [p for s in e["searched"] for p in without(s, a)]
            return e

        marks = {str(m): since(doc["frames"][str(i)]) for i, m in moved.items()}
        others = [{"frame": int(i), **e, "left": True} for i, e in doc["frames"].items() if told and int(i) not in moved and isinstance(e, dict)]
        waiting = [since(e) for e in others + (doc.get("aside") or []) if isinstance(e, dict) and e.get("left")
                   and isinstance(e.get("window"), list) and tuple(e["window"]) not in anew]
        if marks or waiting:
            to = scanfolder.dust(out)
            to.mkdir(parents=True, exist_ok=True)
            atomic.write(to / "marks.json", json.dumps({"frames": marks, **({"aside": waiting} if waiting else {})}))
            for i, m in moved.items():
                if marks[str(m)].get("repaired"):
                    carry_repair(scanfolder.dust(base), to, i, m)
    except (OSError, ValueError, AttributeError, KeyError, TypeError):
        pass


def settings_in(folder: Path) -> tuple[dict, dict]:
    """The corrections of the frames of a scan (edit.json) and who turned them (turns.json), by the place of the frame in
    the scan; {} for a file that is not there or cannot be read."""
    edits, turns = jsonfile.read(folder / "edit.json").get("frames"), jsonfile.read(folder / "turns.json")
    return ({k: v for k, v in edits.items() if k.isdigit() and isinstance(v, dict)} if isinstance(edits, dict) else {}), turns


def turned_over(edits: dict, turns: dict) -> dict:
    """The corrections of a scan for the film taken from its other side: turned over (develop.orient) a picture that lay
    upright at 0 or 180 is upside down, so the two change places. Not a 0 that nobody has decided on (`turns`): the automatic
    turn looks at that frame when the scan is opened."""
    at = {n: s.get("rotation", 0) for n in {*turns, *(k for k, v in edits.items() if v.get("rotation") == 180)} if isinstance(s := edits.get(n, {}), dict)}
    return {**edits, **{n: {**edits.get(n, {}), "rotation": 180 - r} for n, r in at.items() if r in (0, 180)}}


def add_settings(out: Path, frames_: dict) -> None:
    """{place in the scan `out`: (corrections, who turned the frame or None)} into its edit.json and turns.json; what they
    say of other frames stays."""
    if not frames_:
        return
    with jsonfile.changing:  # the scan may be open in the page (Scan.put_settings)
        edits, turns = settings_in(out)
        for at, (settings, who) in frames_.items():
            edits[str(at)] = settings
            turns.pop(str(at), None)
            if who:
                turns[str(at)] = who
        atomic.write(out / "edit.json", json.dumps({"frames": edits}, indent=1))
        if turns or (out / "turns.json").exists():
            atomic.write(out / "turns.json", json.dumps(turns, indent=1))


def settings_for(out: Path, preview: Path) -> tuple[dict, dict]:
    """settings_in of a preview for the scan `out`, which may have been told the other side of the film."""
    edits, turns = settings_in(preview)
    a, b = (jsonfile.read(d / "scan.json").get("mirror") for d in (preview, out))
    return (turned_over(edits, turns) if isinstance(a, bool) and isinstance(b, bool) and a != b else edits), turns


def carry_from_preview(previews: list, spans: dict, out: Path, now: list, fresh) -> None:
    """The corrections and turns made on a preview of the film into the scan `out`, for the frames `fresh` (film numbers)
    that no earlier scan had. `previews`: the folders, the one asked first in front; `spans`: {film number: (first line,
    line after)} of the plan, in the lines of a preview; `now`: the film numbers of the frames of `out`, in order. The
    frames of a preview are known by where they lie: one may have been taken out or put in on the Cut table. Dust marks
    stay behind, they are of the pixels of the preview."""
    found: dict = {}
    for folder in previews:
        edits, turns = settings_for(out, folder)
        # the person's cut, else the frames found, as Scan.put_settings kept them with the corrections
        for file in (CUT_FILE, "edit.json"):
            windows = jsonfile.read(folder / file).get("windows")
            if isinstance(windows, list) and windows and all(isinstance(w, list) and len(w) == 4 and all(isinstance(v, int) for v in w) for w in windows):
                break
        else:
            if jsonfile.read(folder / "scan.json").get("film") == "positive":
                continue  # the plan searches as for a negative, and may have found other frames
            windows = list(spans.values())
        for n in fresh:
            if n in found or n not in spans:
                continue
            a, b = spans[n]
            shared = lambda w, a=a, b=b: min(w[1], b) - max(w[0], a)  # noqa: E731
            at = max(range(len(windows)), key=lambda i: shared(windows[i]), default=None)
            if at is None or shared(windows[at]) <= 0.5 * min(b - a, windows[at][1] - windows[at][0]):
                continue
            if str(at + 1) in edits:
                found[n] = edits[str(at + 1)], turns.get(str(at + 1))
    add_settings(out, {i: found[n] for i, n in enumerate(now, 1) if n in found})


def carry_repair(src: Path, dst: Path, i: int, m: int) -> None:
    """The repair of frame `i` of an earlier scan beside the marks of frame `m` of the new one, as carried-* files: the
    frame it was made of with its key, the patch, and the pictures of the Check view. Links where the folders are on
    one disk (a developed frame is about 100 MB), copies otherwise. Only when the frame, its key and the patch are
    all there; dust.Marks.adopt decides whether they are still true and removes them."""
    names = {f"frame-{i}.npy": f"carried-{m}.npy", f"frame-{i}.json": f"carried-{m}.json", f"patch-{i}.npz": f"carried-patch-{m}.npz",
             f"repaired-{i}.jpg": f"carried-repaired-{m}.jpg", f"repaired-{i}.tif": f"carried-repaired-{m}.tif",
             f"fills-{i}.npz": f"fills-{m}.npz"}  # what the model gave, by the piece: of use when the marks are others by then
    if not all((src / name).exists() for name in list(names)[:3]):
        return
    for name, to in names.items():
        try:
            (dst / to).unlink(missing_ok=True)
            try:
                os.link(src / name, dst / to)
            except OSError:
                shutil.copy2(src / name, dst / to)
        except OSError:
            pass  # without one of them nothing is adopted, and Repair makes the repair again


def join_preview(out: Path, chosen: list, base: Path, windows: list, dpi: int = framescan.PREVIEW_DPI, width: int = frames.WIDTH,
                 placed: bool = False, stay: list = ()) -> list:
    """pass.raw in `out`: the preview in `base` with the frames of `chosen` (part-F.raw, as for join_frames) laid
    over it, each where its picture lies in `base` (late_lines: a pass after a move does not start to the line where
    the arithmetic puts it). `placed`: the frames were placed by the preview already (preview_place) and are laid at
    their "first_line": `base` may hold a frame laid off its picture, and a match against it would move the new one
    off too. `stay`: lines that stay as `base` has them (staying). `windows` (of every frame of the holder) go to cut.json. Returns the lines each frame came late by."""
    size, whole = width * 6, session.pass_lines(dpi)
    before = stored.mapped(base / "pass.raw").reshape(whole, width, 3)
    late = []
    with atomic.changing(base / "pass.raw", out / "pass.raw", copy) as dst:
        for n, f in enumerate(chosen, 1):
            part = np.fromfile(out / f"part-{n}.raw", dtype="<u2").reshape(-1, width, 3)
            late.append(0 if placed else late_lines(part, before, f["first_line"]))
            at = f["first_line"] - late[-1]
            lo, hi = max(0, -at), min(len(part), whole - at)
            dst.seek((at + lo) * size)
            dst.write(part[lo:hi].tobytes())
        put_back(dst, before, stay, size)
    atomic.write(out / CUT_FILE, json.dumps({"windows": windows}))
    write_width(out, width, dpi)
    for n in range(1, len(chosen) + 1):
        atomic.remove(out / f"part-{n}.raw")
    return late


# ---- simulation: the same methods, exceptions and events, no scanner ----
