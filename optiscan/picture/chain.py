"""The picture maths of the editor in numpy (the reference of the fragment
shader in app/static/edit/gl.js), the settings of a frame and the sectors of the
ring. Pure functions; needs numpy only."""

from __future__ import annotations

import copy

import numpy as np

LUMA = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)
RANGE = 2.5
PURITY = 0.2
SATURATION = 1.0   # 1.15 until 2026-12-13: against the same frames from a Frontier the colours were too strong
CONTRAST = 1.8
# grain, sharpen and microcontrast are the detail controls (optiscan/picture/detail.py), applied to the finished picture, not by render()
LIMITS = {"brightness": (-60.0, 60.0), "contrast": (0.5, 3.0), "saturation": (0.0, 2.0),
          "grain": (-100.0, 100.0), "sharpen": (0.0, 100.0), "microcontrast": (0.0, 100.0), "highlights": (-100.0, 100.0), "shadows": (-100.0, 100.0)}
PATCH_SIZE = (0.05, 1.5)
STEPS = (20.0, 10.0, 5.0, 2.5)  # in the order they are gone through: a large step first, then the smaller ones

DEFAULTS = {
    "cmy": [0.0, 0.0, 0.0],
    "brightness": 0.0,
    "contrast": CONTRAST,
    "saturation": SATURATION,
    "rotation": 0,
    "patch": [0.5, 0.5, 0.66],
    "grain": 0.0,
    "sharpen": 0.0,
    "microcontrast": 0.0,
    "highlights": 0.0,  # -100..100: the light places alone darker or lighter, and the dark ones (lights.py)
    "shadows": 0.0,
    # a correction in each tonal range: cmy not normalised, brightness
    "ranges": {r: {"cmy": [0.0, 0.0, 0.0], "brightness": 0.0} for r in ("shadows", "mids", "highs")},
    # curves of the sRGB-encoded value, master after the channel's own
    "curves": {c: [[0.0, 0.0], [1.0, 1.0]] for c in ("master", "red", "green", "blue")},
}
RANGES = ("shadows", "mids", "highs")
CURVES = ("master", "red", "green", "blue")
RANGE_LIMIT = 60.0
RANGE_K = 0.005          # per unit of a range's cmy or brightness, in sRGB value
CURVE_POINTS = (2, 12)
LIGHTS_MOST, DARKS_MOST = 75.0, 60.0   # what Highlights and Shadows do at 100, in units of the brightness
LIGHTS_AT, DARKS_AT = (0.45, 0.95), (0.0, 0.5)  # how light a place is: from here on it counts as light, from there wholly; dark up to here, and no more from there
RELIT_FLOOR = 0.002      # so that black stays black
CURVE_GAP = 0.01         # the least distance in x between two points

# Sectors, counter-clockwise from the right. effect = (cmy, brightness, contrast)
# in units of the step; contrast goes by 0.1 per 5 CC of step.
COLOUR_SECTORS = (
    (0, "redder", (1, 0, 0), 0, 0),
    (60, "yellower", (0, 0, -1), 0, 0),
    (120, "greener", (0, 1, 0), 0, 0),
    (180, "more cyan", (-1, 0, 0), 0, 0),
    (240, "bluer", (0, 0, 1), 0, 0),
    (300, "more magenta", (0, -1, 0), 0, 0),
)
TONE_SECTORS = (
    (0, "more contrast", (0, 0, 0), 0, 1),  # eight until 2026-12-30, with the four between these: nobody could tell them apart
    (90, "lighter", (0, 0, 0), 1, 0),
    (180, "less contrast", (0, 0, 0), 0, -1),
    (270, "darker", (0, 0, 0), -1, 0),
)
SECTORS = {"colour": COLOUR_SECTORS, "tone": TONE_SECTORS}


def normalize_cmy(cmy) -> list[float]:
    """The smallest filter is taken off all three: a pack never holds all three."""
    values = [float(v) for v in cmy]
    low = min(values)
    return [round(v - low, 4) for v in values]


