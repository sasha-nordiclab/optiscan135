"""A scan open in the editor: the frames of its pass.raw cut as tools/passes/positive.py cuts them, their balanced densities for the
page, the pictures made of them, the cache beside the pass, the settings of the frames and how they are turned.

No HTTP (app/server.py) and no scanner. The exports are app/scans/exports.py.
"""

from __future__ import annotations

import hashlib
import io
import json
import mmap
import os
import re
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

from app.scanning import filmname, joins, scanner
from app.scanning.joins import CUT_FILE, film_numbers, told_numbers
from app.scans import learn, orient, pack
from app.scans.exports import Exports
from app.scans.projects import link_inside, linked
from app.system import jsonfile, memory, scanfolder
from app.system.desktop import folder_text
from optiscan.core import atomic, stored
from optiscan.film import framefind, frames, meter
from optiscan.picture import chain, colour, crop, defects, detail, develop, fill, lights, negative, noise, sharpness, stripes
from optiscan.plustek import models
from optiscan.plustek.model8200i import editor8200i

STRIP_PIXELS = 43  # every 43rd pixel of the sensor: 120 wide
BACKGROUND = True  # work done ahead in a thread once a scan is open (Scan._warm); the tests switch it off
AUTO_TURN = True  # frames nobody has turned are put upright when a scan is opened (Scan.turn_new); the tests switch it off
TURNS_FILE = "turns.json"  # in the scan's folder: who turned each frame last, "auto" or "hand"
SKY, SKY_SHARE, SKY_MORE = 0.85, 0.5, 0.4  # the upright guess: sky is above this share of the brightest; a side is the top when this share of it is sky, and this much more than of the side across
TABLE_FINER = 4    # the picture of the pass on the cutting table: this many times finer than the strip
FINE_SIDE = 2048   # pixels a side of a full-size part of the density sent to the page
CACHE_VERSION = 10  # of the cached previews, strip and meta: 3 = streaks of the sensor taken out, the numbers of the strip kept in the meta; 4 = the width of the lines in the meta; 5 = a scan of some frames takes the numbers of its whole film; 6 = the numbers measured alike at any resolution (negative.inner, strip_numbers), without the lines of no pass, every scan of a preview takes its numbers; 8 = the shadows of a frame made darker kept (develop.moved); 9 = windows without film are not the film's base (negative.with_film); 10 = nor is the light past the end of the film in its last window
UNREADABLE = (OSError, ValueError, KeyError, TypeError, AttributeError, IndexError, EOFError)  # what reading a file of the cache raises when it is empty, cut short or something else
HOLDER = 0.15      # the grey of the holder in the strip, encoded
MAX_FRAMES = 40
OTHER_CACHE = 1    # in the names of the cache files of a scan another model than the 135 made: of what is made there with the model's own numbers (Scan.other)
EXPOSURE_APART = 1.5  # times off the light of the frames there are now at which the exposure kept with a film that comes frame by frame is no longer theirs (Scan._hand_numbers)
BASE_MOVED = "The new frame changed what is known of the film's base: every frame is developed by it now."
MOST_TRIM = 10          # per cent a side: the most Auto crop takes off on top of what it finds


def jpeg(rgb: np.ndarray, quality: int = 85, space: str | None = None) -> bytes:
    return develop.page_picture(chain.to_bytes(rgb), quality=quality, icc_profile=page_profile(space))


def page_profile(space: str | None) -> bytes | None:
    """Of a picture for the page burned to `space`: sRGB needs none."""
    return colour.display_p3_profile() if space == "p3" else None


def measure_binning(dpi: int) -> int:
    """Pixels each way averaged in the pictures a strip's numbers are measured on: 3 for a pass at 3600 dpi or more (the
    previews: 1200 per inch, 2400 for a wide pass), none below, so that a 300 dpi preview is measured at 300 dpi and not
    at 100 (binning takes the ends off the tones: a frame at 100 dpi had a white 0.08 below its own at 1200)."""
    return 3 if dpi >= frames.DPI else 1


