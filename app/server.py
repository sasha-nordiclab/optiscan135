"""The editing screen of the film scanner application.

    python3 app/server.py [<scan dir>] [--mirror] [--port 8135] [--simulate PASS_RAW]

Serves 127.0.0.1 only. Scans live in scanner.SCANS (~/Documents/OptiScan, or OPTISCAN_SCANS, or --scans). Needs numpy and Pillow (the system python3 has them).
Opens pass.raw of the scan, cuts the frames as tools/positive.py does, and
serves them as balanced densities for the WebGL page in app/static. Writes
full-size frames on request (POST /api/export; GET says how far a running one
is), with the dust marked in them repaired (app/dust.py).

The scanner is driven from the page through app/scanner.py. Nothing opens USB
until the person presses Connect (the driver is made then), and every other
button sends exactly what its name says. --simulate PASS_RAW replaces the
scanner with a simulation that replays that stored pass: no USB at all."""

from __future__ import annotations

import argparse
import hashlib
import io
import json
import mmap
import os
import sys
import re
import shutil
import subprocess
import threading
import time
import traceback
import zlib
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from optiscan import dng, framefind, frames, session  # noqa: E402
from optiscan.picture import chain, colour, crop, defects, detail, develop, fill, infrared, negative, noise, sharpness, stripes  # noqa: E402
import dust  # noqa: E402  (app/dust.py)
import orient  # noqa: E402  (app/orient.py)
import scanner  # noqa: E402  (app/scanner.py)
import desktop  # noqa: E402  (app/desktop.py)
import support  # noqa: E402  (app/support.py)
import handover  # noqa: E402  (app/handover.py)

STATIC = Path(__file__).resolve().parent / "static"
STRIP_PIXELS = 43  # every 43rd pixel of the sensor: 120 wide
BACKGROUND = True  # work done ahead in a thread once a scan is open (Scan._warm); the tests switch it off
AUTO_TURN = True  # frames nobody has turned are put upright when a scan is opened (Scan.turn_new); the tests switch it off
TURNS_FILE = "turns.json"  # in the scan's folder: who turned each frame last, "auto" or "hand"
SKY, SKY_SHARE, SKY_MORE = 0.85, 0.5, 0.4  # the upright guess: sky is above this share of the brightest; a side is the top when this share of it is sky, and this much more than of the side across
TABLE_FINER = 4    # the picture of the pass on the cutting table: this many times finer than the strip
FINE_SIDE = 2048   # pixels a side of a full-size part of the density sent to the page
CACHE_VERSION = 7  # of the cached previews, strip and meta: 3 = streaks of the sensor taken out, the numbers of the strip kept in the meta; 4 = the width of the lines in the meta; 5 = a scan of some frames takes the numbers of its whole film; 6 = the numbers measured alike at any resolution (negative.inner, strip_numbers), without the lines of no pass, every scan of a preview takes its numbers
HOLDER = 0.15      # the grey of the holder in the strip, encoded
SCANS = scanner.SCANS  # where the passes live; tests point it elsewhere
TYPES = {".html": "text/html", ".js": "text/javascript", ".css": "text/css", ".svg": "image/svg+xml"}


def jpeg(rgb: np.ndarray, quality: int = 85) -> bytes:
    out = io.BytesIO()
    Image.fromarray(chain.to_bytes(rgb)).save(out, "JPEG", quality=quality)
    return out.getvalue()


PREVIEW = 720  # the longest side of the export preview
# OptiSave: a TIFF no larger than the detail of its frame needs. The frame's own sharpness (optiscan/picture/sharpness.py)
# says up to which pitch the scanner gave detail; the file keeps that with a margin and no less than a share of the size.
OPTISAVE_MARGIN = 1.15  # pixels per inch written for each one the sharper axis of the frame holds
OPTISAVE_LEAST = 0.25  # never smaller than this share of the full size
OPTISAVE_WORTH = 0.9  # a reduction to more than this is not made: it saves little and resamples the picture


def export_options(source: dict) -> dict:
    """The options of an export or of its preview, from a JSON body or a query (strings): format, border, fit, margin,
    margin_colour, with the defaults of an export that asks for nothing. ValueError says what is wrong."""
    fmt, border = source.get("format", "tiff"), source.get("border", "white")
    fit, colour_ = source.get("fit"), source.get("margin_colour", "white")
    if fmt not in ("tiff", "tiff-prophoto", "jpeg", "instagram", "dng") or border not in ("white", "black", "crop"):
        raise ValueError("format: tiff, tiff-prophoto, jpeg, instagram or dng; border: white, black or crop")
    if fit in ("", None):
        fit = None
    elif fit not in ("crop", "pad", "none"):
        raise ValueError("fit: crop, pad or none")
    if colour_ not in ("white", "black"):
        raise ValueError("margin_colour: white or black")
    try:
        margin = source.get("margin", 0)
        margin = 0.0 if margin in ("", None) else float(margin)
        if isinstance(source.get("margin"), bool) or not 0 <= margin <= 20:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("margin: a number from 0 to 20 (percent of the picture's shorter side)") from None
    optisave = source.get("optisave") in (True, "1", "true") and fmt in ("tiff", "tiff-prophoto")
    return {"format": fmt, "border": border, "fit": fit, "margin": margin, "margin_colour": colour_, "optisave": optisave}


BODY_LIMIT = 1 << 20  # largest JSON body a request may carry
MARKS_LIMIT = 32 << 20  # and the one with the dust marks of a frame (PUT /api/dust/marks/N): every point of every stroke


def qint(query: dict, key: str, default: int | None, lo: int, hi: int) -> int:
    """An integer query value, clamped to lo..hi; a ValueError that names the key when it is not a number."""
    if key not in query and default is not None:
        return default
    try:
        return min(hi, max(lo, int(query[key])))
    except (KeyError, ValueError):
        raise ValueError(f"bad or missing '{key}': a whole number is wanted") from None


def qfloat(query: dict, key: str, default: float | None) -> float:
    """A number from the query; a ValueError that names the key when it is not one."""
    if key not in query and default is not None:
        return default
    try:
        v = float(query[key])
    except (KeyError, ValueError):
        raise ValueError(f"bad or missing '{key}': a number is wanted") from None
    if v != v or v in (float("inf"), float("-inf")):
        raise ValueError(f"bad '{key}': a finite number is wanted")
    return v


PREFS_FILE = scanner.PREFS_FILE  # "editor.json" in SCANS: the person's choices in the page
SETTINGS_FILE: Path | None = None  # where the scans folder the person chose is kept (the Mac app sets it); None: not kept
DEFAULT_SCANS: Path | None = None  # the scans folder when none was chosen (the Mac app's), for "Default"
PREFS_LIMIT = 65536
CUT_FILE = "cut.json"   # the frame windows the person set, beside pass.raw: {"windows": [[x0, x1, y0, y1], ...]} (frames.find_windows' tuples)
MAX_FRAMES = 40
MOST_TRIM = 10          # per cent a side: the most Auto crop takes off on top of what it finds


def measure_binning(dpi: int) -> int:
    """Pixels each way averaged in the pictures a strip's numbers are measured on: 3 for a pass at 3600 dpi or more (the
    previews: 1200 per inch, 2400 for a wide pass), none below, so that a 300 dpi preview is measured at 300 dpi and not
    at 100 (binning takes the ends off the tones: a frame at 100 dpi had a white 0.08 below its own at 1200)."""
    return 3 if dpi >= frames.DPI else 1


FILMS = ("colour", "bw", "positive")  # what the film is: a colour negative, a black and white negative, a positive (a slide, E6)


def strip_numbers(data, windows, dpi: int, mirror: bool, gains, previews=None, strip: dict | None = None, positive: bool = False) -> dict:
    """develop.measure of the frames in `windows` of a pass, on pictures binned by measure_binning: the one way the
    numbers of a strip are measured, for a scan's own numbers and for the numbers a scan takes from its preview.
    `previews`: the scan's previews (binned 3, in the order of `windows`), used when the binning is the same; `strip`
    and `positive` as develop.measure takes them."""
    k = measure_binning(dpi)
    if previews is not None and k == 3:
        return develop.measure(previews, strip, positive, auto=True)
    return develop.measure((negative.binned(negative.window(data, *w, dpi, mirror, gains), k) for w in windows), strip, positive, auto=True)


