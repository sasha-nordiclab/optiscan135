"""What the program learns from the frames a person exports, and the corrections it offers for another frame because of it.

Off until it is switched on in the settings, and a frame is changed by it only when the person presses Learned in Edit.
A layer over Auto (optiscan/picture/develop.py, measure_auto), which stays as it is: Auto develops the frame, and the
start offered is a small correction of it, the same settings the person has in Edit. An example is an exported frame: how
its Auto picture looked in three numbers (`tone`), what Auto measured, and the corrections it was exported with. Numbers
only, no picture; they are kept in the scans folder (FILE) and go nowhere from there, a report of a problem included.

How a start is reckoned (Model), and why no more than that: docs/editor.md, "Edit: what is learned from the exports".
- Brightness, contrast, the brightness of the tones and the master curve go by the frames whose Auto picture was like
  this one (a regression weighted by the likeness, drawn to no correction: the more like frames, the nearer to them).
- Colour, saturation and detail are one habit for all frames. They are never reckoned from what is in the picture: a
  balance taken from the subject turned warm and green strips blue and violet (until 2026-12-13).
- Every kind of correction is held to what it proves: each strip is foretold from the others, and only as much is used
  as came nearer to what the person did there than Auto did. One strip proves nothing, so nothing changes before the second.
"""

from __future__ import annotations

import json
import math
import os
import sys
import threading
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic  # noqa: E402
from optiscan.picture import chain  # noqa: E402
import jsonfile  # noqa: E402  (app/jsonfile.py)

FILE = "learned.jsonl"  # in the scans folder: an example a line, a later line of the same frame in place of the earlier
PREF = "learn"          # editor.json: true when the person switched the learning on
AUTO = 1  # of what Auto gives. Raised by hand when it changes: corrections of another Auto say nothing of this one's (tests/test_learn.py)
STRIPS = 60             # the last strips of a kind of film that are learned from: a taste changes
LINES = 4000            # lines of the file over which it is written anew without those that no longer count

CURVE_AT = (0.0, 0.25, 0.5, 0.75, 1.0)  # where a curve is read

# The corrections as one row of numbers: (name, how many, one unit of it, the most a start may have of it, by the tone).
# A unit is a step one sees; `most` keeps the start a small correction whatever the person did.
PARTS = (
    ("brightness", 1, 20.0, 25.0, True),
    ("contrast", 1, 0.3, 0.6, True),
    ("tones", 3, 10.0, 15.0, True),           # brightness of shadows, mids, highs
    ("master", 5, 0.05, 0.12, True),          # the master curve less the diagonal at CURVE_AT
    ("saturation", 1, 0.15, 0.3, False),
    ("colour", 2, 10.0, 12.0, False),         # red and blue less green
    ("tones colour", 6, 10.0, 12.0, False),   # the same in shadows, mids, highs
    ("curves", 15, 0.05, 0.08, False),        # red, green, blue
    ("sharpen", 1, 25.0, 60.0, False),
    ("grain", 1, 25.0, 60.0, False),
    ("microcontrast", 1, 25.0, 60.0, False),
)
SIZE = sum(p[1] for p in PARTS)
_AT = {}
for _name, _n, *_ in PARTS:
    _first = sum(s.stop - s.start for s in _AT.values())
    _AT[_name] = slice(_first, _first + _n)
_UNIT = np.concatenate([np.full(n, unit) for _, n, unit, _, _ in PARTS])
_MOST = np.concatenate([np.full(n, most) for _, n, _, most, _ in PARTS])
_BY_TONE = np.concatenate([np.full(n, by) for _, n, _, _, by in PARTS])

# tone(): the middle and one unit of its three numbers, over the author's frames of five strips
TONE_MIDDLE, TONE_UNIT = np.array([0.0, 0.4, 0.45]), np.array([0.15, 0.08, 0.12])
LIKE = 1.0      # how far, in those units, a frame is still like another
DRAWN = 3.0     # so many frames' worth of "no correction" every start is drawn to
ALIKE = 0.5     # how much the frames of one strip say the same (0: each counts whole, 1: a strip counts as one frame)

