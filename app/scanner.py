"""The scanner side of the film scanner application: no HTTP in here.

A Station owns one Driver (optiscan/driver.py), or a SimulatedDriver, and one
worker thread. The worker runs one job at a time and all USB access happens
on it. The page polls snapshot() and strip_rows(). A job runs exactly the one
driver method its button names: nothing is chained, and nothing is sent to
the scanner unless the person pressed that button. snapshot() and strip_rows()
only return what is stored; they never touch USB.
"""

from __future__ import annotations

import contextlib
import io
import itertools
import json
import queue
import shutil
import sys
import threading
import time
from collections import deque
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from optiscan import detect, frames, framescan, load as load_seq, meter, of8300i, scan as scan_seq, session  # noqa: E402
from optiscan.driver import EJECT_PRESSED, Busy, Driver, Refused, ScanOptions, Stopped, VendorAppRunning  # noqa: E402
from optiscan.usbio import ScannerNotFound  # noqa: E402
from optiscan.picture import defects, fill, wide  # noqa: E402  (numpy, like the rest of the station)

SCANS = ROOT / "local" / "scans"
CALIBRATION_FILE = "scanner-calibration.json"  # in SCANS: what the last calibration found; a new one replaces it
CALIBRATION_DIR = "calibration"  # in SCANS: the passes of the calibration (no pass.raw directly in it, so no scan list shows them)
STRIP_PIXELS = 43          # every 43rd pixel of the sensor, as app/server.py's strip
STRIP_WAIT_SECONDS = 600.0  # how long the holder waits away from the home sensor after a preview or a scan for the next Scan; then it is brought home
LOAD_WAIT_SECONDS = 120.0  # how long Load waits for the holder to be pushed in
LOG_LINES = 50
DPIS = (300, 1200, 1800, 3600, 7200)  # below 3600: the fast passes of scan --dpi, in half steps, exposure 1
EXPOSURES = (1, 2, 3)
WIDE_DPIS = (3600, 7200)   # a pass at sensor speed 1 (lines of 10368 pixels) is made at these only
PLAN_SCALE = frames.DPI // meter.PRESCAN_DPI  # lines of a whole pass at 3600 per line of the preview
CUT_FILE = "cut.json"      # the frame windows beside pass.raw (app/server.py reads it)
FRAME_MOST = 8             # the longest exposure of a frame's own pass that the page may ask for
WAY_OUT = "Off 10 s, on, then Eject."
MORE_OUT = "Eject again, or hold Eject on the scanner: an inch a move."
OUT_MOVES = 12  # Ejects at most when the program closes (Station.release): as start.OUT_MOVES_MOST moves of an inch


def home_text(path: Path) -> str:
    """The folder with the home folder written as ~."""
    text, home = str(path), str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


