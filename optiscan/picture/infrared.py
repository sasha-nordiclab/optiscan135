"""Dust and scratches from an infrared pass beside the visible one: the stored format, transmission, alignment, mask, places.

Needs numpy. Nothing here talks to the scanner. Written against synthetic data
(tests/picture/test_infrared.py); the film area, the local level and the thresholds were then set on the
first real infrared lines, one frame of a 135i at 3600 recorded with VueScan (docs/protocol.md,
"Infrared lines of a 135i read for dust"). Grain there is 0.8 % of the clear level.

Colour film dyes are nearly transparent in infrared, dust and scratches are not, so
the infrared pass is a picture of the defects alone. Coordinates: y = line, x =
pixel across, as in the pass. Pictures are float arrays; `rgb` is lines x width x 3.

The stored format, `<scan>/infrared.raw` beside `pass.raw` (an OpticFilm 135i, or an 8200i
scanned a frame at a time in the editor: optiscan/plustek/model8200i/editor8200i.py, as_infrared): uint16
little-endian, ONE value per pixel, as many lines as pass.raw and its width. pass.raw keeps the
colour lines as the chip sent them, its three sensor rows not on one line (frames.shift puts
them there when a picture is cut). infrared.raw has that done already: line y is the mean of
the three infrared channels at the place where the colour picture has its line y, that is the
line the frame windows count in (the stored line of blue; green is stored `shift[1]` lines
later, red `shift[0]`). So a frame window (first line, line after, first pixel, pixel after)
cuts the same piece of film out of both files, and nothing in the colour path changes.
`toggle_split` and `write_toggle` make the two files from the lines of a Toggle pass (infrared
and colour lines in turn); `stored` opens infrared.raw; `window_mask` and `shapes` are what the
editor's Dust window asks for a frame (app/scans/dust.py). `window_mask` works the frame in bands of
lines from the mapped files (`mask_in_bands`): the same mask as film_area, transmission and
dust_mask give for the whole picture at once, in under a gigabyte (about 800 MB for a frame at 3600 on four
threads).
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from optiscan.core.stored import here

from . import threads

FILE = "infrared.raw"
SHIFT = (24, 12, 0)  # frames.SHIFT (not imported: this module needs numpy only; tests/picture/test_infrared.py holds them equal)
# Pairs of lines the infrared rows lie after the colour rows of the same channel in a Toggle pass at 3600: 0.5 to 0.9
# measured on 700 specks of one frame (docs/protocol.md, "The stored infrared pass"), so the nearest whole line.
TOGGLE_LATE = 1
# (sure, maybe) of dust_mask for an infrared pass at 1200 dpi under a finer picture: averaged over three pixels each way a
# speck of 70 um is paler by half. Set on one frame of an 8200i (docs/protocol.md, "Infrared at a lower resolution").
LOW_LEVELS = (0.95, 0.98)
# The second look, for small dust (_faint_specks). The infrared picture is soft by itself: a speck of 4.5 pixels in the colour is
# about 9 lines by 11 pixels wide there, and so pale that the levels above miss most specks under 30 um. So a small spot that is dark in all
# three colours is asked after by itself: does the infrared hold back there what such a speck would, blurred as that picture is? Dust
# answers 1 to 2.5 times that, grain and detail of the picture 0, with a gap at 0.5 to 0.8 between them. On 13 frames of a 135i and an 8200i it
# added 5254 marks, some 1.6 % of them false (docs/protocol.md, "A second look for small dust"). Sizes in lines and pixels of a scan at 3600, 5184 pixels wide.
FAINT_DARK = 0.15        # how much darker than the film around, in the logarithm, in every colour (grain there: 0.025 to 0.035)
FAINT_PIXELS = (3, 120)  # the area of a spot darker than that
FAINT_LONG = 24          # ... and its longest side
FAINT_FOUND = 0.8        # the share of what is foretold that the infrared must show
FAINT_LIKE = 0.55        # ... and how alike the two must be over the pixels around the spot (a correlation)
FAINT_AROUND = 15        # ... which are this many to either side
FAINT_APART = 5          # a spot this near to a mark of the first look is left to that
FAINT_REACH = 40         # lines beyond a band a spot of it needs, out of its LEVEL_REACH: what is compared around it, and the blur
FLOOR = 1.0  # linear counts added before a logarithm, so black does not give minus infinity


# Lines of film the levels of one line reach: a band is worked with this much of its neighbours on either side.
AREA_REACH = 50    # film_area: half a box of 101 lines
LEVEL_REACH = 168  # _local_level: 12 cells of 8 lines to either side, then half a box of 127 (whole cells, so 168)


def film_area(ir, level=0.5, edge=15):
    """True where the pass sees film: infrared above `level` of the clear film (the 95th percentile
    of the pass), with `edge` pixels of the film's border left out. The holder reads about 2 % of
    the clear level on the 135i and would otherwise be one large defect. Dust holes inside the film
    stay in: a box of 101 pixels decides what is film, and what is not film but has film all round
    it (a defect wider than the box that lets under `level` through) is film too. Only a dark place
    that reaches the border of the picture is taken for the holder."""
    ir = np.asarray(ir, np.float32)
    return _film_edge(_fill_holes(_film(ir > _film_cut(ir, level))), edge)


def _film_cut(ir, level=0.5):
    """The infrared level above which a pixel is film (film_area). Reads at most ~4000 lines of `ir`."""
    step = max(1, ir.shape[0] // 2000)
    return level * np.percentile(np.asarray(ir[::step], np.float32), 95)


def _film(above):
    return _box(_box(above, 101, 0), 101, 1) > 0.5


def _fill_holes(film):
    """`film` (bool) with its holes made film, in place: the places that are not film and do not reach the border."""
    h, w = film.shape
    ys, x0, x1, lab = _runs(_Not(film))
    if len(ys):
        open_ = np.zeros(lab.max() + 1, bool)
        open_[lab[(ys == 0) | (ys == h - 1) | (x0 == 0) | (x1 == w)]] = True
        hole = ~open_[lab]
        if hole.any():
            first = np.searchsorted(ys, np.arange(0, h + 256, 256))
            for i, a in enumerate(range(0, h, 256)):
                r = slice(first[i], first[i + 1])
                film[a:a + 256] |= _paint(film[a:a + 256].shape, ys[r] - a, x0[r], x1[r], hole[r])
    return film


class _Not:
    """A boolean picture seen the other way round, for _runs, without a copy of it."""
    def __init__(self, picture):
        self.picture, self.shape = picture, picture.shape

    def __getitem__(self, rows):
        return ~self.picture[rows]


def _film_edge(film, edge=15):
    n = 2 * edge + 1
    return _box(_box(film, n, 0), n, 1) > 0.999


def clear_level(ir, q=90.0, smooth=1, area=None):
    """Infrared level of clean film, one value per column (width,): the `q` percentile of every
    column over the lines, in a box of `smooth` columns. Per column because the light is uneven
    across and the sensor pixels differ; along the strip it is taken as constant (a drift along the
    strip would need blocks of lines). Lines are subsampled to at most ~2000 for speed. With
    `area` (film_area) only film is counted; a column without film takes the level of the film."""
    step = max(1, ir.shape[0] // 2000)
    level = _clear(np.asarray(ir[::step]), None if area is None else np.asarray(area[::step]), q)
    return _box(level, smooth, 0) if smooth > 1 else level


SCRATCH_DIP, SCRATCH_REACH = 0.04, 50  # _unscratched: how far below its neighbours a column's level is no longer the light's


def _unscratched(level):
    """The clear level of the columns without the scratches that run the whole length of the film: a few columns whose
    level lies more than SCRATCH_DIP below the middle one of the SCRATCH_REACH columns to either side take that one.
    Left in, such a scratch counts half as clean film and is marked in pieces only (issue 5, 2026-12-23)."""
    if len(level) < 2 * SCRATCH_REACH + 1:
        return level
    wide = np.lib.stride_tricks.sliding_window_view(np.pad(level, SCRATCH_REACH, mode="edge"), 2 * SCRATCH_REACH + 1)
    around = np.median(wide, axis=1).astype(np.float32)
    return np.where(level < (1 - SCRATCH_DIP) * around, around, level)


def _clear(sample, inside, q=90.0, columns=512):
    """clear_level of the lines `sample` (`inside`: which of their pixels are film), without the scratches along it."""
    return _unscratched(_clear_columns(sample, inside, q, columns))


def _clear_columns(sample, inside, q, columns):
    """The level of every column by itself, `columns` columns at a time."""
    width = sample.shape[1]
    if inside is None:
        return np.concatenate([np.percentile(sample[:, a:a + columns].astype(np.float32), q, axis=0)
                               for a in range(0, width, columns)]).astype(np.float32)
    if not inside.any():
        return np.full(width, np.float32(np.percentile(sample.astype(np.float32), q)))

    def whole_film():
        """The level of the film as a whole, for the columns without film: the percentile of the film pixels, taken in
        pieces so that no second copy of the sample is made (boolean indexing keeps the order of the whole)."""
        film = np.concatenate([sample[a:a + 256][inside[a:a + 256]].astype(np.float32) for a in range(0, len(sample), 256)])
        return np.float32(np.percentile(film, q))

    def piece(a):
        """(the levels of the columns from `a` on, which of them have no film). np.percentile takes many columns at once
        only when all have as many values (np.nanpercentile calls Python for every column), so the columns are taken
        in groups of one count of film pixels."""
        part, on = sample[:, a:a + columns].astype(np.float32), inside[:, a:a + columns]
        count = on.sum(axis=0)
        level = np.empty(len(count), np.float32)
        whole = count == len(sample)
        if whole.any():  # every line of the column is film: nothing to leave out
            level[whole] = np.percentile(part[:, whole], q, axis=0)
        some = (count > 0) & ~whole
        if some.any():
            part = np.where(on[:, some], part[:, some], np.float32(np.nan))
            part.sort(axis=0)  # the film pixels of every column first (nan sorts last)
            counts, mine = count[some], np.empty(int(some.sum()), np.float32)
            for n in np.unique(counts):
                same = counts == n
                mine[same] = np.percentile(part[:n, same], q, axis=0)
            level[some] = mine
        return level, count == 0

    film_level, *pieces = _on_threads(lambda a: whole_film() if a is None else piece(a), [None, *range(0, width, columns)])
    for level, none in pieces:
        level[none] = film_level
    return np.concatenate([level for level, _ in pieces])


def transmission(ir, rgb=None, clear=None, iterations=5, sigmas=3.0, area=None, local=31, wide=127):
    """Infrared divided by the clean level: 1.0 is clean film, below it light is held back. float32.

    With `area` (film_area) everything outside the film is 1. With `local` the result is divided
    by its own level over a box of `local` pixels (`_local_level`), so slow changes (the light
    falling off towards the film's border, a fingerprint) are not taken for dust; 0 leaves it out.
    `wide`: the larger box that gives the level inside a defect wider than `local`; 0 takes the
    plain mean of the `local` box, which leaves the middle of such a defect at 1.

    With `rgb`, what is left of the picture in infrared (cyan dye takes a little near infrared) is
    removed: log infrared is fitted linearly on the logs of the three colours (and a constant), and
    the fit taken out, so the clean film stays at 1. Dust is dark in all four channels and would be
    learned as picture, so the fit is repeated on the pixels that fit the last round, within
    `sigmas` robust sigmas, and starts without the pixels below 0.9. Pixels are subsampled to
    ~100000 for the fit.

    The whole picture at once: `mask_in_bands` gives the same mask from mapped files in little memory."""
    ir = np.asarray(ir, np.float32)
    inside = None if area is None else np.asarray(area)
    clear = clear_level(ir, area=inside) if clear is None else clear
    coef = None
    if rgb is not None:
        rgb = np.asarray(rgb)
        stride = _fit_stride(ir.shape)
        coef = _picture_fit(_ratio(ir[::stride, ::stride], clear[::stride] if np.ndim(clear) else clear,
                                   None if inside is None else inside[::stride, ::stride]),
                            rgb[::stride, ::stride].reshape(-1, 3),
                            None if inside is None else inside[::stride, ::stride], iterations, sigmas)
    return _transmission(ir, clear, inside, None if rgb is None else [rgb[..., c] for c in range(3)], coef, local, wide)


def _ratio(ir, clear, inside):
    t = np.asarray(ir, np.float32) / np.maximum(clear, np.float32(1e-6))
    if inside is not None:
        t[~inside] = 1.0
    return t


def _transmission(ir, clear, inside, channels, coef, local, wide):
    """`transmission` of a piece of the picture, with the levels of the whole given: `clear` per column, `inside`
    the film area of the piece, `channels` its three colours and `coef` their fit (_picture_fit), or None."""
    t = _ratio(ir, clear, inside)
    if coef is not None:
        np.maximum(t, np.float32(1e-4), out=t)
        np.log(t, out=t)
        for c in range(3):
            part = np.maximum(np.asarray(channels[c], np.float32), np.float32(FLOOR))
            np.log(part, out=part)
            part *= np.float32(coef[c])
            t -= part
        t -= np.float32(coef[3])
        np.exp(t, out=t)
    if local:
        t /= np.maximum(_local_level(t, inside, local, wide), np.float32(1e-6))
    if inside is not None:
        t[~inside] = 1.0
    return t


def _fit_stride(shape) -> int:
    return max(1, int(np.sqrt(shape[0] * shape[1] / 1e5)))


def _picture_fit(t, rgb, inside, iterations=5, sigmas=3.0):
    """The fit of log `t` (some pixels of the picture, any shape) on the logs of their colours `rgb` (pixels x 3)
    and a constant: four coefficients."""
    ys = np.log(np.maximum(t, np.float32(1e-4))).ravel()
    xs = np.log(np.maximum(np.asarray(rgb, np.float32).reshape(-1, 3), FLOOR))
    xs = np.column_stack([xs, np.ones(len(xs))])
    on_film = np.ones(len(ys), bool) if inside is None else np.asarray(inside).ravel()
    keep = (ys > np.log(0.9)) & on_film
    coef = np.zeros(4)
    for _ in range(iterations):
        if keep.sum() < 50:
            break
        coef = np.linalg.lstsq(xs[keep], ys[keep], rcond=None)[0]
        res = ys - xs @ coef
        sigma = 1.4826 * np.median(np.abs(res[keep] - np.median(res[keep]))) + 1e-6
        keep = (np.abs(res) < sigmas * sigma) & on_film
    return coef


CELL, CELLS, DARK = 8, 12, 0.9  # _local_level: the side of a cell in pixels, how many cells it looks to either side, what is plainly dark


def _local_level(t, inside, n=31, wide=127):
    """The level of clean film around every pixel of `t`, for `transmission` to divide by.

    The plain mean of a box of `n` pixels (what `wide` = 0 gives) takes a defect for film: one wider than the box
    comes back to 1 in its middle and only its rim is found. So what is plainly dark is left out of the mean: a
    pixel below DARK of the clean level near it, that level being the largest mean of a cell of CELL x CELL film
    pixels within CELLS cells (dust only ever darkens). Where less than a tenth of the box is left, the same mean
    over a box of `wide` pixels is taken; where that has under a fiftieth left too (a defect wider than about
    `wide`, or no film near), the plain mean, as before. Pixels outside the film (`inside` False, set to 1 by the
    caller) count as clean. A piece of a picture gives the values of the whole when it starts on a line that is a
    multiple of CELL in the whole and has LEVEL_REACH lines of it to either side of the lines that are used."""
    if not wide:
        return _box(_box(t, n, 0), n, 1)
    h, w = t.shape
    rows, cols = np.arange(0, h, CELL), np.arange(0, w, CELL)
    film = np.ones(t.shape, np.float32) if inside is None else inside.astype(np.float32)
    total = np.add.reduceat(np.add.reduceat(t * film, rows, 0, dtype=np.float64), cols, 1)
    count = np.add.reduceat(np.add.reduceat(film, rows, 0, dtype=np.float64), cols, 1)
    cell = np.where(count >= CELL * CELL / 2, total / np.maximum(count, 1), 0).astype(np.float32)
    near = _dilate(cell, CELLS)
    clean = t >= np.float32(DARK) * np.repeat(np.repeat(near, CELL, 0)[:h], CELL, 1)[:, :w]
    if inside is not None:
        clean |= ~inside
    del film, total, count, cell, near
    if clean.all():
        return _box(_box(t, n, 0), n, 1)
    kept = np.where(clean, t, np.float32(0))
    share = _box(_box(clean, n, 0), n, 1)
    level = _box(_box(kept, n, 0), n, 1)
    poor = share < 0.1
    np.divide(level, share, out=level, where=~poor)
    if poor.any():  # rare: the larger box and the plain mean are worked only around these pixels
        ys, xs = np.nonzero(poor.any(axis=1))[0], np.nonzero(poor.any(axis=0))[0]
        reach = wide // 2 + 1
        box = (slice(max(0, ys[0] - reach), ys[-1] + 1 + reach), slice(max(0, xs[0] - reach), xs[-1] + 1 + reach))
        poor = poor[box]
        share = _box(_box(clean[box], wide, 0), wide, 1)
        some = poor & (share >= 0.02)
        level[box][some] = (_box(_box(kept[box], wide, 0), wide, 1)[some] / share[some])
        none = poor & ~some
        if none.any():
            level[box][none] = _box(_box(t[box], n, 0), n, 1)[none]
    return level


def _odd(n, scale) -> int:
    return max(3, int(n * scale) // 2 * 2 + 1)


def _faint_specks(t, channels, film, scale, first, after, local=31) -> list:
    """The small specks of the colour picture that the infrared shows too faintly for the levels: [(line, pixel, lines,
    first pixels, pixels after)], the middle of each and its runs, for those whose middle lies on the lines `first`
    to `after` of this piece. `t`: the transmission of the piece, `channels`: its three colours, `film`: its film area, `scale`: its lines and
    pixels to one of a scan at 3600, 5184 pixels wide, `local`: the box of its level (transmission). The piece must go on FAINT_REACH * `scale` lines beyond both."""
    ky, kx = scale
    dark = None
    for c in channels:
        log = np.log(np.maximum(np.asarray(c, np.float32), np.float32(FLOOR)))
        d = _box(_box(log, _odd(15, ky), 0), _odd(15, kx), 1)
        d -= _box(_box(log, _odd(3, ky), 0), _odd(3, kx), 1)
        dark = d if dark is None else np.minimum(dark, d, out=dark)
    del log, d
    dark[~film] = 0
    ys, x0, x1, lab = _runs(dark > FAINT_DARK)
    if not len(ys):
        return []
    n = x1 - x0
    area = np.bincount(lab, n)
    y = np.rint(np.bincount(lab, n * ys) / area).astype(int)
    x = np.rint(np.bincount(lab, n * (x0 + x1 - 1) / 2) / area).astype(int)
    ends = np.full((4, len(area)), -1 << 30)
    for row, v in zip(ends, (ys, -ys, x1 - 1, -x0)):
        np.maximum.at(row, lab, v)
    ry, rx = max(4, round(FAINT_AROUND * ky)), round(FAINT_AROUND * kx)
    good = ((area >= max(2, FAINT_PIXELS[0] * ky * kx)) & (area <= FAINT_PIXELS[1] * ky * kx) & (y >= first) & (y < after)
            & (ends[0] + ends[1] < FAINT_LONG * ky) & (ends[2] + ends[3] < FAINT_LONG * kx)
            & (y >= ry) & (y < len(t) - ry) & (x >= rx) & (x < t.shape[1] - rx))
    ids = np.flatnonzero(good)
    if not len(ids):
        return []
    # what the infrared would show of these spots: the light they hold back, blurred
    held = np.where(dark > 0.1, 1 - np.exp(-dark), np.float32(0)).astype(np.float32)
    del dark
    for _ in range(3):  # three boxes: near enough a bell 8 lines by 10 pixels wide at half its height
        held = _box(_box(held, _odd(7, ky), 0), _odd(9, kx), 1)
    if local:  # and a speck pales the level it is held against
        held -= _box(_box(held, local, 0), local, 1)
    dy, dx = np.meshgrid(np.arange(-ry, ry + 1, max(1, int(ky))), np.arange(-rx, rx + 1, max(1, int(kx))), indexing="ij")
    kept = []
    for some in np.array_split(ids, len(ids) // 2000 + 1):
        at = y[some, None, None] + dy, x[some, None, None] + dx
        want, have = held[at].astype(np.float64), 1 - t[at].astype(np.float64)
        want -= want.mean(axis=(1, 2), keepdims=True)
        have -= have.mean(axis=(1, 2), keepdims=True)
        both, own = (want * have).sum(axis=(1, 2)), (want * want).sum(axis=(1, 2))
        kept.append(some[(both > FAINT_FOUND * own) & (both > FAINT_LIKE * np.sqrt(own * (have * have).sum(axis=(1, 2))))])
    kept = np.concatenate(kept)
    order = np.argsort(lab, kind="stable")
    runs = np.searchsorted(lab[order], np.stack([kept, kept + 1]))
    return [(int(y[i]), int(x[i]), *(v[order[a:b]] for v in (ys, x0, x1))) for i, a, b in zip(kept, *runs)]


def _with_faint(mask, specks, scale):
    """`mask` (dust_mask before it is grown) with the specks of the second look put in as 64, in place: those that no mark
    of the first look is near."""
    ry, rx = (max(2, round(FAINT_APART * k)) for k in scale)
    free = [s for s in specks if not mask[max(0, s[0] - ry):s[0] + ry + 1, max(0, s[1] - rx):s[1] + rx + 1].any()]  # all are asked before one is put in
    for _, _, ys, x0, x1 in free:
        for y, a, b in zip(ys, x0, x1):
            np.maximum(mask[y, a:b], 64, out=mask[y, a:b])
    return mask


def mask_in_bands(ir, channels=None, sure=0.93, maybe=0.97, grow=1, local=31, wide=127, band=None, faint=None):
    """dust_mask(transmission(ir, rgb, area=film_area(ir))) of a large picture in little memory: `ir` (lines x
    width) and `channels` (the three colours of the same lines and pixels, each lines x width; None: no colour)
    may be views of mapped files, and are read `band` lines at a time (None: about six million pixels with the
    neighbours a band needs). Everything a band takes from beyond its own lines is either a level of the whole
    picture, found first from a few lines (the film's level, the clear level of each column, the fit of the
    colours), or reaches a known number of lines (AREA_REACH, LEVEL_REACH), which are read with the band. The
    defects, and the holes of the film area, are joined across the bands: they are worked as runs of the whole picture. The mask
    is that of the whole picture worked at once, to the last bit of a mean (tests/picture/test_infrared.py). The bands are
    worked on the shared threads (threads.py): each writes only its own lines, and as many are in memory at a time as
    there are threads.
    `faint`: (lines, pixels) of this picture to one of a scan at 3600, 5184 pixels wide, asks for the second look too (_faint_specks,
    with the colours only); what it adds is 64 in the mask."""
    h, w = ir.shape
    if band is None:
        band = 6_000_000 // max(w, 1) - 2 * LEVEL_REACH
    band = max(CELL, band // CELL * CELL)
    # the film area, kept as a bit per pixel
    cut, edge = _film_cut(ir), 15
    film = np.zeros((h, w), bool)
    lines = band + 2 * (LEVEL_REACH - AREA_REACH)  # as many lines read at a time as for the transmission

    def area_of(a):
        r0, r1 = max(0, a - AREA_REACH), min(h, a + lines + AREA_REACH)
        film[a:a + lines] = _film(np.asarray(ir[r0:r1], np.float32) > cut)[a - r0:a - r0 + lines]

    _on_threads(area_of, range(0, h, lines))
    _fill_holes(film)
    area = np.zeros((h, (w + 7) // 8), np.uint8)

    def edge_of(a):
        r0, r1 = max(0, a - edge), min(h, a + lines + edge)
        area[a:a + lines] = np.packbits(_film_edge(film[r0:r1], edge)[a - r0:a - r0 + lines], axis=1)

    _on_threads(edge_of, range(0, h, lines))
    del film

    def inside(rows):
        return np.unpackbits(area[rows], axis=1, count=w).astype(bool)

    # the levels of the whole picture
    step = max(1, h // 2000)
    clear = _clear(np.asarray(ir[::step]), inside(slice(None, None, step)))
    coef = None
    if channels is not None:
        stride = _fit_stride((h, w))
        on = inside(slice(None, None, stride))[:, ::stride]
        rgb = np.stack([np.asarray(c[::stride, ::stride]) for c in channels], axis=-1).reshape(-1, 3)
        coef = _picture_fit(_ratio(ir[::stride, ::stride], clear[::stride], on), rgb, on)
        del rgb, on
    # the transmission, band by band, kept only as 0 clean, 1 maybe, 2 sure
    level = np.zeros((h, w), np.uint8)
    faint = None if channels is None else faint
    more = FAINT_REACH * max(1, int(np.ceil(faint[0]))) if faint else 0

    def level_of(a):
        r0, r1 = max(0, a - LEVEL_REACH), min(h, a + band + LEVEL_REACH)  # the same with and without the second look: so is the first
        film = inside(slice(r0, r1))
        t = _transmission(ir[r0:r1], clear, film, None if channels is None else [c[r0:r1] for c in channels], coef, local, wide)
        own = t[a - r0:a - r0 + band]
        level[a:a + band] = (own < maybe).view(np.uint8) + (own < sure).view(np.uint8)
        if not faint:
            return []
        q0, q1 = max(0, a - more), min(h, a + band + more)
        part = slice(q0 - r0, q1 - r0)
        return [(y + q0, x, ys + q0, x0, x1) for y, x, ys, x0, x1 in _faint_specks(
            t[part], [c[q0:q1] for c in channels], film[part], faint, a - q0, min(h, a + band) - q0, local)]

    specks = [s for some in _on_threads(level_of, range(0, h, band)) for s in some]
    del area
    _hysteresis(level)
    return _dilate_rows(_with_faint(level, specks, faint) if specks else level, grow)


def aligned(ir, rgb, reach=(12, 3), block=400):
    """The infrared pass on the lines and pixels of the visible one, and the shift found.

    Per block of `block` lines the shift (dy, dx) is searched within +-reach: ir[y+dy, x+dx] belongs
    to rgb[y, x]. Both pictures are high-passed in the log (a box of 15 pixels away) and only the
    dark side kept, since dust is dark in both; the strongest dark places of the visible block are
    looked up in the infrared at every shift. A block with fewer than 20 such places, or no clear
    best shift (best score under twice the median), takes the shift of the nearest block that has
    one (0, 0 if none has). Whole pixels only: a first version, no resampling between pixels, and a
    shift constant within a block. Returns (ir_aligned float32, shifts int array (blocks, 2))."""
    ir = np.asarray(ir, np.float32)
    n, w = ir.shape
    ry, rx = reach
    shifts = np.zeros((-(-n // block), 2), int)
    found = np.zeros(len(shifts), bool)
    log_v = np.log(np.maximum(np.asarray(rgb, np.float32), FLOOR)).mean(axis=2)
    log_i = np.log(np.maximum(ir, FLOOR))
    for b in range(len(shifts)):
        y0, y1 = b * block, min(n, (b + 1) * block)
        lo, hi = max(0, y0 - ry), min(n, y1 + ry)
        hv = _dark(log_v[lo:hi])[y0 - lo:y1 - lo]
        hi_ = _dark(log_i[lo:hi])
        cut = 4.0 * 1.4826 * np.median(np.abs(hv[hv < 0])) if (hv < 0).any() else np.inf
        yy, xx = np.nonzero(hv < -cut)
        if len(yy) < 20:
            continue
        if len(yy) > 3000:
            top = np.argpartition(hv[yy, xx], 3000)[:3000]
            yy, xx = yy[top], xx[top]
        dv = np.maximum(hv[yy, xx], -1.5)
        scores = {}
        for dy in range(-ry, ry + 1):
            for dx in range(-rx, rx + 1):
                py = np.clip(yy + y0 + dy - lo, 0, hi_.shape[0] - 1)
                px = np.clip(xx + dx, 0, w - 1)
                scores[dy, dx] = float((dv * np.maximum(hi_[py, px], -1.5)).sum())
        best = max(scores, key=scores.get)
        if scores[best] > 2.0 * max(np.median(list(scores.values())), 1e-9):
            shifts[b], found[b] = best, True
    if found.any():
        have = np.nonzero(found)[0]
        for b in np.nonzero(~found)[0]:
            shifts[b] = shifts[have[np.argmin(np.abs(have - b))]]
    out = np.empty_like(ir)
    for b, (dy, dx) in enumerate(shifts):
        y0, y1 = b * block, min(n, (b + 1) * block)
        rows = np.clip(np.arange(y0, y1) + dy, 0, n - 1)
        out[y0:y1] = ir[rows][:, np.clip(np.arange(w) + dx, 0, w - 1)]
    return out, shifts


def dust_mask(t, sure=0.93, maybe=0.97, grow=1):
    """uint8 mask of defects in the transmission `t`: 255 where `t` < `sure`, 128 where it is below
    `maybe` and connected (8 neighbours) to a sure place, 0 elsewhere; grown by `grow` pixels. A lone
    place below `maybe` is grain or picture left over, and is not taken. The levels are those of
    the real 135i frame: grain 0.8 %, so `maybe` is about 4 and `sure` about 9 of its sigmas."""
    t = np.asarray(t)
    level = (t < maybe).astype(np.uint8)
    level[t < sure] = 2
    return _dilate_rows(_hysteresis(level), grow)


def _hysteresis(level, block=256):
    """`level` (uint8: 0 clean, 1 maybe, 2 sure) made into the mask in place: 255 sure, 128 a maybe that is
    connected to a sure place, 0 the rest. Works on the runs of the picture, `block` lines at a time."""
    ys, x0, x1, lab = _runs(level)
    if not len(ys):
        return level
    width = level.shape[1] + 1
    good = np.zeros(lab.max() + 1, bool)
    key = ys * width + x0
    for a in range(0, level.shape[0], block):
        sy, sx = np.divmod(np.flatnonzero(level[a:a + block] == 2), level.shape[1])  # a flat search: np.nonzero of two dimensions is several times slower
        run = np.searchsorted(key, (sy + a) * width + sx, side="right") - 1
        good[lab[run]] = True
    use = good[lab]
    first = np.searchsorted(ys, np.arange(0, level.shape[0] + block, block))
    for i, a in enumerate(range(0, level.shape[0], block)):
        part = level[a:a + block]
        r = slice(first[i], first[i + 1])
        painted = _paint(part.shape, ys[r] - a, x0[r], x1[r], use[r])
        part[:] = np.where(part == 2, 255, painted.view(np.uint8) * np.uint8(128))
    return level


def places(mask, min_pixels=3):
    """Connected defects of `mask` (any value above 0, 8 neighbours) as [{"x", "y", "r", "pixels"}]:
    centre in pixels of the pass and radius of the circle of the same area, the shape of the editor's
    found places (app/scans/dust.py). Places under `min_pixels` are left out."""
    ys, x0, x1, lab = _runs(np.asarray(mask) > 0)
    if not len(ys):
        return []
    n = x1 - x0
    count = np.bincount(lab, n)
    sx = np.bincount(lab, n * (x0 + x1 - 1) / 2.0)
    sy = np.bincount(lab, n * ys.astype(float))
    return [{"x": float(sx[i] / count[i]), "y": float(sy[i] / count[i]),
             "r": float(np.sqrt(count[i] / np.pi)), "pixels": int(count[i])}
            for i in range(len(count)) if count[i] >= min_pixels]


# ---- the stored infrared pass ----
def toggle_split(lines, shift=SHIFT, late=TOGGLE_LATE, first=0, count=None):
    """The lines of a Toggle pass of a 135i (lines x width x 3, uint16: an infrared line, then the colour line of the
    same place, and so on) as the two stored pictures: (colour, infrared). `colour` is the colour lines as they came
    (pairs x width x 3, what pass.raw holds); `infrared` (pairs x width, uint16) is one value per pixel on the lines of
    the picture, see the module's docstring: infrared[y] = mean over the channels c of the infrared line
    y + shift[c] + late. `shift` is frames.shift(dpi) of the pass, `late` the pairs the infrared rows lag behind the
    colour ones. Past the end of the pass the last infrared line is held. An odd line at the end is dropped.
    `first`, `count`: only these pairs (for a pass too large for memory; write_toggle goes through it so)."""
    pairs = lines.shape[0] // 2
    count = pairs - first if count is None else min(count, pairs - first)
    colour = np.asarray(lines[2 * first + 1:2 * (first + count):2])
    total = np.zeros((count, lines.shape[1]), np.uint32)
    for c, s in enumerate(shift):
        at = np.minimum(np.arange(first, first + count) + s + late, pairs - 1)
        total += np.asarray(lines[2 * at[0]:2 * at[-1] + 1:2, :, c])[at - at[0]] if count else 0
    return colour, ((total + len(shift) // 2) // len(shift)).astype("<u2")


def write_toggle(lines, folder, shift=SHIFT, late=TOGGLE_LATE, block=1024) -> int:
    """Writes pass.raw and infrared.raw of a Toggle pass into the scan folder `folder`, `block` pairs at a time
    (`lines` may be a memory map of what the scanner sent). Returns the number of lines of each. pass.json and
    scan.json are the caller's. The infrared picture is then laid across on the colour one by the edges of the
    holder's window (`lay_across`)."""
    folder = Path(folder)
    pairs = lines.shape[0] // 2
    with open(folder / "pass.raw", "wb") as colour_file, open(folder / FILE, "wb") as infrared_file:
        for first in range(0, pairs, block):
            colour, infra = toggle_split(lines, shift, late, first, block)
            colour_file.write(np.ascontiguousarray(colour, "<u2").tobytes())
            infrared_file.write(infra.tobytes())
    lay_across(folder, lines.shape[1], block)
    return pairs


def lay_across(folder, width: int, block: int = 1024):
    """infrared.raw of the scan folder `folder` moved across onto its pass.raw (lines of `width` pixels) by the
    edges of the holder's window (across_shifts, moved_across), `block` lines at a time. Returns the shifts, kept
    in infrared.json of the folder too, or None with the file left as it is: no edges found."""
    folder = Path(folder)
    try:
        infra = np.memmap(here(folder / FILE), dtype="<u2", mode="r+").reshape(-1, width)
        colour = np.memmap(here(folder / "pass.raw"), dtype="<u2", mode="r").reshape(-1, width, 3)
    except (OSError, ValueError):
        return None
    shifts = across_shifts(infra, colour) if len(infra) == len(colour) else None
    if shifts:
        for first in range(0, len(infra), block):
            infra[first:first + block] = moved_across(np.array(infra[first:first + block]), shifts)
        infra.flush()
        (folder / "infrared.json").write_text(json.dumps({"across": shifts}, indent=1))
    return shifts


def of_pass(lines, shift, per: int = 1, backward: bool = False):
    """The lines of a pass by the infrared light alone (lines x width x 3, uint16, as the scanner sent them) as the
    stored infrared picture of the same stretch (lines * per x width, uint16): one value per pixel, the three
    channel rows put on one line (`shift` is frames.shift of the pass's own dpi), on the lines of the colour picture.
    `per`: lines of the colour picture to a line of this pass (3 for a pass at 1200 beside a picture at 3600): every
    line is held that many times. `backward`: the pass ran from the far end, its lines are turned round first."""
    lines = np.asarray(lines)[::-1] if backward else np.asarray(lines)
    count = lines.shape[0]
    total = np.zeros((count, lines.shape[1]), np.uint32)
    for c, s in enumerate(shift):
        total += lines[np.minimum(np.arange(count) + s, count - 1), :, c]
    one = ((total + len(shift) // 2) // len(shift)).astype("<u2")
    return np.repeat(one, per, axis=0) if per > 1 else one


COLOUR_HOLDER = 0.1  # of the way from the darkest line of a colour part to its lightest: below it a line is the holder's


def along_shift(infra, colour, reach: int = 400, least: float = 0.5, green: int = 0) -> int:
    """Lines by which the infrared picture `infra` (lines x width) lies after the colour picture `colour` (lines x
    width x 3) of the same stretch: infra[y + d] is the place of the picture's line y. `green`: how many lines later
    than the picture's the green ones stand in `colour` (frames.shift, for lines as the scanner sent them). Found from where the holder's bars
    stand in both (dark in each; the film is light in both), by the brightness of every line across. 0 when the
    two do not agree better than `least` anywhere within `reach` lines (no bar in the stretch, or no film), or only at
    the very end of the reach.
    The infrared goes through any picture, so half way between its darkest and its lightest line tells film from
    holder. In the colour an ordinary picture lies below that half (the lightest lines are the clear film between two
    frames), and dense frames were laid up to 400 lines off (found and repaired by sipkewoudstra, issue 28)."""
    step = max(1, infra.shape[1] // 256)
    a = np.asarray(infra[:, ::step], np.float32).mean(1)
    b = np.asarray(colour[green:, ::step, 1], np.float32).mean(1)
    n = min(len(a), len(b))
    a, b = a[:n], b[:n]
    a, b = a > (a.max() + a.min()) / 2, b > b.min() + COLOUR_HOLDER * (b.max() - b.min())  # film or holder, line by line
    if n < 4 * reach or a.all() or b.all() or not a.any() or not b.any():
        return 0
    best, at = least, 0
    for d in range(-reach, reach + 1):
        same = (a[max(0, d):n + min(0, d)] == b[max(0, -d):n - max(0, d)]).mean()
        score = 2 * same - 1
        if score > best or (score == best and abs(d) < abs(at)):
            best, at = score, d
    return at if abs(at) < reach else 0


DUST_BOX = 6       # dust_place: half the box of film a speck is held against, in pairs of lines and pixels
DUST_SURE = 2.5    # ... how many times the best match must exceed the best one elsewhere to be believed (2.8 to 60 on
                   # eight frames of two scanners), and
DUST_SEVERAL = 5   # ... how many places of the film must bear it out, as many as there were of equal weight (_borne). On the same
                   # frames 28 and more; with the infrared of another frame, or a few specks put anywhere, 3.8 at the most where the
                   # match looked sure (but for one of 208, of 6.4): one speck beside one dark spot of the picture is a match without a rival
DUST_BLOCKS = 3    # ... pieces along and across the frame its drift is measured in
PIECE_SEVERAL = 4  # ... and the places that must bear out a piece of the frame
DRIFT_LINES = 20   # ... the most the film was seen to drift within a frame is 17 lines: a steeper line is a piece gone wrong
FOLLOW = (100, 200)    # _followed: every so many pairs of lines the place is measured anew, on so many
FOLLOW_REACH = (20, 30)  # ... as far as this from the straight line, in pairs of lines and of pixels
SWING = 4          # ... pairs of pixels: from here on the picture has swung aside, less is the noise of the measure
CELL = 24          # _borne: pairs


def _pairs(a):
    """`a` at half its size, every value the mean of 2 x 2."""
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    a = np.asarray(a[:h, :w], np.float32)
    return (a[::2, ::2] + a[1::2, ::2] + a[::2, 1::2] + a[1::2, 1::2]) / 4


def _specks(a, least):
    """How far every pixel of `a` is darker than the film around it, in units of how uneven the film is there, above `least` of
    them; 0 on the holder and beside it. Against the unevenness, because the edges of a picture are darker by far more than
    dust in a plain place is, and outweighed it. A line of the film's whole length says nothing of where along it one is:
    every column less its own mean."""
    def mean(v, n):
        return _box(_box(v, n, 0), n, 1)

    box, wide = 2 * DUST_BOX + 1, 41
    lit = a > np.percentile(a, 90) * 0.02
    film = mean(lit.astype(np.float32), box) > 0.999
    if not film.any():
        return np.zeros(a.shape, np.float32)
    v = np.log(np.maximum(a, np.float32(FLOOR)))
    d = np.where(film, np.clip(mean(v, box) - v, -0.3, 0.3), 0).astype(np.float32)
    d /= np.maximum(np.sqrt(mean(d * d, wide) / np.maximum(mean(film.astype(np.float32), wide), 0.05)), np.float32(0.004))
    grain = 1.4826 * float(np.median(np.abs(d[film][::7])))
    d = np.where(film, np.clip(d - least * grain, 0, 6), 0).astype(np.float32)
    return d - d.mean(axis=0)


def _match(a, b, along: int, across: int):
    """Where `a` lies on `b` (same shape): (lines, pixels, sure) with a[y + lines, x + pixels] the place of b[y, x], to a
    part of a pixel, within the reach given; `sure`: the match against the best one more than 8 lines or 4 pixels off."""
    shape = (a.shape[0] + along + 1, a.shape[1] + across + 1)
    c = np.fft.irfft2(np.fft.rfft2(a, shape) * np.conj(np.fft.rfft2(b, shape)), shape)
    c = c[np.ix_(np.arange(-along, along + 1) % shape[0], np.arange(-across, across + 1) % shape[1])]
    y, x = (int(v) for v in np.unravel_index(c.argmax(), c.shape))
    top = float(c[y, x])
    other = c.copy()
    other[max(0, y - 8):y + 9, max(0, x - 4):x + 5] = 0  # the film drifts within a frame, which draws the match out along it
    if top <= 0 or y in (0, 2 * along) or x in (0, 2 * across):  # at the end of the reach: the true place may be beyond it
        return 0.0, 0.0, 0.0

    def finer(lo, hi):  # the top of the parabola through the match and its neighbours
        bend = lo - 2 * top + hi
        return 0.5 * (lo - hi) / bend if bend < 0 else 0.0

    dy, dx = y - along + finer(c[y - 1, x], c[y + 1, x]), x - across + finer(c[y, x - 1], c[y, x + 1])
    return float(dy), float(dx), top / max(float(other.max()), 1e-9)  # (they go into infrared.json)


def _borne(a, b, dy: int, dx: int) -> float:
    """How many places of the film bear out that a[y + dy, x + dx] is the place of b[y, x]: the match counted in cells of
    CELL x CELL, as so many cells of equal weight (the square of the sum over the sum of the squares)."""
    h, w = b.shape
    y0, y1, x0, x1 = max(0, -dy), min(h, a.shape[0] - dy), max(0, -dx), min(w, a.shape[1] - dx)
    h, w = (y1 - y0) // CELL, (x1 - x0) // CELL
    if h < 1 or w < 1:
        return 0.0
    y1, x1 = y0 + h * CELL, x0 + w * CELL
    near = _box(_box(np.maximum(a, 0), 5, 0), 3, 1)  # the film drifts by a few lines under one match
    cells = (near[y0 + dy:y1 + dy, x0 + dx:x1 + dx] * np.maximum(b[y0:y1, x0:x1], 0)).reshape(h, CELL, w, CELL).sum((1, 3), dtype=np.float64)
    square = float((cells * cells).sum())
    return float(cells.sum()) ** 2 / square if square > 0 else 0.0


def _believed(a, b, along: int, across: int, several: float):
    """`_match` and how many places of the film bear it out, or None where it is not sure or they are too few."""
    dy, dx, sure = _match(a, b, along, across)
    if sure < DUST_SURE or (places := _borne(a, b, round(dy), round(dx))) < several:
        return None
    return dy, dx, sure, places


def dust_place(infra, colour, red: int = 0, reach: int = 400):
    """How the infrared picture `infra` (lines x width) lies on the colour one `colour` (lines x width x 3, its red stored
    `red` lines later) by the dust both show, or None when too little of it agrees: {"late": (at line 0, more per line),
    "path": how it leaves that line (_followed) or None, "shifts": as across_shifts gives them, "sure", "places": how many of
    the film bear it out}. infra[y + late(y)] is the place of the picture's line y.
    Needs no bar of the holder in sight: a panorama holder has none between its frames, and there along_shift left the
    infrared 104 to 140 lines off (issue 5, 2026-12-23). The film drifts too, by ten lines within a frame, so the place is
    measured once for the frame and then in DUST_BLOCKS pieces each way, a straight line through what they say; from there it
    is followed along the frame."""
    n = min(len(infra), len(colour) - red)
    if n < 4 * reach:
        return None
    a, b = _specks(_pairs(infra[:n]), 5), _specks(_pairs(colour[red:red + n, :, 0]), 3)  # the picture hides more in the colour
    whole = _believed(a, b, reach // 2, 6, DUST_SEVERAL)
    if whole is None:
        return None
    dy, dx, sure, places = whole
    k = round(dy)
    lo, hi = max(0, -k), min(len(b), len(a) - k)  # the lines of the picture the infrared has too
    a, b = a[lo + k:hi + k], b[lo:hi]
    on = np.flatnonzero(np.abs(b).sum(axis=0) > 0)
    if not len(on):
        return None
    left, right, rows, cols = int(on[0]), int(on[-1]) + 1, [], []
    for i in range(DUST_BLOCKS):
        y0, y1 = len(b) * i // DUST_BLOCKS, len(b) * (i + 1) // DUST_BLOCKS
        if one := _believed(a[y0:y1], b[y0:y1], 12, 6, PIECE_SEVERAL):
            rows.append((lo + (y0 + y1) / 2, k + one[0]))
        x0, x1 = left + (right - left) * i // DUST_BLOCKS, left + (right - left) * (i + 1) // DUST_BLOCKS
        if one := _believed(a[:, x0:x1], b[:, x0:x1], 12, 6, PIECE_SEVERAL):
            cols.append(((x0 + x1) / 2, one[1]))

    def line(points, plain, most):  # (value at 0, more per unit); two pieces next to each other say too little of a slope
        if len(points) == DUST_BLOCKS:
            at, value = np.array(points).T
            more, zero = np.polyfit(at, value, 1)
            if abs(more) * (at[-1] - at[0]) <= most and np.abs(zero + more * at - value).max() <= most / 4:
                return float(zero), float(more)
        return plain, 0.0  # pieces that do not lie on a line: what the whole frame said

    (y_at, y_more), (x_at, x_more) = line(rows, dy, DRIFT_LINES / 2), line(cols, dx, ACROSS_REACH)
    path = _followed(a, b, left, right, lo, k, lambda y: y_at + y_more * y, lambda x: x_at + x_more * x)
    ends = [(2.0 * x, -2 * (x_at + x_more * x)) for x in (left, right)]  # pixels the colour lies after the infrared
    return {"late": (2 * y_at, y_more), "path": path, "shifts": tuple(ends), "sure": round(sure, 2), "places": round(places, 1)}


def _followed(a, b, left: int, right: int, lo: int, k: int, late, aside):
    """How the picture leaves the straight line `late(y)` (pairs of lines) along the frame, by the same dust in pieces of FOLLOW:
    {"lines", "late": (left, right), "aside", "at": (x left, x right)}, at every line of "lines" the lines the infrared lies late
    by beyond the straight one, at the pixels "at", and the pixels it lies aside; or None. `a` and `b`: the specks of the infrared
    from line lo + k on and of the picture from `lo`; `aside(x)`: the pairs of pixels they lie apart already.
    The holder does not move quite evenly: 4 to 7 lines to and fro within a frame of a 135i. And the first frame after the holder
    turned round has swung on one owner's: 42 to 50 pixels aside and half a degree round over its first 2000 lines, back
    within 600 (issues 26 and 28, 2026-12-24). So the two halves of the frame are measured each for itself, and where they
    say no such thing the frame's whole width once, along the film only."""
    step, size = FOLLOW

    def measured(x0, x1):
        found = []
        for y in range(0, len(b) - size + 1, step):
            d = round(late(lo + y + size / 2)) - k  # the straight line's place, so far is it from there on
            if y + d < 0 or y + d + size > len(a):
                continue
            if one := _believed(a[y + d:y + d + size, x0:x1], b[y:y + size, x0:x1], *FOLLOW_REACH, PIECE_SEVERAL):
                at = lo + y + size / 2
                found.append((at, k + d + one[0] - late(at), one[1] - aside((x0 + x1) / 2), one[2]))
        near = lambda p, q: abs(p[1] - q[1]) <= 2.5 and abs(p[2] - q[2]) <= 6  # noqa: E731
        return [p for i, p in enumerate(found) if p[3] >= 2 * DUST_SURE or any(near(p, q) for q in found[max(0, i - 1):i] + found[i + 1:i + 2])]

    middle = (left + right) // 2
    one, other = ({p[0]: p for p in measured(*half)} for half in ((left, middle), (middle, right)))
    both = sorted(one.keys() & other.keys())
    if both and sum(abs(p[2]) >= SWING for p in one.values()) + sum(abs(p[2]) >= SWING for p in other.values()) >= 4:
        lines = np.array(sorted(one.keys() | other.keys()))
        known = {y: other[y][1] - one[y][1] for y in both}  # where one half says nothing: as at the nearest lines
        known.update({y: 0.0 for y in one.keys() ^ other.keys() if abs((one.get(y) or other[y])[2]) < SWING})  # but not swung: not turned
        turned = np.interp(lines, sorted(known), [known[y] for y in sorted(known)])
        l = np.array([one[y][1] if y in one else other[y][1] - t for y, t in zip(lines, turned)])
        sideways = np.array([np.mean([h[y][2] for h in (one, other) if y in h]) for y in lines])  # the film is stiff: the same for both
        if abs(sideways[-1]) >= SWING and lo + len(b) - lines[-1] >= 2 * size:  # little dust after it: the swing is not to last for ever
            lines = np.append(lines, lines[-1] + 1.5 * size)
            l, turned, sideways = (np.append(v, 0.0) for v in (l, turned, sideways))
        return {"lines": 2 * lines, "late": (2 * l, 2 * (l + turned)), "aside": 2 * sideways, "at": (1.5 * left + 0.5 * right, 0.5 * left + 1.5 * right)}
    whole = np.array(measured(left, right))
    if len(whole) < 3:
        return None
    light = np.minimum(whole[:, 3], 10)  # each with its neighbours, the surer the more
    pad = lambda v: np.pad(v, 1)  # noqa: E731
    near = lambda v: pad(v)[:-2] + 2 * v + pad(v)[2:]  # noqa: E731
    along = 2 * near(whole[:, 1] * light) / near(light)
    return {"lines": 2 * whole[:, 0], "late": (along, along), "aside": np.zeros(len(whole)), "at": (2.0 * left, 2.0 * right)}


def moved_along(infra, late, path=None):
    """`infra` with its lines on those of the picture: `late` and `path` as dust_place gives them. The nearest line is taken
    (and the nearest pixel, where the picture swung aside); past the ends the last one there is."""
    infra = np.asarray(infra)
    y, last = np.arange(len(infra)), len(infra) - 1
    source = y + late[0] + late[1] * y
    if path is None:
        return infra[np.clip(np.rint(source).astype(np.int64), 0, last)]
    l, r = (np.interp(y, path["lines"], v) for v in path["late"])
    if not np.any(path["aside"]):
        return infra[np.clip(np.rint(source + l).astype(np.int64), 0, last)]
    x, (x0, x1) = np.arange(infra.shape[1]), path["at"]
    share, sideways = (x - x0) / (x1 - x0), np.rint(np.interp(y, path["lines"], path["aside"])).astype(np.int64)
    out = np.empty_like(infra)
    for i in range(len(infra)):
        lines = np.rint(source[i] + l[i] + (r[i] - l[i]) * share).astype(np.int64)
        out[i] = infra[np.clip(lines, 0, last), np.clip(x + sideways[i], 0, len(x) - 1)]
    return out


ACROSS_REACH = 5.0  # pixels: an edge found farther than this from itself in the other picture is not believed


def _window_edges(profile):
    """Where across the holder's window begins and ends in `profile` (the brightness of every pixel across, lines
    averaged): the two places, to a part of a pixel, where it passes half way between the holder beside the edge
    and the film inside it. None when there is no such edge 60 pixels clear of the line's ends."""
    p = np.asarray(profile, np.float64)
    film = np.nonzero(p > (np.percentile(p, 90) + np.percentile(p, 2)) / 2)[0]
    if not len(film) or film[0] < 62 or film[-1] > len(p) - 63:
        return None
    out = []
    for edge, way in ((int(film[0]), 1), (int(film[-1]), -1)):
        half = (p[edge + way * 20:edge + way * 60:way].mean() + p[edge - way * 60:edge - way * 20:way].mean()) / 2
        seg = p[edge - way * 15:edge + way * 15:way]  # from the holder into the film
        i = int(np.argmax(seg > half))
        if i == 0 or seg[i] == seg[i - 1]:
            return None
        out.append(edge - way * 15 + way * (i - 1 + (half - seg[i - 1]) / (seg[i] - seg[i - 1])))
    return out


def across_shifts(infra, colour, block: int = 400, least: int = 3):
    """How the infrared picture lies on the colour one across, from the two edges of the holder's window, which are
    in every picture (the author, 2026-12-19): ((x left, pixels the colour's edge lies after the infrared's), (x
    right, the same)), or None. `infra` (lines x width) and `colour` (lines x width x 3; its red is read, the
    lightest through a negative) are the same stretch, laid along already. Per `block` lines with film in them the
    edges of both are found (_window_edges) and the middle one of the blocks is taken; fewer than `least` blocks
    with both edges within ACROSS_REACH of themselves give None. On the owner's Toggle frame: -0.6 at pixel 980
    and +1.6 at 4394 in every block, the infrared picture 0.06 % the smaller (the vendor's driver resizes every
    infrared line across by factors from the scanner's flash)."""
    infra = np.asarray(infra)
    found = []
    for y in range(0, infra.shape[0] - block + 1, block):
        a = np.asarray(infra[y:y + block], np.float32)
        rows = a.mean(1) > (a.max() + a.min()) / 2  # the lines with film: not a bar of the holder
        if rows.sum() < block // 2:
            continue
        ir, rgb = _window_edges(a[rows].mean(0)), _window_edges(np.asarray(colour[y:y + block, :, 0], np.float32)[rows].mean(0))
        if ir and rgb and all(abs(c - i) <= ACROSS_REACH for c, i in zip(rgb, ir)):
            found.append((ir[0], rgb[0] - ir[0], ir[1], rgb[1] - ir[1]))
    if len(found) < least:
        return None
    x0, d0, x1, d1 = (float(v) for v in np.median(np.array(found), axis=0))
    return (x0, d0), (x1, d1)


def moved_across(infra, shifts):
    """`infra` (lines x width) laid across on the colour picture by `shifts` (across_shifts): the shift at every
    pixel on the straight line through the two edges', parts of a pixel taken straight between neighbours. The
    same array when `shifts` is None."""
    if not shifts:
        return infra
    (x0, d0), (x1, d1) = shifts
    infra = np.asarray(infra)
    width = infra.shape[1]
    x = np.arange(width, dtype=np.float64)
    source = np.clip(x - (d0 + (d1 - d0) * (x - x0) / (x1 - x0)), 0, width - 1)  # what is at x of the colour is at x - shift here
    lo = np.minimum(source.astype(np.int64), width - 2)
    part = (source - lo).astype(np.float32)
    return np.rint(infra[:, lo] * (1 - part) + infra[:, lo + 1] * part).astype("<u2")


def stored(folder, width: int, lines: int):
    """infrared.raw of the scan folder as a read-only map (lines x width), or None when the scan has none or it is not
    of the size of its pass (cut short, or of another pass)."""
    path = Path(folder) / FILE
    try:
        if lines <= 0 or path.stat().st_size != lines * width * 2:
            return None
        return np.memmap(here(path), "<u2", "r").reshape(lines, width)
    except (OSError, ValueError):
        return None


# sensor_columns: how many pieces of the frame are compared, the lines read of each, the widest fault in pixels; how far a
# column lies below its neighbours to be one, how much noisier than they it is
PIECES, PIECE_LINES, FAULT = 8, 160, 16
FAULT_DIP, FAULT_NOISE = 0.025, 2.0


def _beside(a, reach=20):
    """The middle one of the `reach` columns to either side, for every column of `a` (pieces x width)."""
    wide = np.lib.stride_tricks.sliding_window_view(np.pad(a, ((0, 0), (reach, reach)), mode="edge"), 2 * reach + 1, axis=1)
    return np.median(wide, axis=2)


def sensor_columns(ir) -> list:
    """Columns of a frame's infrared (lines x width) that a fault of the sensor made, not the film: [(first, after)]. Dirt
    on the sensor or a pixel gone bad after the white lines were taken is a dark line along the whole frame, which would be
    taken for a scratch; one that flickers, for a row of specks.
    A fault stands in the same pixels in every piece of the frame, its sides too; a scratch wanders. On ten frames of a
    135i and an 8200i (2026-12-26) the steadiest scratch changed by 0.62 of its depth (0.087) from piece to piece, faults put in by
    hand by 0.09 of theirs (the middle one of 200); no column of the film was steadily noisier than 1.45 times its neighbours."""
    n, width = ir.shape
    if n < PIECES * 100 or width < 100:
        return []
    level, noise = [], []
    for k in range(PIECES):
        a, b = n * k // PIECES, n * (k + 1) // PIECES
        part = np.asarray(ir[a:b:max(1, (b - a) // PIECE_LINES)]).astype(np.float32)
        level.append(np.median(part, axis=0))
        low, high = np.percentile(part / np.maximum(_box(part, 21, 1), 1), [16, 84], axis=0)
        noise.append(high - low)
    level, noise = np.array(level), np.array(noise)
    level /= np.maximum(_beside(level), 1)
    out = []
    for a, b in _spans(level.min(axis=0) < 1 - FAULT_DIP / 2):
        part = level[:, a:b]
        depth, change = 1 - float(part.mean(axis=0).min()), float(np.ptp(part, axis=0).max())
        if 0 < a and b < width and b - a <= FAULT and depth >= FAULT_DIP and change <= min(depth / 2, max(0.025, 0.15 * depth)):
            out.append((a, b))
    flickers = noise.min(axis=0) > FAULT_NOISE * np.maximum(_beside(noise).max(axis=0), 1e-4)
    return sorted(out + [(a, b) for a, b in _spans(flickers) if 0 < a and b < width and b - a <= FAULT])


def _spans(on) -> list:
    """[(first, after)] of the runs of True in a row."""
    ends = np.flatnonzero(np.diff(np.concatenate([[0], np.asarray(on, dtype=np.int8), [0]])))
    return [(int(a), int(b)) for a, b in ends.reshape(-1, 2)]


def without_columns(ir, spans: list) -> np.ndarray:
    """A copy of `ir` with the columns of `spans`, and one more on either side, drawn from the good ones beside them."""
    ir = np.array(ir)
    bad = np.zeros(ir.shape[1], dtype=bool)
    for a, b in spans:
        bad[max(0, a - 1):b + 1] = True
    for a, b in _spans(bad):
        left, right = ir[:, a - 1 if a else b].astype(np.float32), ir[:, b if b < len(bad) else a - 1].astype(np.float32)
        share = (np.arange(1, b - a + 1, dtype=np.float32) / (b - a + 1))[None]
        ir[:, a:b] = np.rint(left[:, None] * (1 - share) + right[:, None] * share)
    return ir


def window_mask(data, ir, window, shift=SHIFT, margin=64, band=None, levels=(0.93, 0.97), faint=None):
    """The dust mask (dust_mask) of one frame window of a stored scan: `data` the pass (lines x width x 3), `ir` its
    infrared.raw (lines x width), `window` = (first line, line after, first pixel, pixel after) as the frames are
    cut. Only the window and `margin` lines and pixels around it are read (the local levels need film around a place).
    The infrared is taken as stored, on the lines of the picture: `aligned` is not asked, on the real frame its
    search wandered by several pixels along a hair. `data` and `ir` may be mapped files: they are read a band of
    lines at a time (mask_in_bands; `band` as there), so a frame of any size takes little memory. `levels`: (sure,
    maybe) of dust_mask, LOW_LEVELS for a pass of a lower resolution. What a fault of the sensor drew along the frame
    (sensor_columns) is taken out first, in a copy of the window. `faint`: the second look for small dust, as in
    mask_in_bands. Returns the mask of the window (lines x pixels)."""
    l0, l1, p0, p1 = (int(v) for v in window)
    size = (max(0, l1 - l0), max(0, p1 - p0))
    la, lb = max(0, l0 - margin), min(data.shape[0] - max(shift), ir.shape[0], l1 + margin)
    pa, pb = max(0, p0 - margin), min(data.shape[1], p1 + margin)
    if lb - la < 8 or pb - pa < 8 or not size[0] * size[1]:
        return np.zeros(size, np.uint8)
    infra = ir[la:lb, pa:pb]
    if faults := sensor_columns(ir[max(0, l0):min(lb, l1), pa:pb]):
        infra = without_columns(infra, faults)
    mask = mask_in_bands(infra, [data[la + s:lb + s, pa:pb, c] for c, s in enumerate(shift)],
                         *levels, band=band, faint=faint)
    part = mask[l0 - la:l1 - la, p0 - pa:p1 - pa]
    if part.shape == size:
        return part  # a view: no second mask
    out = np.zeros(size, np.uint8)  # a window that runs past the end of the pass
    out[:part.shape[0], :part.shape[1]] = part
    return out


LONG_LINE, WIDEST = 600, 12.0  # shapes: pixels; how long a defect is cut by its width, and half the width its pieces may have


def shapes(mask, min_pixels=3, pad=3.0):
    """The defects of `mask` as what a brush would paint over them: [{"points": [[x, y], ...], "r", "pixels"}], x =
    pixel, y = line (centres of pixels at whole numbers, as `places`). A compact defect is one point and the radius
    that covers it; a long one (a hair, a scratch) is a line of points along it with half its width as `r`; a hair
    that folds back on itself is cut in two until the pieces are lines (at most three times).
    A scratch along the whole film touches other defects and the frame's edge: one longer than LONG_LINE is cut until no
    piece is wider than WIDEST, else one brush of a hundred pixels would cover it all. `pad` pixels are added
    to every radius: on the real frame the visible shadow of a speck lay up to 1.5 pixels beside its infrared one."""
    ys, x0, x1, lab = _runs(np.asarray(mask) > 0)
    if not len(ys):
        return []
    n = x1 - x0
    run = np.repeat(np.arange(len(ys)), n)
    px = np.arange(int(n.sum())) - np.repeat(np.cumsum(n) - n, n) + x0[run]
    py, pl = ys[run], lab[run]
    order = np.argsort(pl, kind="stable")
    px, py = px[order].astype(np.float64), py[order].astype(np.float64)
    ends = np.cumsum(np.bincount(pl))
    out = []
    for a, b in zip(np.concatenate([[0], ends[:-1]]), ends):
        if b - a >= min_pixels:
            long = max(np.ptp(px[a:b]), np.ptp(py[a:b])) > LONG_LINE
            _brush(px[a:b], py[a:b], pad, 8 if long else 3, out, WIDEST if long else np.inf)
    return out


def _brush(x, y, pad, depth, out, widest=np.inf):
    cx, cy = x.mean(), y.mean()
    far = float(np.hypot(x - cx, y - cy).max()) + 0.5
    if far <= max(3.0, 1.8 * np.sqrt(len(x) / np.pi)):
        out.append({"points": [[float(cx), float(cy)]], "r": far + pad, "pixels": int(len(x))})
        return
    dx, dy = x - cx, y - cy
    angle = 0.5 * np.arctan2(2 * (dx * dy).mean(), (dx * dx).mean() - (dy * dy).mean())  # the long axis
    ux, uy = np.cos(angle), np.sin(angle)
    t, s = dx * ux + dy * uy, dy * ux - dx * uy
    cell = ((t - t.min()) / 6.0).astype(int)
    count = np.bincount(cell)
    have = count > 0
    mt, ms = np.bincount(cell, t)[have] / count[have], np.bincount(cell, s)[have] / count[have]
    middle = np.zeros(len(count))
    middle[have] = ms
    half = float(np.abs(s - middle[cell]).max()) + 0.5
    if half > max(3.0, min(widest, 0.2 * (t.max() - t.min()))) and depth and len(x) >= 16:
        low = t <= np.median(t)
        if 0 < low.sum() < len(x):
            _brush(x[low], y[low], pad, depth - 1, out, widest)
            _brush(x[~low], y[~low], pad, depth - 1, out, widest)
            return
    mt = np.concatenate([[t.min()], mt, [t.max()]])
    ms = np.concatenate([ms[:1], ms, ms[-1:]])
    out.append({"points": [[float(cx + a * ux - b * uy), float(cy + a * uy + b * ux)] for a, b in zip(mt, ms)],
                "r": half + pad, "pixels": int(len(x))})


def _box(a, n, axis):
    """Mean over a box of n samples along `axis`, edges held. float32 from sums in float64."""
    a = np.asarray(a, np.float32)
    size = a.shape[axis]

    def at(first, after):
        return (slice(None),) * axis + (slice(first, after),)

    shape = list(a.shape)
    shape[axis] += n
    cs = np.empty(shape, np.float64)
    cs[at(0, 1)] = 0
    cs[at(1, 1 + n // 2)] = a[at(0, 1)]
    cs[at(1 + n // 2, 1 + n // 2 + size)] = a
    cs[at(1 + n // 2 + size, None)] = a[at(size - 1, None)]
    if axis == 0 and a.ndim > 1:  # the same sums, added a line at a time over contiguous memory; np.cumsum walks every column
        for y in range(1, size + n):
            np.add(cs[y - 1], cs[y], out=cs[y])
    else:
        np.cumsum(cs, axis=axis, out=cs)
    out = np.empty(a.shape, np.float32)
    upper, lower = cs[at(n, None)], cs[at(None, -n)]
    for y in range(0, a.shape[0], 64):  # in pieces: no second picture in float64
        out[y:y + 64] = (upper[y:y + 64] - lower[y:y + 64]) / n
    return out


def _dark(a, n=15):
    """Dark side of the high-pass of `a`: min(a - local mean, 0)."""
    return np.minimum(a - _box(_box(a, n, 0), n, 1), 0)


def _dilate(a, n):
    """Maximum over a (2n+1) square."""
    for axis in (0, 1):
        b = a.copy()
        for k in range(1, n + 1):
            for sl_a, sl_b in ((slice(k, None), slice(None, -k)), (slice(None, -k), slice(k, None))):
                idx_a = [slice(None)] * 2
                idx_b = [slice(None)] * 2
                idx_a[axis], idx_b[axis] = sl_a, sl_b
                np.maximum(b[tuple(idx_a)], a[tuple(idx_b)], out=b[tuple(idx_a)])
        a = b
    return a


def _dilate_rows(a, n, block=512):
    """_dilate of `a` in place, `block` lines at a time: no copy of the whole picture. Returns `a`."""
    before = a[:0].copy()  # the lines above the block as they were
    for y in range(0, a.shape[0] if n else 0, block):
        lines, k = np.concatenate([before, a[y:y + block + n]]), len(before)
        before = lines[max(0, k + block - n):k + block].copy()
        a[y:y + block] = _dilate(lines, n)[k:k + block]
    return a


def _runs(m, block=256):
    """Horizontal runs of True (or of anything but 0) in `m` with component numbers (8 neighbours): rows, first x,
    x after the last, label. Runs are listed row by row, so there are few of them for a sparse mask. The picture
    is read `block` lines at a time. A component's number is the rank of its last run among the last runs of all."""
    h, w = m.shape
    wide = w + 2  # a clean pixel at either end of every line, so that no run goes over into the next
    ys, x0, x1 = [], [], []
    for a in range(0, h, block):
        part = np.asarray(m[a:a + block]) != 0
        flat = np.zeros((len(part), wide), bool)
        flat[:, 1:-1] = part
        flat = flat.ravel()  # searched as one line: np.nonzero of two dimensions is several times slower
        first = np.flatnonzero(flat[1:] & ~flat[:-1])  # the clean pixel before a run: in the padded line, the run's column
        last = np.flatnonzero(flat[:-1] & ~flat[1:])   # the last pixel of a run: in the padded line, the column after it
        ys.append(first // wide + a)
        x0.append(first % wide)
        x1.append(last % wide)
    ys, x0, x1 = (np.concatenate(v) if v else np.zeros(0, np.intp) for v in (ys, x0, x1))
    count = len(ys)
    # The runs of the line above that touch run i: from the first that ends at or after x0[i] up to the last that
    # starts at or before x1[i]. With the line in the key, one search does it for all the runs at once.
    lo = np.searchsorted(ys * wide + x1, (ys - 1) * wide + x0, side="left")
    hi = np.searchsorted(ys * wide + x0, (ys - 1) * wide + x1, side="right")
    touching = np.maximum(hi - lo, 0)
    u = np.repeat(np.arange(count), touching)  # every pair of runs that touch: u below, v above
    v = np.arange(len(u)) - np.repeat(np.cumsum(touching) - touching, touching) + np.repeat(lo, touching)
    parent = np.arange(count)
    while len(u):  # every tree hangs itself on the largest root it touches, then all point at their roots
        pu, pv = parent[u], parent[v]
        apart = pu != pv
        if not apart.any():
            break
        u, v, pu, pv = u[apart], v[apart], pu[apart], pv[apart]
        np.maximum.at(parent, np.minimum(pu, pv), np.maximum(pu, pv))
        while True:
            up = parent[parent]
            if np.array_equal(up, parent):
                break
            parent = up
    return ys, x0, x1, np.unique(parent, return_inverse=True)[1].ravel()


def _on_threads(work, items):
    """[work(item) for item in items], made on the shared threads (threads.in_order)."""
    return list(threads.in_order(work, items))


def _paint(shape, ys, x0, x1, use):
    """Boolean picture of the runs where `use` is True."""
    diff = np.zeros((shape[0], shape[1] + 1), np.int8)
    diff[ys[use], x0[use]] += 1
    diff[ys[use], x1[use]] -= 1
    return np.cumsum(diff, axis=1, dtype=np.int8)[:, :-1] > 0