_lock = threading.Lock()  # the file: exports write it, the opening of a scan reads it
_models: dict = {}        # (file, film, model): (the file's time and size, Model)


# ---- a correction as numbers and back ----
def vector(settings: dict) -> np.ndarray:
    """The corrections of a frame less Auto's (chain.DEFAULTS), in units (PARTS); the turn and the place are none."""
    s = settings if isinstance(settings, chain.Clean) else chain.clean(settings)

    def pair(cmy):  # what moves a colour: red and blue less green (the same added to all three changes nothing)
        return [cmy[0] - cmy[1], cmy[2] - cmy[1]]

    def bent(name):
        table = chain.curve_table(s["curves"][name])
        return [float(table[round(x * 255)]) - round(x * 255) / 255 for x in CURVE_AT]

    v = [s["brightness"], s["contrast"] - chain.CONTRAST, *(s["ranges"][r]["brightness"] for r in chain.RANGES), *bent("master"),
         s["saturation"] - chain.SATURATION, *pair(s["cmy"]), *(c for r in chain.RANGES for c in pair(s["ranges"][r]["cmy"])),
         *(y for name in ("red", "green", "blue") for y in bent(name)), s["sharpen"], s["grain"], s["microcontrast"]]
    return np.asarray(v, dtype=np.float64) / _UNIT


def look(v: np.ndarray, grain: bool = True) -> dict:
    """The settings of `v` (vector), no more than PARTS allows and in the steps of the sliders: what is less than half a
    step is no correction. `grain`: the grain slider is on the page; without it no frame starts with a grain unseen."""
    x = np.clip(np.nan_to_num(np.asarray(v, dtype=np.float64)) * _UNIT, -_MOST, _MOST)

    def step(value, by, digits=0):
        return round(round(float(value) / by) * by, digits) + 0.0  # + 0.0: no minus zero

    def cmy(pair):
        r, b = (step(c, 0.5, 1) for c in pair)
        return chain.normalize_cmy([r, 0.0, b])

    def curve(dev):
        if np.abs(dev).max() < 0.005:
            return [[0.0, 0.0], [1.0, 1.0]]
        return [[at, round(float(min(1.0, max(0.0, at + d))), 3)] for at, d in zip(CURVE_AT, dev)]

    colours, rgb = x[_AT["tones colour"]].reshape(3, 2), x[_AT["curves"]].reshape(3, 5)
    return chain.clean({
        "brightness": step(x[_AT["brightness"]][0], 1),
        "contrast": step(chain.CONTRAST + x[_AT["contrast"]][0], 0.05, 2),
        "saturation": step(chain.SATURATION + x[_AT["saturation"]][0], 0.05, 2),
        "cmy": cmy(x[_AT["colour"]]),
        "ranges": {r: {"cmy": cmy(colours[i]), "brightness": step(x[_AT["tones"]][i], 0.5, 1)} for i, r in enumerate(chain.RANGES)},
        "curves": {"master": curve(x[_AT["master"]]), **{c: curve(rgb[i]) for i, c in enumerate(("red", "green", "blue"))}},
        "sharpen": max(0.0, step(x[_AT["sharpen"]][0], 1)),
        "grain": step(x[_AT["grain"]][0], 1) if grain else 0.0,
        "microcontrast": max(0.0, step(x[_AT["microcontrast"]][0], 1)),
    })


def corrections(settings: dict) -> dict:
    """The settings without the turn and the place in the view, which are no corrections."""
    return {k: v for k, v in chain.clean(settings).items() if k not in ("rotation", "patch")}


NONE = corrections({})  # Auto as it is


# ---- what a frame looks like ----
def tone(d: np.ndarray, numbers: dict, n: int, as_film=lambda s: s) -> list[float]:
    """Three numbers of frame `n` as Auto develops it, from its balanced density `d` (develop.density): how far Auto moved
    it against its strip, and the middle and the spread of its brightness. `as_film`: Scan.look. Some twenty thousand
    pixels are read, the same ones whether the whole density is given or sample() of the picture it is made from."""
    f = numbers["frames"][n - 1]
    y = chain.render(d, as_film(chain.clean({})), numbers["exposure"], f["black"], f["white"], f["pivot"]) @ chain.LUMA
    low, middle, high = np.percentile(y, [25, 50, 75])
    return [round(float(v), 4) for v in (f.get("shift") or 0.0, middle, high - low)]