class Clean(dict):
    """Settings as `clean` leaves them (and `slide` and `mono` after it, which copy them). `render` and `render_wide`
    take these as they are: `slide` may put a slide's contrast below LIMITS, as the page's shader takes it, and a
    second clean would clamp it back (a slide's contrast 0.5 to 0.9 once gave the same file).
    `light`: the light map of the frame they are for (lights.Guide), where Highlights or Shadows need it (Scan.look)."""
    light = None


def clean(settings: dict | None) -> dict:
    """Settings with defaults for what is missing, everything in range."""
    s = Clean(copy.deepcopy(DEFAULTS))
    for key, value in (settings or {}).items():
        if key in s:
            s[key] = value
    s["cmy"] = normalize_cmy(s["cmy"][:3] if len(s["cmy"]) >= 3 else DEFAULTS["cmy"])
    for key, (lo, hi) in LIMITS.items():
        s[key] = float(min(hi, max(lo, float(s[key]))))
    s["rotation"] = int(round(float(s["rotation"]) / 90.0)) % 4 * 90
    cx, cy, size = (float(v) for v in (list(s["patch"]) + DEFAULTS["patch"])[:3])
    s["patch"] = [min(1.0, max(0.0, cx)), min(1.0, max(0.0, cy)), min(PATCH_SIZE[1], max(PATCH_SIZE[0], size))]
    s["ranges"] = clean_ranges(s["ranges"])
    s["curves"] = {c: clean_curve((s["curves"] or {}).get(c) if isinstance(s["curves"], dict) else None) for c in CURVES}
    return s


def mono(settings: dict) -> dict:
    """Cleaned settings as a black and white film takes them: no colour left in the picture and none of the colour
    corrections applied (the frame's cmy, the cmy of the ranges, the curves of the colours). Tone settings stay."""
    s = copy.deepcopy(settings)
    s["saturation"] = 0.0
    s["cmy"] = [0.0, 0.0, 0.0]
    for r in s["ranges"].values():
        r["cmy"] = [0.0, 0.0, 0.0]
    for c in CURVES[1:]:
        s["curves"][c] = [[0.0, 0.0], [1.0, 1.0]]
    return s


def slide(settings: dict) -> dict:
    """Cleaned settings as a positive film (a slide, E6) takes them: its contrast and saturation are counted from the
    film's own, so the defaults (CONTRAST, SATURATION: what a negative needs) leave the slide as it is: contrast 1,
    saturation 1. The sliders turn it from there; a contrast below the default flattens the film's own."""
    s = copy.deepcopy(settings)
    s["contrast"] = float(s["contrast"]) / CONTRAST
    s["saturation"] = float(s["saturation"]) / SATURATION
    return s


def _num(v, default=0.0) -> float:
    try:
        v = float(v)
    except (TypeError, ValueError):
        return default
    return v if v == v else default


def clean_ranges(ranges) -> dict:
    """Every range with cmy (three values) and brightness, each within +-60."""
    out = {}
    for r in RANGES:
        item = ranges.get(r) if isinstance(ranges, dict) else None
        item = item if isinstance(item, dict) else {}
        cmy = list(item.get("cmy") or []) + [0.0, 0.0, 0.0]
        out[r] = {
            "cmy": [round(min(RANGE_LIMIT, max(-RANGE_LIMIT, _num(v))), 4) for v in cmy[:3]],
            "brightness": round(min(RANGE_LIMIT, max(-RANGE_LIMIT, _num(item.get("brightness")))), 4),
        }
    return out


