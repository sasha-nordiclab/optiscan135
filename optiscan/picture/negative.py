"""The picture maths of a colour negative: stored pass to positive.

Needs numpy; not imported by the driver. Used by tools/passes/positive.py, develop.py and
sharpness.py beside it and the editor in app/.

What it does, with the same numbers for every frame of the strip up to step 7,
so that the frames keep their colour relative to each other:

1. cuts the windows of the holder as `optiscan frames` does (optiscan/film/frames.py),
   and takes out the streaks along the holder: sensor pixels that read
   lighter or darker than their neighbours through the whole pass
   (optiscan/picture/stripes.py; `--no-destripe` leaves them in);
2. takes `--black` off (the black level a pass carries; zero for scans made
   with the default levels since the black level was left out of them, about
   1100 / exposure for the ones before, see docs/protocol.md);
3. per channel, finds the film base (the lightest the strip gets, 99.9th
   percentile) and the densest place (0.1th percentile) over all frames, and
   measures every sample as a density between the two: 0 at the base, 1 at
   the densest. Doing this per channel is what takes the orange mask out and
   balances the colours, on the assumption that the darkest and the lightest
   places of the strip are neutral;
4. bends the density of red and blue so that they fall on green: the three
   layers of the film do not have the same contrast, and without this the
   tones keep a colour cast. The density of red and blue at the 2nd, 10th,
   25th, 50th, 75th, 90th and 98th percentile of the strip is put on that of
   green at the same percentile, straight lines in between. This assumes that
   the three colours have the same spread of tones over the strip, so a strip
   of one strong colour loses some of it. `--power` matches the middle only (a
   power each, the earlier way: it leaves a cast in the shadows and in the
   lights); `--no-grey` leaves the step out;
   For a film in STOCKS the step takes nothing from the pictures: the density
   of red and blue of a grey place is a straight line of that of green, the
   same on every strip of the film (stock_balance). A strip of one colour, a
   warm room or grass and sea, keeps it;
5. takes `--purity` (default 0.2) of each of the other two channels off a
   channel's density and raises the channel to make up for it. Each channel
   of the scanner sees some of the other two dyes of the film, which greys
   the colours; this takes it out. Grey stays as it is. The number is set by
   eye on one film (0.3 was too much), not measured from a target;
6. turns density into light: scene light = 10 ^ (range x (density - 1)), with
   `--range` the brightness range of the scene in powers of ten (default 2.5,
   about eight stops; more gives more contrast);
7. exposes: multiplies the light so that the middle of the strip comes out at
   `--middle` (default 0.18 of white, the grey card) and rolls the highlights
   off so that the densest place is white (x (1 + x / w^2) / (1 + x), w the
   densest place): the shadows keep their contrast, the lights are pressed
   together, as on paper. `--exposure` gives the factor by hand;
8. spreads each frame from black to white: the brightness at the 0.5th and
   the 99.5th percentile of the frame become 0 and 1, the same for the three
   colours, so the colour balance of the strip stays. Without it a frame
   that does not hold the lightest and the darkest place of the strip comes
   out flat. `--strip-tone` leaves the step out: the frames then keep their
   brightness relative to each other;
   Steps 3 and 4 are the automatic colour balance: neutral by what the strip
   itself holds. `--cmy C,M,Y` changes it by hand as the filter pack of an
   enlarger does, in CC units (10 = density 0.10; may be negative): the light
   of red, green and blue is multiplied by 10 ^ (C, M, Y / 100) before step
   7, and the brightness kept. More of a filter takes that colour out of the
   picture, as in printing: a picture that is too magenta takes more
   magenta (0,10,0), one too yellow more yellow, one too cyan more cyan;
9. `--saturation` (default 1.15): the distance of a colour from the grey of
   the same brightness times this, in linear light. 1 leaves the colours as
   steps 1 to 8 give them, 0 is grey. Set by eye against a conversion of the
   same frame by Negative Lab Pro, not measured from a target. Then the sRGB
   encoding;
10. `--contrast` (default 1.8): the encoded values of each frame bent around
   its middle brightness: black, the middle and white stay, the slope at the
   middle is the number, so the shadows go down and the lights up. The film
   presses the shadows of the scene together, and without this they lie
   grey above the black point. 1 leaves the step out. Set against the same
   conversion by Negative Lab Pro.

`--frame-levels` takes the numbers of steps 3 to 6 from each frame alone:
every frame then uses its full range, and the frames no longer match.
"""

