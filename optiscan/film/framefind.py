"""Find the frames of a pass by the picture, for any holder: how many there are, where they lie, which holder it is.

Nothing here talks to the scanner. The editor, the scan plan and the prescan take their frames from `frame_windows`
(below), which keeps frames.find_windows' six windows wherever the strip holder is seen as it always was. Numpy only.

What a pass shows, darkest to brightest:

- the holder: plastic, the darkest thing there is (bars between the windows, the rim, the mounts of slides);
- film: a negative's pictures, and brighter than any of them its clear base (the gaps between frames, blank film);
- open light: nothing in the way, the samples at the top of the scale. Past the end of the holder, through the holes
  of its tab, and in a holder's channel where no film lies.

The steps (`find` on a small map of the green channel, about 300 lines per inch):

1. the channel: the columns across that are lit along most of the pass;
2. the tab: lines near the start that are lit outside the channel; the bright islands in it are the holes that tell
   the holders apart (four on the strip holder as seen on our 135, one on the slide holder by a review; the panorama
   holder is said to carry the strip holder's four);
3. openings: runs of lines where the channel shows film. The bars of a holder end them, and so does open light;
4. inside an opening, the breaks between the frames of a negative: runs of lines that are clear base from side to
   side. How many frames there are and how long they are follows from the breaks (`_divide`): the frames of a film are
   mostly of one length, and mostly of a length cameras make, so a clear band inside a picture is told from a break by
   the lengths it would leave. Film without a break is one frame, whatever its length, up to the whole holder;
5. the holder: `open` when an opening is longer than a frame and a half (the panorama holder, or a strip holder with
   its bars cut), `slides` by one hole or by openings spaced wider than a strip's, else `strip`.

`find_frames` does this for the samples of a pass, puts the edges of the holder back on the full lines, and for the
strip holder of a whole pass adds the windows that were too dark to be seen at their known places. When nothing is
found it gives the windows of frames.find_windows and says so (`fallback`).

Positions are those of frames.find_windows: lines after the colour shift, pixels across; a mirrored scan is turned
only when its picture is written, so nothing differs here.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from optiscan.plustek.chip import session

from . import frames

MAP_DPI = 300        # lines per inch of the map along the holder
MAP_ACROSS = 225     # and about this many columns per inch across
TOP = 60000          # a sample at or above this is open light (or film clipped at the top of the scale)
FILM = 0.08          # film is brighter than the holder by this share of the way to the brightest film
LIT = 0.5            # share of the channel that is lit in a line of an opening
RIM = 150            # and by at least this above the brightest of the holder beside the channel
OUTSIDE = 0.05       # share of the columns outside the channel lit in a line of the tab
TAB_REACH = 40.0     # mm from the start of the pass within which the tab is looked for
TAB = 16.0           # mm: the tab as seen on the strip holder, its side included, is shorter than this
LEAST_ACROSS, MOST_ACROSS = 22.0, 26.0  # mm: a channel narrower than the first is looked at again (_film_across), and no film is wider than the second
RIM_ACROSS = 2.5     # mm at each side of the pass where there is only the holder
SOME_LINES = 0.12    # a column with film is brighter than the holder in this share of the lines the channel is
DARK_ACROSS = 3.0    # mm across that may be dark in every picture
NO_FILM = 0.9        # share of a window of the strip holder that is open light when no film lies in it
OPEN_LINE = 0.9      # share of the channel at the top of the scale in a line without film
LEAST_OPENING = 8.0  # mm: a shorter run of film is not an opening
JOIN = 0.5           # mm: openings closer than this are one (a scratch of the holder, a hair across)
CLEAR = 0.95         # a line is clear when its 5th percentile across is above this share of the film base
EVEN = 0.85          # in an open channel also at this share of the base, when the line is as even as this from side to side
#                      (the breaks of one film were 8 % apart, 2026-12-25)
GAP = (0.6, 8.0)     # mm: the length of a gap between frames
THIN = 0.15          # mm: a shorter gap down to this counts in an open channel, where it leaves frames of a known length
MOST_RUNS = 60       # clear runs of an opening looked at, the longest ones
LEAST_PICTURE = 16.0  # mm of film between two gaps, and between a gap and the end of the opening (a half frame is 18)
STANDS_OUT = 1.15    # clear film is at least this much brighter than a usual line of the film (its 5th percentile)
INNER = 0.1          # share of the channel left out at each side when a line is judged clear (the film's own edge)
FRAME = 36.0         # mm, a frame of a strip; an opening longer than FRAME * LONG is an open channel
LONG = 1.5
SLIDE_PITCH, SLIDE_PLACES = 63.1, 4  # mm from slide to slide in the slide holder, and how many it takes (measured on an owner's scan, 2026-12-29)
SLIDE_LENGTH = 36.0  # mm: what is scanned of a slide that is not seen (a mount shows 34 to 35)
SLIDE_SHORT = (25.5, 33.5)  # mm: a slide this long has dark ends that were not seen
SLIDE_NEAR, SLIDE_PART = 1.5, 14.0  # mm its middle may lie from its place: a slide seen whole, and one of which a part is seen
STRIP_PITCH = 38.0   # mm from frame to frame of a strip; mounts lie wider
# mm along the film: half frame, square, full frame, swing lens (58 to 59 by name, 58.4 to 59.6 measured), XPan
FORMATS = (18.0, 24.0, 36.0, 59.0, 65.0)
NEAR = 1.5           # mm: a frame this close to a format is taken for it
# What a way to cut the film costs (_divide); the cheapest is taken. Told by the cases of tests/picture/test_framefind.py.
ODD = 1.0            # a frame of no known length
OTHER = 0.7          # a frame of another known length than the film's
OWN = 2.0            # the film's frames are of a length of their own, none of FORMATS
PASSED = (1.2, 0.5)  # a clear band that could be a gap lies inside a frame: the first one, each further one
PASSED_WIDE = 0.6    # the same for a band wider than a gap, and for one whose edges are not straight
STRAIGHT = 0.35      # share of the columns that end at the edge of a break: 0.50 to 1.00 at the breaks of an owner's two films,
#                      0.00 to 0.21 at the dark places of their pictures (2026-12-26)
CUT_THIN = 0.3       # a gap shorter than GAP
CUT_RAGGED = 0.5     # and at a band whose edges are not straight
CUT_WIDE = 0.8       # and in a clear band wider than one: a blank frame, or a dark side of a picture beside the gap
SLICE = 0.5          # a piece of a neighbour picture at the end of the film, too short for a frame, is left out
BLANK = 0.1          # clear film at the end is left out
GRID_NEAR = 3.0      # mm: an opening this close to a window of frames.WINDOWS is that window

STRIP, OPEN, SLIDES, UNKNOWN = "strip", "open", "slides", "unknown"
STRIP_HOLES, SLIDE_HOLES = 4, 1


@dataclass(frozen=True)
class Frame:
    """A frame: lines first..last (last is the line after it) and pixels p0..p1, the units of frames.find_windows.
    `start` and `end` say what bounds it along the film: "holder" (a bar or the rim), "gap" (clear film between
    frames), "light" (the film ends), "data" (the pass ends) or "grid" (not seen, put at its known place)."""
    first: int
    last: int
    p0: int
    p1: int
    start: str = "holder"
    end: str = "holder"
    confidence: float = 0.0

    @property
    def window(self) -> tuple:
        return (self.first, self.last, self.p0, self.p1)


@dataclass
class Finding:
    """What `find` and `find_frames` give."""
    holder: str = UNKNOWN
    holder_confidence: float = 0.0
    holes: int | None = None        # holes of the tab seen in the pass; None when the tab is not in it
    channel: tuple = (0, 0)         # pixels across
    level: float = 0.0              # samples above it are film
    edge_level: float = 0.0         # where an edge of the holder is put in its half shadow
    openings: list = field(default_factory=list)  # (first line, line after the last): film seen through the holder
    frames: list = field(default_factory=list)
    gaps: list = field(default_factory=list)      # (first line, line after the last, clearness 0..1) taken as gaps
    light: list = field(default_factory=list)     # (first line, line after the last): open light, no film in the channel
    fallback: bool = False          # the frames are frames.find_windows' because nothing could be found
    notes: list = field(default_factory=list)

    def windows(self) -> list:
        return [f.window for f in self.frames]


def _runs(flags) -> list:
    """(first, after the last) of every run of true values."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], np.asarray(flags, np.int8), [0]))))
    return list(zip(edges[::2].tolist(), edges[1::2].tolist()))