def clean_curve(points) -> list[list[float]]:
    """2 to 12 points in 0..1, sorted by x, at least 0.01 apart in x, the first at
    x = 0 and the last at x = 1 (their y is free). Anything else: the diagonal."""
    pts = []
    for p in points if isinstance(points, (list, tuple)) else []:
        if isinstance(p, (list, tuple)) and len(p) >= 2:
            pts.append((min(1.0, max(0.0, _num(p[0]))), min(1.0, max(0.0, _num(p[1])))))
    if len(pts) < CURVE_POINTS[0]:
        return [[0.0, 0.0], [1.0, 1.0]]
    pts.sort(key=lambda p: p[0])
    first, last = (0.0, pts[0][1]), (1.0, pts[-1][1])
    kept = [first]
    for x, y in pts[1:-1]:
        if x - kept[-1][0] >= CURVE_GAP and 1.0 - x >= CURVE_GAP and len(kept) < CURVE_POINTS[1] - 1:
            kept.append((x, y))
    kept.append(last)
    return [[round(x, 4), round(y, 4)] for x, y in kept]


def curve_table(points) -> np.ndarray:
    """256 values of the curve through the points at x = i / 255: the monotone
    cubic Hermite interpolant (Fritsch-Carlson, the PCHIP rule), clamped to 0..1."""
    pts = clean_curve(points)
    x = [p[0] for p in pts]
    y = [p[1] for p in pts]
    n = len(x)
    h = [x[i + 1] - x[i] for i in range(n - 1)]
    delta = [(y[i + 1] - y[i]) / h[i] for i in range(n - 1)]
    if n == 2:
        d = [delta[0], delta[0]]
    else:
        d = [0.0] * n
        for k in range(1, n - 1):
            if delta[k - 1] * delta[k] > 0:
                w1, w2 = 2 * h[k] + h[k - 1], h[k] + 2 * h[k - 1]
                d[k] = (w1 + w2) / (w1 / delta[k - 1] + w2 / delta[k])

        def end(h0, h1, d0, d1):
            e = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1)
            if (e > 0) != (d0 > 0) or e == 0:
                return 0.0
            if (d0 > 0) != (d1 > 0) and abs(e) > 3 * abs(d0):
                return 3 * d0
            return e

        d[0] = end(h[0], h[1], delta[0], delta[1])
        d[n - 1] = end(h[n - 2], h[n - 3], delta[n - 2], delta[n - 3])
    table = []
    seg = 0
    for i in range(256):
        v = i / 255.0
        while seg < n - 2 and v > x[seg + 1]:
            seg += 1
        t = min(1.0, max(0.0, (v - x[seg]) / h[seg]))
        t2, t3 = t * t, t * t * t
        value = ((2 * t3 - 3 * t2 + 1) * y[seg] + (t3 - 2 * t2 + t) * h[seg] * d[seg]
                 + (-2 * t3 + 3 * t2) * y[seg + 1] + (t3 - t2) * h[seg] * d[seg + 1])
        table.append(min(1.0, max(0.0, value)))
    return np.array(table, dtype=np.float64)


def is_identity_curve(points) -> bool:
    return clean_curve(points) == [[0.0, 0.0], [1.0, 1.0]]


def range_delta(r: dict) -> np.ndarray:
    """What a range adds to the sRGB value at full weight: luminance-neutral cmy
    plus brightness, RANGE_K per unit."""
    c = np.asarray(r["cmy"], dtype=np.float32)
    return (np.float32(RANGE_K) * (c - np.float32(c @ LUMA)) + np.float32(RANGE_K * r["brightness"])).astype(np.float32)


def range_weights(t: np.ndarray) -> list[np.ndarray]:
    """Weights of shadows, mids and highs at luminance t (they add up to 1)."""
    def smooth(a):
        x = np.clip(a, 0.0, 1.0)
        return x * x * (3.0 - 2.0 * x)
    ws = 1.0 - smooth(t / 0.5)
    wh = smooth((t - 0.5) / 0.5)
    return [ws, 1.0 - ws - wh, wh]


def sector_settings(settings: dict, mode: str, k: int, step: float, range: str = "all") -> dict:
    """The settings of the frame after a click on sector k of the ring. With a
    range ("shadows", "mids", "highs") the cmy and the brightness of the sector go
    to that range, the contrast stays global."""
    _, _, cmy, brightness, contrast = SECTORS[mode][k]
    s = clean(settings)
    if range == "all":
        s["cmy"] = [c + d * step for c, d in zip(s["cmy"], cmy)]
        s["brightness"] += brightness * step
    else:
        r = s["ranges"][range]
        r["cmy"] = [c + d * step for c, d in zip(r["cmy"], cmy)]
        r["brightness"] += brightness * step
    s["contrast"] += contrast * 0.1 * step / 5.0
    return clean(s)


