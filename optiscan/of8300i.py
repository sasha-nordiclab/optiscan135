"""The Plustek OpticFilm 8300i (USB 07b3:181f), scanned through pyopticfilm and handed to OptiScan's editor.

Nothing of this package's own driver is ever sent to an 8300i. That driver (optiscan/driver.py and the sequences
under it) replays what Plustek's driver sends to an OpticFilm 135, a scanner that draws the film holder past a fixed
sensor with its own motor. The 8300i is another machine: the holder is pushed from frame to frame by hand and a
carriage moves inside, with other motor tables, sensor timing and calibration. pyopticfilm
(https://github.com/jboneng/pyopticfilm) drives it; its authors wrote it from USB recordings of SilverFast and list
the 8300i SE as hardware tested. pyopticfilm is not part of OptiScan: it is installed beside it (`pip install
pyopticfilm`), under its own licence (GPL-3.0-or-later), and imported only when an 8300i is used.

What this module adds:

- `Driver`: the 8300i for the editor's Station (app/scanner.py): connect (pyopticfilm's warm-up: the chip set up,
  the carriage home, the lamp on), one frame scanned where the holder stands, cancel.
- `add_frame`: a frame from pyopticfilm written into a strip folder that the editor opens (app/server.py). The frames
  of one strip of film are scanned one after another, the holder pushed on by hand between them, and gathered in one
  folder, so that the editor measures the film's colour over all of them, as it does with a strip of the 135.
- `check`, `scan_kwargs`: the options of a frame and what pyopticfilm is asked for.

How a frame is written so that the editor reads it as it reads a pass of the 135 (docs/opticfilm-8300i.md):

- pyopticfilm gives rows x columns x 3, linear 16-bit, colours on the same row, the sensor's shading already taken
  out. Rows follow the carriage (the frame's short side), columns the sensor (its long side).
- A pass of the 135 is lines (along the motion) of pixels (across the sensor), little-endian 16-bit red, green and
  blue, with red and green lagging behind blue (frames.SHIFT). So rows become lines and columns pixels, and the lag
  is put back for the editor to take out again. Below 3600 dpi each pixel is written 3600 // dpi times: the editor
  takes a line of the 135 to hold 3600 pixels an inch and averages them back (frames.picture_steps).
- pass.json says "source": frames.FOREIGN, the resolution and the window of every frame; the editor takes these
  instead of looking for the windows of the 135's holder (frames.declared).
- The long side of the frame lies across the lines, so every frame starts turned a quarter (edit.json, rotation 90)
  and the scan mirrored (scan.json): the editor then shows the frame as pyopticfilm gives it, which is how
  SilverFast shows it. The Emulsion choice of the page turns it over as for the 135.
- infrared.raw beside pass.raw holds the infrared planes (one linear 16-bit value a pixel, the lines and width of
  pass.raw, each frame's plane on the lines of its window), the layout optiscan/picture/infrared.py reads.

Written and tried against pyopticfilm's simulated 8300i SE (Scanner.open_fake, tests/test_of8300i.py); not yet run on
a real 8300i with this program.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import NamedTuple

from . import frames

VENDOR_ID, PRODUCT_ID = 0x07B3, 0x181F
NAME = "OpticFilm 8300i"
INSTALL = "pip install pyopticfilm libusb-package"
WRITTEN_FOR = "1.3.12"  # the pyopticfilm this was written and tried against

DPIS = (7200, 3600, 2400, 1800, 1200)  # what the page and the command offer; pyopticfilm has more
EXPOSURES = ("single", "adaptive", "fixed")  # one pass; a short and a long pass merged, the long one metered or 4x
MOST_PASSES = 4  # repeats of each exposure, aligned and stacked by pyopticfilm (it allows up to 9)
GAP_LINES = 64  # lines of nothing between two frames of a strip at 3600 dpi, scaled with the dpi: the holder between them
ROTATION = 90  # the turn every frame starts with, so that its long side lies across the screen
STRIP_SUFFIX = "-8300i"  # the end of the name of a strip folder
PASS, SIDE, INFRARED = "pass.raw", "pass.json", "infrared.raw"
APPS = {"silverfast": "SilverFast", "vuescan": "VueScan", "quickscan": "QuickScan Plus"}  # programs that would hold the scanner


class Missing(Exception):
    """pyopticfilm is not installed."""


class OtherApp(Exception):
    """Another scanning program is running and would hold the scanner."""


class Busy(Exception):
    """Another call of this Driver is running."""


EDIT_LOCK = threading.RLock()  # edit.json and cut.json of a strip have two writers: a frame added here and the editor's windows


class Options(NamedTuple):
    dpi: int = 3600
    exposure: str = "single"
    passes: int = 1
    infrared: bool = False


def check(options: dict) -> Options:
    """The options of a frame from the page or the command line, with the defaults for what is missing; ValueError says
    what is wrong."""
    if not isinstance(options, dict):
        raise ValueError("The options must be an object.")
    dpi, exposure = options.get("dpi", 3600), options.get("exposure", "single")
    passes, infrared = options.get("passes", 1), options.get("infrared", False)
    if isinstance(dpi, bool) or not isinstance(dpi, int) or dpi not in DPIS:
        raise ValueError(f"The resolution must be one of {', '.join(map(str, DPIS))} dpi.")
    if exposure not in EXPOSURES:
        raise ValueError(f"The exposure must be one of {', '.join(EXPOSURES)}.")
    if isinstance(passes, bool) or not isinstance(passes, int) or not 1 <= passes <= MOST_PASSES:
        raise ValueError(f"The passes must be a whole number from 1 to {MOST_PASSES}.")
    if not isinstance(infrared, bool):
        raise ValueError("Infrared must be true or false.")
    if infrared and passes > 1:  # pyopticfilm 1.3.12 refuses it: each repeat is a motor cycle and stacked infrared is not tried
        raise ValueError("Infrared goes with one pass: pyopticfilm does not repeat the infrared pass yet. "
                         "Choose 1 pass, or leave infrared out.")
    return Options(dpi, exposure, passes, infrared)


def scan_kwargs(o: Options) -> dict:
    """The keyword arguments of pyopticfilm's Scanner.scan for these options: a colour scan of the whole window."""
    kwargs = {"resolution": o.dpi, "mode": "color", "infrared": o.infrared, "n_passes": o.passes}
    if o.exposure != "single":
        kwargs.update(multi_exposure=True, me_long_mode=o.exposure)
    return kwargs


