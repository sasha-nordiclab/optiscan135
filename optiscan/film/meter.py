"""Measure the frames of a stored pass and say what exposure the film can take.

Nothing here talks to the scanner. It is meant for a quick pass at low
resolution (`optiscan prescan`: 300 dpi, the vendor's exposure, 17 s), made with
the default calibration levels (scan.FLAT), before the pass that counts.

What a pass can be given is one thing only: the exposure of a line, the same
for the three colours (one lamp, one line period; docs/protocol.md, "Longer
exposure in the vendor driver"). The gain codes of the front end do not change
the noise (the dark noise grows with the gain: 44, 35, 41 counts at codes 27,
12, 22 against 73, 58, 70 at 47, 37, 43), they only decide where the converter
runs out. So the question a prescan answers is how long the exposure can be
before the thinnest place of the film reaches full scale in the converter.

With the default levels a sample of the pass is the share of the open light
the film lets through times the level of the shading table (scan.FLAT), at
any exposure. At exposure N the converter sees that share x N x the level the
gain codes bring open light to (scan.Scan: 3/4 of full scale up to N = 2, half
above). The longest exposure that keeps the thinnest place of a frame below
HEADROOM of full scale in all three colours is the one named.

The thinnest place is the 99.9th percentile of a window, a strip at each end
of it left out. Where the sensor itself runs out is not known.

Two answers come out. For one pass over the whole holder (`scan --exposure`)
the thinnest place of the strip decides, and that is the clear film between
the frames, the same in every window. For a pass frame by frame (`scan
--plan`, optiscan/plustek/sequences/framescan.py) each frame gets its own exposure from its
picture alone: lines that are clear film from side to side (the gap between
two frames, wherever it lies in the window) are left out, so a dense frame
gets a longer exposure, and the clear film next to it may run out of the
converter's range, which harms nothing in the picture as far as is known.
The gain codes of such a run aim at half of full scale for every frame, since
the calibration is made once.

A third answer is per colour (`scan --plan <dir> --per-channel`): the longest
exposure each colour can take on its own, from CHANNEL_EXPOSURES. The ceiling
is the well of a pixel (WELL counts at unit gain) against the open-light level
of that colour (OPEN_UNIT) times the share of light the thinnest place of the
picture lets through; the frame is then passed there and back at each distinct
exposure. This is worked out from the sweep and the frame test, not measured
on film beyond the frame test.
"""

from __future__ import annotations

import bisect
from pathlib import Path

from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import scan

from . import frames

PRESCAN_DPI = 300
HEADROOM = 0.9     # share of the converter's full scale the thinnest place may reach
PEAK, MIDDLE, DENSE = 0.999, 0.5, 0.001
INSET = 0.04       # share of a window's length left out at each end
MARGIN = 120       # pixels left out at each side: the window is wider than the picture
CLEAR = 0.9        # a line is clear film if its 10th percentile is above this share of the film base
CLEAR_LOW = 0.1
MOST_CLEAR = 0.8   # a window with more clear lines than this share is measured whole
PASS_MARGIN = 200  # lines of 3600 dpi a frame's own pass takes before and after its window
PASS_LINE_GAIN = scan._HALF_SCALE[0]  # level of the gain codes in a pass frame by frame
ACROSS_STEP = 6    # every sixth pixel is measured
LINES = 400        # about this many lines of a window are measured
FULL_SCALE = 0x10000
CHANNELS = ("red", "green", "blue")
CHANNEL_EXPOSURES = (1, 2, 3, 4, 6, 8, 12)  # 12 was run on the scanner (frametest); 16 was not
OPEN_UNIT = (28900, 38700, 32600)  # raw level of open light per colour at gain code 0 and the vendor's line period;
# the factory lamp, 2026-12-07. A pass's own calibration white line gives it for the lamp as it is (open_light).
WHITE_LINE = "white-line.bin"  # the calibration's white line, kept with the pass (optiscan/plustek/sequences/calibrate.py)
# The white line reads higher than the sweep's 128 lit lines less dark, by which OPEN_UNIT was taken: in the prescan of
# 2026-12-07 22:05 its mean over the frames' pixels was 29839, 39726, 33723 against OPEN_UNIT. Measured light is
# scaled by this to stay on the measure the exposures were tried with (frametest).
WHITE_LINE_SCALE = (28900 / 29839, 38700 / 39726, 32600 / 33723)
WELL = 50000       # counts at unit gain at which a pixel runs full
SECONDS_PER_LINE = session.SECONDS_PER_LINE  # per unit of exposure, on a 135