def sector_label(settings: dict, mode: str, k: int, step: float) -> str:
    s = sector_settings(settings, mode, k, step)
    name = SECTORS[mode][k][1]
    if mode == "colour":
        changed = [f"{n} {v:g}" for n, v in zip("CMY", s["cmy"]) if v]
        return f"{name} · " + (" ".join(changed) or "C 0")
    return f"{name} · {s['brightness']:+g} · ×{s['contrast']:.2f}"


def plain(grey: np.ndarray, exposure: float, black: float, white: float, pivot: float) -> np.ndarray:
    """The value 0..1 a grey place of the balanced density `grey` has in an untouched negative (also asked for a slide: only how light a place is, for lights.py)."""
    floor, e = 10.0**-RANGE, np.float32(exposure)
    x = e * (10.0 ** (np.float32(RANGE) * (np.asarray(grey, dtype=np.float32) - np.float32(1.0))) - np.float32(floor)) / np.float32(1.0 - floor)
    x = np.clip((x * (1.0 + x / (e * e)) / (1.0 + x) - np.float32(black)) / np.float32(white - black), 0.0, 1.0)
    return contrast_curve(srgb_encode(x), pivot, CONTRAST).astype(np.float32)


def lit(settings: dict) -> bool:
    """Whether the light or the dark places are printed for themselves."""
    return bool(settings.get("highlights") or settings.get("shadows"))


def burned(settings: dict, base: np.ndarray) -> np.ndarray:
    """How much brighter each pixel is printed for Highlights and Shadows, in units of the brightness; `base`: how light it is round it (lights.base)."""
    def smooth(lo, hi):
        t = np.clip((base - lo) / (hi - lo), 0.0, 1.0)
        return t * t * (3.0 - 2.0 * t)
    return np.float32(LIGHTS_MOST / 100.0 * settings["highlights"]) * smooth(*LIGHTS_AT) + np.float32(DARKS_MOST / 100.0 * settings["shadows"]) * (1.0 - smooth(*DARKS_AT))


def _relit(v: np.ndarray, other: np.ndarray) -> np.ndarray:
    """v with the luminance of `other`, the same picture printed for longer or shorter: the brightness of a place changes and its colour does not. The
    faint colour a print leaves in its whites would otherwise grow with their differences: a white sky came out green. A colour outside
    the range has channels below 0; they count as 0 here, or a strong red would lose luminance as it is printed lighter and turn black."""
    y, to = np.maximum(v, 0.0) @ LUMA, np.maximum(other, 0.0) @ LUMA
    return v * ((to + RELIT_FLOOR) / (y + RELIT_FLOOR))[..., None]


