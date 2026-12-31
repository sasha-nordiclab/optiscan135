"""The numbers of a strip, measured once and kept, and the frames developed
with them.

Needs numpy; not imported by the driver. The editor in app/ measures the
strip on its small previews (`measure`), keeps the numbers next to them, and
develops the same numbers into the full-size frame (`export_frame`), so that
what was seen is what is written, only larger."""

from __future__ import annotations

import hashlib
import io
import sys
from pathlib import Path

import numpy as np

from optiscan.core import atomic, tiff
from optiscan.film import frames

from . import chain, colour, detail, lights, negative
from .threads import in_order

BLOCK = 256   # rows of the picture written at a time
MARGIN = 48   # rows more on each side of a block: a streak of the sensor drawn from its neighbours looks across them
DEVELOPED = 1  # of what `developed` gives: raised by hand where code() cannot read the sources and the picture changed
_code = None


def code() -> str:
    """What stands for the code a frame is developed with, as a short text: another text, and whatever was kept of a
    developed frame (the editor's dust repair) is made again. DEVELOPED and the sources of this package and of
    optiscan/film/frames.py as they are now; in a built app, which has no sources, the program file's size and time."""
    global _code
    if _code is None:
        h = hashlib.sha1(str(DEVELOPED).encode())
        try:
            if getattr(sys, "frozen", False):
                about = Path(sys.executable).stat()
                h.update(f"{about.st_size} {about.st_mtime_ns}".encode())
            else:
                for path in sorted(Path(__file__).parent.glob("*.py")) + [Path(frames.__file__)]:
                    h.update(path.read_bytes())
        except OSError:
            pass
        _code = h.hexdigest()[:12]
    return _code


def slide_light(picture: np.ndarray, high) -> np.ndarray:
    """Samples of a positive film (a slide) -> the share of the light its clearest place lets through, 0..1."""
    return np.clip(np.clip(picture, 1.0, None) / np.asarray(high, dtype=np.float64), 0.0, 1.0)


def slide_density(picture: np.ndarray, high) -> np.ndarray:
    """Samples of a positive film -> what the chain takes as a balanced density, such that chain.render with exposure 1
    gives back slide_light: the light the film lets through, nothing turned over and no colour moved. 1 is the clearest
    place, 0 a place chain.RANGE powers of ten denser (and all below it). The chain spreads the three densities apart
    by chain.PURITY (what a negative needs); they are brought together by as much here, so that step leaves a slide
    as it is."""
    d = np.clip(1.0 + np.log10(slide_light(picture, high)) / chain.RANGE, 0.0, 1.0)
    k = 3.0 * chain.PURITY
    return (d + k * d.mean(axis=-1, keepdims=True)) / (1.0 + k)


def measure_slide(pictures, strip: dict | None = None) -> dict:
    """measure() for a positive film (a slide, E6). The clearest place of the strip (the 99.9th percentile, the
    lightest of the three colours) is white for all three: the calibration puts open light at one level in the three
    colours, so the colour is the film's own under the scanner's lamp, with no balance taken from the pictures (a
    slide of one strong colour keeps it). No exposure factor, and every frame keeps black at no light and white at the
    clearest place: the frames stay as light or dark as they are on the film. Only the pivot of the contrast is a
    frame's own."""
    pics = [negative.film_only(p) for p in pictures]
    if strip:
        low, high = np.asarray(strip["low"], dtype=np.float64), np.asarray(strip["high"], dtype=np.float64)
    else:
        low, high = negative.levels(pics)
        high = np.full(3, float(np.max(high)))
    per_frame = []
    for p in pics:
        x = slide_light(p, high)
        per_frame.append({"black": 0.0, "white": 1.0, "pivot": negative.middle(negative.finish(x, 0.0, 1.0, 1.0, 1.0))})
    return {"positive": True, "low": np.asarray(low).tolist(), "high": high.tolist(), "balance": [[0.0] * 3, [1.0] * 3],
            "exposure": 1.0, "frames": per_frame}


# The grey of a colour negative on this scanner, as negative.STOCKS has it: density above the base of red = a G + b,
# of blue = c G + d. Kodak Gold 200 as measured; the other Kodak films lie near it by their data sheets.
# Without Gold's offset of blue (-0.052): with it six frames of three strips came out bluer than a Frontier made them.
AUTO_LINE = (*negative.STOCKS["kodak-gold"][:3], 0.0)
AUTO_FOOT = 0.08  # density of green over which the offsets b and d come in: at the base itself there is none
AUTO_MIDDLE = 0.08  # where the middle of the strip is put: at 0.18 six frames came out lighter than a Frontier made them
_LOW, _HIGH = np.full(3, 6000.0), np.full(3, 60000.0)  # a picture that reads as a given density (as_picture)
_ONE = np.array([[0.0] * 3, [1.0] * 3])


