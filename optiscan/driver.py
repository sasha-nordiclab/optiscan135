"""The driver as a program calls it: the checks and the sequences of `start`,
`load`, `scan` and `quit` (optiscan/__main__.py prints them for the command
line), returning data and printing nothing.

Nothing here changes what is sent to the scanner. Each method reads the same
registers as the command did, refuses on the same state, runs the same
sequence of the same module, and reads the same registers afterwards. What the
command printed on the way comes out as events: `report(event)` is called with
a dict that has "step" ("start", "load", "scan", "quit") and "event" ("begin",
"state", "waiting", "data", "done", "stopped").

One call at a time: the scanner has one user. A call that finds another one
running raises Busy. `cancel()` is honoured while a pass delivers its lines
(Driver.scan, Driver.scan_frames; see Stopped) and while a load waits for the
holder (Driver.load); everywhere else the running call goes on to the end.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from pathlib import Path
from typing import NamedTuple

from . import calibrate, framescan, load as load_seq, models, quit as quit_seq, scan as scan_seq, session, start as start_seq, widescan
from .sequence import BEFORE_ANY_WRITE, LOADER, MOTORENB, Aborted, Cancelled
from .usbio import UsbIo

# Registers the vendor driver itself reads while idle (config keys in
# ScanInfoVID_07B3_PID_1422.plist name the bits).
STATUS_REGS = (0x01, 0x31, 0x32, 0x35, 0x101)
STATUS_BITS = (
    ("initialised (PWRBIT)", 0x80),
    ("buffer empty (BUFEMPTY)", 0x40),
    ("feed finished (FEEDFSH)", 0x20),
    ("scan finished (SCANFSH)", 0x10),
    ("loader sensor (HOMESNR)", 0x08),
    ("lamp on (LAMPSTS)", 0x04),
    ("front end busy (FEBUSY)", 0x02),
    ("motor running (MOTORENB)", 0x01),
)

WAIT_SLICE_SECONDS = 0.5  # one read of the interrupt endpoint (optiscan/load.py reads it for 500 ms)


class Refused(Exception):
    """Nothing was sent; str(e) is the reason. `kind`: "state" (the scanner is
    not as the sequence needs it), "no_signal" (the holder was not pushed in
    in time), "cancelled" (cancel() came while waiting for the holder) or
    "model" (a scanner this driver does not write to)."""

    def __init__(self, reason: str, kind: str = "state"):
        super().__init__(reason)
        self.kind = kind


class Stopped(Exception):
    """A sequence stopped part-way. `reason`: what the Aborted said. `status`:
    the run's trail of (where, reg 0x101), or None if the run had not begun.
    `after`: registers read afterwards (a dict), where the command prints one,
    else None. `cancelled`: it was cancel(), not a fault. For a scan, `raw`,
    `lines` and `of_lines` say what pass.raw holds.

    `home`: a cancelled pass ended as the vendor driver ends one and the chip
    brought the holder back to the home sensor; the scanner is as after a
    whole pass and `quit()` can follow.

    Without `home` the driver sends nothing more after an aborted pass, no
    quit and no eject: the motor stop that the sequence sends itself is the
    last transfer. The way out is then to switch the scanner off and on and
    then `eject`. (A cancelled pass of a run of frames without the return
    home is brought home by framescan: FramePasses._cancelled_away.)"""

    def __init__(self, reason: str, status=None, after=None, cancelled: bool = False,
                 raw=None, lines=None, of_lines=None, home: bool = False):
        super().__init__(reason)
        self.reason, self.status, self.after, self.cancelled, self.home = reason, status, after, cancelled, home
        self.raw, self.lines, self.of_lines = raw, lines, of_lines


class VendorAppRunning(Exception):
    pass


class Busy(Exception):
    """Another call of this Driver is running."""


def vendor_app_running() -> bool:
    """True when QuickScan Plus runs, and also when `ps` cannot say (the check fails closed)."""
    try:
        out = subprocess.run(
            ["ps", "-axo", "comm="], capture_output=True, text=True, check=True
        ).stdout
    except (OSError, subprocess.CalledProcessError):
        return True  # fail closed: if the process list cannot be read, QuickScan may be running
    return any("quickscan" in line.lower() for line in out.splitlines())


def collect(io, brequest: int) -> dict:
    dev = io.dev
    regs = {f"0x{r:03x}": io.read_reg(r, brequest) for r in STATUS_REGS}
    r101 = regs["0x101"]
    return {
        "usb": {
            "id": f"{dev.idVendor:04x}:{dev.idProduct:04x}",
            "bcdDevice": f"0x{dev.bcdDevice:04x}",
            "model": io.model.name,
        },
        "gpio": io.read_gpio(),
        "regs": regs,
        # Status bits of reg 0x101, named as in SANE's genesys backend (GL124).
        "decoded": {name: bool(r101 & bit) for name, bit in STATUS_BITS},
    }


class ScanOptions(NamedTuple):
    step_select: int = scan_seq.DEFAULT_STEPS
    levels: object = scan_seq.FLAT
    exposure: int = scan_seq.EXPOSURE
    dpi: int = 3600
    after_pass: bool = False
    sensor_speed: int = 2  # 1: optiscan/widescan.py, lines of 10368 pixels in sensor.raw
    motor_current: int | None = None  # a trial: Scan.pass_current


EJECT_BYTE = 0x44            # the Eject button, on the interrupt endpoint (docs/protocol.md, "Interrupt bytes and the eject")
BUTTON_LOOK_SECONDS = 0.3
EJECT_PRESSED = "cancelled; Eject pressed on the scanner"


class Driver:
    def __init__(self, report=None, open_io=UsbIo.open, app_running=vendor_app_running, sleep=time.sleep,
                 clock=time.monotonic):
        self._report = report
        self._open_io, self._app_running = open_io, app_running
        self._sleep, self._clock = sleep, clock
        self.io = None
        self._owns = False
        self._lock = threading.Lock()
        self._cancel = threading.Event()
        self.eject_button = False  # the application sets it: the Eject button of the scanner ends a pass (_eject_pressed)
        self._looked = 0.0
        self._scan_class = scan_seq.Scan  # tests put a model-friendly subclass here
        self._wide_class = widescan.WideScan
        self._frames_class = framescan.ChannelPasses  # FramePasses that also takes the long exposures of a colour of its own
        self._wide_frames_class = widescan.WideFramePasses  # the same at sensor speed 1
        self._strip = None  # (run, directory) of a strip whose holder stands at the far end (strip_preview)

    @classmethod
    def over(cls, io, **kwargs) -> "Driver":
        """A driver on an io that is already open; close() leaves it open."""
        driver = cls(**kwargs)
        driver.io = io
        return driver

    # connection

    def connect(self) -> dict:
        if self.io is None:
            if self._app_running():
                raise VendorAppRunning("QuickScan Plus is running; quit it first.")
            self.io = self._open_io()
            self._owns = True
        return self.status()

    def close(self) -> None:
        if self.io is not None and self._owns:
            self.io.close()
        self.io, self._owns = None, False

    def cancel(self) -> None:
        self._cancel.set()

    @property
    def cancelled(self) -> bool:
        return self._cancel.is_set()

    def reset_cancel(self) -> None:
        """Forgets a cancel. The calls no longer do it themselves, so that a cancel that comes between two calls of
        one job still stops the job; whoever starts a new job (the editor's Station) calls this first."""
        self._cancel.clear()

    def _eject_pressed(self) -> bool:
        """While a pass delivers its lines, with `eject_button` set: one look at the interrupt endpoint every
        BUTTON_LOOK_SECONDS (a read that waits 1 ms; nothing is written). True when the Eject button of the scanner
        (byte 44) was pressed: the pass is then ended as a cancel ends it, and the chip brings the holder home. Other
        bytes are dropped. Not the vendor's (its driver drops every byte that comes during a scan); run on the
        scanner 2026-12-10 (a whole pass)."""
        look = getattr(self.io, "read_interrupt", None)
        if not self.eject_button or look is None or self._clock() - self._looked < BUTTON_LOOK_SECONDS:
            return False
        self._looked = self._clock()
        return look(1) == EJECT_BYTE

    # helpers

    def _emit(self, step: str, event: str, **more) -> None:
        if self._report:
            self._report({"step": step, "event": event, **more})

    def _model(self):
        return getattr(self.io, "model", models.OF135)

    def _enter(self, write: bool) -> None:
        if self.io is None:
            raise Refused("not connected", "state")
        if write and not self._model().writable:
            raise Refused(models.NOT_WRITABLE % self._model().name, "model")
        if not self._lock.acquire(blocking=False):
            raise Busy("another call is running")

    def _regs(self, regs) -> dict:
        return {reg: self.io.read_reg(reg, start_seq.BREQUEST) for reg in regs}

    # calls

    def status(self, brequest: int = 0x04) -> dict:
        self._enter(False)
        try:
            return collect(self.io, brequest)
        finally:
            self._lock.release()

    def stage(self) -> dict:
        """Where the scanner stands, from reads alone: "cold" (just switched on,
        a holder at the slot), "cold_no_holder", "started" (after the cold start
        with a holder: the load can follow), "loaded" (after the holder load),
        "after_pass" (after a whole pass, the holder inside), "ejected" (after
        the eject of optiscan/quit.py: the next holder is loaded without a
        start) or "other" (nothing of ours starts from there). The checks are those the calls make before
        they write; "why" holds what each of them said."""
        self._enter(False)
        try:
            io, rq = self.io, start_seq.BREQUEST
            reg01, reg03, reg101 = io.read_reg(0x01, rq), io.read_reg(0x03, rq), io.read_reg(0x101, rq)
            why = {"cold": start_seq.cold_state_problem(io.read_gpio(rq), reg01, reg03, reg101)}
            if why["cold"] is None:
                return {"stage": "cold" if reg101 & start_seq.LOADER else "cold_no_holder", "why": why}
            # (a held Eject button changes reg 0x31: start.after_start_problem lets that through; the load checks again itself)
            why["started"] = start_seq.after_start_problem(tuple(io.read_reg(reg, rq) for reg in load_seq.AFTER_START_REGS))
            if why["started"] is None:
                return {"stage": "started", "why": why}
            state = tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
            why["loaded"] = calibrate.after_load_problem(state, reg03, reg101)
            why["after_pass"] = calibrate.after_pass_problem(state, reg03, reg101)
            for name in ("loaded", "after_pass"):
                if why[name] is None:
                    return {"stage": name, "why": why}
            why["ejected"] = load_seq.after_eject_problem(tuple(io.read_reg(reg, rq) for reg in load_seq.AFTER_START_REGS), None)
            if why["ejected"] is None:  # after the eject (quit.eject): the next holder is loaded as the vendor does
                return {"stage": "ejected", "why": why}
            return {"stage": "other", "why": why}
        finally:
            self._lock.release()

    def button(self, timeout_ms: int = 200) -> int | None:
        """One byte from the interrupt endpoint, or None when none came in time: a button of the scanner
        (config ButtonID: 44 eject, 20, 40 and 04 the three others) or 08, the holder pushed in. A read;
        nothing is written. See "Interrupt bytes and the eject" in docs/protocol.md."""
        self._enter(False)
        try:
            return self.io.read_interrupt(timeout_ms)
        finally:
            self._lock.release()

    def out_move(self) -> dict:
        """The start-up move again (optiscan/start.py, OutMove): from the state the cold start leaves, the holder an
        inch further out. Made again while the Eject button of the scanner is held after a move (reg 0x31), at most
        start.OUT_MOVES_MOST times. The bytes the button sent meanwhile are read away. Not the vendor's."""
        self._enter(True)
        try:
            count = 0
            while True:
                run = start_seq.OutMove(self.io, self._sleep, self._clock)
                self._emit("out", "begin")
                try:
                    r = run.run()
                except Aborted as e:
                    if run.where == BEFORE_ANY_WRITE and not count:  # the state check: nothing was sent
                        raise Refused(str(e).removeprefix(BEFORE_ANY_WRITE + ": ")) from e
                    self._emit("out", "stopped")
                    raise Stopped(str(e), run.status) from e
                count += 1
                self._emit("out", "done", moves=count)
                if not (r["held"] and r["holder"]) or count >= start_seq.OUT_MOVES_MOST:
                    break
            for _ in range(16):  # the presses of the button during the moves
                if self.io.read_interrupt(50) is None:
                    break
            return {**r, "moves": count}
        finally:
            self._lock.release()

    def start(self) -> dict:
        """The cold start of optiscan/start.py, for a scanner just switched on."""
        self._enter(True)
        try:
            io, rq = self.io, start_seq.BREQUEST
            state = (io.read_gpio(rq), io.read_reg(0x01, rq), io.read_reg(0x03, rq), io.read_reg(0x101, rq))
            reason = start_seq.cold_state_problem(*state)
            if reason:
                raise Refused(reason)
            self._emit("start", "state", state=state)
            self._emit("start", "begin")
            io.open_like_vendor()
            self._sleep(start_seq.PAUSE_AFTER_OPEN)
            run = start_seq.ColdStart(io, self._sleep, self._clock)
            try:
                r = run.run()
            except Aborted as e:
                self._emit("start", "stopped")
                raise Stopped(str(e), run.status) from e
            after = self._regs((*STATUS_REGS, 0x02, 0x03, 0x09))
            # The vendor's listening thread takes the byte the scanner sends at start;
            # left unread it waits in the scanner and `load` would take it for a push.
            waiting = []
            while (byte := io.read_interrupt(300)) is not None and len(waiting) < 8:
                waiting.append(byte)
            self._emit("start", "done")
            return {**r, "state": state, "after": after, "interrupt": waiting}
        finally:
            self._lock.release()

    def _wait_for_holder(self, seconds: float, drop_others: bool = False) -> bool:
        """load.wait_for_insert in slices of one read each: the same reads of
        the interrupt endpoint, nothing written, and the wait can end early.
        `drop_others`: a byte other than the insert (a button) is let pass."""
        end = self._clock() + seconds
        while self._clock() < end:
            if self._cancel.is_set():
                raise Refused("cancelled before anything was sent", "cancelled")
            if load_seq.wait_for_insert(self.io, WAIT_SLICE_SECONDS, self._clock, drop_others):
                return True
        return False

    def load(self, wait_seconds: float, after_eject: bool = False, signalled: bool = False) -> dict:
        """The holder load of optiscan/load.py; waits for the holder to be pushed in. `after_eject`: from the state
        the eject leaves (load.after_eject_problem), the holder out or at the slot, instead of the cold start's.
        `signalled`: the insert byte was read already (the editor's listening after an eject): no wait for it."""
        self._enter(True)
        try:
            io, rq = self.io, start_seq.BREQUEST
            read_state = lambda: tuple(io.read_reg(reg, rq) for reg in load_seq.AFTER_START_REGS)
            problem = (lambda state, holder=None: load_seq.after_eject_problem(state, holder)) if after_eject else (lambda state, holder=None: load_seq.after_start_problem(state))
            reason = problem(read_state())
            if reason:
                raise Refused(reason)
            io.join()
            run = None
            if not signalled:
                self._emit("load", "waiting", seconds=wait_seconds)
            try:
                if not signalled and not self._wait_for_holder(wait_seconds, drop_others=after_eject):
                    raise Refused("no insert signal came", "no_signal")
                self._sleep(load_seq.PAUSE_AFTER_SIGNAL)
                reason = problem(read_state(), True)
                if reason:
                    raise Refused(reason)
                self._emit("load", "begin")
                run = load_seq.Load(io, self._sleep, self._clock, after_eject=after_eject)
                r = run.run()
            except Aborted as e:
                self._emit("load", "stopped")
                raise Stopped(str(e), run.status if run else None) from e
            after = self._regs((*load_seq.AFTER_START_REGS, 0x33))
            self._emit("load", "done")
            return {**r, "after": after}
        finally:
            self._lock.release()

    def scan(self, out: Path, options: ScanOptions = ScanOptions(), on_data=None) -> dict:
        """The scan of optiscan/scan.py up to the files of the pass: pass.raw and
        the calibration .bin files in `out`. The frames are cut by the caller
        (optiscan/frames.py). With `options.sensor_speed` 1 the pass is that of
        optiscan/widescan.py: the file is sensor.raw, lines of 10368 pixels as the
        sensor gives them, with sensor.json beside it, and
        optiscan/picture/wide.py makes pass.raw of it (the caller's to run). The
        result is the run's, with "raw", "line_bytes", "lines" (the
        lines of the pass in pass.raw; the calibration lines are in
        "calibration_lines"), "of_lines" and "after".

        Cancelling a pass (the Eject button of the page or the scanner) ran on the scanner 2026-12-10."""
        self._enter(True)
        try:
            io, rq = self.io, start_seq.BREQUEST
            state = tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
            reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
            problem = calibrate.after_pass_problem if options.after_pass else calibrate.after_load_problem
            reason = problem(state, reg03, status)
            if reason:
                raise Refused(reason)
            try:
                of_lines = session.pass_lines(options.dpi)
            except ValueError as e:
                raise Refused(str(e)) from e
            wide = options.sensor_speed == 1
            if options.sensor_speed not in (1, 2):
                raise Refused("sensor speed must be 1 or 2")
            if wide and (options.levels is None or options.dpi not in widescan.DPIS):
                raise Refused("a pass at sensor speed 1 is made at 3600 or 7200 lines per inch and not with the vendor's levels")
            try:  # built before anything is written to the disk or the scanner: a bad combination of options refuses
                run = (self._wide_class if wide else self._scan_class)(io, None, sleep=self._sleep, clock=self._clock, lamp_on=reg03 == 0x30,
                                       step_select=options.step_select, levels=options.levels,
                                       exposure=options.exposure, dpi=options.dpi, after_pass=options.after_pass)
            except ValueError as e:
                raise Refused(str(e)) from e
            run.pass_current = options.motor_current
            io.join()
            out.mkdir(parents=True, exist_ok=True)
            raw = out / ("sensor.raw" if wide else "pass.raw")
            line_bytes = widescan.LINE_BYTES if wide else session.LINE_BYTES
            total = of_lines * line_bytes
            got = 0
            r = None
            stopped = None
            self._emit("scan", "begin", total=total)
            with open(raw, "wb") as f:
                def sink(data: bytes) -> None:
                    nonlocal got
                    f.write(data)
                    got += len(data)
                    if got >= total:
                        f.flush()  # every line is on the disk before the holder is back: the caller may read the file now
                    if on_data:
                        on_data(data)
                    self._emit("scan", "data", got=got, total=total)
                    if self._cancel.is_set():
                        raise Cancelled("cancelled")
                    if self._eject_pressed():
                        raise Cancelled(EJECT_PRESSED)

                run.sink = sink
                try:
                    r = run.run()
                except Aborted as e:
                    stopped = e
            for name, data in {**run.lines, **run.blocks}.items():
                (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
            after = self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))
            lines = got // line_bytes
            if wide:
                (out / "sensor.json").write_text(json.dumps({**widescan.info(run), "lines": lines}, indent=1))
            if stopped is not None:
                self._emit("scan", "stopped")
                raise Stopped(str(stopped), run.status, after, isinstance(stopped, Cancelled), raw, lines, of_lines,
                              home=isinstance(stopped, Cancelled) and run.home) from stopped
            self._emit("scan", "done")
            return {**r, "calibration_lines": r["lines"], "raw": raw, "line_bytes": line_bytes, "lines": lines, "of_lines": of_lines, "after": after}
        finally:
            self._lock.release()

    def scan_frames(self, out: Path, passes: list, after_pass: bool = False, on_data=None, dpi: int = 3600,
                    sensor_speed: int = 2, average: bool = True) -> dict:
        """The scan frame by frame of optiscan/framescan.py (`dpi` 300: every pass a quick one, the "lines" of
        `passes` at 300 dpi): one calibration, then every pass of `passes` (dicts
        with "first_line", "lines", "exposure") into frame-N.raw in `out`, with the calibration .bin files and
        passes.json as `python -m optiscan scan --plan` writes them. `on_data(number, data)` gets the image data of
        pass `number` (from 0) as it arrives. The result is the run's, with "frames" (the files), "lines" and
        "of_lines" (of all passes together) and "after".

        `sensor_speed` 1 (3600 or 7200 dpi): both rows of the sensor (optiscan/widescan.py WideFramePasses). What the
        sensor gives goes to frame-N-sensor.raw, with sensor.json; after the run optiscan/picture/wide.py makes
        frame-N.raw of each, the two rows averaged into lines of 5184 pixels (`average`, the normal scan) or kept
        as lines of 10368 (ultra resolution), and the sensor files are removed when averaged. `on_data` is not
        called at speed 1: the data as it comes is not yet a picture. "lines" and "of_lines" count sensor lines.

        Cancelling ends the pass under way as a whole pass is ended (the chip brings the holder home); from the
        middle of the holder that has never been run on the scanner."""
        self._enter(True)
        try:
            io, rq = self.io, start_seq.BREQUEST
            state = tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
            reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
            reason = (calibrate.after_pass_problem if after_pass else calibrate.after_load_problem)(state, reg03, status)
            if reason:
                raise Refused(reason)
            wide = sensor_speed == 1
            if sensor_speed not in (1, 2):
                raise Refused("the sensor speed is 1 (both rows) or 2 (the vendor's one row)")
            if wide and dpi not in widescan.DPIS:
                raise Refused("a scan frame by frame at sensor speed 1 is made at 3600 or 7200 dpi")
            try:
                if wide:
                    run = self._wide_frames_class(io, None, passes, sleep=self._sleep, clock=self._clock, lamp_on=reg03 == 0x30, after_pass=after_pass, dpi=dpi)
                else:
                    run = self._frames_class(io, None, passes, sleep=self._sleep, clock=self._clock, lamp_on=reg03 == 0x30, after_pass=after_pass, **({"dpi": dpi} if dpi != 3600 else {}))
            except ValueError as e:
                raise Refused(str(e)) from e
            io.join()
            out.mkdir(parents=True, exist_ok=True)
            line_bytes = widescan.LINE_BYTES if wide else session.LINE_BYTES
            paths = [out / f"frame-{n}.raw" for n in range(1, len(passes) + 1)]
            captured = [out / f"frame-{n}-sensor.raw" for n in range(1, len(passes) + 1)] if wide else paths
            files = [open(path, "wb") for path in captured]
            total = sum(p["lines"] for p in passes) * line_bytes
            got, r, stopped = 0, None, None

            def sink(number: int, data: bytes) -> None:
                nonlocal got
                files[number].write(data)
                files[number].flush()  # what on_data tells of is in the file: the application reads the passes while they come
                got += len(data)
                if on_data and not wide:
                    on_data(number, data)
                self._emit("scan", "data", got=got, total=total)
                if self._cancel.is_set():
                    raise Cancelled("cancelled")
                if self._eject_pressed():
                    raise Cancelled(EJECT_PRESSED)

            run.frame_sink = sink
            self._emit("scan", "begin", total=total)
            try:
                r = run.run()
            except Aborted as e:
                stopped = e
            finally:
                for f in files:
                    f.close()
            for name, data in {**run.lines, **run.blocks}.items():
                (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
            after = self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))
            lines, of_lines = got // line_bytes, total // line_bytes
            if stopped is not None:
                self._emit("scan", "stopped")
                raise Stopped(str(stopped), run.status, after, isinstance(stopped, Cancelled), captured[0], lines, of_lines,
                              home=isinstance(stopped, Cancelled) and getattr(run, "home", False)) from stopped
            more = {"sensor_speed": 1, "averaged": average} if wide else {}
            (out / "passes.json").write_text(json.dumps({"dpi": dpi, "passes": passes, "done": r["passes"], "gains": list(r["gains"]),
                                                         "table_level": list(scan_seq.FLAT[1]), **more}, indent=1) + "\n")
            if wide:
                self._develop_frames(out, run, passes, captured, paths, average)
            self._emit("scan", "done")
            return {**r, "frames": paths, "line_bytes": line_bytes, "lines": lines, "of_lines": of_lines, "after": after}
        finally:
            self._lock.release()

    # A strip without idle moves (optiscan/framescan.py `strip_preview`, `from_far_end`): written 2026-12-12, not
    # run on the scanner.

    @property
    def strip_open(self) -> bool:
        """The holder stands at the far end after strip_preview: strip_frames or strip_home follows."""
        return self._strip is not None and self._strip[0].open

    def _strip_part(self, out: Path, run, do, captured: list, lines: int, first: int = 0):
        """One part of a strip's run (`do`), its data into the files `captured` (of the passes numbered from `first`);
        the still lines of the calibration into `out`. Returns (result, lines got); raises Stopped as scan_frames does, and the run is then given up."""
        files = [open(path, "wb") for path in captured]
        total, got, r, stopped = lines * widescan.LINE_BYTES, 0, None, None

        def sink(number: int, data: bytes) -> None:
            nonlocal got
            files[number - first].write(data)
            got += len(data)
            self._emit("scan", "data", got=got, total=total)
            if self._cancel.is_set():
                raise Cancelled("cancelled")
            if self._eject_pressed():
                raise Cancelled(EJECT_PRESSED)

        run.frame_sink = sink
        self._emit("scan", "begin", total=total)
        try:
            r = do()
        except Aborted as e:
            stopped = e
        finally:
            for f in files:
                f.close()
        for name, data in {**run.lines, **run.blocks}.items():
            (out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
        if stopped is not None:
            self._strip = None
            after = self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))
            self._emit("scan", "stopped")
            raise Stopped(str(stopped), run.status, after, isinstance(stopped, Cancelled), captured[0], got // widescan.LINE_BYTES,
                          lines, home=isinstance(stopped, Cancelled) and getattr(run, "home", False)) from stopped
        return r, got // widescan.LINE_BYTES

    def strip_preview(self, out: Path, after_pass: bool = False) -> dict:
        """The preview of a strip that is then scanned from the far end: the calibration of a scan with both rows of
        the sensor (dark lines at the vendor's and at the longest exposure, open light), then the whole pass at 300
        dpi from the home sensor, after which the holder stays where the pass ended. pass.raw in `out` is the
        preview as `prescan` gives it (lines of 5184 pixels, the two rows averaged), made by
        optiscan/picture/wide.py. strip_frames goes on from there with the same calibration; strip_home brings the
        holder home without a scan. Until one of them the scanner is in no state anything else starts from."""
        self._enter(True)
        try:
            io, rq = self.io, start_seq.BREQUEST
            state = tuple(io.read_reg(reg, rq) for reg in calibrate.AFTER_LOAD_REGS)
            reg03, status = io.read_reg(0x03, rq), io.read_reg(0x101, rq)
            reason = (calibrate.after_pass_problem if after_pass else calibrate.after_load_problem)(state, reg03, status)
            if reason:
                raise Refused(reason)
            preview = framescan.strip_preview()
            run = self._wide_frames_class(io, None, [preview], sleep=self._sleep, clock=self._clock, lamp_on=reg03 == 0x30,
                                          after_pass=after_pass, dpi=3600, open_end=True)
            io.join()
            out.mkdir(parents=True, exist_ok=True)
            self._strip = None
            r, lines = self._strip_part(out, run, run.run, [out / "sensor.raw"], preview["lines"])
            self._strip = (run, out)
            from .picture import wide
            (out / "sensor.json").write_text(json.dumps(widescan.info(run), indent=1) + "\n")
            self._emit("scan", "develop")
            raw = wide.develop(out, report=lambda text: None, exposure=preview["exposure"], average=True, dpi=preview["dpi"])
            (out / "sensor.raw").unlink()
            # the white line of the front end as a pass of 5184 pixels has it, for optiscan/meter.py
            line = out / "white-line.bin"
            if line.exists() and line.stat().st_size == widescan.LINE_BYTES:
                import numpy as np
                pairs = np.frombuffer(line.read_bytes(), dtype="<u2").reshape(-1, 2, 3).astype(np.float32)
                line.write_bytes(np.rint(pairs.mean(axis=1)).astype("<u2").tobytes())
            self._emit("scan", "done")
            return {**r, "raw": raw, "lines": lines, "of_lines": preview["lines"], "position": framescan.far_end(),
                    "after": self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))}
        finally:
            self._lock.release()

    def strip_frames(self, out: Path, passes: list, average: bool = True) -> dict:
        """The passes of framescan.from_far_end (or any that begin with a "here" pass) after strip_preview, with its
        calibration: frame-N.raw in `out` as scan_frames writes them at sensor speed 1, passes.json, the still lines.
        The holder is home afterwards unless the last pass stays."""
        self._enter(True)
        try:
            if not self.strip_open:
                raise Refused("no strip is open: strip_preview comes first")
            run, before = self._strip
            status = self.io.read_reg(0x101, start_seq.BREQUEST)
            if status & (LOADER | MOTORENB):
                raise Refused("reg 0x101 reads %02x: the holder is not where the preview left it" % status)
            try:
                run._checked(list(passes), run.passes[-1])
            except ValueError as e:
                raise Refused(str(e)) from e
            out.mkdir(parents=True, exist_ok=True)
            paths = [out / f"frame-{n}.raw" for n in range(1, len(passes) + 1)]
            captured = [out / f"frame-{n}-sensor.raw" for n in range(1, len(passes) + 1)]
            of_lines = sum(p["lines"] for p in passes)
            r, lines = self._strip_part(out, run, lambda: run.more(passes), captured, of_lines, len(run.passes))
            if not run.open:
                self._strip = None
            (out / "passes.json").write_text(json.dumps({"dpi": 3600, "passes": passes, "done": r["passes"], "gains": list(r["gains"]),
                                                         "table_level": list(scan_seq.FLAT[1]), "sensor_speed": 1, "averaged": average,
                                                         "from_far_end": True}, indent=1) + "\n")
            self._develop_frames(out, run, passes, captured, paths, average)
            self._emit("scan", "done")
            return {**r, "frames": paths, "line_bytes": widescan.LINE_BYTES, "lines": lines, "of_lines": of_lines,
                    "after": self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))}
        finally:
            self._lock.release()

    def strip_home(self) -> dict:
        """The holder home from the far end without a scan (framescan.FramePasses.home_now)."""
        self._enter(True)
        try:
            if not self.strip_open:
                raise Refused("no strip is open: the holder is not at the far end")
            run, _ = self._strip
            self._strip = None
            try:
                r = run.home_now()
            except Aborted as e:
                after = self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))
                raise Stopped(str(e), run.status, after, isinstance(e, Cancelled)) from e
            return {"passes": r["passes"], "after": self._regs((*calibrate.AFTER_LOAD_REGS, 0x03, 0x101))}
        finally:
            self._lock.release()

    def _develop_frames(self, out: Path, run, passes: list, captured: list, paths: list, average: bool) -> None:
        """frame-N.raw of every frame-N-sensor.raw of a scan frame by frame at sensor speed 1 (optiscan/picture/wide.py),
        the sensor files removed once averaged. Nothing is sent to the scanner."""
        from .picture import wide  # numpy is needed only here
        (out / "sensor.json").write_text(json.dumps(widescan.info(run), indent=1) + "\n")
        self._emit("scan", "develop")
        for p, source, path in zip(passes, captured, paths):
            wide.develop(out, report=lambda text: None, sensor=source.name, out=path.name, exposure=p["exposure"], average=average,
                         reverse=bool(p.get("reverse")))
            if average:
                source.unlink()

    def eject(self) -> dict:
        """The eject of optiscan/quit.py: the quit move without the standby."""
        return self.quit(standby=False)

    def quit(self, standby: bool = True) -> dict:
        """The quit move of optiscan/quit.py: the holder out, the scanner to standby. `standby` False: the eject
        (quit.eject), after which the next holder is loaded without the scanner being switched off and on. From the
        state a scan leaves or, as the vendor's eject button, the state the load leaves (quit.after_load_problem)."""
        self._enter(True)
        try:
            io, rq = self.io, start_seq.BREQUEST
            read_state = lambda: dict(zip(quit_seq.AFTER_SCAN_REGS, (io.read_reg(reg, rq) for reg in quit_seq.AFTER_SCAN_REGS)))
            state = tuple(read_state().values())
            reason = quit_seq.after_scan_problem(state)
            # right after the load, no pass made: the eject only (the vendor's eject button); the standby quit from
            # there is in no recording
            after_load = not standby and bool(reason) and quit_seq.after_load_problem(state) is None
            if reason and not after_load:
                raise Refused(reason)
            if standby and start_seq.held(state[quit_seq.AFTER_SCAN_REGS.index(0x31)]):
                raise Refused("the Eject button of the scanner is held: let it go first")
            io.join()
            run = quit_seq.Quit(io, self._sleep, self._clock, standby=standby, after_load=after_load)
            self._emit("quit", "begin")
            try:
                r = run.run()
            except Aborted as e:
                self._emit("quit", "stopped")
                raise Stopped(str(e), run.status, read_state()) from e
            self._emit("quit", "done")
            return {**r, "after": read_state()}
        finally:
            self._lock.release()
