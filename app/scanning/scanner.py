"""The scanner side of the film scanner application: no HTTP in here.

A Station owns one Driver (optiscan/plustek/driver.py), or a SimulatedDriver (app/scanning/simulated.py), and one
worker thread. The worker runs one job at a time and all USB access happens
on it. Which of the four scanners it is the driver says (Driver.limits, or offers of one whose holder is pushed by
hand); the page has it from snapshot(). The page polls snapshot(), strip_view() and strip_changes(), which
only return what is stored and never touch USB. A job does what its button names; prepare() makes a few steps
of it in a row (connect, start, load). Nothing else is sent to the scanner, but for three things without a button:
a holder pushed in after an eject is loaded, one that waited STRIP_WAIT_SECONDS for the next scan goes home, and
when the application closes (packaging/optiscan_app.py; not app/server.py from a checkout) the holder is brought home
and out (release). The picture of the pass under way
is app/scanning/livepicture.py's, what becomes of the files of the passes app/scanning/joins.py's.
"""

from __future__ import annotations

import errno
import json
import os
import queue
import sys
import threading
import time
import traceback
from collections import deque
from pathlib import Path

import numpy as np
import usb.core

from app.scanning import later
from app.scanning.ahead import Ahead
from app.scanning.framesjob import PLAN_SCALE, FramesJob, FramesView, put_together
from app.scanning.joins import (
    CUT_FILE,
    EXPOSURES,
    add_settings,
    carry_from_preview,
    carry_settings,
    film_base,
    frames_text,
    join_hand,
    made_at,
    model_of,
    scale_for,
    settings_for,
    station_model,
    table_level,
    whole_frames,
)
from app.scanning.livepicture import FINE, FINE_WIDTH, STRIP_WIDTH, LivePicture, film_columns, fine_step, strip_step
from app.system import desktop, jsonfile
from optiscan.core import atomic
from optiscan.film import framefind, frames, meter
from optiscan.picture import defects, fill, infrared, negative  # numpy, like the rest of the station
from optiscan.plustek import models
from optiscan.plustek.chip import moves, session
from optiscan.plustek.chip.usbio import LibusbNotFound, ProtocolError, ScannerNotFound, UsbIo
from optiscan.plustek.driver import (
    BUTTONS,
    EJECT_PRESSED,
    Busy,
    DiskFull,
    Driver,
    NotDeveloped,
    Refused,
    ScanOptions,
    Stopped,
    VendorAppRunning,
    room_problem,
)
from optiscan.plustek.model135i.driver135i import Driver135i
from optiscan.plustek.model8200i import editor8200i, of8200i
from optiscan.plustek.sequences import framescan, load as load_seq, scan as scan_seq, widescan

ROOT = Path(__file__).resolve().parents[2]
SCANS = ROOT / "local" / "scans"
PREFS_FILE = "editor.json"  # in the scans folder: the person's choices in the page (server.Handler.prefs)
# Lines per inch along the holder of an infrared pass of its own ("infrared_dpi" of the settings): the resolutions
# of a scan (the author, 2026-12-19: no others), 7200 when both rows of the sensor are written for a 135i. At 1800
# the pass takes half the time and the small faint specks are lost first (docs/protocol.md, "An infrared pass of
# its own")
INFRARED_DPIS, INFRARED_DPI = (3600, 1800), 3600
INFRARED_MODES = ("toggle", "separate")  # how a 135i takes infrared: lines in turn in one pass (the vendor's Toggle), or a pass of its own on the way back
# What the editor does on a 135i when the person has not chosen, and the ways it can: the pass of its own at 1800, which
# ran on an owner's scanner (2026-12-21). The Toggle pass is made from the command line only (optiscan/plustek/model135i/of135i.py)
INFRARED_135I = {"modes": ("separate",), "mode": "separate", "dpi": 1800}


def infrared_choice(scans: Path, model: str | None = None) -> dict:
    """The person's choice for infrared, from the settings (editor.json of the scans folder `scans`):
    {"offered": whether `model` (its name as `status` gives it) has infrared at all,
     "capture": whether an infrared picture is taken and used ("infrared"; on when not said),
     "mode": "toggle" or "separate" ("infrared_mode"; when not said "separate" for a 135i),
     "dpi": lines per inch of the pass of its own ("infrared_dpi"; when not said 1800 for a 135i),
     "modes": the ways a scan of frames on this scanner can take it, [] where there is nothing to choose: a pass of its
     own at a resolution of its own on an 8200i or 8300i}.
    A choice the person made is told as it was made, also one that is not in "modes": the scan then goes without and
    says so (Station._infrared_for). For a model without infrared (the OpticFilm 135) capture is always off. With
    `model` None only the choice is told: for a stored scan that has an infrared picture already (app/scans/dust.py).
    A scan of frames on a 135i, its preview before it and a frame of an 8200i or 8300i ask this before they plan."""
    kept = jsonfile.read(Path(scans) / PREFS_FILE)
    offered = model is None or models.has_infrared(model)
    of135i = (model or "").removesuffix(" (simulated)") == models.OF135I.name
    first = INFRARED_135I if of135i else {"modes": (), "mode": INFRARED_MODES[0], "dpi": INFRARED_DPI}
    mode, dpi = kept.get("infrared_mode"), kept.get("infrared_dpi")
    return {"offered": offered, "capture": offered and kept.get("infrared") is not False, "mode": mode if mode in INFRARED_MODES else first["mode"],
            "dpi": dpi if dpi in INFRARED_DPIS else first["dpi"], "modes": list(first["modes"])}


FILMS = ("colour", "bw", "positive")  # what the film is: a colour negative, a black and white negative, a positive (a slide, E6)


def film_said(kept: dict) -> str | None:
    """What a scan.json, or the settings of the page, says the film is (FILMS): "film", or "bw" as it was written before
    the positive film. None when it says nothing."""
    if kept.get("film") in FILMS:
        return kept["film"]
    return ("bw" if kept["bw"] else "colour") if isinstance(kept.get("bw"), bool) else None


def film_choice(scans: Path) -> str:
    """The film chosen in the Scan window for the scans to come (editor.json "film" of the scans folder `scans`). It is
    written into the scan.json of each when it is made, so that a choice made for another film later is not taken for it."""
    return film_said(jsonfile.read(Path(scans) / PREFS_FILE)) or "colour"


def infrared_wanted(scans: Path, model: str | None = None) -> dict:
    """infrared_choice for the film in the scanner: "capture" is off for black and white film too (the author, 2026-12-26).
    Its silver is as dark in infrared as dust, so the pass took its time and nothing was marked from it. The choice itself,
    which a stored scan goes by, stays as it was made."""
    choice = infrared_choice(scans, model)
    return {**choice, "capture": choice["capture"] and film_choice(scans) != "bw"}


def holder_choice(scans: Path) -> str:
    """The holder the person named in the settings (editor.json "holder" of the scans folder `scans`), one of
    framefind.CHOICES: "auto" (found in the preview: optiscan/film/framefind.py) unless it says "strip", "panorama" or
    "slides". The frames of the plan and of the cut are found with it."""
    choice = jsonfile.read(Path(scans) / PREFS_FILE).get("holder")
    return choice if choice in framefind.CHOICES else "auto"


CALIBRATION_FILE = "scanner-calibration.json"  # in SCANS: what the last calibration found; a new one replaces it
CALIBRATION_DIR = "calibration"  # in SCANS: the passes of the calibration (no pass.raw directly in it, so no scan list shows them)
STRIP_WAIT_SECONDS = 600.0  # how long the holder waits away from the home sensor after a preview or a scan for the next Scan; then it is brought home
LOAD_WAIT_SECONDS = 120.0  # how long Load waits for the holder to be pushed in
LOG_LINES = 50
DPIS = (300, 1200, 1800, 3600, 7200)  # below 3600: the fast passes of scan --dpi, in half steps, exposure 1
WIDE_DPIS = (3600, 7200)   # a pass at sensor speed 1 (lines of 10368 pixels) is made at these only
FRAME_MOST = 8             # the longest exposure of a frame's own pass that the page may ask for
WAY_OUT = "Off 10 s, on, then Eject."
# A 135i's cold start moves a holder outwards as a 135's does, but as a step of its own ("out"): where the build may not
# send it, switching off and on brings nothing out (driver135i.LEFT_INSIDE)
WAY_OUT_BY_HAND = ("This build does not bring the holder out: take it out if it stands at the slot, else have QuickScan Plus "
                   "bring it out. Then off 30 s, on, and Connect.")
STOPPABLE = ("load", "prepare", "scan", "calibrate")  # the jobs Stop ends (Station.cancel)
KEPT_PLAN_HOURS = 3  # how long before a whole scan a preview may have been made and still give its frames (Station.plan)
MORE_OUT = "Eject again, or hold Eject on the scanner: an inch a move."
BY_THE_INCH = "an inch a press. Once it stands at the slot, take it out, then press Connect."  # a 135i: its button held repeats nothing
OUT_BY_CONNECT = "Holder out. Press Connect, then push the holder in."  # where the next holder is not loaded by itself
OUT_BY_ITSELF = "Holder out. Push it in again, or the next strip: it is loaded by itself."
HOME_FIRST = "Stopping: the holder comes home first"  # a 135i's pass on its way home is not ended (Driver135i._may_stop)
ROOM = "Make room on the disk, then Scan again."
NO_TOGGLE = ("No infrared in this scan: one pass for colour and infrared (Toggle) is not made from here. "
             "Choose a separate pass in the settings.")
NO_WHITE = "No infrared in this scan: the preview was made without its light. Press Preview again for a scan with it."
OUT_MOVES = 12  # Ejects at most when the program closes (Station.release): as start.OUT_MOVES_MOST moves of an inch


def fault(e: BaseException) -> tuple:
    """(kind, text) of a failure that is none of the driver's own answers (Stopped, Refused and the like), for the page:
    "usb", the connection; "disk"; "memory"; "fault", the program itself. Before 2026-12-22 all were "USB error"."""
    if isinstance(e, usb.core.USBError):
        text = str(e.strerror or e)
        return "usb", text if text.startswith("USB error") else f"USB error: {text}"  # sequence.UsbFailed says where it was
    if isinstance(e, (LibusbNotFound, ProtocolError)):
        return "usb", f"USB error: {e}"
    if isinstance(e, OSError):
        if not e.filename and e.errno in (errno.ENODEV, errno.ENXIO, errno.EPIPE, errno.ETIMEDOUT):
            return "usb", f"USB error: {e}"
        return "disk", f"Disk error: {e.strerror or e}" + (f": {e.filename}" if e.filename else "")
    if isinstance(e, MemoryError):
        return "memory", "Not enough memory" + (f": {e}" if str(e) else "")
    return "fault", f"Program error: {type(e).__name__}" + (f": {e}" if str(e) else "")


def disk_full(e) -> bool:
    return isinstance(e, DiskFull) or isinstance(e, OSError) and e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


def room(e) -> str:
    """What to do about a failure that was a full disk, to follow what is told of it; "" for any other."""
    return f" {ROOM}" if disk_full(e) else ""


def sentence(text: str) -> str:
    """A reason of the driver's as a sentence for the person."""
    text = text.strip().rstrip(".")
    return f"{text[:1].upper()}{text[1:]}."


def notify_end(scans: Path, seconds: float, text: str) -> None:
    """The system's notification that work of `seconds` has ended, when the person switched it on (Settings › General,
    "notify" in editor.json) and it took long enough to go away from."""
    if text and seconds >= desktop.NOTIFY_AFTER and jsonfile.read(scans / PREFS_FILE).get("notify") is True:
        desktop.notify(text)


# The buttons on the scanner are driver.BUTTONS, or a by-hand driver's own `buttons`. What a press does is the page's
# business: Eject ejects, the others do what the person set for them there (Settings, Scanner buttons).
LISTEN_SECONDS = 0.2  # between two looks at the buttons while nothing else runs


def plain_name(name) -> bool:
    """Whether `name` is the name of a folder right inside the scans folder: no path, not "." or ".."."""
    return isinstance(name, str) and name not in ("", ".", "..") and Path(name).name == name