def model_named(key) -> models.Model | None:
    """The model a scan's files name (models.Model.key); None for a name nobody knows."""
    return next((m for m in (models.OF135, models.OF135I, models.OF8200I, models.OF8300I) if m.key == key), None)


def seconds_per_line(model=models.OF135) -> float:
    """Seconds of a line of a pass at exposure 1 on `model`. A 135i's line is shorter: 5364 lines at exposure 2 came in
    40.07 s and 5388 at 1 in 20.13 s (an owner's frames, 2026-12-21), where the 135's number says 60.1 and 30.2."""
    return model.profile.seconds_per_line


def well_of(model=models.OF135) -> float | None:
    """Counts at unit gain at which a pixel of `model` runs full; None where nobody measured it, which is where the
    profile still holds the 135's number."""
    well = model.profile.well
    return well if model.product_id == models.OF135.product_id or well != WELL else None


def line_gain(exposure: int) -> int:
    """Level the gain codes bring open light to at that exposure (scan.Scan)."""
    return scan._HALF_SCALE[0] if exposure > 2 else scan.FLAT[0][0]


def converter_share(sample: float, channel: int, exposure: int, level=None) -> float:
    """Share of the converter's full scale a place takes at `exposure`, from
    its sample in a pass made with the default levels. `level`: the shading
    table's level of that pass (scan.FLAT[1], the 135's, unless given)."""
    return sample / (level or scan.FLAT[1])[channel] * exposure * line_gain(exposure) / FULL_SCALE


def longest_exposure(peak, level=None) -> int:
    """Longest of scan.EXPOSURES that keeps `peak` (red, green, blue samples)
    below HEADROOM; 1 if none does."""
    fit = [n for n in scan.EXPOSURES if all(converter_share(v, c, n, level) <= HEADROOM for c, v in enumerate(peak))]
    return max(fit, default=1)


SMOOTH = 21  # pixels a white line is averaged over before its brightest place is taken


def open_light(path, pixels=None):
    """Open light per colour at gain code 0 and the vendor's line period, as
    the exposures per colour use it, from the white line the calibration of a
    pass reads at gain code 0 (WHITE_LINE, one line of 16-bit red, green,
    blue). The brightest place of the line over `pixels` (first, last), the
    part the frames lie in, averaged over SMOOTH pixels and put on the measure
    of OPEN_UNIT (WHITE_LINE_SCALE), times HEADROOM: the thinnest place of the
    film under the brightest place of the lamp has to stay below the well
    itself. A lamp with humps along the line (blue LEDs added by hand,
    2026-12-11) gets the exposure its humps allow; the factory lamp, even to a
    few per cent, gets what OPEN_UNIT gives (blue at 12 ran on the scanner
    unclipped, 2026-12-07). None if the file is missing or is no such line."""
    try:
        data = memoryview(Path(path).read_bytes())
    except OSError:
        return None
    if len(data) < 6 * 64 or len(data) % 6:
        return None
    words = data.cast("H")
    count = len(words) // 3
    first, last = pixels or (0, count)
    first, last = max(0, first), min(count, last)
    if last - first < 64:
        return None
    out = []
    for c in range(3):
        line = [words[3 * i + c] for i in range(first, last)]
        window = sum(line[:SMOOTH])
        best = window
        for i in range(SMOOTH, len(line)):
            window += line[i] - line[i - SMOOTH]
            best = max(best, window)
        out.append(round(HEADROOM * WHITE_LINE_SCALE[c] * best / SMOOTH))
    return tuple(out)


def channel_exposures(peak, open_unit=OPEN_UNIT, level=None, well=WELL) -> tuple[int, int, int]:
    """Longest of CHANNEL_EXPOSURES each colour can take on its own: the
    thinnest place of the picture (`peak`, red, green, blue samples of a pass
    made with the default levels) lets through `peak / scan.FLAT[1]` of the
    open light, which is `open_unit` (OPEN_UNIT unless the pass's own
    calibration gave it, open_light) at unit exposure; it has to stay below
    HEADROOM of `well`. 1 for a colour where none fits."""
    out = []
    for c, v in enumerate(peak):
        share = v / (level or scan.FLAT[1])[c]
        out.append(max((n for n in CHANNEL_EXPOSURES if share * n * open_unit[c] <= HEADROOM * well), default=1))
    return tuple(out)


STEP_BETWEEN = 0.1  # exposures between the whole ones are given in these steps (scan.exposure_ticks)
APART = 1.3         # a longer pass for a colour is worth its time only if it is this much longer than the one before