def as_picture(d: np.ndarray) -> np.ndarray:
    """Samples whose negative.density between _LOW and _HIGH is `d`: so that the steps written for samples take a density."""
    return _HIGH * (_LOW / _HIGH) ** d


def unpure(d: np.ndarray) -> np.ndarray:
    """Densities such that the chain's step of purity (chain.PURITY, d + k (d - mean)) gives `d` back: that step is
    not taken then. It was set for colours brought together at the percentiles of the strip; with the film's own grey
    (measure_auto) they came out stronger than a Frontier makes them and the grain twice as coloured (measured
    2026-12-13 on the same frames)."""
    k = 3.0 * chain.PURITY
    return (d + k * d.mean(axis=-1, keepdims=True)) / (1.0 + k)


def from_light(y: np.ndarray, exposure: float) -> np.ndarray:
    """The light 0..1 the chain has after the exposure and its shoulder -> the density it came from, as the chain has it after its step
    of purity: the first steps of chain.render_wide backwards."""
    x = 2.0 * y / ((1.0 - y) + np.sqrt((1.0 - y) ** 2 + 4.0 * y / exposure**2)) / exposure
    floor = 10.0**-chain.RANGE
    return 1.0 + np.log10(np.maximum(x * (1.0 - floor) + floor, 1e-9)) / chain.RANGE


def smaller(d: np.ndarray, k: int, exposure: float) -> np.ndarray:
    """A frame's density made `k` times smaller each way (negative.binned) for a small picture of it: the light of the picture is
    averaged, as the eye does with the large one from further off, not the density. The mean of the densities is a darker picture:
    by up to 12 of 255 in the mean of a preview's frame made 8 times smaller, by 2 in one of 3900 dpi (2026-12-29). The light is
    taken after the exposure and its shoulder, so that a burnt place counts for no more than white; the contrast comes after it,
    which leaves up to 2 of these 12. `exposure`: of the film (numbers["exposure"])."""
    if k == 1:
        return d
    e, floor = np.float32(exposure), np.float32(10.0**-chain.RANGE)
    x = d + 3.0 * chain.PURITY * (d - d.mean(axis=-1, keepdims=True))
    x = e * (np.exp(np.float32(np.log(10.0) * chain.RANGE) * (x.astype(np.float32) - 1.0)) - floor) / (1.0 - floor)
    y = negative.binned(x * (1.0 + x / (e * e)) / (1.0 + x), k)
    return np.clip(unpure(from_light(y, float(exposure))), 0.0, 1.0).astype(np.float32)


def film_balance(low, high) -> np.ndarray:
    """The balance table (negative.bend) of measure_auto between `low` and `high`: one row per density of green, the
    densities of red and blue that AUTO_LINE gives a grey place there, each as a share of its own span. The offsets
    of the line come in over the foot of the film (AUTO_FOOT), so the base itself is 0 in the three."""
    a, b, c, d = AUTO_LINE
    span = np.log10(np.asarray(high, dtype=np.float64) / np.asarray(low, dtype=np.float64))
    top = max(span[1], (span[0] - b) / a, (span[2] - d) / c)  # so that the densest place of every colour is in the table
    green = top * np.linspace(0.0, 1.0, 33) ** 2  # closer together at the foot
    foot = 1.0 - np.exp(-green / AUTO_FOOT)
    return np.stack([(a * green + b * foot) / span[0], green / span[1], (c * green + d * foot) / span[2]], axis=1)


TOE = 3.0  # a frame made darker keeps its shadows below this many times its shift (moved)


def moved(d: np.ndarray, shift: float) -> np.ndarray:
    """The density `d` 0..1 with a frame's own `shift` added. A frame made lighter is moved as it is. One made darker
    (much sky over a dark street) lost everything below the shift to one flat black: 36 % of an owner's frame, 13 % and 8 %
    of two of the author's six (issue 15, 2026-12-23), and no slider brought it back. Its shadows are drawn together
    instead: from the film's base, which stays black, a curve that joins the moved line at TOE times the shift
    without a corner. Above that nothing differs from the plain shift."""
    if shift >= 0:
        return np.clip(d + shift, 0.0, 1.0)
    s = -shift
    slope = 1.0 - 2.0 / TOE  # at the base; a parabola from there to slope 1 at TOE * s
    return np.clip(np.where(d < TOE * s, d * (slope + d / (TOE * TOE * s)), d - s), 0.0, 1.0)


