"""The scanner played by files: SimulatedDriver (an OpticFilm 135), SimulatedDriver135i, SimulatedDriver8200i and
SimulatedDriver8300i, with the calls of the real drivers, for the editor without a scanner (app/server.py --simulate) and
for the tests.
"""

from __future__ import annotations

import contextlib
import io
import json
import threading
import time
from pathlib import Path

import numpy as np

from optiscan.film import frames, meter
from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.driver import Busy, DiskFull, Refused, ScanOptions, Stopped
from optiscan.plustek.model135i import driver135i
from optiscan.plustek.model135i.driver135i import Driver135i
from optiscan.plustek.model8200i import editor8200i, of8200i
from optiscan.plustek.sequences import framescan, load as load_seq, scan as scan_seq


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
            got, cancelled, paths, whole = 0, False, [], []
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
                    if not left:
                        whole.append(number + 1)
                    if cancelled:
                        break
                if not cancelled:  # the chip's return after the last pass
                    cancelled = self._cancel.wait(self.pause)
            self._calibration_lines(out)
            if wide and average:  # as the driver: the sensor files are removed once they are averaged
                for sensor in out.glob("frame-*-sensor.raw"):
                    sensor.unlink()
            (out / "passes.json").write_text(json.dumps({"dpi": dpi, "passes": passes, **({"sensor_speed": 1, "averaged": average} if wide else {}),
                                                         # as Driver._note_whole: the passes read to their last line before the stop
                                                         **({"whole": whole, "stopped": True} if cancelled else {})}))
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