def render(d: np.ndarray, settings: dict, exposure: float, black: float, white: float, pivot: float, base: np.ndarray | None = None) -> np.ndarray:
    """Balanced density 0..1 (..., 3) -> sRGB-encoded 0..1, float32. The same
    steps in the same order as the fragment shader. `base`: render_wide."""
    s = settings if isinstance(settings, Clean) else clean(settings)
    if lit(s):
        base = _base(d, base, exposure, black, white, pivot)
    d = np.asarray(d, dtype=np.float32)
    d = np.clip(d + 3.0 * PURITY * (d - d.mean(axis=-1, keepdims=True)), 0.0, 1.0)
    floor = 10.0**-RANGE
    x = (10.0 ** (RANGE * (d - 1.0)) - floor) / (1.0 - floor)
    g = (10.0 ** (np.asarray(s["cmy"], dtype=np.float32) / 100.0)).astype(np.float32)
    x = x * (g / float(g @ LUMA))
    light = x

    def toned(e):
        x = light * e
        x = x * (1.0 + x / (e * e)) / (1.0 + x)
        x = np.clip(x, 0.0, 1.0)
        x = np.clip((x - black) / (white - black), 0.0, 1.0)
        grey = (x @ LUMA)[..., None]
        x = np.clip(grey + s["saturation"] * (x - grey), 0.0, 1.0)
        v = np.where(x <= 0.0031308, x * 12.92, 1.055 * np.maximum(x, 1e-9) ** (1 / 2.4) - 0.055)
        below = pivot * (np.clip(v, 0.0, pivot) / pivot) ** s["contrast"]
        above = 1.0 - (1.0 - pivot) * ((1.0 - np.clip(v, pivot, 1.0)) / (1.0 - pivot)) ** s["contrast"]
        return np.where(v < pivot, below, above).astype(np.float32)

    e = np.float32(exposure * 10.0 ** (s["brightness"] / 100.0))
    v = toned(e)
    if lit(s):
        v = np.clip(_relit(v, toned(e * _times(burned(s, base)))), 0.0, 1.0)
    # tonal ranges, then the curves
    if any(r["brightness"] or any(r["cmy"]) for r in s["ranges"].values()):
        w = range_weights(v @ LUMA)
        for name, wr in zip(RANGES, w):
            v = v + wr[..., None] * range_delta(s["ranges"][name])
        v = np.clip(v, 0.0, 1.0).astype(np.float32)
    if not all(is_identity_curve(s["curves"][c]) for c in CURVES):
        grid = np.arange(256)
        tables = {c: curve_table(s["curves"][c]) for c in CURVES}
        v = np.stack([np.interp(v[..., i] * 255.0, grid, tables[c]) for i, c in enumerate(("red", "green", "blue"))], axis=-1)
        v = np.stack([np.interp(v[..., i] * 255.0, grid, tables["master"]) for i in range(3)], axis=-1).astype(np.float32)
    return v


def _base(d, base, exposure, black, white, pivot):
    """`base` as it was given, else that of the picture itself."""
    from . import lights

    return lights.alone(np.asarray(d), lights.Print(exposure, black, white, pivot)) if base is None else base


def _times(brighter: np.ndarray) -> np.ndarray:
    return (np.float32(10.0) ** (np.asarray(brighter, dtype=np.float32) / np.float32(100.0)))[..., None]


def srgb_encode(x: np.ndarray) -> np.ndarray:
    """The sRGB transfer function with odd symmetry: enc(x) = sign(x) enc(|x|), also above 1."""
    a = np.abs(x)
    return (np.sign(x) * np.where(a <= 0.0031308, a * 12.92, 1.055 * np.maximum(a, 1e-9) ** (1 / 2.4) - 0.055)).astype(np.float32)


def contrast_curve(v: np.ndarray, pivot: float, contrast: float) -> np.ndarray:
    """The contrast curve on 0..1 (v is clipped to it)."""
    v = np.clip(v, 0.0, 1.0)
    low = v < pivot
    p = np.where(low, v / pivot, (1.0 - v) / (1.0 - pivot)) ** contrast  # one power a pixel, on the side it lies on: the same bits as a power for each side
    return np.where(low, pivot * p, 1.0 - (1.0 - pivot) * p)


def extend(fn, v: np.ndarray, f0: float, f1: float) -> np.ndarray:
    """A curve fn on 0..1 (fn(0) = f0, fn(1) = f1) continued outside by point reflections about its
    ends: below 0: 2 f0 - fn(-v); above 1: 2 f1 - fn(2 - v); beyond one more unit (v < -1, v > 2)
    straight on with slope 1, joined without a jump. For f0 = 0 and f1 = 1 (the contrast curve, an
    unbent tone curve) these are -fn(-v) and 2 - fn(2 - v), and v itself beyond."""
    v = np.asarray(v, dtype=np.float32)
    out = np.asarray(fn(np.clip(v, 0.0, 1.0)))
    if out.dtype.kind != "f" or not out.flags.writeable:
        out = out.astype(np.result_type(out.dtype, np.float32))
    # fn once for all, and once more only for the pixels outside, which are few or none: the same expressions as
    # for a whole array, so the same bits
    for outside, value in ((v > 1.0, lambda u: 2.0 * f1 - fn(np.clip(2.0 - u, 0.0, 1.0))),
                           (v < 0.0, lambda u: 2.0 * f0 - fn(np.clip(-u, 0.0, 1.0))),
                           (v > 2.0, lambda u: 2.0 * f1 - f0 + (u - 2.0)),
                           (v < -1.0, lambda u: 2.0 * f0 - f1 + (u + 1.0))):
        if outside.any():
            out[outside] = value(v[outside])
    return out.astype(np.float32)