def auto_density(picture: np.ndarray, numbers: dict, shift: float = 0.0) -> np.ndarray:
    """Samples -> the density 0..1 of measure_auto's numbers, in green's measure, `shift` added (a frame's own)."""
    d = negative.bend(negative.density(picture, np.asarray(numbers["low"]), np.asarray(numbers["high"])), np.asarray(numbers["balance"]))
    return moved(d, shift)


def measure_auto(pictures, strip: dict | None = None) -> dict:
    """measure() with nothing matched between the colours at the tones of the pictures: the film itself says what is
    grey. The base of the film, the clearest place of each colour in the strip (negative.levels), is density 0 of
    that colour; above it red and blue of a grey place follow green as the film's layers do (AUTO_LINE,
    film_balance). So a strip of one colour (a warm room, grass and sea) keeps it, the shadows are neutral and a
    pale sky keeps its blue: matched at the percentiles of the strip, such strips came out blue and violet (the
    author's strips of 2026-12-13 against the scans of a Frontier, a Noritsu and Negative Lab Pro). The base is the
    same along a film (blue to green 0.54 to 0.56 in the frames of three strips that had a black place, 0.65 to 0.73
    in frames that had none: with the clearest place of a frame alone as black such a frame came out magenta), so it
    is taken from the strip, and a frame scanned alone takes it from the preview of its strip (`strip`).
    Brightness: the exposure puts the middle of the strip at AUTO_MIDDLE, and each frame is then moved so that its
    own middle comes there (its "shift" of density): frames of mostly sky came out too light.
    `strip`: numbers of the whole film measured this way: its base, table and exposure are taken."""
    pics = [negative.film_only(p) for p in pictures]

    def exposure_of(ds):
        return float(negative.look([as_picture(d) for d in ds], _LOW, _HIGH, chain.RANGE, AUTO_MIDDLE, False, None, False)[1])

    if strip and strip.get("auto"):
        out = {k: strip[k] for k in ("auto", "low", "high", "balance", "exposure")}
    else:
        film = negative.with_film(pics)
        low, high = negative.levels(film)
        low = np.minimum(low, np.asarray(high) / 2.0)  # a strip with nothing on it: a span all the same
        out = {"auto": True, "low": np.asarray(low).tolist(), "high": np.asarray(high).tolist(), "balance": film_balance(low, high).tolist()}
        out["exposure"] = exposure_of([auto_density(p, out) for p in film])
    out["frames"] = []
    for p in pics:
        d = auto_density(negative.without_light(p)[0], out)  # a frame's own numbers: of its film, not of the light past its end
        shift = float(np.log10(exposure_of([d]) / out["exposure"]) / chain.RANGE)
        x = negative.linear(as_picture(moved(d, shift)), _LOW, _HIGH, chain.RANGE, _ONE, out["exposure"], 0.0)
        black, white = negative.ends(x)
        out["frames"].append({"black": black, "white": white, "shift": shift,
                              "pivot": negative.middle(negative.finish(x, black, white, chain.SATURATION, 1.0))})
    return out


def measure(pictures, strip: dict | None = None, positive: bool = False, stock: str | None = None, auto: bool = False) -> dict:
    """The numbers of a strip from its pictures (one per frame, in order, as
    `negative.window` gives them): the densest place and the film base per
    channel, the balance of the channels, the exposure, and per frame the black
    and the white of its brightness and the pivot of its contrast. Lists and
    floats only, so that the dict goes through json.
    `strip`: the numbers of the whole film (measure of all its frames) for a
    scan that holds only some of them: its densest place, base, balance and
    exposure are taken, and only the three numbers of each frame are measured
    here. One frame measured by itself gets the balance of its own colours: a
    brick wall came out with blue shadows (the author's scans of 2026-12-12).
    Rows and columns of the holder or of no pass at all are left out (negative.film_only).
    `positive`: the film is a positive (a slide): measure_slide.
    `stock`: the film is one of negative.STOCKS: its balance is the film's own grey (negative.stock_balance), not
    the colours of these pictures.
    `auto`: measure_auto, the film's own grey from the base of the strip: what the editor measures a colour negative with."""
    if positive:
        return measure_slide(pictures, strip)
    if auto:
        return measure_auto(pictures, strip)
    pics = [negative.film_only(p) for p in pictures]
    if strip:
        low, high, balance = (np.asarray(strip[k]) for k in ("low", "high", "balance"))
        exposure = float(strip["exposure"])
    else:
        film = negative.with_film(pics)
        low, high = negative.levels(film)
        balance, exposure = negative.look(film, low, high, chain.RANGE, 0.18, True, None, True)
        if stock:
            balance = negative.stock_balance(low, high, stock)
    per_frame = []
    for p in pics:
        x = negative.linear(negative.without_light(p)[0], low, high, chain.RANGE, balance, exposure, chain.PURITY)
        black, white = negative.ends(x)
        pivot = negative.middle(negative.finish(x, black, white, chain.SATURATION, 1.0))
        per_frame.append({"black": black, "white": white, "pivot": pivot})
    return {"low": low.tolist(), "high": high.tolist(), "balance": np.asarray(balance).tolist(),
            "exposure": float(exposure), "frames": per_frame}