class HandPicture:
    """The picture of a colour pass of a scanner fed by hand while its lines come (editor8200i.Live), for the page: `of_rows`
    rows of `width` pixels, 300 dpi both ways, uint16 as the scanner gives them (a negative is not turned over). It is no
    strip as a 135's (app/scanning/livepicture.py): a row is a line of the scanner and lies as a column of the pass's picture, the first
    at the left of a `mirror`ed film, else at the right (openscan.Scan.flipped). It stays until the next pass begins, so that the page has a
    picture of the frame till the scan is opened. Written by the worker, read by the page: `have` grows after the rows are in."""

    def __init__(self, dpi: int, exposure, shape: tuple, mirror: bool):
        self.id, self.dpi, self.exposure, self.mirror = time.time_ns() // 10**6, dpi, exposure, mirror
        self.picture, self.have = np.zeros((*shape, 3), dtype="<u2"), 0

    def add(self, first: int, rows: np.ndarray) -> None:
        end = min(len(self.picture), first + len(rows))
        self.picture[first:end] = rows[: end - first, : self.picture.shape[1]]
        self.have = max(self.have, end)

    def about(self) -> dict:
        return {"id": self.id, "dpi": self.dpi, "exposure": self.exposure, "mirror": self.mirror,
                "rows": self.have, "of_rows": self.picture.shape[0], "width": self.picture.shape[1]}


