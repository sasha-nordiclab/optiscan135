"""Find dust on a colour negative in a stored pass, without an infrared
channel: a mask for every frame, and a sheet of what was found to check by
eye. Nothing is repaired.

    .venv/bin/python tools/passes/dust.py local/scans/<time>/pass.raw [--out DIR] [--black R,G,B]

Needs numpy, scipy and Pillow (they come with the extra "editor"). Nothing here
talks to the scanner. For passes
of 5184-pixel lines at 3600 dpi (not the wide ones of sensor speed 1).

Dust keeps light back, so on a negative it is dark. Measured on the pass of
2026-12-07 13:25: dust is not black, a speck of 100 pixels and more still
passes 20 to 35 % of the light (the darkest 7 %), and it takes about the same
share from all three channels. Two kinds of place are marked:

- sure (255 in the mask): red below 0.75 of the densest film of the frame
  (its 0.05th percentile). Red is the channel in which a negative has the
  least range, so nothing of the picture is that dark. 23 of the 24 largest
  such places of three frames were dust, by eye. A speck on thin film has to
  be nearly black to get there: this finds dust on the dense parts of a
  frame;
- likely (128): a small place where every channel is at least `--dip`
  (default 0.3, as density: a quarter of the light gone) below the film
  around it, and the film around it is smooth (no more uneven than
  `--smooth` times the grain of the frame, and with nothing else dark in
  it). Smooth surroundings are what tells it from the picture: twigs,
  leaves and lights are just as dark, as neutral and as sharp as dust
  (measured: no difference in how alike the channels are, nor in the width
  of the place per channel), but they come in company. So dust in a busy
  part of a picture is not found; there it shows least. A single small
  light of the picture on a smooth ground is taken for dust. On that pass
  about two of three likely places looked like dust, by eye, and a frame
  full of small bright things got hundreds of them: a list to look
  through, not one to repair from unseen.

Scratches scatter light and stay bright: not found.

Output, next to the pass or in `--out`: dust-1.png ... (the size of
frame-1.tif ..., 0 / 128 / 255) and dust-sheet.png: up to 60 places of each
kind over all frames, the largest sure ones and likely ones at random, the
negative as it is, twice the size.
"""

from __future__ import annotations

import argparse
import mmap
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage as ndi

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from optiscan.film import frames  # noqa: E402

RED, GREEN = 0, 1
MARGIN = 40          # pixels left out at the edges of a window
COARSE = 4           # the film around a place is measured on pixels this large
AROUND = 11          # median over this many coarse pixels: 44 pixels, wider than dust
DENSEST = 0.05       # percentile of red taken for the densest film of the frame
SURE = 0.75          # of the densest red
EDGE = 0.15          # density at which a place ends
THICKEST = 5         # pixels from the middle of a likely place to its edge, at most (specks and fibres; larger dark shapes are mostly picture)
RING = (4, 20)       # pixels from a place where the film around it is judged
OTHERS = 0.03        # share of the ring that may be dark as well
TILE = 48


def window(data: np.ndarray, x0: int, x1: int, y0: int, y1: int) -> np.ndarray:
    """The window as frame-N.tif has it: rows = sensor pixels, columns = lines."""
    return np.stack([data[x0 + s : x1 + s, y0:y1, c].T for c, s in enumerate(frames.SHIFT)], axis=-1).astype(np.float32)


