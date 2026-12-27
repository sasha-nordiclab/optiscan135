"""Read the passes of `optiscan speedtest` (optiscan/plustek/trials/speedtest.py): the same lines
of the holder at sensor speed 1 (frame-1.raw, 10368 pixels across, 62208 bytes
a line) and at the vendor's speed 2 (frame-2.raw, 5184 pixels).

    python3 tools/trials/speedtest.py local/scans/<time>-speedtest [--row N] [--no-flat] [--at LINE,PIXEL]

Needs numpy and Pillow (they come with the extra "editor"). Nothing here talks to
the scanner. The report is printed and also written to <dir>/speedtest.txt.

In the speed-1 line the vendor's pixels are the odd ones (speed-2 pixel k is
speed-1 pixel 2k - 1, from one white line); the even ones are pixels the
vendor's mode never reads. The question: do the even pixels sit half a pixel
between the odd ones (a sensor of two rows, which would be 7200 across), and
how much picture detail does that add? Names below: O is the odd picture
(3600 per inch), E the even one, "j" the number of the odd pixel; E[j] lies
between O[j] and O[j + 1] on the line.

Steps, each printed per colour:

1. black and unevenness (not with --no-flat): the black level from the
   lowest twentieth of each column when a blade or other dark cover shows
   (otherwise skipped), the sensor's gain per column from the column's
   median against the running median of 31 neighbours of the same parity
   (kept within 1 +- 0.05), and the level of the even pixels against the odd
   ones, which is then evened out;
2. row distance d: E at line y + d against the mean of its two odd
   neighbours at line y, high-passed along the sensor; d > 0 means the even
   pixels read what the odd ones read d lines earlier. A sensor with two
   rows 4 lines at 7200 per inch apart gives +-2 at 3600;
3. position s across: E[j] against the odd picture at j + s (shifted by
   Fourier phase); 0.5 means half way between O[j] and O[j + 1], near 0 or
   1 on an odd pixel. -0.5 is the same state with the pairs counted the other
   way;
4. what it adds: power along the sensor in eight bands of 450 cycles per inch
   (windows of 1024 pixels of the 7200 picture, Hann), of the 7200 picture,
   of the odd pixels alone and of the speed-2 pass, and a noise floor from
   the difference of two adjacent lines / sqrt 2 (fine detail along the film
   lands there too, so it is an upper bound of the noise). "added" is the
   7200 picture less the odd pixels interpolated linearly to 7200: only what
   the even pixels give beyond the mean of their neighbours. A band above
   1800 counts as resolved when the 7200 picture is above 2x the floor and
   the added power is above the floor;
5. pictures speedtest-7200.png and speedtest-3600.png of the same crop
   (512 x 512 odd pixels, the place with most fine detail, or --at).
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

BANDS = 8
BAND_WIDTH = 450          # cycles per inch; 8 bands reach 3600
WINDOW = 1024             # pixels of the 7200 picture per spectrum window
CROP = 512
BLACK_RANGE = (300, 1500)  # counts a black level may have (about 768, more at speed 1)
GAIN_LIMIT = 0.05
NEIGHBOURS = 31
SHIFTS = np.round(np.arange(-1.0, 1.0001, 0.05), 2)
ROWS_FOR_SHIFT = 200
SPECTRUM_ROWS = 400
COLOURS = ("red", "green", "blue")


def load(path: Path, pixels: int) -> np.ndarray:
    data = np.fromfile(path, dtype="<u2")
    return data[: len(data) // (pixels * 3) * pixels * 3].reshape(-1, pixels, 3)


def running_median(a: np.ndarray, size: int = NEIGHBOURS) -> np.ndarray:
    pad = size // 2
    p = np.pad(a, pad, mode="edge")
    return np.median(np.lib.stride_tricks.sliding_window_view(p, size), axis=1)


def black_level(a: np.ndarray, lines: int) -> list:
    """Black level per colour from the lowest twentieth of the lines of every
    column, or None where nothing dark covers the sensor (the level of the
    columns then is about the same as the level of the picture)."""
    step = max(1, lines // 800)
    sample = a[::step]
    k = max(1, len(sample) // 20)
    out = []
    for c in range(3):
        low = np.partition(sample[:, :, c], k - 1, axis=0)[:k].mean(0)
        level = float(np.median(np.median(sample[:, :, c], axis=0)))
        black = float(np.median(low))
        ok = BLACK_RANGE[0] <= black <= BLACK_RANGE[1] and black < 0.3 * level and float(np.median(np.abs(low - black))) < 0.05 * level
        out.append(black if ok else None)
    return out


def flat_field(a: np.ndarray, no_flat: bool, say, label: str) -> np.ndarray:
    """`a` (lines, pixels, 3) with the black taken out and the unevenness of the
    sensor divided out; pixel parity 0 and 1 are looked at apart. Returns
    float32. Black stays in when it is not known."""
    a = a.astype(np.float32)
    if no_flat:
        return a
    black = black_level(a, len(a))
    for c in range(3):
        if black[c] is None:
            say(f"  {label} {COLOURS[c]}: no cover over the sensor, black not estimated, levels taken as they are")
            continue
        a[:, :, c] -= black[c]
    step = max(1, len(a) // 800)
    for c in range(3):
        med = np.median(a[::step, :, c], axis=0)
        gain = np.ones(a.shape[1])
        for parity in (0, 1):
            m = med[parity::2]
            smooth = running_median(m)
            usable = m > 0.3 * np.median(m)
            g = np.where(usable & (smooth > 0), m / np.where(smooth > 0, smooth, 1), 1.0)
            gain[parity::2] = np.clip(g, 1 - GAIN_LIMIT, 1 + GAIN_LIMIT)
        a[:, :, c] /= gain
        spread = float(np.std(gain)) * 100
        say(f"  {label} {COLOURS[c]}: black {'-' if black[c] is None else '%.0f' % black[c]}, unevenness of the columns {spread:.2f} % rms")
    return a


def parity_level(a: np.ndarray, say) -> np.ndarray:
    """Even pixels of the speed-1 picture scaled to the level of the odd ones."""
    step = max(1, len(a) // 800)
    out = a.copy()
    for c in range(3):
        even, odd = float(np.median(a[::step, 0::2, c])), float(np.median(a[::step, 1::2, c]))
        ratio = even / odd if odd else 1.0
        say(f"  {COLOURS[c]}: even / odd level {ratio:.4f}")
        out[:, 0::2, c] /= ratio
    return out


def hp(a: np.ndarray) -> np.ndarray:
    """High pass along the sensor: the pixel less the mean of 5 around it (4 columns narrower)."""
    m = (a[:, :-4] + a[:, 1:-3] + a[:, 2:-2] + a[:, 3:-1] + a[:, 4:]) / 5
    return a[:, 2:-2] - m


def corr(a: np.ndarray, b: np.ndarray) -> float:
    n = np.einsum("ij,ij->", a, b, dtype=np.float64)
    d = np.sqrt(np.einsum("ij,ij->", a, a, dtype=np.float64) * np.einsum("ij,ij->", b, b, dtype=np.float64))
    return float(n / d) if d > 0 else 0.0


def pictures(a: np.ndarray) -> tuple:
    """(O, E, N) of one colour: odd pixels 1, 3, ..., even pixels 2, 4, ... (E[j] is
    pixel 2j + 2, between O[j] and O[j + 1]) and N the mean of the odd neighbours of E."""
    odd, even = a[:, 1::2], a[:, 2::2]
    n = min(odd.shape[1] - 1, even.shape[1])
    return odd, even[:, :n], (odd[:, :n] + odd[:, 1 : n + 1]) / 2


REACH = 8


def row_distance(a: np.ndarray, c: int) -> dict:
    odd, even, near = pictures(a[:, :, c])
    lines = len(a)
    hn, he = hp(near), hp(even)
    out = {}
    for d in range(-REACH, REACH + 1):
        lo, hi = REACH, lines - REACH
        out[d] = corr(hn[lo:hi], he[lo + d : hi + d])
    return out


def shifted(rows: np.ndarray, s: float) -> np.ndarray:
    f = np.fft.rfft(rows, axis=1)
    f *= np.exp(2j * np.pi * np.fft.rfftfreq(rows.shape[1]) * s)
    return np.fft.irfft(f, n=rows.shape[1], axis=1)


def position_across(a: np.ndarray, c: int, d: int) -> dict:
    odd, even, _ = pictures(a[:, :, c])
    lines = len(a)
    ys = np.arange(REACH, lines - REACH)
    ys = ys[:: max(1, len(ys) // ROWS_FOR_SHIFT)]
    n = even.shape[1]
    base = odd[ys][:, : n + 1].astype(np.float64)
    target = hp(even[ys + d].astype(np.float64))[:, 12:-12]
    out = {}
    for s in SHIFTS:
        out[float(s)] = corr(hp(shifted(base, float(s))[:, :n])[:, 12:-12], target)
    return out


def spectrum(pic: np.ndarray, window: int, rate: float, rows: np.ndarray) -> np.ndarray:
    """Mean power per band (BANDS of 450 cycles per inch from 0) of the rows
    `rows` of `pic` (lines, pixels) at `rate` pixels per inch; nan for bands
    above the Nyquist limit."""
    w = np.hanning(window)
    power = np.zeros(window // 2 + 1)
    count = 0
    for r in rows:
        for x0 in range(0, pic.shape[1] - window + 1, window):
            seg = pic[r, x0 : x0 + window].astype(np.float64)
            seg = (seg - seg.mean()) * w
            power += np.abs(np.fft.rfft(seg)) ** 2 / (w**2).sum()
            count += 1
    power /= max(1, count)
    freq = np.arange(window // 2 + 1) / window * rate
    out = np.full(BANDS, np.nan)
    for b in range(BANDS):
        sel = (freq >= b * BAND_WIDTH) & (freq < (b + 1) * BAND_WIDTH)
        if sel.any() and (b + 1) * BAND_WIDTH <= rate / 2 + 1e-9:
            out[b] = power[sel].mean()
    return out


def floor_spectrum(pic: np.ndarray, window: int, rate: float, rows: np.ndarray) -> np.ndarray:
    diff = (pic[1:] - pic[:-1]) / np.sqrt(2)
    return spectrum(diff, window, rate, np.minimum(rows, len(diff) - 1))


def reach(power: np.ndarray, floor: np.ndarray, also=None) -> int:
    """Top of the contiguous bands from 0 that are above 2x the floor (and, for
    `also`, bands the extra test passes), in cycles per inch."""
    top = 0
    for b in range(BANDS):
        if np.isnan(power[b]) or not power[b] > 2 * floor[b]:
            break
        if also is not None and b >= 4 and not also[b]:
            break
        top = (b + 1) * BAND_WIDTH
    return top


def merged(a: np.ndarray, c: int, d: int, interpolated: bool = False) -> tuple:
    """The 7200 picture of colour c: pixels 1 .. (odd from line y, even from
    line y + d), for the lines where both exist; with `interpolated` the even
    pixels are the mean of their odd neighbours (the 3600 picture put on the
    7200 grid). Returns (picture, odd picture, first line)."""
    odd, even, near = pictures(a[:, :, c])
    lines = len(a)
    lo, hi = max(0, -d), min(lines, lines - d)
    n = even.shape[1]
    pic = np.zeros((hi - lo, 2 * n + 1), dtype=np.float32)
    pic[:, 0::2] = odd[lo:hi, : n + 1]
    pic[:, 1::2] = near[lo:hi] if interpolated else even[lo + d : hi + d]
    return pic, odd[lo:hi, : n + 1], lo


def crop_place(odd: np.ndarray, at) -> tuple:
    """(first line, first odd pixel) of the crop: with most fine detail in `odd`
    (green), or `at`."""
    lines, width = odd.shape
    size = min(CROP, lines, width)
    if at:
        return min(max(at[0], 0), lines - size), min(max(at[1], 0), width - size), size
    e = hp(odd.astype(np.float64)) ** 2
    e = np.pad(e, ((0, 0), (2, 2)))
    cs = np.pad(e.cumsum(0).cumsum(1), ((1, 0), (1, 0)))
    best, where = -1.0, (0, 0)
    for y in range(0, lines - size + 1, max(1, size // 4)):
        for x in range(0, width - size + 1, max(1, size // 4)):
            v = cs[y + size, x + size] - cs[y, x + size] - cs[y + size, x] + cs[y, x]
            if v > best:
                best, where = v, (y, x)
    return where[0], where[1], size


def display(crop: np.ndarray) -> np.ndarray:
    out = np.zeros(crop.shape, dtype=np.uint8)
    for c in range(3):
        top = float(np.percentile(crop[:, :, c], 99.5))
        v = np.clip(crop[:, :, c] / top, 0, 1) if top > 0 else np.zeros(crop.shape[:2])
        out[:, :, c] = np.round(v ** (1 / 2.2) * 255)
    return out


def main(argv) -> int:
    args = list(argv)
    no_flat = "--no-flat" in args
    if no_flat:
        args.remove("--no-flat")
    options = {}
    for name in ("--row", "--at"):
        if name in args:
            i = args.index(name)
            if i + 1 >= len(args):
                print(f"{name} needs a value")
                return 1
            options[name] = args[i + 1]
            del args[i : i + 2]
    if len(args) != 1:
        print(__doc__)
        return 1
    where = Path(args[0])
    report = []

    def say(text: str = "") -> None:
        print(text)
        report.append(text)

    pixels = (10368, 5184)
    if (where / "passes.json").exists():
        pixels = tuple(json.loads((where / "passes.json").read_text()).get("line_pixels", pixels))
    one, two = load(where / "frame-1.raw", pixels[0]), load(where / "frame-2.raw", pixels[1])
    lines = min(len(one), len(two))
    one, two = one[:lines], two[:lines]
    say(f"speed 1: {lines} lines of {pixels[0]} pixels, speed 2: {lines} lines of {pixels[1]} pixels")
    if lines < 4 * REACH:
        say("too few lines")
        return 1

    say()
    say("1. black, unevenness of the sensor, even against odd (the black level is taken out, each column divided by its gain)")
    one = flat_field(one, no_flat, say, "speed 1")
    two = flat_field(two, no_flat, say, "speed 2")
    one = parity_level(one, say)

    say()
    say("2. row distance d: E at line y + d against the mean of its two odd neighbours at line y (correlation of the high pass; d > 0: the even pixels read what the odd ones read d lines earlier; a two-row sensor gives +-2)")
    found = []
    for c in range(3):
        curve = row_distance(one, c)
        best = max(curve, key=curve.get)
        found.append(best)
        say(f"  {COLOURS[c]}: best d = {best} ({curve[best]:.3f}); " + " ".join(f"{d}:{v:.2f}" for d, v in curve.items()))
    d = int(options["--row"]) if "--row" in options else int(np.median(found))
    if abs(d) > REACH:
        say(f"--row {d} is outside the range searched, +-{REACH}")
        return 1
    say(f"  used: d = {d}" + (" (given)" if "--row" in options else ""))

    say()
    say("3. position s across: E[j] against the odd picture at j + s (0.5: half way between O[j] and O[j + 1]; near 0 or 1: on an odd pixel; -0.5 is 0.5 with the pairs counted the other way)")
    for c in range(3):
        curve = position_across(one, c, d)
        best = max(curve, key=curve.get)
        verdict = "half a pixel apart" if abs(abs(best) - 0.5) <= 0.15 else "on an odd pixel" if min(abs(best), abs(abs(best) - 1)) <= 0.15 else "in between"
        say(f"  {COLOURS[c]}: best s = {best:+.2f} ({curve[best]:.3f}), {verdict}; " + " ".join(f"{s:+.2f}:{v:.2f}" for s, v in curve.items() if abs(s * 10 - round(s * 10)) < 1e-6 and round(s * 10) % 2 == 0))

    say()
    say("4. power along the sensor per band (counts^2 per bin); floor = difference of adjacent lines / sqrt 2, an upper bound of the noise")
    reached = {}
    for c in range(3):
        pic, odd, lo = merged(one, c, d)
        lin, _, _ = merged(one, c, d, interpolated=True)
        s2 = two[lo : lo + len(pic), :, c]
        rows = np.arange(0, len(pic) - 1, max(1, len(pic) // SPECTRUM_ROWS))
        win = min(WINDOW, 1 << int(np.log2(pic.shape[1])))
        half = win // 2
        p7 = spectrum(pic, win, 7200, rows)
        pq = spectrum(lin, win, 7200, rows)
        f7 = floor_spectrum(pic, win, 7200, rows)
        po = spectrum(odd, half, 3600, rows)
        fo = floor_spectrum(odd, half, 3600, rows)
        p2 = spectrum(s2, half, 3600, rows)
        f2 = floor_spectrum(s2, half, 3600, rows)
        say(f"  {COLOURS[c]}:  band cy/in      7200      odd     speed2     floor7200  7200/floor  added/floor")
        for b in range(BANDS):
            added = p7[b] - pq[b]
            say("    %4d-%4d  %10.4g %10.4g %10.4g  %10.4g  %9.2f  %10.2f" % (
                b * BAND_WIDTH, (b + 1) * BAND_WIDTH, p7[b], po[b] if b < 4 else float("nan"), p2[b] if b < 4 else float("nan"),
                f7[b], p7[b] / f7[b] if f7[b] > 0 else float("nan"), added / f7[b] if f7[b] > 0 else float("nan")))
        added_ok = [(p7[b] - pq[b]) > f7[b] for b in range(BANDS)]
        reached[c] = (reach(p7, f7, added_ok), reach(p7, f7), reach(po, fo), reach(p2, f2))
        say("  %s: 7200 picture above 2x floor up to %d cy/in (%d counting only what the even pixels add beyond the mean of their neighbours), odd pixels alone up to %d (at most 1800), speed-2 pass up to %d" % (
            (COLOURS[c],) + (reached[c][1], reached[c][0], reached[c][2], reached[c][3])))

    say()
    say("5. pictures")
    from PIL import Image

    c = 1
    pic, odd, lo = merged(one, c, d)
    y, x, size = crop_place(odd, tuple(int(v) for v in options["--at"].split(",")) if "--at" in options else None)
    say(f"  crop: {size} lines from line {lo + y}, {size} odd pixels from odd pixel {x} (speed-2 pixel {x + 1})")
    seven = np.stack([merged(one, k, d)[0][y : y + size, 2 * x : 2 * x + 2 * size] for k in range(3)], axis=2)
    three = two[lo + y : lo + y + size, x + 1 : x + 1 + size]
    Image.fromarray(display(np.repeat(seven, 2, axis=0))).save(where / "speedtest-7200.png")
    Image.fromarray(display(np.repeat(np.repeat(three, 2, axis=0), 2, axis=1))).save(where / "speedtest-3600.png")
    say(f"  written {where / 'speedtest-7200.png'} (speed 1, lines doubled) and {where / 'speedtest-3600.png'} (speed 2, doubled both ways)")
    (where / "speedtest.txt").write_text("\n".join(report) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