class Station(LivePicture):
    note = None  # fn(text): a line into the program's log file (app/server.py, editor); None: there is none

    def __init__(self, make_driver=None, scans: Path = SCANS, load_seconds: float = LOAD_WAIT_SECONDS):
        """make_driver(report) -> a driver; called on the first Connect, never
        before. The default makes the real Driver, which opens USB only in
        connect()."""
        super().__init__()  # the lock, and the picture of the pass under way

        def make(report):
            driver = Driver(report=report, open_io=lambda: UsbIo.open(editor8200i.known_models()))  # an 8200i too
            driver.eject_button = True  # the Eject button of the scanner ends a pass, and the holder comes out
            return driver

        self._make = make_driver or make
        self.scans, self.load_seconds = Path(scans), load_seconds
        self._driver = None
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
        self._last_scan = None
        self._here = None  # the name of the last scan made of the film in the scanner, until the holder comes out (in_scanner)
        self._last_frames = None  # by hand: the frames the last scan holds (it grows with each frame, its folder stays)
        self._folder = None  # the folder the last job wrote (or writes) its files into
        self._scanned: dict = {}  # dpi of a scan of frames -> the numbers of the frames scanned in this strip at it (a new scan of one replaces it)
        self._strip_root = None  # the preview the frames scanned so far in this strip go back to: scans after an Eject add to them
        self._ejected = False  # after the eject: the holder pushed in again is loaded by itself, as the vendor's driver does
        self.awake, self._awake_now = None, False  # fn(bool): keeps the computer from going to sleep (desktop.Awake.keep), and what it was told last
        self.on_lines_in = None  # called with the folder of a pass when its last line is on the disk, before the holder is back
        self._steps: dict = {}  # name of a scan made in this run -> how it came from those before (later.Step), till it is opened
        self._unopened = None  # what was made last and not opened yet: {"name", "frames": film numbers, "preview"}
        self._plan = None  # (key, plan) of the preview measured last
        # the step of the driver ("start", "load", "scan", "quit", "out") between its begin and its end: what fails then
        # leaves the holder on its way (_broken)
        self._moving = None
        self._live_failed = False  # the live picture of this job failed once: said in the log, once (_live)
        self._progress = None  # fn(bytes got): where a scan without a live picture (sensor speed 1, frame by frame) is, from the driver's count
        self._previewed: dict = {}  # preview -> the last preview made frame by frame from its frames (Station._preview_base)
        self._loads, self._loaded_at = 0, 0.0  # holders loaded in this run of the program, and when the last was
        self._loaded_here = False  # a holder was loaded in this run of the program: a preview on the disk may be of other film
        self._activity = None  # what the job under way is doing now (Station._stage); None when idle
        # The strip without idle moves (Driver.strip_preview, strip_frames; docs/protocol.md, "A strip without idle moves"):
        # Preview leaves the holder at the far end and Scan goes on from there, and every Scan from where the one before
        # left it ("Every scan from where the holder stands"). False: as before, the holder home after the preview.
        self.one_way = True
        self._strip_since = None  # when a preview or a scan left the holder away from the home sensor (time.monotonic)
        # What the scanner that answered last is, kept while the connection is closed or lost: the driver is then a plain
        # Driver again, and the page still shows the controls of that scanner (_meet)
        self._key, self._by_hand, self._limits, self._offers = None, False, {}, None
        self._notes: list = []  # what the person should know of the last job, a sentence each: also in its scan.json
        self._stopping, self._stop_text = False, None  # Stop was asked for in this job; what the page is told while the pass goes on till it may end
        # A scanner whose holder is pushed by hand (an 8200i, an 8300i)
        self._shown = None  # (its folder, the picture) of the last preview of a frame fed by hand: its corrections go to the first scan after it
        self._seen = None  # (the preview, the driver's answer of the infrared pass after it), till the frame is scanned (_hand_infrared)
        self._advice = None  # the exposures the frame in the window can take (editor8200i.advise), after its preview
        self._film: dict = {}  # dpi -> the scan of this film its next frame at that dpi adds to, the one scanned into last at the end (Station.frame)
        self._picture = None  # HandPicture of the colour pass under way, or made last
        self._told_new: set = set()  # the resolutions of which the person was told that no recording has them (_first_of_its_kind)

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
            by_hand = self._by_hand
            return {"connected": self._connected, "model": model, "key": self._key, "busy": self._busy, "status": status,
                    "message": self._message, "error": self._error, "log": list(self._log), "pass": p,
                    "activity": activity, "last_scan": self._last_scan, "last_frames": self._last_frames, "holder": self._holder, "loads": self._loads, "button": dict(self._button),
                    "scanned": {str(d): list(n) for d, n in self._scanned.items()},
                    "advice": self._advice,  # by hand: of the frame previewed last, till it is scanned
                    "infrared_ready": self._seen is not None,
                    "by_hand": by_hand,  # an 8200i or 8300i: a frame at a time (Station.frame); known on while not connected
                    "limits": dict(self._limits) if self._connected else {},  # Driver.limits: what a scan of frames may ask for; {}: nothing is said
                    "offers": self._offers if by_hand else None,  # editor8200i.ByHand.offers: what a frame may be asked for
                    "hand_picture": self._picture.about() if self._picture else None,  # its rows: hand_rows
                    "notes": list(self._notes), "stopping": self._stopping and self._busy is not None,
                    "unopened": dict(self._unopened) if self._unopened else None,  # the page may be at work on another scan: it asks first
                    "inside": self._inside,  # the holder is left somewhere inside, and Eject is what comes next
                    "folder": str(self._folder) if self._folder else None, "folder_text": desktop.folder_text(self._folder) if self._folder else None}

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
        return self._submit("start", lambda: self._call("start", lambda d: d.start(), "Started."))

    def load(self) -> bool:
        def job() -> None:
            if self._call("load", lambda d: d.load(self.load_seconds), "Ready.") is not None:
                self._loaded()
        return self._submit("load", job)

    def eject(self) -> bool:
        return self._submit("eject", self._eject)

    def _drop_preview(self) -> None:
        """The holder is out: the preview and its frames are dropped (the next step is Preview again). The scanned strip
        stays: the next frames scanned add to it (_strip_root)."""
        with self._lock:
            self._plan, self._here, self._loaded_at = None, None, time.time()  # (_previewed stays: it is where the next frames add up)

    def new_strip(self) -> bool:
        """Another strip of film next: the frames, the preview and the live picture of the one before are forgotten, so
        that the next preview is a whole pass and the next scan of frames does not add to the old one. The files stay
        on the disk. False while a job runs."""
        with self._lock:
            if self._busy:
                return False
            self._plan, self._previewed, self._strip_root, self._scanned, self._loaded_at = None, {}, None, {}, time.time()
            self._rows, self._fine, self._pending, self._lines, self._back = [], [], bytearray(), 0, None
            self._only = self._here = self._unopened = None
            self._revision, self._changes = 0, {"coarse": [], "fine": []}
            self._pass, self._error, self._folder, self._raw = None, None, None, None
            self._message = ("New strip: push the holder to a frame, then Scan." if self._by_hand
                             else "New strip: Preview finds its frames.")
            self._film, self._advice, self._seen, self._shown, self._picture, self._notes = {}, None, None, None, None, []
        return True

    def works_with(self, name: str) -> bool:
        """Whether the scan folder `name` belongs to the strip under way: its preview, or a scan made of it."""
        with self._lock:
            known = {self._plan[1].get("name") if self._plan else None, self._strip_root,
                     *(Path(p).name for p in (self._last_scan, self._folder) if p)}
        return name in known or self._strip_of(name) in known - {None}

    def bring_late(self, source: Path | None) -> set:
        """What the person changed in the scan `source`, the one on screen, since later scans were made after it, into
        those (later.py). Before another scan is opened, and when the program closes. The names of the scans it went to."""
        with self._lock:
            steps = dict(self._steps)
        went = set()
        for name in steps if source is not None else ():
            try:
                if later.carry(steps, Path(source), name):
                    went.add(name)
            except Exception as e:  # the scan opens without it, and the changes are still in `source`
                self._logged(f"The last changes of {Path(source).name} were not taken over into {name}: {type(e).__name__}: {e}")
        return went

    def opened(self, name: str) -> None:
        """The scan `name` is on screen from now on: what is changed goes into it, and nothing of the ones before it any more."""
        with self._lock:
            for step in later.chain(self._steps, name):
                self._steps.pop(step.out.name, None)
            if self._unopened and self._unopened["name"] == name:
                self._unopened = None

    def in_use(self) -> set:
        """The names of the scan folders the jobs to come build on."""
        with self._lock:
            return {self._strip_root, self._here, *(Path(p).name for p in (*self._previewed.values(), self._last_scan, self._folder) if p),
                    *(self._steps), *([self._unopened["name"]] if self._unopened else [])} - {None}

    def in_scanner(self, name: str) -> bool:
        """Whether the scan folder `name` was made of the film that is in the scanner now: the preview its frames are
        planned from or a scan made of it, until the holder comes out. With a scanner fed by hand, which does not tell
        when the film is changed: the strip under way, until New strip."""
        with self._lock:
            by_hand, here = self._by_hand, {self._here, self._plan[1].get("name") if self._plan else None} - {None}
        if by_hand:
            return self.works_with(name)
        return self._strip_of(name) in {self._strip_of(n) for n in here}

    def set_scans(self, folder: Path) -> bool:
        """Another scans folder for the jobs to come. False while a job runs: a job reads the folder as it goes."""
        with self._lock:
            if self._busy:
                return False
            self.scans = folder
            self._steps, self._unopened = {}, None
            self._film = {}  # a film in progress of a scanner fed by hand lies in the old folder: the next frame starts one in the new
        return True

    def scan(self, options: dict) -> bool:
        with self._lock:
            if self._busy:
                return False
        try:
            dpi, exposure, mirror, speed, ultra, half = self._check(options)
            self._may_ask(whole=dpi != framescan.PREVIEW_DPI)
        except ValueError as e:
            self._fail("refused", str(e))
            return True
        return self._submit("scan", lambda: self._scan(dpi, exposure, mirror, speed, ultra=ultra, half=half))

    def plan(self, folder: Path) -> dict:
        """What a preview (a pass at 300 dpi in `folder`) says about the frames: for each its place in a whole pass
        at 3600 dpi, the lines a pass over it alone takes, and the longest exposure its film can take, none above what the
        scanner is asked for (optiscan/film/meter.py, by the numbers of the model that made the preview). "not_measured": the
        numbers of that model nobody measured, for which the 135's stand. Reads the file only; {"error"} when the folder
        holds no preview."""
        folder = Path(folder)
        raw = folder / "pass.raw"
        about = jsonfile.read(folder / "scan.json")
        preview_bytes = session.pass_lines(meter.PRESCAN_DPI) * session.LINE_BYTES  # a preview made by the command line has no scan.json
        # (a preview made frame by frame has the size of a preview, but its frames are not at exposure 1: no plan comes from it)
        with self._lock:
            loaded_at, holder_out, now = self._loaded_at, self._holder is False, self._plan
        if raw.exists() and loaded_at and raw.stat().st_mtime < loaded_at:  # made before the holder now inside was loaded (or taken out)
            if holder_out:
                return {"error": "Frames are measured on a preview: press Preview first."}
            # a scan made before is open: the frames are those of the strip in the scanner, once it was previewed
            strip = self.scans / now[1]["name"] / "pass.raw" if now else None
            if strip and strip.exists() and strip.stat().st_mtime >= loaded_at:
                found = self.plan(strip.parent)
                if "frames" in found:
                    return {**found, "kept": True}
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
                if kept[0][2] == holder_choice(self.scans):
                    return {**kept[1], "kept": True}
                found = self.plan(self.scans / kept[1]["name"])  # the holder was named anew in the settings
                if "frames" in found:
                    return {**found, "kept": True}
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
        holder, model = holder_choice(self.scans), model_of(folder)
        longest = self._longest(model)
        key = (str(folder), raw.stat().st_mtime_ns, holder, longest)
        with self._lock:
            if self._plan and self._plan[0] == key:
                return self._plan[1]
        level = table_level(folder)  # a 135i's preview: its own shading level (meter.channel_limits)
        data = np.fromfile(raw, dtype="<u2")
        result = meter.measure(frames.words(memoryview(data).cast("B")), white_line=folder / meter.WHITE_LINE, holder=holder, level=level, model=model)
        found = result.get("found") or {}
        marks = found.get("frames") or []
        def exposures(f: dict) -> dict:
            """What the frame's film can take (meter.frame_plan), "limits" and "sweep" held to the longest pass there is."""
            of = meter.frame_plan(f["picture_peak"], min(FRAME_MOST, longest), result["open_light"], level, well=model.profile.well)
            limits, sweep = [min(e, longest) for e in of["limits"]], [of["exposure"]]
            for e in sorted(set(limits)):
                if e >= meter.APART * sweep[-1]:
                    sweep.append(e)
            return {"advised": of["exposure"], "limits": limits, "sweep": sweep}

        # what the preview found (optiscan/film/framefind.py): the holder and the frames, for the page to say; a frame longer
        # than a window of the strip holder is planned as one pass over its lines (never run on a scanner, 2026-12-18)
        out = {"name": folder.name, "holder": {
            "label": framefind.describe(found, len(result["frames"])), "holder": found.get("holder"), "chosen": holder,
            "fallback": bool(found.get("fallback")), "holes": found.get("holes"), "notes": found.get("notes", [])},
            "longest_exposure": min(FRAME_MOST, longest), "not_measured": result.get("not_measured") or [], "frames": [
            {"number": n, "first_line": f["pass"]["first_line"], "lines": f["pass"]["lines"],
             "window": [f["lines"][0] * PLAN_SCALE, f["lines"][1] * PLAN_SCALE, *f["pixels"]],
             # where the frame lies in a pass at 3600 dpi, which comes fewer lines late than the preview (meter.to_3600): its cut there
             "cut": [meter.to_3600(f["lines"][0], meter.PRESCAN_DPI), meter.to_3600(f["lines"][1], meter.PRESCAN_DPI), *f["pixels"]],
             "pixels": list(f["pass"]["pixels"]), "seconds": round(f["pass"]["lines"] * meter.seconds_per_line(model), 1),
             # "advised": the longest exposure the frame's film takes in all three colours; "sweep": the passes
             # of the mode that gives green and blue a pass of their own
             **exposures(f),
             # a window of the strip holder without film: the page leaves it out of Scan unless the person ticks it
             **({"empty": True} if n <= len(marks) and marks[n - 1].get("empty") else {})}
            for n, f in enumerate(result["frames"], 1)]}
        with self._lock:
            self._plan = (key, out)
        return out

    def _longest(self, model) -> float:
        """The longest exposure of a pass of a frame, on the model that made the preview and on the scanner connected."""
        longest = Driver135i.longest_exposure if model is models.OF135I else Driver.longest_exposure
        with self._lock:
            return min(longest, self._limits.get("longest_exposure", longest) if self._connected else longest)

    def _may_ask(self, dpi: int | None = None, whole: bool = False) -> None:
        """ValueError, with what the person can do, where the scanner connected is not asked for such a scan (its limits):
        any strip on one fed by hand, a pass over the `whole` holder, frames at `dpi`. Asked before anything is planned."""
        with self._lock:
            limits, by_hand = (self._limits, self._by_hand) if self._connected else ({}, False)
            name = "An " + self._status["usb"]["model"].removesuffix(" (simulated)") if self._status else ""
        dpis = limits.get("dpis")
        if by_hand:
            raise ValueError(f"{name} takes no strip: push the holder to a frame, then Preview or Scan.")
        if whole and limits.get("whole_pass") is False:
            raise ValueError(f"{name} makes no pass over the whole holder: Preview, then scan the frames.")
        if dpi and dpis and dpi not in dpis:
            raise ValueError(f"{name} makes no scan at {dpi} dpi: choose {' or '.join(map(str, dpis))}.")

    def _found_spans(self) -> list | None:
        """The frames of the preview measured last, (first line, line after the last) of a pass at 3600 dpi, for
        film_rows; None before a preview. Called with the lock held."""
        return [tuple(f["cut"][:2]) for f in self._plan[1]["frames"]] if self._plan else None

    def scan_frames(self, options: dict) -> bool:
        """The scan frame by frame: `options` has "name" (the preview among the scans), "frames" (one entry per
        frame of its plan: {"exposure": a number from 1 to the plan's "longest_exposure", or 0 to leave the frame out, "colours":
        true for a pass of their own for green and blue}; "exposures", a list of numbers, is the same without
        "colours") and "mirror". With "preview" true every pass is a quick one at 300 dpi (framescan.preview_weave):
        the frames as they come out at these exposures, in a fraction of the time."""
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
            self._may_ask(None if options.get("preview") is True else 7200 if ultra else 1800 if half else frames.DPI)
            plan = self.plan(self.scans / name)
            if "error" in plan:
                raise ValueError(plan["error"])
            most = plan.get("longest_exposure", FRAME_MOST)
            real = lambda e: isinstance(e, (int, float)) and not isinstance(e, bool)
            if (not isinstance(wanted, list) or len(wanted) != len(plan["frames"])
                    or any(not isinstance(w, dict) or not real(w.get("exposure")) or not (w["exposure"] == 0 or 1 <= w["exposure"] <= most) for w in wanted)):
                raise ValueError(f"One exposure for each of the {len(plan['frames'])} frames: a number from 1 to {most}, or 0 to leave it out.")
            chosen = []
            for f, w in zip(plan["frames"], wanted):
                if w["exposure"]:
                    e = w["exposure"]
                    longer = [s for s in f["sweep"][1:] if s >= meter.APART * e] if w.get("colours") else []
                    chosen.append({**f, "exposure": e, "sweep": [e, *longer]})
            if not chosen:
                raise ValueError("No frame chosen.")
        except ValueError as e:
            self._fail("refused", str(e))
            return True
        if options.get("preview") is True:
            return self._submit("scan", lambda: self._scan_frames(chosen, mirror, True, name, plan["frames"]))
        return self._submit("scan", lambda: self._scan_frames(chosen, mirror, False, name, plan["frames"], ultra, half))

    def calibrate(self) -> bool:
        """One pass over an empty holder, then the bad columns of the sensor from its dark and white lines. A scanner that
        makes no such pass is calibrated from the lines of a scan (store_calibration)."""
        try:
            self._may_ask(whole=True)
        except ValueError as e:
            with self._lock:
                busy, by_hand = self._busy, self._by_hand
            if busy:
                return False
            self._fail("refused", str(e) if by_hand else "This scanner makes no pass over an empty holder: calibrate from an open scan instead.")
            return True
        return self._submit("calibrate", self._calibrate)

    def calibration_path(self) -> Path:
        return self.scans / CALIBRATION_FILE

    def store_calibration(self, folder: Path, source: str) -> dict:
        """Measures the dark-lines.bin and white-lines.bin of `folder` and stores the result as the calibration of the scanner
        (the file in the scans folder is replaced). ValueError when the folder has no such lines of the 5184-pixel width.
        A 135i's lines are longer (session.shape): the first 5184 pixels of each are those of a scan."""
        try:
            dark, white = (folder / "dark-lines.bin").read_bytes(), (folder / "white-lines.bin").read_bytes()
        except OSError as e:
            raise ValueError(f"no dark and white lines in {folder.name}: {e.strerror or e}") from e
        model, size = model_of(folder), session.LINE_BYTES
        # which width it is the lines say; of a number of bytes that is whole lines of both, the scanner that made them
        widths = [size, session.shape(models.OF135I).line_pixels * 6][::-1 if model is models.OF135I else 1]
        wide_line = next((w for w in widths if not (len(dark) % w or len(white) % w or len(dark) < 2 * w)), None)
        if wide_line is None:
            raise ValueError(f"the dark and white lines of {folder.name} are not lines of {session.LINE_PIXELS} pixels")
        if wide_line != size:
            dark, white = (np.frombuffer(lines, dtype=np.uint8).reshape(-1, wide_line)[:, :size].tobytes() for lines in (dark, white))
        result = defects.measure(dark, white)
        with self._lock:
            identity = dict(self._status["usb"]) if self._status else {}
        return defects.save(self.calibration_path(), result, identity, source, model=None if model is models.OF135 else model.key)

    def cancel(self, eject: bool = False) -> None:
        """Stops what runs. A pass: the chip brings the holder home and it stays inside, ready for the next Preview or
        Scan; with `eject` (the Eject button during a pass) it then comes out."""
        with self._lock:  # under the lock of _submit, so a Cancel cannot land on the next job after its reset
            if self._driver is not None and self._busy in STOPPABLE:
                self._out_after, self._stopping = bool(eject) and not self._by_hand, True
                self._driver.cancel()  # only sets an event: does not block
                if self._busy == "scan" and self._key == models.OF135I.key:
                    self._tell_stop(HOME_FIRST)

    def falls_asleep(self, seconds: float = 20.0) -> None:
        """The computer is about to sleep (desktop.on_sleep): what Stop stops is stopped, so that the scanner is not left in
        a pass nobody reads. Waits until it is over, `seconds` at the most: the system does not wait much longer. A
        pass that cannot be ended where it is (a 135i's) goes on into the sleep."""
        with self._lock:
            if self._busy not in STOPPABLE:
                return
            stopping = self._stopping  # by Stop or Eject already: an Eject keeps its way out
        self._logged("The computer goes to sleep: the scan is stopped")
        if not stopping:
            self.cancel()
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            with self._lock:  # what the program does with the files afterwards goes on when the computer is awake again
                if self._busy is None or self._activity and self._activity["stage"] == "joining":
                    return
            time.sleep(0.05)

    def _tell_stop(self, text: str) -> None:
        """What the person is told while a pass goes on although Stop was pressed: it cannot be ended where it is. Called
        with the lock held."""
        self._stop_text = text
        if self._activity and self._activity["stage"] in ("pass", "infrared"):
            self._activity = {**self._activity, "text": text}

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
            self._moving, self._live_failed, self._notes = None, False, []
            self._stopping, self._stop_text = False, None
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
                    self._broken(e)
                self._keep_awake(self._waiting())
                continue
            self._heard = False  # a button pressed during a job is dropped, as the vendor's driver drops it
            self._keep_awake(True)
            began = time.monotonic()
            try:
                try:
                    with self._motor_step():
                        fn()
                except Exception as e:  # nothing here may kill the worker
                    self._broken(e)
                with self._motor_step():
                    self._eject_if_asked()
            except Exception as e:
                self._broken(e)
            finally:
                self._keep_awake(self._waiting())
                with self._lock:
                    # a preview or a scan, and not one the person stopped (or the computer's sleep did)
                    said = ((self._error or {}).get("text") or self._message) if self._busy == "scan" and not self._stopping else ""
                    self._busy, self._activity, self._moving = None, None, None
                try:
                    notify_end(self.scans, time.monotonic() - began, said)
                except Exception as e:  # nothing here may kill the worker
                    self._logged(f"No notification: {type(e).__name__}: {e}")

    def _motor_step(self):
        """The step of the fast moves of the holder, as chosen in Settings ("motorstep": "fine" for eighth steps, else the
        vendor's half steps): read before every job, so that no job changes it on its way."""
        return moves.chosen(fine=jsonfile.read(self.scans / PREFS_FILE).get("motorstep") == "fine")

    def _waiting(self) -> bool:
        """The holder waits away from the home sensor for the next Scan, and _listen brings it home in time."""
        return self._strip_since is not None and self._strip_open() and not self._stale

    def _keep_awake(self, on: bool) -> None:
        """The computer kept from sleeping while a job runs and while the holder waits to be brought home. In the worker
        thread only (desktop.Awake); a system that refuses is told of in the log and stops no job."""
        if self.awake is None or on == self._awake_now:
            return
        self._awake_now = on  # asked once, also when it fails: this runs with every look at the buttons
        try:
            self.awake(on)
        except Exception as e:
            print(f"the computer may go to sleep: {type(e).__name__}: {e}", file=sys.stderr, flush=True)

    def _listen(self) -> None:
        """One look at the buttons of the scanner, in the worker thread between jobs: a read of the interrupt endpoint,
        nothing written. Only with the holder loaded (before that the byte 08 of a holder pushed in belongs to the
        load). The first look after a job, or after the holder went in, drops what waited from before. A press goes
        into the snapshot; the page then does what its own button does."""
        if self._waiting() and time.monotonic() - self._strip_since > STRIP_WAIT_SECONDS:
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
        by_hand = getattr(driver, "by_hand", False)
        name = (driver.buttons if by_hand else BUTTONS).get(byte)
        with self._lock:
            self._button = {"serial": self._button["serial"] + 1, "byte": byte, "name": name}
        label = (of8200i.BUTTONS.get(byte, name) if by_hand else name.capitalize()) if name else None
        self._say(f"Button: {label}." if name else f"Byte {byte:02x} from the scanner.")

    def _logged(self, text: str, kind: str | None = None) -> None:
        """A line into the log of the page and into the program's log file (`note`), an error there with its kind. Not with
        the lock held: the file may be slow."""
        with self._lock:
            self._log.append(f"{time.strftime('%H:%M:%S')} {text}")
        if self.note is not None:
            self.note(f"{kind}: {text}" if kind else text)

    def _say(self, text: str, error: dict | None = None) -> None:
        with self._lock:
            self._message = text
            if error is not None:
                self._error = error
        self._logged(text, error["kind"] if error is not None else None)

    def _fail(self, kind: str, text: str) -> None:
        self._say(text, {"kind": kind, "text": text})

    def _stage(self, stage: str, text: str, keep_clock: bool = False, **more) -> None:
        """What the job is doing now, for the page (snapshot "activity"): `stage` is one of connecting, starting, loading,
        calibrating, moving, pass, infrared (after a preview of a scanner fed by hand), returning, joining, ejecting;
        `more` has frame, frame_index, frames_total, pass_of_frame, passes_of_frame, exposure. The seconds of a stage run
        from the call that changed it."""
        now = {"stage": stage, "text": text, "frame": None, "frame_index": None, "frames_total": None, "pass_of_frame": None,
               "passes_of_frame": None, "exposure": None, **more}
        with self._lock:
            if self._stop_text and stage in ("pass", "infrared"):  # Stop was pressed and waits: that, and not how far the pass is
                now["text"] = text = self._stop_text
            if self._activity and all(self._activity.get(key) == value for key, value in now.items()):
                return
            if keep_clock and self._activity and all(self._activity.get(key) == value for key, value in now.items() if key != "text"):
                self._activity = {**self._activity, "text": text}  # only the percent in the text moved: the seconds go on
                return
            self._activity = {**now, "since": time.monotonic()}

    def _live(self, show, *args) -> None:
        """show(*args), a part of the live picture, called from inside a pass. Whatever fails in it stays here: an
        exception let into the pass stops the motor with the holder inside, for a picture that is only for looking at
        (the scan itself is in the files the driver writes). It is called again with the next data."""
        try:
            show(*args)
        except Exception as e:
            if not self._live_failed:
                self._live_failed = True
                traceback.print_exc()  # into the log file
                self._logged(f"The live picture is not complete ({type(e).__name__}: {e}); the scan goes on.")

    def _report(self, event: dict) -> None:
        step, what = event["step"], event["event"]
        if what == "data":
            with self._lock:
                if self._pass:
                    self._pass["got"] = event["got"] // self._line_bytes
            if self._progress:
                self._live(self._progress, event["got"])
            return
        if what == "begin":
            self._moving = step
        elif what in ("done", "stopped", "develop"):  # develop: the pass is over, its files are worked on
            self._moving = None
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
        said = texts.get((step, what), f"{step}: {what}")
        if event.get("text") and (step, what) in (("load", "waiting"), ("out", "begin")):
            # the driver's own words: what is to be done with the holder of a 135i depends on where it stands
            seconds = event.get("seconds")
            text = event["text"].rstrip(".") + (f" ({seconds:.0f} s)" if seconds else "")
            shown, said = ("loading" if step == "load" else "ejecting", text), f"{text}."
        if shown:
            self._stage(*shown)
        self._say(said)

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

    def _way_out(self) -> str:
        """What the person can do when the scanner is left somewhere on its way, by what its driver can do then: its own
        word for it (`way_out`: a scanner fed by hand), else the 135's, off and on and Eject."""
        driver = self._driver
        told = getattr(driver, "way_out", None)
        if isinstance(told, str):
            return told
        shut = isinstance(driver, Driver135i) and not models.step_allowed(models.OF135I, "out")
        return WAY_OUT_BY_HAND if shut else WAY_OUT

    def _hand_stopped(self, e: Stopped) -> None:
        """A pass, or the start, of a scanner fed by hand that ended early. With the carriage at home the next frame can be
        scanned at once; else its way out is told, and where that is off and on, Connect opens the scanner anew."""
        self._holder = True if e.home else None
        if e.cancelled and e.home:
            if disk_full(e.__cause__):
                self._fail("stopped", f"The disk is full: the scan stopped. {ROOM}")
            else:
                self._say("Stopped. Preview or Scan again.")
            return
        how = sentence(e.reason if e.cancelled else f"Stopped: {e.reason}")
        if e.of_lines:
            how += f" {e.lines} of {e.of_lines} lines."
        how += room(e.__cause__)
        self._stale = self._stale or not e.home and self._way_out() == editor8200i.SWITCH
        self._fail("stopped", f"{how} " + ("The carriage is home: Scan this frame again." if e.home else self._way_out()))

    def _some_steps(self) -> bool:
        """Whether this build may send the scanner connected anything at all (models.step_allowed)."""
        with self._lock:
            name = self._status["usb"]["model"].removesuffix(" (simulated)") if self._status else None
        model = next((m for m in {**models.MODELS, **models.TRIAL_MODELS}.values() if m.name == name), models.OF135)
        return any(models.step_allowed(model, step) for step in models.STEPS)

    def _problem(self, e: Exception) -> None:
        """Turns what a driver call raised into the error of the snapshot."""
        if isinstance(e, Stopped) and getattr(self._driver, "by_hand", False):
            self._hand_stopped(e)
            return
        out = self._out_after or EJECT_PRESSED in str(getattr(e, "reason", ""))  # Eject of the page or of the scanner
        if isinstance(e, Stopped) and e.cancelled and getattr(e, "home", False) and not out:
            # Stop: the holder is back at the home sensor and stays inside; the next pass starts from what a pass ended
            # early leaves (calibrate.after_pass_problem). The preview and its frames stay: the film has not moved.
            if isinstance(e.__cause__, DiskFull):  # the pass ended as a Stop does, for want of room
                self._fail("stopped", "The disk is full: the scan stopped, the holder is back inside. Make room on the disk, "
                                      "then Scan again, or Eject.")
            else:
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
                self._fail("stopped", f"Cancelled; holder not out: {str(again).rstrip('.')}. {self._way_out()}")
                self._stale = True
            else:
                self._say(f"Cancelled. {self._ejected_text()}")
                self._holder, self._inside, self._ejected = False, False, True
                self._drop_preview()
            return
        if isinstance(e, Stopped):
            why = str(e.reason).removeprefix("cancelled").lstrip("; ").rstrip(".")
            how = (f"Cancelled; {why}." if why else "Cancelled.") if e.cancelled else f"Stopped: {str(e.reason).rstrip('.')}."
            if e.of_lines:
                how += f" {e.lines} of {e.of_lines} lines."
            self._fail("stopped", f"{how}{room(e.__cause__)} {self._way_out()}")
            if getattr(e, "status", None):  # the last reads of reg 0x101 into the log only, for what went on in the chip
                self._logged("reg 0x101 last reads: " + " ".join(f"{v:02x}" for _, v in e.status[-16:]))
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
            elif e.kind == "model":  # a build that may send some steps says which one it may not
                self._fail("refused", sentence(reason) if self._some_steps() else "Reading only: scanning with this model is not supported yet.")
            elif e.kind == "disk":  # no room, or a file that cannot be written for another reason
                full = "room on the disk" in reason or disk_full(e.__cause__)
                self._fail("refused", sentence(reason) + (f" {ROOM}" if full else ""))
            elif getattr(self._driver, "by_hand", False):
                text = sentence(reason)
                if editor8200i.SWITCH in text or text == editor8200i.STARTED_ELSEWHERE:
                    self._stale, self._holder = True, None  # switched off and on, it is opened anew by the next Connect
                elif self._moving == "scan":  # not as a pass needs it: Connect brings it there, or says what can be done
                    self._holder, text = None, f"{text} Press Connect."
                self._fail("refused", text)
            else:
                self._fail("refused", f"{reason}.")
        elif isinstance(e, Busy):
            self._fail("busy", "Busy.")
        elif isinstance(e, VendorAppRunning):
            self._fail("vendor_app", f"Quit {getattr(e, 'program', 'QuickScan Plus')}.")
        elif isinstance(e, ScannerNotFound):
            asleep = f" {editor8200i.ASLEEP}" if self._key in models.BY_HAND else ""  # the scanner that answered last
            self._fail("not_found", f"Scanner not found.{asleep}")
        elif isinstance(e, NotDeveloped):  # nothing is wrong with the scanner, and where the holder waits is known
            again = "Make room on the disk, then Preview or Scan again." if disk_full(e.__cause__) else "Preview or Scan again."
            self._fail("develop", f"Read, but not put together. {fault(e.__cause__ or e)[1]}. {again}")
        else:
            self._broken(e)

    def _broken(self, e: Exception) -> None:
        """A failure that is no answer of the driver: the connection, the disk, the memory or the program itself (fault).
        In the middle of a step of the driver the sequence stopped the motor where it was, as in a Stopped without
        `home`: the holder is inside and the way out is told. So it is when the connection fails while the holder waits
        away from the home sensor: nothing remembers its place once the scanner is opened anew. A scanner fed by hand
        has no holder to bring out, only a carriage: its driver's way out is told."""
        kind, text = fault(e)
        if kind == "fault":
            traceback.print_exception(e)  # into the log file
        step, self._moving = self._moving, None
        text += f".{room(e)}"
        if getattr(self._driver, "by_hand", False):
            if step or kind == "usb":
                self._holder = None
                self._stale = self._stale or kind == "usb" or self._way_out() == editor8200i.SWITCH
                asleep = kind == "usb" and not step  # nothing was under way: more likely than a scanner that hangs
                text = f"The scanner does not answer. {editor8200i.ASLEEP} If not: {self._way_out()} ({text.rstrip('.')})" if asleep else f"{text} {self._way_out()}"
            self._fail(kind, text)
            return
        inside = step == "scan" or (kind == "usb" and self._strip_open())
        if inside:
            self._holder, self._inside = True, True
        elif step:
            self._holder = None
        if inside or step or kind == "usb":
            self._stale = True  # the handle may be dead (the scanner switched off and on): the next Connect opens it anew
        self._fail(kind, f"{text} {self._way_out()}" if inside or step else text)

    def _meet(self, driver) -> None:
        """What the scanner that has just answered is and can be asked for, for the page (snapshot): kept until another one
        answers, since the driver of a closed connection knows nothing of it. Another model starts films of its own."""
        by_hand = bool(getattr(driver, "by_hand", False))
        key = driver.key if by_hand else station_model(self).key
        limits, offers = driver.limits() if hasattr(driver, "limits") else {}, None
        if by_hand:
            offers = driver.offers()
        with self._lock:
            if self._key != key:
                self._film, self._advice, self._seen, self._shown, self._picture, self._told_new = {}, None, None, None, None, set()
            self._key, self._by_hand, self._limits, self._offers = key, by_hand, limits, offers

    def _connect(self) -> None:
        self._stage("connecting", "Connecting to the scanner")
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
        except Exception as e:
            with self._lock:
                self._connected = False
            self._problem(e)
            return
        self._meet(driver)
        # the driver of a 135i, an 8200i and an 8300i logs every step there (optiscan/plustek/model135i/driver135i.py, optiscan/plustek/model8200i/editor8200i.py)
        driver.log_dir = self.scans / f"{self._key}-logs"
        with self._lock:
            self._connected, self._status = True, status
        self._infrared_dpi()  # closing the connection took the choice from the driver: it stands before the first calibration
        self._say("Connected.")

    def _prepare(self) -> None:
        self._connect()
        with self._lock:
            driver, connected = self._driver, self._connected
        if not connected:
            return
        if self._cancelled():
            self._say("Cancelled.")
            return
        if getattr(driver, "by_hand", False):
            self._prepare_by_hand(driver)
            return
        if self._strip_open():
            self._say("Ready: the holder waits inside for the scan.")
            return
        try:
            told = driver.stage()
        except Exception as e:
            self._problem(e)
            return
        stage, knows = told["stage"], "holder" in told  # a 135i's driver tells whether it sees a holder
        if stage != "ejected":  # switched off and on, or loaded some other way: no holder is loaded by itself
            self._ejected = False
        if knows and told["holder"] is False and (self._inside or self._holder):  # taken out by hand since
            self._inside, self._holder = False, False
            self._drop_preview()
        if self._inside and knows and stage in ("cold", "started"):
            self._fail("refused", f"The holder is still inside. Press Eject: {BY_THE_INCH}")
        elif self._inside and stage != "cold_no_holder":
            self._fail("refused", "The holder is still inside after the stopped pass. "
                                  + ("Press Eject." if stage == "cold" else self._way_out()))
        elif stage == "cold_no_holder":
            self._holder, self._inside = False, False
            self._fail("refused", "No holder in the slot.")
        elif stage in ("cold", "started"):
            # switched off and on since: a holder loaded before is not loaded any more. Were it still taken for loaded when
            # the load below is refused, closing the program would move out a holder that is not in (release).
            self._holder = None
            started = self._call("start", lambda d: d.start(), "Started.") if stage == "cold" else {}
            if started is None:
                return
            if knows and started.get("beyond_home"):  # deep inside: the load refuses it, and Eject is what comes next
                self._inside = self._holder = True
            if self._call("load", lambda d: d.load(self.load_seconds), "Ready.") is not None:
                self._loaded()
        elif stage == "ejected":  # after the eject: the holder pushed in is loaded without a start
            self._load_after_eject(self.load_seconds)
        elif stage in ("loaded", "after_pass"):
            self._holder = True
            self._say("Ready.")
        else:
            self._fail("refused", "Not a state to start from. Off 10 s, on, then Connect.")

    def _prepare_by_hand(self, driver) -> None:
        """A scanner fed by hand, brought to where it is ready for a frame wherever the holder was pushed to: the driver
        does what the state it finds asks for, or says what the person can do (Driver8200i.prepare)."""
        def says(text: str) -> None:
            self._stage("starting", text)
            self._say(f"{text}.")

        self._stage("starting", "Starting the scanner")
        ready = self._hand_call("start", lambda d: d.prepare(say=says), "Ready: push the holder to a frame, then Preview or Scan.")
        self._holder = None if ready is None else True

    # ---- a scanner fed by hand (an 8200i, an 8300i): a frame at a time, wherever the holder was pushed to ----
    def frame(self, options: dict) -> bool:
        """The frame in the window. {"dpi": 600 (the preview) or one of the driver's `frame_dpis`; "exposure"; "mirror"}. The
        preview is a scan of its own; a frame is added to the scan of this film at that dpi (a new one after New strip,
        or at a dpi not scanned yet). False while a job runs.

        "exposure" is a number from 1 to the driver's longest_exposure(dpi), or "auto": the longest the frame's film takes, from
        the preview, or from a quick pass made first when there is none of this frame. "colours" true (OptiScan, up to
        3600 dpi): the frame is passed again at the longer exposures green and blue can take, and the passes are joined."""
        with self._lock:
            if self._busy:
                return False
        if problem := self._frame_problem(options):
            self._fail("refused", problem)
            return True
        dpi, exposure, mirror = options["dpi"], options.get("exposure", 1), options.get("mirror", False)
        return self._submit("scan", lambda: self._frame(dpi, exposure, mirror, options.get("colours", False)))

    def _frame_problem(self, options: dict) -> str | None:
        """Why the scanner is not asked for the frame of `options`, a sentence, or None."""
        driver, dpi, exposure, colours = self._driver, options.get("dpi"), options.get("exposure", 1), options.get("colours", False)
        if not getattr(driver, "by_hand", False):
            return ("Not connected: press Connect." if self._by_hand else
                    "This scanner takes a strip of film: Preview, then Scan these frames.")
        if isinstance(dpi, bool) or not isinstance(dpi, int):
            return f"The resolution must be one of {', '.join(map(str, (editor8200i.PREVIEW_DPI, *driver.frame_dpis)))} dpi."
        if not isinstance(colours, bool):
            return "OptiScan must be true or false."
        if not isinstance(options.get("mirror", False), bool):
            return "Film side must be true or false."
        if dpi == editor8200i.PREVIEW_DPI and (exposure != 1 or colours):
            return "The preview has exposure 1."
        if problem := driver.frame_problem(dpi, 1 if exposure == "auto" else exposure):
            return sentence(problem)
        return "OptiScan goes up to 3600 dpi." if colours and dpi > frames.DPI else None

    def _new_folder(self, base: Path | None = None) -> Path:
        """A name by the clock not taken yet in `base` (the scans folder when not said); the job makes the folder."""
        base, stamp = base or self.scans, time.strftime("%Y%m%d-%H%M%S")
        out, n = base / stamp, 1
        while out.exists():
            n += 1
            out = base / f"{stamp}-{n}"
        return out

    def _hand_call(self, step: str, fn, done: str):
        """_call for a step after which, when it fails, nobody knows where the carriage is (_broken)."""
        self._moving = step
        try:
            return self._call(step, fn, done)
        finally:
            self._moving = None

    def _hand_says(self, text: str) -> None:
        """The driver's word that a Stop has to wait (driver8200i.STOPPING), in the middle of a pass."""
        with self._lock:
            self._tell_stop(text)
        self._say(f"{text}.")

    def _hand_pass(self, dpi: int, exposure, what: str, done: str, mirror: bool = False, **more) -> dict | None:
        """One colour pass over the frame in the window, its picture shown as it comes (HandPicture): the driver's answer
        ("frame", as scanned, "black", "not_recorded"); None when it was not made. `more`: of the activity (_stage)."""
        self._stage("calibrating", "Calibrating before the pass", **more)
        picture = HandPicture(dpi, exposure, self._driver.live_shape(dpi), mirror)
        with self._lock:
            self._picture = picture

        def progress(part: float) -> None:
            self._stage("pass", f"{what}: {round(100 * part)} %", keep_clock=True, exposure=exposure, **more)

        return self._hand_call("scan", lambda d: d.frame(dpi, exposure, progress, live=lambda first, rows: self._live(picture.add, first, rows),
                                                         say=self._hand_says), done)

    def hand_rows(self, number: int = 0, since: int = 0) -> tuple:
        """(HandPicture or None, first, rows): the rows from `since` on that have come of the picture `number` (its "id"),
        and all there are of another one when that is no longer the one shown."""
        with self._lock:
            picture = self._picture
        if picture is None:
            return None, 0, np.zeros((0, 0, 3), dtype="<u2")
        have = picture.have
        first = min(max(0, since), have) if number == picture.id else 0
        return picture, first, picture.picture[first:have].copy()

    def _hand_measure(self, mirror: bool) -> dict | None:
        """The exposures the frame in the window can take, from a quick pass."""
        quick = self._hand_pass(editor8200i.PREVIEW_DPI, 1, "Measuring the exposure", "Exposure measured.", mirror)
        return None if quick is None else editor8200i.advise(quick["frame"], editor8200i.PREVIEW_DPI, 1, self._driver.of)

    def _hand_passes(self, dpi: int, exposure, colours: bool, mirror: bool) -> tuple | None:
        """The colour passes of a frame: ([(exposure, the driver's answer)], what was found of its film, what of them was not
        made after a failure or a Stop, in words, or None), or None when not even the first was made.

        The first pass tells whether the exposure advised by the preview was for this frame: the holder may have been
        pushed on since. If not, it is measured anew and the pass made again, once. The passes of OptiScan are
        those of the first pass itself."""
        auto, advice, of = exposure == "auto", self._advice, self._driver.of
        self._advice = None  # the next frame is another one
        if auto and advice is None:
            advice = self._hand_measure(mirror)
            if advice is None:
                return None
        longest = self._driver.longest_exposure(dpi)
        e = min(advice["advised"], longest) if auto else exposure

        def first_pass(e):
            return self._hand_pass(dpi, e, f"Frame at {dpi} dpi, exposure {e:g}", "Frame scanned.", mirror)

        first = first_pass(e)
        if first is None:
            return None
        found = editor8200i.advise(first["frame"], dpi, e, of)
        if auto and not editor8200i.fits(found, e, dpi, of):
            advice = self._hand_measure(mirror)
            again = first_pass(min(advice["advised"], longest)) if advice is not None else None
            if again is None:
                return [(e, first)], found, "the exposure of its own"
            e, first = min(advice["advised"], longest), again
            found = editor8200i.advise(first["frame"], dpi, e, of)
        made = [(e, first)]
        more = [s for s in found["sweep"] if s >= meter.APART * e] if colours else []
        for i, s in enumerate(more, 2):
            one = self._hand_pass(dpi, s, f"OptiScan pass {i} of {len(more) + 1} at exposure {s:g}", "Frame scanned.", mirror,
                                  pass_of_frame=i, passes_of_frame=len(more) + 1)
            if one is None:
                left = more[i - 2:]
                return made, found, f"the OptiScan pass{'es' if len(left) > 1 else ''} at {', '.join(f'{x:g}' for x in left)}"
            made.append((s, one))
        return made, found, None

    def _hand_infrared(self, after_preview: bool = False) -> dict | None:
        """The infrared pass of the frame in the window, at a resolution of its own (editor8200i.INFRARED_DPI): the driver's
        answer, or None. After a preview it has a stage of its own, by which the page knows that the preview can be opened
        meanwhile. It is not shown: the picture of the colour pass stays."""
        def stage(name: str, text: str, **more) -> None:
            self._stage("infrared" if after_preview else name, text, **more)

        stage("calibrating", "Calibrating before the infrared pass")
        return self._hand_call("scan", lambda d: d.frame(
            editor8200i.INFRARED_DPI, 1, lambda part: stage("pass", f"Infrared of the frame: {round(100 * part)} %",
                                                            keep_clock=True, exposure=1), infrared=True, say=self._hand_says), "Infrared scanned.")

    def _first_of_its_kind(self, dpi: int, texts: list) -> str:
        """The parts of a frame that are on no recording of the model (the driver's "not_recorded"), as one text for its
        entry; the first time at a resolution the person is told too (`_notes`)."""
        new = ", ".join(dict.fromkeys(text for text in texts if text))
        if new and dpi not in self._told_new:
            self._told_new.add(dpi)
            self._notes.append(f"No recording of an {self._driver.name} has this yet: {new}. Look at the picture closely.")
        return new

    def _film_base(self, name: str, block: np.ndarray, window: list) -> dict:
        """{"base": the ends of the film begun, asked of its preview `name` too (joins.film_base), kept with the film}: the
        preview is then shown as its film is. {} when no film is begun, or none shows a base."""
        with self._lock:
            film = next(reversed(self._film.values()), None)
        if film is None or not (film / "scan.json").exists():
            return {}
        kept = jsonfile.read(film / "scan.json")
        said = film_said(kept) or film_choice(self.scans)  # as openscan.Scan._film
        picture = negative.window(block, *window, editor8200i.PREVIEW_DPI)
        base = film_base(kept.get("base"), {name: picture}, said == "positive")
        if base is None:
            return {}
        jsonfile.change(film / "scan.json", base=base)
        return {"base": base}

    def _frame(self, dpi: int, exposure, mirror: bool, colours: bool = False) -> None:
        driver, preview = self._driver, dpi == editor8200i.PREVIEW_DPI
        of, said = driver.of, {}
        capture = infrared_wanted(self.scans, driver.name)["capture"]  # Settings, "Infrared capture", and the film
        lost, stopped = [], None  # what of the frame a failure or a Stop left out, and what the person was told of that
        infra, infra_from = None, "scan"
        if preview:
            self._advice = self._seen = None  # (_shown stays until the new one is there: this may be stopped)
            one = self._hand_pass(dpi, 1, "Preview of the frame", "Preview done.", mirror)
            if one is None:
                return
            frame, sweep, exposure = one["frame"], [1], 1
            self._advice, seen = editor8200i.advise(frame, dpi, 1, of), frame
            said["not_recorded"] = self._first_of_its_kind(dpi, [one["not_recorded"]])
        else:
            got = self._hand_passes(dpi, exposure, colours, mirror)
            if got is None:
                return  # not even the first pass: nothing of the frame is kept
            made, found, missing = got
            if missing:
                lost, stopped = [missing], (self._message, self._error)
            # the corrections made on the preview are for this frame when the holder has not been moved since
            corrected = self._still_shown(made[0][1]["frame"], dpi)
            if capture:
                # the infrared pass made after the preview, when the holder has not been moved since; else one more pass,
                # which is not asked for after a failure or a Stop
                if self._seen is not None and editor8200i.stands(self._seen[0], made[0][1]["frame"], dpi, of):
                    infra, infra_from = self._seen[1], "preview"
                elif not lost:
                    infra = self._hand_infrared()
                    if infra is None:
                        stopped = self._message, self._error
                if infra is None:
                    lost.append("infrared")
            exposure, sweep = made[0][0], [e for e, _ in made]
            passes = [one["frame"] for _, one in made]
            said = {"limits": found["limits"], "fill": editor8200i.fill_of(passes, sweep), "black": made[0][1]["black"],
                    "not_recorded": self._first_of_its_kind(dpi, [one["not_recorded"] for _, one in made] + ([infra["not_recorded"]] if infra else []))}
            if len(made) > 1:
                self._stage("joining", "Joining the passes")
                frame, joined = join_hand(list(zip(sweep, passes)), dpi)
                said.update(joined)
            else:
                frame = passes[0]
            del made, got, passes
            frame = editor8200i.at_one(frame, exposure, of)
            if infra is not None:
                layer, moved = editor8200i.infrared_layer(infra["frame"], frame)
                said.update(infrared_moved=list(moved), infrared_dpi=editor8200i.INFRARED_DPI, infrared_from=infra_from)
            elif capture:
                said["infrared"] = "missing"
        if not said["not_recorded"]:
            del said["not_recorded"]
        block, window = editor8200i.as_pass(frame, dpi, of)  # turned, as the editor reads a 135's pass
        if preview:
            out, count = self._new_folder(), 0
            out.mkdir(parents=True)
            self._store(out, dpi, block)
            atomic.write(out / CUT_FILE, json.dumps({"windows": [window], "how": ["whole"]}))
            jsonfile.change(out / "scan.json", dpi=dpi, exposure=1, mirror=mirror, film=film_choice(self.scans), model=driver.key, **said, **self._film_base(out.name, block, window))
        else:
            out, count = self._add_frame(dpi, block, window, None if infra is None else editor8200i.as_infrared(layer, dpi),
                                         {"exposure": exposure, "passes": sweep}, said, mirror)
            if corrected is not None:
                self._carry_hand(corrected, out)
        if not preview and hasattr(driver, "pushed"):
            driver.pushed()  # the simulation: the holder stands at the next frame
        with self._lock:
            if not preview:
                self._film.pop(dpi, None)
                self._film[dpi], self._seen, self._shown = out, None, None  # the one scanned into last at the end
            else:
                self._shown = (out, seen)
            self._folder, self._last_scan, self._last_frames = out, str(out), count
            waits = self._unopened["frames"] if self._unopened and self._unopened["name"] == out.name else []
            self._unopened = {"name": out.name, "frames": [] if preview else [*waits, count], "preview": preview}
        if preview:
            self._hand_done("Preview done: Scan this frame, or push the holder on.")
        else:
            at = f"exposure {exposure:g}" if len(sweep) == 1 else "OptiScan " + ", ".join(f"{e:g}" for e in sweep)
            if said.get("dropped"):
                at += f" ({said['dropped']} of the passes did not fit and was left out)"
            self._hand_done(f"Frame {count} scanned at {dpi} dpi, {at}: push the holder to the next frame, then Scan." if not lost else
                            f"Frame {count} is kept at {dpi} dpi, {at}, without {' and '.join(lost)}.", stopped)
        if self.on_lines_in:
            try:
                self.on_lines_in(out)
            except Exception:
                pass  # only a head start: the page opens the scan as before
        if preview and capture:
            # last, with the preview stored: the page shows it while this pass runs, and Stop here loses nothing of it
            infra = self._hand_infrared(after_preview=True)
            if infra is not None:
                self._seen = (seen, infra)
                self._hand_done("Preview and infrared done: Scan this frame, or push the holder on.")
            else:
                self._hand_done("The preview is kept, without infrared.", (self._message, self._error))

    def _still_shown(self, frame: np.ndarray, dpi: int) -> Path | None:
        """The folder of the last preview when `frame`, a colour pass at `dpi`, is of the same place of the film."""
        if self._shown is None:
            return None
        try:
            return self._shown[0] if editor8200i.stands(self._shown[1], frame, dpi, self._driver.of) else None
        except Exception as e:  # the frame is scanned: it is not lost for this
            self._logged(f"The preview was not compared with the frame: {type(e).__name__}: {e}")
            return None

    def _carry_hand(self, preview: Path, out: Path) -> None:
        """The corrections of a frame's preview to the frame just added to `out`, the last of its cut."""
        try:
            edits, turns = settings_for(out, preview)
            if "1" in edits:
                add_settings(out, {len(jsonfile.read(out / CUT_FILE)["windows"]): (edits["1"], turns.get("1"))})
        except Exception as e:
            self._logged(f"The corrections of the preview were not taken over: {type(e).__name__}: {e}")

    def _hand_done(self, text: str, stopped: tuple | None = None) -> None:
        """The last word of a frame, with the notes of it. `stopped`: (message, error) of the failure or the Stop that ended
        it early, which stay in front of it: what to do about the scanner comes first."""
        message, error = stopped or (None, None)
        if stopped:
            self._notes.append(text)
            text = f"{message} {text}"
        else:
            text = " ".join([text, *self._notes])
        self._say(text, {**error, "text": text} if error else None)

    def _store(self, out: Path, dpi: int, block: np.ndarray, infra: np.ndarray | None = None, first: int = 0) -> None:
        """`block` added to pass.raw of `out` behind its `first` lines, and its infrared `infra` to infrared.raw, which is as
        long as pass.raw once it is there (picture.infrared.stored): a frame without one is clear film in it. Both files
        are as they were when that fails."""
        ir_path, pass_path, pixels = out / infrared.FILE, out / "pass.raw", block.shape[1]
        sizes = {p: p.stat().st_size if p.exists() else None for p in (ir_path, pass_path)}
        try:
            if infra is not None or ir_path.exists():
                infra = infra if infra is not None else np.full(block.shape[:2], 65535, dtype="<u2")
                have = ir_path.stat().st_size // (pixels * 2) if ir_path.exists() else 0
                with open(ir_path, "ab") as f:
                    if have < first:
                        f.write(np.full((first - have, pixels), 65535, dtype="<u2").tobytes())
                    f.write(infra.astype("<u2").tobytes())
            with open(pass_path, "ab") as f:
                f.write(block.astype("<u2").tobytes())
        except BaseException:
            for path, size in sizes.items():  # both files back to what they were: one without the other turns the infrared off
                try:
                    if size is None:
                        path.unlink(missing_ok=True)
                    else:
                        os.truncate(path, size)
                except OSError:
                    pass
            raise
        atomic.write(out / "pass.json", json.dumps({"line_pixels": pixels, "dpi": dpi, "lines": first + len(block)}, indent=1))

    def _add_frame(self, dpi: int, block: np.ndarray, window: list, infra: np.ndarray | None, made: dict, said: dict, mirror: bool) -> tuple:
        """A frame added to the scan of this film at `dpi`, or to a new one: (its folder, the frames in it now)."""
        with self._lock:
            out = self._film.get(dpi)
        if out is None or not (out / "pass.raw").exists():
            out = self._new_folder()
            out.mkdir(parents=True)
            windows, listed, first, kept = [], [], 0, {}
        else:
            first = self._heal(out, block.shape[1])
            listed = jsonfile.read(out / "scan.json").get("frames", [])
            kept = jsonfile.read(out / CUT_FILE)
            windows = kept.get("windows")
            if not isinstance(windows, list):
                # the cut was reset (cut.json gone): the earlier frames lie where their entries say,
                # else one block of lines each (every frame of a film has the size of this one at the same dpi)
                if listed and all(isinstance(f, dict) and isinstance(f.get("window"), list) and len(f["window"]) == 4 for f in listed):
                    windows = [list(f["window"]) for f in listed]
                else:
                    each = first // max(1, len(listed))
                    windows = [[i * each + window[0], i * each + window[1], window[2], window[3]] for i in range(len(listed))]
            for f, w in zip(listed, windows if len(windows) == len(listed) else []):
                if isinstance(f, dict) and "window" not in f:
                    f["window"] = list(w)  # an entry of an older scan: the frame numbers follow the windows (app/scans/openscan.py film_numbers)
        self._store(out, dpi, block, infra, first)
        windows.append([first + window[0], first + window[1], window[2], window[3]])  # lines along, pixels across
        listed.append({"number": len(listed) + 1, **made, "window": list(windows[-1]), **said})
        # how each window came to be (openscan.Scan._ways) goes on, and that the person took a frame out
        told = {"how": [*kept["how"], "whole"]} if isinstance(kept.get("how"), list) and len(kept["how"]) == len(windows) - 1 else {}
        atomic.write(out / CUT_FILE, json.dumps({"windows": windows, **told, **({"removed": kept["removed"]} if told and kept.get("removed") else {})}))
        # what else is in the file stays: the base of the film (openscan.Scan._hand_numbers), what the film is
        film = film_said(jsonfile.read(out / "scan.json")) or film_choice(self.scans)
        jsonfile.change(out / "scan.json", dpi=dpi, exposure=made["exposure"], mirror=mirror, film=film, model=self._driver.key, frames=listed)
        return out, len(listed)

    @staticmethod
    def _heal(out: Path, pixels: int) -> int:
        """The lines of the film's pass that were written whole (pass.json says how many a finished frame left): a pass.raw
        or infrared.raw a failed frame left longer is cut back, so the next frame starts at the right line. Returns them."""
        raw, ir = out / "pass.raw", out / infrared.FILE
        first = raw.stat().st_size // (pixels * 6)
        told = jsonfile.read(out / "pass.json").get("lines")
        if isinstance(told, int) and not isinstance(told, bool) and 0 <= told < first:
            first = told
        if raw.stat().st_size > first * pixels * 6:
            os.truncate(raw, first * pixels * 6)
        if ir.exists() and ir.stat().st_size > first * pixels * 2:
            os.truncate(ir, first * pixels * 2)
        return first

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
            if not self._stale:  # else nothing more is read either: it would only hide what is told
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
        self._moving = "scan"  # the driver tells of no begin here
        try:
            if self._call("scan", lambda d: d.strip_home(), "Holder home.") is not None:
                return True
        finally:
            self._moving = None
        if self._strip_open():  # refused before anything was sent (a Cancel just before): the wait timer runs again
            self._strip_since = time.monotonic()
        return False

    def settle(self, seconds: float = 60.0) -> None:
        """Before the program closes: a holder waiting away from the home sensor is brought home (nothing else knows afterwards
        that it is there). A job that runs is stopped as the page's Stop does it (cancel: in a pass the chip brings the
        holder home, and the frames read whole are kept) and waited for, then the way home; up to `seconds` for the job
        and again up to `seconds` for the way home, not counting the time a join takes (_idle)."""
        self.cancel()  # nothing when no job runs, or one that is not stopped (the way out or home)
        if not self._idle(seconds):
            return
        if not self._strip_open() or not self._submit("home", self._strip_home):
            return
        self._idle(seconds)

    def _idle(self, within: float) -> bool:
        """Waits for the job under way: up to `within` seconds for the scanner, and for the program's own work on the
        files (stage "joining") as long as it takes: cut off, it would lose the scan. False when the time ran out."""
        end = time.monotonic() + within
        while True:
            with self._lock:
                if self._busy is None:
                    return True
                if self._activity and self._activity["stage"] == "joining":
                    end = time.monotonic() + within
            if time.monotonic() >= end:
                return False
            time.sleep(0.1)

    def release(self, seconds: float = 60.0) -> None:
        """When the program closes: what settle does (a job stopped, the holder brought home), then the holder out all
        the way, so that it is not left inside (the author, 2026-12-13). Eject as the page's button does it; from the
        state a cold start leaves each move is an inch, so it is made again while the holder is still in (up to
        start.OUT_MOVES_MOST moves). Nothing when no holder is in, when it is one that is pushed by hand, or the scanner is
        not connected."""
        self.settle(seconds)
        if self._by_hand:
            return
        for _ in range(OUT_MOVES):
            with self._lock:
                go = self._connected and not self._stale and self._holder and self._busy is None
            if not go or not self.eject() or not self._idle(seconds):
                return

    def _loaded(self) -> None:
        """After a holder load: its frames are found by a new preview, and no scan made before is of the film in it. An
        eject says so already (_drop_preview); a holder may be loaded without one, after the scanner was switched off (issue 42)."""
        with self._lock:
            self._holder, self._loaded_here, self._loads, self._ejected = True, True, self._loads + 1, False
            self._plan, self._here, self._loaded_at = None, None, time.time()

    def _load_after_eject(self, wait_seconds: float = 0.0) -> None:
        """The holder load from the state the eject leaves (Driver.load, after_eject): with `wait_seconds` 0 the insert
        byte was read already (_listen)."""
        self._stage("loading", "Loading the holder")
        if self._call("load", lambda d: d.load(wait_seconds, after_eject=True, signalled=not wait_seconds), "Ready.") is not None:
            self._loaded()

    def _eject(self) -> None:
        """The holder out. After a pass (or a load) the quit move brings it out. A scanner just switched on has
        no quit move: its cold start moves a holder an inch outwards (optiscan/plustek/sequences/start.py), which is the way out
        after a pass that stopped with the holder inside; one that was deeper than the home sensor may need the
        scanner off and on and Eject again. A driver that sees the holder (a 135i's stage() has "holder") is believed:
        nothing is sent for one that is out, and one that is deep inside comes out by an inch a press."""
        if self._stale or not self._connected:  # switched off and on since, or the program just opened: the handle is opened (anew)
            self._connect()
        with self._lock:
            driver, connected = self._driver, self._connected
        if not connected:
            return
        if self._by_hand:
            self._fail("refused", "The holder of this scanner is pushed by hand: pull it out.")
            return
        if not self._strip_home():
            return
        self._stage("ejecting", "Bringing the holder out")
        told, stage = {}, None
        if hasattr(driver, "stage"):
            try:
                told = driver.stage()
            except Exception as e:
                self._problem(e)
                return
            stage = told["stage"]
        knows, why = "holder" in told, told.get("why")
        ejected = stage == "ejected" or isinstance(why, dict) and why.get("135i") == "ejected"
        if knows and (told["holder"] is False or ejected):  # taken out by hand since, or ejected already
            self._inside, self._holder = False, False
            self._drop_preview()
            self._say(self._ejected_text(stage) if ejected else "Holder out. Connect loads it again.")
        elif stage == "cold":
            r = self._call("start", lambda d: d.start(), "Start-up move done.")
            if r is None:
                return
            if r.get("beyond_home"):
                self._inside, self._holder = True, True
                self._say("The holder was deep inside and came out by an inch. Still inside? " + (f"Eject again: {BY_THE_INCH}" if knows else MORE_OUT))
            else:
                self._inside, self._holder = False, False
                self._drop_preview()
                self._say("Holder out. Connect loads it again.")
        elif stage == "cold_no_holder":
            self._inside, self._holder = False, False
            self._fail("refused", "No holder at the slot: nothing to eject.")
        elif stage == "started":  # after the start-up move: the same move again (optiscan/plustek/sequences/start.py, OutMove)
            r = self._call("out", lambda d: d.out_move(), "Moved out.")
            if r is None:
                return
            self._inside = self._holder = bool(r["holder"])
            inches = r.get("moves", 1)
            if r["holder"]:
                self._say(f"Moved out by {inches} inch{'es' if inches > 1 else ''}. Still inside? "
                          + (f"Eject again: {BY_THE_INCH}" if knows else MORE_OUT))
            else:
                self._drop_preview()
                self._say("Holder out. Connect loads it again.")
        elif self._call("eject", lambda d: d.eject(), "Holder out.") is not None:
            # the vendor's eject: no standby, so the next holder is loaded without the scanner off and on (_listen)
            with self._lock:
                self._holder, self._inside, self._ejected = False, False, True
            self._drop_preview()
            self._say(self._ejected_text())

    def _ejected_text(self, stage: str | None = None) -> str:
        """What follows the eject: the next holder is loaded by itself, but on a 135i only where the driver, asked again,
        says that it stands so ("ejected"; a build may be without that step)."""
        if stage is None and self._key == models.OF135I.key:
            try:
                stage = self._driver.stage()["stage"]
            except Exception as e:
                self._logged(f"Status not read: {e}")
                stage = "not read"
        return OUT_BY_ITSELF if stage in (None, "ejected") else OUT_BY_CONNECT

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
        model = station_model(self)
        if one_way:
            exposure = 1
            self._infrared_dpi()  # the calibration of the preview is that of the frames after it: with the infrared light's white lines if asked
        made = made_at(model, dpi, exposure)  # the exposure the pass is made with: that of a 135i's preview is longer
        out = self._new_folder(self.scans / CALIBRATION_DIR if calibration else self.scans)
        with self._lock:
            self._folder = out  # the page shows where the files of the pass go
            k = strip_step(dpi)
            self._line_bytes = session.LINE_BYTES * (3 - speed)  # speed 1: lines of 10368 pixels
            self._rows, self._fine, self._pending, self._lines, self._back = [], [], bytearray(), 0, None
            self._only = None
            self._revision, self._changes = 0, {"coarse": [], "fine": []}
            self._pass = {"got": 0, "total": session.pass_lines(dpi), "of_rows": -(-session.pass_lines(dpi) // k),
                          "dpi": dpi, "exposure": made, "start": time.monotonic(),
                          "line_pixels": self._line_bytes // 6 if ultra or speed == 2 else frames.WIDTH,  # a normal pass is shown 5184 wide
                          "raw": speed == 2 and not calibration}
            self._raw = ({"kind": "plain", "path": out / "pass.raw", "joined": False, "whole": session.pass_lines(dpi),
                          "width": frames.WIDTH, "dpi": dpi, "mirror": mirror} if speed == 2 and not calibration else None)
            self._hist, self._hist_basis = fill.Histogram(scale_for(model, out)), "converter" if speed == 1 else "film"
            self._hist_exposure, self._columns = made, film_columns(model)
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
                              after_pass=after_pass, sensor_speed=speed, average=not ultra)

        def finish() -> None:
            with self._lock:
                if self._pass:
                    self._pass["end"] = time.monotonic()
                    if calibration or not (out / "pass.raw").exists():  # the pass of a calibration is not shown on
                        self._pass = None
            if (out / "pass.raw").exists() and not calibration:
                atomic.write(out / "scan.json", json.dumps(
                    {"dpi": dpi // 2 if halved else dpi, "exposure": made, "mirror": mirror, "film": film_choice(self.scans),
                     **({"sensor_speed": 1, "averaged": not ultra} if speed == 1 else {}), **({"halved": True} if halved else {})}, indent=1))

        whole, seen = session.pass_lines(dpi) * self._line_bytes, [0]
        halved = False  # the pass made into 1800 dpi (half): finish() says so in scan.json

        def on_data(data: bytes) -> None:
            seen[0] += len(data)
            self._live(self._on_data, data, k)
            if not calibration:  # derived: the first data is the pass, the last line in is the chip's way back
                if seen[0] < whole:
                    self._stage("pass", f"Scanning at {dpi} dpi, exposure {exposure:g}", exposure=exposure)
                else:
                    self._stage("returning", "Holder returning to the home sensor", exposure=exposure)
            # Every line is in pass.raw (the driver flushed it) while the holder is still on its way back: the
            # editor starts on the scan now. A pass at sensor speed 1 has its rows to join first.
            if seen[0] >= whole > seen[0] - len(data) and not calibration and speed == 2 and self.on_lines_in:
                try:
                    atomic.write(out / "scan.json", json.dumps({"dpi": dpi, "exposure": made, "mirror": mirror, "film": film_choice(self.scans)}, indent=1))
                    self.on_lines_in(out)
                except Exception:
                    pass  # only a head start: the scan is opened as before when the pass is over

        # derived: everything before the first data (the calibration, then the move to the pass) is shown as the calibration
        self._stage("calibrating", "Calibrating over the empty holder" if calibration else "Calibrating before the pass")
        final = {"average": not ultra} if getattr(self._driver, "writes_final", False) else {}  # the simulation writes pass.raw itself
        if one_way:
            self._progress = lambda got: self._stage("pass", "Preview at 300 dpi" + (", backward from the far end" if back else ""),
                                                     exposure=made)

            def rough(data: bytes) -> None:
                """The sensor's lines as they come (both rows, not corrected): the strip and where the pass is."""
                if back:
                    self._live(self._over, data, k)
                else:
                    self._live(self._on_data, data, k, False)

            try:
                result = self._call("scan", lambda d: d.strip_preview(out, after_pass, on_data=rough), f"Preview done: {out.name}")
            finally:
                self._progress = None
                if self._strip_open():  # it waits at the far end, whatever became of the preview: the wait is timed
                    self._strip_since = time.monotonic()
            if result is not None:  # the picture of the strip, from the pass as the rows were joined
                with self._lock:
                    had = len(self._rows), len(self._fine)
                    self._rows, self._fine, self._back = [], [], None
                    self._line_bytes, self._pending, self._lines = session.LINE_BYTES, bytearray(), 0
                    self._hist = fill.Histogram(scale_for(model, out))  # with the white line of this pass, which is on the disk now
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
                        atomic.write(out / "scan.json", json.dumps({"dpi": dpi, "exposure": made, "mirror": mirror, "film": film_choice(self.scans)}, indent=1))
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
                    atomic.remove(out / "sensor.raw", missing_ok=True)  # the two rows are in pass.raw, averaged
            except Exception as e:
                self._fail("develop", f"Rows not joined: {type(e).__name__}: {e}. "
                                      f"sensor.raw is in {out.name}; tools/passes/wide.py tries again.{room(e)}")
                result = None
        if result is not None and half:
            self._stage("joining", "Averaging the pairs of lines: half resolution")
            try:
                from optiscan.picture import wide

                wide.halve(out / "pass.raw", frames.WIDTH, session.pass_lines(dpi // 2))
                halved = True
            except Exception as e:
                self._fail("develop", f"Lines not averaged: {type(e).__name__}: {e}. pass.raw in {out.name} is the normal scan.{room(e)}")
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
                self._last_scan, self._here = str(out), out.name
                self._unopened = {"name": out.name, "frames": [], "preview": dpi == framescan.PREVIEW_DPI}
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
                if jsonfile.read(d / "scan.json").get("of") == name and (d / "pass.raw").stat().st_size == size:
                    return d
            except OSError:
                continue
        return self.scans / name if dpi == framescan.PREVIEW_DPI and width == frames.WIDTH else None

    def _infrared_dpi(self) -> int | None:
        """The lines per inch of the infrared pass of its own that a scan of frames is to make, or None: the scanner
        has no infrared light, the person switched it off or chose the other way, the film is black and white, or the
        driver makes no such pass.
        Tells the driver, so that the calibration of its next run takes the white lines of that light."""
        driver = self._driver
        if driver is None or not hasattr(driver, "infrared_separate"):
            return None
        choice = infrared_wanted(self.scans, self.snapshot().get("model") or "")
        wanted = choice["capture"] and choice["mode"] == "separate"
        driver.infrared_separate = wanted
        return choice["dpi"] if wanted else None

    def _infrared_for(self, strip: bool) -> tuple:
        """(the lines per inch of the infrared pass of a scan of frames to come, or None; why there is none although the
        person has infrared capture on and the film is not black and white, a sentence, or None). `strip`: the scan goes on in the run a preview opened, which
        has infrared only when its calibration took the white lines of that light."""
        dpi, driver = self._infrared_dpi(), self._driver
        if dpi:
            return (dpi, None) if not strip or getattr(driver, "strip_infrared", False) else (None, NO_WHITE)
        asked = hasattr(driver, "infrared_separate") and infrared_wanted(self.scans, self.snapshot().get("model") or "")["capture"]
        return None, NO_TOGGLE if asked else None

    def _strip_of(self, name: str) -> str:
        """The preview a scan of frames goes back to: `name`, or the preview its frames were previewed from (scan.json
        "of"), so that every pass made from the frames of one holder adds up whichever of them is open."""
        seen = set()
        while name and name not in seen:
            seen.add(name)
            up = jsonfile.read(self.scans / name / "scan.json").get("of")
            if not plain_name(up):
                break
            name = up
        return name

    def _scan_frames(self, chosen: list, mirror: bool, preview: bool = False, name: str = "", every: list = (), ultra: bool = False,
                     half: bool = False) -> None:
        """Every frame of `chosen` by passes of its own (Driver.scan_frames, or strip_frames from where the holder
        waits), one per exposure of its "sweep", from where the holder stands, at 3600 dpi back and forth run by run
        (framescan.from_where, ultra_weave, preview_weave); the passes of a frame joined into one (optiscan/picture/merge.py: every colour takes the light of every pass
        that does not cut it off); then the frames put together as one pass.raw, each at its lines of a whole
        pass and nothing in between, with the windows of the plan as its cut: the scan opens like any other.

        A scan at 3600 dpi reads both rows of the sensor (sensor speed 1) and averages them into lines of 5184 pixels; `ultra`
        keeps them as lines of 10368 (one pass per frame: the join of several passes is made for 5184). A preview (300 dpi)
        reads one row. The frames add up on the last scan of frames of the same film of the same width only. `half`: the
        normal scan, its frames made into 1800 dpi after the join (wide.halve: the pairs of lines averaged); they add up on
        the last half resolution scan of the film only.

        What the scan is: app/scanning/framesjob.py."""
        out = self._new_folder()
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
        # 2026-12-13; before, the holder came home between frames apart and after every scan). Ultra
        # resolution the same way with passes at 7200 dpi, every one forward, the holder going back by crossings at 300
        # dpi (framescan.ultra_weave; from the home sensor a run of 7200 that ends there). A preview of the frames goes
        # on from where the holder stands (framescan.preview_weave: forward first past the last frame when one lies
        # beyond it, then backward) and stays too.
        strip = self._strip_open()
        if ultra and strip and self._limits.get("ultra_from_home"):
            # A 135i: the strip left open by its preview is calibrated for one row of the sensor, and frames at 7200 are
            # a run of their own from the home sensor (Driver135i.scan_frames): the holder comes home first.
            if not self._strip_home():
                return
            strip = False
        position = getattr(self._driver, "strip_position", None) or framescan.far_end()
        if not strip and not self._strip_home():
            return
        job = FramesJob(out, chosen, list(every), mirror, preview, ultra, half, strip, name)
        # A 135i: after the exposures of a run of frames one pass more over each by the infrared light alone, at the
        # lines along the person chose (framescan.from_where); its lines become infrared.raw beside pass.raw. Only
        # where the run has the white lines of that light: a run opened by a preview made before the setting was
        # switched on has none, and the frames are scanned without, which the person is told.
        infra, without = self._infrared_for(strip) if not (preview or ultra) else (None, None)
        if without:
            job.notes.append(without)
        try:
            job.plan(position, infra, getattr(self._driver, "strip_passes", []),
                     forward=jsonfile.read(self.scans / PREFS_FILE).get("passorder") == "forward")
        except ValueError as e:  # nothing sent: a holder waiting stays waiting, and goes home in time
            self._fail("refused", f"Frames not scanned: {e}.")
            return
        self._strip_since = None
        # the pass before of the same strip at the same dpi, and its lines for the rows between the frames: the frames
        # scanned now are laid over it, the others stay as they are there (a strip rescanned frame by frame adds up)
        name = self._strip_of(name) if name else name
        with self._lock:
            root = self._strip_root
        if name and not preview and root and root != name and (self.scans / root).is_dir():
            name = root  # a new preview of the same film (after an Eject): the frames add to the strip scanned so far
        job.name = name
        job.lay_over(self._preview_base(name, job.out_dpi, job.width) if name else None)
        if problem := self._no_room(job):
            if strip:
                self._strip_since = time.monotonic()  # nothing sent: the holder waits on
            self._fail("refused", f"{sentence(problem)} {ROOM}")
            return
        result = self._run_frames(job)
        job.notes += (result or {}).get("notes") or []  # what the driver made otherwise than it was asked
        self._notes = list(job.notes)
        waits = self._strip_open()  # the holder stays where the last pass stopped (or nothing was sent) and waits there
        if waits:
            self._strip_since = time.monotonic()
        short = None
        if result is None and not preview:
            result, short = self._keep_whole(job)
        self._frames_done(job, result is not None and self._put_together(job), short, waits)

    def _no_room(self, job: FramesJob) -> str | None:
        """Why the frames could not be put together for want of room, or None. The driver asks for the room of the passes itself;
        where the scan they are laid over is not cloned (joins.copy) a whole pass more is written beside them, and that
        is asked before the scanner moves and not found out after the scan."""
        if job.kept is None or sys.platform == "darwin":
            return None
        passes = sum(p["lines"] for p in job.passes) * (widescan.LINE_BYTES if job.speed == 1 else session.LINE_BYTES)
        return room_problem(self.scans, passes + job.out_whole * job.width * 6)

    def _run_frames(self, job: FramesJob) -> dict | None:
        """The passes of the job, shown as they come: the driver's result, None when it did not get to its end."""
        view = FramesView(self, job)
        view.open()
        after_pass = False
        try:
            after_pass = self._driver is not None and self._connected and self._driver.stage()["stage"] == "after_pass"
        except Exception:
            pass  # the scan's own check says what is wrong
        # derived: everything before the first data (the calibration and the move to the first frame) is shown as the calibration
        self._stage("calibrating", "Calibrating before the first frame")
        done = f"Frames {'previewed' if job.preview else 'scanned'}: {job.out.name}"
        self._progress = view.progress if job.speed == 1 else None
        result, driver = None, self._driver
        if self._joins_ahead(job):
            job.ahead = driver.ahead = Ahead(job, self.scans)
        try:
            if job.strip:
                result = self._call("scan", lambda d: d.strip_frames(job.out, job.passes, average=not job.ultra), done)
                return result
            more = {"dpi": job.dpi} if job.preview else {"sensor_speed": 1, "average": not job.ultra, **({"dpi": job.dpi} if job.dpi != frames.DPI else {}),
                                                         **({"stay": True} if job.opens else {})}
            result = self._call("scan", lambda d: d.scan_frames(job.out, job.passes, after_pass=after_pass,
                                                                on_data=lambda number, data: self._live(view.on_data, number, data), **more), done)
            return result
        finally:
            self._progress = None
            if job.ahead:
                driver.ahead = None
                if job.ahead.problem:  # the frames it did not make are made now, as without it
                    self._logged(f"Frames were not joined during the scan: {job.ahead.problem}")
                if result is None:
                    job.ahead.drop()
                    job.ahead = None
            view.close()

    def _joins_ahead(self, job: FramesJob) -> bool:
        """Whether the frames of `job` are made while the next ones are read (app/scanning/ahead.py): the normal scan at 3600 dpi
        with colour alone, by a driver that can, once the person switched it on in the settings."""
        return (job.speed == 1 and not job.ultra and not job.preview and not any(p.get("infrared") for p in job.passes)
                and getattr(self._driver, "joins_ahead", False) and jsonfile.read(self.scans / PREFS_FILE).get("joinahead") is True)

    def _keep_whole(self, job: FramesJob) -> tuple:
        """A chain cut short (Stop, Eject, a failure) after _problem has dealt with the holder: the frames all of whose
        passes were read whole are put together as if only they had been asked for, the others are dropped
        (whole_frames). Returns (what stands for the driver's result, None when no frame is kept; what the page was told
        of the stop with the film numbers kept and not scanned, None when nothing was lost)."""
        self._stage("joining", "Keeping the frames read whole")
        with self._lock:
            told, lines_in = (self._message, self._error), None
            if self._raw is not None and self._raw["out"] == job.out:
                lines_in = self._raw["got"]
                self._raw["got"] = [0] * len(job.passes)  # the files of the passes are renumbered: no crop reads them now
        try:
            less = whole_frames(job.out, job.passes, job.chosen)
            if less is None and lines_in is not None:  # nothing kept, no file touched: the crops read on as after any stop
                with self._lock:
                    if self._raw is not None and self._raw["out"] == job.out:
                        self._raw["got"] = lines_in
        except Exception as e:
            less = None
            self._logged(f"The frames read whole were not kept: {type(e).__name__}: {e}{room(e)}")
        if less is None:
            return None, None
        asked, short = [f["number"] for f in job.chosen], None
        job.passes, job.chosen = less
        kept = [f["number"] for f in job.chosen]
        lost = [n for n in asked if n not in kept]
        with self._lock:
            if told[1] and told[1]["kind"] == "develop" and not lost:
                self._error = None  # every pass was read, their rows were not joined the first time and are now: a scan like any other
            else:
                short = (told, kept, lost)
            if self._raw is not None and self._raw["out"] == job.out:
                self._raw["passes"], self._raw["got"] = job.passes, [0] * len(job.passes)
        return {}, short

    def _put_together(self, job: FramesJob) -> bool:
        """The passes of the job made into its pass.raw and scan.json, and the live picture into theirs; False when it failed."""
        self._say("Putting the frames together...")
        self._stage("joining", "Putting the frames together")
        out, name, laid_over = job.out, job.name, job.kept is not None
        # before the scan before is read: what the person changes in it from here on is brought after (bring_late)
        base = job.base if laid_over else None
        stamps = {p: later.stamp(p) for p in {base, *self._previews_of(job)} - {None}}
        try:
            made = put_together(job, self.scans)
            if job.speed == 2 and laid_over:
                with self._lock:
                    job.fill_up(self._rows, self._fine)
            if job.half:  # the strip's rows as many as at 3600 dpi, from half the lines
                with self._lock:
                    if self._pass:
                        self._pass["dpi"] = job.out_dpi
                self._strip_from(out / "pass.raw", job.out_whole, job.width, max(1, job.k // 2), max(1, job.kf // 2),
                                 [{**p, "at_line": p["at_line"] // 2, "lines": p["lines"] // 2} for p in job.passes])
            elif job.speed == 1:  # nothing came live: the strip is made from the pass now (the frames left out as they were)
                self._strip_from(out / "pass.raw", job.whole, job.width, job.k, job.kf, job.passes)
            atomic.write(out / "scan.json", json.dumps({**made["about"], "film": film_choice(self.scans), **({"notes": job.notes} if job.notes else {}),
                                                          **({"took": {base.name: max(stamps[base])}} if base else {}), "frames": made["frames"]}, indent=1))
            numbers = [f["number"] for f in made["frames"]]
            with self._lock:  # from here on the folder is whole, and the next frames may be laid over it
                if name and (laid_over or not job.preview):
                    self._previewed[(name, job.out_dpi, job.width)] = out
                if not job.preview:
                    if name:
                        self._strip_root = name
                    self._scanned[job.out_dpi] = sorted(numbers)
            if laid_over and not job.preview:  # the settings of the frames scanned before follow them to the new folder
                carry_settings(job.base, out, made["was"], numbers, made["again"])
            step = later.Step(out, base, made["was"], numbers, set(made["again"]), self._previews_of(job), self._spans(job),
                              set(numbers) - (set() if job.preview else set(made["was"])), job.preview, stamps)
            self._carry_preview(step)
            with self._lock:
                self._steps[out.name] = step
                if self._raw is not None and self._raw["out"] == out:
                    self._raw["joined"] = True  # the frame files are gone: the lines are in pass.raw
                    if self._pass:
                        self._pass["raw"] = True
                    self._raw["dpi"], self._raw["whole"] = job.out_dpi, job.out_whole
        except Exception as e:
            self._fail("develop", f"Frames not put together: {type(e).__name__}: {e}. What was read is kept in {out.name}.{room(e)}")
            return False
        return True

    def _previews_of(self, job: FramesJob) -> list:
        """The previews whose corrections go to the frames that are new to the scan of `job`, the one asked first in front."""
        if job.preview:
            return [job.base] if job.kept is not None else []
        if not job.plan_name:
            return []
        # the frames previewed one by one, if they were, then the preview they were found on
        return list(dict.fromkeys(p for p in (self._preview_base(self._strip_of(job.plan_name)), self.scans / job.plan_name) if p))

    @staticmethod
    def _spans(job: FramesJob) -> dict:
        return {f["number"]: (f["window"][0] // PLAN_SCALE, -(-f["window"][1] // PLAN_SCALE)) for f in job.every}

    def _carry_preview(self, step: later.Step) -> None:
        """The corrections made on the preview into the scan made of it, for the frames that are new to the scan (one
        scanned before keeps those of the scan). A preview of the frames takes those of the preview it is laid over. The
        scan is whole without them: a failure is told in the log only."""
        try:
            carry_from_preview(step.previews, step.spans, step.out, step.now, step.fresh)
        except Exception as e:
            self._logged(f"The corrections of the preview were not taken over: {type(e).__name__}: {e}")

    def _frames_done(self, job: FramesJob, made: bool, short: tuple | None, waits: bool) -> None:
        """What the page is told at the end of the job. `made`: its pass.raw is there; `short`: of _keep_whole."""
        more = None
        with self._lock:
            if self._pass:
                self._pass["end"] = time.monotonic()
            if not made:
                self._pass = None
                return
            self._last_scan, self._here = str(job.out), job.out.name
            waits, new = self._unopened, {f["number"] for f in job.chosen}
            if waits and job.kept is not None and waits["name"] == job.base.name:  # the page has not shown those either
                new |= set(waits["frames"])
            self._unopened = {"name": job.out.name, "frames": sorted(new), "preview": job.preview}
            if short is not None:  # what the stop said stays, with what became of the frames
                (message, error), kept, lost = short
                more = " ".join([f"{frames_text(kept)} kept" + (f", {frames_text(lost, False)} not scanned." if lost else "."), *job.notes])
                self._message = f"{message} {more}"
                if error is not None:
                    self._error = {**error, "text": f"{error['text']} {more}"}
            else:
                laid_over = job.kept is not None
                if job.half:
                    self._message = "Scan done: half resolution (1800 dpi), " + (
                        "added to the earlier half resolution scan of this film." if laid_over else "a new half resolution scan of the strip.")
                elif job.ultra:
                    self._message = "Scan done: ultra resolution, " + (
                        "added to the earlier ultra scan of this film." if laid_over else
                        "a new ultra scan of the strip (no earlier ultra frames of this film to add to).")
                else:
                    self._message = "Scan done."
                if waits:
                    self._message += " The holder waits where it stopped for the next scan."
                self._message = " ".join([self._message, *job.notes])
        for line in [more] if more else job.notes:
            self._logged(line)