def surroundings(picture: np.ndarray) -> np.ndarray:
    """The level of the film around each pixel with small dark places left out."""
    h, w = picture.shape[0] // COARSE * COARSE, picture.shape[1] // COARSE * COARSE
    small = picture[:h, :w].reshape(h // COARSE, COARSE, w // COARSE, COARSE, 3).mean(axis=(1, 3))
    small = np.stack([ndi.median_filter(small[:, :, c], size=AROUND) for c in range(3)], axis=-1)
    full = np.repeat(np.repeat(small, COARSE, axis=0), COARSE, axis=1)
    return np.pad(full, ((0, picture.shape[0] - h), (0, picture.shape[1] - w), (0, 0)), mode="edge")


def grain(dip: np.ndarray) -> float:
    """The unevenness of smooth film in this frame: the median over tiles of
    the spread of the green dip."""
    g = dip[: dip.shape[0] // 32 * 32, : dip.shape[1] // 32 * 32, GREEN]
    tiles = g.reshape(g.shape[0] // 32, 32, g.shape[1] // 32, 32).transpose(0, 2, 1, 3).reshape(-1, 1024)
    return float(np.median(tiles.std(axis=1)))


def find(picture: np.ndarray, dip_least: float = 0.3, smooth: float = 1.6):
    """(mask, places): mask 0 / 128 / 255 of the picture's size; places a list
    of dicts (kind, row, column, pixels, depth)."""
    picture = np.maximum(picture, 1)
    dip = -np.log10(np.clip(picture / surroundings(picture), 1e-3, 10))
    least = dip.min(axis=2)  # the channel that lost least
    even = grain(dip)
    inside = np.zeros(least.shape, dtype=bool)
    inside[MARGIN:-MARGIN, MARGIN:-MARGIN] = True
    densest = np.percentile(picture[MARGIN:-MARGIN:7, MARGIN:-MARGIN:7, RED], DENSEST)  # not the holder

    mask = np.zeros(least.shape, dtype=np.uint8)
    places = []
    dark = (least > EDGE) & inside
    labels, _ = ndi.label(dark)
    boxes = ndi.find_objects(labels)
    sure_at = np.unique(labels[(picture[:, :, RED] < SURE * densest) & inside])
    deep_at = np.unique(labels[(least > dip_least) & inside])
    for k in np.union1d(sure_at, deep_at):
        if k == 0:
            continue
        box = boxes[k - 1]
        here = labels[box] == k
        sure = k in sure_at
        if not sure:
            if ndi.distance_transform_edt(np.pad(here, 1)).max() > THICKEST:
                continue
            # the film around it: smooth, and nothing else dark there
            wide = tuple(slice(max(s.start - RING[1], 0), s.stop + RING[1]) for s in box)
            own = labels[wide] == k
            ring = ndi.binary_dilation(own, iterations=RING[1]) & ~ndi.binary_dilation(own, iterations=RING[0])
            around = dip[wide][:, :, GREEN][ring]
            if len(around) < 50 or around.std() > smooth * even or (dark[wide][ring]).mean() > OTHERS:
                continue
        grown = ndi.binary_dilation(np.pad(here, 1))[1:-1, 1:-1] | here
        mask[box][grown] = np.maximum(mask[box][grown], 255 if sure else 128)
        places.append({
            "kind": "sure" if sure else "likely",
            "row": (box[0].start + box[0].stop) // 2,
            "column": (box[1].start + box[1].stop) // 2,
            "pixels": int(here.sum()),
            "depth": float(least[box][here].max()),
        })
    return mask, places


def tile(picture: np.ndarray, row: int, column: int) -> np.ndarray:
    row = min(max(row, TILE), picture.shape[0] - TILE)
    column = min(max(column, TILE), picture.shape[1] - TILE)
    part = picture[row - TILE : row + TILE, column - TILE : column + TILE]
    part = np.clip(part / np.percentile(part.reshape(-1, 3), 99, axis=0), 0, 1) ** 0.5
    return np.kron((part * 255).astype(np.uint8), np.ones((2, 2, 1), dtype=np.uint8))


def sheet(tiles: list, per_row: int = 12) -> np.ndarray:
    blank = np.zeros_like(tiles[0])
    tiles = tiles + [blank] * (-len(tiles) % per_row)
    return np.concatenate([np.concatenate(tiles[i : i + per_row], axis=1) for i in range(0, len(tiles), per_row)], axis=0)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("raw", type=Path, help="pass.raw of a scan at 3600 dpi")
    parser.add_argument("--out", type=Path, help="directory for the masks and the sheet (default: next to the pass)")
    parser.add_argument("--black", default="0,0,0", help="black level to take off, red,green,blue")
    parser.add_argument("--dip", type=float, default=0.3, help="density a likely place has to be below the film around it, in every channel")
    parser.add_argument("--smooth", type=float, default=1.6, help="how uneven the film around a likely place may be, in units of the frame's grain")
    args = parser.parse_args(argv)
    out = args.out or args.raw.parent
    out.mkdir(parents=True, exist_ok=True)
    black = np.array([float(x) for x in args.black.split(",")], dtype=np.float32)
    rng = np.random.default_rng(0)
    shown = {"sure": [], "likely": []}

    with open(args.raw, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as m:
        if frames.pass_width(args.raw) != frames.WIDTH:
            print("a pass of 5184-pixel lines is needed, not a wide one", file=sys.stderr)
            return 2
        view = memoryview(m)
        samples = frames.words(view)
        try:
            if frames.dpi_of(samples) != frames.DPI:
                print("a pass at 3600 dpi is needed", file=sys.stderr)
                return 2
            windows = frames.find_windows(samples)
            data = np.frombuffer(samples, dtype="<u2").reshape(-1, frames.WIDTH, 3)
            for number, w in enumerate(windows, 1):
                picture = window(data, *w) - black
                mask, places = find(picture, args.dip, args.smooth)
                Image.fromarray(mask).save(out / f"dust-{number}.png")
                for kind in shown:
                    of_kind = [p for p in places if p["kind"] == kind]
                    if kind == "sure":
                        pick = sorted(of_kind, key=lambda p: -p["pixels"])[:10]
                    else:
                        pick = [of_kind[i] for i in rng.choice(len(of_kind), min(10, len(of_kind)), replace=False)]
                    shown[kind] += [tile(picture, p["row"], p["column"]) for p in pick]
                    print("frame %d: %-6s %5d places, %6d pixels (%.3f %% of the frame)" % (
                        number, kind, len(of_kind), int((mask == (255 if kind == "sure" else 128)).sum()),
                        100 * (mask == (255 if kind == "sure" else 128)).mean()))
                del picture
            del data
        finally:
            samples.release()
            view.release()
    tiles = shown["sure"] + [np.zeros((2 * 2 * TILE, 2 * 2 * TILE, 3), dtype=np.uint8)] * (-len(shown["sure"]) % 12) + shown["likely"]
    if tiles:
        Image.fromarray(sheet(tiles)).save(out / "dust-sheet.png")
        print(f"{out / 'dust-sheet.png'}: sure places first ({len(shown['sure'])}), then likely ones ({len(shown['likely'])})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