def strip_step(dpi: int) -> int:
    """Lines of the pass between two rows of the strip."""
    return max(1, STRIP_PIXELS * dpi // frames.DPI)


STRIP_WIDTH = len(range(0, frames.WIDTH, STRIP_PIXELS))
# The picture of a pass under way that the Scan window shows large: this many times finer than the strip each way
# (as the picture of the pass on the cutting table, app/server.py TABLE_FINER).
FINE = 4
KEPT_PLAN_HOURS = 3  # how long before a whole scan a preview may have been made and still give its frames (Station.plan)
FINE_PIXELS = max(1, STRIP_PIXELS // FINE)
FINE_WIDTH = len(range(0, frames.WIDTH, FINE_PIXELS))


def fine_step(dpi: int) -> int:
    """Lines of the pass between two rows of the fine picture."""
    return max(1, strip_step(dpi) // FINE)

# Strip columns that lie within the film across the holder (frames.ACROSS, an edge of fill.MARGIN pixels left out).
FILM_COLUMNS = np.array([j for j in range(STRIP_WIDTH)
                         if frames.ACROSS[0] + 120 <= j * STRIP_PIXELS <= frames.ACROSS[1] - 120])


def film_rows(dpi: int, first_row: int, count: int, k: int) -> np.ndarray:
    """Which of `count` rows of the strip, from row number `first_row` (a row is every k-th line), lie inside a
    window of the holder as it sits in the recordings (frames._windows; the real edges are found later), a
    meter.INSET share of each end left out. The colour shift is ignored: a rough number."""
    line = (first_row + np.arange(count)) * k
    inside = np.zeros(count, dtype=bool)
    for a, b in frames._windows(dpi):
        inset = int((b - a) * 0.04)
        inside |= (line >= a + inset) & (line < b - inset)
    return inside


# The buttons on the scanner, by the byte each sends on the interrupt endpoint (docs/protocol.md, "Interrupt bytes
# and the eject"; pressed one by one on the scanner 2026-12-09). What a press does is the page's business: Eject
# ejects, the three others do what the person set for them there.
BUTTONS = {0x44: "eject", 0x20: "positive", 0x40: "negative", 0x04: "custom"}
LISTEN_SECONDS = 0.2  # between two looks at the buttons while nothing else runs


def write_atomic(path: Path, text: str) -> None:
    """`text` into `path` through a file beside it: a crash leaves the old file or the new one, never half of one."""
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)


def plain_name(name) -> bool:
    """Whether `name` is the name of a folder right inside the scans folder: no path, not "." or ".."."""
    return isinstance(name, str) and name not in ("", ".", "..") and Path(name).name == name


class Station:
    def __init__(self, make_driver=None, scans: Path = SCANS, load_seconds: float = LOAD_WAIT_SECONDS, make_8300i=None, look=None):
        """make_driver(report) -> a driver; called on the first Connect, never
        before. The default makes the real Driver, which opens USB only in
        connect(). When that finds no OpticFilm 135 and an OpticFilm 8300i is on
        USB, Connect goes on with make_8300i(report) (default: optiscan/of8300i.py's
        Driver, through pyopticfilm); a make_driver that makes an 8300i driver
        itself (kind "8300i") is used as it is. `look` lists the scanners on USB
        (default: optiscan/detect.py, which opens none of them)."""
        def make(report):
            driver = Driver(report=report)
            driver.eject_button = True  # the Eject button of the scanner ends a pass, and the holder comes out
            return driver

        self._make = make_driver or make
        self._make_8300i = make_8300i or (lambda report: of8300i.Driver(report=report))
        self._look_for_8300i = make_driver is None or make_8300i is not None  # the simulations of the 135 stay with it
        self._look = look or detect.on_usb
        self._on_usb: list = []  # what the last look at the bus found when no OpticFilm 135 was there
        self._strip8 = None  # the strip of OpticFilm 8300i frames that Scan frame adds to: {"folder", "dpi", "frames"}
        self._added8 = 0  # frames of the 8300i written in this run of the program (the page opens the strip anew on each)
        self.scans, self.load_seconds = Path(scans), load_seconds
        self._driver = None
        self._lock = threading.Lock()
        self._jobs: queue.Queue = queue.Queue()
        self._worker = None
        self._busy = None
        self._connected, self._stale = False, False
        self._out_after = False  # the Stop that runs came from Eject: the holder comes out after it
        self._inside = False  # a pass stopped with the holder inside: Connect starts nothing until Eject has brought it out
        self._status, self._message, self._error = None, "", None
        self._holder = None  # True: loaded, False: out, None: not known
        self._button = {"serial": 0, "byte": None, "name": None}  # the last press of a button on the scanner
        self._heard = False  # the bytes from before the listening began have been dropped
        self._log = deque(maxlen=LOG_LINES)
        self._pass = None
        self._rows: list = []
        self._fine: list = []  # the same pass FINE times finer, for the large picture of the Scan window
        self._pending = bytearray()
        self._lines = 0
        self._only = None  # (colours shown, factor) of a later pass of a frame while it runs: see _scan_frames
        self._align = None  # a later pass of a frame while its place against the first is found: see _over
        self._base = []  # the fine rows as the first pass of the frame left them (a later pass is placed on them)
        self._shift_lines = 0  # lines by which the running pass lies off its planned place in the live picture
        self._back = None  # (first line, lines) of the strip a backward pass covers while it runs: its lines count down
        self._line_bytes = session.LINE_BYTES
        self._raw = None  # where the raw lines of the pass under way (or made last) are on the disk (Station.raw_lines)
        self._last_scan = None
        self._folder = None  # the folder the last job wrote (or writes) its files into
        self._scanned: dict = {}  # dpi of a scan of frames -> the numbers of the frames scanned in this strip at it (a new scan of one replaces it)
        self._strip_root = None  # the preview the frames scanned so far in this strip go back to: scans after an Eject add to them
        self._ejected = False  # after the eject: the holder pushed in again is loaded by itself, as the vendor's driver does
        self.on_lines_in = None  # called with the folder of a pass when its last line is on the disk, before the holder is back
        self._plan = None  # (key, plan) of the preview measured last
        self._progress = None  # fn(bytes got): where a scan without a live picture (sensor speed 1, frame by frame) is, from the driver's count
        self._previewed: dict = {}  # preview -> the last preview made frame by frame from its frames (Station._preview_base)
        self._loads, self._loaded_at = 0, 0.0  # holders loaded in this run of the program, and when the last was
        self._loaded_here = False  # a holder was loaded in this run of the program: a preview on the disk may be of other film
        self._hist = fill.Histogram()
        self._hist_basis, self._hist_exposure = "film", None
        self._activity = None  # what the job under way is doing now (Station._stage); None when idle
        self._revision = 0  # of the strip: +1 on every batch of rows rewritten after they were shown (_over, _strip_from)
        self._changes: dict = {"coarse": [], "fine": []}  # per rewrite batch: (revision, first row, end row)
        # The strip without idle moves (Driver.strip_preview, strip_frames; docs/protocol.md, "A strip without idle moves"):
        # Preview leaves the holder at the far end and Scan goes on from there, and every Scan from where the one before
        # left it ("Every scan from where the holder stands"). False: as before, the holder home after the preview.
        self.one_way = True
        self._strip_since = None  # when a preview or a scan left the holder away from the home sensor (time.monotonic)

    # ---- what the page asks ----
    def snapshot(self) -> dict:
        with self._lock:
            p = None
            if self._pass:
                p = dict(self._pass)
                end = p.pop("end", None)
                p["id"] = int(p["start"] * 1000)  # which pass these rows are of: the page drops the rows of another one
                p["seconds"] = round((end or time.monotonic()) - p.pop("start"), 1)
                p["rows"] = len(self._rows)
                p["fine_rows"] = len(self._fine)
                p["of_fine"] = -(-p["of_rows"] * strip_step(p["dpi"]) // fine_step(p["dpi"]))
                # How full the converter is so far: the thinnest place and the median of the rows that lay inside the
                # windows of the holder (basis "film"); the raw converter share for a pass at sensor speed 1, whose
                # rows are not flattened by the chip. See optiscan/picture/fill.py; "whole strip, live".
                p["fill"] = self._hist.result(p.get("exposure"), self._hist_basis, EXPOSURES)
                p["revision"] = self._revision
                # where the scanner reads now, in lines of a whole pass and in rows of the fine picture: in a later pass
                # of a frame the rows are there already, and only this says where the pass is
                at = self._lines if self._back is None else max(self._back[0], 2 * self._back[0] + self._back[1] - self._lines)
                at += self._shift_lines  # a later pass of a frame where its picture lies (_over), not where the plan put it
                p["at_line"] = at
                p["backward"] = self._back is not None  # the rows are there and the pass comes up them: the page follows at_fine
                p["at_fine"] = round(at / fine_step(p["dpi"]), 2)
            status = self._status
            model = status["usb"]["model"] if status else None
            activity = None
            if self._activity:
                activity = dict(self._activity)
                activity["seconds"] = round(time.monotonic() - activity.pop("since"), 1)
            kind = getattr(self._driver, "kind", "135") if self._driver is not None else None
            strip8 = dict(self._strip8, folder=str(self._strip8["folder"]), added=self._added8) if self._strip8 else None
            return {"connected": self._connected, "model": model, "kind": kind, "strip8300i": strip8, "busy": self._busy, "status": status,
                    "message": self._message, "error": self._error, "log": list(self._log), "pass": p,
                    "activity": activity, "last_scan": self._last_scan, "holder": self._holder, "loads": self._loads, "button": dict(self._button),
                    "scanned": {str(d): list(n) for d, n in self._scanned.items()},
                    "folder": str(self._folder) if self._folder else None, "folder_text": home_text(self._folder) if self._folder else None}

    def raw_pass(self) -> dict | None:
        """{"dpi", "whole" (lines of a whole pass), "width" (pixels in a line), "mirror"} of the pass whose raw lines raw_lines
        and raw_window serve, or None (no pass yet, a calibration)."""
        with self._lock:
            raw = self._raw
            return None if raw is None else {k: raw[k] for k in ("dpi", "whole", "width", "mirror")}

    def raw_lines(self, first: int, count: int, step: int = 1) -> tuple:
        """(lines, have): lines `first`, `first` + step, ... below `first` + `count` of the pass the station is making or made last,
        as an array (n, width, 3) uint16 straight from the files the driver writes, and the number of lines of the pass that hold
        data so far. (None, 0) when there is no such pass. Never reads past what on_data has delivered, so a line half written is
        not served; the array is empty (n = 0) when the region has no lines yet.
        A plain scan: lines 0 .. delivered of out/pass.raw. A frames job: the lines at_line .. at_line + delivered of the first pass
        of each frame (out/frame-N.raw), zeros between the frames (or the lines of the preview before, for a preview frame by
        frame); once the passes are joined, out/pass.raw. A wide pass (sensor speed 1) and a calibration are not served
        (a frames job at sensor speed 1 has its lines from raw_window while it runs)."""
        with self._lock:
            raw = self._raw
            if raw is None:
                return None, 0
            raw, delivered, got = dict(raw), self._lines, list(raw.get("got", ()))
        if raw.get("wide") and not raw["joined"]:
            got = [0] * len(got)  # counted for raw_window: the frame files here are not made yet, or not yet the right way round
        first = max(0, first)
        width, size = raw["width"], raw["width"] * 6
        try:
            if raw["kind"] == "plain" or raw["joined"]:
                path = raw["path"] if raw["kind"] == "plain" else raw["out"] / "pass.raw"
                have = min(delivered, raw["whole"]) if raw["kind"] == "plain" else raw["whole"]
                have = min(have, path.stat().st_size // size)
                n = len(range(first, min(first + count, have), step))
                if n <= 0:
                    return np.zeros((0, width, 3), dtype="<u2"), have
                data = np.memmap(path, dtype="<u2", mode="r", shape=(have, width, 3))
                return np.array(data[first : first + (n - 1) * step + 1 : step]), have
            firsts = [(number, p) for number, p in enumerate(raw["passes"]) if p["pass_of_frame"] == 0]
            ready = {}  # pass number -> (path, first line, end line) of what is in its file
            for number, p in firsts:
                path = raw["out"] / f"frame-{number + 1}.raw"
                try:
                    lines = min(got[number], path.stat().st_size // size)
                except OSError:
                    lines = 0
                if lines:
                    ready[number] = (path, p["at_line"], p["at_line"] + lines)
            have = max([end for _, _, end in ready.values()], default=0)
            index = np.arange(first, min(first + count, have), step)
            result = np.zeros((len(index), width, 3), dtype="<u2")
            kept = raw["kept"]
            if kept is not None and len(index):
                inside = index < len(kept)
                result[inside] = kept[index[inside]]
            for path, lo, end in ready.values():
                mine = (index >= lo) & (index < end)
                if mine.any():
                    data = np.memmap(path, dtype="<u2", mode="r", shape=(end - lo, width, 3))
                    result[mine] = data[index[mine] - lo]
            return result, have
        except (OSError, ValueError):
            return None, 0  # the files are gone (the passes were joined while this looked) or not there yet

    def raw_window(self, first: int, count: int, step: int = 1) -> tuple:
        """(lines, first, more, have): raw_lines for the page's crops, of any pass that has lines to show. `first` is the
        line of the pass the first of `lines` is; `more`: the region asked for has lines the scanner has yet to read
        (the crop is worth asking for again). A frames job at sensor speed 1 while it runs (raw_lines has nothing of
        it): the first pass of each frame from frame-N-sensor.raw as the driver flushes it, the two rows brought
        together and averaged as optiscan/picture/wide.py does after the run, with the levels of the still lines when
        they are on the disk (`levels_in`; else the samples as the sensor gave them). Of the region, the longest run
        of lines without a line still to come is given: a backward pass fills a region from its far side."""
        with self._lock:
            raw = self._raw
            if raw is not None:
                raw, got = dict(raw), list(raw.get("got", ()))
        if raw is None or not raw.get("wide") or raw["joined"]:
            lines, have = self.raw_lines(first, count, step)
            return lines, max(0, first), False, have
        whole, width = raw["whole"], raw["width"]
        index = np.arange(max(0, first), min(first + count, whole), step)
        if not len(index):
            return None, max(0, first), False, whole
        here, coming, parts = np.zeros(len(index), bool), np.zeros(len(index), bool), []
        for number, p in enumerate(raw["passes"]):
            if p["pass_of_frame"] != 0 or p.get("crossing"):
                continue
            lo, end, n = p["at_line"], p["at_line"] + p["lines"], min(got[number], p["lines"])
            a, b = (end - n, end) if p.get("reverse") else (lo, lo + n)  # a backward pass: its first line is the last of its region
            mine = (index >= a) & (index < b)
            coming |= (index >= lo) & (index < end) & ~mine
            if mine.any():
                here |= mine
                parts.append((number, p, n, mine))
        edges = np.flatnonzero(np.diff(np.concatenate(([0], (~coming).astype(np.int8), [0]))))
        runs = [(a, b) for a, b in zip(edges[::2], edges[1::2]) if here[a:b].any()]
        if not runs:
            return None, max(0, first), bool(coming.any()), whole
        a, b = max(runs, key=lambda r: here[r[0] : r[1]].sum())
        result = np.zeros((b - a, width, 3), dtype="<u2")
        pixels = raw["sensor_bytes"] // 6
        try:
            for number, p, n, mine in parts:
                mine = mine[a:b]
                if not mine.any():
                    continue
                dark, gain = self._levels(raw, p["exposure"])
                sensor = np.memmap(raw["out"] / f"frame-{number + 1}-sensor.raw", dtype="<u2", mode="r", shape=(n, pixels, 3))
                lines = index[a:b][mine]
                at = p["at_line"] + p["lines"] - 1 - lines if p.get("reverse") else lines - p["at_line"]
                distance = wide.row_distance(p.get("dpi", raw["dpi"])) * (-1 if p.get("reverse") else 1)
                result[mine] = wide.picked(sensor, at, dark, gain, distance, pixels != width)
        except (OSError, ValueError):
            return None, max(0, first), True, whole  # the sensor files are gone: the passes are being joined
        return result, int(index[a]), bool(coming.any()), whole

    @staticmethod
    def _levels(raw: dict, exposure: float) -> tuple:
        """(dark, gain) of optiscan/picture/wide.py for a pass at `exposure` from the first folder of raw["levels_in"] that
        has the still lines, or (None, None); found once for an exposure of a job."""
        known = raw["levels"]  # the job's own dict: shared by the copies raw_window takes
        if exposure not in known:
            known[exposure] = (None, None)
            for folder in raw["levels_in"]:
                try:
                    known[exposure] = wide.levels(folder, exposure)[:2]
                    break
                except (OSError, KeyError, ValueError):
                    continue
        return known[exposure]

    def strip_rows(self, since: int = 0, fine: bool = False) -> tuple:
        """(first_row, rows) with rows of shape (n, STRIP_WIDTH, 3), uint16; `fine`: of the fine picture,
        (n, FINE_WIDTH, 3)."""
        return self.strip_view(since, fine)[:2]

    def strip_view(self, since: int = 0, fine: bool = False) -> tuple:
        """(first_row, rows, revision): strip_rows with the revision of the strip as it was when the rows were taken."""
        with self._lock:
            rows = self._fine if fine else self._rows
            since = min(max(0, since), len(rows))
            got, revision = rows[since:], self._revision
        return since, self._stack(got, fine), revision

    def strip_changes(self, after: int, fine: bool = False) -> tuple:
        """(revision, first_row, rows): the one span of rows, from the first to the last, that a later pass of a frame
        rewrote after revision `after` (rows of strip_rows' shape; none if nothing was rewritten since). The strip
        itself is append-only: the page asks for the rows it has not got with strip_rows and for these with this."""
        with self._lock:
            rows = self._fine if fine else self._rows
            spans = [(a, b) for revision, a, b in self._changes["fine" if fine else "coarse"] if revision > after]
            first, end = (min(a for a, _ in spans), max(b for _, b in spans)) if spans else (0, 0)
            got, revision = rows[first:end], self._revision
        return revision, first, self._stack(got, fine)

    @staticmethod
    def _stack(got: list, fine: bool) -> np.ndarray:
        if not got:
            return np.zeros((0, FINE_WIDTH if fine else STRIP_WIDTH, 3), dtype="<u2")
        return np.stack(got)

    # ---- the buttons: each returns False if a job is running ----
    def connect(self) -> bool:
        return self._submit("connect", self._connect)

    def prepare(self) -> bool:
        """The one button of the page: connect, then whatever the state of the
        scanner allows next, in a row: the cold start and the wait for the
        holder to be pushed in. Each step is the driver's own call with its own
        check; from a state none of them starts from, nothing is sent."""
        return self._submit("prepare", self._prepare)

    def start(self) -> bool:
        if self._refused_on_8300i("Start"):
            return True
        return self._submit("start", lambda: self._call("start", lambda d: d.start(), "Started."))

    def load(self) -> bool:
        if self._refused_on_8300i("Load"):
            return True
        def job() -> None:
            if self._call("load", lambda d: d.load(self.load_seconds), "Ready.") is not None:
                self._loaded()
        return self._submit("load", job)

    def eject(self) -> bool:
        if self._refused_on_8300i("Eject"):
            return True
        return self._submit("eject", self._eject)

    def _is_8300i(self) -> bool:
        return getattr(self._driver, "kind", None) == "8300i"

    def _refused_on_8300i(self, what: str) -> bool:
        """With an OpticFilm 8300i connected, the buttons of the 135's holder and passes do nothing but say so (they would
        call the 135's sequences). True when refused; False while a job runs, which _submit then refuses as busy."""
        with self._lock:
            if not self._is_8300i() or self._busy:
                return False
        self._fail("refused", f"{what} is for the OpticFilm 135. With the {of8300i.NAME}: push the holder to a frame and press Scan frame.")
        return True

    def _drop_preview(self) -> None:
        """The holder is out: the preview and its frames are dropped (the next step is Preview again). The scanned strip
        stays: the next frames scanned add to it (_strip_root)."""
        with self._lock:
            self._plan, self._loaded_at = None, time.time()  # (_previewed stays: it is where the next frames add up)

    def new_strip(self) -> bool:
        """Another strip of film next: the frames, the preview and the live picture of the one before are forgotten, so
        that the next preview is a whole pass and the next scan of frames does not add to the old one. The files stay
        on the disk. False while a job runs."""
        with self._lock:
            if self._busy:
                return False
            self._plan, self._previewed, self._strip_root, self._scanned, self._loaded_at = None, {}, None, {}, time.time()
            self._rows, self._fine, self._pending, self._lines, self._back = [], [], bytearray(), 0, None
            self._only = None
            self._revision, self._changes = 0, {"coarse": [], "fine": []}
            self._pass, self._error, self._folder, self._raw = None, None, None, None
            self._strip8 = None  # the next frame of the 8300i starts a strip folder of its own
            self._message = ("New strip: the next frame starts a new folder." if self._is_8300i()
                             else "New strip: Preview finds its frames.")
        return True

    def set_scans(self, folder: Path) -> bool:
        """Another scans folder for the jobs to come. False while a job runs: a job reads the folder as it goes."""
        with self._lock:
            if self._busy:
                return False
            self.scans = folder
            self._strip8 = None  # the strip of the 8300i is in the folder before: the next frame starts one here
        return True

    def scan(self, options: dict) -> bool:
        if self._refused_on_8300i("Preview"):
            return True
        with self._lock:
            if self._busy:
                return False
        try:
            dpi, exposure, mirror, speed, ultra, half = self._check(options)
        except ValueError as e:
            with self._lock:
                self._error = {"kind": "refused", "text": str(e)}
                self._message = str(e)
            return True
        return self._submit("scan", lambda: self._scan(dpi, exposure, mirror, speed, ultra=ultra, half=half))

    def plan(self, folder: Path) -> dict:
        """What a preview (a pass at 300 dpi in `folder`) says about the frames: for each its place in a whole pass
        at 3600 dpi, the lines a pass over it alone takes, and the longest exposure of EXPOSURES its film can take
        (optiscan/meter.py). Reads the file only; {"error"} when the folder holds no preview."""
        folder = Path(folder)
        raw = folder / "pass.raw"
        try:
            about = json.loads((folder / "scan.json").read_text())
        except (OSError, ValueError):
            about = {}
        preview_bytes = session.pass_lines(meter.PRESCAN_DPI) * session.LINE_BYTES  # a preview made by the command line has no scan.json
        # (a preview made frame by frame has the size of a preview, but its frames are not at exposure 1: no plan comes from it)
        with self._lock:
            loaded_at, holder_out = self._loaded_at, self._holder is False
        if raw.exists() and loaded_at and raw.stat().st_mtime < loaded_at:  # made before the holder now inside was loaded (or taken out)
            if holder_out:
                return {"error": "Frames are measured on a preview: press Preview first."}
            return {"error": "The holder was loaded after this preview: press Preview to find the frames of the film inside."}
        if not raw.exists() or about.get("dpi", meter.PRESCAN_DPI) != meter.PRESCAN_DPI or raw.stat().st_size != preview_bytes or "frames" in about:
            # A whole scan is open: the frames of the last preview still stand while that film is in the holder. The
            # preview measured last in this run of the program; after a restart, the newest preview on the disk made
            # before the open scan and no more than KEPT_PLAN_HOURS before it.
            with self._lock:
                kept, holder, loaded_here = self._plan, self._holder, self._loaded_here
            if holder is False:
                return {"error": "Frames are measured on a preview: press Preview first."}
            if kept and (self.scans / kept[1]["name"] / "pass.raw").exists():
                return {**kept[1], "kept": True}
            if raw.exists() and not loaded_here:
                try:
                    older = [d for d in sorted(self.scans.glob("*"), reverse=True)
                             if d.name < folder.name and (d / "pass.raw").is_file() and (d / "pass.raw").stat().st_size == preview_bytes
                             and not (d / "passes.json").exists()
                             and raw.stat().st_mtime - (d / "pass.raw").stat().st_mtime < KEPT_PLAN_HOURS * 3600]
                except OSError:
                    older = []
                if older and folder.parent.resolve() == self.scans.resolve():
                    found = self.plan(older[0])
                    if "frames" in found:
                        return {**found, "kept": True}
            return {"error": "Frames are measured on a preview: press Preview first."}
        key = (str(folder), raw.stat().st_mtime_ns)
        with self._lock:
            if self._plan and self._plan[0] == key:
                return self._plan[1]
        data = np.fromfile(raw, dtype="<u2")
        result = meter.measure(frames.words(memoryview(data).cast("B")), white_line=folder / meter.WHITE_LINE)
        out = {"name": folder.name, "frames": [
            {"number": n, "first_line": f["pass"]["first_line"], "lines": f["pass"]["lines"],
             "window": [f["lines"][0] * PLAN_SCALE, f["lines"][1] * PLAN_SCALE, *f["pixels"]],
             # where the frame lies in a pass at 3600 dpi, which comes fewer lines late than the preview (meter.to_3600): its cut there
             "cut": [meter.to_3600(f["lines"][0], meter.PRESCAN_DPI), meter.to_3600(f["lines"][1], meter.PRESCAN_DPI), *f["pixels"]],
             "pixels": list(f["pass"]["pixels"]), "seconds": round(f["pass"]["lines"] * meter.SECONDS_PER_LINE, 1),
             # "advised": the longest exposure the frame's film takes in all three colours; "sweep": the passes
             # of the mode that gives green and blue a pass of their own (meter.frame_plan)
             **{{"exposure": "advised"}.get(k, k): v for k, v in meter.frame_plan(f["picture_peak"], FRAME_MOST, result["open_light"]).items()}}
            for n, f in enumerate(result["frames"], 1)]}
        with self._lock:
            self._plan = (key, out)
        return out

    def scan_frames(self, options: dict) -> bool:
        """The scan frame by frame: `options` has "name" (the preview among the scans), "frames" (one entry per
        frame of its plan: {"exposure": a number from 1 to FRAME_MOST, or 0 to leave the frame out, "colours":
        true for a pass of their own for green and blue}; "exposures", a list of numbers, is the same without
        "colours") and "mirror". With "preview" true every pass is a quick one at 300 dpi (framescan.preview_weave):
        the frames as they come out at these exposures, in a fraction of the time."""
        if self._refused_on_8300i("Scan of the preview's frames"):
            return True
        with self._lock:
            if self._busy:
                return False
        try:
            name, mirror, ultra = options.get("name"), options.get("mirror", False), options.get("ultra", False)
            half = options.get("half", False)
            wanted = options.get("frames", [{"exposure": e} for e in options["exposures"]] if isinstance(options.get("exposures"), list) else None)
            if not plain_name(name) or not isinstance(mirror, bool) or not isinstance(ultra, bool) or not isinstance(half, bool):
                raise ValueError("Which preview, and which side of the film?")
            if half and ultra:
                raise ValueError("Half resolution or ultra resolution, not both.")
            plan = self.plan(self.scans / name)
            if "error" in plan:
                raise ValueError(plan["error"])
            real = lambda e: isinstance(e, (int, float)) and not isinstance(e, bool)
            if (not isinstance(wanted, list) or len(wanted) != len(plan["frames"])
                    or any(not isinstance(w, dict) or not real(w.get("exposure")) or not (w["exposure"] == 0 or 1 <= w["exposure"] <= FRAME_MOST) for w in wanted)):
                raise ValueError(f"One exposure for each of the {len(plan['frames'])} frames: a number from 1 to {FRAME_MOST}, or 0 to leave it out.")
            chosen = []
            for f, w in zip(plan["frames"], wanted):
                if w["exposure"]:
                    e = w["exposure"]
                    longer = [s for s in f["sweep"][1:] if s >= meter.APART * e] if w.get("colours") else []
                    chosen.append({**f, "exposure": e, "sweep": [e, *longer]})
            if not chosen:
                raise ValueError("No frame chosen.")
        except ValueError as e:
            with self._lock:
                self._error = {"kind": "refused", "text": str(e)}
                self._message = str(e)
            return True
        if options.get("preview") is True:
            return self._submit("scan", lambda: self._scan_frames(chosen, mirror, True, name, plan["frames"]))
        return self._submit("scan", lambda: self._scan_frames(chosen, mirror, False, name, plan["frames"], ultra, half))

    def calibrate(self) -> bool:
        """One pass over an empty holder, then the bad columns of the sensor from its dark and white lines."""
        if self._refused_on_8300i("Calibrate"):
            return True
        return self._submit("calibrate", self._calibrate)

    # ---- the OpticFilm 8300i (optiscan/of8300i.py, through pyopticfilm) ----
    def scan_8300i(self, options: dict) -> bool:
        """Scan frame: the frame the holder of the 8300i stands at, added to the strip of this film (a new strip folder
        for the first frame, after New strip, or when the resolution changed). `options`: "dpi", "exposure", "passes",
        "infrared" (of8300i.check) and "mirror", the side of the film a new strip starts with. False while a job runs."""
        with self._lock:
            if self._busy:
                return False
        try:
            o = of8300i.check({k: v for k, v in (options or {}).items() if k != "mirror"})
            mirror = (options or {}).get("mirror", True)
            if not isinstance(mirror, bool):
                raise ValueError("Film side must be true or false.")
        except ValueError as e:
            with self._lock:
                self._error = {"kind": "refused", "text": str(e)}
                self._message = str(e)
            return True
        return self._submit("scan", lambda: self._scan_8300i(o, mirror))

    def _scan_8300i(self, o, mirror: bool) -> None:
        with self._lock:
            driver, connected = self._driver, self._connected and not self._stale
        if not connected or getattr(driver, "kind", None) != "8300i":
            self._fail("refused", f"Connect the {of8300i.NAME} first.")
            return
        try:
            free, needed = shutil.disk_usage(self.scans).free, 2 * of8300i.room_needed(o)
        except OSError:  # a folder not made yet, or gone: said when the frame is written
            free, needed = 1, 0
        if free < needed:
            self._fail("disk", f"Not enough room on the disk for a frame: {free / 1e9:.1f} GB free, {needed / 1e9:.1f} GB needed.")
            return
        if self._cancelled():
            self._say("Cancelled.")
            return
        strip, note = self._strip8, ""
        if strip and (strip["dpi"] != o.dpi or of8300i.count(strip["folder"]) != strip["frames"]):
            note = f" A new strip: the last one is at {strip['dpi']} dpi." if strip["dpi"] != o.dpi else " A new strip: the last one changed on the disk."
            strip = None
        folder = strip["folder"] if strip else of8300i.new_folder(self.scans)
        number = (strip["frames"] if strip else 0) + 1
        with self._lock:
            self._folder = folder
            self._pass = {"start": time.monotonic(), "dpi": o.dpi, "of_rows": 0, "total": 1000, "got": 0, "unit": "share",
                          "exposure": None, "frame": number}
        self._stage("pass", f"Frame {number}: {of8300i.describe(o)}", frame=number)
        self._say(f"Scanning frame {number} ({of8300i.describe(o)}).{note}")

        def progress(share) -> None:
            with self._lock:
                if self._pass is not None:
                    self._pass["got"] = int(min(1.0, max(0.0, float(share))) * 1000)

        try:
            image = driver.scan(o, progress)
        except Exception as e:
            with self._lock:
                if self._pass is not None:
                    self._pass["end"] = time.monotonic()
            if type(e).__name__ == "ScanCancelled" or self._cancelled():
                self._say("Cancelled: nothing was added to the strip.")
                self._reread(driver)
                return
            self._problem(e)
            return
        self._stage("joining", f"Writing frame {number} into the strip")
        try:
            try:
                of8300i.add_frame(folder, image, o, scanner=driver.model, mirror=mirror)
            except ValueError:  # the frame does not fit this strip (its width changed): a strip of its own
                folder, number = of8300i.new_folder(self.scans), 1
                of8300i.add_frame(folder, image, o, scanner=driver.model, mirror=mirror)
        except (OSError, ValueError) as e:
            with self._lock:
                if self._pass is not None:
                    self._pass["end"] = time.monotonic()
            self._fail("disk", f"Frame {number} was scanned but not written into {folder}: {e}")
            return
        with self._lock:
            self._strip8 = {"folder": folder, "dpi": o.dpi, "frames": number}
            self._added8 += 1
            self._folder, self._last_scan = folder, str(folder)
            if self._pass is not None:
                self._pass["got"], self._pass["end"] = 1000, time.monotonic()
        self._say(f"Frame {number} is in the strip. Push the holder to the next frame and press Scan frame again, "
                  "or New strip for other film.")
        self._reread(driver)
        if self.on_lines_in:
            self.on_lines_in(folder)

    def calibration_path(self) -> Path:
        return self.scans / CALIBRATION_FILE

    def store_calibration(self, folder: Path, source: str) -> dict:
        """Measures the dark-lines.bin and white-lines.bin of `folder` and stores the result as the calibration of the scanner
        (the file in the scans folder is replaced). ValueError when the folder has no such lines of the 5184-pixel width."""
        try:
            dark, white = (folder / "dark-lines.bin").read_bytes(), (folder / "white-lines.bin").read_bytes()
        except OSError as e:
            raise ValueError(f"no dark and white lines in {folder.name}: {e.strerror or e}") from e
        if len(dark) % session.LINE_BYTES or len(white) % session.LINE_BYTES or len(dark) < 2 * session.LINE_BYTES:
            raise ValueError(f"the dark and white lines of {folder.name} are not lines of {session.LINE_PIXELS} pixels")
        result = defects.measure(dark, white)
        with self._lock:
            identity = dict(self._status["usb"]) if self._status else {}
        return defects.save(self.calibration_path(), result, identity, source)

    def cancel(self, eject: bool = False) -> None:
        """Stops what runs. A pass: the chip brings the holder home and it stays inside, ready for the next Preview or
        Scan; with `eject` (the Eject button during a pass) it then comes out."""
        with self._lock:  # under the lock of _submit, so a Cancel cannot land on the next job after its reset
            if self._driver is not None and self._busy in ("load", "prepare", "scan", "calibrate"):
                self._out_after = bool(eject)
                self._driver.cancel()  # only sets an event: does not block

    # ---- machinery ----
    @staticmethod
    def _check(options: dict) -> tuple:
        dpi, exposure, mirror = options.get("dpi"), options.get("exposure"), options.get("mirror", False)
        ultra, half = options.get("ultra", False), options.get("half", False)
        if dpi not in DPIS:
            raise ValueError(f"The length resolution must be one of {', '.join(map(str, DPIS))} dpi.")
        if exposure not in EXPOSURES:
            raise ValueError(f"The exposure must be one of {', '.join(map(str, EXPOSURES))}.")
        if dpi < 3600 and exposure != 1:
            raise ValueError("A pass below 3600 dpi runs with exposure 1 only.")
        if not isinstance(mirror, bool):
            raise ValueError("Film side must be true or false.")
        if not isinstance(ultra, bool):
            raise ValueError("Ultra resolution must be true or false.")
        if ultra and dpi not in WIDE_DPIS:
            raise ValueError("Ultra resolution (10368 pixels across) goes with 3600 or 7200 dpi only.")
        if not isinstance(half, bool):
            raise ValueError("Half resolution must be true or false.")
        if half and (ultra or dpi != frames.DPI):
            raise ValueError("Half resolution is a pass at 3600 dpi made into 1800: with 3600 dpi only, and not with ultra resolution.")
        # a normal scan reads both rows of the sensor (speed 1) and averages them; below 3600 dpi and for the preview the vendor's one row (speed 2)
        return dpi, exposure, mirror, 1 if dpi in WIDE_DPIS else 2, ultra, half

    def _submit(self, name: str, fn) -> bool:
        with self._lock:
            if self._busy:
                return False
            self._busy, self._error, self._out_after = name, None, False
            self._forget_cancel()  # a Cancel from here on belongs to this job, and is kept until a driver call sees it
            if self._worker is None:
                self._worker = threading.Thread(target=self._work, daemon=True, name="scanner")
                self._worker.start()
        self._jobs.put(fn)
        return True

    def _forget_cancel(self) -> None:
        """The cancel of an earlier job is not this job's. Under the lock of _submit: cancel() takes it too, so a Cancel
        either comes before this (and belongs to the old job) or after it (and stops this one)."""
        reset = getattr(self._driver, "reset_cancel", None)
        if reset:
            reset()

    def _cancelled(self) -> bool:
        return bool(getattr(self._driver, "cancelled", False))

    def _eject_if_asked(self) -> None:
        """An Eject pressed while a job ran but no pass was reading (the way home before a scan, the join, the
        development) stopped nothing: once the job is done the holder comes out. After a Stopped, _problem has
        dealt with it already (the holder is out, or the state is stale)."""
        with self._lock:
            asked = (self._out_after and self._busy == "scan" and self._holder is True and self._connected
                     and not self._stale)
            self._out_after = False
        if asked:
            self._forget_cancel()  # the cancel of the Eject must not stop its own way out
            self._eject()

    def _work(self) -> None:
        while True:
            try:
                fn = self._jobs.get(timeout=LISTEN_SECONDS)
            except queue.Empty:
                try:
                    self._listen()
                except Exception as e:  # nothing here may kill the worker
                    self._fail("usb", f"{type(e).__name__}: {e}")
                continue
            self._heard = False  # a button pressed during a job is dropped, as the vendor's driver drops it
            try:
                try:
                    fn()
                except Exception as e:  # nothing here may kill the worker
                    self._fail("usb", f"{type(e).__name__}: {e}")
                self._eject_if_asked()
            except Exception as e:
                self._fail("usb", f"{type(e).__name__}: {e}")
            finally:
                with self._lock:
                    self._busy, self._activity = None, None

    def _listen(self) -> None:
        """One look at the buttons of the scanner, in the worker thread between jobs: a read of the interrupt endpoint,
        nothing written. Only with the holder loaded (before that the byte 08 of a holder pushed in belongs to the
        load). The first look after a job, or after the holder went in, drops what waited from before. A press goes
        into the snapshot; the page then does what its own button does."""
        if (self._strip_since is not None and time.monotonic() - self._strip_since > STRIP_WAIT_SECONDS and self._strip_open()):
            self._strip_since = None
            self._say(f"No scan for {STRIP_WAIT_SECONDS / 60:g} minutes: the holder goes home.")
            self._submit("home", self._strip_home)
            return
        with self._lock:
            ejected = self._ejected and self._connected and not self._stale and self._holder is not True and self._busy is None
            on = self._connected and not self._stale and self._holder is True and self._busy is None
            driver = self._driver
        if ejected and hasattr(driver, "button"):
            # after the eject the byte 08 of a holder pushed in starts its load (the vendor's driver does the same); a
            # press of a button is of no use with the holder out and is dropped
            try:
                byte = driver.button(int(LISTEN_SECONDS * 1000))
            except Exception as e:
                self._problem(e)
                return
            if byte == load_seq.INSERT_SIGNAL:
                self._say("Holder pushed in.")
                self._submit("load", self._load_after_eject)
            return
        if not on or not hasattr(driver, "button"):
            self._heard = False
            return
        try:
            if not self._heard:
                for _ in range(8):
                    if driver.button(50) is None:
                        break
                self._heard = True
                return
            byte = driver.button(int(LISTEN_SECONDS * 1000))
        except Exception as e:
            self._heard = False
            self._problem(e)
            return
        if byte is None:
            return
        name = BUTTONS.get(byte)
        with self._lock:
            self._button = {"serial": self._button["serial"] + 1, "byte": byte, "name": name}
        self._say(f"Button: {name.capitalize()}." if name else f"Byte {byte:02x} from the scanner.")

    def _say(self, text: str, error: dict | None = None) -> None:
        with self._lock:
            self._message = text
            self._log.append(f"{time.strftime('%H:%M:%S')} {text}")
            if error is not None:
                self._error = error

    def _fail(self, kind: str, text: str) -> None:
        self._say(text, {"kind": kind, "text": text})

    def _stage(self, stage: str, text: str, **more) -> None:
        """What the job is doing now, for the page (snapshot "activity"): `stage` is one of connecting, starting, loading,
        calibrating, moving, pass, returning, joining, ejecting; `more` has frame, frame_index, frames_total, pass_of_frame,
        passes_of_frame, exposure. The seconds of a stage run from the call that changed it."""
        now = {"stage": stage, "text": text, "frame": None, "frame_index": None, "frames_total": None, "pass_of_frame": None,
               "passes_of_frame": None, "exposure": None, **more}
        with self._lock:
            if self._activity and all(self._activity.get(key) == value for key, value in now.items()):
                return
            self._activity = {**now, "since": time.monotonic()}

    def _report(self, event: dict) -> None:
        step, what = event["step"], event["event"]
        if what == "data":
            with self._lock:
                if self._pass:
                    self._pass["got"] = event["got"] // self._line_bytes
            if self._progress:
                self._progress(event["got"])
            return
        texts = {("start", "begin"): "Starting...", ("load", "begin"): "Loading...",
                 ("scan", "begin"): "Scanning...", ("quit", "begin"): "Ejecting...",
                 ("load", "waiting"): "Push the holder in (%d s)." % event.get("seconds", 0)}
        if what == "begin" and step == "scan":
            with self._lock:
                if self._pass:
                    self._pass["total"] = event["total"] // self._line_bytes
                    if "frames_total" not in self._pass:  # frame by frame the strip is that of a whole pass
                        self._pass["of_rows"] = -(-self._pass["total"] // strip_step(self._pass["dpi"]))
        # What the driver reports of its own: the start, the load and the quit. It has no event for the calibration, the
        # fast move, the pass or the chip's return; the jobs derive those from the data (_scan, _scan_frames). A driver
        # that does say "move" or "return" is believed.
        shown = {("start", "begin"): ("starting", "Starting the scanner"), ("load", "begin"): ("loading", "Loading the holder"),
                 ("load", "waiting"): ("loading", "Push the holder in (%d s)" % event.get("seconds", 0)),
                 ("quit", "begin"): ("ejecting", "Bringing the holder out"), ("scan", "move"): ("moving", "Moving to the frame"),
                 ("scan", "return"): ("returning", "Holder returning to the home sensor")}.get((step, what))
        if (step, what) == ("scan", "develop"):  # sensor speed 1, scan frames: the rows of each frame are joined
            self._stage("joining", "Joining the rows of the sensor")
            self._say("Developing...")
            return
        if shown:
            self._stage(*shown)
        self._say(texts.get((step, what), f"{step}: {what}"))

    def _driver_for_job(self):
        if self._driver is None:
            self._driver = self._make(self._report)
        return self._driver

    def _reread(self, driver) -> None:
        """The read-only status after a job that ended in an orderly way."""
        try:
            status = driver.status()
        except Exception as e:
            self._say(f"Status not read: {e}")
            return
        with self._lock:
            self._status = status

    def _problem(self, e: Exception) -> None:
        """Turns what a driver call raised into the error of the snapshot."""
        out = self._out_after or EJECT_PRESSED in str(getattr(e, "reason", ""))  # Eject of the page or of the scanner
        if isinstance(e, Stopped) and e.cancelled and getattr(e, "home", False) and not out:
            # Stop: the holder is back at the home sensor and stays inside; the next pass starts from what a pass ended
            # early leaves (calibrate.after_pass_problem). The preview and its frames stay: the film has not moved.
            self._say("Stopped. The holder is inside: Preview or Scan again, or Eject.")
            self._holder, self._inside = True, False
            return
        if isinstance(e, Stopped) and e.cancelled and getattr(e, "home", False):
            # the holder is back at the home sensor, as after a whole pass: the eject brings it out (no standby, as the
            # page's Eject: the next holder pushed in is loaded by itself)
            try:
                if hasattr(self._driver, "reset_cancel"):
                    self._driver.reset_cancel()  # the cancel has done its work: it must not stop the way out
                self._driver.eject()
            except Exception as again:
                self._fail("stopped", f"Cancelled; holder not out: {str(again).rstrip('.')}. {WAY_OUT}")
                self._stale = True
            else:
                self._say("Cancelled. Holder out. Push it in again, or the next strip: it is loaded by itself.")
                self._holder, self._inside, self._ejected = False, False, True
                self._drop_preview()
            return
        if isinstance(e, Stopped):
            why = str(e.reason).removeprefix("cancelled").lstrip("; ").rstrip(".")
            how = (f"Cancelled; {why}." if why else "Cancelled.") if e.cancelled else f"Stopped: {str(e.reason).rstrip('.')}."
            if e.of_lines:
                how += f" {e.lines} of {e.of_lines} lines."
            self._fail("stopped", f"{how} {WAY_OUT}")
            if getattr(e, "status", None):  # the last reads of reg 0x101 into the log only, for what went on in the chip
                trail = " ".join(f"{v:02x}" for _, v in e.status[-16:])
                with self._lock:
                    self._log.append(f"{time.strftime('%H:%M:%S')} reg 0x101 last reads: {trail}")
            if self._busy == "scan":  # a pass stopped on its way: the holder is inside, and only Eject is to follow
                self._stale, self._holder, self._inside = True, True, True
            else:
                self._stale, self._holder = True, None
        elif isinstance(e, Refused):
            if e.kind == "cancelled":
                self._say("Cancelled.")
                return
            reason = str(e).rstrip(".")
            if e.kind == "no_signal":
                self._fail("refused", "No holder pushed in. Press Connect again.")
            else:
                self._fail("refused", f"{reason}.")
        elif isinstance(e, Busy):
            self._fail("busy", "Busy.")
        elif isinstance(e, VendorAppRunning):
            self._fail("vendor_app", "Quit QuickScan Plus.")
        elif isinstance(e, of8300i.OtherApp):
            self._fail("vendor_app", f"{str(e).rstrip('.')}.")
        elif isinstance(e, of8300i.Missing):
            self._fail("missing", str(e))
        elif isinstance(e, ScannerNotFound):
            others = [detect.describe(f) for f in self._on_usb]  # a scanner is there, but not one OptiScan scans with
            self._fail("not_found", "Scanner not found." if not others else f"No scanner OptiScan can scan with. On USB: {'; '.join(others)}.")
        elif self._is_8300i():  # pyopticfilm's errors say what went wrong in their own words; Connect starts it anew
            way = ("Switch the scanner off, wait 30 seconds, switch it on and press Connect"
                   if type(e).__name__ == "ScannerStuckError" else "Press Connect to start the scanner again")
            self._fail("scanner", f"{type(e).__name__}: {str(e).rstrip('.')}. {way}.")
            with self._lock:
                self._stale, self._connected = True, False  # no scan goes on over the error
        else:
            self._fail("usb", f"USB error: {e}.")
            self._stale = True  # the handle may be dead (the scanner switched off and on): the next Connect opens it anew

    def _look_again(self) -> None:
        """Before a Connect with the 8300i's driver in hand: it stays only while that scanner answers and no OpticFilm 135
        is on USB. Otherwise it is closed and the look at the bus starts from the 135, as at the first Connect."""
        with self._lock:
            driver, fine = self._driver, self._connected and not self._stale
        if not self._look_for_8300i or getattr(driver, "kind", None) != "8300i":
            return
        if fine:
            try:
                found = detect.choose(self._look())
            except Exception:
                found = None
            if found is None or found.route != detect.OWN:
                return
        try:
            driver.close()
        except Exception:  # a handle of a device that is gone
            pass
        with self._lock:
            self._driver, self._connected, self._stale, self._status = None, False, False, None

    def _connect(self, only_135: bool = False) -> None:
        """Opens the scanner on USB: an OpticFilm 135 first, else an 8300i. With `only_135` (a button of the 135 pressed
        before Connect) an 8300i is named and left alone."""
        self._stage("connecting", "Connecting to the scanner")
        self._look_again()
        self._on_usb = []
        driver = self._driver_for_job()
        if self._stale:  # the scanner was switched off and on since: open it again
            try:
                driver.close()
            except Exception:  # a handle of a device that is gone
                driver.io = None
            with self._lock:
                self._connected, self._stale, self._status, self._ejected = False, False, None, False
        try:
            status = driver.connect()
        except ScannerNotFound as e:
            other = self._other_scanner(driver)
            if other is not None and only_135:
                self._fail("refused", f"An {of8300i.NAME} is on USB, not an OpticFilm 135. Press Connect.")
                return
            if other is None:
                with self._lock:
                    self._connected = False
                self._problem(e)
                return
            # no OpticFilm 135 on USB but an 8300i: the 135's driver opened nothing, so it is left for pyopticfilm's
            self._say(f"An {of8300i.NAME} is on USB: connecting through pyopticfilm (the carriage goes home, the lamp comes on).")
            with self._lock:
                self._driver = driver = other
            try:
                status = driver.connect()
            except Exception as again:
                self._problem(again)
                with self._lock:  # not kept: the next Connect, and the buttons of the 135, begin from the 135 again
                    self._driver, self._connected, self._stale = None, False, False
                return
        except Exception as e:
            with self._lock:
                self._connected = False
            self._problem(e)
            return
        with self._lock:
            self._connected, self._status = True, status
        if getattr(driver, "kind", None) == "8300i":
            self._say(f"Connected: {driver.model}. Push the holder to a frame and press Scan frame.")
            return
        self._say("Connected.")

    def _other_scanner(self, driver):
        """The 8300i's driver when the driver at hand (the 135's) found no scanner and an OpticFilm 8300i is on USB; None
        otherwise. Only a look at the bus: nothing is opened."""
        if getattr(driver, "kind", None) == "8300i" or not self._look_for_8300i:
            return None
        try:
            self._on_usb = self._look()
        except Exception:  # a bus that cannot be read: no 8300i then, as no 135 was found either
            self._on_usb = []
        found = detect.choose(self._on_usb)
        if found is None or found.route != detect.PYOPTICFILM:
            return None
        return self._make_8300i(self._report)

    def _prepare(self) -> None:
        self._connect()
        with self._lock:
            driver, connected = self._driver, self._connected
        if not connected:
            return
        if getattr(driver, "kind", None) == "8300i":  # its holder is pushed by hand: nothing to start or to load
            return
        if self._cancelled():
            self._say("Cancelled.")
            return
        if self._strip_open():
            self._say("Ready: the holder waits inside for the scan.")
            return
        try:
            stage = driver.stage()["stage"]
        except Exception as e:
            self._problem(e)
            return
        if stage != "ejected":  # switched off and on, or loaded some other way: no holder is loaded by itself
            self._ejected = False
        if self._inside and stage != "cold_no_holder":
            self._fail("refused", "The holder is still inside after the stopped pass. " + ("Press Eject." if stage == "cold" else WAY_OUT))
        elif stage == "cold_no_holder":
            self._holder, self._inside = False, False
            self._fail("refused", "No holder in the slot.")
        elif stage in ("cold", "started"):
            if stage == "cold" and self._call("start", lambda d: d.start(), "Started.") is None:
                return
            if self._call("load", lambda d: d.load(self.load_seconds), "Ready.") is not None:
                self._loaded()
        elif stage == "ejected":  # after the eject: the holder pushed in is loaded without a start
            self._load_after_eject(self.load_seconds)
        elif stage in ("loaded", "after_pass"):
            self._holder = True
            self._say("Ready.")
        else:
            self._fail("refused", "Not a state to start from. Off 10 s, on, then Connect.")

    def _call(self, name: str, fn, done: str):
        driver = self._driver
        if driver is None or not self._connected:
            self._fail("refused", "Not connected.")
            return None
        if self._cancelled():  # a Cancel that came before this call: nothing more is sent
            self._say("Cancelled.")
            return None
        try:
            result = fn(driver)
        except Stopped as e:
            self._problem(e)  # nothing more is read or sent after an aborted sequence
            return None
        except Exception as e:
            self._problem(e)
            self._reread(driver)
            return None
        self._say(done)
        self._reread(driver)
        return result

    def _strip_open(self) -> bool:
        """The holder waits away from the home sensor: at the far end after a preview (Driver.strip_preview), or where
        the last pass of a scan from there stopped (Driver.strip_frames)."""
        return bool(getattr(self._driver, "strip_open", False))

    def _strip_far(self) -> bool:
        """The holder waits at the far end, where a whole preview left it: the next preview runs backward from there."""
        return self._strip_open() and bool(getattr(self._driver, "strip_far", True))

    def _strip_home(self) -> bool:
        """The holder home from where an open strip left it (the far end after a preview, or where a scan of frames
        stopped), before anything that starts at the home sensor. True when it is home (or was there already)."""
        if not self._strip_open():
            return True
        self._stage("returning", "Holder returning to the home sensor")
        self._strip_since = None
        if self._call("scan", lambda d: d.strip_home(), "Holder home.") is not None:
            return True
        if self._strip_open():  # refused before anything was sent (a Cancel just before): the wait timer runs again
            self._strip_since = time.monotonic()
        return False

    def settle(self, seconds: float = 60.0) -> None:
        """Before the program closes: a holder waiting away from the home sensor is brought home (nothing else knows afterwards
        that it is there). A job that runs is stopped if it is in a pass (cancel: the chip brings the holder home) and
        waited for, then the way home; up to `seconds` for the job and again up to `seconds` for the way home."""
        def idle(within: float) -> bool:
            end = time.monotonic() + within
            while time.monotonic() < end:
                with self._lock:
                    if self._busy is None:
                        return True
                time.sleep(0.1)
            return False

        with self._lock:
            busy = self._busy
        if busy is not None:
            if busy == "scan":
                self.cancel()
            if not idle(seconds):
                return
        if not self._strip_open() or not self._submit("home", self._strip_home):
            return
        idle(seconds)

    def release(self, seconds: float = 60.0) -> None:
        """When the program closes: what settle does (a job stopped, the holder brought home), then the holder out all
        the way, so that it is not left inside (the author, 2026-12-13). Eject as the page's button does it; from the
        state a cold start leaves each move is an inch, so it is made again while the holder is still in (up to
        start.OUT_MOVES_MOST moves). Nothing when no holder is in or the scanner is not connected."""
        self.settle(seconds)

        def idle(within: float) -> bool:
            end = time.monotonic() + within
            while time.monotonic() < end:
                with self._lock:
                    if self._busy is None:
                        return True
                time.sleep(0.1)
            return False

        if self._is_8300i():  # no holder to bring out: the lamp off and the scanner let go (pyopticfilm's close)
            self.cancel()
            if not idle(seconds) or not self._submit("quit", self._quit_8300i):
                try:
                    self._driver.close()  # a call that does not end: the lamp goes off all the same
                except Exception:
                    pass
                return
            idle(seconds)
            return
        for _ in range(OUT_MOVES):
            with self._lock:
                go = self._connected and not self._stale and self._holder and self._busy is None
            if not go or not self.eject() or not idle(seconds):
                return

    def _quit_8300i(self) -> None:
        with self._lock:
            driver = self._driver
        try:
            driver.close()
        except Exception as e:  # the program closes all the same
            self._say(f"The scanner was not let go cleanly: {e}")
        with self._lock:
            self._connected, self._status = False, None
        self._say("Lamp off; the scanner is free for other programs.")

    def _loaded(self) -> None:
        """After a holder load: its frames are found by a new preview."""
        with self._lock:
            self._holder, self._loaded_here, self._loads, self._ejected = True, True, self._loads + 1, False
            self._plan, self._loaded_at = None, time.time()

    def _load_after_eject(self, wait_seconds: float = 0.0) -> None:
        """The holder load from the state the eject leaves (Driver.load, after_eject): with `wait_seconds` 0 the insert
        byte was read already (_listen)."""
        self._stage("loading", "Loading the holder")
        if self._call("load", lambda d: d.load(wait_seconds, after_eject=True, signalled=not wait_seconds), "Ready.") is not None:
            self._loaded()

    def _eject(self) -> None:
        """The holder out. After a pass (or a load) the quit move brings it out. A scanner just switched on has
        no quit move: its cold start moves a holder an inch outwards (optiscan/start.py), which is the way out
        after a pass that stopped with the holder inside; one that was deeper than the home sensor may need the
        scanner off and on and Eject again."""
        if self._stale or not self._connected:  # switched off and on since, or the program just opened: the handle is opened (anew)
            self._connect(only_135=True)
        with self._lock:
            driver, connected = self._driver, self._connected
        if not connected:
            return
        if not self._strip_home():
            return
        self._stage("ejecting", "Bringing the holder out")
        stage = None
        if hasattr(driver, "stage"):
            try:
                stage = driver.stage()["stage"]
            except Exception as e:
                self._problem(e)
                return
        if stage == "cold":
            r = self._call("start", lambda d: d.start(), "Start-up move done.")
            if r is None:
                return
            if r.get("beyond_home"):
                self._inside, self._holder = True, True
                self._say("The holder was deep inside and came out by an inch. Still inside? " + MORE_OUT)
            else:
                self._inside, self._holder = False, False
                self._drop_preview()
                self._say("Holder out. Connect loads it again.")
        elif stage == "cold_no_holder":
            self._inside, self._holder = False, False
            self._fail("refused", "No holder at the slot: nothing to eject.")
        elif stage == "started":  # after the start-up move: the same move again (optiscan/start.py, OutMove)
            r = self._call("out", lambda d: d.out_move(), "Moved out.")
            if r is None:
                return
            self._inside = self._holder = bool(r["holder"])
            inches = r.get("moves", 1)
            if r["holder"]:
                self._say(f"Moved out by {inches} inch{'es' if inches > 1 else ''}. Still inside? {MORE_OUT}")
            else:
                self._drop_preview()
                self._say("Holder out. Connect loads it again.")
        elif self._call("eject", lambda d: d.eject(), "Holder out.") is not None:
            # the vendor's eject: no standby, so the next holder is loaded without the scanner off and on (_listen)
            with self._lock:
                self._holder, self._inside, self._ejected = False, False, True
            self._drop_preview()
            self._say("Holder out. Push it in again, or the next strip: it is loaded by itself.")

    # ---- the scan ----
    def _calibrate(self) -> None:
        """The quick pass of the calibration: 300 dpi, exposure 1, half steps, open-light levels (as scan --open-light), over an
        empty holder, written under SCANS/calibration/. The result is not opened in the editor and the holder stays inside."""
        self._scan(300, 1, False, 2, calibration=True)

    def _scan(self, dpi: int, exposure: int, mirror: bool, speed: int = 2, calibration: bool = False, ultra: bool = False,
              half: bool = False) -> None:
        """A whole pass. `speed` 1 reads both rows of the sensor into sensor.raw (lines of 10368 pixels); afterwards the rows
        are joined into pass.raw: averaged (lines of 5184, the normal scan; sensor.raw is removed) or, `ultra`, kept (10368).
        `half`: the normal scan with its pairs of lines averaged too, a pass of 1800 dpi (wide.halve).

        The preview (300 dpi, one row) with `one_way`: Driver.strip_preview, the calibration of the scan to come, the
        pass at 300 dpi with both rows, and the holder stays at the far end for the frames (_scan_frames)."""
        one_way = (self.one_way and dpi == framescan.PREVIEW_DPI and speed == 2 and not calibration
                   and hasattr(self._driver, "strip_preview"))
        # a preview before left the holder at the far end: another preview runs backward from there and the chip
        # brings the holder home (Driver.strip_preview); anything else has the holder brought home first (a holder
        # left among the frames by a scan of them too: the whole preview starts at the home sensor)
        back = one_way and self._strip_far()
        if not back and not self._strip_home():
            return
        self._strip_since = None
        if one_way:
            exposure = 1
        stamp = time.strftime("%Y%m%d-%H%M%S")
        base = self.scans / CALIBRATION_DIR if calibration else self.scans
        out, n = base / stamp, 1
        while out.exists():
            n += 1
            out = base / f"{stamp}-{n}"
        with self._lock:
            self._folder = out  # the page shows where the files of the pass go
            k = strip_step(dpi)
            self._line_bytes = session.LINE_BYTES * (3 - speed)  # speed 1: lines of 10368 pixels
            self._rows, self._fine, self._pending, self._lines, self._back = [], [], bytearray(), 0, None
            self._only = None
            self._revision, self._changes = 0, {"coarse": [], "fine": []}
            self._pass = {"got": 0, "total": session.pass_lines(dpi), "of_rows": -(-session.pass_lines(dpi) // k),
                          "dpi": dpi, "exposure": exposure, "start": time.monotonic(),
                          "line_pixels": self._line_bytes // 6 if ultra or speed == 2 else frames.WIDTH,  # a normal pass is shown 5184 wide
                          "raw": speed == 2 and not calibration}
            self._raw = ({"kind": "plain", "path": out / "pass.raw", "joined": False, "whole": session.pass_lines(dpi),
                          "width": frames.WIDTH, "dpi": dpi, "mirror": mirror} if speed == 2 and not calibration else None)
            self._hist, self._hist_basis = fill.Histogram(), "converter" if speed == 1 else "film"
            self._hist_exposure = exposure
            if one_way:  # the driver counts the sensor's lines (both rows); the picture comes when the rows are joined
                self._line_bytes = 2 * session.LINE_BYTES
                self._pass["line_pixels"], self._pass["raw"] = frames.WIDTH, False
                raw_after, self._raw = self._raw, None
                if back:  # the lines come from the far end: the rows of the strip are there and each takes its place
                    lines = session.pass_lines(dpi)
                    self._rows.extend(np.zeros((-(-lines // k), STRIP_WIDTH, 3), dtype="<u2"))
                    self._fine.extend(np.zeros((-(-lines // max(1, k // FINE)), FINE_WIDTH, 3), dtype="<u2"))
                    self._back = (0, lines)
        after_pass = False
        try:  # after a whole pass the holder is still inside: the next pass starts from there (scan --after-pass)
            after_pass = self._driver is not None and self._connected and self._driver.stage()["stage"] == "after_pass"
        except Exception:
            pass  # the scan's own check says what is wrong
        options = ScanOptions(scan_seq.HALF if dpi < 3600 else scan_seq.DEFAULT_STEPS, scan_seq.OPEN_LIGHT if calibration else scan_seq.FLAT,
                              exposure, dpi,
                              after_pass=after_pass, sensor_speed=speed)

        def finish() -> None:
            with self._lock:
                if self._pass:
                    self._pass["end"] = time.monotonic()
                    if calibration or not (out / "pass.raw").exists():  # the pass of a calibration is not shown on
                        self._pass = None
            if (out / "pass.raw").exists() and not calibration:
                write_atomic(out / "scan.json", json.dumps(
                    {"dpi": dpi // 2 if halved else dpi, "exposure": exposure, "mirror": mirror,
                     **({"sensor_speed": 1, "averaged": not ultra} if speed == 1 else {}), **({"halved": True} if halved else {})}, indent=1))

        whole, seen = session.pass_lines(dpi) * self._line_bytes, [0]
        halved = False  # the pass made into 1800 dpi (half): finish() says so in scan.json

        def on_data(data: bytes) -> None:
            self._on_data(data, k)
            seen[0] += len(data)
            if not calibration:  # derived: the first data is the pass, the last line in is the chip's way back
                if seen[0] < whole:
                    self._stage("pass", f"Scanning at {dpi} dpi, exposure {exposure:g}", exposure=exposure)
                else:
                    self._stage("returning", "Holder returning to the home sensor", exposure=exposure)
            # Every line is in pass.raw (the driver flushed it) while the holder is still on its way back: the
            # editor starts on the scan now. A pass at sensor speed 1 has its rows to join first.
            if seen[0] >= whole > seen[0] - len(data) and not calibration and speed == 2 and self.on_lines_in:
                try:
                    write_atomic(out / "scan.json", json.dumps({"dpi": dpi, "exposure": exposure, "mirror": mirror}, indent=1))
                    self.on_lines_in(out)
                except Exception:
                    pass  # only a head start: the scan is opened as before when the pass is over

        # derived: everything before the first data (the calibration, then the move to the pass) is shown as the calibration
        self._stage("calibrating", "Calibrating over the empty holder" if calibration else "Calibrating before the pass")
        final = {"average": not ultra} if getattr(self._driver, "writes_final", False) else {}  # the simulation writes pass.raw itself
        if one_way:
            self._progress = lambda got: self._stage("pass", "Preview at 300 dpi" + (", backward from the far end" if back else ""),
                                                     exposure=exposure)

            def rough(data: bytes) -> None:
                """The sensor's lines as they come (both rows, not corrected): the strip and where the pass is."""
                if back:
                    self._over(data, k)
                else:
                    self._on_data(data, k, False)

            try:
                result = self._call("scan", lambda d: d.strip_preview(out, after_pass, on_data=rough), f"Preview done: {out.name}")
            finally:
                self._progress = None
            if result is not None:  # the picture of the strip, from the pass as the rows were joined
                away = result.get("away", True) if isinstance(result, dict) else True
                self._strip_since = time.monotonic() if away else None
                with self._lock:
                    had = len(self._rows), len(self._fine)
                    self._rows, self._fine, self._back = [], [], None
                    self._line_bytes, self._pending, self._lines = session.LINE_BYTES, bytearray(), 0
                try:
                    self._on_data((out / "pass.raw").read_bytes(), k)
                    with self._lock:
                        self._revision += 1  # the page has the rough rows: it takes these in their place
                        for kind, now, n in (("coarse", self._rows, had[0]), ("fine", self._fine, had[1])):
                            if min(n, len(now)):
                                self._changes[kind].append((self._revision, 0, min(n, len(now))))
                        self._raw = raw_after
                        if self._pass:
                            self._pass["raw"], self._pass["got"] = True, self._pass["total"]
                    if self.on_lines_in:
                        write_atomic(out / "scan.json", json.dumps({"dpi": dpi, "exposure": exposure, "mirror": mirror}, indent=1))
                        self.on_lines_in(out)
                except Exception as e:
                    self._say(f"Preview not shown: {type(e).__name__}: {e}")
        else:
            result = self._call("calibrate" if calibration else "scan", lambda d: d.scan(out, options, on_data=on_data, **final),
                                f"Calibration pass done: {out.name}" if calibration else f"Scan done: {out.name}")
        if result is not None and speed == 1 and not final:
            self._say("Developing...")
            self._stage("joining", "Joining the rows of the sensor" + ("" if ultra else " and averaging them"))
            try:
                from optiscan.picture import wide  # numpy; the rest of the station does not need it

                wide.develop(out, report=lambda text: None, average=not ultra)
                if not ultra:
                    (out / "sensor.raw").unlink(missing_ok=True)  # the two rows are in pass.raw, averaged
            except Exception as e:
                self._fail("develop", f"Rows not joined: {type(e).__name__}: {e}. "
                                      f"sensor.raw is in {out.name}; tools/wide.py tries again.")
                result = None
        if result is not None and half:
            self._stage("joining", "Averaging the pairs of lines: half resolution")
            try:
                from optiscan.picture import wide

                wide.halve(out / "pass.raw", frames.WIDTH, session.pass_lines(dpi // 2))
                halved = True
            except Exception as e:
                self._fail("develop", f"Lines not averaged: {type(e).__name__}: {e}. pass.raw in {out.name} is the normal scan.")
                result = None
        finish()
        if result is not None and calibration:
            try:
                doc = self.store_calibration(out, f"{CALIBRATION_DIR}/{out.name}")
            except Exception as e:
                self._fail("develop", f"Calibration not measured: {type(e).__name__}: {e}.")
                return
            noise = "/".join(f"{doc['summary'][c]['dark_noise']:.0f}" for c in defects.CHANNELS)
            self._say(f"Calibrated: {len(doc['columns'])} columns out, noise R/G/B {noise}.")
        elif result is not None:
            with self._lock:
                self._last_scan = str(out)
                self._message = ("Scan done." if not one_way else "Preview done: the holder is home." if back
                                 else "Preview done: the holder waits at the far end for the scan.")

    def _preview_base(self, name: str, dpi: int = framescan.PREVIEW_DPI, width: int = frames.WIDTH) -> Path | None:
        """The pass that frames of preview `name` scanned at `dpi` build on, the frames left out now staying as they are
        in it: the last one made frame by frame from the frames of `name` at that dpi; else, for a preview, `name`
        itself, and for a scan None (the first scan of frames of that strip). Only a pass of lines `width` pixels wide is a
        base: an ultra resolution scan (10368) builds on an earlier ultra scan and never on a normal one (5184), or the reverse."""
        with self._lock:
            last = self._previewed.get((name, dpi, width))
        size = session.pass_lines(dpi) * width * 6
        try:  # after a restart: the newest on the disk
            later = sorted((d for d in self.scans.iterdir() if d.is_dir() and d.name > name), reverse=True)
        except OSError:
            later = []
        for d in [last] if last else later:
            try:
                about = json.loads((d / "scan.json").read_text())
                if isinstance(about, dict) and about.get("of") == name and (d / "pass.raw").stat().st_size == size:
                    return d
            except (OSError, ValueError):
                continue
        return self.scans / name if dpi == framescan.PREVIEW_DPI and width == frames.WIDTH else None

    def _strip_of(self, name: str) -> str:
        """The preview a scan of frames goes back to: `name`, or the preview its frames were previewed from (scan.json
        "of"), so that every pass made from the frames of one holder adds up whichever of them is open."""
        seen = set()
        while name and name not in seen:
            seen.add(name)
            try:
                about = json.loads((self.scans / name / "scan.json").read_text())
            except (OSError, ValueError):
                break
            up = about.get("of") if isinstance(about, dict) else None
            if not plain_name(up):
                break
            name = up
        return name

    def _scan_frames(self, chosen: list, mirror: bool, preview: bool = False, name: str = "", every: list = (), ultra: bool = False,
                     half: bool = False) -> None:
        """Every frame of `chosen` by passes of its own (Driver.scan_frames, or strip_frames from where the holder
        waits), one per exposure of its "sweep", from where the holder stands, at 3600 dpi back and forth run by run
        (framescan.from_where, ultra_weave, preview_weave); the passes of a frame joined into one (tools/merge.py: every colour takes the light of every pass
        that does not cut it off); then the frames put together as one pass.raw, each at its lines of a whole
        pass and nothing in between, with the windows of the plan as its cut: the scan opens like any other.

        A scan at 3600 dpi reads both rows of the sensor (sensor speed 1) and averages them into lines of 5184 pixels; `ultra`
        keeps them as lines of 10368 (one pass per frame: the join of several passes is made for 5184). A preview (300 dpi)
        reads one row. The frames add up on the last scan of frames of the same film of the same width only. `half`: the
        normal scan, its frames made into 1800 dpi after the join (wide.halve: the pairs of lines averaged); they add up on
        the last half resolution scan of the film only."""
        stamp = time.strftime("%Y%m%d-%H%M%S")
        out, n = self.scans / stamp, 1
        while out.exists():
            n += 1
            out = self.scans / f"{stamp}-{n}"
        with self._lock:
            self._folder = out  # the page shows where the files of the passes go
        ultra = ultra and not preview
        half = half and not preview and not ultra
        # With the holder away from the home sensor in an open strip (after a preview, Driver.strip_preview, or after
        # a scan of frames that left it where its last pass stopped) a scan at 3600 dpi goes on from where it stands,
        # with the preview's calibration: to the nearer end of the frames (a crossing at 300 dpi over what is not
        # scanned), then run by run of neighbours the exposures back and forth (framescan.from_where); the holder then
        # stays where the last pass stopped, for the next scan, until STRIP_WAIT_SECONDS. From the home sensor the same
        # plan after one fast move, in a run of its own that is left open the same way (Driver.scan_frames with `stay`;
        # 2026-12-13, before: framescan.there_and_back, home between frames apart and after every scan). Ultra
        # resolution the same way with passes at 7200 dpi, every one forward, the holder going back by crossings at 300
        # dpi (framescan.ultra_weave; from the home sensor a run of 7200 that ends there). A preview of the frames goes
        # on from where the holder stands (framescan.preview_weave: forward first past the last frame when one lies
        # beyond it, then backward) and stays too.
        strip = self._strip_open()
        position = getattr(self._driver, "strip_position", None) or framescan.far_end()
        if not strip and not self._strip_home():
            return
        plan_name = name  # the preview whose plan the frames come from: a frame from the far end is placed against it
        dpi = framescan.PREVIEW_DPI if preview else 7200 if ultra else frames.DPI  # ultra: both rows kept, 7200 along
        speed = 2 if preview and not strip else 1  # from the far end with the calibration of the preview: both rows
        width = frames.WIDTH * (2 if ultra else 1)  # pixels in a line of the scan made here
        across = width // frames.WIDTH
        k = strip_step(dpi)
        whole = session.pass_lines(dpi)
        out_dpi = dpi // 2 if half else dpi  # the dpi of the pass made here: half resolution is 1800
        out_whole = session.pass_lines(out_dpi)

        def along(window: list) -> list:
            """A window [line0, line1, pixel0, pixel1] of the plan's lines (3600 dpi) in the lines of the pass made here."""
            if half:
                return [window[0] // 2, -(-window[1] // 2), *window[2:]]
            return [window[0] * 2, window[1] * 2, *window[2:]] if ultra else list(window)

        # "frame": from 1 among the chosen; "at_line": the first line of the pass in a whole pass at `dpi`
        # at 3600 the frames run by run, the later passes of a frame (OptiScan) back and forth over its run, the holder
        # not coming home in between, from the home sensor or from where it waits (framescan.from_where); a backward
        # pass is made at 3600 only
        # at 7200 every pass forward, the holder back by a crossing at 300 dpi; the pixels in lines of 10368
        # a preview: the exposures of the frames back and forth at 300 dpi, no way home in between (framescan.preview_weave)
        opens = not strip and not preview and not ultra  # a run from the home sensor left open where it stops
        try:
            passes = (framescan.preview_weave(chosen, position if strip else None, stay=strip) if preview
                      else framescan.ultra_weave([{**f, **({"pixels": [2 * v for v in f["pixels"]]} if "pixels" in f else {})} for f in chosen],
                                                 position if strip else None, stay=strip) if ultra
                      else framescan.from_where(chosen, position if strip else None, stay=True))
        except ValueError as e:  # nothing sent: a holder waiting stays waiting, and goes home in time
            self._fail("refused", f"Frames not scanned: {e}.")
            return
        self._strip_since = None
        lead = next(p for p in passes if not p.get("crossing"))  # the first pass of a frame (a crossing is not one)
        first = {p["frame"]: p for p in passes if p["pass_of_frame"] == 0}
        if preview:  # where each frame lies in the scan's own lines
            per_line = frames.DPI // dpi
            late = round(framescan.PREVIEW_EARLY / per_line) if strip else 0  # where the picture of a pass from the far end lies
            chosen = [{**f, "first_line": first[n]["at_line"] + late, "window": [f["window"][0] // per_line, -(-f["window"][1] // per_line), *f["window"][2:]]}
                      for n, f in enumerate(chosen, 1)]
        else:  # each frame's part of the chain begins half way from the frame before
            chosen = [{**f, "first_line": first[n]["at_line"]} for n, f in enumerate(chosen, 1)]
        # the pass before of the same strip at the same dpi, and its lines for the rows between the frames: the frames
        # scanned now are laid over it, the others stay as they are there (a strip rescanned frame by frame adds up)
        name = self._strip_of(name) if name else name
        with self._lock:
            root = self._strip_root
        if name and not preview and root and root != name and (self.scans / root).is_dir():
            name = root  # a new preview of the same film (after an Eject): the frames add to the strip scanned so far
        base, kept = self._preview_base(name, out_dpi, width) if name else None, None
        if base is not None:
            try:
                if (base / "pass.raw").stat().st_size == out_whole * width * 6:
                    kept = np.memmap(base / "pass.raw", dtype="<u2", mode="r").reshape(out_whole, width, 3)
            except OSError:
                pass
            if kept is None:
                base = None
        kf = max(1, k // FINE)

        def between(rows: list, upto: int, step: int, pixels: int, width: int) -> list:
            """The rows of the strip from the end of `rows` up to row `upto`: of the preview before, else empty."""
            if kept is None:
                return list(np.zeros((max(0, upto - len(rows)), width, 3), dtype="<u2"))
            # the rows count lines of the pass made here; the scan before is in its own (half resolution: 1800 dpi)
            return [thin(kept[i * step * out_whole // whole], pixels) for i in range(len(rows), min(upto, -(-whole // step)))]

        with self._lock:
            self._line_bytes = session.LINE_BYTES * (3 - speed)  # speed 1: the driver counts the lines of both rows (10368 pixels)
            self._rows, self._fine, self._pending, self._lines, self._back = [], [], bytearray(), 0, None
            self._only = None
            self._revision, self._changes = 0, {"coarse": [], "fine": []}
            self._pass = {"got": 0, "total": sum(p["lines"] for p in passes), "of_rows": -(-whole // k), "frames_total": len(chosen),
                          "dpi": dpi, "exposure": lead["exposure"], "start": time.monotonic(), "frame": chosen[lead["frame"] - 1]["number"],
                          "line_pixels": width, "raw": True}  # at speed 1 the lines come from the sensor files while it runs (raw_window)
            self._raw = {"kind": "frames", "out": out, "passes": passes, "whole": whole, "width": width, "dpi": dpi, "mirror": mirror,
                         "kept": kept, "got": [0] * len(passes), "joined": False, "wide": speed == 1, "sensor_bytes": self._line_bytes,
                         # the still lines of the run: in `out` once it is over; before that those of the preview the
                         # strip was opened by (a run from the home sensor has none on the disk while it runs)
                         "levels_in": [out, *([self.scans / plan_name] if strip and plan_name else [])], "levels": {}}
            self._hist, self._hist_basis, self._hist_exposure = fill.Histogram(), "film", lead["exposure"]
            if strip:  # the frames come last first: the rows of the whole strip are there from the start and every pass is drawn over them
                self._rows.extend(between(self._rows, -(-whole // k), k, STRIP_PIXELS, STRIP_WIDTH))
                self._fine.extend(between(self._fine, -(-whole // kf), kf, FINE_PIXELS, FINE_WIDTH))
        at, got = [-1], [0] * len(passes)
        count = {f: sum(1 for p in passes if p["frame"] == f and not p.get("crossing")) for f in range(1, len(chosen) + 1)}

        def where(p: dict) -> dict:
            return {"frame": chosen[p["frame"] - 1]["number"], "frame_index": p["frame"], "frames_total": len(chosen),
                    "pass_of_frame": p["pass_of_frame"] + 1, "passes_of_frame": count[p["frame"]], "exposure": p["exposure"]}

        def begin(number: int) -> None:
            """A new pass: the rows of the strip up to a new frame stay empty."""
            if number == at[0]:
                return
            p = passes[number]
            at[0] = number
            self._flush_held()  # a pass too short to be placed: what was held of it is shown where the plan put it
            with self._lock:
                self._pending = bytearray()
                self._lines = p["at_line"]  # passes of one frame start at the same line: row i of each is row i of the strip
                # a crossing at 300 dpi in a scan at 3600: its lines (not shown) as lines of the scan, for where it is
                span = p["lines"] * (dpi // p["dpi"]) if p.get("dpi", dpi) < dpi else p["lines"]
                self._back = (p["at_line"], span) if p.get("reverse") else None  # a backward pass: its lines come from the far end
                # A later pass of a frame is made for the colours that can take its exposure (the plan's "limits":
                # red runs full first): only those are shown, brought to the light of the frame's first pass, the
                # others dark. They are full in it and made red stripes of the picture (the author, 2026-12-12).
                f, self._only = chosen[p["frame"] - 1], None
                if p["pass_of_frame"] > 0 and len(f.get("limits") or ()) == 3:
                    self._only = ([p["exposure"] <= 1.001 * limit for limit in f["limits"]], f["sweep"][0] / p["exposure"])
                self._shift_lines, self._align = 0, None
                if p["pass_of_frame"] == 1:
                    self._base = list(self._fine)  # rows are replaced, never changed in place: the list is enough
                if p["pass_of_frame"] > 0 and not p.get("crossing"):
                    fk = max(1, k // FINE)  # lines between rows of the fine picture (_reduce)
                    self._align = {"held": [], "rows": 0, "kf": fk, "need": max(8, min(ALIGN_ROWS, span // fk // 3)),
                                   "reach": -(-ALIGN_REACH * dpi // frames.DPI // fk),
                                   "colour": next((c for c in (1, 2, 0) if self._only is None or self._only[0][c]), 1)}
                if p["pass_of_frame"] == 0:
                    self._rows.extend(between(self._rows, -(-p["at_line"] // k), k, STRIP_PIXELS, STRIP_WIDTH))
                    self._fine.extend(between(self._fine, -(-p["at_line"] // kf), kf, FINE_PIXELS, FINE_WIDTH))
                    self._hist_exposure = p["exposure"]
                if self._pass:
                    self._pass["frame"], self._pass["exposure"] = chosen[p["frame"] - 1]["number"], p["exposure"]

        def on_data(number: int, data: bytes) -> None:
            p = passes[number]
            begin(number)
            # The fill shows the first pass of a frame. A later pass (a longer exposure) is shown by itself as it comes,
            # over the rows of the pass before and not rescaled by the exposures (that made the live picture red,
            # 2026-12-10, OptiScan of frames 2 and 3); the join shows the passes together.
            if p.get("crossing"):
                pass  # the holder only passes here: nothing of it is shown
            elif p["pass_of_frame"] == 0 and not strip:
                self._on_data(data, k)
            else:
                self._over(data, k)
            # derived: data of pass N is pass N; all its lines in is the chip's way back, then the move to the next pass
            # (the driver says nothing of either; they are told apart only if it emits "move" and "return")
            got[number] += len(data)
            with self._lock:
                if self._raw is not None:  # the file has it (the driver flushes each write): raw_lines may read it now
                    self._raw["got"][number] = got[number] // session.LINE_BYTES
            announce(number, got[number] // session.LINE_BYTES)

        def announce(number: int, lines_in: int) -> None:
            p = passes[number]
            n, f = p["pass_of_frame"] + 1, p["frame"]
            label = f"Frame {f} of {len(chosen)}" + (f": pass {n} of {count[f]}" if count[f] > 1 else "")
            if p.get("crossing"):
                self._stage("moving", "On to the next frame")
                return
            if lines_in < p["lines"]:
                self._stage("pass", f"{label} at exposure {p['exposure']:g}", **where(p))
            elif p.get("stay") and number + 1 == len(passes):  # the holder waits here for the next scan
                self._stage("pass", f"{label} done: the holder waits there for the next scan", **where(p))
            elif p.get("stay"):  # the next pass starts from here: of the next frame, or of this one the other way
                self._stage("pass", f"{label} done: on to the next {'pass' if passes[number + 1]['frame'] == f else 'frame'}", **where(p))
            elif number + 1 < len(passes):
                self._stage("returning", f"{label} done: holder returning, then on to the next pass", **where(p))
            else:
                self._stage("returning", f"{label} done: holder returning to the home sensor", **where(p))

        ends = list(itertools.accumulate(p["lines"] for p in passes))  # sensor lines in when each pass is whole
        shown = [-1]

        def progress(got_bytes: int) -> None:
            """Sensor speed 1 has no on_data while it runs (the rows are joined afterwards): where the scan is comes from the
            count of sensor bytes the driver reports."""
            lines_in = got_bytes // self._line_bytes
            number = next((i for i, end in enumerate(ends) if lines_in < end), len(passes) - 1)
            if number != shown[0]:
                shown[0] = number
                with self._lock:
                    if self._pass:
                        self._pass["frame"], self._pass["exposure"] = chosen[passes[number]["frame"] - 1]["number"], passes[number]["exposure"]
                        self._hist_exposure = passes[number]["exposure"]
            announce(number, lines_in - (ends[number - 1] if number else 0))
            show_sensor_lines(got_bytes)

        fed = [0] * len(passes)  # bytes of each pass's sensor file already drawn in the strip
        starts = [0, *(e * self._line_bytes for e in ends)]

        def show_sensor_lines(got_bytes: int) -> None:
            """The driver gives no picture at sensor speed 1, but it flushes the sensor lines of each pass to
            frame-N-sensor.raw as they come: every pass is drawn from there, a later pass of a frame over the one before,
            rough (no shading, the two rows not yet brought to one line), and the strip is made again from the finished
            scan (_strip_from). The crops of the Scan window at full resolution come from the same files (raw_window)."""
            for i, p in enumerate(passes):
                if got_bytes <= starts[i]:
                    break
                have = min(got_bytes - starts[i], p["lines"] * self._line_bytes)
                if have <= fed[i]:
                    continue
                try:
                    with open(out / f"frame-{i + 1}-sensor.raw", "rb") as f:
                        f.seek(fed[i])
                        data = f.read(have - fed[i])
                except OSError:
                    continue
                begin(i)
                fed[i] += len(data)
                with self._lock:
                    if self._raw is not None:  # whole lines of the sensor file that raw_window may read now
                        self._raw["got"][i] = fed[i] // self._line_bytes
                if p.get("crossing"):
                    continue  # the holder only passes here
                if p["pass_of_frame"] == 0 and not strip:
                    self._on_data(data, k, False)
                else:  # a later pass of a frame is shown by itself, over the rows of the pass before
                    self._over(data, k)

        after_pass = False
        try:
            after_pass = self._driver is not None and self._connected and self._driver.stage()["stage"] == "after_pass"
        except Exception:
            pass  # the scan's own check says what is wrong
        # derived: everything before the first data (the calibration and the move to the first frame) is shown as the calibration
        self._stage("calibrating", "Calibrating before the first frame")
        more = {"dpi": dpi} if preview else {"sensor_speed": 1, "average": not ultra, **({"dpi": dpi} if dpi != frames.DPI else {}),
                                             **({"stay": True} if opens else {})}
        self._progress = progress if speed == 1 else None
        try:
            if strip:
                result = self._call("scan", lambda d: d.strip_frames(out, passes, average=not ultra),
                                    f"Frames {'previewed' if preview else 'scanned'}: {out.name}")
            else:
                result = self._call("scan", lambda d: d.scan_frames(out, passes, after_pass=after_pass, on_data=on_data, **more),
                                    f"Frames {'previewed' if preview else 'scanned'}: {out.name}")
        finally:
            self._progress = None
            self._flush_held()
            with self._lock:
                self._back, self._only, self._align, self._base, self._shift_lines = None, None, None, [], 0
        waits = self._strip_open()  # the holder stays where the last pass stopped (or nothing was sent) and waits there
        if waits:
            self._strip_since = time.monotonic()
        if result is not None:
            self._say("Putting the frames together...")
            self._stage("joining", "Putting the frames together")
            try:
                # each frame of a strip where its picture lies in the preview that found it, at 7200 as well: every pass there
                # starts where the pass before stopped, a forward one at 7200 after a crossing that may have run backward
                seen, placed = None, False
                if (strip or opens) and not preview:  # a run from home left open has crossings too
                    try:
                        seen = np.memmap(self.scans / plan_name / "pass.raw", dtype="<u2", mode="r").reshape(
                            session.pass_lines(framescan.PREVIEW_DPI), frames.WIDTH, 3)
                    except (OSError, ValueError):
                        seen = None  # no preview to go by: the frames stay where the arithmetic puts them
                fills = own_fills(out, passes, chosen, width, preview, ultra, across, seen)  # before the join removes the passes
                joined = join_passes(out, passes, len(chosen), dpi, width)
                if seen is not None:
                    try:
                        at = []
                        for n, f in enumerate(chosen, 1):
                            part = np.memmap(out / f"part-{n}.raw", dtype="<u2", mode="r").reshape(-1, width, 3)
                            # in the lines of the frame's cut, which is its window here
                            # (a frame at the far end may reach past the last line of the pass: join_frames leaves those lines out;
                            # held back to fit, its picture lay 126 lines off its window, the author's scan of 2026-12-13)
                            at.append(min(max(0, preview_place(part, seen, f, ultra)), whole - 1))
                            del part
                        chosen, placed = [{**f, "first_line": a} for f, a in zip(chosen, at)], True
                    except (OSError, ValueError):
                        pass  # the frames stay where the arithmetic puts them
                if half:  # each frame at 1800 dpi: its pairs of lines averaged, its place and window in those lines
                    from optiscan.picture import wide

                    for n in range(1, len(chosen) + 1):
                        wide.halve(out / f"part-{n}.raw", width)
                    chosen = [{**f, "first_line": f["first_line"] // 2, "window": along(f["window"]),
                               **({"cut": along(f["cut"])} if f.get("cut") else {})} for f in chosen]
                said = [{"number": f["number"], "exposure": f["exposure"], "passes": f["sweep"], **j,
                         **({"fill": fills[n]} if n in fills else {})} for n, (f, j) in enumerate(zip(chosen, joined), 1)]
                about = {"dpi": out_dpi, "exposure": max(f["exposure"] for f in chosen), "mirror": mirror,
                         **({"sensor_speed": 1, "averaged": not ultra} if speed == 1 else {}), **({"halved": True} if half else {})}
                if kept is None:
                    lines = along if ultra else list  # half resolution has its frames in its own lines already
                    laid = chosen if preview else [{**f, "window": lines(across_window(f.get("cut", f["window"]), across))} for f in chosen]
                    join_frames(out, laid, out_dpi, width)
                    said = [{**f, "window": list(g["window"])} for f, g in zip(said, laid)]  # where each frame lies: app/server.py's film_numbers
                    if not preview and name:
                        about["of"] = name
                        with self._lock:
                            self._previewed[(name, out_dpi, width)] = out
                            self._strip_root = name
                else:  # the frames left out stay as the pass before has them
                    try:
                        before = json.loads((base / "scan.json").read_text())
                    except (OSError, ValueError):
                        before = {}
                    was = {f.get("number"): f for f in before.get("frames", []) if isinstance(f, dict)}
                    numbers = {f["number"] for f in chosen}
                    # a preview has every frame of the holder; a scan the frames scanned now or before
                    there = every if preview else [f for f in every if f["number"] in numbers or f["number"] in was]
                    windows = ([[f["window"][0] // PLAN_SCALE, -(-f["window"][1] // PLAN_SCALE), *f["window"][2:]] for f in there] if preview
                               else [list(was[f["number"]]["window"]) if f["number"] not in numbers and was.get(f["number"], {}).get("window")  # where the pass before laid it
                                     else along(across_window(f.get("cut", f["window"]), across)) for f in there])
                    late = join_preview(out, chosen, base, windows, out_dpi, width, placed=placed)
                    new = {f["number"]: {**f, "late_lines": s} for f, s in zip(said, late)}
                    said = [{**(new.get(f["number"]) or {**was.get(f["number"], {"number": f["number"], "exposure": before.get("exposure", 1)}), "kept": True}),
                             "window": list(w)} for f, w in zip(there, windows)]
                    about["of"] = name
                    with self._lock:
                        self._previewed[(name, out_dpi, width)] = out
                        if not preview:
                            self._strip_root = name
                        if speed == 2:
                            self._rows.extend(between(self._rows, -(-whole // k), k, STRIP_PIXELS, STRIP_WIDTH))
                            self._fine.extend(between(self._fine, -(-whole // kf), kf, FINE_PIXELS, FINE_WIDTH))
                if speed == 1 and half:  # the strip's rows as many as at 3600 dpi, from half the lines
                    with self._lock:
                        if self._pass:
                            self._pass["dpi"] = out_dpi
                    self._strip_from(out / "pass.raw", out_whole, width, max(1, k // 2), max(1, kf // 2),
                                     [{**p, "at_line": p["at_line"] // 2, "lines": p["lines"] // 2} for p in passes])
                elif speed == 1:  # nothing came live: the strip is made from the pass now (the frames left out as they were)
                    self._strip_from(out / "pass.raw", whole, width, k, kf, passes)
                write_atomic(out / "scan.json", json.dumps({**about, "frames": said}, indent=1))
                if not preview:
                    with self._lock:
                        self._scanned[out_dpi] = sorted(f["number"] for f in said)
                if kept is not None and not preview:  # the settings of the frames scanned before follow them to the new folder
                    carry_settings(base, out, [f.get("number") for f in before.get("frames", []) if isinstance(f, dict)], [f["number"] for f in said])
                with self._lock:
                    if self._raw is not None and self._raw["out"] == out:
                        self._raw["joined"] = True  # the frame files are gone: the lines are in pass.raw
                        if self._pass:
                            self._pass["raw"] = True
                        self._raw["dpi"], self._raw["whole"] = out_dpi, out_whole
            except Exception as e:
                self._fail("develop", f"Frames not put together: {type(e).__name__}: {e}. The frame-N.raw files are in {out.name}.")
                result = None
        with self._lock:
            if self._pass:
                self._pass["end"] = time.monotonic()
                if result is None:
                    self._pass = None
            if result is not None:
                self._last_scan = str(out)
                self._message = ("Scan done: half resolution (1800 dpi), " + ("added to the earlier half resolution scan of this film."
                                 if kept is not None else "a new half resolution scan of the strip.")) if half else "Scan done." if not ultra else (
                    "Scan done: ultra resolution, added to the earlier ultra scan of this film." if kept is not None else
                    "Scan done: ultra resolution, a new ultra scan of the strip (no earlier ultra frames of this film to add to).")
                if waits:
                    self._message += " The holder waits where it stopped for the next scan."

    def _strip_from(self, path: Path, whole: int, width: int, k: int, kf: int, passes: list) -> None:
        """The live strip (coarse and fine rows, and the fill) from the pass.raw of a scan frames made at sensor speed 1,
        which gave no picture while it ran."""
        data = np.memmap(path, dtype="<u2", mode="r").reshape(whole, width, 3)
        rows = [thin(data[i], STRIP_PIXELS) for i in range(0, whole, k)]
        fine = [thin(data[i], FINE_PIXELS) for i in range(0, whole, kf)]
        with self._lock:
            if self._rows:  # a rough picture came while the pass ran (_scan_frames): the page takes these rows in its place
                self._revision += 1
                for kind, now, made in (("coarse", self._rows, rows), ("fine", self._fine, fine)):
                    differ = [i for i, row in enumerate(made) if i < len(now) and not np.array_equal(row, now[i])]
                    now[:] = made
                    if differ:  # the rows the page has are drawn again from the first to the last that changed
                        self._changes[kind].append((self._revision, differ[0], differ[-1] + 1))
                if not any(r == self._revision for kind in self._changes.values() for r, _, _ in kind):
                    self._revision -= 1  # nothing was rewritten
                self._hist = fill.Histogram()
            else:
                self._rows.extend(rows)
                self._fine.extend(fine)
            for p in passes:
                if p["pass_of_frame"]:
                    continue
                a, b = -(-p["at_line"] // k), -(-(p["at_line"] + p["lines"]) // k)
                keep = film_rows(self._pass["dpi"] if self._pass else 3600, a, len(rows[a:b]), k)
                if keep.any():
                    self._hist.add(np.stack(rows[a:b])[keep][:, FILM_COLUMNS], p["exposure"], self._hist_basis)

    def _split(self, data: bytes) -> tuple | None:
        """Chunks of any size in; the whole lines they complete out as (block, first): an array (lines, pixels, 3) and the
        number of the pass's first line in it (None if no line is whole yet)."""
        self._pending += data
        size = self._line_bytes
        whole = len(self._pending) // size
        if not whole:
            return None
        block = np.frombuffer(bytes(self._pending[: whole * size]), dtype="<u2").reshape(whole, size // 6, 3)
        del self._pending[: whole * size]
        first = self._lines
        self._lines += whole
        return block, first

    def _reduce(self, block: np.ndarray, first: int, k: int) -> tuple:
        """The fine and the coarse rows of a block of lines from line `first`, each as (row numbers, rows): every k-th
        line of the pass (every fine step) becomes a row, every 43rd pixel (every FINE_PIXELS-th), the three colours from the
        same line (no colour shift: it is a rough picture). A wide line has pairs of pixels averaged, so that the row is as
        wide as the others."""
        whole, wide = len(block), block.shape[1] * 6 != session.LINE_BYTES

        def pick(step: int, pixels: int) -> tuple:
            take = range(-first % step, whole, step)  # lines whose number in the pass is a multiple of step
            if wide:
                rows = [((block[i, :: 2 * pixels].astype(np.uint32) + block[i, 1 :: 2 * pixels]) // 2).astype("<u2") for i in take]
            else:
                rows = [block[i, ::pixels].copy() for i in take]
            return [(first + i) // step for i in take], rows

        return pick(max(1, k // FINE), FINE_PIXELS), pick(k, STRIP_PIXELS)

    def _on_data(self, data: bytes, k: int, count: bool = True) -> None:
        """The data of a pass whose rows are appended to the strip; `count` false: not counted in the fill (data
        that is not corrected yet)."""
        got = self._split(data)
        if got is None:
            return
        (_, fine), (_, rows) = self._reduce(*got, k)
        if fine:
            with self._lock:
                self._fine.extend(fine)
        if rows:
            with self._lock:
                first_row = len(self._rows)
                self._rows.extend(rows)
                keep = film_rows(self._pass["dpi"] if self._pass else 3600, first_row, len(rows), k)
                if count and keep.any():
                    self._hist.add(np.stack(rows)[keep][:, FILM_COLUMNS], self._hist_exposure, self._hist_basis)

    def _over(self, data: bytes, k: int) -> None:
        """The data of a later pass of a frame, whose rows are in the strip already: its rows take their place, as the
        sensor gave them (strip_changes tells the page), so that the page shows the pass that runs. Not counted in the fill."""
        got = self._split(data)
        if got is None:
            return
        if self._back is not None:  # a backward pass: its first line is the last of the strip it covers (to some 90
            block, first = got  # lines, which a picture this rough does not show)
            got = block[::-1], max(0, 2 * self._back[0] + self._back[1] - first - len(block))
        (fine_at, fine), (rows_at, rows) = self._reduce(*got, k)
        with self._lock:
            align = self._align
            if align is not None and "shift" not in align:
                # A later pass lies some tens of lines off the first (a pass the other way 75 to 93, a pass after a
                # turn round less: docs/protocol.md), and shown at its planned place its picture stood beside the
                # frame (the author, 2026-12-13). Its first rows are held until they show where it lies.
                align["held"].append((fine_at, fine, rows_at, rows))
                align["rows"] += len(fine)
                if align["rows"] < align["need"]:
                    return
                align["shift"] = place_shift(align, self._base)
                self._shift_lines = align["shift"] * align["kf"]
                held = align.pop("held")
            else:
                held = [(fine_at, fine, rows_at, rows)]
        shift = self._shift_lines
        for fine_at, fine, rows_at, rows in held:
            self._put([n + round(shift / max(1, k // FINE)) for n in fine_at], fine, [n + round(shift / k) for n in rows_at], rows)

    def _flush_held(self) -> None:
        """The rows held of a later pass that ended before its place was found: shown where the plan put them."""
        with self._lock:
            align, self._align = self._align, None
        if align and align.get("held"):
            for fine_at, fine, rows_at, rows in align["held"]:
                self._put(fine_at, fine, rows_at, rows)

    def _put(self, fine_at: list, fine: list, rows_at: list, rows: list) -> None:
        """Rows of a later pass of a frame in their places of the fine and the coarse picture (strip_changes tells the page)."""
        only = self._only

        def shown(row: np.ndarray, was: np.ndarray) -> np.ndarray:
            """The row as the page gets it: of a pass made for some colours, those colours only and the others dark. Laid
            over the colours of the pass before they made fringes: a pass the other way lies some lines off it
            (the author's picture of 2026-12-12); the join brings the passes together when the scan is over."""
            if only is None:
                return row
            out = np.zeros_like(was, dtype="<u2")
            for c, mine in enumerate(only[0]):
                if mine:
                    out[:, c] = np.clip(np.rint(row[:, c] * only[1]), 0, 65535)
            return out

        with self._lock:
            revision, rewrote = self._revision + 1, False
            for kind, now, numbers, made in (("coarse", self._rows, rows_at, rows), ("fine", self._fine, fine_at, fine)):
                put = [(n, shown(row, now[n])) for n, row in zip(numbers, made) if 0 <= n < len(now)]
                for n, row in put:
                    now[n] = row
                if put:
                    self._changes[kind].append((revision, put[0][0], put[-1][0] + 1))
                    rewrote = True
            if rewrote:
                self._revision = revision


ALIGN_ROWS = 60  # fine rows of a later pass of a frame (600 lines at 3600 dpi) held to find where it lies against the first
ALIGN_REACH = 360  # lines at 3600 dpi either way within which it is looked for


def place_shift(align: dict, base: list) -> int:
    """Fine rows by which the rows held of a later pass of a frame lie off the first pass's (`base`): the best match
    of one colour the pass shows, across the middle of the film. 0 when nothing matches well or the best is at the
    end of the reach (no place then: the picture is shown where the plan put it)."""
    numbers = [n for fine_at, _, _, _ in align["held"] for n in fine_at]
    rows = [row for _, fine, _, _ in align["held"] for row in fine]
    if len(rows) < 4 or not base:
        return 0
    c, reach, cols = align["colour"], align["reach"], slice(FINE_WIDTH // 5, FINE_WIDTH * 4 // 5)
    x = np.stack(rows)[:, cols, c].astype(np.float64)
    x -= x.mean()
    xx = (x * x).sum()
    best, shift = 0.6, 0
    for s in range(-reach, reach + 1):
        if min(numbers) + s < 0 or max(numbers) + s >= len(base):
            continue
        y = np.stack([base[n + s] for n in numbers])[:, cols, c].astype(np.float64)
        y -= y.mean()
        r = float((x * y).sum() / np.sqrt(xx * (y * y).sum() + 1e-12))
        if r > best:
            best, shift = r, s
    return 0 if abs(shift) == reach else shift


PREVIEW_JOIN = (24, 64, 24)  # for passes at 300 dpi: tools/backtest.py's SKIP_LINES, BLOCK and BLOCK_REACH (made for 3600: 100, 200, 130)
PREVIEW_REACH = 32  # lines of the preview either way within which a frame of a strip is looked for in it (384 lines of 3600 dpi: a backward pass from the far end lay 227 lines late against its cut, 2026-12-13)
PLACE_REACH = 24  # lines either way within which a frame of a preview is looked for in the preview before (PREVIEW_MARGIN is more)


def thin(row: np.ndarray, pixels: int) -> np.ndarray:
    """Every `pixels`-th pixel of a line (a row of the strip): of a line of 10368 pixels the mean of each pair
    (2i, 2i+1) of 2 * `pixels` apart, so that the row is as wide as one of a line of 5184."""
    if row.shape[0] > frames.WIDTH:
        return ((row[:: 2 * pixels].astype(np.uint32) + row[1 :: 2 * pixels]) // 2).astype("<u2")
    return row[::pixels].copy()


def across_window(window, across: int) -> list:
    """A window [line0, line1, pixel0, pixel1] of the plan (pixels of 5184 a line) in the pixels of a line `across` times as wide."""
    return [*window[:2], *(v * across for v in window[2:])]


SHOWN_CLIPPED = 0.001  # the share of a colour's samples at the top above which a pass is not that colour's own (quality.js: SHOW_CLIPPED)


SENSOR_FULL = 0.98  # the share of the pixel's well at the thinnest film from which a colour counts as run full in a pass


def ran_full(measured: dict, c: int, exposure: float) -> bool:
    """Colour `c` of a pass measured by optiscan/picture/fill.py ran full: the converter clipped, or the pixel's well
    was full, which the converter does not show at the gain of the long exposures (quality.js shows the bars the same
    way: red at exposure 10.7 read 94 % of the scale with no sample clipped and 108 % of the well, 2026-12-12)."""
    ch = measured["channels"][c]
    well = measured.get("well")
    share = max(1.0, well[1 if exposure > 2 else 0][c]) if well and measured.get("basis") == "film" else 1.0
    return ch.get("clipped", 0) > SHOWN_CLIPPED or ch["peak"] * share >= SENSOR_FULL


def own_fills(out: Path, passes: list, chosen: list, width: int, preview: bool, ultra: bool, across: int, seen=None) -> dict:
    """For every frame of `chosen` (place from 1) scanned by several passes (OptiScan): how full the sensor was,
    each colour measured in its own pass, the longest one in which it did not run full. As optiscan/picture/fill.py
    measures a frame, on the passes themselves (frame-N.raw in `out`, before the join); "each" has the exposure of
    every colour's pass. Scan quality shows these: the joined picture is brought to the first pass and would show
    the same bars whatever the further passes gave. A frame that cannot be measured is left out. `seen`: the
    preview the frames of a strip are placed by (preview_place), each pass where its own picture lies in it (a
    pass that turned round lies some 80 lines off one that did not); else each pass at the frame's "first_line"."""
    said = {}
    for n, f in enumerate(chosen, 1):
        mine = [(i, p) for i, p in enumerate(passes, 1) if p["frame"] == n and not p.get("crossing")]
        if len(mine) < 2:
            continue
        window = list(f["window"]) if preview else across_window(f.get("cut", f["window"]), across)
        if ultra and not preview:
            window = [window[0] * 2, window[1] * 2, *window[2:]]
        got = []
        try:
            for i, p in mine:
                lines = np.memmap(out / f"frame-{i}.raw", dtype="<u2", mode="r").reshape(-1, width, 3)
                if p.get("reverse"):
                    lines = lines[::-1]
                at = f["first_line"] if seen is None else preview_place(lines, seen, f, ultra)
                inside = [max(0, window[0] - at), min(len(lines), window[1] - at), *window[2:]]
                if inside[1] - inside[0] < 8:
                    raise ValueError("the window is not in the pass")
                got.append((p["exposure"], fill.measure_samples(fill.window_samples(lines, inside), p["exposure"], "film", EXPOSURES)))
                del lines
        except (OSError, ValueError):
            continue
        channels, each = [], []
        for c in range(3):
            exposure, measured = got[0]
            for e, m in got[1:]:
                if e > exposure and not ran_full(m, c, e):
                    exposure, measured = e, m
            channels.append(measured["channels"][c])
            each.append(exposure)
        said[n] = json.loads(json.dumps({**got[0][1], "channels": channels, "each": each}, default=float))
    return said


def join_passes(out: Path, passes: list, count: int, dpi: int = frames.DPI, width: int = frames.WIDTH) -> list:
    """The passes of `out` (frame-N.raw, N the place in `passes`) made into one file per frame, part-F.raw: the
    only pass of a frame as it is, several joined by tools/merge.py. Returns per frame what the join says: {} for
    one pass, else {"joined": passes used, "noise": {colour: noise of the dense film against the first pass alone}}."""
    sys.path.insert(0, str(ROOT / "tools"))
    try:
        import merge  # numpy; tools/merge.py
    finally:
        sys.path.pop(0)
    recs, said, bt = merge.read_passes(out, width), [], merge.bt
    made_for = bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH
    if dpi == framescan.PREVIEW_DPI:  # a frame is some 450 lines there: the blocks of 3600 dpi would not fit three times
        bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = PREVIEW_JOIN
    try:
        return _join_passes(out, passes, count, merge, recs)
    finally:
        bt.SKIP_LINES, bt.BLOCK, bt.BLOCK_REACH = made_for


def _join_passes(out: Path, passes: list, count: int, merge, recs: list) -> list:
    said = []
    for frame in range(1, count + 1):
        mine = [r for r in recs if passes[r["number"] - 1]["frame"] == frame and not passes[r["number"] - 1].get("crossing")]
        if len(mine) == 1:
            if mine[0].get("backward"):  # the only pass of the frame ran backwards: its lines turned round along the holder
                size = mine[0]["path"].stat().st_size // max(1, passes[mine[0]["number"] - 1]["lines"])
                lines = np.fromfile(mine[0]["path"], dtype="u1").reshape(-1, size)
                lines[::-1].tofile(out / f"part-{frame}.raw")
                mine[0]["path"].unlink()
            else:
                mine[0]["path"].rename(out / f"part-{frame}.raw")
            said.append({})
            continue
        merged, entry, _ = merge.join_group(frame, mine, log=lambda text: None)
        merged.astype("<u2").tofile(out / f"part-{frame}.raw")
        noise = entry["stats"].get("noise", {})
        said.append({"joined": 1 + sum(1 for p in entry["passes"] if p["used"]),
                     "noise": {c: round(v["ratio"], 3) for c, v in noise.items() if isinstance(v, dict) and v.get("ratio") is not None}})
        for r in mine:
            r["path"].unlink()
    for r in recs:
        if passes[r["number"] - 1].get("crossing"):
            r["path"].unlink(missing_ok=True)  # the holder only passed there
            (out / f"frame-{r['number']}-sensor.raw").unlink(missing_ok=True)  # kept by an ultra scan, not of a frame
    return said


def write_width(out: Path, width: int, dpi: int) -> None:
    """pass.json beside a pass.raw made of frames: frames.pass_width reads the width of a line from it (5184 when it
    is missing, so a pass of 10368 pixels without it would be read as twice the lines)."""
    (out / "pass.json").write_text(json.dumps({"line_pixels": width, "dpi": dpi, "lines": session.pass_lines(dpi)}, indent=1))


def join_frames(out: Path, chosen: list, dpi: int = frames.DPI, width: int = frames.WIDTH) -> None:
    """pass.raw in `out` from its part-F.raw files (one per entry of `chosen`, in order): a whole pass at `dpi`
    with each frame's lines at their place and zeros where no pass went (holes of the file: they take no room on the
    disk). The windows of the plan go to cut.json; the part files are removed, their bytes being in pass.raw."""
    size = width * 6
    with open(out / "pass.raw", "wb") as dst:
        dst.truncate(session.pass_lines(dpi) * size)
        for n, f in enumerate(chosen, 1):
            dst.seek(f["first_line"] * size)
            room = (session.pass_lines(dpi) - f["first_line"]) * size  # lines past the end of the pass are left out
            with open(out / f"part-{n}.raw", "rb") as src:
                while room > 0 and (block := src.read(min(1 << 24, room))):
                    dst.write(block)
                    room -= len(block)
    (out / CUT_FILE).write_text(json.dumps({"windows": [f["window"] for f in chosen]}))
    write_width(out, width, dpi)
    for n in range(1, len(chosen) + 1):
        (out / f"part-{n}.raw").unlink()


def late_lines(part, before, at: int, reach: int = PLACE_REACH) -> int:
    """Lines by which the picture of `part` (lines x pixels x 3) comes later than `before` (a whole pass) has it,
    were its first line put at line `at`: the best match of the green of every fourth pixel within `reach` lines
    either way. 0 when nothing matches well (another film, an empty frame), and when the best match is at the end of
    the reach: the picture lies further off, and a match there is no place (the author's scan 20261213-002819 was
    moved by 24, the reach, against a frame of the pass before that lay 113 lines early itself)."""
    n = len(part)
    if n < 4 * reach:
        return 0
    cols = slice(part.shape[1] // 5, part.shape[1] * 4 // 5, 4)
    x = part[reach : n - reach, cols, 1].astype(np.float64)
    x -= x.mean()
    best, late = 0.5, 0
    for s in range(-reach, reach + 1):
        lo = at + reach - s
        if lo < 0 or lo + len(x) > len(before):
            continue
        y = before[lo : lo + len(x), cols, 1].astype(np.float64)
        y -= y.mean()
        c = float((x * y).sum() / np.sqrt((x * x).sum() * (y * y).sum() + 1e-12))
        if c > best:
            best, late = c, s
    return 0 if abs(late) == reach else late


def _preview_green(part, pixels: int, per: int) -> np.ndarray:
    """The green of `part` at the pixels late_by_preview compares (every eighth of the middle three fifths of a line of
    `pixels`), as floats in lines of 3600 dpi: a part twice as wide as the preview (ultra resolution) has each pair of
    pixels (2i, 2i+1) averaged, and `per` lines of it (2 at 7200 dpi) are averaged into one."""
    lo, hi = pixels // 5, pixels * 4 // 5
    if part.shape[1] == 2 * pixels:
        g = (part[:, 2 * lo : 2 * hi : 16, 1].astype(np.float64) + part[:, 2 * lo + 1 : 2 * hi : 16, 1]) / 2
    else:
        g = part[:, lo:hi:8, 1].astype(np.float64)
    if per > 1:
        g = g[: len(g) // per * per].reshape(-1, per, g.shape[1]).mean(axis=1)
    return g


def late_by_preview(part, preview, at: int, reach: int = PREVIEW_REACH, per: int = 1) -> int:
    """Lines (of 3600 dpi) by which the picture of `part` (a frame at 3600 dpi, lines x pixels x 3) comes later than the
    preview (a whole pass at 300 dpi, lines of the same pixels) has it, were its first line put at line `at`: a pass
    that starts where the pass before stopped (the strip from the far end) is not at the line the arithmetic gives it,
    and one that ran backwards lies some 80 lines off a forward one. The best match of the green of every eighth
    pixel, of the frame thinned to the preview's lines at each of the 12 places within a line of it, `reach` lines of
    the preview either way. `per` 2: a part at 7200 dpi (ultra resolution, lines of 10368 pixels), its pairs of lines
    and of pixels averaged first; `at` and the answer are in lines of 3600 still. 0 when nothing matches well, and when
    the best match is at the end of the reach.

    For each lateness L = 12 s + sub the blocks of 12 lines of `part` start where a line of the preview begins once the
    part is moved by L: (at + first - sub) is a whole number of lines of the preview. (Before 2026-12-13 every place
    within a line compared the blocks of place 0 a line of the preview over and was told as another lateness: the
    places came out up to 9 lines off and in steps of 12; the author's scan 20261213-001225 read -129 for -114.)"""
    scale = frames.DPI // framescan.PREVIEW_DPI
    pixels = preview.shape[1]
    cols = slice(pixels // 5, pixels * 4 // 5, 8)
    g = _preview_green(part, pixels, per)
    if (len(g) - scale) // scale < 4 * reach:
        return 0
    seen = np.asarray(preview[:, cols, 1], dtype=np.float64)
    best, late = 0.5, 0
    for sub in range(scale):
        first = (sub - at) % scale  # the first line of `part` that begins a line of the preview when the part is sub lines late
        count = (len(g) - first) // scale
        x = g[first : first + count * scale].reshape(count, scale, -1).mean(axis=1)[reach : count - reach]
        x = x - x.mean()
        xx = (x * x).sum()
        row = (at + first - sub) // scale + reach  # the line of the preview the first of them would be, with no lateness
        for s in range(-reach, reach + 1):
            if s * scale + sub > reach * scale:  # the same reach either way
                break
            lo = row - s
            if lo < 0 or lo + len(x) > len(seen):
                continue
            y = seen[lo : lo + len(x)]
            y = y - y.mean()
            c = float((x * y).sum() / np.sqrt(xx * (y * y).sum() + 1e-12))
            if c > best:
                best, late = c, s * scale + sub
    return 0 if abs(late) == reach * scale else late


def preview_place(part, preview, f: dict, ultra: bool = False) -> int:
    """The line of the pass made here at which the first line of `part` (a pass or the joined passes of frame `f` of a
    plan, sent to its "first_line") lies, by where its picture lies in the preview that found the frame
    (late_by_preview), in the lines of the frame's cut, which is its window in the pass made here. The plan puts the
    cut (cut - window) lines off 12 lines a line of the preview (its window there: meter.to_3600), so the part is
    looked for in the preview that much the other way from "first_line", and moved by what it comes late by from
    there: picture and window agree whatever that offset is. Nothing matching, the part stays at "first_line".
    `ultra`: `part` and "first_line" at 7200 dpi, the answer too."""
    per = 2 if ultra else 1
    at = f["first_line"] // per
    off = f["cut"][0] - f["window"][0] if f.get("cut") else 0
    return per * (at - late_by_preview(part, preview, at - off, per=per))


def copy(src: Path, dst: Path) -> None:
    """A copy of `src` (a pass of a gigabyte and more): a clone on APFS, which takes no time and no room until it is
    written to; a plain copy elsewhere."""
    import subprocess
    if sys.platform == "darwin" and subprocess.run(["cp", "-c", str(src), str(dst)], capture_output=True).returncode == 0:
        return
    shutil.copyfile(src, dst)


def carry_settings(base: Path, out: Path, was: list, now: list) -> None:
    """edit.json and turns.json of the scan in `base` into `out`: the settings are kept by the place of a frame in the
    scan, which moves when a frame is added, so each goes to where its frame (film number) lies now. The frame
    scanned again keeps its settings too."""
    place = {n: i for i, n in enumerate(now, 1)}
    for file, key in (("edit.json", "frames"), ("turns.json", None)):
        try:
            doc = json.loads((base / file).read_text())
            kept = doc.get(key, {}) if key else doc
            moved = {str(place[was[int(i) - 1]]): v for i, v in kept.items() if 0 < int(i) <= len(was) and was[int(i) - 1] in place}
        except (OSError, ValueError, AttributeError, KeyError):
            continue
        if moved:
            write_atomic(out / file, json.dumps({key: moved} if key else moved, indent=1))


def join_preview(out: Path, chosen: list, base: Path, windows: list, dpi: int = framescan.PREVIEW_DPI, width: int = frames.WIDTH,
                 placed: bool = False) -> list:
    """pass.raw in `out`: the preview in `base` with the frames of `chosen` (part-F.raw, as for join_frames) laid
    over it, each where its picture lies in `base` (late_lines: a pass after a move does not start to the line where
    the arithmetic puts it). `placed`: the frames were placed by the preview already (preview_place) and are laid at
    their "first_line": `base` may hold a frame laid off its picture, and a match against it would move the new one
    off too. `windows` (of every frame of the holder) go to cut.json. Returns the lines each frame came late by."""
    size, whole = width * 6, session.pass_lines(dpi)
    before = np.memmap(base / "pass.raw", dtype="<u2", mode="r").reshape(whole, width, 3)
    copy(base / "pass.raw", out / "pass.raw")
    late = []
    with open(out / "pass.raw", "r+b") as dst:
        for n, f in enumerate(chosen, 1):
            part = np.fromfile(out / f"part-{n}.raw", dtype="<u2").reshape(-1, width, 3)
            late.append(0 if placed else late_lines(part, before, f["first_line"]))
            at = f["first_line"] - late[-1]
            lo, hi = max(0, -at), min(len(part), whole - at)
            dst.seek((at + lo) * size)
            dst.write(part[lo:hi].tobytes())
    (out / CUT_FILE).write_text(json.dumps({"windows": windows}))
    write_width(out, width, dpi)
    for n in range(1, len(chosen) + 1):
        (out / f"part-{n}.raw").unlink()
    return late


# ---- simulation: the same methods, exceptions and events, no scanner ----
class SimulatedDriver:
    """A driver on a stored pass: for demos and tests. `scan` replays
    `pass_raw` through on_data and the events and writes it as the new
    pass.raw, taking about `seconds` for the pass."""

    MODEL = "OpticFilm 135 (simulated)"
    writes_final = True  # at sensor speed 1 it writes the joined files itself (the stored pass is 5184 wide; ultra repeats each pixel), no sensor.raw

    def __init__(self, pass_raw: Path, report=None, seconds: float = 25.0, load_seconds: float = 2.0, preview_raw: Path | None = None):
        self.whole_raw, self.preview_raw = Path(pass_raw), Path(preview_raw) if preview_raw else None  # a pass at 300 dpi replays preview_raw
        self.pass_raw, self.seconds, self.load_seconds = Path(pass_raw), seconds, load_seconds
        self.return_seconds = 0.0  # how long the holder takes back to the home sensor after the last line
        self.pause = min(0.3, seconds / 10)  # the calibration before a pass, the move to a frame, the chip's return between frames
        self._report = report
        self.state = "off"
        self.io = None
        self._lock = threading.Lock()
        self._cancel = threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def reset_cancel(self) -> None:
        self._cancel.clear()

    def _emit(self, step: str, event: str, **more) -> None:
        if self._report:
            self._report({"step": step, "event": event, **more})

    def _enter(self, needs: tuple, why: str) -> None:
        if self.io is None:
            raise Refused("not connected", "state")
        if not self._lock.acquire(blocking=False):
            raise Busy("another call is running")
        if self.state not in needs:
            self._lock.release()
            raise Refused(why, "state")

    def connect(self) -> dict:
        self.io = True
        return self.status()

    def close(self) -> None:
        self.io, self.state = None, "off"
        self.strip_open, self.strip_far = False, False  # as Driver.close: a new connection reads the state afresh

    def cancel(self) -> None:
        self._cancel.set()

    def button(self, timeout_ms: int = 200):
        """A press waiting in self.presses (a list of bytes the test or the simulation fills), or None. After the eject
        the holder is pushed in again load_seconds later: the byte 08."""
        presses = getattr(self, "presses", None)
        if presses:
            return presses.pop(0)
        if self.state == "out" and getattr(self, "_out_at", None) is not None and time.monotonic() - self._out_at >= self.load_seconds:
            self._out_at = None
            return load_seq.INSERT_SIGNAL
        return None

    def status(self, brequest: int = 0x04) -> dict:
        if self.io is None:
            raise Refused("not connected", "state")
        return {"usb": {"id": "07b3:1422", "bcdDevice": "0x0000", "model": self.MODEL}, "gpio": 0,
                "regs": {"0x101": 0xD0 if self.state in ("off", "ejected", "out") else 0x48}, "decoded": {}, "simulated_state": self.state}

    def stage(self) -> dict:
        if self.io is None:
            raise Refused("not connected", "state")
        names = {"off": "cold", "started": "started", "loaded": "loaded", "scanned": "after_pass", "out": "ejected"}
        return {"stage": names.get(self.state, "other"), "why": {}}

    def start(self) -> dict:
        self._enter(("off",), "the scanner is not freshly switched on (simulation: switch it off and on, then connect again)")
        try:
            self._emit("start", "begin")
            time.sleep(0.5)
            self.state = "started"
            self._emit("start", "done")
            return {}
        finally:
            self._lock.release()

    def out_move(self) -> dict:
        self._enter(("started",), "the scanner has not just been started")
        try:
            self._emit("out", "begin")
            time.sleep(0.5)
            self._emit("out", "done", moves=1)
            return {"holder": True, "held": False, "moves": 1, "move_seconds": 0.5}
        finally:
            self._lock.release()

    def load(self, wait_seconds: float, after_eject: bool = False, signalled: bool = False) -> dict:
        self._enter(("out",) if after_eject else ("started",), "the scanner is not as the eject leaves it" if after_eject
                    else "the scanner has not just been started, so there is no holder to load")
        try:
            if not signalled:
                self._emit("load", "waiting", seconds=wait_seconds)
                if self._cancel.wait(min(self.load_seconds, wait_seconds)):
                    raise Refused("cancelled before anything was sent", "cancelled")
                if self.load_seconds > wait_seconds:
                    raise Refused("no insert signal came", "no_signal")
            self._out_at = None
            self._emit("load", "begin")
            self.state = "loaded"
            self._emit("load", "done")
            return {}
        finally:
            self._lock.release()

    @staticmethod
    def _wide(data: bytes, average: bool) -> bytes:
        """What a pass at sensor speed 1 gives for lines of the stored 5184 pixels: as they are (the rows averaged), or
        each pixel twice (both rows kept, 10368 across)."""
        if average:
            return data
        return np.repeat(np.frombuffer(data, dtype="<u2").reshape(-1, session.LINE_PIXELS, 3), 2, axis=1).tobytes()

    def scan(self, out: Path, options: ScanOptions = ScanOptions(), on_data=None, average: bool = True) -> dict:
        wide = options.sensor_speed == 1
        if options.sensor_speed not in (1, 2):
            raise Refused("the sensor speed is 1 or 2", "state")
        self._enter(("loaded", "scanned"), "the holder is not loaded: press Connect first")
        try:
            self.pass_raw = self.preview_raw if self.preview_raw and options.dpi == meter.PRESCAN_DPI else self.whole_raw
            out.mkdir(parents=True, exist_ok=True)
            of_lines = self.pass_raw.stat().st_size // session.LINE_BYTES
            total = of_lines * session.LINE_BYTES
            chunk = session.READ_CHUNK
            if wide:  # whole lines, so that a line can be doubled; the count is that of the sensor's: two rows
                chunk = max(1, chunk // session.LINE_BYTES) * session.LINE_BYTES
            slices = -(-total // chunk)
            raw, got, cancelled = out / "pass.raw", 0, False
            self._emit("scan", "begin", total=total * (2 if wide else 1))
            cancelled = self._cancel.wait(self.pause)  # the calibration, as the driver does it before the first line
            with open(self.pass_raw, "rb") as src, open(raw, "wb") as dst:
                while got < total and not cancelled:
                    data = src.read(min(chunk, total - got))
                    final = self._wide(data, average) if wide else data  # the file: as the sensor's rows are joined
                    dst.write(final)
                    dst.flush()  # as the driver: what on_data has delivered is in the file
                    got += len(data)
                    if on_data:
                        on_data(self._wide(data, False) if wide else data)  # the sensor's lines: both rows
                    self._emit("scan", "data", got=got * (2 if wide else 1), total=total * (2 if wide else 1))
                    if self._cancel.wait(self.seconds / slices):
                        cancelled = True
                        break
                if not cancelled and self._cancel.wait(self.return_seconds):  # the holder's way back to the home sensor
                    cancelled = True
            self._calibration_lines(out)
            lines = got // session.LINE_BYTES
            if wide:
                (out / "pass.json").write_text(json.dumps({"line_pixels": session.LINE_PIXELS * (1 if average else 2), "dpi": options.dpi,
                                                           "lines": lines, **({"averaged": True} if average else {})}))
            if cancelled:
                self.state = "scanned"  # the holder came back to the home sensor, as the driver's cancel leaves it
                self._emit("scan", "stopped")
                raise Stopped("cancelled", cancelled=True, raw=raw, lines=lines, of_lines=of_lines, home=True)
            self.state = "scanned"
            self._emit("scan", "done")
            return {"raw": raw, "lines": lines, "of_lines": of_lines, "after": {}}
        finally:
            self._lock.release()

    def scan_frames(self, out: Path, passes: list, after_pass: bool = False, on_data=None, dpi: int = 3600,
                    sensor_speed: int = 2, average: bool = True, stay: bool = False) -> dict:
        """The frames from the stored pass (taken as a whole pass at 3600 dpi; zeros past its end); with `stay` a last
        pass that stays leaves the strip open, as Driver.scan_frames; at 300 dpi
        from the stored preview, every pass from its "at_line"; at 7200 each line of the stored pass twice. At `sensor_speed` 1 as the driver: no on_data, the
        data events count the sensor's bytes (two rows), "develop" before "done", and frame-N.raw is of lines of 5184
        pixels (`average`) or of 10368 (each pixel twice)."""
        wide = sensor_speed == 1
        if sensor_speed not in (1, 2) or (wide and dpi not in (3600, 7200) and not passes[0].get("here")):
            raise Refused("a scan frame by frame at sensor speed 1 is made at 3600 or 7200 dpi", "state")
        if stay and (not wide or self.strip_open):
            raise Refused("a run left open is made at sensor speed 1, with no strip open", "state")
        rows = 2 if wide else 1
        self._enter(("loaded", "scanned"), "the holder is not loaded: press Connect first")
        try:
            out.mkdir(parents=True, exist_ok=True)
            size, chunk = session.LINE_BYTES, session.READ_CHUNK
            if wide or dpi == 7200:
                chunk = max(2, chunk // size // 2 * 2) * size  # whole lines; at 7200 pairs of them
            total = sum(p["lines"] for p in passes) * size * rows
            got, cancelled, paths = 0, False, []
            self._emit("scan", "begin", total=total)
            cancelled = self._cancel.wait(self.pause)  # the calibration, as the driver does it before the first pass
            with open(self.whole_raw if dpi >= 3600 or not self.preview_raw else self.preview_raw, "rb") as src:
                def take(nbytes: int) -> bytes:
                    """The next `nbytes` of the pass: at 7200 every line of the stored pass twice."""
                    if dpi != 7200:
                        return src.read(nbytes).ljust(nbytes, b"\0")
                    n = nbytes // size  # even but for the last piece of a pass (chunk below)
                    half = src.read(-(-n // 2) * size).ljust(-(-n // 2) * size, b"\0")
                    return np.repeat(np.frombuffer(half, "u1").reshape(-1, size), 2, axis=0)[:n].tobytes()

                for number, p in enumerate(passes):
                    if not cancelled and number:  # the chip's return after the pass before, then the fast move to this one
                        cancelled = self._cancel.wait(2 * self.pause)
                    if cancelled:
                        break
                    paths.append(out / f"frame-{number + 1}.raw")
                    src.seek({3600: p["first_line"], 7200: p["at_line"] // 2}.get(dpi, p["at_line"]) * size)
                    left = p["lines"] * size
                    back = None
                    if p.get("dpi", dpi) != dpi:  # a crossing at 300 dpi in a run of 3600: the join drops what it gives
                        back = io.BytesIO(bytes(left))
                    elif p.get("reverse"):  # the lines before first_line, the last of them first
                        src.seek((p["first_line"] - p["lines"] if dpi >= 3600 else p["at_line"]) * size)
                        back = io.BytesIO(np.frombuffer(src.read(left).ljust(left, b"\0"), "u1").reshape(-1, size)[::-1].tobytes())
                    with open(paths[-1], "wb") as dst, (open(out / f"frame-{number + 1}-sensor.raw", "wb") if wide else contextlib.nullcontext()) as raw:
                        while left and not cancelled:
                            data = back.read(min(chunk, left)) if back else take(min(chunk, left))
                            dst.write(self._wide(data, average) if wide else data)
                            dst.flush()  # as the driver: what on_data has delivered is in the file
                            if wide:  # and the sensor lines of the pass, as the driver flushes them
                                raw.write(self._wide(data, False))
                                raw.flush()
                            left -= len(data)
                            got += len(data) * rows
                            if on_data and not wide:
                                on_data(number, data)
                            self._emit("scan", "data", got=got, total=total)
                            cancelled = self._cancel.wait(self.seconds * len(data) * rows / total)
                    if cancelled:
                        break
                if not cancelled:  # the chip's return after the last pass
                    cancelled = self._cancel.wait(self.pause)
            self._calibration_lines(out)
            if wide and average:  # as the driver: the sensor files are removed once they are averaged
                for sensor in out.glob("frame-*-sensor.raw"):
                    sensor.unlink()
            (out / "passes.json").write_text(json.dumps({"dpi": dpi, "passes": passes, **({"sensor_speed": 1, "averaged": average} if wide else {})}))
            self.state = "scanned"
            if cancelled:
                self._emit("scan", "stopped")
                raise Stopped("cancelled", cancelled=True, raw=paths[0], lines=got // size, of_lines=total // size, home=True)
            if stay:
                self._wait_at(passes[-1])
            if wide:
                self._emit("scan", "develop")
            self._emit("scan", "done")
            return {"frames": paths, "lines": got // size, "of_lines": total // size, "after": {}}
        finally:
            self._lock.release()

    def _wait_at(self, last: dict) -> None:
        """After a last pass that stays: the strip open where it stopped, as Driver's strip_open, strip_position
        (framescan.FramePasses.position, no further than a whole pass) and strip_far."""
        if not last.get("stay"):
            return
        span = round(last["lines"] * 3600 / last.get("dpi", 3600))
        at = last["first_line"] - span if last.get("reverse") else last["first_line"] + span
        self.state, self.strip_open = "away", True
        self.strip_position = min(session.pass_lines(3600), at)
        self.strip_far = self.strip_position >= session.pass_lines(3600)

    strip_open = False  # the holder waits away from the home sensor: after strip_preview, or strip_frames whose last pass stays
    strip_far = False  # it waits at the far end, where strip_preview left it
    strip_position = None  # where it waits, a line of a whole pass at 3600 dpi (None: framescan.far_end())
    far_position = None  # strip_position after strip_preview (None: framescan.far_end()); a test makes it nearer

    def strip_preview(self, out: Path, after_pass: bool = False, on_data=None) -> dict:
        """As Driver.strip_preview: the stored preview as a pass with both rows of the sensor (the data events count
        the sensor's bytes), pass.raw of 5184 pixels, and the holder stays at the far end; from the far end the
        same pass backward (`on_data` gets the far end first) and the holder is home."""
        options = ScanOptions(scan_seq.HALF, scan_seq.FLAT, 1, meter.PRESCAN_DPI, sensor_speed=1)
        if not self.strip_open:
            r = self.scan(out, options, on_data=on_data, average=True)
            self.state, self.strip_open, self.strip_far, self.strip_position = "away", True, True, self.far_position
            return {**r, "away": True, "position": framescan.far_end()}
        if not self.strip_far:
            raise Refused("the holder is not at the far end: strip_home first", "state")
        self.state, self.strip_open, self.strip_far = "scanned", False, False  # whatever happens, the holder ends at the home sensor
        stored, size = self.preview_raw, session.LINE_BYTES
        if stored:  # the stored preview with its lines turned round, as a backward pass gives them
            out.mkdir(parents=True, exist_ok=True)
            self.preview_raw = out / "backward.tmp"
            np.fromfile(stored, dtype="u1").reshape(-1, size)[::-1].tofile(self.preview_raw)
        try:
            r = self.scan(out, options, on_data=on_data, average=True)
        finally:
            if stored:
                self.preview_raw.unlink(missing_ok=True)
                self.preview_raw = stored
                raw = out / "pass.raw"
                if raw.exists():
                    np.fromfile(raw, dtype="u1").reshape(-1, size)[::-1].tofile(raw)
        return {**r, "away": False, "position": 0}

    def strip_frames(self, out: Path, passes: list, average: bool = True) -> dict:
        if not self.strip_open:
            raise Refused("no strip is open: strip_preview comes first", "state")
        self.state, self.strip_open, self.strip_far = "scanned", False, False  # a stop: the holder ends at the home sensor
        r = self.scan_frames(out, passes, dpi=max(p.get("dpi", 3600) for p in passes), sensor_speed=1, average=average)
        self._wait_at(passes[-1])  # the holder stays where the last pass stopped (framescan.FramePasses.position)
        return r

    def strip_home(self) -> dict:
        if not self.strip_open:
            raise Refused("no strip is open", "state")
        self.status()  # as Driver.strip_home: the state is read before anything is sent
        time.sleep(self.pause)
        self.state, self.strip_open, self.strip_far = "scanned", False, False
        return {"after": {}}

    HOT_COLUMN = (1234, 1)  # the simulated sensor has one hot pixel: column 1234, green

    @classmethod
    def _calibration_lines(cls, out: Path) -> None:
        """dark-lines.bin and white-lines.bin as the driver writes them (128 lines each): made-up numbers of a sensor with a
        slope of light across, the first 32 pixels unlit and one hot column."""
        rng = np.random.default_rng(7)
        dark = rng.normal(600, 40, (128, session.LINE_PIXELS, 3))
        dark[:, cls.HOT_COLUMN[0], cls.HOT_COLUMN[1]] += 250
        white = np.linspace(40000, 48000, session.LINE_PIXELS)[None, :, None] + rng.normal(0, 420, (128, session.LINE_PIXELS, 3))
        white[:, :32] = 20
        for name, a in (("dark", dark), ("white", white)):
            (out / f"{name}-lines.bin").write_bytes(a.clip(0, 65535).astype("<u2").tobytes())

    def quit(self, standby: bool = True) -> dict:
        self._enter(("scanned",), "the scanner is not as a whole scan leaves it: scan first")
        try:
            self._emit("quit", "begin")
            time.sleep(0.5)
            self.state = "ejected" if standby else "out"  # "out": awake, the next holder is loaded (Driver.eject)
            self._out_at = None if standby else time.monotonic()
            self._emit("quit", "done")
            return {"after": {}}
        finally:
            self._lock.release()

    def eject(self) -> dict:
        if self.state == "loaded":  # as the vendor's eject button: right after the load too
            self.state = "scanned"
        return self.quit(standby=False)