from __future__ import annotations

import numpy as np

from optiscan.film import frames

from . import stripes

LOW, HIGH = 0.1, 99.9  # percentiles: densest place and film base
KNOTS = (2, 10, 25, 50, 75, 90, 98)  # percentiles where the balance matches red and blue to green
SATURATION = 1.0       # --saturation by default (1.15 until 2026-12-13: stronger than a Frontier makes the same frames)
CONTRAST = 1.8         # --contrast by default
MARGIN = 40            # pixels left out at the edges of a window when measuring, in a picture SIDE pixels high
STEP = 4               # every STEP-th sample read when measuring, in such a picture
SIDE = 1164            # the shorter side of a frame in the editor's previews of a 3600 dpi pass (1200 per inch)


def inner(p: np.ndarray) -> np.ndarray:
    """The samples of a picture that are measured: inside a margin, every so many, both in proportion to the
    shorter side (MARGIN and STEP at SIDE), so that a frame gives the same numbers whatever its size in pixels:
    40 pixels and every fourth at 1200 dpi, 10 and every one at 300 dpi. (A margin of 40 pixels at any size left
    a 300 dpi preview binned to 100 dpi 64 samples a frame, and its strip numbers were the ends of those.)"""
    k = min(p.shape[:2]) / SIDE
    m, step = round(MARGIN * k), max(1, round(STEP * k))
    return p[m : p.shape[0] - m : step, m : p.shape[1] - m : step]


def film_only(p: np.ndarray) -> np.ndarray:
    """The picture without the rows and columns whose mean green is below frames.THRESHOLD: the holder, and the zeros
    of the lines no pass went over when a window of a scan frame by frame lies off its frame. Those read as denser than
    any film, and would set the densest place and the white of the frame. The whole picture when nothing is left."""
    g = p[..., frames.GREEN]
    rows, cols = g.mean(axis=1) >= frames.THRESHOLD, g.mean(axis=0) >= frames.THRESHOLD
    if not rows.any() or not cols.any() or (rows.all() and cols.all()):
        return p
    return p[rows][:, cols]


