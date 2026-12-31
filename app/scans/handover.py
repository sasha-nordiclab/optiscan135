"""Frames handed to another program (NegPy's OptiScan backend) as linear negatives: 16-bit TIFF, nothing developed.

What another program gets is what a DNG "as scanned" of the editor holds (app/scans/exports.py, Exports._dng): the scanner's
samples inside the frame's window, the colours brought to the same line, the streaks and bad columns of the sensor
taken out, mirrored for the side of the film. No colour, no tone, no dust repair, no turn: the other program
develops the negative itself.

A frame of a preview (300 dpi, a pass that has not been opened as a scan) is cut straight from the plan of the preview
(Station.plan): quick, without the streak factors, for framing only.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

from app.system import jsonfile
from optiscan.core import stored, tiff
from optiscan.film import frames, meter
from optiscan.picture import negative
from optiscan.plustek import models

ROOT = Path(__file__).resolve().parents[2]
PLAN_SCALE = frames.DPI // meter.PRESCAN_DPI  # lines of a whole pass at 3600 per line of the preview (scanner.PLAN_SCALE)


def side(folder: Path) -> bool | None:
    """The side of the film of the scan in `folder` (scan.json "mirror"); None when it does not tell."""
    mirror = jsonfile.read(folder / "scan.json").get("mirror")
    return mirror if isinstance(mirror, bool) else None


def by_hand(folder: Path) -> bool:
    """Whether the scan in `folder` was made by a scanner whose holder is pushed by hand, an OpticFilm 8200i or 8300i
    (scan.json "model", models.Model.key)."""
    return jsonfile.read(folder / "scan.json").get("model") in models.BY_HAND


def last_side(scans: Path, hand: bool = False) -> bool:
    """The side of the film (scan.json "mirror") of the newest scan in `scans` that tells it: what the person chose last in the editor.
    `hand`: of the scans of an 8200i or an 8300i, else of the other scanners': the film lies the other way in each. When no
    scan tells, a film that lies emulsion down in the first and is not turned over in the second."""
    try:
        folders = sorted((d for d in scans.iterdir() if d.is_dir()), key=lambda d: d.name, reverse=True)
    except OSError:
        return hand
    for d in folders:
        found = side(d)
        if found is not None and by_hand(d) == hand and "pack" not in jsonfile.read(d / "scan.json"):  # a TIFF Pack may be another person's
            return found
    return hand


def to_words(picture: np.ndarray) -> np.ndarray:
    """A float picture of samples (negative.window) as 16-bit words."""
    return np.ascontiguousarray(np.clip(np.round(picture), 0, 65535).astype("<u2"))


def frame_of_scan(scan, number: int) -> tuple[np.ndarray, int]:
    """(rows x columns x 3 words, dpi) of the frame `number` on the film in an opened, ready app/scans/openscan.py Scan.
    KeyError when the scan holds no such frame."""
    try:
        index = scan.labels.index(number)
    except ValueError:
        raise KeyError(f"The scan {scan.dir.name} holds no frame {number}; it holds {sorted(n for n in scan.labels if n)}.") from None
    x0, x1, y0, y1 = scan.windows[index]
    picture = scan.with_pass(lambda samples, data: negative.window(data, x0, x1, y0, y1, scan.dpi, False, scan.gains))
    words = to_words(picture)
    if scan.mirror:
        words = np.ascontiguousarray(words[::-1])
    return words, frames.pitch_dpi(scan.dpi, scan.width)


def frame_of_preview(folder: Path, plan: dict, number: int) -> tuple[np.ndarray, int]:
    """(words, dpi) of the frame `number` of the preview in `folder`, cut where `plan` (Station.plan of that folder)
    puts it. KeyError when the plan has no such frame."""
    found = next((f for f in plan.get("frames", []) if f.get("number") == number), None)
    if found is None:
        raise KeyError(f"The preview {folder.name} found no frame {number}; it found {[f.get('number') for f in plan.get('frames', [])]}.")
    w0, w1, y0, y1 = found["window"]
    raw = folder / "pass.raw"
    width = frames.pass_width(raw)
    dpi = meter.PRESCAN_DPI
    data = stored.mapped(raw)
    data = data[: len(data) // (width * 3) * (width * 3)].reshape(-1, width, 3)
    x0, x1 = int(w0) // PLAN_SCALE, -(-int(w1) // PLAN_SCALE)
    words = to_words(negative.window(data, x0, min(x1, len(data) - max(frames.shift(dpi))), int(y0), int(y1), dpi, False))
    if side(folder):
        words = np.ascontiguousarray(words[::-1])
    return words, frames.pitch_dpi(dpi, width)


def tiff_bytes(words: np.ndarray, dpi: int) -> bytes:
    """The picture as an uncompressed 16-bit RGB TIFF (optiscan/core/tiff.py)."""
    height, width = words.shape[:2]
    return tiff.header(width, height, dpi) + words.astype("<u2", copy=False).tobytes()
