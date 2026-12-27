"""pass.raw from the sensor.raw of a pass at sensor speed 1 (optiscan/plustek/sequences/widescan.py).

Nothing here talks to the scanner. Two things are done, in this order of
thought though in one go:

- what the chip's shading table does in the vendor's scan, with the same
  arithmetic (optiscan/plustek/chip/shading.py): every sample less its dark level, times the
  level asked for open light over the open light it gave. The levels come from
  the lines taken without the motor before the pass;
- the two rows of the sensor are brought to the same line. The pixels with an
  even number (0, 2, ...; the vendor's mode reads the odd ones) look at the
  film two lines of 3600 per inch earlier than their neighbours
  (docs/protocol.md, "A pass at sensor speed 1 on the scanner"), so line y of
  pass.raw has them from line y - 2 of sensor.raw (y - 4 at 7200 lines per
  inch). The first lines, which have no such line, take them from line 0.

pass.raw has as many lines as sensor.raw, each of 10368 pixels, and pass.json
beside it says so (optiscan/film/frames.py reads it).

`average` (the normal scan; without it the "ultra resolution" scan): after
that, every aligned pair of pixels (2i, 2i+1) becomes one, the rounded mean of
the two corrected values taken as floats, before they are clipped to 0..65535
(clipping first would bias the mean up wherever a noisy dark pixel goes below
zero). Lines of 5184 pixels, pass.json says "averaged": true and the
row_distance used. The key of `exposure` in sensor.json "by_exposure" is found
by number: 2, 2.0 and "2" are the same key.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from optiscan.core import atomic, stored
from optiscan.plustek.chip import shading

from .threads import in_order

GAIN_MOST = 0xFFFF / shading.UNITY_GAIN  # the most an entry of the chip's table can hold
ROW_LINES = 2  # lines of 3600 per inch between the two rows of the sensor
CHUNK = 256


def file_name(block: str) -> str:
    """The file optiscan/plustek/driver.py keeps a block of calibration lines in."""
    return block.replace(",", "").replace(" ", "-") + ".bin"


def lines_of(data, pixels: int) -> np.ndarray:
    a = np.frombuffer(data, dtype="<u2") if isinstance(data, (bytes, bytearray)) else np.asarray(data)
    return a[: len(a) // (pixels * 3) * pixels * 3].reshape(-1, pixels, 3)


def level(block: np.ndarray) -> np.ndarray:
    """Level of every sample over still lines: the eighth largest and the
    eighth smallest of its values dropped, as the vendor's 16 of 128."""
    trim = len(block) // 8
    return np.sort(block, axis=0)[trim : len(block) - trim].mean(axis=0)


def table(dark_white: np.ndarray, white: np.ndarray, targets) -> np.ndarray:
    """Gain per sample: `targets` (counts per channel) over the open light
    less its dark level; limited as an entry of the chip's table is."""
    light = white - dark_white
    gain = np.asarray(targets, dtype=np.float64) / np.maximum(light, 1.0)
    return np.minimum(np.where(light > 0, gain, GAIN_MOST), GAIN_MOST).astype(np.float32)


def row_distance(dpi: int) -> int:
    return ROW_LINES * dpi // 3600


def picked(sensor: np.ndarray, index: np.ndarray, dark, gain, distance: int, average: bool = False) -> np.ndarray:
    """The lines `index` (any, in any order) of pass.raw from the lines of the sensor, as `corrected` makes them.
    `dark` and `gain` None: no levels are known yet (a pass under way shown before its still lines are on the disk);
    the samples are then as the sensor gave them, the rows brought together all the same."""
    index = np.asarray(index)
    block = sensor[index].astype(np.float32)
    block[:, 0::2] = sensor[np.clip(index - distance, 0, len(sensor) - 1), 0::2]
    if dark is not None:
        block = (block - dark) * gain
    if average:
        block = (block[:, 0::2] + block[:, 1::2]) / 2
    return np.clip(np.rint(block), 0, 65535).astype("<u2")


def corrected(sensor: np.ndarray, y0: int, y1: int, dark: np.ndarray, gain: np.ndarray, distance: int,
              average: bool = False) -> np.ndarray:
    """Lines y0..y1 of pass.raw from the lines of the sensor; `average`: the
    pixel pairs (2i, 2i+1) averaged into one, as floats before the clip.
    `distance` below zero: a pass that ran backwards, in which the other row is the early one."""
    return picked(sensor, np.arange(y0, y1), dark, gain, distance, average)


def exposure_key(by_exposure: dict, exposure) -> str:
    """The key of `by_exposure` for `exposure` (keys are str(n) of what
    optiscan/plustek/sequences/widescan.py info() was given: "2", "2.8", perhaps "2.0")."""
    want = float(exposure)
    for key in by_exposure:
        if float(key) == want:
            return key
    raise KeyError(f"no dark lines for exposure {exposure:g}; there are {', '.join(by_exposure)}")


def between(by_exposure: dict, exposure: float) -> tuple:
    """For an exposure no dark lines were taken at: ((key, weight), (key, weight)) of the two exposures that have
    them and lie nearest around it (or, outside them all, the two nearest), and the targets of the table. The dark
    level of the sensor grows in a straight line with the exposure: the dark lines at 2.9 and 4.9 lie on the line
    through those at 1 and 10.8 to 0.5 counts in the mean and to the noise of the lines themselves pixel by pixel
    (measured 2026-12-12 on the lines of one scan; docs/protocol.md, "A strip without idle moves")."""
    known = sorted(by_exposure, key=float)
    if len(known) < 2:
        raise KeyError(f"no dark lines for exposure {exposure:g}; there are {', '.join(by_exposure)}")
    below = [k for k in known if float(k) <= exposure]
    above = [k for k in known if float(k) >= exposure]
    lo, hi = (below[-1], above[0]) if below and above else (known[0], known[1]) if not below else (known[-2], known[-1])
    w = (exposure - float(lo)) / (float(hi) - float(lo))
    unit = by_exposure[known[0]]
    targets = [v * float(known[0]) / exposure for v in unit["targets"]]
    return ((lo, 1 - w), (hi, w)), targets