def _islands(mask) -> list:
    """The connected groups of true cells of a small mask: (cells, touches the first line or a side) each."""
    seen, found = np.zeros(mask.shape, bool), []
    for start in zip(*np.nonzero(mask)):
        if seen[start]:
            continue
        seen[start], stack, cells, edge = True, [start], 0, False
        while stack:
            i, j = stack.pop()
            cells += 1
            edge = edge or i == 0 or j == 0 or j == mask.shape[1] - 1
            for a, b in ((i + 1, j), (i - 1, j), (i, j + 1), (i, j - 1)):
                if 0 <= a < mask.shape[0] and 0 <= b < mask.shape[1] and mask[a, b] and not seen[a, b]:
                    seen[a, b] = True
                    stack.append((a, b))
        found.append((cells, edge))
    return found


def film_level(m) -> float:
    """The level between the holder and film of the map `m`."""
    below = m[m < TOP]
    if below.size == 0:
        return float(frames.THRESHOLD)
    low, high = np.percentile(below, 5), np.percentile(below, 99)
    if high < 5 * low + 2 * RIM:  # nothing but the holder (and open light): no level in between
        return float(TOP)
    return float(low + FILM * (high - low))


def holder_level(m, c0: int, c1: int, first: float) -> float:
    """The same from the holder itself: the columns beside the channel c0..c1 show nothing else after the tab. A
    dense negative (a sky, a lamp) is hardly brighter than a tenth of the clear film and still twice the holder."""
    rim = np.concatenate((m[:, : max(0, c0 - 2)], m[:, c1 + 2 :]), 1)
    if rim.shape[1] < 4:
        return first
    after = rim[int(len(rim) * 0.2) :]
    dark = float(np.percentile(after, 99))
    return min(first, max(2 * dark, dark + RIM))


def _film_across(m, c0: int, c1: int, level: float, mm: float, mm_across: float) -> tuple:
    """The channel c0..c1 as wide as its film, where it came out narrower than any film (LEAST_ACROSS). A slide's dark
    foreground is hardly brighter than the holder and along most of the pass there is no slide at all: of four
    landscapes only the sky was taken for the channel, the frames were cut to it, and the rest of the first slide, lit
    beside it, for the holder's tab (an owner's slides, 2026-12-29). Here film is whatever is brighter than the holder at
    the two rims of the pass, in some of the lines after the tab, on both sides of what was found."""
    columns = m.shape[1]
    if c1 - c0 >= LEAST_ACROSS * mm_across:
        return c0, c1
    body, rim = m[int(TAB * mm) :], max(2, int(RIM_ACROSS * mm_across))
    if len(body) < LEAST_OPENING * mm or columns < 4 * rim:
        return c0, c1
    dark = float(np.percentile(np.concatenate((body[:, :rim], body[:, -rim:]), 1), 99))
    share = (body > min(level, max(2 * dark, dark + RIM))).mean(0)
    runs = _runs(share >= SOME_LINES * share[c0:c1].max())
    joined = []
    for a, b in runs:  # a line of the picture that is dark in every slide does not end it
        if joined and a - joined[-1][1] <= DARK_ACROSS * mm_across:
            joined[-1] = (joined[-1][0], b)
        else:
            joined.append((a, b))
    a, b = next(((a, b) for a, b in joined if a < c1 and b > c0), (c0, c1))
    return (min(a, c0), max(b, c1)) if b - a <= MOST_ACROSS * mm_across else (c0, c1)