def describe(o: Options) -> str:
    """The options in a few words, for the messages."""
    parts = [f"{o.dpi} dpi", {"single": "one exposure", "adaptive": "multi-exposure", "fixed": "multi-exposure 4x"}[o.exposure]]
    if o.passes > 1:
        parts.append(f"{o.passes} passes")
    if o.infrared:
        parts.append("infrared")
    return ", ".join(parts)


def pyopticfilm():
    """The pyopticfilm module; Missing, with how to install it, when it is not there."""
    try:
        import pyopticfilm as module
    except ImportError as e:
        raise Missing(f"The {NAME} is scanned through pyopticfilm, which is not installed. Install it: {INSTALL}") from e
    return module


def available() -> bool:
    try:
        pyopticfilm()
    except Missing:
        return False
    return True


def other_app_running() -> str | None:
    """The name of a scanning program that runs (it would hold the scanner), or None. When the list of processes cannot
    be read, None: pyopticfilm then says so itself when it cannot claim the scanner."""
    try:
        out = subprocess.run(["ps", "-axo", "comm="], capture_output=True, text=True, check=True, timeout=10).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    for line in out.splitlines():
        for key, name in APPS.items():
            if key in line.lower():  # the process by its own name too, so that a helper left running can be found and quit
                return name if Path(line.strip()).name.lower() == key else f"{name} ({Path(line.strip()).name})"
    return None


def open_scanner(calib_cache: Path | None = None):
    """pyopticfilm's Scanner on the one 8300i on USB. ScannerNotFound when there is none or more than one."""
    from .usbio import ScannerNotFound

    module = pyopticfilm()
    from pyopticfilm.usb.device import find_devices

    found = [d for d in find_devices() if d.product_id == PRODUCT_ID]
    if not found:
        raise ScannerNotFound(f"no {NAME} on USB ({VENDOR_ID:04x}:{PRODUCT_ID:04x}; switched off or unplugged)")
    if len(found) > 1:
        raise ScannerNotFound(f"more than one {NAME} on USB: leave one plugged in")
    kwargs = {"calib_cache": calib_cache} if calib_cache is not None else {}
    return module.Scanner.open(found[0].device_id, **kwargs)


def version() -> str:
    try:
        return str(pyopticfilm().__version__)
    except (Missing, AttributeError):
        return ""


