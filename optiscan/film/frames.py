"""Cut the six windows of the film holder out of the image data of a pass.

Nothing here talks to the scanner. The data is as the scanner sends it
(docs/protocol.md, "Image data"): lines of 5184 pixels, three little-endian
16-bit samples each, the colour rows 12 lines apart.

A picture is the pass turned the way the vendor application saves it: picture
x = line number, y = pixel number. It holds everything a window of the holder
shows, so a little more than the vendor's picture, which is cropped to the
exposed frame.

The windows are looked for in the data: the bars of the holder read about 620,
film far more. Where an edge is not found (film as dark as the holder) the
place it had in the recording of 2026-12-07 is used; the same edges of the
holder lay within 9 lines of each other in the two recordings.
"""

from __future__ import annotations

import json
import sys
from array import array
from pathlib import Path

from optiscan.core import tiff
from optiscan.plustek.chip import session
from optiscan.plustek.sequences import scan

DPI = 3600
WIDTH = session.LINE_PIXELS
SHIFT = (24, 12, 0)  # lines by which red, green and blue lag behind
GREEN = 1

# Windows in the recording of 2026-12-07, lines after the colour shift
# (first line, line after the last), and their extent across in pixels.
WINDOWS = (
    (3545, 8661), (8917, 14025), (14293, 19398), (19672, 24764), (25046, 30130), (30408, 35494),
)
ACROSS = (942, 4432)
THRESHOLD = 1500   # between the holder (about 620) and film
SEARCH_LINES = 120  # how far from its place an edge is looked for; the bars are about 260 lines
SEARCH_PIXELS = 60
PLACE_PIXELS = 200    # and how far the holder's window itself may lie from where the model has it (film_place)

# A pass at sensor speed 1 (optiscan/picture/wide.py) has lines of WIDTH * 2
# pixels, 7200 per inch across, and says so in pass.json beside it. Positions
# across scale with that factor k = width // WIDTH, windows come back in pixels
# of that width, and a picture has square pixels at the lower of the two
# resolutions: pixels are averaged across or lines along, whichever is finer.

# A pass at a lower resolution along the holder (scan --dpi) has fewer lines,
# each still WIDTH pixels: everything along the holder is scaled, and a picture
# gets square pixels by averaging 3600 / dpi pixels across. A pass at 7200
# lines per inch has twice the lines; a picture averages two of them.


def pass_width(raw) -> int:
    """Pixels in a line of the pass `raw`: line_pixels of the pass.json beside
    it, WIDTH when there is none."""
    side = Path(raw).with_suffix(".json")
    try:
        return int(json.loads(side.read_text())["line_pixels"])
    except (OSError, ValueError, KeyError, TypeError):
        return WIDTH


