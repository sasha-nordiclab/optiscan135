"""The OpticFilm 135i from the command line: where it stands, by reads alone, and the vendor's steps for it.

A 135i is not writable as a whole (optiscan/plustek/models.py). Each step here (start, load, scan, eject, quit) is one of
the vendor's sequences written from an owner's recordings (docs/protocol.md, "The 135i's own sequences"), and is
sent only when

- the step is proven on a 135i or this build was made to try it (models.step_allowed, OPTISCAN_TRIAL);
- the state read just before is one a recording has that step start from (`stage`), with nothing written to find
  it out;
- QuickScan Plus is not running (checked by the caller, optiscan/__main__.py).

Every step is logged transfer by transfer in the format of the usbtrace recordings (optiscan/core/runlog.py) into the
run's directory, with a .json of what was read before and after and what the step measured: the owner's archive
of a trial is that directory. A step that stops (optiscan/plustek/chip/sequence.py: the motor stop is sent when a move or a
pass goes wrong) leaves the same files, with the reason.

On an owner's 135i start, load, scan at 1200 and 3600, eject and quit have run (2026-12-20); the scan with infrared, a scan
stopped in its pass, `out`, and the passes of optiscan/plustek/model135i/strip135i.py (2026-12-21); a scan after another one of
the session and after one that was stopped (the step "again" as well), the load after a scan and its eject ("reload"), the
scan at 7200 dpi ("ultra" as well) (2026-12-22). Written from recordings and never run: the scans at 600, 1800 and 2400 dpi.
`steps_needed` says which steps a request needs.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from optiscan.core import runlog
from optiscan.plustek import models
from optiscan.plustek.chip import session
from optiscan.plustek.chip.sequence import (
    BREQUEST,
    FEEDFSH,
    LAMP,
    LOADER,
    MOTORENB,
    REG32_135I_KEPT,
    REG32_135I_NO_HOLDER,
    SCANFSH,
    STATUS_IDLE,
    Aborted,
    Cancelled,
    same_unit,
)
from optiscan.plustek.sequences import load as load_seq, quit as quit_seq, scan as scan_seq, start as start_seq

from . import toggle

# What is read to tell the stage. The vendor's program reads the gpio and regs 0x37, 0x101 before its start, and
# regs 0x31, 0x100, 0x101 whenever it is idle; reg 0x32 before every use of the sensors. The others are what the
# sequences wrote last: no recording reads them here, so they are written down, and judged only where the first cannot
# tell: regs 0x01 and 0x33 for a scanner never started, 0x33 for a holder that is not in, the line period (0x7d-0x7f)
# for a scan at 7200 dpi in this session.
JUDGED = (0x37, 0x31, 0x32, 0x100, 0x101)
NOTED = (0x01, 0x02, 0x03, 0x09, 0x33, 0x7D, 0x7E, 0x7F)
NEVER_STARTED = {"001": 0x00, "033": 0x06}  # from power-on: eight reads on an owner's scanner, 2026-12-21; the start writes 22 and 8e
STANDBY_LOW = {True: 0x77, False: 0x7F}  # reg 0x31 as quit.Quit135i leaves it, with a holder and with none
REG31_AWAKE = 0xF7
REG32_LOADED = (0x05, 0x1D)  # after the load that follows a cold start, and a warm one
REG32_RELOADED = load_seq.REG32_135I_RELOADED  # after the load that follows a scan and its eject: as that scan left it
REG32_EJECTED = load_seq.REG32_135I_EJECTED  # after the eject that follows a scan
REG32_ASKED_AGAIN = tuple(v | load_seq.HOME_SENSOR[1] for v in (0x9D, *REG32_RELOADED))  # a load after that eject missed, and the loader's sensor selected again
NOT_TAKEN_IN = "the rollers did not take the holder: push it in until it stops and load it again"
REG32_AFTER_SCAN = load_seq.REG32_135I_SCANS  # after a scan, by its resolution
REG02_AFTER_SCAN = 0x30  # after the vendor's scans and our passes alike, whole or stopped (an owner's scanner, 2026-12-20 and 21)
DPIS = (600, 1200, 1800, 2400, 3600, 7200)
CUT_FROM_DPI = 6  # a scan is stopped no earlier than a sixth of an inch into its pass: 600 lines at 3600 dpi. The
# recorded stops are all far along the strip; a 135 stopped in its first lines, the holder still on the home sensor,
# reads differently afterwards (scan.STATUS_BACK_AT_ONCE), and no recording shows a 135i there.
# the stages each step starts from (`stage`); anywhere else it sends nothing
STARTS_FROM = {"start": ("cold", "warm", "warm, holder"), "load": ("started", "started, holder in", "started, holder", "started, holder out", "not taken in"), "scan": ("loaded",),
               "infrared": ("loaded",), "eject": ("loaded", "after scan", "scan stopped"),
               "quit": ("started", "started, holder", "loaded", "after scan", "scan stopped", "ejected", "started, holder out"),
               "out": ("cold, holder", "brought out", "started, holder"), "preview": ("loaded",)}  # "preview": optiscan/plustek/model135i/strip135i.py, the scanner tester's
SCANNED = ("after scan", "scan stopped")  # the holder home after a pass
# and the stages it starts from as well when another step is allowed too (steps_needed): {step: {stage: that step}}.
# "frames": the passes of a strip from the home sensor (optiscan/plustek/model135i/driver135i.py).
STARTS_ALSO_FROM = {**{step: dict.fromkeys(SCANNED, "again") for step in ("scan", "infrared", "preview", "frames")},
                    "load": {"ejected": "reload"}}


def steps_needed(step: str, at: str | None = None, dpi: int = 3600) -> tuple:
    """The steps (models.STEPS) that must all be allowed for `step` from the stage `at` (`stage`) at `dpi`: the one place
    that says so, for this module, optiscan/plustek/model135i/driver135i.py and the scanner tester."""
    also = STARTS_ALSO_FROM.get(step, {}).get(at)
    return (step, *((also,) if also else ()), *(("ultra",) if dpi > 3600 else ()))


def step_missing(model, step: str, at: str | None = None, dpi: int = 3600, environ=None) -> str | None:
    """The first of `steps_needed` that this build may not send to `model`, or None."""
    return next((s for s in steps_needed(step, at, dpi) if not models.step_allowed(model, s, environ)), None)


def starts_from(step: str, model=models.OF135I, environ=None) -> tuple:
    """The stages `step` starts from in this build: STARTS_FROM ("frames", not there, as "preview") and what other
    allowed steps add to it."""
    return STARTS_FROM.get(step, STARTS_FROM["preview"]) + tuple(at for at in STARTS_ALSO_FROM.get(step, {}) if not step_missing(model, step, at, environ=environ))


SETTLE_READS, SETTLE_SECONDS = 50, 0.1  # how long the load waits for a holder that is still being pushed
WAITING_MS, MOST_WAITING = 100, 8  # reads of the interrupt endpoint that find what lies there unread, and how many at most
AFTER_7200 = "a scan at 7200 dpi was made in this session: no recording loads a holder after one; quit, then start"


class Refused(Exception):
    """Nothing was sent."""


def read_state(io) -> dict:
    state = {"gpio": io.read_gpio(BREQUEST)}
    state.update({"%03x" % reg: io.read_reg(reg, BREQUEST) for reg in JUDGED + NOTED})
    return state


def line_period(state: dict) -> int | None:
    """Regs 0x7d-0x7f of a `read_state`; None where they were not read."""
    return None if "07f" not in state else state["07d"] << 16 | state["07e"] << 8 | state["07f"]


def loaded_again(state: dict) -> bool:
    """Whether a scanner whose stage is "loaded" was loaded after a scan of the same session and its eject
    (load.Reload135i): its next scan is calibrated as a later one (calibrate.FrontEnd.loaded_again), and it is ejected and
    closed on the scan's clock (quit.Quit135i `loaded_again`)."""
    return state["032"] in REG32_RELOADED