def channel_limits(peak, most: float = max(CHANNEL_EXPOSURES), open_unit=OPEN_UNIT, level=None, well=WELL) -> tuple:
    """Longest exposure each colour can take in a pass frame by frame, as a number between the whole ones (down to
    STEP_BETWEEN, 1 to `most`): the thinnest place of the picture (`peak`, as for channel_exposures) has to stay
    below HEADROOM of the pixel's well and of the converter's scale, whichever ends first. `level`: the shading
    table's level of the pass `peak` was measured in, what open light reads there (scan.FLAT[1] on the 135,
    scan.flat(model) on others: on a 135i 22 to 25 % lower, so the same sample is that much more light). `well`: the
    model's (models.Profile.well)."""
    level = level or scan.FLAT[1]
    out = []
    for c, v in enumerate(peak):
        share = max(v, 1) / level[c]
        pixel = HEADROOM * well / (share * open_unit[c])
        converter = HEADROOM * FULL_SCALE / (share * PASS_LINE_GAIN)
        steps = int(min(pixel, converter) / STEP_BETWEEN + 1e-9)
        out.append(min(most, max(1, round(steps * STEP_BETWEEN, 1))))
    return tuple(int(e) if e == int(e) else e for e in out)


def frame_plan(peak, most: float = max(scan.EXPOSURES), open_unit=OPEN_UNIT, level=None, well=WELL) -> dict:
    """For a frame scanned on its own: "exposure", the longest all three colours can take (channel_limits, at
    most `most`), and "sweep", the passes that give each colour its own light: that one, then one at the limit of
    each colour that can take at least APART times the pass before (red runs full first on colour negative film,
    so these are the passes for green and for blue)."""
    limits = channel_limits(peak, open_unit=open_unit, level=level, well=well)
    base = min(most, min(limits))
    sweep = [base]
    for e in sorted(set(limits)):
        if e >= APART * sweep[-1]:
            sweep.append(e)
    return {"exposure": base, "limits": list(limits), "sweep": sweep}


def sweep_exposures(per_channel) -> list[int]:
    """Exposures of the passes a frame gets: the distinct values, shortest
    first. The shortest keeps all three colours unclipped and is the
    baseline; every longer pass serves the colours that can take it."""
    return sorted(set(per_channel))


def _levels(values: list) -> tuple[int, int, int]:
    values.sort()
    last = len(values) - 1
    return tuple(values[round(q * last)] for q in (DENSE, MIDDLE, PEAK))