def _clear_base(low, openings: list, empty, mm: float) -> tuple:
    """(level of the clear film, openings) from the 5th percentile `low` of every line. What lies between the film's end
    and the open light and is brighter than any film between the pictures is no film (a preview put together frame by
    frame has such lines): the openings come back without it, else it was taken for the clear film and no gap was seen."""
    def level(parts: list) -> float:
        seen = np.concatenate([low[a:b] for a, b in parts])
        seen = seen[seen < TOP]
        if not seen.size:
            return float(TOP)
        usual, few = float(np.percentile(seen, 99.5)), max(3, round(0.3 * mm))
        peak = float(np.partition(seen, -few)[-few]) if seen.size > few else usual
        return peak if peak > STANDS_OUT * usual else usual  # one short gap in a long film is less than 0.5 % of it

    base, near = level(openings), 3
    kept = []
    for a, b in openings:
        if b - a > FRAME * LONG * mm:
            bright = low[a:b] >= CLEAR * base
            first = a + int(np.argmin(bright)) if not bright.all() else a
            last = b - int(np.argmin(bright[::-1])) if not bright.all() else b
            if not empty[max(0, a - near) : a].any():
                first = a
            if not empty[b : b + near].any():
                last = b
            kept.append((first, last))
        else:
            kept.append((a, b))
    if kept == openings or any((low[a + near : b - near] >= CLEAR * base).any() for a, b in kept):
        return base, openings
    film = level(kept)
    return (film, kept) if film * STANDS_OUT < base else (base, openings)


def _clear_lines(low, high, base: float, mm: float):
    """Which lines of an opening are clear film, by their 5th and 95th percentiles."""
    light = low >= CLEAR * base
    if len(low) > FRAME * LONG * mm:
        light |= (low >= EVEN * base) & (low >= EVEN * high)
        for g0, g1 in _runs(~light):  # a hair or a scratch across clear film
            if 0 < g0 and g1 < len(low) and g1 - g0 < JOIN * mm:
                light[g0:g1] = True
    return light


def _mostly_blank(across, low, high, openings: list, base: float, mm: float) -> bool:
    """Whether the usual line is as bright as clear film because blank film, longer than a gap, runs on to an end of an
    opening: then there is a break of a gap's length elsewhere in it, and the rest is darker than clear film. (Without
    such a break it may be the dark side of a long picture.)"""
    for a, b in openings:
        light = _clear_lines(low[a:b], high[a:b], base, mm)
        runs = _runs(light)
        blank = [(p, q) for p, q in runs if q - p > GAP[1] * mm and (p <= mm or q >= b - a - mm)]
        breaks = [(p, q) for p, q in runs if GAP[0] * mm <= q - p <= GAP[1] * mm and mm < p and q < b - a - mm]
        rest = low[a:b][~light]
        if blank and rest.size and base >= STANDS_OUT * float(np.median(rest)) \
                and any(_straight(across, (a + p, a + q), base, mm) >= STRAIGHT for p, q in breaks):
            return True
    return False


def _straight(across, run: tuple, base: float, mm: float) -> float:
    """How straight the edges of the clear run are, 0..1: of the columns that have a picture within 3 mm beside it, the
    share that has it at once; the worse of its two edges. `across`: the lines of the map, the channel only."""
    at_once, reach, sides = max(1, round(0.4 * mm)), round(3 * mm), []
    for beside in (across[max(0, run[0] - reach) : run[0]][::-1], across[run[1] : run[1] + reach]):
        dark = beside < 0.8 * base
        picture = dark.any(0)
        if picture.mean() >= 0.1:  # else the picture is clear there too, and nothing is known of this edge
            sides.append(float(dark[: at_once + 1].any(0)[picture].mean()))
    return min(sides, default=0.0)