def calibration(state: dict) -> dict:
    """The calibration a scan of any kind is sent from a `read_state`: {"after_pass", "loaded_again"}, the first for
    scan.Scan, toggle.ToggleScan and framescan.FramePasses as an argument, the second to be set on what they make. A
    ValueError with the reason where the stage is none a scan starts from, or where a calibration was given up on its way
    (reg 0x02 not as a pass leaves it: 30 after all of ours and the vendor's)."""
    name, why = stage(state)
    if name not in ("loaded", *SCANNED):
        raise ValueError('the holder is not loaded: the scanner reads as "%s"%s' % (name, ": " + why if why else ""))
    if name in SCANNED and state["002"] != REG02_AFTER_SCAN:
        raise ValueError("reg 0x02 = %02x: the scanner is not as a pass leaves it, and no recording scans from there; eject the holder" % state["002"])
    return {"after_pass": name in SCANNED, "loaded_again": name == "loaded" and loaded_again(state)}


def stage(state: dict) -> tuple[str, str]:
    """(name, why) from `read_state`. Names: "cold", "warm", "warm, holder" (a start is on record from there:
    start.start_kind_135i), "started" (after a start with no holder: push the holder in and load), "started,
    holder in" (the same start, the holder pushed in since and not taken in: what the load reads after the
    scanner's signal, load.AFTER_START_135I), "cold, holder" (just switched on with a holder in it: `out` brings it an
    inch out) and "brought out" (an inch out from there: `out` once more; in the recording and on the owner's scanner
    it reads as "started, holder"), "started, holder" (after the start-up move, or after the eject of a
    session with no scan: push the holder in and load), "loaded" (`loaded_again` says after what), "after scan" (the
    holder home after a pass), "scan stopped" (home after a pass that was ended early), "not taken in" (a load whose
    rollers did not take the holder: it may be loaded again), "ejected" (after a scan and the eject: the load again, or
    the quit and then a start) and "other", with the reason nothing starts from there."""
    gpio, reg37, reg31, reg32, reg100, reg101 = (state[k] for k in ("gpio", "037", "031", "032", "100", "101"))
    if reg101 & MOTORENB:
        return "other", "the motor is running (reg 0x101 bit 0)"
    asleep = not reg31 & 0x80  # the standby bit low: just switched on, or closed by the program
    # regs 0x37 and 0x31 are judged without the pins that differ from unit to unit (sequence.UNIT_PINS)
    awake = same_unit(0x31, reg31, REG31_AWAKE)
    lamp_off, not_in = reg101 & ~LAMP, state.get("033", 0) & 0x80
    selected = REG32_EJECTED & ~load_seq.HOME_SENSOR[1]
    if not_in and awake and (lamp_off == STATUS_IDLE and reg32 in REG32_LOADED
                             or lamp_off | SCANFSH == STATUS_IDLE and reg32 in (selected, *REG32_RELOADED)):
        # the load writes reg 0x33 = 0e as its last step and the start 8e: an owner's 135i, 2026-12-20
        # four times on 2026-12-21, each a holder the rollers had not taken: it stands where it stood before the load
        return "not taken in", NOT_TAKEN_IN
    if not_in and awake and state.get("002") == load_seq.REG02_135I_STOPPED and reg32 | 0x04 in REG32_ASKED_AGAIN and lamp_off | LOADER | SCANFSH == STATUS_IDLE:
        # the same with the loader's sensor selected again (load.LoaderSensor135i), and nobody pushed: the wait ran out or was
        # given up. The holder may have been taken out since. Without a scan in the session: "started, holder in" below
        return "not taken in", NOT_TAKEN_IN
    if gpio in (0x00, 0x01) and same_unit(0x37, reg37, start_seq.COLD_135I[0x37]) and reg101 == start_seq.COLD_135I[0x101] | LOADER:
        return "cold, holder", "just switched on with a holder in it: bring it out, or take it out"
    if all(state.get(reg) == value for reg, value in NEVER_STARTED.items()) and reg101 != start_seq.COLD_135I[0x101]:
        # a third unit reads d0 from power-on where the others read 40 (2026-12-20, "open")
        if reg101 == start_seq.STATUS_NO_HOLDER and gpio in (0x00, 0x01) and same_unit(0x37, reg37, start_seq.COLD_135I[0x37]):
            return "cold", ""
        return "other", "never started since it was switched on, and regs 0x37 = %02x and 0x101 = %02x are on no recording of that" % (reg37, reg101)
    if asleep or reg101 & ~LOADER == start_seq.COLD_135I[0x101]:
        try:
            kind = start_seq.start_kind_135i(gpio, reg37, reg101, reg31)
        except ValueError as e:
            return "other", str(e)
        if kind != "cold" and not same_unit(0x31, reg31, STANDBY_LOW[kind == "warm, holder"]):
            return "other", "reg 0x31 = %02x: not as the quit leaves a scanner" % reg31
        return kind, ""
    # after a start the program reads nothing until the holder is pushed in: only regs 0x32 and 0x101 are known
    # bits 3 and 4 of reg 0x32 as a session left them; bit 6 set with no holder at the slot on a third unit (its
    # program polls it), clear on the first
    if reg101 == start_seq.STATUS_NO_HOLDER and reg32 & ~(REG32_135I_KEPT | REG32_135I_NO_HOLDER) == start_seq.PINS_135I[False][1]:
        return "started", ""
    # the holder pushed in before the load was asked for (an owner's scanner, 2026-12-19): the signal waits unread
    pins = same_unit(0x31, reg31, start_seq.PINS_135I[True][0])
    if reg101 == STATUS_IDLE and pins and reg32 & ~REG32_135I_KEPT == start_seq.PINS_135I[True][1] and reg100 == 0xF0:
        return "started, holder in", ""
    # the eject after a scan, the holder at the slot or taken out since (an owner's scanner, 2026-12-21; e8, or e0 with the
    # holder out, after a scan that was stopped: two recordings of the second owner's)
    if not_in and reg101 | LOADER | SCANFSH == STATUS_IDLE | FEEDFSH:
        if reg32 | 0x04 == REG32_EJECTED:
            return "ejected", ""
        if reg32 | 0x04 == load_seq.REG32_135I_WARM and load_seq.on_scan_clock(line_period(state)):
            return "ejected", AFTER_7200
    if reg101 == STATUS_IDLE | FEEDFSH and reg32 == load_seq.REG32_135I_WARM:
        return "started, holder", ""
    if reg101 == STATUS_IDLE | FEEDFSH and pins and (reg32 | 0x04) & ~REG32_135I_KEPT == start_seq.PINS_135I[True][1]:
        return "brought out", ""
    # "started, holder" with the holder taken out to be pushed in again (an owner's scanner, 2026-12-21; reg 0x100 = 70)
    if reg101 == STATUS_IDLE & ~LOADER | FEEDFSH and not_in and reg32 | 0x04 == load_seq.REG32_135I_WARM:
        return "started, holder out", ""
    if not awake or reg100 != 0xF0:  # the idle reads of the program with a holder inside
        return "other", "regs 0x31 = %02x and 0x100 = %02x are on no recording of an idle scanner" % (reg31, reg100)
    if (lamp_off == STATUS_IDLE and reg32 in REG32_LOADED or lamp_off | SCANFSH == STATUS_IDLE and reg32 in REG32_RELOADED
            and state.get("002") == load_seq.REG02_135I_MOVED_HOME):  # as the load's way back leaves it; a calibration given up reads otherwise
        return "loaded", ""
    if lamp_off == STATUS_IDLE | FEEDFSH and reg32 in REG32_AFTER_SCAN:
        return "after scan", ""
    if lamp_off == scan_seq.STATUS_BACK_CUT and reg32 in REG32_AFTER_SCAN:
        return "scan stopped", ""
    return "other", "regs 0x32 = %02x and 0x101 = %02x together are on no recording" % (reg32, reg101)