def density(picture: np.ndarray, numbers: dict, frame_number: int | None = None) -> np.ndarray:
    """Samples of the film -> the balanced density 0..1 (float32) of the strip; for the numbers of a positive film
    (measure_slide) what stands for it there (slide_density). For numbers of measure_auto frame
    `frame_number` has its own shift (none when no frame is named: a picture of the whole pass)."""
    if numbers.get("positive"):
        return slide_density(picture, numbers["high"]).astype(np.float32)
    if numbers.get("auto"):
        shift = numbers["frames"][frame_number - 1]["shift"] if frame_number else 0.0
        return unpure(auto_density(picture, numbers, shift)).astype(np.float32)
    low, high = np.asarray(numbers["low"]), np.asarray(numbers["high"])
    return negative.bend(negative.density(picture, low, high), np.asarray(numbers["balance"])).astype(np.float32)


def render(d: np.ndarray, numbers: dict, frame_number: int, settings: dict) -> np.ndarray:
    """Balanced density -> sRGB-encoded 0..1 with the settings of a frame."""
    f = numbers["frames"][frame_number - 1]
    return chain.render(d, settings, numbers["exposure"], f["black"], f["white"], f["pivot"])


def render_wide(d: np.ndarray, numbers: dict, frame_number: int, settings: dict) -> np.ndarray:
    """Balanced density -> extended sRGB-encoded values (chain.render_wide); colour.to_srgb or
    colour.to_prophoto burn them when a file is written."""
    f = numbers["frames"][frame_number - 1]
    return chain.render_wide(d, settings, numbers["exposure"], f["black"], f["white"], f["pivot"])


def burn(v: np.ndarray, space: str | None) -> np.ndarray:
    """Extended values -> 0..1 in the space of a file: "prophoto", else sRGB (None too); "p3": of a wide screen, for the page."""
    return {"prophoto": colour.to_prophoto, "p3": colour.to_display_p3}.get(space, colour.to_srgb)(v)


def tiff_profile(space: str | None) -> bytes | None:
    """The ICC profile for a TIFF space: None for an untagged file (or when Pillow, which the sRGB profile comes from, is missing)."""
    if space == "prophoto":
        return colour.prophoto_profile()
    if space == "srgb":
        try:
            return srgb_profile()
        except ImportError:
            return None
    return None


pitch_dpi = frames.pitch_dpi


def frame_size(window, dpi: int, width: int) -> tuple[int, int]:
    """(rows, columns) of the developed frame before it is mirrored and turned."""
    x0, x1, y0, y1 = window
    across, along = frames.picture_steps(dpi, width)
    return (y1 - y0) // across, (x1 - x0) // along