def _divide(a: int, b: int, runs: list, usual: float, mm: float, ragged=frozenset()) -> tuple:
    """(cost, frames, passed): the cheapest way to take the opening a..b as frames when the film's frames are `usual` mm
    long. `runs`: its clear runs (first, after the last). `frames`: (first, after the last) in order; `passed`: per frame
    the number of clear bands left inside it. Between two frames there is nothing but a clear run. `ragged`: the runs whose
    edges are not straight (_straight)."""
    room, open_channel = LEAST_PICTURE * mm, b - a > FRAME * LONG * mm
    least = (THIN if open_channel else GAP[0]) * mm
    runs = [r for r in runs if r[1] - r[0] >= least and (open_channel or r[1] - r[0] <= GAP[1] * mm)]
    wide = [r for r in runs if r[1] - r[0] > GAP[1] * mm]
    known = {*FORMATS, usual}
    # where a frame may begin and end: {line: (run it lies at, None for the end of the opening)}
    begins = {a: None, **{r[1]: r for r in runs if r[1] < b}}
    ends = {b: None, **{r[0]: r for r in runs if r[0] > a}}
    for r in wide:  # the dark side of a picture is as clear as the gap beside it: the known lengths say where it ends
        spare = round(GAP[0] * mm)
        at_ends = [round(s + f * mm) for s in list(begins) for f in known if s <= r[0]]
        at_begins = [round(e - f * mm) for e in list(ends) for f in known if e >= r[1]]
        ends.update({e: r for e in at_ends if r[0] < e <= r[1] - spare and e not in ends})
        begins.update({s: r for s in at_begins if r[0] + spare <= s < r[1] and s not in begins})

    def left_out(size: float, touches: bool) -> float | None:
        """What it costs to begin after (or end before) the end of the opening; None where that is not allowed."""
        if not open_channel:
            return None
        return BLANK if touches else SLICE if size < room else None

    def passed(s: int, e: int) -> list:
        return [r for r in runs if r[1] - r[0] >= GAP[0] * mm and r[0] - s >= room and e - r[1] >= room]

    def nothing_on(s: int, e: int) -> bool:
        return any(min(e, r[1]) - max(s, r[0]) >= 0.9 * (e - s) for r in wide)

    def frame(s: int, e: int) -> float:
        length = (e - s) / mm
        off = abs(length - usual)
        cost = 0.05 * off if off <= NEAR else OTHER if any(abs(length - f) <= NEAR for f in FORMATS) else ODD
        inside = passed(s, e)
        gaps = sum(r not in wide and r not in ragged for r in inside)
        return cost + (PASSED[0] + PASSED[1] * (gaps - 1) if gaps else 0.0) + PASSED_WIDE * (len(inside) - gaps)

    best: dict = {}  # by where the next frame begins: (cost from there on, frames)
    for s in sorted(begins, reverse=True):
        found = None
        for e, r in ends.items():
            if (e - s < room or nothing_on(s, e)) and not (s == a and e == b):
                continue
            cost, rest = frame(s, e), []
            if r is not None:
                price = CUT_WIDE if r in wide else (CUT_THIN if r[1] - r[0] < GAP[0] * mm else 0.0) + (CUT_RAGGED if r in ragged else 0.0)
                tails = [(best[n][0] + price, best[n][1])
                         for n, at in begins.items() if at == r and n > e and best.get(n)]
                over = left_out(b - r[1], r[1] >= b - 2)
                if over is not None:
                    tails.append((over, []))
                if not tails:
                    continue
                more, rest = min(tails, key=lambda v: v[0])
                cost += more
            if found is None or cost < found[0]:
                found = (cost, [(s, e), *rest])
        best[s] = found
    ways = [best[a]] if best.get(a) else []
    for s, r in begins.items():
        over = left_out(r[0] - a, r[0] <= a + 2) if r is not None and best.get(s) else None
        if over is not None:
            ways.append((best[s][0] + over, best[s][1]))
    if not ways:
        return ODD, [(a, b)], [0]
    cost, cut = min(ways, key=lambda v: v[0])
    return cost, cut, [len(passed(s, e)) for s, e in cut]


def _one_picture(openings: list, empty, mm: float) -> list:
    """The openings of slide film, where a dark band across a long picture ends an opening as a bar does: two neighbours
    of no known length that make a panorama together are one. Not where a frame of a strip is seen."""
    def known(v: float, of=FORMATS) -> bool:
        return any(abs(v - f) <= NEAR for f in of)

    if any(abs((b - a) / mm - FRAME) <= NEAR for a, b in openings):
        return openings
    out = openings[:1]
    for a, b in openings[1:]:
        p, q = out[-1]
        if (a - q <= GAP[1] * mm and not empty[q:a].any() and not known((q - p) / mm) and not known((b - a) / mm)
                and known((b - p) / mm, [f for f in FORMATS if f > FRAME * LONG])):
            out[-1] = (p, b)
        else:
            out.append((a, b))
    return out


def _dark_slides(m, result: Finding, mm: float, chosen: bool) -> None:
    """The slides too dark to be seen, or seen in part, of the slide holder: its four places lie SLIDE_PITCH apart, so one that is seen
    gives the others. A place without a slide is open light, and one no pass went over has no samples: neither is a
    slide. Nothing is added where what was seen does not lie as slides do."""
    frames_seen = result.frames
    full = SLIDE_LENGTH * mm
    whole = [f for f in frames_seen if f.last - f.first <= full + 2 * mm]
    if not whole or len(whole) < len(frames_seen):
        return
    if not (chosen or result.holes == SLIDE_HOLES):  # told by the places alone: not where they are a strip's, with dark frames between
        apart = np.diff([f.first for f in whole]) / mm
        if not apart.size or all(abs(d - STRIP_PITCH * round(d / STRIP_PITCH)) <= 2 for d in apart):
            return
    pitch, near = SLIDE_PITCH * mm, SLIDE_NEAR * mm
    middle = lambda f: (f.first + f.last) / 2  # noqa: E731  (upright or lying, a picture is in the middle of its mount)
    # the slide the most others agree with; the longest where they are alike (one seen in part has its middle elsewhere)
    off = lambda f, a: abs((middle(f) - a + pitch / 2) % pitch - pitch / 2)  # noqa: E731
    best = max(whole, key=lambda f: (sum(off(o, middle(f)) <= near for o in whole), f.last - f.first))
    agree = [f for f in whole if off(f, middle(best)) <= near]
    apart = [f for f in whole if f not in agree]
    if any(off(f, middle(best)) > SLIDE_PART * mm for f in apart) or len(apart) > len(agree):
        return
    first = middle(best) % pitch
    if first - full / 2 < 0:
        first += pitch
    out = []
    for i in range(SLIDE_PLACES):
        at = first + i * pitch
        a, b = round(at - full / 2), round(at + full / 2)
        if b > len(m) + near:
            break
        here = next((f for f in whole if abs(middle(f) - at) < pitch / 2), None)
        b = min(b, len(m))
        short = here and SLIDE_SHORT[0] * mm < here.last - here.first < SLIDE_SHORT[1] * mm  # neither an upright picture nor a whole lying one
        scanned = here and (m[min(a, here.first) : max(b, here.last)].max(1) > 0).mean() >= 0.98
        if here and (here in agree and not short or not scanned):
            out.append(here)
            continue
        place = m[a:b, result.channel[0] : result.channel[1]]
        if not here and (any(x < b and y > a for x, y in result.light) or float(np.median(place)) >= TOP or (place.max(1) > 0).mean() < 0.9):
            continue
        out.append(Frame(min(a, here.first) if here else a, max(b, here.last) if here else b, *result.channel, "grid", "grid", 0.3))
        result.notes.append(f"slide {len(out)} is too dark to be seen{' whole' if here else ''}: put at its place in the holder")
    if len(out) >= len(whole):
        result.frames = out