def _across(width: int) -> int:
    return max(1, width // WIDTH)


def pitch_dpi(dpi: int, width: int = WIDTH) -> int:
    """Pixels per inch of the picture of a frame (both axes): what develop.export_frame writes. A pass at 7200 along
    is averaged in pairs (3600 on a normal sensor line); a wide pass has 7200 across."""
    return min(dpi, DPI * _across(width))


def dpi_of(samples, width: int = WIDTH) -> int:
    """The resolution along the holder of a whole pass, from its line count;
    3600 for anything else."""
    lines = line_count(samples, width)
    return next((d for d in session.PASS_DPIS if session.pass_lines(d) == lines), DPI)


def shift(dpi: int = DPI) -> tuple:
    return tuple(s * dpi // DPI for s in SHIFT)


def last_line(lines: int, dpi: int = DPI) -> int:
    """Where a window of a pass of `lines` lines may end: the last lines of a pass have no red and no green of their own
    any more (these come `shift` lines later)."""
    return lines - max(shift(dpi))


PREVIEW_LATE = -8.1  # lines of 300 dpi; nine previews of 2026-12-11..13 against 3600 passes of the same load


def late(dpi: int) -> float:
    """Lines of a pass at `dpi` its picture lies after the same place of a 3600
    pass from the home sensor. Measured for the 300 dpi preview (it lies early,
    about 97 lines of 3600: docs/protocol.md, "The preview lies early"); the
    arithmetic of scan.ramp_lag for the resolutions nobody has measured."""
    if dpi == DPI:
        return 0.0
    if dpi == 300:
        return PREVIEW_LATE
    return scan.ramp_lag(dpi) - scan.ramp_lag(DPI) * dpi / DPI


def _windows(dpi: int) -> tuple:
    if dpi == DPI:
        return WINDOWS
    return tuple(tuple(round(line * dpi / DPI + late(dpi)) for line in w) for w in WINDOWS)


def words(data, width: int = WIDTH):
    """Image bytes (bytes, mmap, ...) -> 16-bit samples."""
    if sys.byteorder != "little":
        raise RuntimeError("the image data is little-endian; this machine is not")
    view = memoryview(data).cast("B")
    return view[: len(view) // (width * 6) * (width * 6)].cast("H")


def line_count(samples, width: int = WIDTH) -> int:
    return len(samples) // (width * 3)


def _edges(level, first: int, last: int, reach: int) -> tuple[int, int]:
    """Where `level(i)` rises above THRESHOLD near `first` and falls below it
    near `last`; an edge keeps its given place unless the search starts in the
    dark and meets light."""
    start, end = first, last
    if level(first - reach) < THRESHOLD:
        start = next((i for i in range(first - reach, first + reach) if level(i) >= THRESHOLD), first)
    if level(last + reach) < THRESHOLD:
        end = next((i + 1 for i in range(last + reach, last - reach, -1) if level(i) >= THRESHOLD), last)
    return start, end


def film_place(samples, dpi: int = DPI, width: int = WIDTH, film: tuple | None = None) -> tuple[int, int]:
    """The pixels (of a line of WIDTH) between which the holder's window lies in this very pass. `film` is where the
    model has it (models.Profile.across), and units differ by more than SEARCH_PIXELS: 978 to 4420 on two 135i, 870 to
    4297 on a third (its owner, 2026-12-23), whose frames kept the profile's edges: 0.8 mm of the picture lost at one side
    and as much of the holder's bar in it at the other. Told by the brightest of the windows at every pixel, so by
    all the frames together: a frame dark at its edge does not move it. The 135's own place is taken as it is."""
    if film is None or tuple(film) == ACROSS:
        return ACROSS
    lines, k, lag = line_count(samples, width), _across(width), shift(dpi)[GREEN]
    inset, step = 300 * dpi // DPI, max(1, 64 * dpi // DPI)
    spans = [range(first + inset, last - inset, step) for first, last in _windows(dpi) if last + lag < lines]

    def level(p: int) -> float:
        return max(sum(samples[((i + lag) * width + p * k) * 3 + GREEN] for i in span) / len(span) for span in spans)

    if not spans:
        return tuple(film)
    return _edges(level, *film, PLACE_PIXELS)


def find_windows(samples, dpi: int = DPI, width: int = WIDTH, film: tuple | None = None, off: int = 0) -> list[tuple[int, int, int, int]]:
    """(first line, line after the last, first pixel, pixel after the last) of
    each window that lies within the data, lines counted after the colour shift.
    `film`: the pixels between which the film lies in the holder of the model
    that made the pass (models.Profile.across), looked for around there
    (film_place); the 135's when not said. `off`: lines by which the holder is
    seen to lie after its usual place (framefind.off_along)."""
    lines = line_count(samples, width)
    k = _across(width)
    a, b = (v * k for v in film_place(samples, dpi, width, film))
    lag, reach = shift(dpi), SEARCH_LINES * dpi // DPI
    inset, step = 300 * dpi // DPI, max(1, 64 * dpi // DPI)

    def along(i: int) -> float:  # green of line i, middle of the window
        i = min(max(i + lag[GREEN], 0), lines - 1)
        part = samples[(i * width + a + 300 * k) * 3 + GREEN : (i * width + b - 300 * k) * 3 : 96 * k]
        return sum(part) / len(part)

    found = []
    for first, last in ((max(0, v + off), w + off) for v, w in _windows(dpi)):
        if last + reach + lag[0] >= lines:
            break
        x0, x1 = _edges(along, first, last, reach)
        along_rows = range(x0 + inset, x1 - inset, step)

        def across(p: int) -> float:
            return sum(samples[((i + lag[GREEN]) * width + p) * 3 + GREEN] for i in along_rows) / len(along_rows)

        found.append((x0, x1, *_edges(across, a, b, SEARCH_PIXELS * k)))
    return found


def picture_steps(dpi: int, width: int = WIDTH) -> tuple[int, int]:
    """(pixels across, lines along) averaged into one pixel of a picture, and
    so its resolution is min(dpi, DPI * width // WIDTH)."""
    dpi_across = DPI * _across(width)
    return max(1, dpi_across // dpi), max(1, dpi // dpi_across)


def rows(samples, x0: int, x1: int, y0: int, y1: int, dpi: int = DPI, mirror: bool = False, width: int = WIDTH):
    """The picture of lines x0..x1 and pixels y0..y1, row by row, the three
    colours brought to the same line. A pixel is the average of the pixels
    across (or the lines along) that the lower resolution of the two needs:
    below 3600 dpi 3600 / dpi pixels, above it dpi / 3600 lines; with a wide
    pass the same against 7200 across.
    With `mirror` the rows come in the opposite order: the picture of a film
    that lies in the holder the other side up, turned back."""
    step = width * 3
    across, along = picture_steps(dpi, width)
    n = (x1 - x0) // along * along
    lag = shift(dpi)
    row = array("H", bytes(n // along * 6))
    places = range(y0, y1 - across + 1, across)
    for p in reversed(places) if mirror else places:
        for c in range(3):
            first = ((x0 + lag[c]) * width + p) * 3 + c
            if across == 1 and along == 1:
                row[c::3] = array("H", samples[first : first + n * step : step].tobytes())
            else:
                parts = [
                    samples[first + q * 3 + a * step : first + q * 3 + n * step : step * along]
                    for q in range(across) for a in range(along)
                ]
                row[c::3] = array("H", [sum(v) // len(parts) for v in zip(*parts)])
        yield row.tobytes()


def save_strip(samples, directory, report=print, dpi: int = DPI, width: int = WIDTH):
    """Write strip.tif into `directory`: the whole pass as one picture, nothing
    cut, averaged or mirrored. A row is a pixel of the sensor, a column a line
    of the pass, the three colours brought to the same line. The resolution
    along the picture is `dpi`, down it 3600 (7200 with a wide pass). tools/passes/cut.py takes the frames
    out of it. Returns the path."""
    lag = shift(dpi)
    n, step = line_count(samples, width) - max(lag), width * 3
    if n <= 0:
        raise ValueError(f"{line_count(samples, width)} lines are too few for a strip (the colours lie {max(lag)} lines apart)")
    row = array("H", bytes(n * 6))

    def strip_rows():
        for p in range(width):
            for c in range(3):
                first = (lag[c] * width + p) * 3 + c
                row[c::3] = array("H", samples[first : first + n * step : step].tobytes())
            yield row.tobytes()

    path = directory / "strip.tif"
    tiff.write(path, n, width, strip_rows(), dpi, DPI * _across(width))
    report(f"{path}: {n} x {width}, the whole pass, {dpi} dpi along")
    return path


def save(samples, directory, report=print, dpi: int = DPI, mirror: bool = False, width: int = WIDTH) -> list:
    """Write frame-1.tif ... into `directory`; returns the paths. `mirror`
    as in `rows`."""
    paths = []
    try:  # the lines the holder lies off along the film, as the editor has them; without numpy its windows are taken at their usual place
        from . import framefind
        off = framefind.frame_windows(samples, dpi, width)[1].get("along", 0)
    except ImportError:
        off = 0
    for number, (x0, x1, y0, y1) in enumerate(find_windows(samples, dpi, width, off=off), 1):
        path = directory / f"frame-{number}.tif"
        across, along = picture_steps(dpi, width)
        w, h = (x1 - x0) // along, (y1 - y0) // across
        tiff.write(path, w, h, rows(samples, x0, x1, y0, y1, dpi, mirror, width), pitch_dpi(dpi, width))
        report(f"{path}: {w} x {h}, lines {x0}-{x1}, pixels {y0}-{y1}" + (", mirrored" if mirror else ""))
        paths.append(path)
    return paths
