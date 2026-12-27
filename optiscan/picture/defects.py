"""Bad pixels of the line sensor, found from the dark and white lines of a pass.

Needs numpy; not imported by the driver. Nothing here talks to the scanner.

The sensor is a line of 5184 pixels in three colours, so a defective pixel is a whole
column of the picture along the pass. Every scan folder holds `dark-lines.bin` (lamp
off) and `white-lines.bin` (open light before the film), 128 lines each, written by the
calibration the driver does before the pass; a line is 5184 x 3 little-endian words,
the colours in the order red, green, blue.

`measure` takes the two blocks and gives, per column and colour, the mean and the noise
of each, a summary per colour (the read noise of the scanner is the median dark noise)
and the columns to leave out, each with its reason:

- "hot": the dark mean lies above the median of the neighbours (the nearest NEIGHBOURS
  columns) by more than max(HOT_SIGMAS robust sigmas of that difference, HOT_FLOOR);
- "noisy": the dark noise or the white noise is more than NOISY times the median of the
  neighbours;
- "weak": the white mean is below WEAK of the median of the neighbours (dust on the
  sensor or a dead pixel).

What the recordings show: the white lines are dark (about 20 counts) in the first 32
columns, which lie outside the lit area, and the neighbours of a lit column there are
unlit; the unlit columns are left out of every test and of the statistics, and the lit
level is held across them when the neighbours' median is taken. The lit level also
slopes (39700 at column 200, 48000 at 3000), which a median of neighbours follows.

`repair` draws the columns that are left out from their good neighbours. The editor
does that through optiscan/picture/stripes.py (`apply`), which already draws NaN
factors straight between the nearest good columns; `gains_for` makes those NaNs.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import numpy as np

from optiscan.core import atomic
from optiscan.plustek import models
from optiscan.plustek.chip import session

WIDTH = session.LINE_PIXELS
CHANNELS = ("red", "green", "blue")
NEIGHBOURS = 51
HOT_SIGMAS, HOT_FLOOR = 8.0, 6.0   # robust sigmas of the difference, counts
NOISY = 3.0
WEAK = 0.75
UNLIT = 0.5                        # a column whose white level is below this share of the median is outside the lit area


def lines(block, width: int = WIDTH) -> np.ndarray:
    """bytes or an array -> float64 (lines, width, 3)."""
    if isinstance(block, (bytes, bytearray, memoryview)):
        block = np.frombuffer(block, dtype="<u2")
    a = np.asarray(block)
    if a.ndim == 1:
        a = a[: a.size // (width * 3) * (width * 3)].reshape(-1, width, 3)
    return a.astype(np.float64)


def local_median(v: np.ndarray, reach: int = NEIGHBOURS) -> np.ndarray:
    """Median of the `reach` columns around each column (the column itself included); v: (width, 3); the ends held."""
    half = reach // 2
    pad = np.pad(v, [(half, half), (0, 0)], mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(pad, reach, axis=0)  # (width, 3, reach)
    return np.median(windows, axis=-1)


def _robust_sigma(x: np.ndarray) -> float:
    return float(1.4826 * np.median(np.abs(x - np.median(x))))


def measure(dark, white, width: int = WIDTH) -> dict:
    d, w = lines(dark, width), lines(white, width)
    if d.shape[0] < 2 or w.shape[0] < 2 or d.shape[1] != width or w.shape[1] != width:
        raise ValueError("need at least two dark and two white lines of the full width")
    dm, ds = d.mean(axis=0), d.std(axis=0, ddof=1)
    wm, ws = w.mean(axis=0), w.std(axis=0, ddof=1)
    level = wm.mean(axis=1)
    lit = level >= UNLIT * np.median(level)
    first, last = int(np.argmax(lit)), int(len(lit) - 1 - np.argmax(lit[::-1]))
    lit[:] = False
    lit[first : last + 1] = True  # one run: a dead pixel in the middle is a bad column, not an unlit one

    def held(v):  # the lit level held across the unlit ends, for the medians of the neighbours
        out = v.copy()
        out[:first], out[last + 1 :] = v[first], v[last]
        return out

    bad: dict[tuple, list] = {}

    def flag(c: int, mask: np.ndarray, why: str) -> None:
        for x in np.flatnonzero(mask & lit):
            bad.setdefault((int(x), c), []).append(why)

    for c in range(3):
        diff = dm[:, c] - local_median(held(dm))[:, c]
        sigma = _robust_sigma(diff[lit])
        flag(c, diff > max(HOT_SIGMAS * sigma, HOT_FLOOR), "hot")
        flag(c, (ds[:, c] > NOISY * local_median(held(ds))[:, c]) | (ws[:, c] > NOISY * local_median(held(ws))[:, c]), "noisy")
        flag(c, wm[:, c] < WEAK * local_median(held(wm))[:, c], "weak")

    summary = {}
    for c, name in enumerate(CHANNELS):
        sig, noise = float(np.median(wm[lit, c] - dm[lit, c])), float(np.median(ws[lit, c]))
        summary[name] = {"dark": round(float(np.median(dm[lit, c])), 1), "dark_noise": round(float(np.median(ds[lit, c])), 2),
                         "white": round(float(np.median(wm[lit, c])), 1), "white_noise": round(noise, 2),
                         "snr": round(sig / noise, 1) if noise else None}
    columns = [{"x": x, "channel": CHANNELS[c], "reasons": why} for (x, c), why in sorted(bad.items())]
    return {"width": width, "lit": [first, last], "dark_lines": int(d.shape[0]), "white_lines": int(w.shape[0]),
            "summary": summary, "columns": columns,
            "per_column": {"dark": dm, "dark_noise": ds, "white": wm, "white_noise": ws}}


def by_channel(columns: list, width: int = WIDTH) -> list[list[int]]:
    """The bad columns of a result (or of a stored file) as a list of column indices for each colour."""
    out: list[list[int]] = [[], [], []]
    for item in columns:
        if 0 <= item["x"] < width:
            out[CHANNELS.index(item["channel"])].append(int(item["x"]))
    return out


def repair(samples: np.ndarray, columns) -> np.ndarray:
    """`samples` (lines, width, 3) with each bad column of a colour replaced by the straight line between the nearest
    good columns of that colour on either side (a run of bad columns is drawn across; at an end the nearest good one is
    held). `columns`: for each colour a list of column indices. A copy; with nothing to repair, `samples` itself."""
    if not any(len(c) for c in columns):
        return samples
    out = samples.astype(np.float32 if samples.dtype.kind != "f" else samples.dtype, copy=True)
    width = samples.shape[1]
    index = np.arange(width)
    for c, cols in enumerate(columns):
        cols = sorted({int(x) for x in cols if 0 <= x < width})
        if not cols:
            continue
        good = np.ones(width, dtype=bool)
        good[cols] = False
        if not good.any():
            continue
        ok = index[good]
        bad = np.array(cols)
        after = np.clip(np.searchsorted(ok, bad), 1, len(ok) - 1) if len(ok) > 1 else np.zeros(len(bad), dtype=int)
        lo, hi = ok[np.maximum(after - 1, 0)], ok[after]
        t = np.clip((bad - lo) / np.maximum(hi - lo, 1), 0.0, 1.0)
        out[:, bad, c] = samples[:, lo, c] * (1 - t) + samples[:, hi, c] * t
    return out if samples.dtype.kind == "f" else np.rint(out).astype(samples.dtype)


def gains_for(columns, width: int, gains: np.ndarray | None = None) -> np.ndarray:
    """A stripes.gains-style array (width x 3) with NaN at every bad column of each colour: stripes.apply then draws those
    columns from their neighbours. `gains` (the streak factors of the pass) is kept elsewhere."""
    out = np.ones((width, 3), dtype=np.float32) if gains is None else np.array(gains, dtype=np.float32, copy=True)
    for c, cols in enumerate(columns):
        for x in cols:
            if 0 <= x < width:
                out[x, c] = np.nan
    return out


def model_of(doc: dict) -> str:
    """The key of the model whose sensor a calibration describes: as it says, else by the USB id of its scanner; one
    stored before 2026-12-22 without either is a 135's, the only scanner there was a calibration of."""
    if doc.get("model") in models.KEYS.values():
        return doc["model"]
    try:
        return models.KEYS[int(str((doc.get("scanner") or {}).get("id", "")).split(":")[1], 16)]
    except (AttributeError, IndexError, KeyError, ValueError):
        return models.OF135.key


def save(path, result: dict, scanner: dict | None = None, source: str | None = None, model: str | None = None) -> dict:
    """Writes the calibration as JSON (without the per-column arrays) and returns what was written. `model`: the key of
    the model it is of (models.Model.key), by `scanner` where it is not given."""
    doc = {"date": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": model or model_of({"scanner": scanner}), "scanner": scanner or {},
           "source": source, "width": result["width"],
           "lit": result["lit"], "dark_lines": result["dark_lines"], "white_lines": result["white_lines"],
           "summary": result["summary"], "columns": result["columns"]}
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1))
    atomic.replace(tmp, path)
    return doc


def load(path) -> dict | None:
    """The stored calibration, or None when there is none or it cannot be read."""
    try:
        doc = json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) and isinstance(doc.get("columns"), list) and "width" in doc else None