class Run:
    """One step on one scanner: the checks, the log, the files."""

    split = True  # pass.raw and infrared.raw are made of a scan with infrared; the scanner tester keeps the lines as they came
    before: dict = {}  # `read_state` before the step under way

    def __init__(self, io, out: Path, sleep=time.sleep, clock=time.monotonic, say=print, environ=None):
        self.io, self.out, self.sleep, self.clock, self.say, self.environ = io, Path(out), sleep, clock, say, environ

    def _begin(self, step: str, wanted: tuple) -> tuple:
        """The gate and the state check, then the log. Returns (logged io, state, stage)."""
        model = self.io.model
        if not models.step_allowed(model, step, self.environ):
            raise Refused(models.STEP_REFUSED % (model.name, step))
        self.out.mkdir(parents=True, exist_ok=True)
        logged = runlog.Logged(self.io, self.out / time.strftime(f"usb-%Y%m%d-%H%M%S-{step}.log"), self.clock)
        try:
            state = read_state(logged)
        except BaseException:
            logged.close()
            raise
        name, why = stage(state)
        logged.note("stage %s %s" % (name, why))
        if name not in wanted:
            logged.close()
            also = STARTS_ALSO_FROM.get(step, {}).get(name)
            raise Refused("the scanner is not where `%s` starts from (%s): it reads as \"%s\"%s"
                          % (step, ", ".join(wanted), name, "; " + models.STEP_REFUSED % (model.name, also) if also else ": " + why if why else ""))
        logged.step = step
        return logged, state, name

    def _end(self, step: str, logged, before: dict, result: dict | None, stopped: Exception | None, status) -> dict:
        try:
            try:
                after = read_state(logged)
            except Exception as e:  # the scanner gone: the files still say what happened
                after = {"error": str(e)}
        finally:
            logged.io.step = None  # the gate closes behind every step, however it ended
            logged.close()
        report = {"model": self.io.model.name, "step": step, "written": runlog.written_by(), "log": logged.path.name, "before": before, "after": after,
                  "stage_after": stage(after)[0] if "error" not in after else None,
                  "stopped": str(stopped) if stopped else None, "status": [list(pair) for pair in status],
                  **{k: v for k, v in (result or {}).items() if isinstance(v, (int, float, str, bool, list, tuple, type(None)))}}
        (self.out / f"{step}.json").write_text(json.dumps(report, indent=1))
        return report

    def _run(self, step: str, wanted: tuple, make, prepare=None) -> dict:
        logged, before, name = self._begin(step, wanted)
        self.before = before
        run, result, stopped = None, None, None
        try:
            if prepare:
                prepare(logged, name)
            run = make(logged, name)
            result = run.run()
        except Aborted as e:
            logged.note("stopped: %s" % e)
            if isinstance(e, Cancelled) and getattr(run, "home", False):  # as it was asked to, and the holder is back
                result = {"cancelled": str(e)}
            else:
                stopped = e
        except BaseException as e:  # a USB error, a protocol error, Ctrl-C: the step ends, its files say how, then it goes on up
            logged.note("failed: %r" % e)
            self._end(step, logged, before, result, e, run.status if run else [])
            raise
        report = self._end(step, logged, before, result, stopped, run.status if run else [])
        if stopped:
            raise Stopped(str(stopped), report)
        return {**(result or {}), **report}

    def _from(self, step: str) -> tuple:
        return starts_from(step, self.io.model, self.environ)

    # the steps

    def start(self) -> dict:
        def prepare(io, name):
            io.open_like_vendor()
            self.sleep(start_seq.PAUSE_AFTER_OPEN)

        r = self._run("start", self._from("start"),
                      lambda io, name: start_seq.ColdStart135i(io, self.sleep, self.clock), prepare)
        return r

    def out_(self) -> dict:
        """A holder left inside, an inch out (start.BringOut135i): from power-on, then again from where that leaves it."""
        def prepare(io, name):
            if name != "cold, holder":
                io.join()
            else:
                io.open_like_vendor()
                self.sleep(start_seq.PAUSE_AFTER_OPEN)

        return self._run("out", self._from("out"), lambda io, name: start_seq.BringOut135i(
            io, self.sleep, self.clock, again=name != "cold, holder"), prepare)

    def load(self, wait_seconds: float, wait=None) -> dict:
        """`wait(io, seconds, found)`: another wait for the insert signal than load.wait_for_insert (one that can be
        cancelled: optiscan/plustek/model135i/driver135i.py; or one that knows of a push already).

        What waits unread on the interrupt endpoint is let go first: a load follows a push that comes while it waits. The
        start leaves such a byte by its own move (VueScan's log of 2026-12-17, "open", 4 ms after its last write), and of
        the loads of an owner's scanner 6 of the 19 that went by a waiting byte were not taken by the rollers, none of the
        6 that went by a new one (2026-12-19 to 21): the hand was gone. So a holder that stands in the slot already has to be
        taken out and pushed in again. Which load follows is told by the state read then (load.form_135i)."""
        wait = wait or (lambda io, seconds, found=None: load_seq.wait_for_insert(io, seconds, self.clock, found=found))

        form: dict = {}

        def prepare(io, name):
            io.join()
            if name == "ejected" and not self.before["032"] & 0x80:
                raise Aborted("before any write: " + AFTER_7200)
            if name == "not taken in" and not self.before["032"] & load_seq.HOME_SENSOR[1]:  # else it is selected from the last time
                load_seq.LoaderSensor135i(io, self.sleep, self.clock).run()
            for _ in range(MOST_WAITING):
                if io.read_interrupt(WAITING_MS) is None:
                    break
            empty = name == "started"  # else the holder is at the slot, or was
            ask = ("push the holder in until it stops" if empty else "take the holder out and push it in again until it stops" if name == "started, holder in"
                   else "push the holder in until it stops; if nothing happens, take it out and push it in again")
            self.say(f"{ask} (waiting {wait_seconds:.0f} s for the scanner's signal)")
            # for a unit that sends no byte (load.wait_for_insert): a holder at the slot counts as pushed in where there was
            # none, and only one taken out and put back where one stood
            if not wait(io, wait_seconds, load_seq.holder_at_slot if empty else load_seq.HolderPutBack()):
                raise Aborted("before any write: no insert signal came")
            self.sleep(load_seq.PAUSE_AFTER_SIGNAL)
            for _ in range(SETTLE_READS):  # a holder still being moved reads otherwise for a moment (twice, 2026-12-21)
                state = tuple(io.read_reg(reg, BREQUEST) for reg in load_seq.AFTER_START_REGS)
                try:
                    form.update(load_seq.form_135i(state, line_period(self.before)))
                    return
                except ValueError as e:
                    reason = str(e)
                if not load_seq.being_moved_135i(state):
                    break
                self.sleep(SETTLE_SECONDS)
            raise Aborted("before any write: " + reason)

        return self._run("load", self._from("load"), lambda io, name: load_seq.load_135i(io, self.sleep, self.clock, **form), prepare)

    def scan(self, dpi: int = 3600, on_data=None, infrared: bool = False, cancelled=None, stop_at: float | None = None) -> dict:
        """The vendor's scan into pass.raw of the run's directory. `infrared`: its scan with infrared
        (optiscan/plustek/model135i/toggle.py, 3600 only): the lines as they come into toggle.raw, an infrared and a colour line in
        turn, of which pass.raw and infrared.raw are made afterwards (optiscan/picture/infrared.py). At 7200 a line has the
        10512 pixels of both rows of the sensor, and the pass is 4.6 GB in nine minutes.

        The first scan of a session is not sent quite what a later one is (session.later); which this is the state says.

        `cancelled()` true, or the part `stop_at` of the pass read: the pass is ended as the vendor's program ends one
        (scan.Scan._cancelled_home; three recordings), the chip brings the holder home and the result has
        "cancelled", with the lines read so far in the file. It is asked with every piece of data, so a stop wished
        for during the calibration comes at the start of the pass, CUT_FROM_DPI into it."""
        step = "infrared" if infrared else "scan"
        if infrared and dpi != 3600:
            raise Refused("a 135i's scan with infrared is on record at 3600 dpi only")
        if dpi not in DPIS:
            raise Refused(f"a 135i is scanned at {', '.join(map(str, DPIS[:-1]))} or {DPIS[-1]} dpi: no recording has {dpi}")
        missing = step_missing(self.io.model, step, dpi=dpi, environ=self.environ)
        if missing:
            raise Refused(models.STEP_REFUSED % (self.io.model.name, missing))
        shape = session.shape(self.io.model, dpi, toggle=infrared)
        total, got, raw = shape.lines * shape.line_bytes, [0], self.out / ("toggle.raw" if infrared else "pass.raw")
        least = dpi // CUT_FROM_DPI * (2 if infrared else 1) * shape.line_bytes
        runs, files, full = [], [], []
        from optiscan.plustek.driver import DiskFull, close_all, room_problem, written  # not at the head: it needs more than a step does

        # the infrared scan is written twice: the lines as they come, and the two pictures made of them
        folder = next((p for p in (self.out, *self.out.parents) if p.exists()), self.out)
        if reason := room_problem(folder, total * (2 if infrared and self.split else 1)):
            raise Refused(reason)

        def sink(data: bytes) -> None:
            if not full:
                try:
                    if not files:
                        files.append(open(raw, "wb"))  # with the first data: a refused scan leaves no file
                    written(files[0], data)
                except (OSError, DiskFull) as e:  # no more is kept, and the pass is ended where the person's stop may end it
                    full.append(e if isinstance(e, DiskFull) else DiskFull("cancelled; the scan cannot be written (%s)" % (e.strerror or e)))
            got[0] += len(data)
            if on_data:
                on_data(got[0], total)
            if full and least <= got[0] < total:
                raise full[0]
            if got[0] < total and got[0] >= least:
                if cancelled and cancelled():
                    raise Cancelled("ended at the person's wish")
                if stop_at is not None and got[0] >= total * stop_at:
                    raise Cancelled("ended on purpose")

        def make(io, name):
            io.join()
            lamp_on = bool(io.read_reg(0x101, BREQUEST) & LAMP)
            try:
                how = calibration(self.before)
            except ValueError as e:
                raise Aborted(f"before any write: {e}") from e
            if infrared:
                run = toggle.ToggleScan(io, sink, self.sleep, self.clock, lamp_on=lamp_on, after_pass=how["after_pass"])
            else:
                run = scan_seq.Scan(io, sink, self.sleep, self.clock, lamp_on=lamp_on, dpi=dpi, after_pass=how["after_pass"])
            run.loaded_again = how["loaded_again"]
            runs.append(run)
            return run

        try:
            r = self._run(step, self._from(step), make)
        finally:
            close_all(files)
            if full:
                got[0] = raw.stat().st_size if raw.exists() else 0  # what of it is in the file
            for run in runs:
                for name, data in {**run.lines, **run.blocks}.items():
                    (self.out / (name.replace(",", "").replace(" ", "-") + ".bin")).write_bytes(data)
                (self.out / "pass.json").write_text(json.dumps({
                    "model": self.io.model.name, "written": runlog.written_by(), "dpi": dpi, "line_pixels": shape.line_pixels,
                    "lines": got[0] // shape.line_bytes // (2 if infrared else 1), "of_lines": shape.lines // (2 if infrared else 1),
                    **({"infrared": "toggle"} if infrared else {})}, indent=1))
        lines = got[0] // shape.line_bytes
        if full:
            r = {**r, "cancelled": str(full[0]), "disk_full": True}
        split = None
        if infrared and lines >= 2 and self.split and not full:
            try:  # the scan is on disk in any case: where numpy is missing (the scanner tester) toggle.raw is all
                import numpy as np

                from optiscan.picture import infrared as picture

                both = np.memmap(raw, dtype="<u2", mode="r")[: lines // 2 * 2 * shape.line_pixels * 3].reshape(-1, shape.line_pixels, 3)
                split = picture.write_toggle(both, self.out)
                del both
            except Exception as e:
                self.say(f"the lines are in {raw.name}; they were not split into pass.raw and infrared.raw ({type(e).__name__}: {e})")
        return {**r, "raw": str(self.out / "pass.raw") if split or not infrared else str(raw), "lines": lines, "of_lines": shape.lines}

    def _after(self, name: str) -> dict:
        """What Quit135i has to know of the scans of this session: on whose clock its move is made, what reg 0x101 reads."""
        again = name == "loaded" and loaded_again(self.before)
        after = again or name in SCANNED
        return {"after_scan": after, "loaded_again": again, "cut": after and not self.before["101"] & SCANFSH}

    def eject(self) -> dict:
        return self._run("eject", self._from("eject"), lambda io, name: quit_seq.Quit135i(
            io, self.sleep, self.clock, standby=False, **self._after(name)), lambda io, name: io.join())

    def quit(self) -> dict:
        def make(io, name):
            if name in ("ejected", "started, holder out"):
                return quit_seq.Quit135i(io, self.sleep, self.clock, ejected=True, holder=bool(io.read_reg(0x101, BREQUEST) & LOADER),
                                         cut=not self.before["101"] & SCANFSH)
            return quit_seq.Quit135i(io, self.sleep, self.clock, holder=name != "started", at_slot=name == "started, holder", **self._after(name))

        return self._run("quit", self._from("quit"), make, lambda io, name: io.join())


class Stopped(Exception):
    """A step ended early; `report` is what its .json holds."""

    def __init__(self, reason: str, report: dict):
        super().__init__(reason)
        self.report = report


# ---- the command line -----------------------------------------------------------------------------------------

def infrared_pass(io, out: Path, dpi: int, say=print, sleep=time.sleep, clock=time.monotonic) -> int:
    """`python -m optiscan infrared`: with the holder loaded, the 135's mechanics on a 135i (optiscan/plustek/model135i/driver135i.py,
    steps `preview` and `frames`): a preview to the far end, whose calibration takes the white lines of the
    infrared light too, then one pass back over the whole holder by that light alone at `dpi` along, and the chip
    brings the holder home. In `out`: preview/, infrared/ (the pass as it came, frame-1.raw), logs/, and
    infrared.raw with infrared.json: one value a pixel, the lines from the home end on, at `dpi` along.
    0 done, 5 stopped, 7 nothing sent. Over the whole holder not run on a scanner; over frames it has (2026-12-21 and 24)."""
    import numpy as np

    from optiscan.film import frames
    from optiscan.picture import infrared as picture
    from optiscan.plustek.driver import Refused as NotSent, Stopped as Halted, room_problem
    from optiscan.plustek.sequences import framescan, widescan

    from .driver135i import Driver135i

    driver = Driver135i.over(io, sleep=sleep, clock=clock)
    driver._adopt()
    driver.log_dir, driver.infrared_separate, previewed = out / "logs", True, False
    try:
        # room for both passes before the first, as Driver._recorded asks for each: the second is refused with the holder
        # at the far end otherwise
        folder = next((p for p in (out, *out.parents) if p.exists()), out)
        if reason := room_problem(folder, (session.pass_lines(framescan.PREVIEW_DPI) + session.pass_lines(3600) * dpi // 3600) * widescan.LINE_BYTES * 3 // 2):
            raise NotSent(reason, "disk")
        try:
            driver.strip_preview(out / "preview")
            previewed = True
            say("preview: done, the holder is at its far end")
            first = driver.strip_position
            lines = (first - framescan.LEAST_FIRST_LINE) // (3600 // dpi)
            whole = {"first_line": first, "lines": lines, "exposure": 1, "here": True, "reverse": True, "infrared": True, "dpi": dpi}
            r = driver.strip_frames(out / "infrared", [whole])
        finally:
            if driver.strip_open:  # whatever went wrong after the preview: nobody else brings the holder home
                driver.strip_home()
    except NotSent as e:
        say(f"the infrared pass was not made, the holder is home: {e}" if previewed else f"nothing sent: {e}")
        return 5 if previewed else 7
    except Halted as e:
        say(f"infrared stopped: {e}")
        say(f"the log of the run is in {out / 'logs'}")
        return 5
    width = session.LINE_BYTES // 6  # the lines are kept as the 135's: 5184 pixels (driver135i.widened)
    sent = np.memmap(out / "infrared" / "frame-1.raw", dtype="<u2", mode="r").reshape(-1, width, 3)
    picture.of_pass(sent, frames.shift(dpi), backward=True).tofile(out / picture.FILE)
    (out / "infrared.json").write_text(json.dumps({"dpi": dpi, "lines": int(sent.shape[0]), "line_pixels": width,
                                                   "first_line": first - sent.shape[0] * (3600 // dpi)}, indent=1))
    say(f"infrared: done, {sent.shape[0]} lines at {dpi} dpi" + (", %d lines of %d" % (r["lines"], lines) if r.get("lines") != lines else ""))
    say(f"infrared.raw and the log of the run are in {out}")
    return 0


def _hx(state: dict) -> str:
    return "  ".join(f"{k}={v:02x}" for k, v in state.items() if isinstance(v, int))


def _trail(status) -> str:
    return "reg 0x101: " + "  ".join(f"{v:02x} ({where})" for where, v in status)


def command(io, args, say=print, sleep=time.sleep, clock=time.monotonic) -> int:
    """`python -m optiscan <command>` with a 135i on USB. 0 done, 5 stopped, 7 nothing sent."""
    cmd = args.cmd
    if cmd == "stage":
        state = read_state(io)
        name, why = stage(state)
        say(_hx(state))
        say(f"stage: {name}" + (f" ({why})" if why else ""))
        return 0
    if cmd not in ("start", "load", "scan", "eject", "quit", "out", "session", "infrared"):
        say(f"`{cmd}` is not written for an {io.model.name}: start, load, scan, infrared, eject, quit, out, session and stage are")
        return 7
    out = getattr(args, "out", None) or Path("local/scans") / time.strftime("%Y%m%d-%H%M%S-135i")
    if cmd == "infrared":
        return infrared_pass(io, out, getattr(args, "dpi", 1800), say, sleep, clock)
    run = Run(io, out, sleep, clock, say)
    seen = [0]

    def progress(got: int, total: int) -> None:
        if got * 20 // total != seen[0] * 20 // total:
            say(f"pass: {got * 100 // total} %")
        seen[0] = got

    steps = {
        "start": run.start, "load": lambda: run.load(getattr(args, "wait", 60.0)),
        "scan": lambda: run.scan(getattr(args, "dpi", 3600), progress, bool(getattr(args, "infrared", False))),
        "eject": run.eject, "quit": run.quit, "out": run.out_,
    }
    order = ("start", "load", "scan", "quit") if cmd == "session" else (cmd,)
    if cmd == "scan" and not getattr(args, "keep", False):
        order = ("scan", "quit")
    for step in order:
        try:
            r = steps[step]()
        except Refused as e:
            say(f"nothing sent: {e}")
            return 7
        except Stopped as e:
            say(f"{step} stopped: {e}")
            say(_trail(e.report["status"]))
            say("after:  " + _hx(e.report["after"]))
            say(f"the log of the run is in {out}")
            return 5 if "before any write" not in str(e) else 7
        say(f"{step}: done" + (", move %.3f s" % r["move_seconds"] if r.get("move_seconds") else "")
            + (", %d lines of %d in %.1f s, holder back after %.1f s" % (r["lines"], r["of_lines"], r["pass_seconds"], r["return_seconds"]) if step == "scan" else ""))
        say(_trail(r["status"]))
        say("after:  " + _hx(r["after"]) + f"  (stage: {r['stage_after']})")
    say(f"the log of the run is in {out}")
    return 0