def sample(picture: np.ndarray) -> np.ndarray:
    """Pixels spread over a picture, without a twentieth at its edges."""
    rows, cols = picture.shape[:2]
    k = max(1, min(rows, cols) // 130)
    return picture[rows // 20 : rows - rows // 20 : k, cols // 20 : cols - cols // 20 : k]


# ---- the examples ----
def chosen(scans: Path, prefs_file: str) -> bool:
    """Whether the person switched the learning on (editor.json; off when not said)."""
    return jsonfile.read(Path(scans) / prefs_file).get(PREF) is True


def example(frame: str, strip: str, film: str, model: str, tone_: list, auto: dict, settings: dict) -> dict:
    """A line of FILE. `frame`: the frame on the film, the same for every scan of it; `auto`: what Auto measured of it;
    `settings`: those it was exported with."""
    if film == "bw":  # colour corrections are put away there: kept with the frame, but not seen
        settings = {**chain.mono(chain.clean(settings)), "saturation": chain.SATURATION}
    return {"frame": frame, "strip": strip, "film": film, "model": model, "version": AUTO, "when": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "tone": tone_, "auto": auto, "settings": corrections(settings)}


def _sound(e) -> bool:
    return (isinstance(e, dict) and all(isinstance(e.get(k), str) for k in ("frame", "strip", "film", "model")) and isinstance(e.get("settings"), dict)
            and isinstance(e.get("tone"), list) and len(e["tone"]) == 3
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) for v in e["tone"]))


def _read(path: Path) -> tuple[list, int]:
    """(the examples, the latest of each frame, in the order they came; the lines of the file). Lines that are no example
    (one cut short by a crash, or written by hand) are passed over."""
    kept, lines = {}, 0
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for lines, line in enumerate(fh, 1):
                try:
                    e = json.loads(line)
                    if _sound(e):
                        e["settings"] = chain.clean(e["settings"])
                        key = (e["frame"], e["film"], e["model"])
                        kept.pop(key, None)  # the frame goes to the end: it was exported last
                        kept[key] = e
                except (ValueError, TypeError, KeyError, AttributeError, IndexError):
                    continue
    except OSError:
        return [], 0
    return list(kept.values()), lines


def read(scans: Path) -> list:
    with _lock:
        return _read(Path(scans) / FILE)[0]