def _lines(samples, x0: int, x1: int, y0: int, y1: int, dpi: int) -> list:
    """Per colour, the measured lines of a window: sorted samples of each."""
    inset = int((x1 - x0) * INSET)
    first, last = x0 + inset, x1 - inset
    step = max(1, (last - first) // LINES)
    out = []
    for c, lag in enumerate(frames.shift(dpi)):
        lines = []
        for line in range(first + lag, last + lag, step):
            at = (line * frames.WIDTH + y0 + MARGIN) * 3 + c
            lines.append(sorted(samples[at : at + (y1 - y0 - 2 * MARGIN) * 3 : ACROSS_STEP * 3]))
        out.append(lines)
    return out


def _clear(lines: list, base) -> list:
    """Which measured lines are clear film from side to side."""
    return [
        all(lines[c][i][round(CLEAR_LOW * (len(lines[c][i]) - 1))] >= CLEAR * base[c] for c in range(3))
        for i in range(len(lines[0]))
    ]


def frame_exposure(peak, level=None) -> int:
    """Longest exposure for a frame scanned on its own, from the thinnest
    place of its picture; 1 if none fits."""
    def share(v, c, n):
        return v / (level or scan.FLAT[1])[c] * n * PASS_LINE_GAIN / FULL_SCALE
    return max((n for n in scan.EXPOSURES if all(share(v, c, n) <= HEADROOM for c, v in enumerate(peak))), default=1)


def _cut_off(lines: list, clear: list, exposure: int, level=None) -> float:
    """Share of the picture's samples that would be past the converter's full
    scale in a pass frame by frame at `exposure`, the worst colour."""
    worst = 0.0
    for c in range(3):
        limit = (level or scan.FLAT[1])[c] * FULL_SCALE / (exposure * PASS_LINE_GAIN)
        total = over = 0
        for line, skip in zip(lines[c], clear):
            if not skip:
                total += len(line)
                over += len(line) - bisect.bisect_right(line, limit)
        worst = max(worst, over / total if total else 0.0)
    return round(worst, 4)


def channel_balance(base, level=None) -> dict:
    """What the three colours get of the converter's range at the film base,
    and the exposure per colour that would even them out.

    `share`: the film base as a share of open light, per colour: with one
    exposure for the three colours (all the vendor's settings give) this is
    how unevenly they fill the range, red the most. `percent`: exposure per
    colour, per cent of the longest, that brings the film base of the three
    to the same level (the colour with the least light gets 100): the numbers
    for the chip's exposure per colour (calibrate.exposure_registers), if the
    sensor has it, which is not known. `gain`: how many times more light the
    weakest colour then gets than with one exposure set by the strongest; its
    noise in dense places falls by about the square root of that."""
    share = tuple(v / (level or scan.FLAT[1])[c] for c, v in enumerate(base))
    least = min(share)
    return {
        "share": tuple(round(v, 3) for v in share),
        "percent": tuple(max(1, round(100 * least / max(v, 1e-9))) for v in share),
        "gain": tuple(round(max(share) / max(v, 1e-9), 2) for v in share),
    }


def to_3600(line: float, dpi: int) -> int:
    """Line of a pass at 3600 dpi that sees the place line `line` of a pass at
    `dpi` sees: the scale, and the lines the lower resolution comes late by
    (frames.late)."""
    if dpi == frames.DPI:
        return round(line)
    return round((line - frames.late(dpi)) * frames.DPI / dpi)


def frame_windows(samples, dpi: int, width: int = frames.WIDTH, holder: str = "auto", negative: bool = True, model=models.OF135) -> tuple:
    """framefind.frame_windows for a pass of `model`: where the six windows of the strip holder were taken (its
    "grid"), they are looked for where that model has the film across the line (models.Profile.across). On an owner's
    135i the film lay between 976..984 and 4401..4440 (2026-12-21), and from the 135's places the search only just
    reaches there: with the film 24 pixels further on it kept the 135's edge, 66 pixels inside the holder's bar."""
    from . import framefind  # numpy: only where frames are looked for
    windows, about = framefind.frame_windows(samples, dpi, width, holder, negative)
    if about and about.get("grid") and model.profile.across != frames.ACROSS:
        windows = frames.find_windows(samples, dpi, width, model.profile.across, about.get("along", 0))
    return windows, about


def measure(samples, dpi: int | None = None, white_line=None, holder: str = "auto", windows=None, level=None, model=models.OF135) -> dict:
    """Every frame of the pass: its levels, the exposure a pass over
    the whole holder can have, and for a pass frame by frame the exposure and
    the lines of each frame. `white_line`: path of the pass's calibration
    white line; the open light for the exposures per colour is taken from it
    over the frames' pixels when it is there (open_light), else OPEN_UNIT.
    The frames are those framefind.frame_windows finds (the six windows of
    frames.find_windows with the strip holder; `holder` as the person chose
    it, framefind.CHOICES), or `windows` when given; "found" says what was
    found (framefind.frame_windows' second value, None with `windows`).
    `level`: the shading table's level of the pass (its pass.json "table_level":
    a 135i's is lower than the 135's scan.FLAT[1], which is the default).
    `model`: the scanner that made the pass; its level is taken where `level`
    is not given, and its well and the film's place across the line."""
    dpi = dpi or frames.dpi_of(samples)
    if model.product_id != models.OF135.product_id:
        level = level or scan.flat(model)[1]
    about = None
    if windows is None:
        windows, about = frame_windows(samples, dpi, frames.WIDTH, holder, model=model)
    measured = [_lines(samples, *w, dpi) for w in windows]
    whole = [[_levels([v for line in lines for v in line]) for lines in m] for m in measured]
    marks = (about or {}).get("frames") or []
    film = [i for i in range(len(windows)) if not (i < len(marks) and (marks[i] or {}).get("empty"))] or list(range(len(windows)))
    base = [max(whole[i][c][2] for i in film) for c in range(3)] if whole else None  # the open light of a window without film is no film base
    span = (min(w[2] for w in windows), max(w[3] for w in windows)) if windows else None
    measured_light = open_light(white_line, span) if white_line and span else None
    open_unit = measured_light or OPEN_UNIT
    found = []
    for (x0, x1, y0, y1), m, levels in zip(windows, measured, whole):
        f = {"lines": (x0, x1), "pixels": (y0, y1)}
        f["dense"], f["middle"], f["peak"] = (tuple(l[i] for l in levels) for i in range(3))
        f["exposure"] = longest_exposure(f["peak"], level)
        f["converter"] = {n: tuple(round(converter_share(v, c, n, level), 3) for c, v in enumerate(f["peak"])) for n in scan.EXPOSURES}
        clear = _clear(m, base)
        f["clear_lines"] = round(sum(clear) / len(clear), 3)
        if f["clear_lines"] > MOST_CLEAR:
            clear = [False] * len(clear)
        f["picture_peak"] = tuple(
            _levels([v for line, c in zip(lines, clear) if not c for v in line])[2] for lines in m
        )
        f["frame_exposure"] = frame_exposure(f["picture_peak"], level)
        f["cut_off"] = {n: _cut_off(m, clear, n, level) for n in scan.EXPOSURES}
        a, b = to_3600(x0, dpi), to_3600(x1, dpi)
        first = max(0, a - PASS_MARGIN)
        f["pass"] = {
            "first_line": first,
            "lines": b + PASS_MARGIN - first + frames.SHIFT[0] + 1,
            "pixels": (max(0, y0 - 20), min(frames.WIDTH, y1 + 20)),
            "exposure": f["frame_exposure"],
        }
        f["channel_exposures"] = channel_exposures(f["picture_peak"], open_unit, level, model.profile.well)
        f["pass"]["channel_exposures"] = list(f["channel_exposures"])
        f["pass"]["sweep"] = sweep_exposures(f["channel_exposures"])
        found.append(f)
    result = {
        "dpi": dpi, "base": base, "frames": found, "found": about,
        "open_light": list(open_unit), "open_light_measured": bool(measured_light),
        "balance": channel_balance(base, level) if base else None,
        "exposure": min((found[i]["exposure"] for i in film), default=None),
    }
    if model.product_id != models.OF135.product_id:  # what stands on the 135's numbers for want of the model's own
        missing = [name for name, is_there in (("open light", measured_light), ("well", well_of(model))) if not is_there]
        result.update(model=model.key, not_measured=missing)
    return result


def report(result: dict, say=print) -> None:
    if not result["frames"]:
        say("no whole window of the holder in this data")
        return
    if result.get("found"):
        from . import framefind
        say("frames: " + framefind.describe(result["found"], len(result["frames"])))
    say("frame  thinnest place (r, g, b)   middle                densest               thinnest of the picture   clear   exposure")
    for number, f in enumerate(result["frames"], 1):
        say("%5d  %-25s  %-20s  %-20s  %-24s  %3.0f %%  %d" % (
            number, "%d, %d, %d" % f["peak"], "%d, %d, %d" % f["middle"], "%d, %d, %d" % f["dense"],
            "%d, %d, %d" % f["picture_peak"], f["clear_lines"] * 100, f["frame_exposure"],
        ))
    say("frame by frame (scan --plan): exposures %s" % ", ".join(str(f["frame_exposure"]) for f in result["frames"]))
    if "open_light" in result:
        say("open light for the exposures per colour (r, g, b): %d, %d, %d, %s" % (
            *result["open_light"], "the lamp's brightest place in this pass's calibration, x %.1f" % HEADROOM if result.get("open_light_measured") else "the factory lamp's (no white line with this pass)"))
    say("per colour, there and back (scan --plan <dir> --per-channel): exposure r, g, b -> passes, time of the frame")
    total, per_line = 0.0, seconds_per_line(model_named(result.get("model")) or models.OF135)
    for number, f in enumerate(result["frames"], 1):
        p = f["pass"]
        seconds = sum(p["sweep"]) * p["lines"] * per_line
        total += seconds
        say("%5d  %2d, %2d, %2d  ->  %-14s  %5.0f s" % (
            number, *f["channel_exposures"], ", ".join(map(str, p["sweep"])), seconds))
    say("  total %.0f s (%.1f min); worked out from the open-light levels, not measured on film beyond the frame test"
        % (total, total / 60))
    if result.get("not_measured"):
        say("  not measured on this model, the 135's taken: " + ", ".join(result["not_measured"]))
    say("share of each picture past the converter's range at a longer exposure, per cent:")
    say("frame  " + "  ".join("%5d" % n for n in scan.EXPOSURES))
    for number, f in enumerate(result["frames"], 1):
        say("%5d  " % number + "  ".join("%5.1f" % (f["cut_off"][n] * 100) for n in scan.EXPOSURES))
    say("one pass over the whole holder (scan --exposure): %d at most, the clear film stays below %.0f %% of the converter's range"
        % (result["exposure"], HEADROOM * 100))
    b = result["balance"]
    say("film base, share of open light (r, g, b): %.3f, %.3f, %.3f" % b["share"])
    say("exposure per colour that evens them out: %d, %d, %d per cent (calibrate --channel-exposure tells whether the sensor has it);"
        % b["percent"])
    say("  light gained against one exposure for all: x %.2f, %.2f, %.2f" % b["gain"])