class Driver:
    """The 8300i for app/scanner.py's Station, in the shape of optiscan/driver.py's Driver where the Station needs it:
    connect, status, close, cancel. One frame is scanned by `scan`. Every call that reaches the scanner is
    pyopticfilm's own; nothing of this package's 135 sequences is sent.

    `open_scanner` makes pyopticfilm's Scanner (tests pass one on its simulated 8300i); `app_running` names a program
    that holds the scanner."""

    kind = "8300i"

    def __init__(self, report=None, open_scanner=open_scanner, app_running=other_app_running):
        self._report = report
        self._open, self._app_running = open_scanner, app_running
        self.scanner = None
        self._cancel = threading.Event()
        self._lock = threading.Lock()

    def _emit(self, step: str, event: str, **more) -> None:
        if self._report:
            self._report({"step": step, "event": event, **more})

    @property
    def model(self) -> str:
        """The name pyopticfilm gives the scanner ("OpticFilm 8300i SE"), else NAME."""
        return str(getattr(getattr(self.scanner, "model", None), "model", "") or NAME)

    def connect(self) -> dict:
        """Opens the scanner and warms it up (pyopticfilm: the chip set up, the carriage home, the lamp on), once; then
        the status. OtherApp when SilverFast or another scanning program runs; pyopticfilm's errors as they are."""
        if self.scanner is None:
            app = self._app_running()
            if app:
                raise OtherApp(f"{app} is running: quit it first (only one program can use the scanner)")
            scanner = self._open()
            try:
                product = getattr(getattr(scanner, "model", None), "usb_product_id", PRODUCT_ID)
                if product != PRODUCT_ID:
                    raise RuntimeError(f"pyopticfilm opened a scanner {VENDOR_ID:04x}:{product:04x}, not an {NAME}")
                self._emit("start", "begin")
                scanner.warmup()
            except BaseException:
                scanner.close()
                raise
            self.scanner = scanner
        return self.status()

    def status(self) -> dict:
        if self.scanner is None:
            raise RuntimeError("not connected")
        s = self.scanner.status()
        return {
            "usb": {"id": f"{VENDOR_ID:04x}:{PRODUCT_ID:04x}", "model": self.model, "driver": f"pyopticfilm {version()}".strip()},
            "decoded": {"at_home": bool(s.is_at_home), "lamp_on": bool(s.is_lamp_on), "motor": bool(s.is_motor_enabled)},
        }

    def scan(self, options: Options, progress=None):
        """One frame where the holder stands, with `options` (check). pyopticfilm calibrates, scans and gives its
        ScanImage; `progress` is called with the share done. pyopticfilm's ScanCancelled after cancel()."""
        if self.scanner is None:
            raise RuntimeError("not connected")
        if not self._lock.acquire(blocking=False):
            raise Busy("another call is running")
        try:
            return self.scanner.scan(progress=progress, cancel=self._cancel, **scan_kwargs(options))
        finally:
            self._lock.release()

    def close(self) -> None:
        """The lamp off and the scanner let go (pyopticfilm's close)."""
        scanner, self.scanner = self.scanner, None
        if scanner is not None:
            scanner.close()

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def reset_cancel(self) -> None:
        self._cancel.clear()


# ---- the strip on the disk ----