def render_wide(d: np.ndarray, settings: dict, exposure: float, black: float, white: float, pivot: float,
                clipped: bool = False, base: np.ndarray | None = None):
    """Balanced density 0..1 (..., 3) -> EXTENDED sRGB-encoded values, float32, unbounded: the steps of
    `render` in the same order with every clip taken out (channels may go below 0 and above 1, to the
    output, where colour.to_srgb / to_prophoto / to_display_p3 bring them into a file's gamut). Every
    per-channel curve is continued outside 0..1 (see `extend`). Pixels that `render` never clipped
    come out the same. With `clipped` also returns the mask of pixels at which `render` clips
    somewhere (a test uses it). `base`: for Highlights and Shadows how light it is round every pixel (lights.base); None: `d` is a
    whole frame, and it is measured on that."""
    s = settings if isinstance(settings, Clean) else clean(settings)
    if lit(s):
        base = _base(d, base, exposure, black, white, pivot)
    d = np.asarray(d, dtype=np.float32)
    hit = np.zeros(d.shape[:-1], dtype=bool)

    def note(a, lo=0.0, hi=1.0):
        if clipped:
            hit.__ior__(((a < lo) | (a > hi)).any(axis=-1))

    d = d + 3.0 * PURITY * (d - d.mean(axis=-1, keepdims=True))
    note(d)
    floor = 10.0**-RANGE
    x = (10.0 ** (RANGE * (d - 1.0)) - floor) / (1.0 - floor)
    g = (10.0 ** (np.asarray(s["cmy"], dtype=np.float32) / 100.0)).astype(np.float32)
    x = x * (g / float(g @ LUMA))
    light = x

    def toned(e):
        x = np.maximum(light * e, -0.5)
        x = x * (1.0 + x / (e * e)) / (1.0 + x)
        note(x)
        x = (x - black) / (white - black)
        note(x)
        grey = (x @ LUMA)[..., None]
        x = grey + s["saturation"] * (x - grey)
        note(x)
        return extend(lambda t: contrast_curve(t, pivot, s["contrast"]), srgb_encode(x), 0.0, 1.0)

    e = np.float32(exposure * 10.0 ** (s["brightness"] / 100.0))
    v = toned(e)
    if lit(s):
        v = _relit(v, toned(e * _times(burned(s, base))))
        note(v)
    if any(r["brightness"] or any(r["cmy"]) for r in s["ranges"].values()):
        w = range_weights(np.clip(v @ LUMA, 0.0, 1.0))
        for name, wr in zip(RANGES, w):
            v = v + wr[..., None] * range_delta(s["ranges"][name])
        note(v)
    if not all(is_identity_curve(s["curves"][c]) for c in CURVES):
        grid = np.arange(256)
        tables = {c: curve_table(s["curves"][c]) for c in CURVES}

        def through(name):
            t = tables[name]
            return lambda u: np.interp(u * 255.0, grid, t)
        v = np.stack([extend(through(c), v[..., i], tables[c][0], tables[c][255]) for i, c in enumerate(("red", "green", "blue"))], axis=-1)
        v = np.stack([extend(through("master"), v[..., i], tables["master"][0], tables["master"][255]) for i in range(3)], axis=-1)
    v = v.astype(np.float32)
    return (v, hit) if clipped else v


def to_bytes(v: np.ndarray) -> np.ndarray:
    return np.clip(np.round(v * 255.0), 0, 255).astype(np.uint8)