def orient(a: np.ndarray, mirror: bool, rotation: int) -> np.ndarray:
    """As the export puts the frame: rows turned over for a mirrored pass, then turned by the rotation."""
    if mirror:
        a = a[::-1]
    return np.rot90(a, -rotation // 90)


def oriented(shape, mirror: bool, rotation: int, r: float, c: float) -> tuple[float, float]:
    """The point (row r, column c) of the developed frame of `shape` = (rows, columns) before `orient` -> (x, y) of
    the frame after it. Continuous: pixel i lies from i to i + 1, its centre at i + 0.5."""
    rows, cols = shape
    if mirror:
        r = rows - r
    return ((c, r), (rows - r, c), (cols - c, rows - r), (r, cols - c))[rotation // 90 % 4]


def unoriented(shape, mirror: bool, rotation: int, x: float, y: float) -> tuple[float, float]:
    """`oriented` backwards: the point (x, y) of the mirrored and turned frame -> (row, column) before `orient`."""
    rows, cols = shape
    r, c = ((y, x), (rows - x, y), (rows - y, cols - x), (x, cols - y))[rotation // 90 % 4]
    return (rows - r if mirror else r), c


def reburned(words: np.ndarray, space: str | None) -> np.ndarray:
    """16-bit sRGB words (..., 3) as `developed` gives them -> the words the burn into `space` gives for the same
    picture: for "prophoto" the burn to sRGB is taken back (colour.from_srgb) and burned to ProPhoto RGB; for sRGB and
    None the words as they are. For pixels changed after the burn: the editor's dust repair works on sRGB."""
    if space != "prophoto":
        return words
    return np.round(colour.to_prophoto(colour.from_srgb(np.asarray(words) / 65535.0)) * 65535).astype("<u2")


def pre_box(shape, mirror: bool, rotation: int, box):
    """The region (r0, r1, c0, c1) of the developed frame before `orient` that lands in `box`
    = (x0, x1, y0, y1) of the oriented frame; found on index maps that are never made in memory."""
    rows, cols = shape
    r = orient(np.broadcast_to(np.arange(rows)[:, None], shape), mirror, rotation)
    c = orient(np.broadcast_to(np.arange(cols)[None, :], shape), mirror, rotation)
    x0, x1, y0, y1 = box
    rr, cc = r[y0:y1, x0:x1], c[y0:y1, x0:x1]
    return int(rr.min()), int(rr.max()) + 1, int(cc.min()), int(cc.max()) + 1


def render_region(data: np.ndarray, window, dpi: int, gains, numbers: dict, frame_number: int, settings: dict,
                  region=None, block: int = BLOCK, finish=None):
    """Blocks (first row, last row, float32 picture) of the developed frame, the
    region (r0, r1, c0, c1) of it or all, without the detail controls; rows as
    the sensor has them, not yet mirrored or turned. Streaks of the sensor are
    taken out from neighbours, MARGIN rows beyond each block. The blocks are made on
    threads (`in_order`) and come in order. `finish(picture)`: done to every block on its
    thread, and its result is given in place of the picture (the burn of an export)."""
    x0, x1, y0, y1 = window
    across, along = frames.picture_steps(dpi, data.shape[1])
    rows, cols = frame_size(window, dpi, data.shape[1])
    r0, r1, c0, c1 = region or (0, rows, 0, cols)
    f = numbers["frames"][frame_number - 1]
    print_, guide = lights.Print(numbers["exposure"], f["black"], f["white"], f["pivot"]), None
    if chain.lit(settings):
        guide = getattr(settings, "light", None)
        if guide is None:  # not from the editor, which has the map of the frame at hand
            whole = density(negative.window(data, x0, x1, y0, y1, dpi, False, gains), numbers, frame_number)
            guide = lights.of(lights.small(whole, print_.exposure), print_)

    def one(first):
        last = min(r1, first + block)
        lo, hi = max(0, first - MARGIN), min(rows, last + MARGIN)
        picture = negative.window(data, x0 + c0 * along, x0 + c1 * along, y0 + lo * across, y0 + hi * across, dpi, False, gains)
        picture = picture[first - lo : last - lo]  # only the streaks look across the margin: all after them is per pixel
        d = density(picture, numbers, frame_number)
        base = lights.base(guide, d, (c0 / cols, first / rows, c1 / cols, last / rows), print_, sensor=True) if guide else None
        v = chain.render_wide(d, settings, *print_, base=base)
        return first, last, finish(v) if finish else v

    yield from in_order(one, range(r0, r1, block))


def render_float(data, window, dpi, gains, numbers, frame_number, settings, region=None, grain=None, pitch=None, block=BLOCK,
                 progress=None) -> np.ndarray:
    """The region (or all) of the developed frame as float32 (extended sRGB-encoded, not yet burned) with the detail controls of
    `settings`, before mirror and rotation. With detail on the whole region is rendered
    first and filtered as one piece: no seams between blocks.
    `progress(rows done, rows in all)`: called here, in order, as the blocks come."""
    r0, r1 = region[:2] if region else (0, frame_size(window, dpi, data.shape[1])[0])
    out = None
    for first, last, v in render_region(data, window, dpi, gains, numbers, frame_number, settings, region, block):
        if out is None:  # one block is the picture itself; more are put into one array as they come
            out = v if last - first == r1 - r0 else np.empty((r1 - r0, *v.shape[1:]), dtype=v.dtype)
        if out is not v:
            out[first - r0 : last - r0] = v
        if progress:
            progress(last - r0, r1 - r0)
    if out is None:
        raise ValueError("an empty region")
    s = chain.clean(settings)
    if detail.active(s):
        out = detail.apply(out, s, pitch or pitch_dpi(dpi, data.shape[1]), grain, wide=True)
    return out


def burn_rows(v: np.ndarray, space: str | None = None, words: bool = False, block: int = BLOCK, progress=None) -> np.ndarray:
    """`burn` of a picture (rows, columns, 3), done `block` rows at a time on threads (`in_order`): the burn is per
    pixel, so the values are those of burn(v, space). `words`: rounded to 16 bits as a file has them.
    `progress(rows done, rows in all)` as in render_float."""
    def one(first):
        b = burn(v[first : first + block], space)
        return first, np.round(b * 65535).astype("<u2") if words else b

    out = None
    for first, b in in_order(one, range(0, len(v), block)):
        if out is None:
            out = b if len(b) == len(v) else np.empty(v.shape, dtype=b.dtype)
        if out is not b:
            out[first : first + len(b)] = b
        if progress:
            progress(first + len(b), len(v))
    return one(0)[1] if out is None else out


def reduced(words: np.ndarray, scale: float) -> np.ndarray:
    """A 16-bit picture (H, W, 3) made smaller by `scale` in both directions (Lanczos, each colour in float): the
    detail above the new pixel pitch is taken out, not folded back. Needs Pillow."""
    from PIL import Image

    h, w = words.shape[:2]
    size = (max(1, round(w * scale)), max(1, round(h * scale)))
    small = np.stack([np.asarray(Image.fromarray(words[..., c].astype(np.float32), "F").resize(size, Image.LANCZOS)) for c in range(3)], axis=-1)
    return np.clip(np.round(small), 0, 65535).astype("<u2")


def fitted(words: np.ndarray, size: tuple) -> np.ndarray:
    """A 16-bit picture of the page (sRGB's curve) as 8 bits of `size` (columns, rows), made smaller in light: grain and fine lines
    averaged as they are encoded came out up to 3 of 255 darker than the same place at 100 %. Needs Pillow."""
    from PIL import Image

    if (words.shape[1], words.shape[0]) == tuple(size):
        return to_8bit(words)
    light = colour.linear(np.arange(65536, dtype=np.float32) / 65535.0)
    out = np.empty((size[1], size[0], 3), dtype=np.uint8)
    for c in range(3):  # one after the other: a frame of 7200 dpi is 280 MB a colour here
        small = Image.fromarray(light[words[..., c]], "F").resize(size, Image.LANCZOS, reducing_gap=3.0)
        out[..., c] = np.round(255.0 * colour.encode(np.asarray(small)))
    return out


def _words(data, window, dpi, gains, numbers, frame_number, settings, block, space, progress=None) -> np.ndarray:
    """The frame without detail controls as 16-bit words, not yet mirrored or turned: every block burned and
    rounded on the thread that developed it, so the frame is never held in float."""
    rows = frame_size(window, dpi, data.shape[1])[0]
    out = None
    for first, last, words in render_region(data, window, dpi, gains, numbers, frame_number, settings, None, block,
                                            lambda v: np.round(burn(v, space) * 65535).astype("<u2")):
        if out is None:
            out = np.empty((rows, words.shape[1], 3), dtype="<u2")
        out[first:last] = words
        if progress:
            progress(last, rows)
    if out is None:
        raise ValueError("an empty window")
    return out


def developed(data, window, dpi, mirror, gains, numbers, frame_number, settings, grain=None, block=BLOCK, space=None,
              progress=None) -> np.ndarray:
    """The whole frame at full size as uint16 (H, W, 3), mirrored and turned, as the export writes it.
    `space`: as burn takes it; done in float, after the detail work.
    `progress(done, in all)`: called here, in order, as the work goes (rows; with detail controls on the frame
    is gone over twice, to render and to burn, and `in all` is twice its rows)."""
    s = chain.clean(settings)
    if detail.active(s):  # filtered as one piece (render_float), then burned in blocks
        v = render_float(data, window, dpi, gains, numbers, frame_number, settings, None, grain, None, block,
                         progress and (lambda done, rows: progress(done, 2 * rows)))
        words = burn_rows(v, space, True, block, progress and (lambda done, rows: progress(rows + done, 2 * rows)))
        del v
    else:
        words = _words(data, window, dpi, gains, numbers, frame_number, settings, block, space, progress)
    return np.ascontiguousarray(orient(words, mirror, s["rotation"]))


def export_frame(data: np.ndarray, window, dpi: int, mirror: bool, gains: np.ndarray | None, numbers: dict,
                 frame_number: int, settings: dict, path, block: int = BLOCK, grain: dict | None = None,
                 space: str | None = None, touch=None, scale: float = 1.0, progress=None, scanner: str | None = None, film: str = "") -> tuple[int, int]:
    """Writes the frame at full size as a 16-bit TIFF: the window cut as the
    previews are (`negative.window`, streaks taken out, nothing binned),
    developed with the stored numbers and the settings of the frame, turned by
    settings["rotation"]. Done a block of rows at a time, the blocks on threads (`in_order`). Returns (width, height).
    `space`: None, an untagged TIFF of sRGB values (as it always was); "srgb": the same, tagged with
    the sRGB profile; "prophoto": converted to ProPhoto RGB (float, at the very end) and tagged.
    Without Pillow (the profile of sRGB) "srgb" writes untagged.
    `touch(words)`: called with the whole frame, 16 bit, mirrored and turned, just before it is written; it may
    change it in place (the editor's dust repair).
    `scale` below 1: the frame is written that much smaller (`reduced`), its dpi tag lowered with it.
    `progress(done, in all)`: called from this thread, in order, as blocks are finished, for a bar (rows of the
    frame; see `developed` for a frame with detail controls). The file is written after the last call.
    `scanner`: the model that made it, named in the file with this program (tiff.made_by); None: neither.
    `film`: the name of the film, likewise."""
    icc, made = tiff_profile(space), tiff.made_by(scanner, film) if scanner or film else None
    if scale < 1 or detail.active(chain.clean(settings)):  # filtered or made smaller as one piece (see render_float)
        words = developed(data, window, dpi, mirror, gains, numbers, frame_number, settings, grain, block, space, progress)
        if touch:
            touch(words)
        if scale < 1:
            words = reduced(words, scale)
        height, width = words.shape[:2]
        tiff.write(Path(path), width, height, (np.ascontiguousarray(row).tobytes() for row in words),
                   max(1, round(pitch_dpi(dpi, data.shape[1]) * min(1.0, scale))), None, icc, made)
        return width, height
    out = _words(data, window, dpi, gains, numbers, frame_number, settings, block, space, progress)
    if mirror:
        out = out[::-1]
    out = np.rot90(out, -chain.clean(settings)["rotation"] // 90)
    if touch:
        touch(out)
    height, width = out.shape[:2]
    tiff.write(Path(path), width, height, (np.ascontiguousarray(row).tobytes() for row in out), pitch_dpi(dpi, data.shape[1]), None, icc, made)
    return width, height


# ---- JPEG outputs ----
INSTAGRAM = (1080, 1350)   # width of every post, and the tallest (4:5)
SHARPEN_RADIUS, SHARPEN_AMOUNT = 0.6, 0.4  # the light sharpening after the reduction, on luminance


def srgb_profile() -> bytes:
    from PIL import ImageCms
    return ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()


def to_8bit(words: np.ndarray) -> np.ndarray:
    return np.round(words.astype(np.float32) * (255.0 / 65535.0)).astype(np.uint8)


def page_picture(rgb8, kind: str = "JPEG", **how) -> bytes:
    """An 8-bit picture (an array, or a picture of Pillow) as the bytes the editor's page shows; `how`: what Pillow
    takes ("quality", "subsampling", "compress_level", "icc_profile"). Without a profile: the page takes it as sRGB."""
    from PIL import Image
    out = io.BytesIO()
    (Image.fromarray(rgb8) if isinstance(rgb8, np.ndarray) else rgb8).save(out, kind, **how)
    return out.getvalue()


def save_jpeg(rgb8: np.ndarray, path, quality: int, dpi: int | None = None, scanner: str | None = None, film: str = "") -> int:
    """A JPEG with 4:4:4 chroma and the sRGB profile, there whole or not at all; returns the size in bytes. `dpi`: of
    the picture on the film. `scanner`: the model that made it, for the EXIF, which names this program as well; `film`: the name of the film, for its ImageDescription."""
    from PIL import Image
    exif = Image.Exif()
    exif[0x0131] = "NordicLab OptiScan 135"  # Software
    if scanner:
        exif[0x010F], exif[0x0110] = "Plustek", scanner  # Make, Model: as in a DNG (optiscan/core/dng.py)
    if film:
        exif[tiff.DESCRIPTION] = film.encode("utf-8")  # as in our TIFFs: Pillow makes "?" of letters that are not ASCII
    if dpi:
        exif[0x011A] = exif[0x011B] = float(dpi)  # XResolution, YResolution, which some programs read and not the JFIF ones
        exif[0x0128] = 2  # in inches
    def encoded(optimize: bool):
        out = io.BytesIO()
        Image.fromarray(rgb8).save(out, "JPEG", quality=quality, subsampling=0, optimize=optimize, icc_profile=srgb_profile(), exif=exif,
                                   **({"dpi": (dpi, dpi)} if dpi else {}))
        return out.getbuffer()

    try:
        data = encoded(True)
    except OSError:  # Pillow gives an optimized picture a byte a pixel (below quality 95), and a very grainy one needs more
        data = encoded(False)
    with atomic.writing(path) as f:
        f.write(data)
    return Path(path).stat().st_size


def _scaled(words: np.ndarray, size: tuple) -> np.ndarray:
    """A 16-bit frame (H, W, 3) made `size` = (columns, rows) pixels, 8-bit: the reduction is done in float
    (Lanczos), a light unsharp on luminance follows, and only then the rounding to 8 bits."""
    from PIL import Image
    f = words.astype(np.float32) / 65535.0
    small = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(f[..., c]), "F").resize(size, Image.LANCZOS)) for c in range(3)], axis=-1)
    y = small @ detail.LUMA
    small = np.clip(small + (SHARPEN_AMOUNT * (y - detail.gaussian(y, SHARPEN_RADIUS)))[..., None], 0.0, 1.0)
    return np.round(small * 255.0).astype(np.uint8)