def find(m, along_dpi: float = MAP_DPI, across_dpi: float = MAP_ACROSS, negative: bool = True, slides: bool = False) -> Finding:
    """The holder and the frames of the map `m` (lines along the holder by columns across, one colour), in lines and
    columns of the map. `negative`: the film's base is its brightest part and the gaps are looked for by it; with
    False (slide film) a gap is as dark as the holder and ends an opening by itself. `slides`: the person says it is
    the holder for mounted slides."""
    m = np.asarray(m, np.float32)
    lines, columns = m.shape
    mm, mm_across = along_dpi / 25.4, across_dpi / 25.4
    result = Finding()
    if lines < LEAST_OPENING * mm or columns < 8:
        result.notes.append("too small a picture")
        return result
    level = film_level(m)
    lit, top = m > level, m >= TOP

    share = lit.mean(0)
    wide = _runs(share >= 0.5 * share.max()) if share.max() > 0 else []
    if not wide:
        result.notes.append("nothing but the holder")
        return result
    c0, c1 = max(wide, key=lambda r: r[1] - r[0])
    seen = (c0, c1)  # the lines are judged by what is bright along the pass, the frames are as wide as the film
    c0, c1 = _film_across(m, c0, c1, level, mm, mm_across)
    result.channel = (c0, c1)
    result.edge_level = level  # the half shadow of the holder's edges is crossed here, as frames.find_windows has it
    result.level = level = holder_level(m, c0, c1, level)
    lit = m > level
    inside = lit[:, seen[0] : seen[1]].mean(1)
    rim = np.concatenate((lit[:, : max(0, c0 - 2)], lit[:, c1 + 2 :]), 1)

    # The tab: lit beside the channel, near the start.
    tab = 0
    if rim.shape[1] >= 0.5 * mm_across:
        beside = np.flatnonzero(rim[: int(TAB_REACH * mm)].mean(1) > OUTSIDE)
        if beside.size:
            tab = int(beside[-1]) + 1
            least, most = 0.5 * mm * mm_across, 80 * mm * mm_across  # a hole is a few mm each way
            result.holes = sum(1 for cells, edge in _islands(top[:tab]) if not edge and least <= cells <= most)

    # Openings: film in the channel. Lines without film (open light from side to side) end one as a bar does.
    empty = top[:, seen[0] : seen[1]].mean(1) >= OPEN_LINE
    result.light = _runs(empty)
    film = (inside >= LIT) & ~empty
    # Film that begins within the tab's reach and runs on past what was taken for the tab, a bar of the holder before it:
    # the light beside the channel there is its own (a mounted slide lets light by at its edges), and it begins at the bar.
    # (An owner's first slide at 25 mm was cut off at TAB_REACH, 2026-12-29.)
    first = next((r for r in _runs(film) if r[0] < tab < r[1]), None)
    if first and first[0] > 0 and inside[first[0] - 1] < LIT and not empty[first[0] - 1] and first[1] - first[0] >= LEAST_OPENING * mm:
        tab = first[0]
        result.holes = sum(1 for cells, edge in _islands(top[:tab]) if not edge and 0.5 * mm * mm_across <= cells <= 80 * mm * mm_across)
    film[:tab] = False
    runs = _runs(film)
    joined = []
    for a, b in runs:
        if joined and a - joined[-1][1] < JOIN * mm and not empty[joined[-1][1] : a].any():
            joined[-1] = (joined[-1][0], b)
        else:
            joined.append((a, b))
    # A short run of open light between two runs of film is a gap that clipped, not the end of the film.
    def shadow(a: int, b: int) -> bool:  # the half shadow at the rim of an empty channel, not film
        return b - a < mm and (empty[max(0, a - 2) : a].any() or empty[b : b + 2].any())

    openings, clipped = [], []
    for a, b in (r for r in joined if not shadow(*r)):
        between = openings and empty[openings[-1][1] : a].all() and (a - openings[-1][1]) <= GAP[1] * mm
        if between and negative:
            clipped.append((openings[-1][1], a))
            openings[-1] = (openings[-1][0], b)
        else:
            openings.append((a, b))
    openings = [(a, b) for a, b in openings if b - a >= LEAST_OPENING * mm]
    result.openings = openings
    if not openings:
        result.notes.append("no film seen in the channel")
        return result

    def bound(line: int, before: bool) -> str:
        """What lies next to an opening's edge."""
        if (before and line <= 0) or (not before and line >= lines):
            return "data"
        near = empty[max(0, line - 3) : line] if before else empty[line : line + 3]
        return "light" if near.any() else "holder"

    # Gaps between the frames of a negative inside each opening.
    inner = max(1, int((c1 - c0) * INNER))
    across = m[:, c0 + inner : c1 - inner] if c1 - c0 > 2 * inner + 2 else m[:, c0:c1]
    low, high = np.percentile(across, (5, 95), axis=1)
    base, film_only = _clear_base(low, openings, empty, mm) if negative else (float(TOP), openings)
    if film_only != openings:
        for (a, b), (first, last) in zip(openings, film_only):
            empty[a:first] = empty[last:b] = True
        openings = result.openings = film_only
        result.notes.append("lines brighter than the film at its ends left out")
    seen = np.concatenate([low[a:b] for a, b in openings])
    seen = seen[seen < TOP]
    if negative and seen.size and base < STANDS_OUT * float(np.median(seen)) and not _mostly_blank(across, low, high, openings, base, mm):
        negative = False  # no line stands out as clear film: an even film would be cut anywhere
        result.notes.append("no clear film seen between frames")
    if not negative:
        openings = result.openings = _one_picture(openings, empty, mm)
    clear = {}
    for a, b in openings:
        runs = [(a + g0, a + g1) for g0, g1 in _runs(_clear_lines(low[a:b], high[a:b], base, mm))] if negative else []
        clear[(a, b)] = sorted(sorted(runs, key=lambda r: r[0] - r[1])[:MOST_RUNS])

    ragged = {r for o in openings for r in clear[o] if o[1] - o[0] > FRAME * LONG * mm and _straight(across, r, base, mm) < STRAIGHT}

    # The length of the film's frames: each that cameras make, and each the breaks themselves leave, is tried on the
    # whole film, and the one that explains its breaks best is taken.
    lengths = set()
    for a, b in openings:
        edges = [a, *(e for r in clear[(a, b)] if r[1] - r[0] >= GAP[0] * mm for e in r), b]
        lengths |= {round((e - s) / mm, 1) for s, e in zip(edges[::2], edges[1::2]) if e - s >= LEAST_PICTURE * mm}
    own = [v for v in sorted(lengths) if all(abs(v - f) > NEAR for f in FORMATS)]
    tried = []
    for usual in (*FORMATS, *own):
        cut = {o: _divide(*o, clear[o], usual, mm, ragged) for o in openings}
        tried.append((sum(c[0] for c in cut.values()) + (0.0 if usual in FORMATS else OWN), usual, cut))
    _, usual, cut = min(tried, key=lambda v: v[0])

    for a, b in openings:
        _, taken, passed = cut[(a, b)]
        kind, sure = bound(a, True) if taken[0][0] == a else "gap", 1.0
        for i, (first, last) in enumerate(taken):
            after = taken[i + 1][0] if i + 1 < len(taken) else None
            quality = float(np.clip(np.minimum(low[last:after], base).mean() / base, 0, 1)) if after else 1.0
            end = "gap" if after or last < b else bound(b, False)
            length = (last - first) / mm
            known = any(abs(length - f) <= NEAR for f in (*FORMATS, usual))
            confidence = min(sure, quality) * (0.9 if known else 0.6) * (0.8 if passed[i] else 1.0)
            result.frames.append(Frame(first, last, c0, c1, kind, end, round(confidence, 2)))
            if after:
                result.gaps.append((last, after, round(quality, 3)))
            kind, sure = "gap", quality
        for size in ((taken[0][0] - a) / mm, (b - taken[-1][1]) / mm):
            if size > GAP[1]:
                result.notes.append(f"{size:.0f} mm at the end of the film left out: clear, or a piece of a frame")

    # The holder.
    longest = max(b - a for a, b in openings) / mm
    starts = [a for a, _ in openings]
    pitch = float(np.median(np.diff(starts))) / mm if len(starts) > 1 else None
    if longest > FRAME * LONG:
        result.holder, result.holder_confidence = OPEN, 0.8 if result.holes in (None, STRIP_HOLES) else 0.5
        if result.holes == STRIP_HOLES:
            result.notes.append("the tab is the strip holder's: a panorama holder, or a strip holder with its bars cut")
    elif result.holes == SLIDE_HOLES:
        result.holder, result.holder_confidence = SLIDES, 0.7
    elif pitch is not None and pitch > STRIP_PITCH + 4 and result.holes != STRIP_HOLES:  # those holes are a strip's: frames between are dark
        result.holder, result.holder_confidence = SLIDES, 0.4
        result.notes.append(f"openings {pitch:.1f} mm apart, wider than a strip's {STRIP_PITCH:.0f}")
    else:
        fits = pitch is None or abs(pitch - STRIP_PITCH) <= 2 or abs(pitch % STRIP_PITCH) <= 2
        result.holder = STRIP
        result.holder_confidence = (0.9 if result.holes == STRIP_HOLES else 0.6) if fits else 0.3
    if slides or result.holder == SLIDES:
        _dark_slides(m, result, mm, slides)
    return result