class SimulatedDriver135i(SimulatedDriver):
    """An OpticFilm 135i on the stored passes of the 135, as optiscan/plustek/model135i/driver135i.py answers: Connect waits for the holder
    (pushed in load_seconds later) and says what to do with it, 7200 dpi only in a build with its step, no whole pass, the exposures it can be
    asked for, and the infrared light. `infrared_separate`: a run may have infrared passes ("infrared", at their own "dpi"),
    clear film with dark specks where the stored pass is darkest."""

    MODEL = models.OF135I.name  # as the scanner's own: by it the application knows that it has infrared (models.has_infrared)
    infrared_separate = False
    strip_infrared = False  # the run left open took the white lines of the infrared light
    longest_exposure, limits, _fitted = Driver135i.longest_exposure, Driver135i.limits, Driver135i._fitted

    @staticmethod
    def _model():
        return models.OF135I

    def _emit(self, step: str, event: str, **more) -> None:
        if (step, event) == ("load", "waiting"):
            more["text"] = "Push the holder in until it stops"
        super()._emit(step, event, **more)

    def status(self, brequest: int = 0x04) -> dict:
        told = super().status(brequest)
        return {**told, "usb": {**told["usb"], "id": "07b3:%04x" % models.OF135I.product_id}}

    def stage(self) -> dict:
        return {**super().stage(), "holder": {"off": False, "started": False, "other": None}.get(self.state, True)}

    def scan(self, out: Path, options: ScanOptions = ScanOptions(), on_data=None, average: bool = True) -> dict:
        if options.dpi != meter.PRESCAN_DPI or options.sensor_speed != 1:  # what strip_preview asks for
            raise Refused("a whole pass is not what the editor takes from a 135i: Preview, then the frames", "state")
        return super().scan(out, options, on_data, average)

    def strip_preview(self, out: Path, after_pass: bool = False, on_data=None) -> dict:
        began = self.strip_open
        r = super().strip_preview(out, after_pass, on_data)
        self.strip_infrared = self.strip_open and self.infrared_separate and not began
        return r

    def scan_frames(self, out: Path, passes: list, after_pass: bool = False, on_data=None, dpi: int = 3600,
                    sensor_speed: int = 2, average: bool = True, stay: bool = False) -> dict:
        both_rows = dpi == driver135i.BOTH_ROWS_DPI and not average  # as Driver135i.scan_frames
        if (dpi > 3600 or not average) and not both_rows or both_rows and stay:
            raise Refused(driver135i.NOT_BOTH_ROWS, "state")
        if both_rows and not models.step_allowed(models.OF135I, driver135i.BOTH_ROWS_STEP):
            raise Refused(models.STEP_REFUSED % (models.OF135I.name, driver135i.BOTH_ROWS_STEP), "model")
        if any(p.get("infrared") for p in passes) and not (self.strip_infrared or self.infrared_separate):
            raise Refused("this run was calibrated without the infrared light: no infrared pass in it", "state")
        notes = self._fitted(passes, dpi)
        try:
            r = super().scan_frames(out, passes, after_pass, on_data, dpi, sensor_speed, average, stay)
        finally:
            for n, p in enumerate(passes, 1):
                path = Path(out) / f"frame-{n}.raw"
                if p.get("infrared") and path.exists() and path.stat().st_size == p["lines"] * session.LINE_BYTES:
                    path.write_bytes(self._infrared(p).tobytes())
        if stay:
            self.strip_infrared = self.infrared_separate
        return {**r, "notes": notes}

    def _infrared(self, p: dict) -> np.ndarray:
        """The lines of an infrared pass: the stored pass at those lines, each channel at its own, the holder dark. The
        specks are the darkest of the film, where it is darker than most of it by a fifth (a bare frame has none)."""
        stored = np.memmap(self.whole_raw, dtype="<u2", mode="r")
        stored = stored[: len(stored) // (session.LINE_PIXELS * 3) * session.LINE_PIXELS * 3].reshape(-1, session.LINE_PIXELS, 3)
        at = p["at_line"] + np.arange(p["lines"]) * 3600 // p["dpi"]
        lines = np.asarray(stored[at.clip(0, len(stored) - 1)][::-1 if p.get("reverse") else 1])
        film = lines > frames.THRESHOLD
        levels = [np.percentile(lines[..., c][film[..., c]], (0.05, 50)) if film[..., c].any() else (0, 0) for c in range(3)]
        dark = [min(least, 0.8 * middle) for least, middle in levels]
        return np.where(film, np.where(lines <= dark, 20000, 52000), 900).astype("<u2")


class SimulatedDriver8200i(editor8200i.ByHand):
    """An OpticFilm 8200i, or an 8300i (`model`), on a stored pass of the 135, for demos and tests: each frame is a part of
    that strip, turned across as such a scanner sees a frame (its long side across) and brought to the frame's size at the
    dpi asked for, on its scale (open light at full scale at exposure 1, LEVEL of a 135's sample). Once a frame is scanned
    the Station tells it (`pushed`) and the holder stands at the next one. `fail` has a pass to come go wrong."""

    log_dir = None
    LEVEL = 65535 * 1.02 / scan_seq.FLAT[1][1]
    FRAME_LINES = 5100  # lines of the stored 3600 dpi pass a frame takes (36 mm and its gap)
    HOLDER = 300        # what an 8300i's frame reads around the film (its windows show the holder)

    def __init__(self, pass_raw: Path, report=None, seconds: float = 6.0, model: str = "8200i"):
        self.of = next(of for of in of8200i.PROFILES.values() if models.KEYS[of.product_id] == model)
        self.MODEL = f"{self.of.name} (simulated)"
        self.pass_raw, self.pass_seconds, self._report = Path(pass_raw), seconds, report
        self.io, self.state, self.at = None, "off", 0  # the state is the scanner's: closing the driver does not change it
        self.started_here, self.comes_home = False, True  # `comes_home`: the step that brings the carriage home may be sent
        self.fails: list = []
        self._lock, self._cancel = threading.Lock(), threading.Event()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def reset_cancel(self) -> None:
        self._cancel.clear()

    def cancel(self) -> None:
        self._cancel.set()

    def connect(self) -> dict:
        self.io = True
        return self.status()

    def close(self) -> None:
        self.io, self.started_here = None, False

    def switch(self) -> None:
        """The scanner switched off and on: its carriage at home, nothing started."""
        self.state, self.started_here = "off", False

    def fail(self, how: str, infrared: bool = False) -> None:
        """The next pass (`infrared`: the next infrared one) ends in its middle: "stopped", as the person's Stop ends it;
        "disk", the same for a full disk; "home", broken off, the carriage back at home; "away", broken off, the carriage
        left where it was."""
        if how not in ("stopped", "disk", "home", "away"):
            raise ValueError(how)
        self.fails.append((how, infrared))

    def button(self, timeout_ms: int = 200):
        return None

    def status(self, brequest: int = 0x04) -> dict:
        if self.io is None:
            raise Refused("not connected", "state")
        return {"usb": {"id": "07b3:%04x" % self.of.product_id, "model": self.MODEL},
                "stage": {"off": "not started", "started": "ready"}.get(self.state, self.state),
                "why": "", "registers": {}, "simulated_state": self.state}

    def stage(self) -> dict:
        return {"stage": editor8200i.STAGES[self.status()["stage"]], "why": "", "registers": {}}

    @property
    def way_out(self) -> str:
        return editor8200i.CONNECT if self.comes_home else editor8200i.SWITCH

    def prepare(self, say=None) -> dict:
        """As Driver8200i.prepare."""
        with self._lock:
            state = self.status()["stage"]
            if state == "ready" and (self.started_here or self.of.anew):
                return {}
            if state == "away" and not self.comes_home:
                raise Refused(editor8200i.AWAY, "state")
            if state == "away" and say:
                say(editor8200i.HOMING)
            time.sleep(min(0.3, self.pass_seconds / 10))
            self.state, self.started_here = "started", True
        return {}

    def start(self) -> dict:
        with self._lock:
            if self.state != "off":
                raise Refused(f'the scanner reads as "{self.status()["stage"]}"; this starts from not started', "state")
            time.sleep(min(0.3, self.pass_seconds / 10))
            self.state, self.started_here = "started", True
        return {}

    def _strip_frame(self, index: int) -> np.ndarray:
        width = frames.pass_width(self.pass_raw)
        data = np.memmap(self.pass_raw, dtype="<u2", mode="r")
        lines = data.size // (width * 3)
        data = data[: lines * width * 3].reshape(lines, width, 3)
        count = max(1, lines // self.FRAME_LINES)
        first = (index % count) * self.FRAME_LINES
        return np.asarray(data[first: first + min(self.FRAME_LINES, lines)]).transpose(1, 0, 2)  # the long side across

    def pushed(self) -> None:
        self.at += 1

    def _seen(self, dpi: int) -> np.ndarray:
        """The frame in the window at `dpi`, on the scale of the stored pass."""
        window, source = self.windows[dpi], self._strip_frame(self.at)
        lines, pixels = np.arange(window.lines - editor8200i.lines_lost(dpi)), np.arange(window.pixels)
        opening = editor8200i.OPENING.get(self.of.product_id)
        if opening:  # the film fills what the holder leaves open
            x0, y0, x1, y1 = (v * dpi / of8200i.SENSOR_DPI for v in opening)
            lines, pixels, tall, broad = lines - y0, pixels - x0, y1 - y0, x1 - x0
        else:  # the film fills the window of a scan; the preview's begins earlier and is wider: the edge repeats
            whole = self.windows[3600]
            lines = lines + (window.feed - whole.feed) / of8200i.STEPS_PER_INCH * dpi
            pixels = pixels + (window.first - whole.first) / of8200i.SENSOR_DPI * dpi
            tall, broad = (whole.lines - editor8200i.lines_lost(3600)) * dpi / 3600, whole.pixels * dpi / 3600
        at = lambda x, size, full: np.clip(x / full * size, 0, size - 1).astype(int)  # noqa: E731
        picture = source[at(lines, source.shape[0], tall)][:, at(pixels, source.shape[1], broad)]
        if opening:
            picture[(lines < 0) | (lines >= tall)] = self.HOLDER
            picture[:, (pixels < 0) | (pixels >= broad)] = self.HOLDER
        return np.ascontiguousarray(picture)

    def _fails(self, infrared: bool) -> str | None:
        for one in self.fails:
            if one[1] == infrared:
                self.fails.remove(one)
                return one[0]
        return None

    def _broken(self, how: str, lines: int, of_lines: int) -> Stopped:
        if how == "away":
            self.state = "away"
        said = {"stopped": "cancelled in the pass", "disk": "cancelled; the disk is full (No space left on device)"}.get(how, "the data stopped")
        e = Stopped(said, cancelled=how in ("stopped", "disk"), home=how != "away", lines=lines, of_lines=of_lines)
        if how == "disk":
            e.__cause__ = DiskFull(said)
        return e

    def frame(self, dpi: int, exposure: float = 1, progress=None, infrared: bool = False, live=None, say=None) -> dict:
        """As Driver8200i.frame; `infrared`: clear film with a few dark specks where the frame has its darkest places."""
        if reason := self.frame_problem(dpi, exposure, infrared):
            raise Refused(reason, "state")
        with self._lock:
            if self.state != "started":
                raise Refused("not started", "state")
            if not self.started_here and not self.of.anew:
                raise Refused(editor8200i.STARTED_ELSEWHERE, "state")
            of_pass = self.pass_dpi(dpi)
            picture = self._seen(of_pass)
            if infrared:
                darkest = picture.min(axis=2)
                picture = np.repeat(np.where(darkest < np.percentile(darkest, 0.05), 20000, 62000).astype("<u2")[..., None], 3, axis=2)
            else:
                picture = np.clip(picture * self.LEVEL, 0, 65535).astype("<u2")
                if exposure != 1:
                    picture = editor8200i.scaled(picture, of8200i.line_period(exposure, self.of) / self.of.line_period, self.of)
            of_lines, how, steps = self.windows[of_pass].lines, self._fails(infrared), 20
            fine, (rows, width) = of_pass // editor8200i.LIVE_DPI, self.live_shape(dpi)
            for i in range(steps):
                if self._cancel.is_set() or how and i == steps // 2:
                    raise self._broken("stopped" if self._cancel.is_set() else how, i * of_lines // steps, of_lines)
                time.sleep(self.pass_seconds * (of_pass / 3600) * exposure / steps)
                first, end = i * rows // steps, (i + 1) * rows // steps
                if live and end > first:
                    live(first, picture[first * fine: end * fine: fine, : width * fine: fine].copy())
                if progress:
                    progress((i + 1) / steps)
            return {"frame": editor8200i.coarser(picture, of_pass // dpi), "dpi": dpi, "exposure": exposure, "infrared": infrared, "black": self.of.black,
                    "not_recorded": "", "folder": ""}

    def quit(self, standby: bool = True) -> dict:
        return {}


class SimulatedDriver8300i(SimulatedDriver8200i):
    """The same as an OpticFilm 8300i, by its own name (app/server.py --simulate-model 8300i)."""

    def __init__(self, pass_raw: Path, report=None, seconds: float = 6.0):
        super().__init__(pass_raw, report, seconds, model="8300i")