def repeat(dpi: int) -> int:
    """How many times each pixel of a frame is written across: the editor takes 3600 pixels an inch across a line
    below 3600 dpi and averages that many back into one (frames.picture_steps)."""
    return max(1, frames.DPI // dpi)


def gap(dpi: int) -> int:
    return max(8, GAP_LINES * dpi // frames.DPI)


def room_needed(o: Options) -> int:
    """Bytes on the disk that one more frame can take: 1.1 x 1.5 inches, its infrared plane too."""
    return int(1.1 * o.dpi) * line_pixels(int(1.5 * o.dpi), o.dpi) * (8 if o.infrared else 6)


def line_pixels(columns: int, dpi: int) -> int:
    """Pixels in a line of pass.raw for a frame of `columns` columns: each written repeat(dpi) times, and above 3600 dpi
    at least frames.WIDTH times dpi // 3600, which is how the editor knows a line holds 7200 pixels an inch (a wide
    pass, frames.pass_width); the pixels added at the end lie outside the frame's window."""
    least = frames.WIDTH * (dpi // frames.DPI) if dpi > frames.DPI else 0
    return max(columns * repeat(dpi), least)


def encoded(rgb, dpi: int, block: int = 512):
    """The lines of pass.raw for one frame (rows x columns x 3, colours on one row), in blocks of `block` lines: rows as
    lines, red and green lagging as frames.shift(dpi) says (the first and the last row held where the lag leaves no
    row), every pixel written repeat(dpi) times, zeros to line_pixels. The frame's picture is lines 0 to rows of what is
    written, pixels 0 to columns x repeat(dpi)."""
    import numpy as np

    rgb = np.asarray(rgb)
    if rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.shape[0] or not rgb.shape[1]:
        raise ValueError(f"a frame must be rows x columns x 3, not {rgb.shape}")
    shifts, k, rows = frames.shift(dpi), repeat(dpi), rgb.shape[0]
    inside = rgb.shape[1] * k
    for a in range(0, rows + max(shifts), block):
        b = min(rows + max(shifts), a + block)
        out = np.zeros((b - a, line_pixels(rgb.shape[1], dpi), 3), dtype="<u2")
        for c, s in enumerate(shifts):
            plane = rgb[np.clip(np.arange(a, b) - s, 0, rows - 1), :, c]
            out[:, :inside, c] = np.repeat(plane, k, axis=1) if k > 1 else plane
        yield out


def encode(rgb, dpi: int):
    """encoded() as one array (lines x pixels x 3, little-endian 16-bit)."""
    import numpy as np

    return np.concatenate(list(encoded(rgb, dpi)))


def side(folder: Path) -> dict:
    """pass.json of the strip in `folder`: {} when there is none, or it is not a strip of this module."""
    try:
        doc = json.loads((Path(folder) / SIDE).read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) and doc.get("source") == frames.FOREIGN else {}


def count(folder: Path) -> int:
    """Frames in the strip in `folder`."""
    return len(side(folder).get("frames") or [])


def new_folder(scans: Path) -> Path:
    """A new folder for a strip in `scans`, named by the time and the scanner (made later, by add_frame)."""
    name = time.strftime("%Y%m%d-%H%M%S") + STRIP_SUFFIX
    folder, n = Path(scans) / name, 2
    while folder.exists():
        folder, n = Path(scans) / f"{name}-{n}", n + 1
    return folder


def _write_json(path: Path, doc) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc, indent=1))
    tmp.replace(path)


def _read_json(path: Path) -> dict:
    try:
        doc = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def add_frame(folder: Path, image, options: Options, scanner: str = NAME, mirror: bool = True) -> dict:
    """Appends the frame of pyopticfilm's `image` (rgb, and ir when infrared was scanned) to the strip in `folder`, made
    when it is not there: its lines to pass.raw (after a gap of nothing), its window to pass.json, its first turn to
    edit.json, its infrared plane to infrared.raw; the side of the film to scan.json for a new strip (`mirror`), and the
    window to cut.json when the person has set a cut. Returns {"number", "window", "lines"}. ValueError when the frame
    does not fit the strip (another resolution or width): the caller starts a new strip then."""
    import numpy as np

    folder = Path(folder)
    rgb = np.asarray(image.rgb)
    if rgb.ndim != 3 or rgb.shape[2] != 3 or not rgb.shape[0] or not rgb.shape[1]:
        raise ValueError(f"a frame must be rows x columns x 3, not {rgb.shape}")
    dpi, k = options.dpi, repeat(options.dpi)
    width, rows, lag = line_pixels(rgb.shape[1], dpi), rgb.shape[0], max(frames.shift(options.dpi))
    inside = rgb.shape[1] * k  # the frame's pixels across; past them (above 3600 dpi) nothing
    ir = getattr(image, "ir", None)
    if ir is not None and np.shape(ir) != rgb.shape[:2]:
        ir = None  # a plane that does not lie on the picture is of no use to the dust repair
    doc = side(folder)
    listed = list(doc.get("frames") or [])
    if listed and (doc.get("dpi") != dpi or doc.get("line_pixels") != width):
        raise ValueError(f"this strip is at {doc.get('dpi')} dpi with lines of {doc.get('line_pixels')} pixels; "
                         f"the frame is at {dpi} dpi with {width}")
    if (folder / PASS).exists() and not listed:
        raise ValueError(f"{folder} holds a pass of another scanner")
    first = 0
    if listed:
        first = listed[-1]["window"][1] + lag + gap(dpi)  # the end of the last frame's lines (with its lag), then the gap
    end = listed[-1]["window"][1] + lag if listed else 0
    lines, line_bytes = first + rows + lag, width * 6
    window = [first, first + rows, 0, inside]
    number = len(listed) + 1
    entry = {"number": number, "window": window, "dpi": dpi, "exposure": options.exposure, "passes": options.passes,
             "infrared": ir is not None, "scanned": time.strftime("%Y-%m-%dT%H:%M:%S")}
    if ir is not None:
        tracks = getattr(image, "ir_tracks_image", None)
        entry["infrared_shows_picture"] = None if tracks is None else bool(tracks)  # silver film holds back infrared too
    about = {**doc, "source": frames.FOREIGN, "scanner": scanner, "driver": f"pyopticfilm {version()}".strip(), "dpi": dpi,
             "line_pixels": width, "lines": lines, "repeat": k, "frames": listed + [entry]}
    new = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    had_infrared = (folder / INFRARED).exists()
    with EDIT_LOCK:
        small = {name: (folder / name).read_bytes() if (folder / name).exists() else None for name in ("scan.json", "edit.json", "cut.json")}
        try:
            with open(folder / PASS, "r+b" if (folder / PASS).exists() else "w+b") as f:
                f.seek(0, 2)
                if f.tell() != end * line_bytes:
                    f.truncate(end * line_bytes)  # what a write that broke off left after the last frame goes
                f.seek(end * line_bytes)
                f.write(bytes((first - end) * line_bytes))
                for block in encoded(rgb, dpi):
                    f.write(block.tobytes())
            if ir is not None or had_infrared:
                _write_infrared(folder / INFRARED, None if ir is None else np.asarray(ir), first, lines, width, k)
            if not _read_json(folder / "scan.json"):
                _write_json(folder / "scan.json", {"mirror": bool(mirror), "scanner": scanner})
            cut = _read_json(folder / "cut.json")
            place = number  # edit.json goes by the place of a window in the cut: the person's own cut can have more or fewer
            if isinstance(cut.get("windows"), list) and cut["windows"]:
                place = len(cut["windows"]) + 1
                _write_json(folder / "cut.json", {**cut, "windows": cut["windows"] + [window]})
            edit = _read_json(folder / "edit.json")
            turns = edit.get("frames") if isinstance(edit.get("frames"), dict) else {}
            if str(place) not in turns:
                _write_json(folder / "edit.json", {**edit, "frames": {**turns, str(place): {"rotation": ROTATION}}})
            _write_json(folder / SIDE, about)  # last: with it the frame is in the strip
        except BaseException:  # a full disk: the strip is left as it was before this frame
            _undo(folder, new, small, end * line_bytes, None if not had_infrared else (end * width * 2))
            raise
    return {"number": number, "window": window, "lines": lines}


def _undo(folder: Path, new: bool, small: dict, pass_bytes: int, infrared_bytes: int | None) -> None:
    """The strip as it was before a frame whose writing failed; a folder made for it goes. What cannot be undone stays."""
    import shutil

    if new:
        shutil.rmtree(folder, ignore_errors=True)
        return
    for name, size in ((PASS, pass_bytes), (INFRARED, infrared_bytes)):
        try:
            if size:
                with open(folder / name, "r+b") as f:
                    f.truncate(size)
            else:
                (folder / name).unlink(missing_ok=True)
        except OSError:
            pass
    for name, was in small.items():
        try:
            if was is None:
                (folder / name).unlink(missing_ok=True)
            elif (folder / name).read_bytes() != was:
                (folder / name).write_bytes(was)
        except OSError:
            pass


def _write_infrared(path: Path, ir, first: int, lines: int, width: int, k: int) -> None:
    """infrared.raw brought to `lines` lines of `width`, the plane `ir` (rows x columns) at line `first` with its pixels
    written k times (as pass.raw's) and zeros to `width`; zeros where no frame has infrared."""
    import numpy as np

    with open(path, "r+b" if path.exists() else "w+b") as f:
        f.truncate(first * width * 2)
        f.seek(first * width * 2)
        if ir is not None:
            for a in range(0, ir.shape[0], 512):
                plane = ir[a : a + 512].astype("<u2")
                out = np.zeros((plane.shape[0], width), dtype="<u2")
                out[:, : plane.shape[1] * k] = np.repeat(plane, k, axis=1) if k > 1 else plane
                f.write(out.tobytes())
        f.truncate(lines * width * 2)


def strip_info(folder: Path) -> dict | None:
    """{"folder", "dpi", "frames"} of the strip in `folder`, or None when there is none."""
    doc = side(folder)
    if not doc or not (Path(folder) / PASS).exists():
        return None
    return {"folder": str(folder), "dpi": doc.get("dpi"), "frames": len(doc.get("frames") or [])}