def add(scans: Path, e: dict) -> None:
    """Keeps the example `e`, in place of an earlier one of the same frame."""
    path = Path(scans) / FILE
    with _lock:
        try:
            with open(path, "rb") as fh:
                fh.seek(-1, os.SEEK_END)
                broken = fh.read(1) != b"\n"  # a line cut short: the new one does not go on it
        except OSError:
            broken = False
        with open(path, "a", encoding="utf-8", newline="\n") as fh:
            fh.write(("\n" if broken else "") + json.dumps(e, separators=(",", ":")) + "\n")
        if path.stat().st_size > LINES * 400:  # looked into only when it is long
            kept, lines = _read(path)
            if lines > LINES:
                atomic.write(path, "".join(json.dumps(x, separators=(",", ":")) + "\n" for x in kept[-LINES // 2 :]))


def forget(scans: Path) -> None:
    """All the examples removed. No picture changes with it."""
    with _lock:
        atomic.remove(Path(scans) / FILE, missing_ok=True)
        _models.clear()


def told(scans: Path) -> dict:
    """What the settings window says: the frames and strips learned from."""
    now = [e for e in read(scans) if e.get("version") == AUTO]
    return {"frames": len(now), "strips": len({e["strip"] for e in now})}


# ---- the learning ----
class Model:
    """The examples of one kind of film and scanner, made ready to say what a frame could start with."""

    def __init__(self, examples: list):
        strips = list(dict.fromkeys(e["strip"] for e in reversed(examples)))[:STRIPS]  # the last ones exported from
        self.examples = [e for e in examples if e["strip"] in strips]
        self.strips = len(strips)
        self.x = np.array([(np.asarray(e["tone"], dtype=np.float64) - TONE_MIDDLE) / TONE_UNIT for e in self.examples]).reshape(-1, 3)
        self.t = np.array([vector(e["settings"]) for e in self.examples]).reshape(-1, SIZE)
        self.of = np.array([strips.index(e["strip"]) for e in self.examples], dtype=int)
        self.share = self._proved()

    def _foretold(self, at: np.ndarray, use: np.ndarray) -> np.ndarray:
        """The corrections of a frame with the tone `at` from the examples `use` (True or False for each), unproved."""
        x, t, of = self.x[use], self.t[use], self.of[use]
        out = np.zeros(SIZE)
        # one habit: the mean, drawn to none
        w = (1.0 / (1.0 + ALIKE * (np.bincount(of, minlength=self.strips) - 1.0)))[of]
        out[~_BY_TONE] = (w @ t[:, ~_BY_TONE]) / (w.sum() + DRAWN)
        # by the tone: a line through the frames like this one, not followed beyond them
        z = np.clip(at, x.min(axis=0), x.max(axis=0))
        w = np.exp(-((x - z) ** 2).mean(axis=1) / (2.0 * LIKE**2))
        w = w / (1.0 + ALIKE * np.maximum(0.0, np.bincount(of, w, minlength=self.strips) - 1.0))[of]
        a, y = np.c_[x, np.ones(len(x))], t[:, _BY_TONE]
        line = np.linalg.solve((a * w[:, None]).T @ a + DRAWN * np.eye(4), (a * w[:, None]).T @ y)
        out[_BY_TONE] = np.clip(np.r_[z, 1.0] @ line, np.minimum(y.min(axis=0), 0.0), np.maximum(y.max(axis=0), 0.0))
        return out

    def _proved(self) -> np.ndarray:
        """0..1 for every number: how much of what is foretold is used. Each strip is foretold from the others and held
        against what the person did there; what does not come nearer than Auto is not used, what does so on some
        strips and not on others is used less, and few strips count for less than many."""
        out, n = np.zeros(SIZE), self.strips
        if n < 2:
            return out
        p = np.array([self._foretold(x, self.of != of) for x, of in zip(self.x, self.of)])
        frames = np.bincount(self.of, minlength=n)
        for name in _AT:
            at = _AT[name]
            right = np.bincount(self.of, (p[:, at] * self.t[:, at]).sum(axis=1), minlength=n) / frames
            size = np.bincount(self.of, (p[:, at] ** 2).sum(axis=1), minlength=n) / frames
            mean = right.mean()
            if mean <= 1e-9:
                continue
            steady = max(0.0, 1.0 - right.var(ddof=1) / n / mean**2)
            out[at] = min(1.0, right.sum() / size.sum()) * steady * (n - 1) / n
        return out

    def start(self, tone_: list, grain: bool = True) -> dict | None:
        """The settings offered for a frame (without its turn and place); None: nothing is learned that would change it."""
        if not self.share.any():
            return None
        at = (np.asarray(tone_, dtype=np.float64) - TONE_MIDDLE) / TONE_UNIT
        s = corrections(look(self.share * self._foretold(at, np.ones(len(self.x), dtype=bool)), grain))
        return None if s == NONE else s


def model(scans: Path, film: str, scanner: str) -> Model:
    """The Model of the examples kept in `scans` for this kind of film and scanner; made once for a state of the file."""
    path = Path(scans) / FILE
    with _lock:
        try:
            about = path.stat()
            state = (about.st_mtime_ns, about.st_size)
        except OSError:
            state = None
        key = (str(path), film, scanner)
        if key not in _models or _models[key][0] != state:
            mine = [e for e in (_read(path)[0] if state else []) if (e["film"], e["model"], e.get("version")) == (film, scanner, AUTO)]
            _models[key] = (state, Model(mine))
        return _models[key][1]