FILMS = scanner.FILMS  # what the film is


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
    them (app/scanning/joins.py, join_frames), while frames.find_windows names every window of the holder: the frames that were
    not scanned are no frames of this scan. All of them when none has lines (nothing is known then)."""
    def has(w) -> bool:
        lo, hi = max(0, w[0]), min(w[1], data.shape[0])
        rows = data[lo + (hi - lo) // 4 : hi - (hi - lo) // 4 : max(1, (hi - lo) // 64), ::97]
        return bool(rows.size) and float((rows != 0).any(axis=(1, 2)).mean()) > 0.5
    kept = [w for w in windows if has(w)]
    return kept or list(windows)


def listed_windows(data, listed: list, dpi: int, holder: str = "auto") -> tuple:
    """found_windows for a scan whose holder is pushed by hand (models.BY_HAND): each frame was scanned by itself and
    lies where scan.json says (`listed`, its frames; a preview is one frame and lists none), so nothing is looked
    for: a search for the 135's holder took the bars between such frames for gaps and cut elsewhere. An entry
    without its window (before 2026-12-19) stands for one of as many equal blocks of lines as there are frames, as
    editor8200i.as_pass laid it: bars of holder before and after, and what is not holder across."""
    count = max(1, len(listed))
    each, windows = data.shape[0] // count, []
    for i in range(count):
        told = listed[i].get("window") if i < len(listed) and isinstance(listed[i], dict) else None
        if not (isinstance(told, list) and len(told) == 4 and all(isinstance(v, (int, float)) for v in told)
                and 0 <= told[0] < told[1] and 0 <= told[2] < told[3] <= data.shape[1]):
            film = np.flatnonzero((data[i * each + each // 4 : (i + 1) * each - each // 4 : 16] != editor8200i.HOLDER).any(axis=(0, 2)))
            told = [i * each + editor8200i.BAR, (i + 1) * each - editor8200i.BAR - max(frames.shift(dpi)),
                    *((film[0], film[-1] + 1) if len(film) else (0, data.shape[1]))]
        if told[0] < data.shape[0]:
            windows.append(tuple(int(v) for v in told))
    windows = within(windows, data.shape[0], dpi)
    return windows, {"holder": "hand", "chosen": holder, "fallback": False, "grid": False, "holes": None, "confidence": 1.0, "notes": [],
                     "frames": [{"start": "scan", "end": "scan", "confidence": 1.0} for _ in windows], "count": len(windows),
                     "label": f"Scanned frame by frame · {len(windows)} frame{'' if len(windows) == 1 else 's'}"}


def found_windows(samples, data, dpi: int, width: int, holder: str = "auto", positive: bool = False, model=models.OF135) -> tuple:
    """(windows, about): the frames of a pass found by the picture (framefind.frame_windows: the six windows of
    frames.find_windows with the strip holder, as before; the frames as found with another holder; frames.find_windows
    where nothing is found), those the pass has lines for (`scanned`). `about` is framefind's, its "frames" (start,
    end, confidence) for the windows kept, with "count" and "label" (what the page shows: "Strip holder · 6 frames").
    `model`: the scanner that made the pass (meter.frame_windows)."""
    found, about = meter.frame_windows(samples, dpi, width, holder, not positive, model)
    windows = scanned(data, found)
    marks = about.get("frames") or []
    kept = [marks[found.index(w)] if w in found and found.index(w) < len(marks) else None for w in windows]
    return windows, {**about, "frames": kept, "count": len(windows), "label": framefind.describe({**about, "frames": kept}, len(windows))}


_taken_out = {}  # folder of a scan -> {window: (settings, who turned it, how it was cut)} of the frames its last cut took out (Scan.put_cut)


def validate_windows(windows, lines: int, width: int, dpi: int) -> list[tuple[int, int, int, int]]:
    """The windows (first line, line after the last, first pixel, pixel after the last; the units of frames.find_windows) as
    a list of int tuples, or ValueError saying what is wrong: inside the pass, a sane size, sorted along the pass, no overlap.
    One that reaches into the last lines of the pass ends where all three colours do (frames.last_line)."""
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
        x1 = min(x1, frames.last_line(lines, dpi))
        out[i - 1] = (x0, x1, y0, y1)
        if x1 - x0 < least_along or y1 - y0 < least_across:
            raise ValueError(f"frame {i} is too small (at least {least_along} lines by {least_across} pixels)")
    for i in range(1, len(out)):
        if out[i][0] < out[i - 1][1]:
            raise ValueError(f"frames {i} and {i + 1} overlap along the pass or are not in order")
    return out


def within(windows, lines: int, dpi: int) -> list:
    """The windows of a cut kept before validate_windows looked at the end of the pass, or made by a scan of the last frame
    of a strip: ended where all three colours of the pass do. A scan with one that reached further did not open."""
    end = frames.last_line(lines, dpi)
    return [(x0, min(x1, end), y0, y1) for x0, x1, y0, y1 in windows]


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


def auto_turn_chosen() -> bool:
    """Whether the person left "Turn frames upright" on in the settings (editor.json, "autoturn"; on when not said)."""
    return jsonfile.read(scanner.SCANS / scanner.PREFS_FILE).get("autoturn") is not False


OPEN_MEMORY = 2 << 30  # bytes the frames of a scan being opened may take on the threads together (workers)


def workers(each: float) -> int:
    """Threads for work that takes `each` bytes a frame while a scan is opened: 4 at most (beyond that nothing was gained,
    and the page needs a core), fewer when the frames are large (a wide pass: a window of it is 850 MB in float) or the
    program is near its memory limit (app/system/memory.py)."""
    return int(max(1, min(4, os.cpu_count() or 2, min(OPEN_MEMORY, memory.keeper.room(OPEN_MEMORY)) // max(1.0, each))))


def keep_file(path: Path, write) -> None:
    """write(open file) into `path` through a file of its own beside it, renamed when it is whole: a cache file is there
    or it is not, never half of one (it is written in a thread while the scan is already shown, and another opening
    of the scan may read the folder meanwhile)."""
    with atomic.writing(path) as fh:
        write(fh)


def film_head(pictures, strip: dict | None, positive: bool, each=map) -> dict | None:
    """What develop.measure(pictures, strip, positive, auto=True) says of the film as a whole, with no frame in it yet
    ("frames": []): given back to develop.measure as `strip` with one picture, it gives that frame's own numbers, the
    same ones, so the frames can be measured one by one and on threads, and the first is shown before the last is
    made. None when the film's numbers cannot be had apart from its frames here (a positive measured on its own
    pictures): all at once then. `each`: map, or a pool's.
    The numbers of a negative measured on its own pictures are develop.measure_auto's first half, step for step
    (tests/editor/test_open_speed.py holds the two together)."""
    if positive:
        return develop.measure([], strip, True, auto=True) if strip else None
    if strip and strip.get("auto"):
        return develop.measure([], strip, False, auto=True)
    pics = negative.with_film(list(each(negative.film_only, pictures)))  # as measure_auto: not of the light where no film is
    return head_of(*negative.levels(pics), pics, each)


def head_of(low, high, pics: list, each=map) -> dict:
    """The numbers of a negative whose densest place and base are `low` and `high`, with no frame in them yet; the
    exposure from its pictures `pics` (negative.film_only of them)."""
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


STALE = re.compile(r"(?:preview-\d+-|meta-|strip-|sharpness-\d+|noise-\d+|gains|auto-crop)")
RESTS, SOON = 120.0, 10.0  # seconds a frame nobody asks for stays in memory, and when memory is short (Scan.let_go)
SMALL = 4  # times smaller than its density: such pictures of a frame stay (2 MB of 37), it is on the screen at once and its thumbnail needs no more
CROPS_KEPT = 48 << 20  # bytes of full-size crops kept in memory (Scan.detail_crop): a place looked at again costs nothing
PRUNED = re.compile(r"^(?:preview-\d+-|meta-|strip-|sharpness-\d+|noise-\d+|table-).*?-w([0-9a-f]{8})(?=[-.])")  # the cache files of one cut


class Densities:
    """The balanced density of every frame that can be shown (develop.density of its preview), made when it is first
    asked for and kept while it is asked for: a scan opened again shows its first frame without the others being
    developed before it. Read as the dict it stands for: `n in`, sorted(), [n]. A frame is in it from `offer`; `shape`
    does not develop it. `again(n)`: its preview once more, for a frame that was let go (let_go)."""

    def __init__(self, develop_frame, again=None):
        self._develop, self._again, self._made, self._from, self._locks, self._shapes = develop_frame, again, {}, {}, {}, {}
        self._used: dict = {}  # frame that was offered: when its density was last asked for (time.monotonic)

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
                offered = self._from.get(n)
                self._made[n] = self._develop(n, self._again(n) if offered is None else offered)
                self._from.pop(n, None)  # only the density stays in memory
                self._used[n] = 0.0
            if n in self._used:
                self._used[n] = time.monotonic()
            return self._made[n]

    def let_go(self, after: float, but=None) -> bool:
        """The densities not asked for in `after` seconds out of memory, but for frame `but`; whether there were any. Those that rest
        half as long go with them: frames looked through one after another go in one go, not one a second."""
        now = time.monotonic()
        rested = {n: now - at for n, at in list(self._used.items()) if n != but}
        if max(rested.values(), default=-1.0) < after:
            return False
        for n in [n for n, for_ in rested.items() if for_ >= after / 2]:
            with self._locks[n]:
                self._made.pop(n, None)
                self._used.pop(n, None)
        return True

    def held(self, n: int) -> bool:
        return n in self._made

    def __setitem__(self, n: int, d: np.ndarray) -> None:
        self._locks.setdefault(n, threading.Lock())
        self._used.pop(n, None)  # not from a preview: it cannot be made again
        self._made[n], self._shapes[n] = d, tuple(d.shape)


class Scan(Exports):
    def __init__(self, directory: Path, mirror: bool, prior: "Scan | None" = None):
        self.dir, self.mirror = directory, mirror
        # `prior`: the scan this one replaces after a change of its cut. The previews of the windows that stayed are
        # read from its cache (waited for: `kept`), not made again from the pass.
        self.prior = prior if prior is not None and prior.dir == directory else None
        self.kept = threading.Event()  # the cache files of this opening are written, or will not be
        self.dropped = False  # replaced while it was opened: the rest of the opening is not done (Dropped)
        self.first: list = []  # the frames to measure and show first: those whose windows the person just changed
        self.film = self._film()
        self.model = joins.model_of(directory)
        self.by_hand = self.model.key in models.BY_HAND  # frame by frame, the holder pushed by hand: the pixels across are lines of its carriage
        self.scale = joins.scale_for(self.model, directory)  # what the samples are reckoned with for how full the scale was
        self.other = "" if self.model is models.OF135 else f"-{self.model.key}v{OTHER_CACHE}"  # in the names of its cache files
        self.base = self.base_moved = None  # by hand: the film's own ends (joins.film_base), and whether this opening moved them
        self.lock = threading.RLock()  # the settings and who turned a frame; taken again by the turn that writes both
        self.ready, self.error, self.stage, self.done, self.total = False, None, "starting", 0, 0
        self.export_lock = threading.Lock()
        self.levels, self.stats, self.windows, self.edits = {}, {}, [], {}  # levels: (frame, times smaller) -> its density (smaller_of)
        self.light_maps: dict = {}  # frame -> (what it was measured on, the print, the map): light_map
        self.density = Densities(lambda n, preview: develop.density(preview, self.numbers, n), self._preview_again)
        self.looked = None  # the frame Edit asked for last: it stays in memory (let_go)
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
        self.crops_at = self.fit_at = 0.0  # when a crop and the frame of Fit were last asked for (time.monotonic)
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
        self.ckey += self.other
        self.ckey_columns = self.ckey  # the part of the key a preview of one window depends on, with the side (_donors)
        self.cut = self._read_cut()
        self.ckey_cut = "%08x" % zlib.crc32(json.dumps(self.cut).encode()) if self.cut else None
        if self.cut:  # the person's windows: the meta and the strip of other windows are not used
            self.ckey += "-w" + self.ckey_cut
        self.holder = scanner.holder_choice(scanner.SCANS)  # the holder named in the settings (framefind.CHOICES); "auto" finds it
        if self.holder != "auto":  # other frames: other caches ("auto" keeps the caches made before it, the same windows)
            self.ckey += "-h" + self.holder
        if not self.cut:  # a scan frame by frame that grew with no cut of the person's: the files of the shorter pass are not its own
            self.ckey += self._grown()
        self.found = None  # what found_windows said of the frames (None: the person's cut, or a cache made before it)
        self.used = self._used()
        self.film_of = filmname.first(directory)  # one answer in Export for all the scans of a film
        self.film_named = filmname.told(directory)  # its name, the person's (name_film)
        edit = directory / "edit.json"
        if edit.exists():
            try:
                self.edits = dict(json.loads(edit.read_text()).get("frames", {}))
            except (ValueError, TypeError, AttributeError) as e:  # the person's work: put aside, not written over by the next edit
                aside = edit.with_name(f"edit-unreadable-{int(time.time())}.json")
                edit.rename(aside)
                print(f"{directory.name}: edit.json cannot be read ({e}); kept as {aside.name}", file=sys.stderr)

    @property
    def cache(self) -> Path:
        return scanfolder.cache(self.dir)  # asked for each time: the folder may be put away (scanfolder.tidy) while a scan of it is kept

    @property
    def bw(self) -> bool:
        return self.film == "bw"

    @property
    def positive(self) -> bool:
        return self.film == "positive"

    def _film(self) -> str:
        """What the film is (FILMS): what scan.json says, else (a scan made before 2026-12-26, unless its film was
        changed by hand) the choice for the next scan in the page."""
        return scanner.film_said(jsonfile.read(self.dir / "scan.json")) or scanner.film_choice(scanner.SCANS)

    def keep_film(self) -> None:
        """Writes into a scan.json that does not say it what the film was taken for, so that the scan does not change with
        the next choice in the Scan window. A folder that cannot be written stays as it is."""
        about = jsonfile.read(self.dir / "scan.json")
        if about and scanner.film_said(about) is None:
            try:
                jsonfile.change(self.dir / "scan.json", film=self.film)
            except OSError:
                pass

    def name_film(self, name) -> dict:
        """The person's name for the film, kept with every scan of it (filmname.name)."""
        self.film_named = filmname.name(self.dir, name)
        return self.film_named

    def set_film(self, film: str) -> bool:
        """Keeps the choice with the scan. Between colour and black and white the pictures are not made again: the
        settings of a frame are read through look(). True when the film became a positive or stopped being one: its
        numbers are others (develop.measure_slide), and the scan has to be opened anew."""
        jsonfile.change(self.dir / "scan.json", "bw", film=film)
        with self.detail_lock:
            anew = (film == "positive") != self.positive
            self.film = film
            self.fit_cache.clear()
        return anew

    def look(self, s: dict, n: int | None = None) -> dict:
        """Cleaned settings as the pictures are made with them: for a black and white film without colour, for a
        positive with contrast and saturation counted from the film's own (chain.slide). `n`: the frame, wherever the picture
        itself is made: Highlights and Shadows get its light map (light_map). Never twice."""
        s = chain.mono(s) if self.bw else chain.slide(s) if self.positive else s
        if n is not None and chain.lit(s):
            s = chain.Clean(s)
            s.light = self.light_map(n)
        return s

    def _used(self) -> float | None:
        """The exposure the pass was made with, from scan.json (the app writes it); None when unknown."""
        n = jsonfile.read(self.dir / "scan.json").get("exposure")
        return n if isinstance(n, (int, float)) and not isinstance(n, bool) and n > 0 else None

    def _own_dpi(self) -> int | None:
        """The dpi pass.json gives for a scan of an OpticFilm 8200i or 8300i (scan.json "model"), whose frames are not a
        135's whole pass that the line count tells the dpi of (app/scanning/scanner.py Station._frame), and for a frame
        opened from a TIFF Pack; None for any other scan."""
        if not self.by_hand and not isinstance(jsonfile.read(self.dir / "scan.json").get("pack"), dict):
            return None
        dpi = jsonfile.read(self.dir / "pass.json").get("dpi")
        return dpi if isinstance(dpi, int) and not isinstance(dpi, bool) and dpi > 0 else None

    def _listed(self) -> list:
        """The frames scan.json lists (a scan made frame by frame), [] when it lists none."""
        listed = jsonfile.read(self.dir / "scan.json").get("frames")
        return listed if isinstance(listed, list) else []

    @property
    def only_preview(self) -> bool:
        """Whether this is only a preview: a pass at 300 dpi or, of a scanner fed by hand, a frame that no scan was made of
        (scan.json lists the frames of a scan; its preview is a pass at 1200 or 600 dpi and lists none)."""
        if self.by_hand:  # a frame of a preview opened from a TIFF Pack is listed, and says what it is (pack.unpack)
            return not self._listed() or jsonfile.read(self.dir / "scan.json").get("preview") is True
        return self.dpi == meter.PRESCAN_DPI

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
        ours = lambda own: own.get("line_gain") in (None, list(self.scale.line_gain))  # noqa: E731  (a 135i's reckoned by the 135's numbers, before 2026-12-22, is not)
        if isinstance(own, dict) and named(own.get("channels")) and len(own.get("each") or ()) == 3 and ours(own):
            return {**own, "passes": sweep}  # each colour as measured in its own pass (joins.own_fills)
        out = fill.measure_samples(fill.window_samples(data, self.windows[n - 1]), *self._reckoned(exposure), scanner.EXPOSURES, self.scale)
        if len(sweep) > 1:
            out["passes"] = sweep
        return out

    def _reckoned(self, exposure) -> tuple:
        """(exposure, basis) as optiscan/picture/fill.py takes them for the samples of this scan made at `exposure`."""
        if self.by_hand:  # an 8200i's samples: open light is the top of the scale (its preview has exposure 1)
            return None, "level"
        return joins.made_at(self.model, self.dpi, exposure), "film"

    def _calibration(self):
        """(the stored calibration of the scanner, its bad columns per colour, the cache key): the file SCANS/scanner-calibration.json
        when it is of the model that made this pass, for lines of its width, and names at least one column; otherwise
        (None, [[], [], []], ""). A frame scanned by hand is turned: no pixel of the sensor is a column of it."""
        none = (None, [[], [], []], "")
        doc = defects.load(scanner.SCANS / scanner.CALIBRATION_FILE)
        if not doc or doc.get("width") != self.width or self.width != defects.WIDTH:
            return none
        if self.by_hand or defects.model_of(doc) != self.model.key:
            return none
        columns = defects.by_channel(doc["columns"], self.width)
        if not any(columns):
            return none
        return doc, columns, "-c%08x" % zlib.crc32(json.dumps(columns).encode())  # the same columns give the same cache

    def _read_cut(self):
        return self.cut_of(self.dir)

    def _ways(self) -> list:
        """Per window how it came to be: "whole", as the scanner or the search gave the frame; "auto", as Auto crop left it; "hand"."""
        now = self.windows if self.cut is None else self.cut  # the cut is known before the scan is built
        if self.cut is None:
            return ["whole"] * len(now)
        doc = jsonfile.read(self.dir / CUT_FILE)
        cut, told, listed = doc.get("windows") or [], doc.get("how"), self._listed()
        if told is None and self.by_hand and not listed and len(cut) == 1:  # the preview of one frame, which wrote this file itself before 2026-12-30
            return ["whole"] * len(now)
        # a frame taken along from the scan before says itself how it was cut there (joins.with_cut)
        how = {tuple(f["window"]): f["way"] for f in listed if isinstance(f, dict) and isinstance(f.get("window"), list) and f.get("way") in ("auto", "hand")}
        how.update(zip([tuple(w) for w in cut], told) if isinstance(told, list) and len(told) == len(cut) else {})
        how.update({tuple(w): "whole" for w in self._listed_whole()})
        return [how.get(tuple(w), "hand") for w in now]

    def _laid(self) -> list:
        """_listed, each frame with the window it was scanned with: a later scan of the film writes the person's cut over that of a
        frame it takes along, and keeps the one before as "whole" (joins.with_cut)."""
        return [{**f, "window": f["whole"]} if isinstance(f, dict) and isinstance(f.get("whole"), list) else f for f in self._listed()]

    def _listed_whole(self) -> list:
        """The windows the frames were scanned with (_laid)."""
        made = [(list(f["window"]), bool(f.get("kept"))) for f in self._laid() if isinstance(f, dict) and isinstance(f.get("window"), list) and len(f["window"]) == 4]
        for (a, before), (b, _) in zip(made, made[1:]):  # a frame scanned later into the room a cut had freed: the older one ends there
            if a[1] > b[0] and before:
                a[1] = b[0]
            elif a[1] > b[0]:
                b[0] = a[1]
        return [w for w, _ in made]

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
        """The windows in force, how each came to be (_ways), whether the person set any or took a frame out (a scan made frame by
        frame writes a cut.json of its own, the windows scan.json lists), and what the page needs to draw and move them in the strip: the lines a
        frame may lie in, kl lines and kp pixels of the pass per pixel of the strip."""
        kp, how = self.strip_pixels(), self._ways()
        return {"windows": [list(w) for w in self.windows], "how": how, "custom": self.cut is not None and ("hand" in how or self._out() > 0),
                "lines": frames.last_line(self.pass_lines(), self.dpi), "pixels": self.width,
                "dpi": self.dpi, "kl": max(1, STRIP_PIXELS * self.dpi // frames.DPI), "kp": kp, "strip_width": len(range(0, self.width, kp)),
                "flipped": self.flipped, "max_frames": MAX_FRAMES, "found": self.found}

    def _out(self) -> int:
        """How many frames the person took out of the cut that is kept: they come back when all frames are cut anew."""
        out = jsonfile.read(self.dir / CUT_FILE).get("removed")
        return out if isinstance(out, int) and out > 0 else 0

    def cut_by_hand(self) -> bool:
        """Whether the cut that is kept now holds a frame set by hand, or one was taken out: what cutting all anew would drop."""
        doc = jsonfile.read(self.dir / CUT_FILE)
        return "hand" in (doc.get("how") or []) or self._out() > 0

    def put_cut(self, windows, origin=None, how=None, anew: bool = False) -> None:
        """Keeps `windows` as the person's cut (ValueError if they are not sound). `origin[i]` is the number of the frame
        that the new frame i + 1 comes from (None for a new one); the settings of edit.json and the records of turns.json
        follow it. Without it frame i keeps them while there is such a frame. A new frame in the very window of one that
        the cut before took out is that frame put back, and has them again. `how`: per window what _ways is to say of it; without it
        those that were there before keep theirs. `anew`: all frames are cut again, none is out any more. The caller opens the scan again."""
        windows = validate_windows(windows, self.pass_lines(), self.width, self.dpi)
        told = how is not None
        if not told:
            known = dict(zip([tuple(w) for w in self.windows], self._ways()))
            how = [known.get(w, "hand") for w in windows]
        if origin is None:
            origin = [i if i <= len(self.windows) else None for i in range(1, len(windows) + 1)]
        if not (isinstance(origin, list) and len(origin) == len(windows)):
            raise ValueError("origin must have one entry per window")
        with self.lock:
            by = self.turned_by()
            ways = self._ways()
            gone = {tuple(w): (self.edits.get(str(n)), by.get(str(n)), ways[n - 1]) for n, w in enumerate(self.windows, 1) if n not in origin}
            was = _taken_out.get(self.dir, {})
            if not told:  # a frame put back is cut as it was
                how = [was[w][2] if n is None and w in was else h for w, n, h in zip(windows, origin, how)]
            missing = [w for w in gone if not any(v[0] <= (w[0] + w[1]) // 2 < v[1] for v in windows)]  # not one that was joined with its neighbour
            out = 0 if anew else max(0, self._out() + len(missing) - sum(n is None and w in was for w, n in zip(windows, origin)))
            of = [was.get(w, (None, None))[:2] if n is None else (self.edits.get(str(n)), by.get(str(n))) for w, n in zip(windows, origin)]
            if windows != [tuple(w) for w in self.windows]:  # the same cut sent once more takes nothing out
                _taken_out[self.dir] = gone
            self.edits = moved = {str(i): s for i, (s, _) in enumerate(of, 1) if s is not None}
            atomic.write(self.dir / "edit.json", json.dumps({"frames": moved}, indent=1))
            turned = {str(i): who for i, (_, who) in enumerate(of, 1) if who is not None}
            if turned != by:
                atomic.write(self.dir / TURNS_FILE, json.dumps(turned, indent=1))
            atomic.write(self.dir / CUT_FILE, json.dumps({"windows": [list(w) for w in windows], "how": how, **({"removed": out} if out else {})}))

    def _put_one(self, number: int, found: list, way: str) -> int:
        """The window of frame `number` alone in place of its own: the one of `found` that covers most of it. Returns which."""
        if not (isinstance(number, int) and not isinstance(number, bool) and 1 <= number <= len(self.windows)):
            raise ValueError("no such frame")
        x0, x1 = self.windows[number - 1][:2]
        shared = [min(x1, w[1]) - max(x0, w[0]) for w in found]
        i = max(range(len(found)), key=lambda k: shared[k], default=None)
        if i is None or shared[i] <= 0:
            raise ValueError("This frame lies where the scan has none: set it by hand")
        windows, how = [list(w) for w in self.windows], self._ways()
        windows[number - 1], how[number - 1] = list(found[i]), way
        for k, w in enumerate(windows):
            over = min(w[1], found[i][1]) - max(w[0], found[i][0])
            if k != number - 1 and over > 0:
                if 2 * over > min(w[1] - w[0], found[i][1] - found[i][0]):
                    raise ValueError("Another box lies on the same photograph: remove it first, or do it for all frames")
                raise ValueError(f"Frame {film_numbers(self.windows, self._listed())[k]} reaches into this one: make its box smaller first")
        self.put_cut(windows, how=how)
        return i

    def auto_cut(self, trim: float = 0.0, frame: int | None = None) -> dict:
        """The frames found anew (found_windows), each brought in to its picture
        (optiscan/picture/crop.py: the slivers of clear film between two pictures and the half shadow of the
        holder's edge are left out), kept as the cut. Frame numbers and their settings stay. Returns per frame the
        lines and pixels taken off each side, and the frames where no picture was told from clear film. `trim`: per cent
        of the picture's length and height taken off every side on top of that (0 to MOST_TRIM), for a clean edge.
        `frame`: this one alone, the others stay as they are cut."""
        if not (isinstance(trim, (int, float)) and not isinstance(trim, bool) and 0 <= trim <= MOST_TRIM):
            raise ValueError(f"trim: 0 to {MOST_TRIM} per cent")
        def work(samples, data):
            windows, lag = self._find(samples, data, self.dpi)[0], frames.shift(self.dpi)
            if not windows:
                raise ValueError("no frames found in this pass")
            base = crop.base_level(data, windows, lag, self.dpi, self.width)
            return windows, [crop.tighten(data, w, lag, self.dpi, self.width, base) for w in windows]

        kept = self.cache / f"auto-crop{self.other}.json"  # the search does not depend on the cut or the side: another trim is arithmetic on it
        try:
            doc = json.loads(kept.read_text())
            if (doc["cache"] != CACHE_VERSION or doc["pass"] != (self.dir / "pass.raw").stat().st_mtime_ns or doc.get("scanned") != 1
                    or doc.get("finder") != framefind.FINDER
                    or doc.get("holder", "auto") != self.holder):
                raise ValueError
            windows, tight = [tuple(w) for w in doc["windows"]], [(tuple(t), ok) for t, ok in doc["tight"]]
        except (OSError, ValueError, KeyError, TypeError):
            windows, tight = self.with_pass(work)
            atomic.write(kept, json.dumps({"cache": CACHE_VERSION, "pass": (self.dir / "pass.raw").stat().st_mtime_ns, "scanned": 1, "finder": framefind.FINDER, "holder": self.holder,
                                        "windows": [[int(v) for v in w] for w in windows], "tight": [[[int(v) for v in t], bool(ok)] for t, ok in tight]}))
        found = [[t[0] - w[0], w[1] - t[1], t[2] - w[2], w[3] - t[3]] for w, (t, _) in zip(windows, tight)]  # before the trim
        inside = lambda t: (lambda dx, dy: (t[0] + dx, t[1] - dx, t[2] + dy, t[3] - dy))(round((t[1] - t[0]) * trim / 100), round((t[3] - t[2]) * trim / 100))
        tight = [(inside(t), ok) for t, ok in tight]
        if frame is not None:
            i = self._put_one(frame, [t for t, _ in tight], "auto")
            return {"frame": frame, "trim": trim, "found": found[i], "sure": bool(tight[i][1]), "windows": self.cut_of(self.dir)}
        self.put_cut([list(t) for t, _ in tight], self._came_from([t for t, _ in tight]), ["auto"] * len(tight), anew=True)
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

    def _came_from(self, windows) -> list | None:
        """For put_cut: the frame there is now that lies where each of the new `windows` does; None when as many lie in the same order."""
        now = [{"number": n, "window": list(w)} for n, w in enumerate(self.windows, 1)]
        origin = told_numbers([list(w) for w in windows], now)
        # a box moved far off its frame is still that frame, as long as none was taken out or added
        return None if len(windows) == len(now) and all(n in (None, i) for i, n in enumerate(origin, 1)) else origin

    def _find(self, samples, data, dpi: int) -> tuple:
        """(windows, about): where the frames of this pass lie with no cut of the person's."""
        if self.by_hand:
            return listed_windows(data, self._laid(), dpi, self.holder)
        return found_windows(samples, data, dpi, self.width, self.holder, self.positive, self.model)

    def _found_before(self, meta: dict) -> bool:
        """The frames of this cache were found by an earlier finder, in a holder where it may have cut them wrongly (the
        windows of the strip holder are the same as ever)."""
        about = meta.get("found")
        return not self.by_hand and isinstance(about, dict) and about.get("grid") is False and meta.get("finder") != framefind.FINDER

    def reset_cut(self, frame: int | None = None) -> None:
        """Without a crop: back to the frames found in the pass (_find); the settings stay with the frames. The base kept of a
        film scanned by hand is found anew too: the way back from one that was taken of something else than film. `frame`: this one alone.
        A scan of chosen frames goes back to where these were laid; nothing is searched for there."""
        laid = [] if self.by_hand or self.only_preview else [tuple(w) for w in self._listed_whole()]
        if len(laid) != len(self._listed()):
            laid = []
        if frame is not None:
            self._put_one(frame, laid or self.with_pass(lambda samples, data: self._find(samples, data, self.dpi)[0]), "whole")
            if not laid and not self.by_hand and not self._out() and set(jsonfile.read(self.dir / CUT_FILE).get("how") or ["hand"]) == {"whole"}:
                self.windows = [tuple(w) for w in self.cut_of(self.dir)]  # the caller opens the scan again
                atomic.remove(self.dir / CUT_FILE, missing_ok=True)  # all as found again: not a cut of the person's
            return
        if laid:
            if [tuple(w) for w in self.windows] != laid or self._out():
                self.put_cut([list(w) for w in laid], self._came_from(laid), ["whole"] * len(laid), anew=True)
            return
        if self.windows and (found := self.with_pass(lambda samples, data: self._find(samples, data, self.dpi)[0])) and (origin := self._came_from(found)):
            self.put_cut([list(w) for w in found], origin)
        atomic.remove(self.dir / CUT_FILE, missing_ok=True)
        for path in self.cache.glob("meta-*.json"):  # frames an earlier finder found are not read back
            try:
                if "-w" not in path.stem and self._found_before(json.loads(path.read_text())):
                    atomic.remove(path, missing_ok=True)
            except UNREADABLE:
                continue
        about = jsonfile.read(self.dir / "scan.json")
        if self.by_hand and "base" in about and not about.get("like"):  # the base of a TIFF Pack is its film's: one frame cannot give it again
            jsonfile.change(self.dir / "scan.json", "base")

    def _with_defects(self, gains: np.ndarray | None) -> np.ndarray | None:
        """The streak factors with the bad columns of the sensor added as NaN: stripes.apply draws those columns from the good
        ones on either side, in every picture made from the pass (negative.window is the one place that reads the samples)."""
        if self.calibration is None:
            return gains
        return defects.gains_for(self.bad_columns, self.width, gains)

    def _fill(self, previews) -> dict:
        """How full the converter was, from the cached previews (means of 3 x 3 samples) and the exposure of scan.json;
        without it, or with a pass made at the vendor's levels, only the plain level (optiscan/picture/fill.py)."""
        return fill.measure([previews[n] for n in sorted(previews)], *self._reckoned(self.used), scanner.EXPOSURES, self.scale)

    # ---- loading (background thread) ----
    def tag(self) -> str:
        return ("m" if self.mirror else "p") + self.ckey

    def ktag(self, numbers: dict | None = None) -> str:
        """tag() for what depends on the numbers of the film (the meta, the strip): a positive film has its own. `numbers`: what was made of these goes under their name; the film may have been said to be another
        while they were measured (set_film)."""
        positive = self.positive if numbers is None else numbers.get("positive")
        return self.tag() + ("-pos" if positive else "")

    def load(self):
        try:
            link = link_inside(self.dir)
            if link:  # refused however the folder came to be opened: by a request, on the command line, for another program
                self.error = linked(link)
                self.kept.set()
                return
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
        comes back to them at once), the streaks, the table pictures, auto-crop.json. Of a scan another model made,
        what was made of it with the 135's numbers too (STALE: names without Scan.other). Nothing outside app-cache."""
        for path in self.cache.iterdir():
            m = PRUNED.match(path.name)
            old = m and m.group(1) != self.ckey_cut or self.other and self.other not in path.name and STALE.match(path.name)
            if old and path.suffix in (".npy", ".json", ".jpg") and path.is_file():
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
        made_of = [self.dir / "pass.raw", *([] if self.by_hand else [self.streaks_path()])]
        try:
            since = max(path.stat().st_mtime_ns for path in made_of)
        except OSError:
            return out
        for path in sorted(self.cache.glob(f"meta-{side}*.json")):
            tag = path.stem[5:].removesuffix("-pos")
            m = re.fullmatch(r"[mp]((?:-c[0-9a-f]{8})?(?:-\d+i?v\d+)?)(-w[0-9a-f]{8})?(-h.+)?", tag)
            if not m or m.group(1) != self.ckey_columns:
                continue
            try:
                meta = json.loads(path.read_text())
                if meta.get("cache") != CACHE_VERSION or meta.get("width") != self.width or meta.get("dpi") != dpi or meta.get("lines") != lines:
                    continue
                for n, w in enumerate(meta["windows"], 1):
                    file = self.cache / f"preview-{n}-{tag}.npy"
                    if file.stat().st_mtime_ns >= since:
                        out[tuple(int(v) for v in w)] = file
            except UNREADABLE:
                continue
        return out

    def _load(self):
        self.cache.mkdir(parents=True, exist_ok=True)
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
            for raw in (False, True):  # the Cut table's, which is asked for next, then the Scan window's
                if not self.dropped:
                    self.table_jpg(raw=raw)
        except Exception:  # the window that asks for it makes it then, and shows what went wrong
            pass

    def _preview_of(self, data, n: int, dpi: float) -> np.ndarray:
        """The preview of frame n from the pass."""
        return negative.binned(negative.window(data, *self.windows[n - 1], dpi, self.mirror, self.gains), 3)

    def _preview_again(self, n: int) -> np.ndarray:
        """The preview of a frame whose density was let go: from the cache, else from the pass as the first time."""
        try:
            return np.load(self.cache / f"preview-{n}-{self.tag()}.npy")
        except UNREADABLE:
            return self.with_pass(lambda samples, data: self._preview_of(data, n, self.dpi))

    def _cached(self):
        """(meta, previews) from the cache; (None, {}) when there is none, it
        is of an older version or a file is missing: everything is then made
        again and written over the old files."""
        meta_path = self.cache / f"meta-{self.ktag()}.json"
        if not meta_path.exists():
            return None, {}
        try:
            meta = json.loads(meta_path.read_text())
            if meta.get("cache") != CACHE_VERSION or "numbers" not in meta or meta.get("width") != self.width:
                return None, {}
            if self.ktag(meta["numbers"]) != self.ktag():  # the numbers of another kind of film under this one's name: written so before 2026-12-29
                return None, {}
            if not self.cut and not self.edits and self._found_before(meta):  # (settings stay with their frame numbers: Find again finds those anew)
                return None, {}
            if meta.get("lines", self.pass_lines()) != self.pass_lines():  # a pass that grew since (an 8200i's next frame, Cut Reset)
                return None, {}
            previews = {n: np.load(self.cache / f"preview-{n}-{self.tag()}.npy") for n in range(1, len(meta["windows"]) + 1)}
            gains = self._no_streaks() if self.by_hand else np.load(self.streaks_path())
            if gains.shape != (self.width, 3):
                return None, {}
            if self.by_hand:  # the numbers of the film as it is known now (_hand_numbers); its previews are read back
                self.base = meta.get("base")
                if self.base != jsonfile.read(self.dir / "scan.json").get("base"):
                    return None, {}
            self._adopt(meta)
        except UNREADABLE as e:  # empty, cut short or not a cache at all: everything in it can be made from the pass
            print(f"{self.dir.name}: the cache cannot be read and is made again ({type(e).__name__}: {e})", file=sys.stderr)
            return None, {}
        self.gains = self._with_defects(gains)
        try:
            strip = self.strip_path().read_bytes()
            with Image.open(io.BytesIO(strip)) as picture:
                picture.load()
            self.strip_jpg = strip
        except (OSError, SyntaxError, ValueError):  # what Pillow says of a picture that is none: the strip alone is made again
            pass
        return meta, previews

    def _adopt(self, meta: dict):
        """Takes what the cache says of the pass: all of it, or (one of UNREADABLE raised) nothing."""
        windows, numbers = [tuple(w) for w in meta["windows"]], meta["numbers"]
        stats = {n: (f["black"], f["white"], f["pivot"]) for n, f in enumerate(numbers["frames"], 1)}
        if len(stats) != len(windows) or any(len(w) != 4 for w in windows):
            raise ValueError("the frames and their numbers do not go together")
        self.dpi, self.exposure = meta["dpi"], numbers["exposure"]
        self.windows, self.numbers, self.stats, self.total = windows, numbers, stats, len(windows) + 1
        self.found = meta.get("found") if not self.cut else None
        self._keep_places()

    def _build(self, meta, previews, samples, data):
        """With the pass open: what the cache lacks. Returns (meta, previews, what writes the cache files: called when
        the scan is ready, in a thread)."""
        fresh, linked = {}, {}  # the previews made here: not yet in the cache; those read from another cut's file
        if not meta:
            self.stage = "finding the frames"
            dpi = self._own_dpi() or frames.dpi_of(samples, self.width)
            about = None
            if self.cut:
                windows = within(self.cut, data.shape[0], dpi)
            else:
                windows, about = self._find(samples, data, dpi)
            self.dpi, self.windows, self.total = dpi, [tuple(w) for w in windows], len(windows) + 1
            self.labels = film_numbers(self.windows, self._listed())
            self._keep_places()
            self.stage = "streaks of the sensor"
            kept = self.streaks_path()  # the streaks belong to the pass, not to the cut: another cut reads them back
            self.gains = self._no_streaks() if self.by_hand else None
            if not self.by_hand and kept.exists() and kept.stat().st_mtime >= (self.dir / "pass.raw").stat().st_mtime:
                try:
                    self.gains = np.load(kept)
                except UNREADABLE:
                    self.gains = None
            if self.gains is None or self.gains.shape != (data.shape[1], 3):
                self.gains = gains = stripes.gains(data, dpi, frames.film_place(samples, dpi, data.shape[1], self.model.profile.across))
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
                    except UNREADABLE:
                        made = None
                if made is None:
                    made = self._preview_of(data, n, dpi)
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
            if self.by_hand:
                strip = self._hand_numbers(data, dpi, previews)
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
                    "numbers": self.numbers, "found": about, "finder": framefind.FINDER, **({"base": self.base} if self.by_hand else {})}
            self._adopt(meta)
            fresh = dict(previews)
        strip_jpg = None
        if not self.strip_jpg:
            self.alive()
            self.stage = "the strip"
            self.strip_jpg = strip_jpg = self._strip(data)
        tag, ktag, text = self.tag(), self.ktag(self.numbers), json.dumps(meta)
        strip_path = self.strip_path(self.numbers)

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
                keep_file(strip_path, lambda fh: fh.write(strip_jpg))
            keep_file(self.cache / f"meta-{ktag}.json", lambda fh: fh.write(text.encode()))

        return meta, previews, late

    def streaks_path(self) -> Path:
        """The streaks of the pass in the cache: a 135i's by a name of their own (the 135's film lies elsewhere across). A frame
        opened from a TIFF Pack brings those of its whole pass."""
        if (self.dir / pack.STREAKS).exists():
            return self.dir / pack.STREAKS
        return self.cache / f"gains{self.other}.npy"

    def _no_streaks(self) -> np.ndarray:
        """The factors of a scan made by hand: ones. Its frames are turned, so a pixel across is a line of the carriage
        and no streak of the sensor runs along the pass (optiscan/picture/stripes.py)."""
        return np.ones((self.width, 3), dtype=np.float32)

    def _hand_numbers(self, data, dpi: int, previews: dict) -> dict | None:
        """The numbers of the film for a scan that comes frame by frame, the holder pushed by hand: from the base and the
        densest place kept in scan.json ("base", joins.film_base), to which only the frames not asked yet are held, so
        that a frame more leaves the pictures of those before it as they were. When it does show the base wrong,
        or the light of all the frames came to lie more than EXPOSURE_APART times off, they are taken anew, all the
        frames alike, and the page is told (info "base"). None when nothing of the film is known: the frames are
        then measured as they are."""
        about = jsonfile.read(self.dir / "scan.json")
        told = about.get("base")
        told = told if isinstance(told, dict) else None
        k = measure_binning(dpi)
        pictures = {n: previews[n] if k == 3 else negative.binned(negative.window(data, *self.windows[n - 1], dpi, self.mirror), k)
                    for n in sorted(previews)}
        base = joins.film_base(told, {self.labels[n - 1]: p for n, p in pictures.items()}, self.positive)
        if base is None:
            return None
        if self.positive:
            head = {**base, "exposure": 1.0}
        else:
            head = head_of(np.asarray(base["low"]), np.asarray(base["high"]), negative.with_film([negative.film_only(p) for p in pictures.values()]))
            before = base.get("exposure")
            # "like": the scan of the whole film the numbers came from (pack.unpack); one frame of it says nothing against them
            if before and (about.get("like") or 1 / EXPOSURE_APART <= head["exposure"] / before <= EXPOSURE_APART):
                head["exposure"] = before
        self.base = {**base, "exposure": head["exposure"]}
        self.base_moved = bool(told) and any(told.get(name) != self.base[name] for name in ("low", "high", "exposure"))
        if self.base != told:
            try:
                jsonfile.change(self.dir / "scan.json", base=self.base)
            except OSError:
                pass  # a folder that cannot be written: found again the next time
        return head

    def _film_numbers(self) -> dict | None:
        """The look numbers of the whole film for a scan made of a pass of it (scan.json "of": the preview, which has every
        frame), measured on that pass as the editor opens it: its cut, else the frames found in it, its streaks taken out,
        strip_numbers. So a frame is developed as its strip is and as the preview shows it, whether it was scanned alone or
        with others, once or more, at any resolution. None when the scan has no such pass: its own numbers then. Only the
        three numbers of each frame (black, white, pivot) are its own, measured on its own picture. A frame opened from a TIFF
        Pack brings them along."""
        if not (self.dir / "scan.json").exists():
            return None
        if kept := pack.film_numbers(jsonfile.read(self.dir / "scan.json"), self.positive):
            return kept
        try:
            of = jsonfile.read(self.dir / "scan.json").get("of")
            src = self.dir.parent / of if of and "/" not in of else None
            if src is None or not (src / "pass.raw").exists() or src.resolve() == self.dir.resolve():
                return None
            width = frames.pass_width(src / "pass.raw")
            with open(stored.here(src / "pass.raw"), "rb") as fh:
                mm = mmap.mmap(fh.fileno(), 0, access=mmap.ACCESS_READ)
                samples = frames.words(memoryview(mm), width)
                data = np.frombuffer(samples, dtype="<u2").reshape(-1, width, 3)
                dpi = frames.dpi_of(samples, width)
                windows = within(self.cut_of(src) or found_windows(samples, data, dpi, width, self.holder, self.positive, self.model)[0], len(data), dpi)
                gains = None
                kept = scanfolder.cache(src) / self.streaks_path().name  # the preview's streaks, when it was opened since it was made; read, not written
                if kept.exists() and kept.stat().st_mtime >= (src / "pass.raw").stat().st_mtime:
                    try:
                        gains = np.load(kept)
                    except UNREADABLE:
                        gains = None
                if gains is None or gains.shape != (width, 3):
                    gains = stripes.gains(data, dpi, frames.film_place(samples, dpi, width, self.model.profile.across))
                numbers = strip_numbers(data, windows, dpi, self.mirror, gains, positive=self.positive)
            return {k: numbers[k] for k in ("auto", "low", "high", "balance", "exposure") if k in numbers}
        except Exception:  # an unreadable neighbour is no reason not to open this scan: its own numbers then
            import traceback
            traceback.print_exc()
            return None

    def with_pass(self, work):
        """work(samples, data) with pass.raw mapped; the mapping is closed after."""
        with open(stored.here(self.dir / "pass.raw"), "rb") as fh:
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

    @property
    def flipped(self) -> bool:
        """Whether the pictures of the whole pass (lines down, pixels of the sensor across) have their columns turned over. Edit
        shows a frame the other way about, pixels down and lines across, turned over for a `mirror`ed film. Laying one over the
        other by a turn alone takes the reverse here: until 2026-12-22 the pass was the mirror image of its frames."""
        return not self.mirror

    def strip_pixels(self) -> int:
        """Pixels of the sensor between two columns of the strip."""
        return STRIP_PIXELS * self.width // frames.WIDTH

    def strip_path(self, numbers: dict | None = None) -> Path:
        """The strip in the cache. 3: every frame with its own shift, the way round of Edit; one kept before that is not shown again."""
        return self.cache / f"strip-3-{self.ktag(numbers)}.jpg"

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
        if self.flipped:
            picture, film = picture[:, ::-1], film[:, ::-1]
        d = develop.density(picture, self.numbers)
        black, white, pivot = np.mean(list(self.stats.values()), axis=0)
        rgb = colour.to_srgb(chain.render_wide(d, self.look(chain.clean(None)), self.exposure, black, white, pivot))
        cols = picture.shape[1]
        for n, (x0, x1, y0, y1) in enumerate(self.windows, 1):  # a frame with its own shift, black, white and pivot, as Edit shows it
            if n in self.stats:
                r, c0, c1 = slice(-(-x0 // kl), -(-x1 // kl)), -(-y0 // kp), -(-y1 // kp)
                c = slice(cols - c1, cols - c0) if self.flipped else slice(c0, c1)
                own = develop.density(picture[r, c], self.numbers, n)
                rgb[r, c] = colour.to_srgb(chain.render_wide(own, self.look(chain.clean(None)), self.exposure, *self.stats[n]))
        rgb[~film] = HOLDER
        return jpeg(rgb, 88)

    def _table_picture(self, data) -> np.ndarray:
        """The reduced pass of the table picture (TABLE_FINER times finer than the strip), float32 rows x columns x 3: the
        colours from their own lines (frames.shift), times the gains of the streaks, turned over where `flipped`."""
        kl = max(1, STRIP_PIXELS * self.dpi // frames.DPI // TABLE_FINER)
        kp = max(1, self.strip_pixels() // TABLE_FINER)
        lag = frames.shift(self.dpi)
        rows = np.arange(0, data.shape[0] - max(lag), kl)
        picture = np.stack([data[rows + lag[c], ::kp, c] for c in range(3)], axis=-1).astype(np.float32)
        picture *= np.where(np.isnan(self.gains), 1.0, self.gains)[::kp][None]
        return picture[:, ::-1] if self.flipped else picture

    @staticmethod
    def _raw_top_of(picture: np.ndarray) -> float:
        """The value that is white in the raw picture: the 99.5th percentile of the reduced picture, at least 1."""
        return max(1.0, float(np.percentile(picture[::4, ::4], 99.5)))

    def _grown(self) -> str:
        """"" for a pass that never grows; for a scan made by hand frame by frame ("model" in scan.json: the 8200i's frames
        are appended to the pass) "-L<lines>": the pictures of the whole pass are made again for a pass that grew."""
        return f"-L{self.pass_lines()}" if self.by_hand else ""

    def _top_path(self) -> Path:
        return self.cache / f"table3-raw-{'m' if self.mirror else 'p'}{self._grown()}{self.other}.top"

    def _keep_raw_top(self, top: float) -> None:
        self.raw_top = top
        try:
            self.cache.mkdir(parents=True, exist_ok=True)
            atomic.write(self._top_path(), repr(top))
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
        columns as displayed (`flipped`); every `step`-th line and column. The three colours of a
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
            cols = self.width - 1 - cols if self.flipped else cols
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
        grown = self._grown()
        path = self.cache / (f"table3-raw-{side}{grown}{self.other}.jpg" if raw else f"table3-{side}-{self.table_key()}{grown}{self.other}.jpg")  # 3: the lines no pass went over are dark, the way round of Edit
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
                for old in self.cache.glob(f"table[23]-{side}*.jpg"):
                    if old != path:
                        old.unlink(missing_ok=True)
            elif grown:  # the pictures (and white) of the pass before it grew
                for old in (*self.cache.glob(f"table[23]-raw-{side}-L*.jpg"), *self.cache.glob(f"table[23]-raw-{side}-L*.top")):
                    if old != path and old != self._top_path():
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
    def pass_ratio(self) -> float:
        """The width of the pass over its length on the film. The reduced pictures of it have whole steps along and across, so
        at a low resolution their own pixels are not square (600 dpi: 1.7 times as long as wide)."""
        return round(self.dpi * frames.WIDTH / (frames.DPI * max(1, self.pass_lines())), 5)

    def strip_window(self, w):
        x0, x1, y0, y1 = w
        kl = max(1, STRIP_PIXELS * self.dpi // frames.DPI)
        kp = self.strip_pixels()
        width = len(range(0, self.width, kp))
        left, right = y0 / kp, y1 / kp
        if self.flipped:
            left, right = width - right, width - left
        return {"x": left, "y": x0 / kl, "w": right - left, "h": (x1 - x0) / kl}

    def info(self) -> dict:
        """What the page knows of the scan. Before "ready" the frames that can already be shown are listed too (the
        first ones, in order, with the numbers they keep; "count" says how many there will be): the page shows them
        while the others are made; the strip and the fill of the whole scan come with "ready". "turning": the
        automatic turn is still at work, "turned" the frames it has turned since the scan was opened."""
        out = {"name": self.dir.name, "path": str(self.dir), "where": folder_text(self.dir), "film_of": self.film_of, "elsewhere": self.dir.parent != scanner.SCANS.resolve(), "custom_cut": self.cut is not None,
               "found": self.found, "holder": self.holder,
               "mirror": self.mirror, "by_hand": self.by_hand, "bw": self.bw, "film": self.film,
               "film_name": self.film_named.get("film_name", ""), "ready": self.ready,
               "error": None if self.dropped else self.error,  # one given up for a newer cut: that one is told next
               "progress": {"stage": self.stage, "done": self.done, "total": self.total},
               "calibration": self.calibration["date"] if self.calibration else None}
        if self.base:
            # the page is told when the pictures of frames it has shown (and the person may have edited) changed with it
            out["base"] = {"frames": self.base["frames"], "moved": bool(self.base_moved), "edited": sorted(int(n) for n in self.edits if n.isdigit()),
                           "note": BASE_MOVED if self.base_moved else ""}
        if self.ready or self.shown:
            ready = self.ready  # read once: the frames of an answer that says "ready" are all of them
            have = sorted(self.density)
            if not ready:  # those made one after another from the first: the page counts on frame n being the n-th
                # "made": every frame that can be shown, in no order (the one just moved on the cut table comes first)
                out["made"] = [{"number": n, "full": list(develop.frame_size(self.windows[n - 1], self.dpi, self.width))[::-1]} for n in have]
                have = [n for i, n in enumerate(have, 1) if n == i]
            out["count"], out["turning"], out["turned"] = len(self.windows), self.turning, list(self.turned)
            out["dpi"], out["preview"] = self.dpi, self.only_preview
            out["lines"], out["pixels"] = self.pass_lines(), self.width  # of the pass: what raw crops are asked in
            out.update(
                strip={"exposure": self.exposure, "range": chain.RANGE, "purity": chain.PURITY,
                       "width": self.strip_size[0], "height": self.strip_size[1],
                       "ratio": self.pass_ratio()},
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
                    atomic.write(path, json.dumps(self.sharp[n]))
            return self.sharp[n]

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
                    atomic.write(path, json.dumps(self.sharp[key]))
            return self.sharp[key]

    def level(self, n: int, level: int) -> np.ndarray:
        self.looked = n
        return self.smaller_of(n, 2**level)

    def smaller_of(self, n: int, k: int) -> np.ndarray:
        """The density of frame n made `k` times smaller, kept (1: the density itself)."""
        kept = self.levels.get((n, k)) if k >= SMALL else None  # a larger one is asked of the density, which so counts as in use
        if kept is None:
            d = self.density[n]  # developed under the frame's own lock, and made smaller under none: nothing else is held up
            kept = self.levels.get((n, k))
            if kept is None:
                kept = self.smaller(d, k).astype(np.float32, copy=False)
                with self.lock:
                    kept = self.levels.setdefault((n, k), kept)
        return kept

    def light_map(self, n: int) -> lights.Guide:
        """How light it is round every place of frame n, for Highlights and Shadows: one map for the page, the small pictures and the export."""
        d, print_ = self.smaller_of(n, lights.times(self.density.shape(n))), lights.Print(self.exposure, *self.stats[n])
        kept = self.light_maps.get(n)
        if kept is None or kept[0] is not d or kept[1] != print_:
            kept = self.light_maps[n] = (d, print_, lights.of(d, print_, bool(self.mirror)))
        return kept[2]

    def smaller(self, d: np.ndarray, k: int) -> np.ndarray:
        """develop.smaller of a frame's density or a part of it."""
        return develop.smaller(d, k, self.exposure)

    def density_crop(self, n: int, u0: float, v0: float, u1: float, v1: float):
        """The balanced density at full size of a part of frame n, for the page's close views: (u0, v0) to
        (u1, v1) are shares of the columns and rows of the frame as the page's texture has it (rows turned
        over for a mirrored pass, not rotated). At most FINE_SIDE pixels a side, cut round the middle.
        Returns the array and the shares it really covers."""
        self.looked = n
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

    # ---- what is learned from the exports (app/scans/learn.py) ----
    def _tone(self, n: int) -> list:
        return learn.tone(learn.sample(self.density[n]), self.numbers, n, self.look)

    def learned(self, n: int) -> dict:
        """What the person's exports say of frame `n`, for the button in Edit: {"on": whether the learning is switched on, "settings":
        corrections on top of Auto or None, "frames" and "strips" they come from}. Nothing is changed by asking."""
        if not learn.chosen(scanner.SCANS, scanner.PREFS_FILE):
            return {"on": False, "settings": None, "frames": 0, "strips": 0}
        known = learn.model(scanner.SCANS, self.film, self.model.key)
        grain = jsonfile.read(scanner.SCANS / scanner.PREFS_FILE).get("grain") is True  # its slider is on the page
        return {"on": True, "settings": known.start(self._tone(n), grain), "frames": len(known.examples), "strips": known.strips}

    def exported(self, n: int, settings: dict, developed: bool) -> None:
        """Frame `n` was written with `settings` (cleaned, before look()): an example to learn from, when the learning is on and
        the scan lies in the scans folder (one opened from elsewhere may be someone else's). `developed`: as a picture. A DNG
        alone holds the negative, for another program to develop: it says nothing of a frame nobody has corrected. Never a
        reason for an export to fail."""
        try:
            if (self.dir.resolve().parent != scanner.SCANS.resolve() or not learn.chosen(scanner.SCANS, scanner.PREFS_FILE)
                    or (not developed and learn.corrections(settings) == learn.NONE)):
                return
            strip = jsonfile.read(self.dir / "scan.json").get("of")
            strip = strip if isinstance(strip, str) and strip else self.dir.name
            label = self.labels[n - 1] if n <= len(self.labels) else n
            auto = {"exposure": self.exposure, **self.numbers["frames"][n - 1]}
            learn.add(scanner.SCANS, learn.example(f"{strip}/{label}", strip, self.film, self.model.key, self._tone(n), auto, settings))
        except Exception:
            import traceback
            traceback.print_exc()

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
        unlit = () if chain.lit(s) else ("highlights", "shadows")  # a frame without them keeps the key it had before there were any, and its kept repair
        what = [develop.code(), n, bool(self.mirror), [int(v) for v in self.windows[n - 1]], self.dpi, self.width, self.numbers,
                {k: v for k, v in s.items() if k != "patch" and k not in unlit}, raw, gains]
        return hashlib.sha1(json.dumps(what, sort_keys=True).encode()).hexdigest()[:16]

    def put_settings(self, n: int, settings: dict) -> dict:
        s = chain.clean(settings)
        path = self.dir / "edit.json"
        with self.lock, jsonfile.changing:
            self.edits[str(n)] = s
            # a scan fed by hand grows while it is open: the corrections of a frame added since are the station's (joins.add_settings)
            kept = jsonfile.read(path).get("frames")
            added = {k: v for k, v in kept.items() if k.isdigit() and int(k) > len(self.windows)} if self.by_hand and isinstance(kept, dict) else {}
            atomic.write(path, json.dumps({"frames": {**added, **self.edits}, **self._places()}, indent=1))
        return s

    def _places(self) -> dict:
        """What edit.json of a preview nobody has cut says of the windows its frame numbers are of, which the plan of its
        scan may not share (joins.carry_from_preview)."""
        found = self.windows and not self.cut and not self.by_hand and self.only_preview
        return {"windows": [[int(v) for v in w] for w in self.windows]} if found else {}

    def _keep_places(self) -> None:
        """The frames may have been found anew since the corrections were made: the numbers are now of these."""
        with self.lock, jsonfile.changing:
            doc, places = jsonfile.read(self.dir / "edit.json"), self._places()
            if places and doc.get("frames") and doc.get("windows") != places["windows"]:
                try:
                    atomic.write(self.dir / "edit.json", json.dumps({**doc, **places}, indent=1))
                except OSError:
                    pass  # a folder that cannot be written opens all the same

    def render(self, n: int, d: np.ndarray, settings: dict | None = None, space: str = "srgb", at: tuple = (0.0, 0.0, 1.0, 1.0)) -> np.ndarray:
        """The picture burned for an output: "srgb" (previews, thumbnails), "p3" (Display P3, what a P3 canvas
        shows), "p3proof" (the sRGB burn re-expressed in P3: what the sRGB file looks like on a P3 canvas).
        `at`: the part of the frame `d` (rows, columns, 3) is of, in shares of its columns and rows."""
        black, white, pivot = self.stats[n]
        s = self.look(self.settings(n) if settings is None else chain.clean(settings))
        base = lights.base(self.light_map(n), d, at, lights.Print(self.exposure, black, white, pivot)) if chain.lit(s) else None
        wide = chain.render_wide(d, s, self.exposure, black, white, pivot, base=base)
        return {"srgb": colour.to_srgb, "p3": colour.to_display_p3, "p3proof": colour.srgb_proof_in_p3}[space](wide)

    def grain_level(self, n: int, settings: dict) -> dict:
        """The grain level of frame n by tone (detail.measure_grain), measured on the centre of the
        frame rendered with the colour settings but without detail work; kept in memory per frame
        and those settings (a change of colour measures again; the detail sliders do not). `settings`: as the
        picture is made with them (cleaned, after look(), which on a slide must not be done twice)."""
        key = (n, json.dumps({k: v for k, v in settings.items() if k not in ("rotation", "patch", *detail.KEYS)}, sort_keys=True))
        with self.grain_lock:
            if key not in self.grain:
                plain = chain.Clean({**settings, **{k: 0.0 for k in detail.KEYS}})
                plain.light = getattr(settings, "light", None)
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

    def detail_crop(self, n: int, settings: dict, cx: float, cy: float, w: int, h: int, kind: str | None = None,
                    space: str | None = None) -> bytes:
        """JPEG of w x h full-size pixels of the developed, turned frame round (cx, cy) (0..1): exactly
        what the export writes there; `space` "p3": as a wide screen shows it, for the page to lay over its canvas. The region is rendered with the margin the filters read.
        No lock is held: crops, the table picture and the thumbnails do not wait for one another, and the last
        crops are kept (the same frame, settings and place: the same bytes). `kind`: latest()."""
        check = self.latest(kind)
        s = self.look(chain.clean(settings), n)
        W, H = self.final_size(n, s["rotation"])
        w, h = max(1, min(w, W)), max(1, min(h, H))
        x0, y0 = min(max(round(cx * W - w / 2), 0), W - w), min(max(round(cy * H - h / 2), 0), H - h)
        key, self.crops_at = (self.frame_key(n, s), x0, y0, w, h, space), time.monotonic()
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
        crop = develop.orient(develop.burn_rows(v[r0 - region[0] : r1 - region[0], c0 - region[2] : c1 - region[2]], space, progress=check), self.mirror, s["rotation"])
        body = jpeg(crop, 92, space)
        with self.crops_lock:
            self.crops[key] = body
            while len(self.crops) > 1 and sum(len(b) for b in self.crops.values()) > CROPS_KEPT:
                del self.crops[next(iter(self.crops))]  # the oldest
        return body

    def let_go(self, pictures: float = 0.0, frames: float = 0.0) -> bool:
        """What is kept only to be shown again sooner, let go; whether there was anything: the crops and the frame of Fit not
        asked for in `pictures` seconds, the density of every frame not asked for in `frames` seconds (35 of 37 MB a frame of 3900 dpi:
        the SMALL ones stay; made again from the cache in 0.1 to 0.6 s), but for the frame Edit shows. Nothing on the disk. Not waited
        for: a picture being made is in use."""
        now, had = time.monotonic(), False
        if self.crops and now - self.crops_at >= pictures:
            with self.crops_lock:
                self.crops.clear()
            had = True
        if self.fit_cache and now - self.fit_at >= pictures and self.detail_lock.acquire(blocking=False):
            try:
                self.fit_cache.clear()
                had = True
            finally:
                self.detail_lock.release()
        if self.kept.is_set():  # the previews are in the cache
            had = self.density.let_go(frames, self.looked) or had
            with self.lock:
                for key in [(n, k) for n, k in self.levels if k < SMALL and not self.density.held(n)]:
                    del self.levels[key]
        return had

    def detail_fit(self, n: int, settings: dict, fit: int, kind: str | None = None, space: str | None = None) -> bytes:
        """JPEG of the whole frame rendered at full size with the settings (the last render is kept per
        frame and settings), reduced with Lanczos to fit a square of `fit` pixels (develop.fitted). `space`: detail_crop. `kind`: latest(); a request
        that waited for the render of an older one and is itself no longer the newest renders nothing."""
        check = self.latest(kind)
        s = self.look(chain.clean(settings), n)
        key = (n, json.dumps({k: v for k, v in s.items() if k not in ("patch",)}, sort_keys=True), space)
        grain = self.grain_level(n, s) if self.needs_grain(s) else None
        with self.detail_lock:  # one whole frame is kept (107 MB): one render at a time
            check()
            if self.fit_cache.get("key") != key:
                self.fit_cache.clear()  # before the render: a render given up leaves no picture under another's key
                words = self.with_pass(lambda samples, data: develop.developed(
                    data, self.windows[n - 1], self.dpi, self.mirror, self.gains, self.numbers, n, s, grain, space=space, progress=check))
                self.fit_cache["key"], self.fit_cache["words"] = key, words
            words, self.fit_at = self.fit_cache["words"], time.monotonic()
        k = min(1.0, fit / max(words.shape[:2]))
        size = (max(1, round(words.shape[1] * k)), max(1, round(words.shape[0] * k)))
        return develop.page_picture(develop.fitted(words, size), quality=92, icc_profile=page_profile(space))

    def upright(self, n: int) -> int | None:
        """The turn that puts frame n upright, or None when it is not sure (the turn already set is then left alone)."""
        return self.upright_of(n)[0]

    def upright_of(self, n: int) -> tuple[int | None, str, float | None]:
        """(the turn that puts frame n upright, by what, how sure). With the model (app/scans/orient.py) by "model": from the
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
        with self.lock, jsonfile.changing:
            kept = self.turned_by()
            for n, who in marks.items():
                if who is None:
                    kept.pop(str(n), None)
                else:
                    kept[str(n)] = who
            atomic.write(self.dir / TURNS_FILE, json.dumps(kept, indent=1))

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
            k = max(1, round(self.density.shape(n)[1] / size))
            kept = jpeg(np.rot90(self.render(n, self.smaller_of(n, k)), -s["rotation"] // 90), 85)
            if len(self.thumbs) > 200:
                self.thumbs.clear()
            self.thumbs[key] = kept
        return kept