def window(data: np.ndarray, x0: int, x1: int, y0: int, y1: int, dpi: int = frames.DPI, mirror: bool = False,
           gains: np.ndarray | None = None) -> np.ndarray:
    """The window as a picture (rows = sensor pixels, columns = lines), float32,
    the three colours brought to the same line. A pass at a lower resolution
    along the holder gets square pixels: 3600 / dpi sensor pixels averaged; a
    pass at 7200 has two lines averaged; a wide pass (lines of 10368 pixels,
    7200 per inch across) the same against 7200. `mirror` turns the rows over, for a
    film that lay in the holder the other side up."""
    across, along = frames.picture_steps(dpi, data.shape[1])
    x1 = x0 + (x1 - x0) // along * along
    picture = np.stack(
        [data[x0 + shift : x1 + shift, y0:y1, c].T for c, shift in enumerate(frames.shift(dpi))], axis=-1
    ).astype(np.float32)
    if gains is not None:  # streaks of the sensor, a factor per pixel and colour (optiscan/picture/stripes.py)
        stripes.apply(picture, gains[y0:y1])
    rows = len(picture) // across * across
    picture = picture[:rows].reshape(rows // across, across, (x1 - x0) // along, along, 3).mean(axis=(1, 3))
    return picture[::-1] if mirror else picture


def binned(picture: np.ndarray, n: int) -> np.ndarray:
    if n == 1:
        return picture
    h, w = picture.shape[0] // n * n, picture.shape[1] // n * n
    return picture[:h, :w].reshape(h // n, n, w // n, n, 3).mean(axis=(1, 3))


BARE = 0.97 * 65535   # the green of a place with no film in it: the light itself, at the top of the scale
GREY = 0.8            # light reads alike in the three colours, the least this share of the most (0.91 to 0.94 on a 135i); a colour negative's base 0.25
LIT = 0.1 * 65535     # what stands still under this is the holder or a line of no pass; light clipped at exposure 8 reads 20000 on a 135i, 8000 on an 8200i
EDGE = 24             # pixels in a picture SIDE pixels high, 0.5 mm: so far beside the light nothing is measured, and so long it stands still
LEAST = 0.02          # share of a window: less film than this at its end says nothing


def _near(mask: np.ndarray, k: int, axes=(0, 1)) -> np.ndarray:
    """`mask` grown by `k` pixels to both sides along `axes`."""
    for axis in axes:
        n, at = mask.shape[axis], np.arange(mask.shape[axis])
        sums = np.concatenate([np.zeros_like(mask.take([0], axis), dtype=np.int32), np.cumsum(mask, axis=axis, dtype=np.int32)], axis=axis)
        mask = sums.take(np.minimum(at + k + 1, n), axis) > sums.take(np.maximum(at - k, 0), axis)
    return mask


def _edge(p: np.ndarray) -> int:
    """EDGE in the pixels of the picture `p`."""
    return max(1, round(EDGE * min(p.shape[:2]) / SIDE))


def open_light(p: np.ndarray) -> np.ndarray:
    """Which pixels of a negative show no film but the light itself, True or False for each. Light at the top of the
    scale is told by its green (BARE). In a pass longer than the preview's it is clipped by the converter and reads
    less once the exposure is taken out (43300, 46300, 47500 at 3.6 on an owner's 135i, 2026-12-25), no more than the
    base of a black and white film: there it is told by standing still. A clipped sample is grey and the same line after
    line in the three colours, over EDGE and more, and film has grain and noise: in 17 passes of the author's and 4 of
    owners' a sample of film was hardly ever the same twice running (one in a hundred thousand at the most). Asked along
    both sides of the picture: the frames of a holder pushed by hand are turned."""
    light, least = p[..., frames.GREEN] >= BARE, p.min(axis=-1)
    grey, half = (least >= LIT) & (least >= GREY * p.max(axis=-1)), max(1, _edge(p) // 2)
    if not grey.any():
        return light
    for axis, first, last in ((1, np.s_[:, :-1], np.s_[:, 1:]), (0, np.s_[:-1], np.s_[1:])):
        still = (p[last] == p[first]).all(axis=-1) & grey[last]
        if still.any():
            still = _near(~_near(~still, half, (axis,)), half, (axis,))  # the runs of 2 * half + 1 and more
            light[first] |= still
            light[last] |= still
    return light


def without_light(p: np.ndarray) -> tuple[np.ndarray, float]:
    """(what of the window `p` is measured, the share of it that is film). A window with no open light in it as it is.
    One the film ends in: the samples `inner` takes of its film, EDGE away from the light, as a picture one pixel high
    (inner gives that back whole). One with nothing but light, or less film than LEAST, as it is, with share 0."""
    light = open_light(p)
    if not light.any():
        return p, 1.0
    film = ~inner(_near(light, _edge(p))[..., None])[..., 0]
    share = float(film.mean()) if film.size else 0.0
    return (inner(p)[film][None], share) if share >= LEAST else (p, 0.0)


def with_film(pictures) -> list:
    """What the numbers of a film are measured on: `pictures` without the light beside a strip shorter than the holder,
    whole windows of it or the rest of the window the film ends in (without_light). Taken for film the light was its
    base, the top of the scale in every colour: the orange of the film stayed in the pictures, which came out blue (a
    strip of two frames in the holder of six, 2026-12-26). A window with more light than film is asked only when there
    is no better one, and all the pictures are taken as they are when none holds film."""
    pictures = list(pictures)
    seen = [without_light(p) for p in pictures]
    return [p for p, share in seen if share > 0.5] or [p for p, share in seen if share > 0] or pictures


def levels(pictures) -> tuple[np.ndarray, np.ndarray]:
    """(densest, base) per channel over the given pictures."""
    sample = np.concatenate([inner(p).reshape(-1, 3) for p in pictures])
    low, high = np.percentile(sample, [LOW, HIGH], axis=0)
    # a picture with no light in it (an 8200i's window between two frames): a sample at least, and a span, so that no
    # logarithm of the numbers made of these is of nothing
    low = np.maximum(low, 1.0)
    return low, np.maximum(high, 2.0)


def density(picture: np.ndarray, low: np.ndarray, high: np.ndarray) -> np.ndarray:
    """0 at the film base, 1 at the densest place, per channel."""
    v = np.clip(picture, 1.0, None)
    return np.clip((np.log(high) - np.log(v)) / (np.maximum(np.log(high) - np.log(low), 1e-6)), 0.0, 1.0)


def light(d: np.ndarray, scene_range: float) -> np.ndarray:
    """Density 0..1 -> linear light 0..1."""
    floor = 10.0 ** -scene_range
    return (10.0 ** (scene_range * (d - 1.0)) - floor) / (1.0 - floor)


def tone(x: np.ndarray, exposure: float) -> np.ndarray:
    """Linear light 0..1 -> 0..1: `exposure` times brighter, highlights rolled
    off so that 1 stays 1."""
    x = x * exposure
    return x * (1.0 + x / exposure**2) / (1.0 + x)


def look(pictures, low, high, scene_range: float, middle: float, grey: bool, exposure: float | None, curves: bool = True):
    """(balance, exposure factor) for the given pictures. The balance is the
    power per channel that brings the medians of the densities together, or
    with `curves` the densities of the three channels at the KNOTS, one row
    per knot with 0 and 1 added at the ends."""
    sample = np.concatenate([inner(p).reshape(-1, 3) for p in pictures])
    d = density(sample, low, high)
    medians = np.median(d, axis=0)
    if grey and curves:
        balance = np.concatenate([np.zeros((1, 3)), np.percentile(d, KNOTS, axis=0), np.ones((1, 3))])
    else:
        balance = np.log(medians[1]) / np.log(medians) if grey else np.ones(3)
    if exposure is None:
        mid = float(light(medians[1] if grey else medians.mean(), scene_range))
        lo, hi = 1.0, 1000.0  # tone(mid, e) grows with e
        for _ in range(60):
            exposure = (lo * hi) ** 0.5
            lo, hi = (exposure, hi) if tone(mid, exposure) < middle else (lo, exposure)
        if mid >= middle:
            exposure = 1.0
    return balance, exposure


# The grey of a film on this scanner: density above the base of red = a * green + b, of blue = c * green + d, as
# (a, b, c, d). Kodak Gold 200: from the places Fuji's Frontier made grey in two frames of two rolls scanned on
# 2026-12-13 (red 0.860 G + 0.035 and 0.858 G + 0.036; blue 1.140 G - 0.065 and 1.235 G - 0.039: the mean). Matching
# the three colours at the percentiles of the strip (look) turned a warm room blue and grass with sea violet.
# The other films are not measured on the scanner but counted from Kodak's data sheets (characteristic curves, Status M,
# daylight; the vector curves of the PDFs read at 200 exposures, the line fitted where green is 0.15 to 1.1 above the
# base), brought to this scanner by what Gold's own sheet differs from Gold as measured: red slope x 0.905, blue slope
# x 1.041, offsets + 0.053 and + 0.037. Sheets: Gold 200 E-7022 (03-22: red 0.949 G - 0.018, blue 1.143 G - 0.089),
# Ultra Max 400 E-7023 (02-16), Portra 160 E-4051, Portra 400 E-4050, Portra 800 E-4040, Ektar 100 E-4046 (01-25).
# No frame of these films has been scanned against a reference: the offsets above all are a guess.
STOCKS = {
    "kodak-gold": (0.859, 0.035, 1.19, -0.052),
    "kodak-ultramax": (0.846, 0.023, 1.132, 0.014),
    "kodak-portra-160": (0.871, 0.024, 1.138, 0.091),
    "kodak-portra-400": (0.864, 0.041, 1.186, 0.117),
    "kodak-portra-800": (0.861, 0.007, 1.149, -0.008),
    "kodak-ektar": (0.965, -0.03, 1.324, 0.02),
}
MEASURED_STOCKS = ("kodak-gold",)  # the others are counted from the data sheets
STOCK_KNOTS = 9


def stock_balance(low: np.ndarray, high: np.ndarray, stock: str) -> np.ndarray:
    """The balance of `look` (rows of red, green, blue density 0..1 that are one grey) for a film of STOCKS, from the
    densest place and the base of the strip alone."""
    a, b, c, d = STOCKS[stock]
    span = np.log10(np.asarray(high, dtype=np.float64) / np.asarray(low, dtype=np.float64))
    green = np.linspace(0.0, span[1], STOCK_KNOTS)
    rows = np.stack([np.clip((a * green + b) / span[0], 0.0, 1.0), green / span[1], np.clip((c * green + d) / span[2], 0.0, 1.0)], axis=1)
    rows[0], rows[-1] = 0.0, 1.0
    return rows


def bend(d: np.ndarray, balance: np.ndarray) -> np.ndarray:
    """Densities with the balance of `look` applied."""
    if balance.ndim == 1:
        return d ** balance
    out = d.copy()
    for c in (0, 2):
        xs, keep = np.unique(balance[:, c], return_index=True)  # np.interp wants them rising
        out[..., c] = np.interp(d[..., c], xs, balance[keep, 1])
    return out


def purer(d: np.ndarray, purity: float) -> np.ndarray:
    """Balanced densities with `purity` of each of the other two channels
    taken off a channel and the channel raised to make up for it: the matrix
    with 1 + 2 x purity on the diagonal and -purity elsewhere. Grey stays as
    it is, colours move away from it."""
    if not purity:
        return d
    return np.clip(d + 3.0 * purity * (d - d.mean(axis=-1, keepdims=True)), 0.0, 1.0)


LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)  # of the sRGB primaries
ENDS = (0.5, 99.5)  # percentiles of a frame's brightness that become black and white


def filters(cmy) -> np.ndarray:
    """The factors on red, green and blue light for a filter pack of an
    enlarger, cyan, magenta, yellow in CC units (100 = density 1.0). As under
    an enlarger, more of a filter takes that colour out of the print: more
    magenta makes the print greener, more yellow bluer, more cyan redder. The
    brightness is kept."""
    gain = 10.0 ** (np.asarray(cmy, dtype=np.float32) / 100.0)
    return gain / float(gain @ LUMA)


def linear(picture, low, high, scene_range: float, balance, exposure: float, purity: float = 0.2,
           cmy=(0.0, 0.0, 0.0)) -> np.ndarray:
    """Negative samples -> linear light 0..1, the tone of the whole strip."""
    d = purer(bend(density(picture, low, high), balance), purity)
    return np.clip(tone(light(d, scene_range) * filters(cmy), exposure), 0.0, 1.0)


def ends(x: np.ndarray) -> tuple[float, float]:
    """(black, white) of a frame in linear light: the brightness at the ENDS."""
    black, white = np.percentile(inner(x) @ LUMA, ENDS)
    return float(black), float(max(white, black + 1e-6))


def curve(v: np.ndarray, contrast: float, pivot: float) -> np.ndarray:
    """Encoded values 0..1 bent around `pivot`: 0, the pivot and 1 stay, the
    slope at the pivot is `contrast`, the shadows go down and the lights up."""
    below = pivot * (np.clip(v, 0.0, pivot) / pivot) ** contrast
    above = 1.0 - (1.0 - pivot) * ((1.0 - np.clip(v, pivot, 1.0)) / (1.0 - pivot)) ** contrast
    return np.where(v < pivot, below, above)


def middle(v: np.ndarray) -> float:
    """The brightness the contrast curve of a picture turns around: the median
    of its encoded brightness, kept between 0.25 and 0.6."""
    step = 4 if min(v.shape[:2]) > 400 else 1
    return float(np.clip(np.median(v[::step, ::step] @ LUMA), 0.25, 0.6))


def finish(x: np.ndarray, black: float = 0.0, white: float = 1.0, saturation: float = 1.0,
           contrast: float = 1.0, pivot: float | None = None) -> np.ndarray:
    """Linear light -> sRGB-encoded values 0..1: `black` and `white` put on 0
    and 1 (the same for the three colours, so the colour stays), the distance
    of a colour from the grey of the same brightness times `saturation`, then
    the encoded values bent by `contrast` around `pivot`, by default the
    middle brightness of the picture (`middle`). An editor gives the pivot it
    measured once, so that the curve does not move while a setting is turned."""
    x = np.clip((x - black) / (white - black), 0.0, 1.0)
    if saturation != 1.0:
        grey = (x @ LUMA)[..., None]
        x = np.clip(grey + saturation * (x - grey), 0.0, 1.0)
    v = np.where(x <= 0.0031308, x * 12.92, 1.055 * x ** (1 / 2.4) - 0.055)
    if contrast != 1.0:
        v = curve(v, contrast, middle(v) if pivot is None else pivot)
    return v


def positive(picture, low, high, scene_range: float, balance, exposure: float, purity: float = 0.2,
             stretch: bool = False, saturation: float = 1.0, cmy=(0.0, 0.0, 0.0), contrast: float = 1.0) -> np.ndarray:
    """Negative samples -> sRGB-encoded values 0..1. With `stretch` the frame
    is spread from black to white by its own brightness."""
    x = linear(picture, low, high, scene_range, balance, exposure, purity, cmy)
    return finish(x, *(ends(x) if stretch else (0.0, 1.0)), saturation, contrast)
