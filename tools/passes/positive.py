"""Turn the stored pass of a colour negative into positive pictures.

    python3 tools/passes/positive.py local/scans/<time>/pass.raw [--out DIR]

Needs numpy, and Pillow for the preview (not in the project's .venv; the
system python3 has both). Nothing here talks to the scanner.

The steps (colour balance, density, tone, saturation, contrast) are described
in optiscan/picture/negative.py. The same numbers are used for every frame of the
strip up to the tone step, so that the frames keep their colour relative to
each other.

Output: positive-1.tif ... (16-bit sRGB, 3600 dpi; `--bin 2` averages 2 x 2
pixels, 1800 dpi, half the noise) and positive-preview.jpg, all frames small.
A pass made at a lower resolution (`scan --dpi`) is told by its line count; its
pictures come out at that resolution. A pass at sensor speed 1 (lines of 10368
pixels, pass.json beside it) has pictures of the lower of its two resolutions.
"""

from __future__ import annotations

import argparse
import mmap
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from optiscan.core import tiff  # noqa: E402
from optiscan.film import frames  # noqa: E402
from optiscan.picture import stripes  # noqa: E402
from optiscan.picture.negative import (  # noqa: E402
    CONTRAST, KNOTS, SATURATION, binned, levels, look, positive, window,
)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("raw", type=Path, help="pass.raw of a scan")
    parser.add_argument("--out", type=Path, help="directory for the pictures (default: next to the pass)")
    parser.add_argument("--black", default="0,0,0", help="black level to take off, red,green,blue")
    parser.add_argument("--range", type=float, default=2.5, dest="scene_range", help="brightness range of the scene, powers of ten")
    parser.add_argument("--middle", type=float, default=0.18, help="where the middle of the strip is put, 0..1 of white, linear")
    parser.add_argument("--exposure", type=float, help="brightness by hand instead of --middle: factor on the light, 1 or more")
    parser.add_argument("--no-grey", action="store_true", help="do not bring red and blue to green")
    parser.add_argument("--power", action="store_true", help="bring red and blue to green in the middle only, with a power each")
    parser.add_argument("--purity", type=float, default=0.2, help="how much of the other two channels to take off each channel's density (0: none)")
    parser.add_argument("--bin", type=int, default=1, choices=(1, 2, 4), help="average n x n pixels")
    parser.add_argument("--saturation", type=float, default=SATURATION, help="strength of the colours: 1 leaves them as the film gives them, 0 is grey (default %(default)s)")
    parser.add_argument("--contrast", type=float, default=CONTRAST, help="contrast curve of each frame: slope at the middle brightness, 1 leaves the tones as they are (default %(default)s)")
    parser.add_argument("--cmy", default="0,0,0", help="filter pack as on an enlarger, on top of the neutral balance: cyan,magenta,yellow in CC units (10 = density 0.10), may be negative. More of a filter takes that colour out of the picture: 0,10,0 makes it greener, 0,0,10 bluer, 10,0,0 redder; 0,-10,0 more magenta")
    parser.add_argument("--strip-tone", action="store_true", help="the same black and white for every frame: no spreading of each frame from black to white by its own brightness")
    parser.add_argument("--no-destripe", action="store_true", help="leave the streaks along the holder in (default: taken out, see optiscan/picture/stripes.py)")
    parser.add_argument("--mirror", action="store_true", help="mirror the pictures across the film, for a film that lay the other side up")
    parser.add_argument("--frame-levels", action="store_true", help="levels, balance and brightness from each frame alone")
    parser.add_argument("--no-tiff", action="store_true", help="the preview only")
    args = parser.parse_args(argv)
    out = args.out or args.raw.parent
    out.mkdir(parents=True, exist_ok=True)
    black = np.array([float(x) for x in args.black.split(",")], dtype=np.float32)
    cmy = [float(x) for x in args.cmy.split(",")]
    if len(cmy) != 3:
        parser.error("--cmy takes three numbers: cyan,magenta,yellow")

    with open(args.raw, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        view = memoryview(m)
        width = pass_width = frames.pass_width(args.raw)
        samples = frames.words(view, width)
        try:
            dpi = frames.dpi_of(samples, width)
            windows = frames.find_windows(samples, dpi, width)
            data = np.frombuffer(samples, dtype="<u2").reshape(-1, width, 3)
            gains = None if args.no_destripe else stripes.gains(data, dpi)
            pictures = [binned(window(data, *w, dpi, args.mirror, gains) - black, args.bin) for w in windows]
            del data
        finally:
            samples.release()
            view.release()
    if not pictures:
        print("no whole window of the holder in this data", file=sys.stderr)
        return 6

    def numbers(some):
        low, high = levels(some)
        return (low, high, *look(some, low, high, args.scene_range, args.middle, not args.no_grey, args.exposure, not args.power))

    low, high, balance, exposure = numbers(pictures)
    print("film base (red, green, blue): %s, densest: %s" % (high.round().astype(int).tolist(), low.round().astype(int).tolist()))
    if balance.ndim == 2:
        print("balance curves, density red / green / blue at the knots:")
        for knot, row in zip(KNOTS, balance[1:-1]):
            print("  %2d%%  %.3f  %.3f  %.3f" % (knot, *row))
        print("exposure factor %.2f" % exposure)
    else:
        print("balance powers %s, exposure factor %.2f" % (balance.round(3).tolist(), exposure))
    small = []
    for number, picture in enumerate(pictures, 1):
        if args.frame_levels:
            low, high, balance, exposure = numbers([picture])
        encoded = positive(picture, low, high, args.scene_range, balance, exposure, args.purity, not args.strip_tone, args.saturation, cmy, args.contrast)
        height, columns = encoded.shape[:2]
        if not args.no_tiff:
            path = out / f"positive-{number}.tif"
            words = np.round(encoded * 65535).astype("<u2")
            tiff.write(path, columns, height, (row.tobytes() for row in words), min(dpi, frames.DPI * pass_width // frames.WIDTH) // args.bin)
            print(f"{path}: {columns} x {height}")
        step = max(1, round(columns / 1200))
        small.append(binned(encoded, step))
    try:
        from PIL import Image
    except ImportError:
        print("no Pillow: no preview written", file=sys.stderr)
        return 0
    width = min(s.shape[1] for s in small)
    height = min(s.shape[0] for s in small)
    sheet = np.concatenate([s[:height, :width] for s in small], axis=0)
    preview = out / "positive-preview.jpg"
    Image.fromarray(np.round(sheet * 255).astype(np.uint8)).save(preview, quality=90)
    print(preview)
    return 0


if __name__ == "__main__":
    sys.exit(main())