def levels(directory: Path, exposure: float | None = None) -> tuple:
    """(dark, gain, info): the dark level and the gain of every sample of a line for a pass at `exposure` (None: the
    run's own), from the sensor.json and the still lines in `directory`; `info` is sensor.json with the entries of that
    exposure at the top. An `exposure` the run took no dark lines at gets them from the two it has (`between`)."""
    directory = Path(directory)
    info = json.loads((directory / "sensor.json").read_text())
    pixels = info["line_pixels"]

    def still(name: str) -> np.ndarray:
        return level(lines_of((directory / file_name(name)).read_bytes(), pixels))

    mixed = None
    if exposure is not None:
        try:
            info.update(info["by_exposure"][exposure_key(info["by_exposure"], exposure)])
        except KeyError:
            mixed, info["targets"] = between(info["by_exposure"], float(exposure))
    if mixed:
        dark = sum(w * still(info["by_exposure"][k]["dark"]) for k, w in mixed).astype(np.float32)
    else:
        dark = still(info["dark"]).astype(np.float32)
    return dark, table(still(info["dark_white"]), still(info["white"]), info["targets"]), info


def develop(directory: Path, report=print, sensor: str = "sensor.raw", out: str = "pass.raw",
            exposure: float | None = None, average: bool = False, reverse: bool = False, dpi: int | None = None) -> Path:
    """Write pass.raw and pass.json into `directory` from its sensor.raw,
    sensor.json and the still lines; returns the path of pass.raw. For a pass
    of a scan frame by frame: its file `sensor`, the file to write, `out`
    (with its .json beside it) and its `exposure`. `average`: lines of half the
    pixels, the two rows averaged (see above). `reverse`: the pass ran backwards (a frame's pass there and back): the
    film met the rows in the other order, so the row that is taken from earlier lines forwards is taken from later
    ones. Worked out; backward passes at sensor speed 1 have run (2026-12-12 and 13), their rows were not checked. `dpi`: of this pass, when
    it is not the run's (the preview at 300 inside a run of 3600: the rows are then less than a line apart and
    nothing is moved). An `exposure` the run took no dark lines at gets them from the two it has (`between`)."""
    directory = Path(directory)
    dark, gain, info = levels(directory, exposure)
    pixels = info["line_pixels"]
    sensor = lines_of(stored.mapped(directory / sensor), pixels)
    info["dpi"] = dpi or info["dpi"]
    distance = row_distance(info["dpi"]) * (-1 if reverse else 1)
    path = directory / out
    with atomic.writing(path) as f:  # whole or not at all: a pass whose rows were half joined is not taken for one that is done
        for block in in_order(lambda y0: corrected(sensor, y0, min(y0 + CHUNK, len(sensor)), dark, gain, distance, average),
                              range(0, len(sensor), CHUNK)):
            f.write(block)
    path.with_suffix(".json").write_text(json.dumps(
        {"line_pixels": pixels // 2 if average else pixels, "dpi": info["dpi"], "lines": len(sensor),
         "row_distance": distance, **({"averaged": True} if average else {}), **({"reverse": True} if reverse else {})}, indent=1))
    report(f"{path}: {len(sensor)} lines of {pixels // 2 if average else pixels} pixels, the rows {abs(distance)} lines apart "
           + ("brought together and averaged" if average else "brought together"))
    return path


def halve(path: Path, width: int, lines: int | None = None) -> int:
    """The pass `path` (lines of `width` pixels) in place at half the lines: each pair of lines (2i, 2i+1) averaged
    into one, as floats before the rounding; a last odd line stands alone. Padded with black up to `lines` when given
    (a whole pass of 36219 lines gives 18110, the lines of a whole pass at 1800 dpi). The .json beside it, if any, is
    told the new dpi and lines. The "half resolution" scan: the normal scan with twice the averaging along, and the
    editor's export of a pass at 1800 dpi averages the pixel pairs across too. Returns the lines written."""
    path = Path(path)
    src = stored.mapped(path)
    src = src[: len(src) // (width * 3) * width * 3].reshape(-1, width, 3)
    n = 0
    with atomic.writing(path) as f:
        for y0 in range(0, len(src), 2 * CHUNK):
            block = src[y0 : y0 + 2 * CHUNK].astype(np.float32)
            if len(block) % 2:
                block = np.concatenate([block, block[-1:]])
            out = np.clip(np.rint((block[0::2] + block[1::2]) / 2), 0, 65535).astype("<u2")
            f.write(out.tobytes())
            n += len(out)
        if lines is not None and lines > n:
            f.write(bytes((lines - n) * width * 6))
            n = lines
        del src  # Windows does not rename over a file that is still mapped
    side = path.with_suffix(".json")
    if side.exists():
        about = json.loads(side.read_text())
        about.update({"dpi": about.get("dpi", 3600) // 2, "lines": n, "halved": True})
        side.write_text(json.dumps(about, indent=1))
    return n