def instagram_image(words: np.ndarray, border: str = "white", fit: str | None = None, margin: float = 0, margin_colour: str = "white") -> np.ndarray:
    """A 16-bit frame (H, W, 3) -> 8-bit for a post: 1080 wide; taller than 4:5, the height is 1350
    and the sides are padded with white or black ("white", "black") or the top and bottom are
    cut ("crop"), 1080 x 1350.
    `fit` says what is done with a frame that does not fit 4:5: "crop" or "pad" (the colour of `border`), what
    `border` "crop" and "white"/"black" do alone (None: that); "none" keeps the whole frame, only made smaller to
    lie inside 1080 x 1350, with no padding. `margin`: 0..20, percent of the picture's shorter side, a border of
    `margin_colour` ("white", "black") on all four sides. With "crop" and "pad" the canvas keeps its size and the
    picture is made smaller inside the margin; with "none" the canvas is the picture and the margin."""
    if border not in ("white", "black", "crop"):
        raise ValueError("border: white, black or crop")
    fit = fit or ("crop" if border == "crop" else "pad")
    if fit not in ("crop", "pad", "none"):
        raise ValueError("fit: crop, pad or none")
    if margin_colour not in ("white", "black"):
        raise ValueError("margin_colour: white or black")
    if not 0 <= margin <= 20:
        raise ValueError("margin: 0 to 20 percent")
    k = margin / 100.0
    h, w = words.shape[:2]
    if fit == "none":
        s = min(1.0, INSTAGRAM[0] / (w + 2 * k * min(w, h)), INSTAGRAM[1] / (h + 2 * k * min(w, h)))
        pw, ph = max(1, int(w * s)), max(1, int(h * s))
        m = int(k * min(pw, ph))
        out = _scaled(words, (pw, ph))
        if not m:
            return out
        canvas = np.full((ph + 2 * m, pw + 2 * m, 3), 255 if margin_colour == "white" else 0, dtype=np.uint8)
        canvas[m : m + ph, m : m + pw] = out
        return canvas
    tall = h * INSTAGRAM[0] > INSTAGRAM[1] * w
    if not margin:
        size = (round(w * INSTAGRAM[1] / h), INSTAGRAM[1]) if tall and fit != "crop" else (INSTAGRAM[0], round(h * INSTAGRAM[0] / w))
        out = _scaled(words, size)
        if tall and fit == "crop":
            top = (out.shape[0] - INSTAGRAM[1]) // 2
            return out[top : top + INSTAGRAM[1]]
        if tall:
            canvas = np.full((INSTAGRAM[1], INSTAGRAM[0], 3), 0 if border == "black" else 255, dtype=np.uint8)
            left = (INSTAGRAM[0] - out.shape[1]) // 2
            canvas[:, left : left + out.shape[1]] = out
            return canvas
        return out
    ground = 255 if margin_colour == "white" else 0
    if not tall:  # the width is 1080 and the height is the picture's: the margin goes round it
        m = int(k * min(INSTAGRAM[0], round(h * INSTAGRAM[0] / w)))
        iw = INSTAGRAM[0] - 2 * m
        ih = max(1, round(iw * h / w))
        canvas = np.full((ih + 2 * m, INSTAGRAM[0], 3), ground, dtype=np.uint8)
        canvas[m : m + ih, m : m + iw] = _scaled(words, (iw, ih))
        return canvas
    m = int(k * INSTAGRAM[0])
    iw, ih = INSTAGRAM[0] - 2 * m, INSTAGRAM[1] - 2 * m
    canvas = np.full((INSTAGRAM[1], INSTAGRAM[0], 3), ground, dtype=np.uint8)
    if fit == "pad":
        s = min(iw / w, ih / h)
        out = _scaled(words, (max(1, min(iw, round(w * s))), max(1, min(ih, round(h * s)))))
    else:
        s = max(iw / w, ih / h)
        out = _scaled(words, (max(iw, round(w * s)), max(ih, round(h * s))))
        top, left = (out.shape[0] - ih) // 2, (out.shape[1] - iw) // 2
        out = out[top : top + ih, left : left + iw]
    top, left = (ih - out.shape[0]) // 2, (iw - out.shape[1]) // 2
    canvas[m + top : m + top + out.shape[0], m + left : m + left + out.shape[1]] = out
    return canvas