def scanned(data, windows) -> list:
    """Of `windows` those the pass has lines for. A scan frame by frame holds the lines of its frames and zeros between
    them (app/scanner.py, join_frames), while frames.find_windows names every window of the holder: the frames that were
    not scanned are no frames of this scan. All of them when none has lines (nothing is known then)."""
    def has(w) -> bool:
        lo, hi = max(0, w[0]), min(w[1], data.shape[0])
        rows = data[lo + (hi - lo) // 4 : hi - (hi - lo) // 4 : max(1, (hi - lo) // 64), ::97]
        return bool(rows.size) and float((rows != 0).any(axis=(1, 2)).mean()) > 0.5
    kept = [w for w in windows if has(w)]
    return kept or list(windows)


def found_windows(samples, data, dpi: int, width: int, holder: str = "auto", positive: bool = False) -> tuple:
    """(windows, about): the frames of a pass found by the picture (framefind.frame_windows: the six windows of
    frames.find_windows with the strip holder, as before; the frames as found with another holder; frames.find_windows
    where nothing is found), those the pass has lines for (`scanned`). `about` is framefind's, its "frames" (start,
    end, confidence) for the windows kept, with "count" and "label" (what the page shows: "Strip holder · 6 frames")."""
    found, about = framefind.frame_windows(samples, dpi, width, holder, not positive)
    windows = scanned(data, found)
    marks = about.get("frames") or []
    kept = [marks[found.index(w)] if w in found and found.index(w) < len(marks) else None for w in windows]
    return windows, {**about, "frames": kept, "count": len(windows), "label": framefind.describe(about, len(windows))}


def validate_windows(windows, lines: int, width: int, dpi: int) -> list[tuple[int, int, int, int]]:
    """The windows (first line, line after the last, first pixel, pixel after the last; the units of frames.find_windows) as
    a list of int tuples, or ValueError saying what is wrong: inside the pass, a sane size, sorted along the pass, no overlap."""
    if not isinstance(windows, list) or not windows:
        raise ValueError("windows must be a list of [x0, x1, y0, y1]")
    if len(windows) > MAX_FRAMES:
        raise ValueError(f"at most {MAX_FRAMES} frames")
    out = []
    for i, w in enumerate(windows, 1):
        if not (isinstance(w, (list, tuple)) and len(w) == 4 and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in w)):
            raise ValueError(f"frame {i}: need four numbers [x0, x1, y0, y1]")
        out.append(tuple(int(round(v)) for v in w))
    least_along, least_across = max(1, dpi // 10), 100 * max(1, width // frames.WIDTH)
    for i, (x0, x1, y0, y1) in enumerate(out, 1):
        if x0 < 0 or x1 > lines or y0 < 0 or y1 > width:
            raise ValueError(f"frame {i} lies outside the pass ({lines} lines of {width} pixels)")
        if x1 - x0 < least_along or y1 - y0 < least_across:
            raise ValueError(f"frame {i} is too small (at least {least_along} lines by {least_across} pixels)")
    for i in range(1, len(out)):
        if out[i][0] < out[i - 1][1]:
            raise ValueError(f"frames {i} and {i + 1} overlap along the pass or are not in order")
    return out


CROP_MOST = 2048  # output pixels a side of one raw crop
CROP_STEPS = (1, 2, 4, 8)


def crop_window(line: int, pixel: int, lines: int, pixels: int, step: int, have: int, width: int) -> tuple | None:
    """(line, pixel, lines, pixels) of a raw crop clamped to a pass of `have` lines and `width` columns; None when nothing of it is
    inside. ValueError (a bad request) for a step that is not one of CROP_STEPS or for more than CROP_MOST output pixels a side."""
    if step not in CROP_STEPS:
        raise ValueError(f"step must be one of {', '.join(map(str, CROP_STEPS))}")
    if lines < 1 or pixels < 1:
        raise ValueError("lines and pixels must be at least 1")
    lo, hi = max(0, line), min(have, line + lines)
    left, right = max(0, pixel), min(width, pixel + pixels)
    if hi <= lo or right <= left:
        return None
    lines, pixels = hi - lo, right - left
    if -(-lines // step) > CROP_MOST or -(-pixels // step) > CROP_MOST:
        raise ValueError(f"a crop is at most {CROP_MOST} x {CROP_MOST} output pixels: take a larger step or less")
    return lo, left, lines, pixels


def colours_aligned(rows: np.ndarray, lag: tuple, step: int, count: int) -> np.ndarray:
    """The first `count` of `rows` (lines `step` apart, as the sensor read them) with each colour taken from its own line,
    `lag[c]` lines later (frames.shift), as the finished frames have it; a colour whose line is not read yet takes the last
    line there is, so only the lines at the front of a pass under way keep a fringe."""
    index = np.arange(count)
    return np.stack([rows[np.minimum(index + round(lag[c] / step), len(rows) - 1), :, c] for c in range(3)], axis=-1)


def film_numbers(windows: list, listed) -> list[int]:
    """The number on the film of the frame in each of `windows` (x0, x1, y0, y1 of the pass), from the frames scan.json
    lists (`listed`): a scan made frame by frame has frames 2, 3 and 5 of the holder where its windows are 1, 2, 3.
    An entry with a "window" names the window that overlaps it along the pass by more than half; without windows, the
    numbers in order when there are as many. A window no entry names gets the lowest number not taken."""
    listed = [f for f in listed if isinstance(f, dict)] if isinstance(listed, list) else []
    num = lambda f: f.get("number") if isinstance(f.get("number"), int) and not isinstance(f.get("number"), bool) and f.get("number") > 0 else None  # noqa: E731
    placed = [(num(f), f["window"]) for f in listed if num(f) and isinstance(f.get("window"), list) and len(f["window"]) == 4]
    if placed:
        out = []
        for w in windows:
            best, most = None, 0
            for n, k in placed:
                o = min(w[1], k[1]) - max(w[0], k[0])
                if o > most and o > 0.5 * min(w[1] - w[0], k[1] - k[0]) and n not in out:
                    best, most = n, o
            out.append(best)
    elif len(listed) == len(windows) and all(num(f) for f in listed) and len({num(f) for f in listed}) == len(listed):
        out = [num(f) for f in listed]
    else:
        out = [None] * len(windows)
    taken = {n for n in out if n}
    free = (n for n in range(1, 10 ** 6) if n not in taken)
    return [n if n else next(free) for n in out]


LOOKS = ("mac", "contrast")  # app/static/look.css


def look_chosen() -> str:
    """The look of the page the person chose in the settings (editor.json, "look"); "mac" when not said."""
    try:
        look = json.loads((SCANS / PREFS_FILE).read_text()).get("look")
    except (OSError, ValueError, AttributeError):
        look = None
    return look if look in LOOKS else LOOKS[0]


def infrared_offer(model: str | None, scan) -> dict:
    """What the settings show of infrared (scanner.infrared_choice): "offered" when the connected scanner has the
    infrared light (the OpticFilm 135i) or the open scan has an infrared picture; never for an OpticFilm 135 alone."""
    choice = scanner.infrared_choice(SCANS, model or "")
    has = scan is not None and infrared.stored(scan.dir, scan.width, scan.pass_lines() if (scan.dir / "pass.raw").exists() else 0) is not None
    return scanner.infrared_choice(SCANS) if has else choice  # with such a scan open the choice is told whatever is connected


def auto_turn_chosen() -> bool:
    """Whether the person left "Turn frames upright" on in the settings (editor.json, "autoturn"; on when not said)."""
    try:
        return json.loads((SCANS / PREFS_FILE).read_text()).get("autoturn") is not False
    except (OSError, ValueError, AttributeError):
        return True


OPEN_MEMORY = 2 << 30  # bytes the frames of a scan being opened may take on the threads together (workers)


def workers(each: float) -> int:
    """Threads for work that takes `each` bytes a frame while a scan is opened: 4 at most (beyond that nothing was gained,
    and the page needs a core), fewer when the frames are large (a wide pass: a window of it is 850 MB in float)."""
    return int(max(1, min(4, os.cpu_count() or 2, OPEN_MEMORY // max(1.0, each))))


def keep_file(path: Path, write) -> None:
    """write(open file) into `path` through a file of its own beside it, renamed when it is whole: a cache file is there
    or it is not, never half of one (it is written in a thread while the scan is already shown, and another opening
    of the scan may read the folder meanwhile)."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
    try:
        with open(tmp, "wb") as fh:
            write(fh)
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def film_head(pictures, strip: dict | None, positive: bool, each=map) -> dict | None:
    """What develop.measure(pictures, strip, positive, auto=True) says of the film as a whole, with no frame in it yet
    ("frames": []): given back to develop.measure as `strip` with one picture, it gives that frame's own numbers, the
    same ones, so the frames can be measured one by one and on threads, and the first is shown before the last is
    made. None when the film's numbers cannot be had apart from its frames here (a positive measured on its own
    pictures): all at once then. `each`: map, or a pool's.
    The numbers of a negative measured on its own pictures are develop.measure_auto's first half, step for step
    (tests/test_open_speed.py holds the two together)."""
    if positive:
        return develop.measure([], strip, True, auto=True) if strip else None
    if strip and strip.get("auto"):
        return develop.measure([], strip, False, auto=True)
    pics = list(each(negative.film_only, pictures))
    low, high = negative.levels(pics)
    low = np.minimum(low, np.asarray(high) / 2.0)
    out = {"auto": True, "low": np.asarray(low).tolist(), "high": np.asarray(high).tolist(), "balance": develop.film_balance(low, high).tolist()}
    as_read = list(each(lambda p: develop.as_picture(develop.auto_density(p, out)), pics))
    out["exposure"] = float(negative.look(as_read, develop._LOW, develop._HIGH, chain.RANGE, develop.AUTO_MIDDLE, False, None, False)[1])
    out["frames"] = []
    return out


class Dropped(Exception):
    """The scan being opened was replaced by another (a newer cut): nobody waits for the rest of it."""


class Superseded(Exception):
    """A newer request of the same kind came while this picture was rendered: nobody waits for it."""


CROPS_KEPT = 48 << 20  # bytes of full-size crops kept in memory (Scan.detail_crop): a place looked at again costs nothing
PRUNED = re.compile(r"^(?:preview-\d+-|meta-|strip-|sharpness-\d+|noise-\d+|table-).*?-w([0-9a-f]{8})(?=[-.])")  # the cache files of one cut


class Densities:
    """The balanced density of every frame that can be shown (develop.density of its preview), made when it is first
    asked for and kept: a scan opened again shows its first frame without the others being developed before it. Read
    as the dict it stands for: `n in`, sorted(), [n]. A frame is in it from `offer`; `shape` does not develop it."""

    def __init__(self, develop_frame):
        self._develop, self._made, self._from, self._locks, self._shapes = develop_frame, {}, {}, {}, {}

    def offer(self, n: int, preview) -> None:
        self._from[n], self._locks[n] = preview, threading.Lock()
        self._shapes[n] = tuple(preview.shape)  # last: the frame is in from here

    def shape(self, n: int) -> tuple:
        return self._shapes[n]

    def __contains__(self, n) -> bool:
        return n in self._shapes

    def __iter__(self):
        return iter(sorted(self._shapes))

    def __len__(self) -> int:
        return len(self._shapes)

    def __getitem__(self, n: int) -> np.ndarray:
        if n not in self._shapes:
            raise KeyError(n)
        with self._locks[n]:  # two requests for a frame: it is developed once
            if n not in self._made:
                self._made[n] = self._develop(n, self._from[n])
                del self._from[n]  # the preview is not needed again: only the density stays in memory
            return self._made[n]

    def __setitem__(self, n: int, d: np.ndarray) -> None:
        self._locks.setdefault(n, threading.Lock())
        self._made[n], self._shapes[n] = d, tuple(d.shape)


class Scan:
    def __init__(self, directory: Path, mirror: bool, prior: "Scan | None" = None):
        self.dir, self.mirror = directory, mirror
        # `prior`: the scan this one replaces after a change of its cut. The previews of the windows that stayed are
        # read from its cache (waited for: `kept`), not made again from the pass.
        self.prior = prior if prior is not None and prior.dir == directory else None
        self.kept = threading.Event()  # the cache files of this opening are written, or will not be
        self.dropped = False  # replaced while it was opened: the rest of the opening is not done (Dropped)
        self.first: list = []  # the frames to measure and show first: those whose windows the person just changed
        self.film = self._film()
        self.cache = directory / "app-cache"
        self.lock = threading.RLock()  # the settings and who turned a frame; taken again by the turn that writes both
        self.ready, self.error, self.stage, self.done, self.total = False, None, "starting", 0, 0
        self.export_lock = threading.Lock()
        self.levels, self.stats, self.windows, self.edits = {}, {}, [], {}
        self.density = Densities(lambda n, preview: develop.density(preview, self.numbers, n))
        self.shown = False  # the film's numbers are known: frames can be shown one by one before `ready` (info)
        self.turning, self.turned = False, []  # the automatic turn is at work after `ready`; the frames it has turned
        # until that turn has ended: the frames whose settings the page has saved (left alone). From the start: a frame
        # shown before `ready` can be edited before it too.
        self.touched: set | None = set()
        self.numbers, self.gains = {}, None
        self._gains_key = (None, None)  # (the gains, their checksum) for frame_key
        self.labels = []  # the number on the film of the frame in each window (film_numbers): what the page and the files show
        self.strip_jpg, self.strip_size = b"", (0, 0)
        self.raw_top = None  # white of the raw table picture (Scan.raw_top_value)
        self.dpi, self.exposure = 3600, 1.0
        self.width = frames.pass_width(directory / "pass.raw")  # pixels in a line: 10368 for a pass at sensor speed 1
        self.fill, self.fills, self.sharp, self.sharp_lock = None, {}, {}, threading.Lock()
        # detail_lock: the one whole frame kept for Fit (fit_cache). The grain and the table picture have their own, and a
        # full-size crop takes none: a picture that is already made never waits behind one being rendered.
        self.grain, self.fit_cache, self.detail_lock = {}, {}, threading.Lock()
        self.grain_lock, self.table_lock = threading.Lock(), threading.Lock()
        self.crops, self.crops_lock = {}, threading.Lock()  # (frame_key, box): JPEG of detail_crop, the last ones (CROPS_KEPT)
        self.asked, self.asked_lock = {}, threading.Lock()  # kind of picture: the number of its newest request (latest)
        self.export_note = ""
        self.turn_undo: dict = {}  # frame: (turn before, turn after, who turned it before) of the last automatic turn
        self.export_started, self.export_ends = 0.0, []  # when this export began, and when each of its frames was written
        self.export_state = {"running": False}  # how far the export is: the page asks while its request is out (GET /api/export)
        self.thumbs: dict = {}  # (frame, size, frame_key): the JPEG of thumb()
        self.export_saved: list = []  # of the last export with OptiSave: the frames written smaller
        self.export_dust = {"repaired": [], "unrepaired": []}  # of the last export: the frames whose dust was repaired, and those where it could not be
        self.calibration, self.bad_columns, self.ckey = self._calibration()
        self.ckey_columns = self.ckey  # the part of the key a preview of one window depends on, with the side (_donors)
        self.cut = self._read_cut()
        self.ckey_cut = "%08x" % zlib.crc32(json.dumps(self.cut).encode()) if self.cut else None
        if self.cut:  # the person's windows: the meta and the strip of other windows are not used
            self.ckey += "-w" + self.ckey_cut
        self.holder = scanner.holder_choice(SCANS)  # the holder named in the settings (framefind.CHOICES); "auto" finds it
        if self.holder != "auto":  # other frames: other caches ("auto" keeps the caches made before it, the same windows)
            self.ckey += "-h" + self.holder
        self.found = None  # what found_windows said of the frames (None: the person's cut, or a cache made before it)
        self.used = self._used()
        edit = directory / "edit.json"
        if edit.exists():
            self.edits = json.loads(edit.read_text()).get("frames", {})

    @property
    def bw(self) -> bool:
        return self.film == "bw"

    @property
    def positive(self) -> bool:
        return self.film == "positive"

    def _film(self) -> str:
        """What the film is (FILMS): what scan.json says ("film"; "bw" in scans made before the positive), else the
        choice last made in the page."""
        for path in (self.dir / "scan.json", SCANS / PREFS_FILE):
            try:
                kept = json.loads(path.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(kept, dict):
                continue
            if kept.get("film") in FILMS:
                return kept["film"]
            if isinstance(kept.get("bw"), bool):
                return "bw" if kept["bw"] else "colour"
        return "colour"

    def set_film(self, film: str) -> bool:
        """Keeps the choice with the scan. Between colour and black and white the pictures are not made again: the
        settings of a frame are read through look(). True when the film became a positive or stopped being one: its
        numbers are others (develop.measure_slide), and the scan has to be opened anew."""
        try:
            kept = json.loads((self.dir / "scan.json").read_text())
        except (OSError, ValueError):
            kept = {}
        kept = {k: v for k, v in (kept if isinstance(kept, dict) else {}).items() if k != "bw"}
        scanner.write_atomic(self.dir / "scan.json", json.dumps({**kept, "film": film}, indent=1))
        with self.detail_lock:
            anew = (film == "positive") != self.positive
            self.film = film
            self.fit_cache.clear()
        return anew

    def look(self, s: dict) -> dict:
        """Cleaned settings as the pictures are made with them: for a black and white film without colour, for a
        positive with contrast and saturation counted from the film's own (chain.slide)."""
        return chain.mono(s) if self.bw else chain.slide(s) if self.positive else s

    def _used(self) -> float | None:
        """The exposure the pass was made with, from scan.json (the app writes it); None when unknown."""
        try:
            n = json.loads((self.dir / "scan.json").read_text()).get("exposure")
        except (OSError, ValueError, AttributeError):
            return None
        return n if isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0 else None

    def _listed(self) -> list:
        """The frames scan.json lists (a scan made frame by frame), [] when it lists none."""
        try:
            listed = json.loads((self.dir / "scan.json").read_text()).get("frames")
        except (OSError, ValueError, AttributeError):
            return []
        return listed if isinstance(listed, list) else []

    def _frame_passes(self) -> dict:
        """Frame number of this scan -> (the exposure of its first pass, the exposures of all its passes), from scan.json of
        a scan made frame by frame, the entry of the same number on the film (self.labels); empty when the file does not tell."""
        ok = lambda n: isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0  # noqa: E731
        by = {f.get("number"): f for f in self._listed() if isinstance(f, dict)}
        out = {}
        for i, label in enumerate(self.labels, 1):
            f = by.get(label)
            if f and ok(f.get("exposure")):
                out[i] = (f["exposure"], [e for e in f.get("passes") or [] if ok(e)], f.get("fill"))
        return out

    def _frame_fill(self, data, n: int, passes: dict) -> dict:
        """How full the converter was in frame n alone, at the exposure of its own first pass; with the exposures of all
        its passes (`passes`) when it was scanned by several (OptiScan), for the page to show each colour in its own."""
        exposure, sweep, own = passes.get(n, (self.used, [], None))
        # scan.json may be someone else's file: a stored fill is passed on only with the three channels the scanner writes
        named = lambda chs: isinstance(chs, list) and [c.get("name") if isinstance(c, dict) else None for c in chs] == list(fill.CHANNELS)  # noqa: E731
        if isinstance(own, dict) and named(own.get("channels")) and len(own.get("each") or ()) == 3:
            return {**own, "passes": sweep}  # each colour as measured in its own pass (scanner.own_fills)
        out = fill.measure_samples(fill.window_samples(data, self.windows[n - 1]), exposure, "film", scanner.EXPOSURES)
        if len(sweep) > 1:
            out["passes"] = sweep
        return out

    def _calibration(self):
        """(the stored calibration of the scanner, its bad columns per colour, the cache key): the file SCANS/scanner-calibration.json
        when it is for lines of this pass's width and names at least one column; otherwise (None, [[], [], []], "")."""
        none = (None, [[], [], []], "")
        doc = defects.load(SCANS / scanner.CALIBRATION_FILE)
        if not doc or doc.get("width") != self.width or self.width != defects.WIDTH:
            return none
        columns = defects.by_channel(doc["columns"], self.width)
        if not any(columns):
            return none
        return doc, columns, "-c%08x" % zlib.crc32(json.dumps(columns).encode())  # the same columns give the same cache

    def _read_cut(self):
        return self.cut_of(self.dir)

    @staticmethod
    def cut_of(directory: Path):
        """The windows of cut.json in `directory` as a list of tuples, or None when there is no usable file."""
        try:
            doc = json.loads((directory / CUT_FILE).read_text())["windows"]
            return [tuple(int(v) for v in w) for w in doc if len(w) == 4] if isinstance(doc, list) and doc and all(len(w) == 4 for w in doc) else None
        except (OSError, ValueError, KeyError, TypeError):
            return None

    def pass_lines(self) -> int:
        return (self.dir / "pass.raw").stat().st_size // (self.width * 6)

    def cut_info(self) -> dict:
        """The windows in force, whether they are the person's, and what the page needs to draw and move them in the strip:
        kl lines and kp pixels of the pass per pixel of the strip."""
        kp = self.strip_pixels()
        return {"windows": [list(w) for w in self.windows], "custom": self.cut is not None, "lines": self.pass_lines(), "pixels": self.width,
                "dpi": self.dpi, "kl": max(1, STRIP_PIXELS * self.dpi // frames.DPI), "kp": kp, "strip_width": len(range(0, self.width, kp)),
                "mirror": self.mirror, "max_frames": MAX_FRAMES, "found": self.found}

    def put_cut(self, windows, origin=None) -> None:
        """Keeps `windows` as the person's cut (ValueError if they are not sound). `origin[i]` is the number of the frame
        that the new frame i + 1 comes from (None for a new one); the settings of edit.json follow it. Without it frame i keeps
        its settings while there is such a frame. The caller opens the scan again."""
        windows = validate_windows(windows, self.pass_lines(), self.width, self.dpi)
        if origin is None:
            origin = [i if i <= len(self.windows) else None for i in range(1, len(windows) + 1)]
        if not (isinstance(origin, list) and len(origin) == len(windows)):
            raise ValueError("origin must have one entry per window")
        with self.lock:
            moved = {str(i): self.edits[str(n)] for i, n in enumerate(origin, 1) if n is not None and str(n) in self.edits}
            self.edits = moved
            scanner.write_atomic(self.dir / "edit.json", json.dumps({"frames": moved}, indent=1))
            scanner.write_atomic(self.dir / CUT_FILE, json.dumps({"windows": [list(w) for w in windows]}))

    def auto_cut(self, trim: float = 0.0) -> dict:
        """The frames found anew (found_windows), each brought in to its picture
        (optiscan/picture/crop.py: the slivers of clear film between two pictures and the half shadow of the
        holder's edge are left out), kept as the cut. Frame numbers and their settings stay. Returns per frame the
        lines and pixels taken off each side, and the frames where no picture was told from clear film. `trim`: per cent
        of the picture's length and height taken off every side on top of that (0 to MOST_TRIM), for a clean edge."""
        if not (isinstance(trim, (int, float)) and not isinstance(trim, bool) and 0 <= trim <= MOST_TRIM):
            raise ValueError(f"trim: 0 to {MOST_TRIM} per cent")
        def work(samples, data):
            windows, lag = found_windows(samples, data, self.dpi, self.width, self.holder, self.positive)[0], frames.shift(self.dpi)
            if not windows:
                raise ValueError("no frames found in this pass")
            base = crop.base_level(data, windows, lag, self.dpi, self.width)
            return windows, [crop.tighten(data, w, lag, self.dpi, self.width, base) for w in windows]

        kept = self.cache / "auto-crop.json"  # the search does not depend on the cut or the side: another trim is arithmetic on it
        try:
            doc = json.loads(kept.read_text())
            if (doc["cache"] != CACHE_VERSION or doc["pass"] != (self.dir / "pass.raw").stat().st_mtime_ns or doc.get("scanned") != 1
                    or doc.get("holder", "auto") != self.holder):
                raise ValueError
            windows, tight = [tuple(w) for w in doc["windows"]], [(tuple(t), ok) for t, ok in doc["tight"]]
        except (OSError, ValueError, KeyError, TypeError):
            windows, tight = self.with_pass(work)
            kept.write_text(json.dumps({"cache": CACHE_VERSION, "pass": (self.dir / "pass.raw").stat().st_mtime_ns, "scanned": 1, "holder": self.holder,
                                        "windows": [[int(v) for v in w] for w in windows], "tight": [[[int(v) for v in t], bool(ok)] for t, ok in tight]}))
        found = [[t[0] - w[0], w[1] - t[1], t[2] - w[2], w[3] - t[3]] for w, (t, _) in zip(windows, tight)]  # before the trim
        inside = lambda t: (lambda dx, dy: (t[0] + dx, t[1] - dx, t[2] + dy, t[3] - dy))(round((t[1] - t[0]) * trim / 100), round((t[3] - t[2]) * trim / 100))
        tight = [(inside(t), ok) for t, ok in tight]
        self.put_cut([list(t) for t, _ in tight], list(range(1, len(tight) + 1)) if len(tight) == len(self.windows) else None)
        self.windows = [t for t, _ in tight]  # for strip_window below; the caller opens the scan again
        return {"found": found, "trim": trim, "strip": list(self.strip_size),
                # where the page draws each frame on the strip: with the trim, and as found (the page moves the
                # boxes itself for another trim)
                "boxes": [self.strip_window(t) for t, _ in tight],
                "untrimmed": [self.strip_window((w[0] + f[0], w[1] - f[1], w[2] + f[2], w[3] - f[3])) for w, f in zip(windows, found)],
                "windows": [list(t) for t, _ in tight],  # in the units of the pass, with the trim and as found
                "windows_untrimmed": [[w[0] + f[0], w[1] - f[1], w[2] + f[2], w[3] - f[3]] for w, f in zip(windows, found)],
                "taken": [[t[0] - w[0], w[1] - t[1], t[2] - w[2], w[3] - t[3]] for w, (t, _) in zip(windows, tight)],
                "unsure": [n for n, (_, ok) in enumerate(tight, 1) if not ok]}

    def reset_cut(self) -> None:
        """Back to the frames found in the pass (found_windows); the settings stay with the frame numbers."""
        (self.dir / CUT_FILE).unlink(missing_ok=True)

    def _with_defects(self, gains: np.ndarray | None) -> np.ndarray | None:
        """The streak factors with the bad columns of the sensor added as NaN: stripes.apply draws those columns from the good
        ones on either side, in every picture made from the pass (negative.window is the one place that reads the samples)."""
        if self.calibration is None:
            return gains
        return defects.gains_for(self.bad_columns, self.width, gains)

    def _fill(self, previews) -> dict:
        """How full the converter was, from the cached previews (means of 3 x 3 samples) and the exposure of scan.json;
        without it, or with a pass made at the vendor's levels, only the plain level (optiscan/picture/fill.py)."""
        return fill.measure([previews[n] for n in sorted(previews)], self.used, "film", scanner.EXPOSURES)

    # ---- loading (background thread) ----
    def tag(self) -> str:
        return ("m" if self.mirror else "p") + self.ckey

    def ktag(self) -> str:
        """tag() for what depends on the numbers of the film (the meta, the strip): a positive film has its own."""
        return self.tag() + ("-pos" if self.positive else "")

    def load(self):
        try:
            self._load()
        except Dropped:  # a newer cut took its place: nothing to show, nothing to keep
            self.error = "replaced by a newer cut"
            self.kept.set()
        except Exception as e:  # shown by the page
            import traceback
            traceback.print_exc()
            self.error = f"{type(e).__name__}: {e}"
            self.kept.set()
        finally:
            self.prior = None  # the scan before is not held in memory beyond this

    def alive(self) -> None:
        """Dropped when this scan was replaced while it is opened: called between the pieces of the work."""
        if self.dropped and not self.ready:
            raise Dropped()

    def _keep(self, late) -> None:
        """Writes the cache files a first opening left for later (`late` of _build), then takes away those of cuts no
        longer in use; `kept` is set whatever came of it."""
        try:
            if late:
                late()
                if not self.dropped:  # a scan replaced meanwhile: its cut is no longer the one in force, the newer one's files stay
                    self._prune()
        except Exception:  # only a cache: the scan is made again next time
            import traceback
            traceback.print_exc()
        finally:
            self.kept.set()

    def _prune(self) -> None:
        """app-cache does not grow with every move of a box: the previews (24 MB a frame), meta, strip and measures of
        every cut but the one in force are removed. What has no cut in its name stays: the frames as found (Reset
        comes back to them at once), the streaks, the table pictures, auto-crop.json. Nothing outside app-cache."""
        for path in self.cache.iterdir():
            m = PRUNED.match(path.name)
            if m and m.group(1) != self.ckey_cut and path.suffix in (".npy", ".json", ".jpg") and path.is_file():
                try:
                    path.unlink()
                except OSError:
                    pass

    def _donors(self, dpi: int, lines: int) -> dict:
        """{window: the file of its preview} from what the cache holds of other cuts of this pass, same side, same bad
        columns: a preview is negative.window of its own window and nothing else of the cut, so a window that stayed
        where it was is read back (0.01 s) and not made again (0.3 s and more). Only files no older than the pass
        and its streaks."""
        out, side = {}, "m" if self.mirror else "p"
        try:
            since = max((self.dir / "pass.raw").stat().st_mtime_ns, (self.cache / "gains.npy").stat().st_mtime_ns)
        except OSError:
            return out
        for path in sorted(self.cache.glob(f"meta-{side}*.json")):
            tag = path.stem[5:].removesuffix("-pos")
            m = re.fullmatch(r"[mp](-c[0-9a-f]{8})?(-w[0-9a-f]{8})?(-h.+)?", tag)
            if not m or (m.group(1) or "") != self.ckey_columns:
                continue
            try:
                meta = json.loads(path.read_text())
                if meta.get("cache") != CACHE_VERSION or meta.get("width") != self.width or meta.get("dpi") != dpi or meta.get("lines") != lines:
                    continue
                for n, w in enumerate(meta["windows"], 1):
                    file = self.cache / f"preview-{n}-{tag}.npy"
                    if file.stat().st_mtime_ns >= since:
                        out[tuple(int(v) for v in w)] = file
            except (OSError, ValueError, KeyError, TypeError):
                continue
        return out

    def _load(self):
        self.cache.mkdir(exist_ok=True)
        if self.prior is not None and self.prior.ready:  # its previews are this one's donors: written within a second of its being ready
            self.prior.kept.wait(20)  # (one given up before it was ready writes none, and is not waited for)
        for left in self.cache.glob("*.tmp"):  # of keep_file, when the app was closed while it wrote: nothing reads them
            try:
                if time.time() - left.stat().st_mtime > 600:
                    left.unlink()
            except OSError:
                pass
        meta, previews = self._cached()
        late = None  # the cache files a first opening has still to write
        if meta:
            self._adopt(meta)
            self.labels = film_numbers(self.windows, self._listed())
            self.stage = "measuring the frames"
            passes = self._frame_passes()
            # the same as self.fill per frame, from the samples of the pass itself (as the meter of a preview reads them)
            self.fills = self.with_pass(lambda samples, data: {n: self._frame_fill(data, n, passes) for n in sorted(previews)})
            for n in sorted(previews):  # every frame can be shown from here; its density is made when it is asked for
                self.density.offer(n, previews[n])
            self.shown = True
        if not meta or not self.strip_jpg:
            meta, previews, late = self.with_pass(lambda samples, data: self._build(meta, previews, samples, data))
        self.fill = self._fill(previews)
        self.strip_size = Image.open(io.BytesIO(self.strip_jpg)).size
        del previews  # each stays only until its frame is developed (Densities)
        self.alive()
        if not BACKGROUND:  # nothing is left for later: the cache is written and the frames are turned before the scan is ready
            self._keep(late)
            self.stage = "turning the frames upright"
            self._turn()
            self.touched = None
        else:
            self.turning = AUTO_TURN
            if not self.turning:
                self.touched = None
        self.done, self.ready, self.stage = self.total, True, "ready"
        if BACKGROUND:
            threading.Thread(target=self._keep, args=(late,), daemon=True, name="optiscan-bg-cache").start()
            threading.Thread(target=self._warm, daemon=True, name="optiscan-bg-warm").start()

    def _turn(self):
        try:
            self.turn_new()
        except Exception:  # a scan opens whether or not its frames could be turned
            import traceback
            traceback.print_exc()

    def settled(self, seconds: float = 60.0) -> None:
        """Waits for the automatic turn still at work after `ready` (a second or two after a first opening): what is
        written to files lies as it does when the frames were turned before the scan was ready."""
        until = time.time() + seconds
        while self.turning and time.time() < until:
            time.sleep(0.02)

    def _warm(self):
        """After `ready`, ahead of the page: the density of every frame (its filmstrip asks for them all), the automatic
        turn (the page takes the turned frames from info()["turned"] while "turning" is said), then the large picture
        of the pass for the Scan and Cut windows (seconds the first time)."""
        try:
            numbers = sorted(self.density)
            if numbers:
                with ThreadPoolExecutor(workers(8.0 * np.prod(self.density.shape(numbers[0])) * 4), thread_name_prefix="open-") as pool:
                    list(pool.map(lambda n: self.dropped or self.density[n], numbers))
            if not self.dropped:  # a scan replaced by a newer cut writes no turns beside it
                self._turn()
        except Exception:
            import traceback
            traceback.print_exc()
        finally:
            with self.lock:
                self.turning, self.touched = False, None
        try:
            if not self.dropped:
                self.table_jpg()
        except Exception:  # the window that asks for it makes it then, and shows what went wrong
            pass

    def _cached(self):
        """(meta, previews) from the cache; (None, {}) when there is none, it
        is of an older version or a file is missing: everything is then made
        again and written over the old files."""
        meta_path = self.cache / f"meta-{self.ktag()}.json"
        if not meta_path.exists():
            return None, {}
        meta = json.loads(meta_path.read_text())
        if meta.get("cache") != CACHE_VERSION or "numbers" not in meta or meta.get("width") != self.width:
            return None, {}
        try:
            previews = {n: np.load(self.cache / f"preview-{n}-{self.tag()}.npy") for n in range(1, len(meta["windows"]) + 1)}
            self.gains = self._with_defects(np.load(self.cache / "gains.npy"))
        except OSError:
            return None, {}
        try:
            self.strip_jpg = (self.cache / f"strip-{self.ktag()}.jpg").read_bytes()
        except OSError:
            pass
        return meta, previews

    def _adopt(self, meta: dict):
        self.dpi, self.windows, self.numbers = meta["dpi"], [tuple(w) for w in meta["windows"]], meta["numbers"]
        self.found = meta.get("found") if not self.cut else None
        self.exposure = self.numbers["exposure"]
        self.stats = {n: (f["black"], f["white"], f["pivot"]) for n, f in enumerate(self.numbers["frames"], 1)}
        self.total = len(self.windows) + 1

    def _build(self, meta, previews, samples, data):
        """With the pass open: what the cache lacks. Returns (meta, previews, what writes the cache files: called when
        the scan is ready, in a thread)."""
        fresh, linked = {}, {}  # the previews made here: not yet in the cache; those read from another cut's file
        if not meta:
            self.stage = "finding the frames"
            dpi = frames.dpi_of(samples, self.width)
            about = None
            if self.cut:
                windows = self.cut
            else:
                windows, about = found_windows(samples, data, dpi, self.width, self.holder, self.positive)
            self.dpi, self.windows, self.total = dpi, [tuple(w) for w in windows], len(windows) + 1
            self.labels = film_numbers(self.windows, self._listed())
            self.stage = "streaks of the sensor"
            kept = self.cache / "gains.npy"  # the streaks belong to the pass, not to the cut: another cut reads them back
            self.gains = None
            if kept.exists() and kept.stat().st_mtime >= (self.dir / "pass.raw").stat().st_mtime:
                try:
                    self.gains = np.load(kept)
                except (OSError, ValueError):
                    self.gains = None
            if self.gains is None or self.gains.shape != (data.shape[1], 3):
                self.gains = gains = stripes.gains(data, dpi)
                keep_file(kept, lambda fh: np.save(fh, gains))  # the streaks alone: the bad columns are added after, whatever the calibration
            self.gains = self._with_defects(self.gains)
            numbers, counted = list(range(1, len(self.windows) + 1)), threading.Lock()
            sizes = [4.0 * 3 * (w[1] - w[0]) * (w[3] - w[2]) for w in self.windows] or [1.0]  # bytes of a window of the pass in float
            donors = self._donors(dpi, int(data.shape[0]))

            def preview(n):
                self.alive()
                made, donor = None, donors.get(self.windows[n - 1])
                if donor is not None:  # this window as another cut had it: the same preview, read back
                    try:
                        made = np.load(donor)
                        linked[n] = donor
                    except (OSError, ValueError):
                        made = None
                if made is None:
                    made = negative.binned(negative.window(data, *self.windows[n - 1], dpi, self.mirror, self.gains), 3)
                with counted:
                    self.done += 1
                    self.stage = f"preview of frame {min(self.done + 1, len(numbers))}"
                return made

            # The frames are independent and numpy lets go of the interpreter: made on threads they are the same arrays.
            # The film's own numbers, when this scan takes them from its preview pass, are read meanwhile.
            self.stage = "preview of frame 1"
            with ThreadPoolExecutor(workers(2.0 * max(sizes)), thread_name_prefix="open-") as pool:
                strip = pool.submit(self._film_numbers)
                previews = dict(zip(numbers, pool.map(preview, numbers)))
                strip = strip.result()
            self.stage = "statistics"
            pictures, passes = [previews[n] for n in numbers], self._frame_passes()
            with ThreadPoolExecutor(workers(8.0 * max(p.nbytes for p in pictures) if pictures else 1.0), thread_name_prefix="open-") as pool:
                head = film_head(pictures, strip, self.positive, pool.map) if measure_binning(dpi) == 3 else None
                if head is None:  # measured all at once: on other pictures than the previews, or a positive on its own
                    self.numbers = strip_numbers(data, self.windows, dpi, self.mirror, self.gains, pictures, strip, self.positive)
                else:  # the film is known: a frame is measured by itself and shown, the first before the last is made
                    self.numbers = {**head, "frames": [None] * len(numbers)}
                self.exposure = self.numbers["exposure"]

                def frame(n):
                    self.alive()
                    if head is not None:
                        self.numbers["frames"][n - 1] = develop.measure([previews[n]], head, self.positive, auto=True)["frames"][0]
                    f = self.numbers["frames"][n - 1]
                    self.stats[n], self.fills[n] = (f["black"], f["white"], f["pivot"]), self._frame_fill(data, n, passes)
                    self.density.offer(n, previews[n])
                    self.shown = True

                # the frames the person just moved come first: theirs is the picture waited for (info()["made"])
                list(pool.map(frame, [n for n in self.first if n in numbers] + [n for n in numbers if n not in self.first]))
            meta = {"cache": CACHE_VERSION, "dpi": dpi, "width": self.width, "windows": [list(w) for w in windows], "lines": int(data.shape[0]),
                    "numbers": self.numbers, "found": about}
            self._adopt(meta)
            fresh = dict(previews)
        strip_jpg = None
        if not self.strip_jpg:
            self.alive()
            self.stage = "the strip"
            self.strip_jpg = strip_jpg = self._strip(data)
        tag, ktag, text = self.tag(), self.ktag(), json.dumps(meta)

        def late():
            # The meta says the cache is whole, so it is written last and an old one is taken away first: a stop in
            # between leaves no cache, and the scan is made again.
            if fresh:
                (self.cache / f"meta-{ktag}.json").unlink(missing_ok=True)
            for n in sorted(fresh):
                a, path = fresh.pop(n), self.cache / f"preview-{n}-{tag}.npy"
                if n in linked:  # the file of the other cut under this cut's name too: no second 24 MB, and nothing written
                    if linked[n] == path:  # this cut's own file, read back: it is there (a link to itself would leave the .tmp)
                        continue
                    tmp =path.with_name(f"{path.name}.{os.getpid()}-{threading.get_ident()}.tmp")
                    try:
                        os.link(linked[n], tmp)
                        tmp.replace(path)
                        continue
                    except OSError:  # no links on this disk, or the other cut's file is gone: written as any other
                        tmp.unlink(missing_ok=True)
                # in one piece: np.save of the binned picture as it comes (not contiguous) took 0.25 s a frame, not 0.02
                keep_file(path, lambda fh, a=a: np.save(fh, np.ascontiguousarray(a)))
            if strip_jpg is not None:
                keep_file(self.cache / f"strip-{ktag}.jpg", lambda fh: fh.write(strip_jpg))
            keep_file(self.cache / f"meta-{ktag}.json", lambda fh: fh.write(text.encode()))

        return meta, previews, late

    def _film_numbers(self) -> dict | None:
        """The look numbers of the whole film for a scan made of a pass of it (scan.json "of": the preview, which has every
        frame), measured on that pass as the editor opens it: its cut, else the frames found in it, its streaks taken out,
        strip_numbers. So a frame is developed as its strip is and as the preview shows it, whether it was scanned alone or
        with others, once or more, at any resolution. None when the scan has no such pass: its own numbers then. Only the
        three numbers of each frame (black, white, pivot) are its own, measured on its own picture."""
        if not (self.dir / "scan.json").exists():
            return None
        try:
            of = json.loads((self.dir / "scan.json").read_text()).get("of")
            src = self.dir.parent / of if of and "/" not in of else None
            if src is None or not (src / "pass.raw").exists() or src.resolve() == self.dir.resolve():
                return None
            width = frames.pass_width(src / "pass.raw")
            with open(src / "pass.raw", "rb") as fh:
                mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
                samples = frames.words(memoryview(mm), width)
                data = np.frombuffer(samples, dtype="<u2").reshape(-1, width, 3)
                dpi = frames.dpi_of(samples, width)
                windows = self.cut_of(src) or found_windows(samples, data, dpi, width, self.holder, self.positive)[0]
                gains = None
                kept = src / "app-cache" / "gains.npy"  # the preview's streaks, when it was opened since it was made; read, not written
                if kept.exists() and kept.stat().st_mtime >= (src / "pass.raw").stat().st_mtime:
                    try:
                        gains = np.load(kept)
                    except (OSError, ValueError):
                        gains = None
                if gains is None or gains.shape != (width, 3):
                    gains = stripes.gains(data, dpi)
                numbers = strip_numbers(data, windows, dpi, self.mirror, gains, positive=self.positive)
            return {k: numbers[k] for k in ("auto", "low", "high", "balance", "exposure") if k in numbers}
        except Exception:  # an unreadable neighbour is no reason not to open this scan: its own numbers then
            import traceback
            traceback.print_exc()
            return None

    def with_pass(self, work):
        """work(samples, data) with pass.raw mapped; the mapping is closed after."""
        with open(self.dir / "pass.raw", "rb") as fh:
            mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
            view = memoryview(mm)
            samples = frames.words(view, self.width)
            try:
                return work(samples, np.frombuffer(samples, dtype="<u2").reshape(-1, self.width, 3))
            finally:
                samples.release()
                view.release()
                try:
                    mm.close()
                except BufferError:  # an error is still holding the arrays; the mapping goes with them
                    pass

    def strip_pixels(self) -> int:
        """Pixels of the sensor between two columns of the strip."""
        return STRIP_PIXELS * self.width // frames.WIDTH

    def _strip(self, data) -> bytes:
        """The whole pass, rough: every k-th line and pixel, the colours on one
        line; the frames as positives, everything else (the holder, the open
        light before it) one dark grey."""
        kl = max(1, STRIP_PIXELS * self.dpi // frames.DPI)
        lag = frames.shift(self.dpi)
        kp = self.strip_pixels()
        rows = np.arange(0, data.shape[0] - max(lag), kl)
        picture = np.stack([data[rows + lag[c], ::kp, c] for c in range(3)], axis=-1).astype(np.float32)
        picture *= np.where(np.isnan(self.gains), 1.0, self.gains)[::kp][None]  # streaks; dead pixels are not drawn from neighbours here
        film = np.zeros(picture.shape[:2], dtype=bool)
        for x0, x1, y0, y1 in self.windows:
            film[-(-x0 // kl) : -(-x1 // kl), -(-y0 // kp) : -(-y1 // kp)] = True
        if self.mirror:
            picture, film = picture[:, ::-1], film[:, ::-1]
        d = develop.density(picture, self.numbers)
        black, white, pivot = np.mean(list(self.stats.values()), axis=0)
        rgb = colour.to_srgb(chain.render_wide(d, self.look(chain.clean(None)), self.exposure, black, white, pivot))
        cols = picture.shape[1]
        for n, (x0, x1, y0, y1) in enumerate(self.windows, 1):  # a frame with its own black, white and pivot, as Edit shows it
            if n in self.stats:
                r, c0, c1 = slice(-(-x0 // kl), -(-x1 // kl)), -(-y0 // kp), -(-y1 // kp)
                c = slice(cols - c1, cols - c0) if self.mirror else slice(c0, c1)
                rgb[r, c] = colour.to_srgb(chain.render_wide(d[r, c], self.look(chain.clean(None)), self.exposure, *self.stats[n]))
        rgb[~film] = HOLDER
        return jpeg(rgb, 88)

    def _table_picture(self, data) -> np.ndarray:
        """The reduced pass of the table picture (TABLE_FINER times finer than the strip), float32 rows x columns x 3: the
        colours from their own lines (frames.shift), times the gains of the streaks, flipped when the scan is mirrored."""
        kl = max(1, STRIP_PIXELS * self.dpi // frames.DPI // TABLE_FINER)
        kp = max(1, self.strip_pixels() // TABLE_FINER)
        lag = frames.shift(self.dpi)
        rows = np.arange(0, data.shape[0] - max(lag), kl)
        picture = np.stack([data[rows + lag[c], ::kp, c] for c in range(3)], axis=-1).astype(np.float32)
        picture *= np.where(np.isnan(self.gains), 1.0, self.gains)[::kp][None]
        return picture[:, ::-1] if self.mirror else picture

    @staticmethod
    def _raw_top_of(picture: np.ndarray) -> float:
        """The value that is white in the raw picture: the 99.5th percentile of the reduced picture, at least 1."""
        return max(1.0, float(np.percentile(picture[::4, ::4], 99.5)))

    def _top_path(self) -> Path:
        return self.cache / f"table2-raw-{'m' if self.mirror else 'p'}.top"

    def _keep_raw_top(self, top: float) -> None:
        self.raw_top = top
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            self._top_path().write_text(repr(top))
        except OSError:
            pass  # only a cache: the number is made again

    def raw_top_value(self) -> float:
        """The white of the raw table picture, the same number the picture was made with: in memory, else beside the
        picture in the cache, else made the way table_jpg makes it (a picture cached by an older run has no number)."""
        if self.raw_top is None:
            try:
                self.raw_top = float(self._top_path().read_text())
            except (OSError, ValueError):
                self._keep_raw_top(self.with_pass(lambda samples, data: self._raw_top_of(self._table_picture(data))))
        return self.raw_top

    def raw_crop(self, line: int, pixel: int, lines: int, pixels: int, step: int = 1) -> tuple:
        """(jpeg, {"line", "pixel", "lines", "pixels"}): a part of the pass at full resolution, in the look of the raw table
        picture (table_jpg(raw=True)) so that it lies exactly over it. `line`/`lines` are lines of the pass, `pixel`/`pixels`
        columns as displayed (flipped when the scan is mirrored); every `step`-th line and column. The three colours of a
        row come from their own lines (frames.shift), the streak gains are applied, white is the same number as in the
        table picture. Clamped to the pass; None for the jpeg when nothing of the region is in it."""
        lag = frames.shift(self.dpi)
        size = self.pass_lines()
        got = crop_window(line, pixel, lines, pixels, step, size - max(lag), self.width)
        if got is None:
            return None, {}
        line, pixel, lines, pixels = got
        top, gains = self.raw_top_value(), np.where(np.isnan(self.gains), 1.0, self.gains)

        def work(samples, data):
            rows = np.arange(line, line + lines, step)
            cols = np.arange(pixel, pixel + pixels, step)
            cols = self.width - 1 - cols if self.mirror else cols
            block = np.stack([data[(rows + lag[c])[:, None], cols[None, :], c] for c in range(3)], axis=-1).astype(np.float32)
            block *= gains[cols]
            return jpeg(np.clip(block / top, 0, 1) ** (1 / 2.2), 90)

        return self.with_pass(work), {"line": line, "pixel": pixel, "lines": lines, "pixels": pixels}

    def table_jpg(self, raw: bool = False) -> bytes:
        """The whole pass, large: TABLE_FINER times finer than the strip each way. For the cutting table all of it
        as a positive (the holder between the frames too: the frame boxes are set by what is seen there). `raw`:
        the negative as the sensor read it, for the Scan window: one scale for the three colours (the brightest
        places white), a display gamma, nothing else. Made once."""
        # One picture per side of the film, whatever the cut: it is the ground the frame boxes are drawn on, and a new
        # cut must not wait for it (its tones come from the frames of the cut that was in force when it was made). The
        # positive is made again when the numbers of the strip change enough to be seen (table_key): numbers measured on
        # a window off its frame once left the table grey after the cut was put right.
        side = "m" if self.mirror else "p"
        path = self.cache / (f"table2-raw-{side}.jpg" if raw else f"table2-{side}-{self.table_key()}.jpg")  # 2: the lines no pass went over are dark
        try:  # made already: read with no lock at all (the file is whole or not there: keep_file)
            return path.read_bytes()
        except OSError:
            pass

        def work(samples, data):
            picture = self._table_picture(data)
            if raw:
                top = self._raw_top_of(picture)
                self._keep_raw_top(top)
                return jpeg(np.clip(picture / top, 0, 1) ** (1 / 2.2), 88)
            black, white, pivot = np.mean(list(self.stats.values()), axis=0)
            rgb = colour.to_srgb(chain.render_wide(develop.density(picture, self.numbers), self.look(chain.clean(None)), self.exposure, black, white, pivot))
            rgb[~picture.any(axis=(1, 2))] = HOLDER  # a scan frame by frame has no lines between its frames: not the white of a positive
            return jpeg(rgb, 88)

        with self.table_lock:  # two that ask at once: made once
            try:
                return path.read_bytes()
            except OSError:
                pass
            body = self.with_pass(work)
            keep_file(path, lambda fh: fh.write(body))
            if not raw:  # the positives of other numbers (and the one of before there were keys) are not shown again
                for old in self.cache.glob(f"table2-{side}*.jpg"):
                    if old != path:
                        old.unlink(missing_ok=True)
        return body

    def table_key(self) -> str:
        """What the tones of the table's positive depend on, as a short text: CACHE_VERSION and the numbers of the strip
        (densest place, base, exposure) to two significant digits, so that a cut moved a little keeps the picture and
        numbers of another kind make it again."""
        n = self.numbers
        words = [CACHE_VERSION, self.film == "positive"] + [float(f"{float(v):.2g}") for v in [*n.get("low", []), *n.get("high", []), n.get("exposure", 0.0)]]
        return "%08x" % zlib.crc32(json.dumps(words).encode())

    # ---- queries ----
    def strip_window(self, w):
        x0, x1, y0, y1 = w
        kl = max(1, STRIP_PIXELS * self.dpi // frames.DPI)
        kp = self.strip_pixels()
        width = len(range(0, self.width, kp))
        left, right = y0 / kp, y1 / kp
        if self.mirror:
            left, right = width - right, width - left
        return {"x": left, "y": x0 / kl, "w": right - left, "h": (x1 - x0) / kl}

    def info(self) -> dict:
        """What the page knows of the scan. Before "ready" the frames that can already be shown are listed too (the
        first ones, in order, with the numbers they keep; "count" says how many there will be): the page shows them
        while the others are made; the strip and the fill of the whole scan come with "ready". "turning": the
        automatic turn is still at work, "turned" the frames it has turned since the scan was opened."""
        out = {"name": self.dir.name, "path": str(self.dir), "where": folder_text(self.dir), "elsewhere": self.dir.parent != SCANS.resolve(), "custom_cut": self.cut is not None,
               "found": self.found, "holder": self.holder,
               "mirror": self.mirror, "bw": self.bw, "film": self.film, "ready": self.ready, "error": self.error,
               "progress": {"stage": self.stage, "done": self.done, "total": self.total},
               "calibration": self.calibration["date"] if self.calibration else None}
        if self.ready or self.shown:
            ready = self.ready  # read once: the frames of an answer that says "ready" are all of them
            have = sorted(self.density)
            if not ready:  # those made one after another from the first: the page counts on frame n being the n-th
                # "made": every frame that can be shown, in no order (the one just moved on the cut table comes first)
                out["made"] = [{"number": n, "full": list(develop.frame_size(self.windows[n - 1], self.dpi, self.width))[::-1]} for n in have]
                have = [n for i, n in enumerate(have, 1) if n == i]
            out["count"], out["turning"], out["turned"] = len(self.windows), self.turning, list(self.turned)
            out["dpi"] = self.dpi
            out["lines"], out["pixels"] = self.pass_lines(), self.width  # of the pass: what raw crops are asked in
            out.update(
                strip={"exposure": self.exposure, "range": chain.RANGE, "purity": chain.PURITY,
                       "width": self.strip_size[0], "height": self.strip_size[1]},
                defaults={"saturation": chain.SATURATION, "contrast": chain.CONTRAST},
                fill=self.fill,
                colour={"to_p3": colour.SRGB_TO_P3.tolist(), "luma_srgb": colour.SRGB_LUMA.tolist(), "luma_p3": colour.P3_LUMA.tolist()},
                sectors={m: [{"angle": a, "name": n, "cmy": list(c), "brightness": b, "contrast": k}
                             for a, n, c, b, k in table] for m, table in chain.SECTORS.items()},
                frames=[{"number": n, "label": self.labels[n - 1] if n <= len(self.labels) else n, "width": self.density.shape(n)[1], "height": self.density.shape(n)[0],
                         "black": self.stats[n][0], "white": self.stats[n][1], "pivot": self.stats[n][2],
                         "window": self.strip_window(self.windows[n - 1]),
                         "fill": self.fills.get(n),  # how full the converter was in this frame alone
                         "full": list(develop.frame_size(self.windows[n - 1], self.dpi, self.width))[::-1]}  # [columns, rows] at full size, before the rotation
                        for n in have])
        return out

    def sharpness(self, n: int) -> dict:
        """The sharpness of frame n (optiscan/picture/sharpness.py): measured on the first request from pass.raw,
        kept in memory and in app-cache/sharpness-<n>.json."""
        with self.sharp_lock:
            if n not in self.sharp:
                path = self.cache / f"sharpness-{n}{self.ckey}.json"
                try:
                    self.sharp[n] = json.loads(path.read_text())
                except (OSError, ValueError):
                    self.sharp[n] = self.with_pass(
                        lambda samples, data: sharpness.measure_frame(data, self.windows[n - 1], self.dpi, self.mirror, self.gains))
                    path.write_text(json.dumps(self.sharp[n]))
            return self.sharp[n]

    def optisave(self, n: int) -> dict:
        """How large OptiSave writes frame n: {"scale" (1: at full size), "dpi" (of the file), "detail_dpi" (what the
        sharper axis of the frame holds, None when not measured), "why"}. A frame whose sharpness could not be measured,
        or whose detail reaches the pixel pitch, stays at full size."""
        s = self.sharpness(n)
        pitch = s.get("nominal_dpi") or self.dpi
        found = [s[a]["detail_dpi"] for a in ("across", "along") if s.get(a, {}).get("status") == "cutoff" and s[a].get("detail_dpi")]
        full = any(s.get(a, {}).get("status") == "full" for a in ("across", "along"))
        if full or len(found) < 2:  # one axis without a cut-off: nothing says the frame holds less there
            return {"scale": 1.0, "dpi": pitch, "detail_dpi": None, "why": "detail up to the pixel pitch" if full else "sharpness not measured"}
        detail_dpi = max(found)
        scale = max(OPTISAVE_LEAST, min(1.0, OPTISAVE_MARGIN * detail_dpi / pitch))
        if scale > OPTISAVE_WORTH:
            return {"scale": 1.0, "dpi": pitch, "detail_dpi": detail_dpi, "why": "the frame needs nearly the full size"}
        return {"scale": round(scale, 3), "dpi": round(pitch * scale), "detail_dpi": detail_dpi, "why": f"detail up to {detail_dpi} dpi"}

    def noise(self, n: int) -> dict:
        """The signal to noise of frame n (optiscan/picture/noise.py), from the samples of pass.raw inside its window:
        measured on the first request, kept in memory and in app-cache/noise-<n>.json."""
        with self.sharp_lock:
            key = ("noise", n)
            if key not in self.sharp:
                path = self.cache / f"noise-{n}{self.ckey}.json"
                try:
                    self.sharp[key] = json.loads(path.read_text())
                except (OSError, ValueError):
                    self.sharp[key] = self.with_pass(lambda samples, data: noise.measure(data, self.windows[n - 1]))
                    path.write_text(json.dumps(self.sharp[key]))
            return self.sharp[key]

    def level(self, n: int, level: int) -> np.ndarray:
        d = self.density[n]  # developed under the frame's own lock: the settings are not held up meanwhile
        with self.lock:
            key = (n, level)
            if key not in self.levels:
                self.levels[key] = negative.binned(d, 2**level).astype(np.float32, copy=False)  # level 0 is the density itself
            return self.levels[key]

    def density_crop(self, n: int, u0: float, v0: float, u1: float, v1: float):
        """The balanced density at full size of a part of frame n, for the page's close views: (u0, v0) to
        (u1, v1) are shares of the columns and rows of the frame as the page's texture has it (rows turned
        over for a mirrored pass, not rotated). At most FINE_SIDE pixels a side, cut round the middle.
        Returns the array and the shares it really covers."""
        rows, cols = develop.frame_size(self.windows[n - 1], self.dpi, self.width)

        def span(a, b, size):
            lo, hi = sorted((min(1.0, max(0.0, a)), min(1.0, max(0.0, b))))
            first, last = int(lo * size), min(size, max(int(lo * size) + 1, int(-(-hi * size // 1))))
            if last - first > FINE_SIDE:
                first = (first + last - FINE_SIDE) // 2
                last = first + FINE_SIDE
            return first, last

        (c0, c1), (r0, r1) = span(u0, u1, cols), span(v0, v1, rows)
        p0, p1 = (rows - r1, rows - r0) if self.mirror else (r0, r1)  # rows of the sensor
        x0, _, y0, _ = self.windows[n - 1]
        across, along = frames.picture_steps(self.dpi, self.width)
        picture = self.with_pass(lambda samples, data: negative.window(
            data, x0 + c0 * along, x0 + c1 * along, y0 + p0 * across, y0 + p1 * across, self.dpi, self.mirror, self.gains))
        return develop.density(picture, self.numbers, n), (c0 / cols, r0 / rows, c1 / cols, r1 / rows)

    def settings(self, n: int) -> dict:
        return chain.clean(self.edits.get(str(n)))

    def frame_key(self, n: int, s: dict) -> str:
        """What frame n developed with the settings `s` (cleaned, after look()) depends on, as a short text: another
        key, another picture. The code that develops, the pass, the streaks and bad columns taken out of it, the side
        of the film, the cut, the numbers of the strip and the settings; what was kept of a developed frame (the dust
        page's frame, the patch of a repair) is kept under it."""
        try:
            about = (self.dir / "pass.raw").stat()
            raw = [about.st_mtime_ns, about.st_size]
        except OSError:  # a scan opened from its cache alone
            raw = None
        if self.gains is None:
            gains = None
        else:
            if self._gains_key[0] is not self.gains:
                self._gains_key = (self.gains, zlib.crc32(np.ascontiguousarray(self.gains).tobytes()))
            gains = self._gains_key[1]
        what = [develop.code(), n, bool(self.mirror), [int(v) for v in self.windows[n - 1]], self.dpi, self.width, self.numbers,
                {k: v for k, v in s.items() if k != "patch"}, raw, gains]
        return hashlib.sha1(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]

    def put_settings(self, n: int, settings: dict) -> dict:
        s = chain.clean(settings)
        with self.lock:
            self.edits[str(n)] = s
            tmp = self.dir / "edit.json.tmp"
            tmp.write_text(json.dumps({"frames": self.edits}, indent=1))
            tmp.replace(self.dir / "edit.json")
        return s

    def render(self, n: int, d: np.ndarray, settings: dict | None = None, space: str = "srgb") -> np.ndarray:
        """The picture burned for an output: "srgb" (previews, thumbnails), "p3" (Display P3, what a P3 canvas
        shows), "p3proof" (the sRGB burn re-expressed in P3: what the sRGB file looks like on a P3 canvas)."""
        black, white, pivot = self.stats[n]
        wide = chain.render_wide(d, self.look(self.settings(n) if settings is None else chain.clean(settings)), self.exposure, black, white, pivot)
        return {"srgb": colour.to_srgb, "p3": colour.to_display_p3, "p3proof": colour.srgb_proof_in_p3}[space](wide)

    def grain_level(self, n: int, settings: dict) -> dict:
        """The grain level of frame n by tone (detail.measure_grain), measured on the centre of the
        frame rendered with the colour settings but without detail work; kept in memory per frame
        and those settings (a change of colour measures again; the detail sliders do not)."""
        s = self.look(chain.clean(settings))
        key = (n, json.dumps({k: v for k, v in s.items() if k not in ("rotation", "patch", *detail.KEYS)}, sort_keys=True))
        with self.grain_lock:
            if key not in self.grain:
                plain = {**s, **{k: 0.0 for k in detail.KEYS}}
                rows, cols = develop.frame_size(self.windows[n - 1], self.dpi, self.width)
                pitch = develop.pitch_dpi(self.dpi, self.width)
                side = int(detail.GRAIN_CROP * pitch / 3600)
                r0, c0 = max(0, (rows - side) // 2), max(0, (cols - side) // 2)
                region = (r0, min(rows, r0 + side), c0, min(cols, c0 + side))
                img = colour.to_srgb(self.with_pass(lambda samples, data: develop.render_float(
                    data, self.windows[n - 1], self.dpi, self.gains, self.numbers, n, plain, region)))  # measured on the sRGB burn
                self.grain[key] = detail.measure_grain(img, pitch)
            return self.grain[key]

    def needs_grain(self, s: dict) -> bool:
        return bool(s["sharpen"] or s["grain"] < 0)

    def final_size(self, n: int, rotation: int) -> tuple[int, int]:
        """(width, height) of frame n as exported."""
        rows, cols = develop.frame_size(self.windows[n - 1], self.dpi, self.width)
        return (cols, rows) if rotation % 180 == 0 else (rows, cols)

    def latest(self, kind: str | None):
        """A request for a picture of `kind` (a view of the page: "cut", "loupe", "edit") begins: gives back the check
        its render calls between the blocks, which raises Superseded once a newer request of the kind has begun.
        The page shows only the last picture it asked for, and the renders of a drag are not done one after another
        to the end. No kind: never superseded."""
        if not kind:
            return lambda *done: None
        with self.asked_lock:
            mine = self.asked[kind] = self.asked.get(kind, 0) + 1

        def check(*done):  # also develop's progress(done, total)
            if self.asked.get(kind) != mine:
                raise Superseded(kind)

        return check

    def detail_crop(self, n: int, settings: dict, cx: float, cy: float, w: int, h: int, kind: str | None = None) -> bytes:
        """JPEG of w x h full-size pixels of the developed, turned frame round (cx, cy) (0..1): exactly
        what the export writes there. The region is rendered with the margin the filters read.
        No lock is held: crops, the table picture and the thumbnails do not wait for one another, and the last
        crops are kept (the same frame, settings and place: the same bytes). `kind`: latest()."""
        check = self.latest(kind)
        s = self.look(chain.clean(settings))
        W, H = self.final_size(n, s["rotation"])
        w, h = max(1, min(w, W)), max(1, min(h, H))
        x0, y0 = min(max(round(cx * W - w / 2), 0), W - w), min(max(round(cy * H - h / 2), 0), H - h)
        key = (self.frame_key(n, s), x0, y0, w, h)
        with self.crops_lock:
            kept = self.crops.get(key)
            if kept is not None:
                self.crops[key] = self.crops.pop(key)  # the newest last
                return kept
        check()
        grain = self.grain_level(n, s) if self.needs_grain(s) else None
        check()
        rows, cols = develop.frame_size(self.windows[n - 1], self.dpi, self.width)
        pitch = develop.pitch_dpi(self.dpi, self.width)
        r0, r1, c0, c1 = develop.pre_box((rows, cols), self.mirror, s["rotation"], (x0, x0 + w, y0, y0 + h))
        m = detail.margin(pitch) if detail.active(s) else 0
        region = (max(0, r0 - m), min(rows, r1 + m), max(0, c0 - m), min(cols, c1 + m))
        v = self.with_pass(lambda samples, data: develop.render_float(
            data, self.windows[n - 1], self.dpi, self.gains, self.numbers, n, s, region, grain, pitch, progress=check))
        # burned per pixel, so in blocks on threads (develop.burn_rows) and before the turn: the same values
        crop = develop.orient(develop.burn_rows(v[r0 - region[0] : r1 - region[0], c0 - region[2] : c1 - region[2]], progress=check), self.mirror, s["rotation"])
        body = jpeg(crop, 92)
        with self.crops_lock:
            self.crops[key] = body
            while len(self.crops) > 1 and sum(len(b) for b in self.crops.values()) > CROPS_KEPT:
                del self.crops[next(iter(self.crops))]  # the oldest
        return body

    def detail_fit(self, n: int, settings: dict, fit: int, kind: str | None = None) -> bytes:
        """JPEG of the whole frame rendered at full size with the settings (the last render is kept per
        frame and settings), reduced with Lanczos to fit a square of `fit` pixels. `kind`: latest(); a request
        that waited for the render of an older one and is itself no longer the newest renders nothing."""
        check = self.latest(kind)
        s = self.look(chain.clean(settings))
        key = (n, json.dumps({k: v for k, v in s.items() if k not in ("patch",)}, sort_keys=True))
        grain = self.grain_level(n, s) if self.needs_grain(s) else None
        with self.detail_lock:  # one whole frame is kept (107 MB): one render at a time
            check()
            if self.fit_cache.get("key") != key:
                self.fit_cache.clear()  # before the render: a render given up leaves no picture under another's key
                words = self.with_pass(lambda samples, data: develop.developed(
                    data, self.windows[n - 1], self.dpi, self.mirror, self.gains, self.numbers, n, s, grain, progress=check))
                self.fit_cache["key"], self.fit_cache["words"] = key, words
            words = self.fit_cache["words"]
        k = min(1.0, fit / max(words.shape[:2]))
        size = (max(1, round(words.shape[1] * k)), max(1, round(words.shape[0] * k)))
        out = io.BytesIO()
        Image.fromarray(develop.to_8bit(words)).resize(size, Image.LANCZOS).save(out, "JPEG", quality=92)
        return out.getvalue()

    def export(self, numbers: list[int], fmt: str = "tiff", border: str = "white", into: Path | None = None,
               fit: str | None = None, margin: float = 0, margin_colour: str = "white", optisave: bool = False) -> list[str] | None:
        # "tiff": 16 bit, tagged sRGB; "tiff-prophoto": 16 bit, ProPhoto RGB (same colours, converted last)
        """Writes the frames at full size, with the numbers of the strip and the saved settings, into a folder of
        its own for each format in <scan dir>/export/ (EXPORT_FOLDERS): fmt "tiff" (16 bit), "jpeg" (quality 95,
        sRGB), "instagram" (see develop.instagram_image, which `border`, `fit`, `margin` and `margin_colour` are for). `into`: a folder the person chose instead of <scan dir>/export; the names there
        begin with the name of the scan, so that the frames of two films do not take each other's place. The files
        are named relative to the scan's folder when they are in it, else by their whole path. One export at a time:
        None when another is running. One format of export_many."""
        done = self.export_many(numbers, [{"format": fmt, "border": border, "into": into, "fit": fit, "margin": margin,
                                           "margin_colour": margin_colour, "optisave": optisave}])
        if done is None:
            return None
        if "note" in done[0]:
            self.export_note = done[0]["note"]
        return done[0]["files"]

    def export_many(self, numbers: list[int], targets: list[dict]) -> list[dict] | None:
        """The frames in every target at once: a target is the options of one format ({"format", "border", "fit",
        "margin", "margin_colour", "optisave"} as export_options gives them, and "into", see `export`). Each frame is
        developed once for all the formats of one colour space (sRGB TIFF, JPEG and Instagram are one 16-bit frame
        written three ways), and for the two spaces together the frame is rendered once and burned twice: the files
        are those of one export per format, byte for byte. The dust repair is laid in once per space, before any
        file of it is written. Returns for each target {"format", "files", and "note", "optisave" when there is
        something to say}; None when another export is running. export_state follows the rows of the frame."""
        if not self.export_lock.acquire(blocking=False):
            return None
        try:
            from optiscan import tiff

            self.export_dust = {"repaired": [], "unrepaired": []}
            self.export_saved = []  # OptiSave: per frame written smaller, its label, share of the full size and pixels
            self.export_started, self.export_ends = time.time(), []
            self.export_state = {"running": True, "format": targets[0]["format"], "formats": [t["format"] for t in targets], "frame": "", "at": 1,
                                 "of": len(numbers), "what": "measuring", "done": 0, "total": 0, "share": 0.0, "file": "", "started": self.export_started}
            jobs = []
            for t in targets:
                fmt, into = t["format"], t.get("into")
                tif = fmt in ("tiff", "tiff-prophoto")
                job = {"format": fmt, "options": t, "space": None if fmt == "dng" else "prophoto" if fmt == "tiff-prophoto" else "srgb",
                       "folder": into if into is not None else self.dir / "export" / EXPORT_FOLDERS[fmt],
                       "stem": f"{self.dir.name}-frame" if into is not None else "frame", "ext": EXPORT_EXT.get(fmt, "jpg"),
                       "sizes": {n: self.optisave(n) for n in numbers} if t.get("optisave") and tif else {},  # measured before the pass is held
                       "out": {"format": fmt, "files": []}}
                if t.get("optisave") and tif:
                    job["out"]["optisave"] = []
                if fmt == "tiff" and develop.tiff_profile("srgb") is None:
                    job["out"]["note"] = "Pillow is missing: the sRGB TIFF is written untagged"
                job["folder"].mkdir(parents=True, exist_ok=True)
                jobs.append(job)
            raw, dev = [j for j in jobs if not j["space"]], [j for j in jobs if j["space"]]
            spaces = [sp for sp in ("srgb", "prophoto") if any(j["space"] == sp for j in dev)]  # sRGB first: the dust repair is made on it

            def say(**now):  # only this thread writes the state while the export runs, and always as one new dict
                self.export_state = {**self.export_state, **now}

            def rows(lo, hi):  # develop's progress(done, in all) as the share lo..hi of the frame; the bar never goes back
                return lambda done, total: say(what="developing", done=done, total=total,
                                               share=max(self.export_state["share"], lo + (hi - lo) * done / max(1, total)))

            def work(samples, data):
                pitch = develop.pitch_dpi(self.dpi, data.shape[1])
                for i, n in enumerate(numbers, 1):
                    s = self.look(self.settings(n))  # read once: an edit made while the frame is written does not part the picture from its key
                    label = self.labels[n - 1] if n <= len(self.labels) else n  # the number on the film
                    window = self.windows[n - 1]
                    path = {id(j): j["folder"] / f"{j['stem']}-{label}.{j['ext']}" for j in jobs}

                    def done(job, p):
                        job["out"]["files"].append(str(p.relative_to(self.dir)) if p.is_relative_to(self.dir) else str(p))

                    def put(job, words):  # one file of the developed frame (16 bit, turned, the dust repair in it)
                        fmt, p = job["format"], path[id(job)]
                        mended = self.export_state["what"] == "dust" and self.export_state["total"]  # a repair was just made: its share stays
                        say(what="writing", format=fmt, file=p.name, done=0, total=0, share=EXPORT_MENDED if mended else self.export_state["share"])
                        if job["ext"] == "tif":  # as develop.export_frame writes it
                            scale = job["sizes"].get(n, {}).get("scale", 1.0)
                            out = develop.reduced(words, scale) if scale < 1 else words
                            height, width = out.shape[:2]
                            tiff.write(p, width, height, (np.ascontiguousarray(row).tobytes() for row in out),
                                       max(1, round(pitch * min(1.0, scale))), None, develop.tiff_profile(job["space"]))
                            saved(job, scale, (width, height))
                        elif fmt == "jpeg":
                            develop.save_jpeg(develop.to_8bit(words), p, 95)
                        else:
                            o = job["options"]
                            develop.save_jpeg(develop.instagram_image(words, o.get("border", "white"), o.get("fit"), o.get("margin", 0), o.get("margin_colour", "white")), p, 92)
                        done(job, p)

                    def saved(job, scale, size):
                        if scale < 1:
                            entry = {"frame": label, "scale": scale, "size": list(size), "dpi": job["sizes"][n]["dpi"]}
                            job["out"]["optisave"].append(entry)
                            self.export_saved.append(entry)

                    lead = (dev or raw)[0]
                    self.export_state = {"running": True, "format": lead["format"], "formats": [j["format"] for j in jobs], "frame": label, "at": i,
                                         "of": len(numbers), "what": "developing", "done": 0, "total": 0, "share": 0.0,
                                         "file": path[id(lead)].name, "started": self.export_started}
                    for job in raw:  # the scanner's samples as they are: nothing developed, no dust repair, no grain
                        self._dng(data, n, s, label, path[id(job)])
                        done(job, path[id(job)])
                    if dev:
                        grain = self.grain_level(n, s) if self.needs_grain(s) else None
                        touch = {sp: self._dust(n, s, grain, label, sp, data) for sp in spaces}
                        # the rows fill the bar of the frame up to here; a repair still to be made takes far longer than they do
                        top = EXPORT_ROWS_MENDING if touch[spaces[0]] and self._to_mend(n, s) else EXPORT_ROWS
                        args = (data, window, self.dpi, self.mirror, self.gains, self.numbers, n, s)
                    if len(dev) == 1 and dev[0]["ext"] == "tif":  # one TIFF: written from the blocks, the frame held once
                        job, sp = dev[0], spaces[0]
                        scale = job["sizes"].get(n, {}).get("scale", 1.0)
                        size = develop.export_frame(*args, path[id(job)], grain=grain, space=sp, touch=touch[sp], scale=scale, progress=rows(0.0, top))
                        saved(job, scale, size)
                        done(job, path[id(job)])
                    elif len(spaces) == 1:  # one frame for every format of the space
                        sp = spaces[0]
                        words = develop.developed(*args, grain, space=sp, progress=rows(0.0, top))
                        if touch[sp]:  # at 16 bit, before the picture is made smaller or rounded
                            touch[sp](words)
                        for job in dev:
                            put(job, words)
                    elif dev:  # both spaces: the burn is all that differs, so the frame is rendered once (in float) and burned twice
                        v = develop.render_float(data, window, self.dpi, self.gains, self.numbers, n, s, None, grain, progress=rows(0.0, top / 2))
                        for k, sp in enumerate(spaces):
                            words = develop.burn_rows(v, sp, True, progress=rows(top * (2 + k) / 4, top * (3 + k) / 4))
                            if sp == spaces[-1]:
                                del v
                            words = np.ascontiguousarray(develop.orient(words, self.mirror, s["rotation"]))
                            if touch[sp]:
                                touch[sp](words)
                            for job in dev:
                                if job["space"] == sp:
                                    put(job, words)
                            del words
                    self.export_ends.append(time.time())

            self.with_pass(work)
            for kind, said in self.export_dust.items():  # once for a frame, whatever the number of its spaces
                first = {}
                for e in said:
                    first.setdefault(e["frame"] if isinstance(e, dict) else e, e)
                self.export_dust[kind] = list(first.values())
            return [j["out"] for j in jobs]
        finally:
            self.export_state = {"running": False}
            self.export_lock.release()

    def _to_mend(self, n: int, s: dict) -> bool:
        """Whether the dust repair of frame n is still to be made (no patch kept for the frame as it is now)."""
        try:
            return dust.marks_of(self).kept_patch(n, s) is None
        except Exception:
            return True

    def _dng(self, data, n: int, s: dict, label, path: Path) -> None:
        """Frame n as a DNG (optiscan/dng.py): the samples of the pass inside the frame's window, linear and a negative
        still (streaks taken out as in every picture of the frame, turned and mirrored as the export puts it), a small
        positive as the file's preview, and inside the file what the editor needs to develop it the same way again:
        the settings of the frame and the numbers of the film."""
        x0, x1, y0, y1 = self.windows[n - 1]
        picture = negative.window(data, x0, x1, y0, y1, self.dpi, False, self.gains)
        words = np.ascontiguousarray(develop.orient(np.clip(np.round(picture), 0, 65535).astype("<u2"), self.mirror, s["rotation"]))
        with Image.open(io.BytesIO(self.preview(n, "jpeg", size=1024)[0])) as small:
            small = small.convert("RGB")
            preview = (*small.size, small.tobytes())
        notes = json.dumps({"program": "NordicLab OptiScan 135", "notes": 1, "scan": self.dir.name, "frame": label,
                            "picture": "the scanner's samples, linear: a positive film as scanned" if self.positive else "the scanner's samples, linear: a negative as scanned, not developed",
                            "dpi": develop.pitch_dpi(self.dpi, data.shape[1]), "mirror": bool(self.mirror), "settings": s, "film": self.numbers},
                           default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v))
        height, width = words.shape[:2]
        dng.write(path, width, height, (row.tobytes() for row in words), develop.pitch_dpi(self.dpi, data.shape[1]), preview, notes)

    def export_progress(self) -> dict:
        """export_state for the page, with the time: "started" (epoch s), "elapsed", "file" (being written), "part"
        (0..1 of the whole export: the frames written and the share of the one in work, which follows its rows) and
        "eta" (seconds left: the frame in work by its own pace from its first rows on, the frames after it by the
        mean time of those already written, else by that pace too; None until there is either)."""
        state = dict(self.export_state)
        if not state.get("running"):
            return state
        now, ends = time.time(), list(self.export_ends)
        ends = ends[: max(0, state["at"] - 1)]  # the state was read first: a frame ended since is still the one in work here
        done, total = state.get("done") or 0, state.get("total") or 0
        share = min(1.0, max(0.0, state.pop("share", 0.0)))
        if state.get("what") == "dust" and total:  # the repair fills what the rows left of the frame's bar
            share += (EXPORT_MENDED - share) * done / total
        state["part"] = round(min(1.0, (state["at"] - 1 + share) / max(1, state["of"])), 4)
        state["elapsed"] = round(now - state["started"], 1)
        spent = now - (ends[-1] if ends else state["started"])  # in the frame in work
        left = state["of"] - len(ends) - 1  # frames after it
        mean = (ends[-1] - state["started"]) / len(ends) if ends else None
        state["eta"] = None
        if state.get("what") == "dust":  # a repair takes far longer than a frame: its own progress says what is left of it
            state["eta"] = round(spent * (total - done) / done + (mean * left if ends else 0.0), 1) if done else None
        elif share > 0:
            whole = spent / share  # this frame from start to end, at its pace so far
            state["eta"] = round(whole - spent + (mean if ends else whole) * left, 1)
        elif ends:
            state["eta"] = round(max(0.0, mean * (left + 1) - spent), 1)
        return state

    def preview(self, n: int, fmt: str, border: str = "white", fit: str | None = None, margin: float = 0, margin_colour: str = "white",
                size: int = PREVIEW) -> tuple[bytes, str | None]:
        """What the export would write for frame n, as a JPEG whose longest side is at most `size` pixels (0: the frame at
        its full size, which takes seconds), made from a reduced render (never the full develop: no detail settings); the
        other formats give the reduced frame as is. The kept patch of the
        dust repair is put in when there is one for the frame as it is now, and never made here. Returns the JPEG and
        what is known of the dust: "repaired", "marks" (marked, no current patch) or None."""
        d = self.density[n]
        s = self.look(self.settings(n))
        rgb = chain.to_bytes(self.render(n, negative.binned(d, max(1, -(-max(d.shape[:2]) // size)) if size else 1)))
        rgb = np.ascontiguousarray(np.rot90(rgb, -s["rotation"] // 90))
        state = None
        marks = dust.marks_of(self)
        if marks.marked(n):
            state = "marks"
            p = marks.kept_patch(n, s)
            if p is not None:
                W, H = self.final_size(n, s["rotation"])
                h, w = rgb.shape[:2]
                rgb[p["rows"].astype(np.int64) * h // H, p["cols"].astype(np.int64) * w // W] = np.round(p["words"] / 257.0).astype(np.uint8)
                state = "repaired"
        if fmt == "instagram":
            out = develop.instagram_image(rgb.astype(np.uint16) * 257, border, fit, margin, margin_colour)
            h, w = out.shape[:2]
            if size and max(h, w) > size:
                f = size / max(h, w)
                out = np.asarray(Image.fromarray(out).resize((max(1, round(w * f)), max(1, round(h * f))), Image.LANCZOS))
            rgb = out
        buf = io.BytesIO()
        Image.fromarray(rgb).save(buf, "JPEG", quality=88)
        return buf.getvalue(), state

    def _dust(self, n: int, s: dict, grain, label, space: str, data):
        """What puts the dust repair (app/dust.py) into the developed frame n just before it is written:
        touch(words) for develop.export_frame; None when nothing is marked in the frame, and then nothing of the
        repair is loaded. The repair is made once for a frame, its marks and its settings (the Dust page's Repair
        counts) and laid into every format. Where it cannot be made (no model, the frame cut anew since it was
        marked) the frame is written without it, and export_dust says why."""
        try:
            marks = dust.marks_of(self)
            if not marks.marked(n):
                return None
        except Exception as e:
            self.export_dust["unrepaired"].append({"frame": label, "why": str(e) or type(e).__name__})
            return None

        def progress(done, total):  # an export that could be stopped would raise from here
            self.export_state = {**self.export_state, "what": "dust", "done": done, "total": total}

        def touch(words):
            # the repair works on sRGB: for a ProPhoto file on the sRGB twin of the frame, made only when there is no patch yet
            frame = (lambda: words) if space != "prophoto" else (lambda: develop.developed(
                data, self.windows[n - 1], self.dpi, self.mirror, self.gains, self.numbers, n, s, grain))
            try:
                if marks.mend(n, s, words, space, frame, progress):
                    self.export_dust["repaired"].append(label)
            except Exception as e:  # whatever goes wrong here, the file is written all the same
                self.export_dust["unrepaired"].append({"frame": label, "why": str(e) or type(e).__name__})

        return touch

    def upright(self, n: int) -> int | None:
        """The turn that puts frame n upright, or None when it is not sure (the turn already set is then left alone)."""
        return self.upright_of(n)[0]

    def upright_of(self, n: int) -> tuple[int | None, str, float | None]:
        """(the turn that puts frame n upright, by what, how sure). With the model (app/orient.py) by "model": from the
        small positive, the turn is given when its four turned copies agree. Without it by "sky", a guess from the sky
        alone: the side of the positive that is mostly near white, while the side across is not, goes up; None when no
        side is like that (indoors, no sky, sky on two sides), and the guess was tried on six frames of one film only."""
        d = self.density[n]
        k = max(1, round(d.shape[1] / 240))
        rgb = self.render(n, negative.binned(d, k))
        if orient.available():
            try:
                turn, confidence = orient.turn(chain.to_bytes(rgb))
                return turn, "model", round(confidence, 3)
            except Exception:  # a model that fails is not a reason to leave the frames as they are: the sky guess
                pass
        v = np.asarray(rgb, dtype=np.float32).mean(axis=2)
        sky = v > SKY * max(float(v.max()), 1e-6)
        h, w = sky.shape
        sides = {0: sky[: h // 4].mean(), 180: sky[-(h // 4) :].mean(), 90: sky[:, : w // 4].mean(), 270: sky[:, -(w // 4) :].mean()}  # the turn that brings that side up
        best = max(sides, key=sides.get)
        sure = sides[best] >= SKY_SHARE and sides[best] - sides[(best + 180) % 360] >= SKY_MORE
        return (best if sure else None), "sky", None

    def turned_by(self) -> dict:
        """Who turned each frame last, {"N": "auto" | "hand"}, from turns.json."""
        try:
            kept = json.loads((self.dir / TURNS_FILE).read_text())
        except (OSError, ValueError):
            return {}
        return {str(k): v for k, v in kept.items() if v in ("auto", "hand")} if isinstance(kept, dict) else {}

    def mark_turns(self, marks: dict) -> None:
        """Records who turned frames last: {frame: "auto" | "hand" | None (forgotten)}."""
        with self.lock:
            kept = self.turned_by()
            for n, who in marks.items():
                if who is None:
                    kept.pop(str(n), None)
                else:
                    kept[str(n)] = who
            tmp = self.dir / (TURNS_FILE + ".tmp")
            tmp.write_text(json.dumps(kept, indent=1))
            tmp.replace(self.dir / TURNS_FILE)

    def put_frame_settings(self, n: int, settings: dict, was: int | None = None) -> dict:
        """put_settings for a request of the page: a change of the turn is a turn by hand, which the automatic turn leaves alone.
        `was`: the turn the page last had from the server. The page sends all the settings of a frame, so one that has
        not yet heard of a turn made meanwhile (the automatic one, after the scan was shown) would put the old turn
        back with any other change: when the turn it sends is the one it had, the person did not turn the frame, and
        the turn kept here stays. The answer says it, and the page takes it."""
        with self.lock:
            before = self.settings(n)["rotation"]
            if was is not None and before != was and chain.clean(settings)["rotation"] == was:
                settings = {**settings, "rotation": before}
            out = self.put_settings(n, settings)
            if self.touched is not None:
                self.touched.add(n)  # the automatic turn at work leaves a frame the person is editing as it lies
            if out["rotation"] != before:
                self.mark_turns({n: "hand"})
        return out

    def turn_upright(self, undo: bool = False) -> dict:
        """Sets the turn of every frame the guess is sure of, but not of a frame turned by hand. Answers {"turns": {frame:
        the turn, or None when not sure}, "frames": {frame: {"by": "model" | "sky" | "hand", "confidence", "turned": whether
        the turn changed}}}. With `undo`: puts back the turns as they were before the last automatic turn of this scan
        (once; a frame turned since is left as it is), answers {"undone": [frames]}."""
        self.settled()  # the turn of a scan just opened ends first: the two do not write the turns and their undo at once
        if undo:
            before, self.turn_undo = self.turn_undo, {}
            done = []
            for n, (old, new, who) in sorted(before.items()):
                if self.settings(n)["rotation"] == new:
                    self.put_settings(n, {**self.settings(n), "rotation": old})
                    self.mark_turns({n: who})
                    done.append(n)
            return {"undone": done}
        out, frames_, undo_, by = {}, {}, {}, self.turned_by()
        for n in sorted(self.density):
            now = self.settings(n)["rotation"]
            if by.get(str(n)) == "hand":
                out[n], frames_[n] = now, {"by": "hand", "confidence": None, "turned": False}
                continue
            turn, how, confidence = self.upright_of(n)
            out[n] = turn
            changed = turn is not None and turn != now
            frames_[n] = {"by": how, "confidence": confidence, "turned": changed}
            if changed:
                undo_[n] = (now, turn, by.get(str(n)))
                self.put_settings(n, {**self.settings(n), "rotation": turn})
                self.mark_turns({n: "auto"})
        self.turn_undo = undo_
        return {"turns": out, "frames": frames_}

    def turn_new(self) -> list:
        """Puts upright the frames nobody has turned yet, when a scan is opened: a frame without a record in turns.json
        that still lies as scanned (turn 0) is asked about once, and with a sure answer it is turned and recorded as
        "auto" (also when the answer is "as it lies", so that it is not asked again). By the model only: the guess from
        the sky is for the button, where the person sees what it did. A frame turned by hand, or turned before there
        were records, is left alone; an unsure frame is asked again at the next opening. Returns the frames turned.
        The turns can be put back with Undo of the cut table."""
        if not AUTO_TURN or not auto_turn_chosen() or not orient.available():
            return []
        by, turned = self.turned_by(), []
        for n in sorted(self.density):
            if str(n) in by or self.settings(n)["rotation"] != 0:
                continue
            turn, how, _ = self.upright_of(n)
            if how != "model" or turn is None:
                continue
            # The scan may be on the screen already (_warm): what the person did while the model looked at the frame
            # stays. One lock over the check and the two writes, so that no save of the page falls between them.
            with self.lock:
                if (self.touched and n in self.touched) or self.settings(n)["rotation"] != 0 or str(n) in self.turned_by():
                    continue
                if turn:
                    self.turn_undo[n] = (0, turn, None)
                    self.put_settings(n, {**self.settings(n), "rotation": turn})
                    turned.append(n)
                    self.turned = self.turned + [n]
                self.mark_turns({n: "auto"})
        return turned

    def thumb(self, n: int, size: int = 240) -> bytes:
        """The frame from its preview, about `size` pixels wide before the turn (no more than the preview has)."""
        s = self.settings(n)
        key = (n, size, self.frame_key(n, self.look(s)))
        kept = self.thumbs.get(key)
        if kept is None:  # the same frame with the same settings is the same picture: every strip of the page asks for it
            d = self.density[n]
            k = max(1, round(d.shape[1] / size))
            kept = jpeg(np.rot90(self.render(n, negative.binned(d, k)), -s["rotation"] // 90), 85)
            if len(self.thumbs) > 200:
                self.thumbs.clear()
            self.thumbs[key] = kept
        return kept


MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
STAMP = re.compile(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-(.+))?$")


def scan_label(name: str, lines: int, width: int) -> str:
    """What the list shows for a scan folder: the date and time of YYYYMMDD-HHMMSS[-suffix], the resolution along the holder
    (from the line count), a wide pass and the suffix; a name that does not parse is shown as it is."""
    dpi = next((d for d in session.PASS_DPIS if session.pass_lines(d) == lines), None)
    what = [f"{dpi} dpi" + (" preview" if dpi == 300 else "") if dpi else f"{lines} lines"]
    if width > defects.WIDTH:
        what.append("10368 px")
    m = STAMP.fullmatch(name)
    if not m or not 1 <= int(m[2]) <= 12 or not 1 <= int(m[3]) <= 31 or int(m[4]) > 23 or int(m[5]) > 59:
        return " · ".join([name, *what])
    when = f"{int(m[3])} {MONTHS[int(m[2]) - 1]} {m[1]} {m[4]}:{m[5]}"
    return " · ".join([when, *what, *([m[7]] if m[7] else [])])


# The folder of each format of the export beside a scan, in <scan dir>/export/: two formats never write over each other.
EXPORT_FOLDERS = {"tiff-prophoto": "tiff-prophoto", "tiff": "tiff-srgb", "jpeg": "jpeg", "instagram": "instagram", "dng": "dng"}
EXPORT_EXT = {"tiff-prophoto": "tif", "tiff": "tif", "dng": "dng"}  # the others: jpg
# The bar of an export inside one frame (Scan.export_many, export_progress): up to where the rows of its develop fill it
# (the rest is the writing of its files), the same when its dust repair is still to be made, and where that repair ends.
EXPORT_ROWS, EXPORT_ROWS_MENDING, EXPORT_MENDED = 0.9, 0.1, 0.95


def folder_bytes(folder: Path) -> int:
    """The bytes of the files under `folder`."""
    total = 0
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def exports_inside(folder: Path, scans: Path) -> bool:
    """Whether exported files lie in the scan's folder: the export/ folder beside the pass holds files, or a folder
    the person chose for an export (the targets kept in the scans folder's editor.json) is inside it."""
    folder = folder.resolve()
    for root, _, names in os.walk(folder / "export"):
        if names:
            return True
    try:
        targets = json.loads((scans / PREFS_FILE).read_text()).get("export", {}).get("targets", [])
        chosen = [t["folder"] for t in targets if isinstance(t, dict) and t.get("folder")]
    except (OSError, ValueError, AttributeError, TypeError):
        chosen = []
    for text in chosen:
        try:
            Path(text).expanduser().resolve().relative_to(folder)
            return True
        except (ValueError, OSError):
            pass
    return False


def project_info(folder: Path, scans: Path) -> dict:
    """What the page asks before it offers to delete the scan open in `folder`."""
    return {"folder": str(folder), "name": folder.name, "bytes": folder_bytes(folder), "exports_inside": exports_inside(folder, scans)}


def delete_project(folder: Path | None, confirm, scans: Path, busy) -> tuple[int, dict]:
    """Removes the scan folder for good (shutil.rmtree): (status, document). Only the scan open, named by `confirm`, in a
    folder directly inside the scans folder, with the scanner idle, and no exported files inside it."""
    if folder is None:
        return 400, {"error": "No scan is open."}
    if busy:
        return 409, {"error": "The scanner is busy: delete the project when it is done."}
    folder = folder.resolve()
    if confirm != folder.name:
        return 400, {"error": "The name does not match the scan open."}
    if folder.parent != scans.resolve() or folder.is_symlink():
        return 400, {"error": "Only a scan directly inside the scans folder can be deleted."}
    if exports_inside(folder, scans):
        return 409, {"error": "Exported files lie inside this scan's folder: move them out first, or keep the project."}
    shutil.rmtree(folder)
    return 200, {"deleted": folder.name}


def folder_text(path: Path) -> str:
    """The folder with the home folder written as ~."""
    text, home = str(path), str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


LIST_PROBLEM = None  # why the folder of the scans could not be listed, when it could not


def lines_in(out: Path) -> None:
    """The station's word that every line of a pass is in pass.raw: the scan is made ready in the background while the
    holder comes back, and `Handler.open` takes it when the page asks for that scan. Called from the thread that reads
    the scanner, so nothing is done here but starting the work."""
    def work():
        try:
            mirror = bool(json.loads((out / "scan.json").read_text()).get("mirror"))
            scan = Scan(out.resolve(), mirror)
        except Exception:
            return  # opened the usual way when the pass is over
        Handler.early = scan
        scan.load()
    threading.Thread(target=work, daemon=True).start()


def scan_list() -> list:
    """The directories under SCANS that hold a pass.raw, newest first."""
    global LIST_PROBLEM
    out = []
    try:  # named, not globbed: a folder the system will not let the program list says so (a glob gives nothing, silently)
        inside = sorted((SCANS / name for name in os.listdir(SCANS)), reverse=True) if SCANS.is_dir() else []
        LIST_PROBLEM = None
    except OSError as e:
        inside, LIST_PROBLEM = [], f"{type(e).__name__}: {e.strerror or e}"
    for d in inside:
        raw = d / "pass.raw"
        if not raw.is_file():
            continue
        width = frames.pass_width(raw)
        lines = raw.stat().st_size // (width * 6)
        entry = {"name": d.name, "lines": lines, "label": scan_label(d.name, lines, width), "mirror": None}
        try:
            entry["mirror"] = bool(json.loads((d / "scan.json").read_text()).get("mirror"))
        except (OSError, ValueError):
            pass
        out.append(entry)
    return out


class BodyTooLarge(ValueError):
    """A request body outside the allowed size (answered 413)."""


class Handler(BaseHTTPRequestHandler):
    scan: Scan | None = None
    station: scanner.Station
    mirror = False  # the default for an opened scan that has no scan.json
    early = None    # the scan of a pass whose lines are all in, made while the holder is on its way back (lines_in)
    handed = None   # (key, Scan) opened for GET /api/scanner/negative (app/handover.py), not shown by the page
    handed_lock = threading.Lock()
    cut_lock = threading.Lock()  # a change of the cut and the scan opened for it: one at a time (cut_route)

    def log_message(self, *args):
        pass

    def send(self, body: bytes, kind: str, status: int = 200, headers: dict | None = None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        if "Cache-Control" not in (headers or {}):
            self.send_header("Cache-Control", "no-cache")
        for k, v in (headers or {}).items():
            self.send_header(k, str(v))
        self.end_headers()
        self.wfile.write(body)

    def json(self, obj, status: int = 200):
        self.send(json.dumps(obj).encode(), "application/json", status)

    def body(self) -> dict:
        """The JSON object a request carries ({} for none)."""
        try:
            length = int(self.headers.get("Content-Length", 0))
        except ValueError:
            raise ValueError("bad Content-Length") from None
        limit = MARKS_LIMIT if self.command == "PUT" and urlparse(self.path).path.startswith("/api/dust/marks/") else BODY_LIMIT
        if length < 0 or length > limit:
            self.close_connection = True  # the body is not read: the connection cannot be reused
            raise BodyTooLarge(f"the body must be 0 to {limit} bytes")
        obj = json.loads(self.rfile.read(length) or b"{}")
        if not isinstance(obj, dict):
            raise ValueError("the body must be a JSON object")
        return obj

    def route(self, method: str):
        url = urlparse(self.path)
        parts = url.path.strip("/").split("/")
        query = {k: v[0] for k, v in parse_qs(url.query).items()}
        scan = self.scan
        if parts[0] != "api":
            name = "index.html" if url.path == "/" else url.path.lstrip("/")
            path = (STATIC / name).resolve()
            if STATIC not in path.parents or not path.is_file():
                return self.json({"error": "not found"}, 404)
            body = path.read_bytes()
            if path.suffix == ".html":  # the look the person chose is in the page from its first paint
                body = body.replace(b'data-look="mac"', f'data-look="{look_chosen()}"'.encode(), 1)
            return self.send(body, TYPES.get(path.suffix, "application/octet-stream"))
        if parts[1:2] == ["scanner"]:
            return self.scanner_route(method, parts[2:], query)
        if parts[1:] == ["raw", "crop.jpg"] and method == "GET":
            return self.raw_crop(query)
        if parts[1:2] == ["dust"]:
            return dust.route(self, method, parts[2:], scan)
        if parts[1:] == ["project"] and method == "GET":
            if scan is None:
                return self.json({"error": "No scan is open."}, 404)
            return self.json(project_info(scan.dir, SCANS))
        if parts[1:] == ["project", "delete"] and method == "POST":
            status, doc = delete_project(scan.dir if scan is not None else None, self.body().get("confirm"), SCANS,
                                         Handler.station.snapshot().get("busy"))
            if status == 200:
                Handler.scan = Handler.early = None
                Handler.station.new_strip()
            return self.json(doc, status)
        if parts[1:] == ["prefs"] and method in ("GET", "PUT"):
            return self.prefs(method)
        if parts[1:] == ["infrared"] and method == "GET":  # for the settings: whether infrared is offered here, and the choice
            station = getattr(Handler, "station", None)
            return self.json(infrared_offer(station.snapshot().get("model") if station else None, scan))
        if parts[1:] == ["scans"] and method == "GET":
            return self.json(scan_list())
        if parts[1:] == ["scans", "folder"] and method == "GET":
            scan_list()
            return self.json({"path": folder_text(SCANS), "full": str(SCANS), "reveal": True, "manager": desktop.FILE_MANAGER, "problem": LIST_PROBLEM,
                              "default": folder_text(DEFAULT_SCANS) if DEFAULT_SCANS else None, "kept": SETTINGS_FILE is not None})
        if parts[1:] == ["scans", "folder"] and method == "POST":
            return self.scans_folder(self.body())
        if parts[1:] == ["reveal"] and method == "POST":
            return self.reveal(self.body())
        if parts[1:] == ["update"] and method == "GET":  # the newest release on GitHub against this program (support.py)
            return self.json(support.check_update(force=query.get("force") == "1"))
        if parts[1:] == ["link"] and method == "POST":  # one of the project's own pages in the person's browser
            return self.json({"ok": True}) if support.open_link(str(self.body().get("which"))) else self.json({"error": "no such link"}, 400)
        if parts[1:] == ["report"] and method == "POST":  # a zip for an issue, shown in the Finder; nothing is sent
            path = support.report(Handler.station.snapshot())
            support.reveal(path)
            return self.json({"path": folder_text(path), "name": path.name})
        if parts[1:] == ["calibration"] and method == "GET":
            return self.json(self.calibration())
        if parts[1:] == ["calibration", "from-scan"] and method == "POST":
            return self.calibrate_from(self.body())
        if parts[1:] == ["film"] and method == "POST":
            film = self.body().get("film")
            if film not in FILMS:
                return self.json({"error": "film: one of " + ", ".join(FILMS)}, 400)
            anew = Handler.scan is not None and Handler.scan.set_film(film)
            if anew:  # the numbers of a positive are not those of a negative: the scan is opened anew with them
                Handler.scan = Scan(Handler.scan.dir, Handler.scan.mirror)
                threading.Thread(target=Handler.scan.load, daemon=True).start()
            return self.json({"film": film, "anew": anew})
        if parts[1:] == ["open"] and method == "POST":
            return self.open(self.body())
        if parts[1:] == ["open-folder"] and method == "POST":
            return self.open_folder(self.body())
        if parts[1:] == ["export-folder"] and method == "POST":
            return self.export_folder(self.body())
        if parts[1:] == ["cut", "holder"] and method == "POST":
            return self.holder_changed()
        if scan is None:
            return self.json({"error": "no scan"}, 503)
        if parts[1:] == ["scan"] and method == "GET":
            return self.json(scan.info())
        # a frame that can be shown (Scan.info) answers what the Edit window asks of it while the others are made
        early = len(parts) == 4 and parts[1] == "frame" and parts[2].isdigit() and int(parts[2]) in scan.density
        # a cut changed again while the last one is still made: taken at once, the newer opening takes the other's place
        early = early or (parts[1:] == ["cut"] and method == "POST" and scan.total > 0 and not scan.error)
        if not scan.ready and not early:
            return self.json({"error": "not ready"}, 503)
        if parts[1:2] == ["cut"] and len(parts) <= 3:
            return self.cut_route(method, parts[2:])
        if parts[1:] == ["upright"] and method == "POST":
            return self.json(scan.turn_upright(undo=self.body().get("undo") is True))
        if parts[1:] == ["strip.jpg"]:
            return self.send(scan.table_jpg(query.get("look") == "raw") if query.get("size") == "table" else scan.strip_jpg, "image/jpeg")
        if len(parts) == 4 and parts[1] == "frame" and parts[2].isdigit() and int(parts[2]) in scan.density:
            n, what = int(parts[2]), parts[3]
            if what == "density" and "crop" in query:  # a part at full size: crop=u0,v0,u1,v1
                try:
                    d, rect = scan.density_crop(n, *(float(v) for v in query["crop"].split(",")[:4]))
                except (TypeError, ValueError) as e:
                    return self.json({"error": str(e)}, 400)
                body = np.round(np.clip(d, 0, 1) * 65535).astype("<u2").tobytes()
                return self.send(body, "application/octet-stream", headers={"X-Width": d.shape[1], "X-Height": d.shape[0], "X-Rect": ",".join(repr(v) for v in rect)})
            if what == "density":
                d = scan.level(n, qint(query, "level", 0, 0, 3))
                body = np.round(d * 65535).astype("<u2").tobytes()
                return self.send(body, "application/octet-stream", headers={"X-Width": d.shape[1], "X-Height": d.shape[0]})
            if what == "sharpness":
                return self.json(scan.sharpness(n))
            if what == "optisave":  # how large OptiSave would write the frame
                return self.json(scan.optisave(n))
            if what == "noise":
                return self.json(scan.noise(n))
            if what == "thumb.jpg":
                return self.send(scan.thumb(n, qint(query, "size", 240, 60, 4096)), "image/jpeg")
            if what == "settings":
                if method == "PUT":  # ?was=: the turn the page had (put_frame_settings)
                    return self.json(scan.put_frame_settings(n, self.body(), int(query["was"]) if query.get("was", "").isdigit() else None))
                return self.json(scan.settings(n))
            if what == "detail.jpg":
                try:
                    settings = json.loads(query["settings"]) if "settings" in query else scan.settings(n)
                    kind = query.get("for")  # the view that asks: a newer request of the same view takes this one's place
                    if "fit" in query:
                        body = scan.detail_fit(n, settings, qint(query, "fit", None, 16, 16384), kind)
                    else:
                        body = scan.detail_crop(n, settings, qfloat(query, "x", 0.5), qfloat(query, "y", 0.5),
                                                qint(query, "w", 900, 16, 4096), qint(query, "h", 900, 16, 4096), kind)
                except Superseded:  # the page has asked for another picture since, and dropped this request
                    return self.json({"error": "superseded"}, 409)
                except (ValueError, KeyError) as e:
                    return self.json({"error": str(e)}, 400)
                return self.send(body, "image/jpeg")
            if what == "pixel":
                d = scan.level(n, qint(query, "level", 0, 0, 3))
                # x, y in texel units of that level, a texel's centre at +0.5: bilinear, as the GPU samples
                x, y = qfloat(query, "x", None), qfloat(query, "y", None)
                settings = json.loads(query["settings"]) if "settings" in query else None  # instead of the saved ones
                if not (0 <= y <= d.shape[0] and 0 <= x <= d.shape[1]):
                    return self.json({"error": "outside"}, 400)
                x, y = x - 0.5, y - 0.5
                x0, y0 = int(np.floor(x)), int(np.floor(y))
                fx, fy = x - x0, y - y0
                at = lambda yy, xx: d[min(max(yy, 0), d.shape[0] - 1), min(max(xx, 0), d.shape[1] - 1)]
                top = at(y0, x0) * (1 - fx) + at(y0, x0 + 1) * fx
                bottom = at(y0 + 1, x0) * (1 - fx) + at(y0 + 1, x0 + 1) * fx
                space = query.get("space", "srgb")
                if space not in ("srgb", "p3", "p3proof"):
                    return self.json({"error": "space: srgb, p3 or p3proof"}, 400)
                rgb = chain.to_bytes(scan.render(n, top * (1 - fy) + bottom * fy, settings, space)).tolist()
                return self.json({"x": x + 0.5, "y": y + 0.5, "rgb": rgb})
        if parts[1:] == ["export"] and method == "GET":  # how far the running export is
            return self.json(scan.export_progress())
        if parts[1:] == ["export", "preview"] and method == "GET":
            try:
                options = export_options(query)
                n = qint(query, "frame", None, 1, 1 << 30)
                if n not in scan.density:
                    raise ValueError("no such frame")
                size = qint(query, "size", PREVIEW, 0, 1 << 16)
            except ValueError as e:
                return self.json({"error": str(e)}, 400)
            body, state = scan.preview(n, options["format"], options["border"], options["fit"], options["margin"], options["margin_colour"], size)
            return self.send(body, "image/jpeg", headers={"X-Dust": state} if state else None)
        if parts[1:] == ["export"] and method == "POST":
            options = self.body()
            scan.settled()  # an export asked for in the first seconds of a scan: its frames are turned first
            try:
                opts = export_options(options)
            except ValueError as e:
                return self.json({"error": str(e)}, 400)
            fmt = opts["format"]
            wanted = options.get("frames") or sorted(scan.density)
            wanted = [int(n) for n in wanted]
            if any(n not in scan.density for n in wanted):
                return self.json({"error": "no such frame"}, 400)
            into = None
            if options.get("folder"):
                into = Path(str(options["folder"])).expanduser()
                if not into.is_absolute() or not into.is_dir():
                    return self.json({"error": f"The export folder is not there: {options['folder']}. Choose another."}, 400)
            started = time.time()
            if "targets" in options:  # every format in one go: a frame is developed once for all of them (Scan.export_many)
                targets = options["targets"]
                try:
                    if not isinstance(targets, list) or not targets or not all(isinstance(t, dict) for t in targets):
                        raise ValueError("targets: a list of formats with their options")
                    many = [{**export_options(t), "into": None} for t in targets]
                except ValueError as e:
                    return self.json({"error": str(e)}, 400)
                for t, m in zip(targets, many):
                    if t.get("folder"):
                        m["into"] = Path(str(t["folder"])).expanduser()
                        if not m["into"].is_absolute() or not m["into"].is_dir():
                            return self.json({"error": f"The export folder is not there: {t['folder']}. Choose another."}, 400)
                results = scan.export_many(wanted, many)
                if results is None:
                    return self.json({"error": "an export is running"}, 409)
                out = {"results": results, "seconds": round(time.time() - started, 1)}
                if scan.export_dust["repaired"] or scan.export_dust["unrepaired"]:
                    out["dust"] = scan.export_dust
                return self.json(out)
            scan.export_note = ""
            files = scan.export(wanted, fmt, opts["border"], into, opts["fit"], opts["margin"], opts["margin_colour"], opts["optisave"])
            if files is None:
                return self.json({"error": "an export is running"}, 409)
            out = {"files": files, "seconds": round(time.time() - started, 1)}
            if scan.export_note:
                out["note"] = scan.export_note
            if opts["optisave"]:
                out["optisave"] = scan.export_saved
            if scan.export_dust["repaired"] or scan.export_dust["unrepaired"]:
                out["dust"] = scan.export_dust
            return self.json(out)
        return self.json({"error": "not found"}, 404)

    def scanner_route(self, method: str, parts: list, query: dict):
        station = self.station
        if method == "GET" and parts == []:
            return self.json(station.snapshot())  # what is stored; never touches USB
        if method == "GET" and parts == ["plan"] and "scan" in query:  # the frames of the preview named (NegPy's backend)
            if not scanner.plain_name(query["scan"]):
                return self.json({"error": "Which preview?"}, 400)
            plan = station.plan(station.scans / query["scan"])
            return self.json({**plan, "mirror": handover.side(station.scans / query["scan"])})
        if method == "GET" and parts == ["negative"]:  # a frame as a linear 16-bit TIFF for another program (NegPy)
            return self.negative(query)
        if method == "GET" and parts == ["plan"]:  # the frames of the open scan, when it is a preview; reads its file only
            return self.json(station.plan(Handler.scan.dir) if Handler.scan is not None else {"error": "No scan is open."})
        if method == "GET" and parts == ["strip"]:
            fine = query.get("fine") == "1"  # the picture the Scan window shows large
            if "changed_after" in query:  # the rows a later pass of a frame rewrote after that revision: one span
                revision, first, rows = station.strip_changes(int(query["changed_after"]), fine)
            else:
                first, rows, revision = station.strip_view(int(query.get("since", 0)), fine)
            body = rows.astype("<u2").tobytes()
            return self.send(body, "application/octet-stream",
                             headers={"X-First": first, "X-Rows": len(rows), "X-Width": rows.shape[1], "X-Revision": revision})
        if method == "POST" and len(parts) == 1:
            if parts[0] == "cancel":  # {"eject": true}: the holder comes out after the stopped pass (the Eject button)
                station.cancel(eject=(self.body() or {}).get("eject") is True)
                return self.json(station.snapshot(), 202)
            if parts[0] == "new-strip":  # the scan open is put away too: the windows start empty
                if not station.new_strip():
                    return self.json({"error": "The scanner is busy: try again when it is done."}, 409)
                Handler.scan = Handler.early = None
                return self.json(station.snapshot())
            jobs = {"connect": station.connect, "prepare": station.prepare, "start": station.start, "load": station.load, "eject": station.eject,
                    "calibrate": station.calibrate}
            if parts[0] == "scan":
                options = self.body()
                if isinstance(options, dict) and "mirror" not in options:  # another program (NegPy): the side chosen last here
                    options["mirror"] = handover.last_side(station.scans)
                accepted = station.scan(options)
            elif parts[0] == "frames":
                options = self.body()
                if isinstance(options, dict) and "mirror" not in options and scanner.plain_name(options.get("name")):
                    found = handover.side(station.scans / options["name"])  # the frames lie as on their preview
                    options["mirror"] = handover.last_side(station.scans) if found is None else found
                accepted = station.scan_frames(options)
            elif parts[0] in jobs:
                accepted = jobs[parts[0]]()
            else:
                return self.json({"error": "not found"}, 404)
            return self.json(station.snapshot(), 202 if accepted else 409)
        return self.json({"error": "not found"}, 404)

    def negative(self, query: dict):
        """GET /api/scanner/negative?scan=NAME&frame=N: frame N on the film of the scan NAME as a linear 16-bit TIFF
        (app/handover.py), for another program that develops it itself (NegPy). A preview is cut from its plan; a scan of
        frames as the DNG export cuts it. 409 while a job still writes into that scan."""
        station = self.station
        name, number = query.get("scan"), query.get("frame", "")
        if not scanner.plain_name(name) or not number.isdigit() or int(number) < 1:
            return self.json({"error": "scan=NAME&frame=N (from 1) are needed"}, 400)
        folder, number = station.scans / name, int(number)
        if not (folder / "pass.raw").is_file():
            return self.json({"error": f"There is no scan {name}."}, 404)
        now = station.snapshot()
        if now["busy"] and now["folder"] and Path(now["folder"]).resolve() == folder.resolve():
            return self.json({"error": "The scanner is still writing this scan."}, 409)
        try:
            about = json.loads((folder / "scan.json").read_text())
        except (OSError, ValueError):
            about = {}
        try:
            if about.get("dpi") == scanner.meter.PRESCAN_DPI and "frames" not in about:
                plan = station.plan(folder)
                if "error" in plan:
                    return self.json({"error": plan["error"]}, 409)
                words, dpi = handover.frame_of_preview(folder, plan, number)
            else:
                words, dpi = handover.frame_of_scan(self.handed_scan(folder), number)
        except KeyError as e:
            return self.json({"error": str(e.args[0])}, 404)
        except RuntimeError as e:
            return self.json({"error": str(e)}, 500)
        return self.send(handover.tiff_bytes(words, dpi), "image/tiff", headers={"X-Dpi": dpi, "X-Frame": number})

    def handed_scan(self, folder: Path) -> "Scan":
        """The scan in `folder`, opened and ready: the one the page has open when it is that one, else one opened here
        (kept while its files stay as they are). RuntimeError when it does not open."""
        shown = Handler.scan
        if shown is not None and shown.dir.resolve() == folder.resolve() and shown.ready:
            shown.settled()
            return shown
        key = tuple((folder / f).stat().st_mtime_ns if (folder / f).exists() else 0 for f in ("pass.raw", "scan.json", "cut.json"))
        with Handler.handed_lock:
            if Handler.handed and Handler.handed[0] == (str(folder.resolve()), key):
                return Handler.handed[1]
            scan = Scan(folder, bool(handover.side(folder)))
            scan.load()
            if not scan.ready:
                raise RuntimeError(scan.error or f"The scan {folder.name} did not open.")
            scan.settled()  # its frames are handed on turned, as when the turn came before `ready`
            Handler.handed = ((str(folder.resolve()), key), scan)
            return scan

    def raw_crop(self, query: dict):
        """GET /api/raw/crop.jpg?source=live|scan&line=L&pixel=P&lines=N&pixels=M&step=S[&v=...]: a part of the raw negative (the
        pass as the sensor read it) at full resolution, a JPEG ceil(pixels/step) x ceil(lines/step), lines running down.
        line/lines are lines of the pass, pixel/pixels columns as displayed (flipped when the scan's mirror is on), so a crop lies
        over the same place of the raw base picture. Clamped to the pass (X-Line, X-Pixel, X-Lines, X-Pixels say what came back);
        400 for a bad parameter or more than 2048 output pixels a side.
        source=scan: the open scan, in the look of strip.jpg?size=table&look=raw (gains, same white, colours from their own
        lines); 409 when none is open or it is not ready. source=live: the pass the scanner is making or made last, value/65535 with
        gamma 1/2.2, each colour from its own line (frames.shift, colours_aligned); 404 when there is no such
        pass or the region has no lines yet. Cacheable only for a scan, and only with `v`."""
        try:
            source = query["source"]
            numbers = {k: int(query.get(k, default)) for k, default in
                       (("line", 0), ("pixel", 0), ("lines", 256), ("pixels", 256), ("step", 1))}
        except KeyError:
            return self.json({"error": "source=live|scan is needed"}, 400)
        if source not in ("live", "scan"):
            return self.json({"error": "source must be live or scan"}, 400)
        line, pixel, lines, pixels, step = (numbers[k] for k in ("line", "pixel", "lines", "pixels", "step"))
        if source == "scan":
            scan = Handler.scan
            if scan is None or not scan.ready:
                return self.json({"error": "No scan is open." if scan is None else "The scan is not ready."}, 409)
            body, got = scan.raw_crop(line, pixel, lines, pixels, step)
            if body is None:
                return self.json({"error": "That region holds no lines of the pass."}, 404)
            headers = {"X-Have-Lines": scan.pass_lines(), "X-Dpi": scan.dpi, "X-Width": scan.width,
                       "Cache-Control": "max-age=3600" if "v" in query else "no-store"}
        else:
            live = self.station.raw_pass()
            if live is None:
                return self.json({"error": "There is no pass whose raw lines can be served."}, 404)
            have = self.station.raw_window(0, 0)[3]
            window = crop_window(line, pixel, lines, pixels, step, have, live["width"])
            rows, more = None, False
            lag = frames.shift(live["dpi"])  # red and green lag behind blue: the lines below the region are read with it
            if window is not None:
                rows, at, more, have = self.station.raw_window(window[0], window[2] + max(lag), step)
            if rows is None or not len(rows):
                return self.json({"error": "The region holds no lines yet.", "have_lines": have}, 404)
            line, pixel, lines, pixels = window
            lines = min(lines - (at - line), len(rows) * step)  # the part of the region that has its lines (raw_window)
            if lines < 1:
                return self.json({"error": "The region holds no lines yet.", "have_lines": have}, 404)
            line, count = at, -(-lines // step)
            cols = np.arange(pixel, pixel + pixels, step)
            cols = live["width"] - 1 - cols if live["mirror"] else cols
            picture = colours_aligned(rows[:, cols], lag, step, count)
            body = jpeg(np.clip(picture.astype(np.float32) / 65535, 0, 1) ** (1 / 2.2), 90)
            got = {"line": line, "pixel": pixel, "lines": lines, "pixels": pixels}
            headers = {"X-Have-Lines": have, "X-Dpi": live["dpi"], "X-Width": live["width"], "Cache-Control": "no-store",
                       **({"X-More": 1} if more else {})}  # lines of the region are still to come: the page asks again
        headers.update({"X-Line": got["line"], "X-Pixel": got["pixel"], "X-Lines": got["lines"], "X-Pixels": got["pixels"]})
        return self.send(body, "image/jpeg", headers=headers)

    def prefs(self, method: str):
        """What the person chose in the page (keys, panels, the options of the scanner): one JSON object, kept in the scans
        folder, because the page's own storage does not outlive the address the application serves it from."""
        path = SCANS / PREFS_FILE
        if method == "PUT":
            text = json.dumps(self.body(), indent=1)
            if len(text) > PREFS_LIMIT:
                return self.json({"error": "too large"}, 400)
            path.parent.mkdir(parents=True, exist_ok=True)
            scanner.write_atomic(path, text)
            return self.json({"ok": True})
        try:
            doc = json.loads(path.read_text())
        except (OSError, ValueError):
            doc = {}
        return self.json(doc if isinstance(doc, dict) else {})

    def scans_folder(self, body: dict):
        """Another folder for the scans: body["path"], or "default" (DEFAULT_SCANS), or the folder the person picks in
        the dialog of macOS. The editor's choices and the scanner's calibration go along when the new folder has none
        of its own; the scans stay where they are. Kept in SETTINGS_FILE for the next start. Not while the scanner works."""
        global SCANS
        station = Handler.station
        busy = {"error": "The scanner is busy: choose the folder when it is done."}
        if station is not None and station.snapshot()["busy"]:
            return self.json(busy, 409)
        if body.get("default"):
            if DEFAULT_SCANS is None:
                return self.json({"error": "no default folder here"}, 400)
            folder = DEFAULT_SCANS
        elif body.get("path"):
            folder = Path(str(body["path"])).expanduser()
        else:
            try:
                folder = desktop.choose_folder("Folder for the scans")
            except desktop.NoDialog as e:
                return self.json({"error": str(e)}, 501)
            if folder is None:
                return self.json({"cancelled": True})
        if not folder.is_absolute():
            return self.json({"error": "not a folder: " + str(folder)}, 400)
        try:
            folder.mkdir(parents=True, exist_ok=True)
            probe = folder / ".optiscan-write-test"
            probe.write_bytes(b"")
            probe.unlink()
        except OSError as e:
            return self.json({"error": f"Cannot write into {folder_text(folder)}: {e.strerror or e}"}, 400)
        folder = folder.resolve()
        if station is not None and not station.set_scans(folder):  # a job began while the dialog was open
            return self.json(busy, 409)
        missed = []
        for name in (PREFS_FILE, scanner.CALIBRATION_FILE):  # the page's choices and the calibration go along
            if (SCANS / name).is_file() and not (folder / name).exists():
                tmp = folder / (name + ".tmp")
                try:
                    shutil.copy2(SCANS / name, tmp)
                    tmp.replace(folder / name)
                except OSError:
                    missed.append(name)
        SCANS = scanner.SCANS = folder
        kept = False
        if SETTINGS_FILE is not None:
            try:
                SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
                doc = json.loads(SETTINGS_FILE.read_text()) if SETTINGS_FILE.is_file() else {}
                doc = doc if isinstance(doc, dict) else {}
                doc["scans"] = str(folder)
                scanner.write_atomic(SETTINGS_FILE, json.dumps(doc, indent=1))
                kept = True
            except (OSError, ValueError):
                pass
        return self.json({"path": folder_text(folder), "full": str(folder), "kept": kept, "not_copied": missed})

    def reveal(self, body: dict | None = None):
        """Shows a folder in the file manager: body["path"] (a scan, a folder of the export), else the scans folder."""
        if (body or {}).get("path"):
            d = Path(str(body["path"])).expanduser()
            if not d.is_absolute() or not d.is_dir():
                return self.json({"error": "not there (yet): " + str(body["path"])}, 404)
            if (d / "Contents" / "Info.plist").exists():  # an application or another bundle: open would start it
                return self.json({"error": "not a folder to show: " + str(d)}, 400)
        else:
            d = SCANS
            if not d.is_dir():
                return self.json({"error": "the scans folder does not exist yet"}, 404)
        desktop.show_folder(d)
        return self.json({"path": folder_text(d)})

    def calibration(self) -> dict:
        """The stored calibration of the scanner ({} when there is none) and, as "applied", the date of the one the open scan uses."""
        doc = defects.load(SCANS / scanner.CALIBRATION_FILE)
        if not doc:
            return {}
        scan = self.scan
        return {**doc, "applied": scan.calibration["date"] if scan is not None and scan.calibration else None,
                "scan": scan.dir.name if scan is not None else None}

    def holder_changed(self):
        """POST /api/cut/holder: the holder was named anew on the page (editor.json "holder"). The open scan is opened
        again, so its frames are found with that holder at once, unless its windows were set in Cut (a cut of the
        person's, Auto crop included): those stay. {"recut": true} when the scan is opened again."""
        scan = Handler.scan
        if scan is None or scan.cut or scan.holder == scanner.holder_choice(SCANS):
            return self.json({"recut": False, "kept": scan is not None and bool(scan.cut)})
        Handler.scan = Scan(scan.dir, scan.mirror)
        threading.Thread(target=Handler.scan.load, daemon=True).start()
        return self.json({"recut": True, "kept": False})

    def cut_route(self, method: str, parts: list):
        """GET /api/cut: the windows in force; POST /api/cut {"windows", "origin"?}: the person's windows; DELETE /api/cut or
        POST /api/cut/reset: the found ones. A change opens the scan again, which makes the pictures of the new windows."""
        scan = self.scan
        if method == "GET" and not parts:
            return self.json(scan.cut_info())
        moved = None
        body = self.body() if method == "POST" and (not parts or parts == ["auto"]) else None
        # One change at a time, from the scan in force when its turn comes: two that crossed would each open a scan of
        # their own, and the one left behind (not dropped) would go on, write its cache and take the other's away.
        with Handler.cut_lock:
            scan = Handler.scan
            if scan is None or not scan.total or scan.error:  # opened anew since this request came: asked again (cut.js)
                return self.json({"error": "not ready"}, 503)
            # An export or a dust job reads this scan's windows and frame settings while it runs; a cut would change them under it
            marks = getattr(scan, "dust_marks", None)
            if scan.export_lock.locked() or (marks is not None and (marks.job["running"] or marks.mending.locked())):
                return self.json({"error": "An export or a dust repair is running: the cut can change once it has ended."}, 409)
            if method == "POST" and not parts:
                try:
                    was = [tuple(w) for w in scan.windows]
                    scan.put_cut(body.get("windows"), body.get("origin"))
                    now = Scan.cut_of(scan.dir) or []
                    moved = [n for n, w in enumerate(now, 1) if n > len(was) or w != was[n - 1]]  # the frames whose picture is another now
                except ValueError as e:
                    return self.json({"error": str(e)}, 400)
            elif method == "POST" and parts == ["auto"]:
                if not scan.ready:
                    return self.json({"error": "not ready"}, 503)
                try:
                    said = scan.auto_cut(body.get("trim", 0))
                except ValueError as e:
                    return self.json({"error": str(e)}, 400)
                self.recut(scan)
                return self.json({"ok": True, **said})
            elif (method == "DELETE" and not parts) or (method == "POST" and parts == ["reset"]):
                if not scan.ready:
                    return self.json({"error": "not ready"}, 503)
                scan.reset_cut()
            else:
                return self.json({"error": "not found"}, 404)
            self.recut(scan, moved)
        return self.json({"ok": True})

    @staticmethod
    def recut(scan: "Scan", moved: list | None = None) -> None:
        """The scan opened again after its cut was changed: what is left of the old opening is given up (Scan.dropped),
        the new one reads back the previews of the windows that stayed (Scan(prior=)) and begins with the frames in
        `moved`."""
        scan.dropped = True
        new = Scan(scan.dir, scan.mirror, prior=scan)
        new.first = list(moved or [])
        Handler.scan = new
        threading.Thread(target=new.load, daemon=True).start()

    def calibrate_from(self, body: dict):
        """Makes the calibration from the dark and white lines of a stored scan and opens the scan again with it."""
        d, bad = self.folder_of(body)
        if bad:
            return self.json({"error": bad[0]}, bad[1])
        name = d.name if body.get("path") else str(body["name"])
        if not d.is_dir():
            return self.json({"error": "no such scan"}, 404)
        raw = d / "pass.raw"
        if raw.is_file() and frames.pass_width(raw) != defects.WIDTH:
            return self.json({"error": "This pass has lines of another width; the calibration is for 5184 pixels."}, 400)
        try:
            doc = self.station.store_calibration(d, name)
        except ValueError as e:
            return self.json({"error": str(e)}, 400)
        scan = self.scan
        if scan is not None:  # the open scan is made again with the new columns left out
            Handler.scan = Scan(scan.dir, scan.mirror)
            threading.Thread(target=Handler.scan.load, daemon=True).start()
        return self.json({**doc, "applied": None})

    @staticmethod
    def folder_of(body: dict):
        """(directory, None) for the scan a request names: "name" is a folder of SCANS, "path" any folder; (None, (message, status))
        when it names nothing usable."""
        if body.get("path"):
            d = Path(str(body["path"])).expanduser()
            if not d.is_absolute() or not d.is_dir():
                return None, ("not a folder: " + str(body["path"]), 400)
            return d, None
        name = str(body.get("name", ""))
        if not name or name in (".", "..") or "/" in name or "\\" in name or "\0" in name:
            return None, ("bad name", 400)
        return SCANS / name, None

    def open_folder(self, body: dict):
        """Opens a folder that need not be in the scans folder: the one in body["path"], or, without it, the one the person picks
        in a dialog (a cancelled dialog is a quiet answer, not an error)."""
        if not body.get("path"):
            try:
                picked = desktop.choose_folder("Folder of a scan (with pass.raw)")
            except desktop.NoDialog as e:
                return self.json({"error": str(e)}, 501)
            if picked is None:
                return self.json({"cancelled": True})
            body = {**body, "path": str(picked)}
        return self.open(body)

    def export_folder(self, body: dict):
        """A dialog for choosing a folder for the exports: {"path", "text"} of the folder picked,
        {"cancelled": true} when the dialog was closed."""
        try:
            d = desktop.choose_folder("Folder for the exported frames")
        except desktop.NoDialog as e:
            return self.json({"error": str(e)}, 501)
        if d is None:
            return self.json({"cancelled": True})
        return self.json({"path": str(d), "text": folder_text(d)})

    def open(self, body: dict):
        """Makes the named scan (or the folder at "path") the one the editor serves."""
        d, bad = self.folder_of(body)
        if bad:
            return self.json({"error": bad[0]}, bad[1])
        if not (d / "pass.raw").is_file():
            if (d / "sensor.raw").is_file():
                return self.json({"error": "This folder holds a wide pass that was not developed (sensor.raw, no pass.raw). That kind is not opened yet."}, 404)
            if (d / "strip.tif").is_file():
                return self.json({"error": "This folder holds only strip.tif. That kind is not opened yet."}, 404)
            return self.json({"error": "no pass.raw in that scan"}, 404)
        mirror = body.get("mirror")
        if mirror is None:
            try:
                mirror = bool(json.loads((d / "scan.json").read_text()).get("mirror"))
            except (OSError, ValueError):
                mirror = Handler.mirror
        else:  # the person turned the film over in the page: the scan keeps it
            try:
                kept = json.loads((d / "scan.json").read_text())
            except (OSError, ValueError):
                kept = {}
            if kept.get("mirror") != bool(mirror):
                scanner.write_atomic(d / "scan.json", json.dumps({**kept, "mirror": bool(mirror)}, indent=1))
        early, Handler.early = Handler.early, None
        if early is not None and early.dir == d.resolve() and early.mirror == bool(mirror) and not early.error:
            Handler.scan = early  # made while the holder was on its way back: ready, or nearly
        else:
            scan = Scan(d.resolve(), bool(mirror))
            Handler.scan = scan
            threading.Thread(target=scan.load, daemon=True).start()
        return self.json({"name": d.name, "path": str(d.resolve()), "mirror": bool(mirror)})

    def do_GET(self):
        self.guarded("GET")

    def do_POST(self):
        self.guarded("POST")

    def do_DELETE(self):
        self.guarded("DELETE")

    def do_PUT(self):
        self.guarded("PUT")

    def guarded(self, method):
        # Only this machine's own page: a page of another site open in a browser could otherwise post to the scanner.
        host, origin = self.headers.get("Host", ""), self.headers.get("Origin")
        port = self.server.server_address[1]
        if host not in (f"127.0.0.1:{port}", f"localhost:{port}") or (origin and urlparse(origin).netloc != host):
            return self.json({"error": "not from this page"}, 403)
        try:
            self.route(method)
        except BodyTooLarge as e:
            self.reply_error(str(e), 413)
        except (KeyError, ValueError, TypeError, IndexError, AttributeError) as e:  # what the request carried was not usable
            self.reply_error(str(e) or type(e).__name__, 400)
        except (BrokenPipeError, ConnectionResetError):  # the page went away before the answer (a reload): nothing to say, nobody to say it to
            pass
        except OSError as e:  # a folder that cannot be written or read: said, not a connection dropped
            self.reply_error(f"{e.strerror or type(e).__name__}: {e.filename or e}", 500)
        except Exception as e:  # a fault of the server: answered and written to stderr, not a dropped connection
            traceback.print_exc()
            self.reply_error(f"{type(e).__name__}: {e}", 500)

    def reply_error(self, message: str, status: int):
        # into the log (support.start_log): what was asked and why it was refused or failed
        print(f"{time.strftime('%H:%M:%S')} {self.command} {self.path.split('?')[0]} -> {status} {message}", file=sys.stderr, flush=True)
        try:
            self.json({"error": message}, status)
        except OSError:
            pass  # the page went away


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("scan", type=Path, nargs="?", help="scan directory with pass.raw (none: the page offers a list)")
    parser.add_argument("--mirror", action="store_true", help="the film lay the other side up (for a scan without scan.json)")
    parser.add_argument("--port", type=int, default=8135)
    parser.add_argument("--simulate", type=Path, metavar="PASS_RAW", help="no scanner: replay this stored pass instead")
    parser.add_argument("--simulate-preview", type=Path, metavar="PASS_RAW", help="with --simulate: the stored 300 dpi pass that a Preview replays")
    parser.add_argument("--scans", type=Path, metavar="DIR", help="keep and list the scans in this folder instead of the default scans folder (scanner.SCANS, OPTISCAN_SCANS) (for a simulation: its scans are copies)")
    args = parser.parse_args(argv)
    if args.scans:
        global SCANS
        args.scans.mkdir(parents=True, exist_ok=True)
        SCANS = args.scans.resolve()
    from optiscan import moves
    moves.select = moves.DEFAULT  # fast holder moves in eighth steps, as the commands make them
    moves.percent = moves.FAST_PERCENT  # and at the commands' top speed
    Handler.mirror = args.mirror
    if args.simulate:
        if not args.simulate.is_file():
            print(f"no such file: {args.simulate}", file=sys.stderr)
            return 2
        def make(report):
            driver = scanner.SimulatedDriver(args.simulate, report=report, preview_raw=args.simulate_preview)
            driver.return_seconds = 8.0
            return driver
        Handler.station = scanner.Station(make, SCANS)
    else:
        Handler.station = scanner.Station(scans=SCANS)
    Handler.station.on_lines_in = lines_in
    if args.scan:
        scan = Scan(args.scan.resolve(), args.mirror)
        if not (scan.dir / "pass.raw").exists() and not (scan.cache / f"meta-{scan.ktag()}.json").exists():
            print(f"no pass.raw in {scan.dir}", file=sys.stderr)
            return 2
        Handler.scan = scan
        threading.Thread(target=scan.load, daemon=True).start()
    ThreadingHTTPServer.request_queue_size = 128  # the page asks for ~30 modules at once
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"http://127.0.0.1:{args.port}/", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