def film_map(samples, dpi: int = frames.DPI, width: int = frames.WIDTH, across_dpi: int | None = None) -> tuple:
    """(map, lines of the pass per line of the map, pixels per column, first line): the green channel of the pass
    `samples` made small. Line i of the map is lines first + i * kl ... of the pass counted after the colour shift."""
    across_dpi = across_dpi or frames.DPI * max(1, width // frames.WIDTH)
    kl, kp = max(1, dpi // MAP_DPI), max(1, round(across_dpi / MAP_ACROSS))
    lag = frames.shift(dpi)
    data = np.asarray(samples)
    n = data.size // (width * 3)
    image = data[: n * width * 3].reshape(n, width, 3)
    first, usable = lag[frames.GREEN], n - max(lag)
    count, columns = max(0, usable) // kl, width // kp
    picked = image[first : first + count * kl : max(1, kl // 3), : columns * kp : max(1, kp // 4), frames.GREEN]
    per_line, per_column = len(range(0, kl, max(1, kl // 3))), len(range(0, kp, max(1, kp // 4)))
    m = picked.reshape(count, per_line, columns, per_column).mean((1, 3), dtype=np.float32)
    return m, kl, kp, 0


def _whole(samples, dpi: int, width: int) -> bool:
    return frames.line_count(samples, width) >= session.pass_lines(dpi) - 2 and dpi in session.PASS_DPIS


def find_frames(samples, dpi: int = frames.DPI, width: int = frames.WIDTH, negative: bool = True,
                across_dpi: int | None = None, grid: bool | None = None, slides: bool = False) -> Finding:
    """The holder and the frames of the pass `samples` (frames.words), in lines after the colour shift and pixels.
    `grid`: the pass is a whole one of the 135 from the home sensor, so the windows of the strip holder have known
    places (None: told by the line count and the width). `across_dpi`: pixels per inch across when the pass is not
    ours (3600 times width / 5184 otherwise)."""
    ours = across_dpi is None and width % frames.WIDTH == 0
    across = across_dpi or frames.DPI * max(1, width // frames.WIDTH)
    if grid is None:
        grid = ours and _whole(samples, dpi, width)
    m, kl, kp, _ = film_map(samples, dpi, width, across)
    found = find(m, dpi / kl, across / kp, negative, slides)
    level = found.edge_level or float(frames.THRESHOLD)
    data = np.asarray(samples)
    n = data.size // (width * 3)
    image = data[: n * width * 3].reshape(n, width, 3)
    lag = frames.shift(dpi)[frames.GREEN]
    c0, c1 = found.channel[0] * kp, found.channel[1] * kp

    def along(line: int, rising: bool) -> int:
        """The full line at which the middle of the channel crosses the level, near line `line` of the map."""
        a, b = max(0, (line - 2) * kl), min(n - lag, (line + 2) * kl)
        inset = (c1 - c0) // 4
        part = image[a + lag : b + lag, c0 + inset : c1 - inset : 48, frames.GREEN].mean(1)
        above = np.flatnonzero(part >= level)
        if above.size == 0 or above.size == part.size:
            return line * kl
        return a + int(above[0]) if rising else a + int(above[-1]) + 1

    def across_edges(first: int, last: int) -> tuple:
        """The pixels at which the channel begins and ends over the lines first..last, None for one that is not seen."""
        step = max(1, (last - first) // 64)
        inset = (last - first) // 8
        rows = image[first + inset + lag : last - inset + lag : step, :, frames.GREEN]
        if rows.shape[0] == 0:
            return None, None
        reach = 3 * kp
        a, b = max(0, c0 - reach), min(width, c1 + reach)
        profile = rows[:, a:b].mean(0)
        above = np.flatnonzero(profile >= level)
        if above.size == 0:
            return None, None
        p0, p1 = a + int(above[0]), a + int(above[-1]) + 1
        return p0 if p0 <= c0 + reach else None, p1 if p1 >= c1 - reach else None  # None: a sky as dense as the level there

    spans = []
    for f in found.frames:
        first = along(f.first, True) if f.start == "holder" else f.first * kl
        last = along(f.last, False) if f.end == "holder" else f.last * kl
        spans.append((first, last, *across_edges(first, last)))
    # an edge a frame does not show is where the others have it: the channel is straight
    p0, p1 = (int(np.median(seen)) if (seen := [s[i] for s in spans if s[i] is not None]) else c for i, c in ((2, c0), (3, c1)))
    found.frames = [Frame(first, last, p0 if a is None else a, p1 if b is None else b, f.start, f.end, f.confidence)
                    for f, (first, last, a, b) in zip(found.frames, spans)]
    found.openings = [(a * kl, b * kl) for a, b in found.openings]
    found.gaps = [(a * kl, b * kl, q) for a, b, q in found.gaps]
    found.light = [(a * kl, b * kl) for a, b in found.light]
    found.channel = (c0, c1)

    known = frames.find_windows(samples, dpi, width) if ours else []
    if not found.frames:
        found.frames = [Frame(*w, "grid", "grid", 0.2) for w in known]
        found.fallback, found.holder, found.holder_confidence = True, STRIP if known else UNKNOWN, 0.0
        found.notes.append("the windows of the strip holder at their known places")
        return found
    if grid and found.holder == STRIP and known:
        near = GRID_NEAR * dpi / 25.4
        taken = set()
        for f in found.frames:
            if f.start == "gap" or f.end == "gap":
                continue
            # an end where the film itself ends lies anywhere in the window
            match = [i for i, w in enumerate(known)
                     if (abs(w[0] - f.first) <= near or f.start == "light" and w[0] <= f.first < w[1])
                     and (abs(w[1] - f.last) <= near or f.end == "light" and w[0] < f.last <= w[1])]
            if not match:
                found.holder_confidence = min(found.holder_confidence, 0.3)
                found.notes.append(f"lines {f.first}-{f.last} are not a window of the strip holder")
                return found
            taken.add(match[0])
        if not any(f.start == "gap" for f in found.frames):
            for i, w in enumerate(known):
                if i not in taken:
                    found.frames.append(Frame(*w, "grid", "grid", 0.3))
                    found.notes.append(f"window {i + 1} holds no film" if _no_film(found, w)
                                       else f"window {i + 1} is too dark to be seen: put at its known place")
            found.frames.sort(key=lambda f: f.first)
    return found


# The editor's use: which windows a pass is cut into and the plan scans, with frames.find_windows where this finds
# nothing. The person may name the holder (editor.json "holder"): "strip" keeps the fixed windows of the strip holder
# (the cut before 2026-12-18), "panorama" and "slides" take the frames as found, without the strip holder's grid.
FINDER = 3  # of the frames found without the strip holder's windows; 2 = by the breaks and the lengths they leave (2026-12-26), 3 = dark slides (2026-12-31)
CHOICES = ("auto", "strip", "panorama", "slides")
NAMES = {STRIP: "Strip holder", OPEN: "Open holder", SLIDES: "Slide holder", UNKNOWN: "Holder not recognised"}
CHOSEN_NAMES = {"strip": "Strip holder", "panorama": "Panorama holder", "slides": "Slide holder"}


def describe(about: dict, count: int) -> str:
    """What the page shows for a finding (`frame_windows`' second value) with `count` frames: "Strip holder · 6 frames",
    "Open holder · 3 frames", "Strip holder · 4 frames, 2 empty", "Holder not recognised · 6 windows"."""
    plural = lambda n, word: f"{n} {word}{'' if n == 1 else 's'}"  # noqa: E731
    without = sum(bool(f and f.get("empty")) for f in about.get("frames") or [])
    if about.get("fallback"):
        return f"Holder not recognised · {plural(count, 'window')}"
    name = CHOSEN_NAMES.get(about.get("chosen")) or NAMES.get(about.get("holder"), NAMES[UNKNOWN])
    return f"{name} · {plural(count - without, 'frame')}" + (f", {without} empty" if without else "")


def _is_grid(found: Finding, known: list, dpi: int) -> bool:
    """The frames found are windows of the strip holder at their places (each within GRID_NEAR of one, no gap cut
    inside a window): the windows of frames.find_windows stand for them, so the strip holder is cut as before."""
    if found.holder != STRIP or not known or not found.frames or found.gaps:
        return False
    near = GRID_NEAR * dpi / 25.4
    return all(any(abs(w[0] - f.first) <= near and abs(w[1] - f.last) <= near for w in known) for f in found.frames)


def _no_film(found: Finding, window: tuple) -> bool:
    """The window is open light nearly from end to end: no film lies in it."""
    a, b = window[:2]
    return sum(max(0, min(b, q) - max(a, p)) for p, q in found.light) >= NO_FILM * (b - a)


def off_along(found: Finding, dpi: int) -> int:
    """Lines by which the holder lies after its usual place along the film, by the edges `found`, where that is farther
    than frames.find_windows looks for an edge (SEARCH_LINES, 0.85 mm): it kept the usual lines then, though the finder
    had seen the true ones (issue 29). 0 where it finds them by itself, and where the frames do not agree."""
    usual = frames._windows(dpi)
    off = [min((a - w[i] for w in usual), key=abs) for f in found.frames for i, a, edge in ((0, f.first, f.start), (1, f.last, f.end)) if edge == "holder"]
    if len(off) < 2:
        return 0
    middle = sorted(off)[len(off) // 2]
    close = 0.4 * dpi / 25.4
    if abs(middle) <= 0.9 * frames.SEARCH_LINES * dpi / frames.DPI or sum(abs(v - middle) <= close for v in off) < 0.75 * len(off):
        return 0
    return middle


def frame_windows(samples, dpi: int = frames.DPI, width: int = frames.WIDTH, holder: str = "auto",
                  negative: bool = True) -> tuple:
    """(windows, about) of the pass `samples`: the windows (first line, line after the last, first pixel, pixel after
    the last; frames.find_windows' units) to cut and to plan, and what the page says of them: {"holder": strip, open,
    slides or unknown, "chosen": the person's choice of CHOICES, "fallback": the windows are frames.find_windows'
    because nothing was found (or the finder failed), "grid": the windows are frames.find_windows' (the strip holder,
    or the fallback), "holes", "confidence" (of the holder), "frames": per window
    {"start", "end", "confidence"} and "empty" for a window of the strip holder without film, "notes"}.

    The strip holder seen where its windows are (or chosen by the person) gives exactly frames.find_windows' windows,
    as before; anything else (a frame longer than a window, a half frame cut at its gaps, another holder) the frames
    found."""
    holder = holder if holder in CHOICES else "auto"
    ours = width % frames.WIDTH == 0

    def known() -> list:
        return frames.find_windows(samples, dpi, width) if ours else []

    def grid(windows: list, what: str, fallback: bool, notes: list) -> tuple:
        return windows, {"holder": STRIP if windows else UNKNOWN, "chosen": holder, "fallback": fallback, "grid": True, "holes": None,
                         "confidence": 0.0, "notes": notes, "frames": [{"start": what, "end": what, "confidence": 0.3} for _ in windows]}

    if holder == "strip":
        return grid(known(), "holder", False, ["the strip holder, as chosen: its windows at their known places"])
    try:
        found = find_frames(samples, dpi, width, negative and holder != "slides", slides=holder == "slides")
        if negative and holder == "auto" and found.holder == SLIDES:  # one picture in each mount: no clear film to cut it at
            found = find_frames(samples, dpi, width, False)
    except Exception as e:  # the finder is new: a pass it cannot read is cut as before
        return grid(known(), "grid", True, [f"the frame finder failed ({type(e).__name__}: {e})"])
    if found.fallback or not found.frames:
        return grid(known(), "grid", True, list(found.notes))
    windows, along = known(), 0
    if holder == "auto" and _is_grid(found, windows, dpi):
        along = off_along(found, dpi)
        if along:
            windows = frames.find_windows(samples, dpi, width, off=along)
        out, near = windows, GRID_NEAR * dpi / 25.4
        seen = lambda w: next((f for f in found.frames if abs(w[0] - f.first) <= near and abs(w[1] - f.last) <= near), None)  # noqa: E731
        marks = [{"start": f.start, "end": f.end, "confidence": f.confidence} if f else {"start": "grid", "end": "grid", "confidence": 0.3}
                 for f in map(seen, out)]
        for w, mark in zip(out, marks):
            if _no_film(found, w):
                mark["empty"] = True
    else:
        out = found.windows()
        marks = [{"start": f.start, "end": f.end, "confidence": f.confidence} for f in found.frames]
    return out, {"holder": found.holder, "chosen": holder, "fallback": False, "grid": out is windows, **({"along": along} if along else {}), "holes": found.holes,
                 "confidence": found.holder_confidence, "notes": list(found.notes), "frames": marks}
