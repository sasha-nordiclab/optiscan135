"""The driver of the OpticFilm 8200i Ai (07b3:1825) and of the 8300i (07b3:181f): sends the scan of optiscan/plustek/model8200i/of8200i.py
with the values of the model on USB, works out the calibration on the way, and stops the scanner when it does not
answer as in the owner's recordings.

Written from recordings. On two owners' 8200i's the start, scans at 600, 1200, 1800, 3600 and 7200, infrared at 1200 and 3600,
exposures 1.7 to 6.8, a stop, the start of a scanner started before and the way home have run (2026-12-20 to 22); on one owner's
8300i the start, 1200, 3600, infrared, exposure 2 and a stop (2026-12-26). A command is
sent only where its step has run on that model or the environment names it (models.step_allowed, OPTISCAN_TRIAL), which the
scanner tester does for the one command the owner started (tools/tester/drive.py).

    look     reads registers, writes nothing
    start    makes the scanner ready, by the step its state asks for (`start_step`): the block a program sends first
             (nothing moves), the same to a scanner started before, or the carriage's way home first
    scan     a whole scan; `stop_at` ends the pass early the way the recorded cancel does

When something is wrong:
- in a pass, the pass is ended as the recorded cancel ends it and the chip brings the carriage home;
- in another move, the motor is stopped the way the program stops it at the reference (reg 0x02 = 08, a feed of one
  step). The carriage then stands away from home. Switching the scanner off and on brings it back (an owner's,
  2026-12-20), and an 8200i's comes home by the block VueScan sent after a cut pass (of8200i.way_home; ran 2026-12-22 on an
  Ai, from beside the home sensor, not from farther away). The one step at the start of a scan is enough to take an 8200i's carriage off its sensor (15 of 16 runs), so
  nothing ends on purpose there, and a Stop asked for in the calibration is said to wait (`STOPPING`);
- after a USB failure the same is tried once; a scanner that is gone takes nothing more.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

import usb.core

from optiscan.core import runlog
from optiscan.plustek import models
from optiscan.plustek.chip import afe, shading
from optiscan.plustek.chip.sequence import (
    BREQUEST,
    BUFEMPTY,
    LAMP,
    LOADER as HOME,
    MOTORENB,
    MTRPWR,
    REG_STATUS,
    START,
    Aborted,
    Bulk,
    Cancelled,
    UsbFailed,
    emergency_stop,
)
from optiscan.plustek.chip.session import BulkIn, Wait, _w
from optiscan.plustek.chip.usbio import ProtocolError
from optiscan.plustek.driver import DiskFull, close_all, room_problem, written
from optiscan.plustek.model135i.of135i import Refused, Stopped

from . import of8200i as m

STEP = {"start": "8200i-start", "scan": "8200i-scan", "infrared": "8200i-infrared", "restart": "8200i-restart", "home": "8200i-home", "fine": "8200i-fine"}
# the stages each step starts from (`stage`); anywhere else it sends nothing
STARTS_FROM = {"8200i-start": ("not started",), "8200i-scan": ("ready",), "8200i-infrared": ("ready",), "8200i-fine": ("ready",),
               "8200i-restart": ("ready",), "8200i-home": ("away", "moving"),
               "8300i-start": ("not started",), "8300i-scan": ("ready",), "8300i-infrared": ("ready",)}
# registers that hold these values once `start` was sent, and through every scan; reg 0x0b is the model's (Profile.started)
STARTED = {0x16: 0x27, 0x17: 0x0C, 0x30: 0x6F, 0x34: 0x80}
READ = (0x0B, *STARTED, 0x01, 0x02, 0x03, 0x06, 0x31, 0x32, 0x33, 0x37, 0x100, 0x101)
SCANNING = 0x01                       # reg 0x100: the chip's scan runs
FEEDFSH = 0x20                        # reg 0x101: the feed is over
SIGNAL = 0x8E, 0x0021                 # the interrupt's byte by a control read, as the 8300i's logs take it

# Limits in seconds; the recorded times stand beside the waits in of8200i.py
NO_START, DATA_LIMIT, END_LIMIT, STEP_LIMIT = 0.5, 2.0, 1.0, 0.5
REFERENCE_EARLY, REFERENCE_LATE = 0.6, 1.6   # an earlier 04 is not the reference; 1.6 s are some 3 mm past it
STOP_LIMIT, HOME_LIMIT = 0.5, 8.0
COMES_HOME_LIMIT = 10.0                      # the start-up block brought the carriage home from near the far end in 6.0 s
CHUNK = 1 << 18
DATA_TIMEOUT_MS = 5000
WINDOWS = dict(m.OF8200I.windows)            # an 8200i's; `windows` gives a model's
KEEP_LINES = 6                               # runs of the editor's log folder that keep their calibration lines (`tidy`)
SWITCH_OFF = "Switch the scanner off, wait 30 s, switch it on."
LEFT_ON = ("another program left the scanner started with its lamp on (reg 0x101 = %02x), and none of our scans begins there: `start` "
           "it again, or switch it off, wait 30 s, switch it on")
HANGS = "the chip hangs (it neither moves nor makes lines). " + SWITCH_OFF
STOPPING = "Stopping: the carriage has to come home first"
ON_PURPOSE = "ended on purpose"              # by `stop_at`: a trial, whose cut pass is kept
CALIBRATION_BLOCKS = 7                       # five single lines, the dark lines, the white ones; what is read next is the pass


def profile(io) -> m.Profile:
    """The values of the scanner on USB (an 8200i's for one this driver has none of, which `Run` refuses)."""
    return m.PROFILES.get(io.model.product_id, m.OF8200I)


def windows(model) -> dict:
    """The window scanned at each dpi by a scanner of `model` (models.Model)."""
    return m.PROFILES[model.product_id].windows if model.product_id != m.PRODUCT_ID else WINDOWS


def not_recorded(model, dpi: int, exposure: float = 1, infrared: bool = False) -> str:
    """What of a scan is on no recording of the model and has not run on one, in words ("exposure 1.8"), or ""."""
    return m.not_recorded(dpi, exposure, infrared, m.PROFILES[model.product_id])


def firmware(io) -> str:
    """What the scanner says of its version over USB: 20241113 on the 8300i of the logs, whose reg 0x36 = 1c is ours. Others
    are said to start with 04 there. It goes into the log and refuses nothing: on one of them 04 changed no level."""
    try:
        return f"{io.dev.bcdDevice:04x} {io.dev.serial_number}"
    except (AttributeError, ValueError, usb.core.USBError) as e:
        return f"not read ({type(e).__name__})"


def feed_limit(steps: int) -> float:
    """Half as long again as the recorded feeds took (0.083 s for each thousand steps and 0.08 s to get up to speed)."""
    return 1.5 * (0.1 + steps * 0.083 / 1000)


def read_state(io) -> dict:
    """The registers a stage is told from, and "product", the scanner they are of. The gpio and index 18 were never asked
    on an 8300i: what they answer is written down, and one that does not answer is left out."""
    of = profile(io)
    state = {"product": of.product_id}
    asked = {"gpio": lambda: io.read_gpio(of.requests[1])}
    if not of.judged:
        asked["index18"] = lambda: io.control_in(0x8E, 0x0018, 1, of.requests[1])[0]
    for name, ask in asked.items():
        try:
            state[name] = ask()
        except (usb.core.USBError, ProtocolError, IndexError):  # the last: an empty reply
            if of.judged:
                raise
    state.update({"%03x" % reg: io.read_reg(reg, of.requests[0]) for reg in READ})
    return state


def _hangs(status: int, reg02: int) -> bool:
    """The state one 8300i was left in: a line started with the motor's power off, whose one step never ends (reg 0x101 = c9)."""
    return bool(status & MOTORENB and status & BUFEMPTY) and not status & FEEDFSH and not reg02 & MTRPWR


def stage(state: dict) -> tuple[str, str]:
    """(name, why): "not started" (just switched on, or left by another program), "ready", "away" (the carriage not at
    home, whatever the other registers say: no scan starts from there, and the start-up block would set the motor off;
    every scanner just switched on read home, 4c), "moving"."""
    of = m.PROFILES[state.get("product", m.PRODUCT_ID)]
    if state["101"] & MOTORENB:
        if _hangs(state["101"], state["002"]):
            return "moving", "reg 0x101 = %02x with the motor's power off: %s" % (state["101"], HANGS)
        return "moving", "the motor is running (reg 0x101 bit 0)"
    if not state["101"] & HOME:
        return "away", "the carriage is not at home (reg 0x101 = %02x)" % state["101"]
    if state["00b"] not in of.started or never_started(state):
        return "not started", ""
    return "ready", ""


def never_started(state: dict) -> bool:
    """Whether nobody has sent this scanner its registers since it was switched on: they hold their values until then,
    also after a way home that was given up."""
    return any(state["%03x" % reg] != value for reg, value in STARTED.items())


def start_step(state: dict) -> tuple[str | None, str]:
    """(step, why): the step that makes a scanner in this state ready (`Run.start` sends it), or None and what to do
    instead. Whether the step may be sent is models.step_allowed's to say.

    An 8200i that reads "ready" may be started again: all 11 opens of VueScan on Windows send that block to a scanner
    started before, at home with its motor off. From "away" and "moving" the way home is on record for an 8200i; it is
    sent only when the chip's own scan is over (reg 0x100 bit 0), for the recording does not say whether that one was:
    VueScan read nothing but reg 0x03 before it."""
    of, (name, why) = m.PROFILES[state.get("product", m.PRODUCT_ID)], stage(state)
    key = models.KEYS[of.product_id]
    if name == "not started":
        return f"{key}-start", ""
    if name == "ready":
        step = f"{key}-restart"
        return (step, "") if step in models.STEPS else (None, "the scanner is started already: scan")
    step = f"{key}-home"
    if step not in models.STEPS:
        return None, why if HANGS in why else f"{why}. {SWITCH_OFF}"
    if _hangs(state["101"], state["002"]):
        return None, why
    if state["100"] & SCANNING:
        return None, f"the scanner is still in a scan (reg 0x100 = {state['100']:02x}). {SWITCH_OFF}"
    return step, ""


def first_calibration(window: m.Window, infrared: bool) -> m.Calibration:
    """Stands in for what is not measured yet: the same transfers, none of them sent before its values are there."""
    none, table = (0, 0, 0), bytes(len(shading.pack([(0, 0)] * (window.pixels * 3))[0]))
    return m.Calibration(none, none, none, None if infrared else none, none, None if infrared else none, table, table)


def _pixels(data: bytes) -> list:
    values = memoryview(data).cast("H")
    return list(zip(values[0::3], values[1::3], values[2::3]))


def _rows(data: bytes, line_bytes: int) -> list:
    return [memoryview(data)[i: i + line_bytes].cast("H") for i in range(0, len(data), line_bytes)]


class Measured:
    """The calibration as it grows with each block read."""

    def __init__(self, window: m.Window, infrared: bool, of: m.Profile = m.OF8200I):
        self.window, self.infrared, self.of = window, infrared, of
        self.cal, self.blocks, self.spans, self.zeroed, self.dark = first_calibration(window, infrared), [], None, None, None

    def add(self, data: bytes) -> None:
        self.blocks.append(data)
        n, raw = len(self.blocks), lambda codes: tuple(afe.offset_register(c) for c in codes)
        if n == 2:
            self.cal = self.cal._replace(pre_offsets=raw(self._zero(0, 1)[0]))
        elif n == 3:
            gains = tuple(m.gain_codes(_pixels(data)))
            if max(gains) >= afe.GAIN_CODE_MAX:
                raise Aborted("no light in the white line: the gain codes come out as %s" % (gains,))
            self.cal = self.cal._replace(gains=gains, pass_gains=None if self.infrared or not self.of.film_gain else tuple(m.film_gains(gains)))
        elif n == 5:
            self.zeroed, self.spans = self._zero(3, 4)
            if self.infrared:
                dark, white = None, m.infrared_offsets(self.zeroed, self.spans)
            else:
                dark, white = m.film_offsets(self.zeroed, self.spans)
            self.cal = self.cal._replace(offsets=raw(self.zeroed), dark_offsets=None if dark is None else raw(dark), white_offsets=raw(white))
        elif n == 6:
            self.dark = shading.level(_rows(data, self.window.line_bytes))
            self.cal = self.cal._replace(dark_table=shading.pack(m.dark_entries(self.dark))[0])
        elif n == 7:
            white = shading.level(_rows(data, self.window.line_bytes))
            self.cal = self.cal._replace(final_table=shading.pack(m.final_entries(self.dark, white, self.infrared, self.of))[0])

    def _zero(self, low: int, high: int) -> tuple:
        offsets, spans = m.zero_offsets(_pixels(self.blocks[low]), _pixels(self.blocks[high]))
        if min(spans) < 1000:  # 2548-3840 in the recordings
            raise Aborted("the black level does not follow the offsets: spans %s" % (spans,))
        return offsets, spans


class Sender:
    """Sends lists of transfers and does what stands between them."""

    def __init__(self, io, sleep=time.sleep, clock=time.monotonic):
        self.io, self.sleep, self.clock, self.of = io, sleep, clock, profile(io)
        self.status: list = []
        self.where, self.reg02, self.in_pass, self.wrote = "before any write", 0, False, False
        self.look = lambda: None    # called again and again while it waits
        self.asks = True            # index 18, on a model that was never asked it

    def read(self, reg: int) -> int:
        value = self.io.read_reg(reg, self.of.requests[0])
        if reg == REG_STATUS and (not self.status or self.status[-1][1] != value):
            self.status.append((self.where, value))
        return value

    def write(self, op) -> None:
        motor = scan = False
        if op.value == 0x83:
            for reg, value in zip(op.data[0::2], op.data[1::2]):
                motor, scan = motor or (reg == 0x0F and value == 1), scan or (reg == 0x01 and bool(value & 1))
                if reg == 0x02:
                    self.reg02 = value
        self.wrote = True
        request = self.of.requests[0 if op.value & 0xFF in (0x82, 0x83) else 1]
        self.io.control_out(op.value, op.index, op.data, allow_motor_start=motor, allow_scan_start=scan,
                            **({} if request == BREQUEST else {"brequest": request}))

    def until(self, what: str, limit: float, done) -> int:
        """Reads the status until `done(status)`; past the limit the run is aborted."""
        self.where, t0 = what, self.clock()
        while True:
            self.look()
            status = self.read(REG_STATUS)
            if done(status):
                return status
            if self.clock() - t0 > limit:
                raise Aborted("%s: not within %.1f s, reg 0x101 = %02x%s"
                              % (what, limit, status, ": " + HANGS if _hangs(status, self.reg02) else ""))

    def uploaded(self) -> None:
        if not self.of.judged:  # the logs send the next transfer at once; the answer is wanted in the log of the run
            if self.asks:
                try:
                    self.io.control_in(0x8E, 0x0018, 1, self.of.requests[1])
                except usb.core.USBError:
                    self.asks = False
            return
        for _ in range(256):
            reply = self.io.control_in(0x8E, 0x0018, 1, BREQUEST)
            if reply and not reply[0] & 0x0C:
                break
        if reply != b"\x02":
            raise Aborted("%s: table upload answered %s" % (self.where, reply.hex()))

    def signal(self, early: float, late: float) -> None:
        """The carriage's 04, counted from the start of the motor: from the interrupt endpoint, on an 8300i also from the
        control read its logs poll (04 after 1.045 to 1.081 s there; nobody read the endpoint). A button's byte is passed over."""
        self.where, t0 = m.AT_REFERENCE, self.clock()
        while (left := late - (self.clock() - t0)) > 0:
            self.look()
            byte = self.io.read_interrupt(max(1, int(left * 1000)) if self.of.judged else 5)
            if byte != m.REFERENCE_SIGNAL and not self.of.judged:
                byte = self.told()
            if byte == m.REFERENCE_SIGNAL:
                if self.clock() - t0 < early:
                    raise Aborted("04 came %.2f s after the start, too early for the reference" % (self.clock() - t0))
                return
        raise Aborted("no 04 within %.1f s: the carriage did not report its reference" % late)

    def told(self) -> int | None:
        reply = self.io.control_in(*SIGNAL, 1, self.of.requests[1])
        return reply[0] if reply else None

    def drain(self) -> None:
        """Before the start towards the reference: the 04 of the last way home taken off. The control read holds it too
        (05-1200-again-2.log 0.0167 s, 1.1 ms before the start) and gives it once, also after two ways home (07-1200-infrared.log
        12.906 s)."""
        for _ in range(16):
            if self.io.read_interrupt(20) is None:
                break
        else:
            raise Aborted("the interrupt endpoint does not fall silent")
        if not self.of.judged:
            self.told()

    def wait(self, what: str, fed: int = 0) -> None:
        stopped = lambda s: not s & MOTORENB  # noqa: E731
        if what == m.DATA:
            self.until(what, DATA_LIMIT, lambda s: not s & BUFEMPTY)
        elif what == m.LINES_END:
            self.until(what, END_LIMIT, lambda s: not s & MOTORENB and not (self.read(0x100) & SCANNING and self.of.judged))
        elif what in m.PAUSES:
            self.sleep(m.PAUSES[what])
        elif what == m.AT_REFERENCE:
            self.signal(REFERENCE_EARLY, REFERENCE_LATE)
        elif what in (m.STOPPED, m.REFERENCE_STOP):
            self.until(what, STEP_LIMIT if what == m.STOPPED else STOP_LIMIT, stopped)
        elif what == m.FED:
            self.until(what, feed_limit(fed), stopped)
        elif what in (m.HOME, m.COMES_HOME):
            self.until(what, HOME_LIMIT if what == m.HOME else COMES_HOME_LIMIT, lambda s: not s & MOTORENB and s & HOME)
            self.in_pass = False
        else:
            raise ValueError(what)

    def stop(self) -> None:
        for t in emergency_stop(self.reg02):
            self.write(t)

    def send(self, op, sink=None, fed: int = 0, last_upload: bool = True) -> None:
        self.look()
        if isinstance(op, Wait):
            self.wait(op.what, fed)
        elif isinstance(op, m.Change):
            self.write(_w("%03x=%02x" % (op.reg, self.read(op.reg) & ~op.off | op.on)))
        elif isinstance(op, BulkIn):
            left, whole = op.length, bytearray()
            while left:
                try:
                    data = self.io.bulk_in(min(self.of.request or CHUNK, left), DATA_TIMEOUT_MS)
                except usb.core.USBTimeoutError as e:
                    raise Aborted("the data stopped with %d of %d bytes to come" % (left, op.length)) from e
                left -= len(data)
                if op.length <= CHUNK:  # a short request is read to its end before anybody may stop the pass
                    whole += data
                    data = b"" if left else bytes(whole)
                if data:
                    sink(data)
            if self.of.judged and not self.io.control_in(0x8E, 0x0018, 1, BREQUEST):
                raise Aborted("no answer after the data")
        elif isinstance(op, Bulk):
            self.io.bulk_out(op.data)
            if last_upload:
                self.uploaded()
        else:
            self.write(op)


def tidy(logs: Path, keep: int = KEEP_LINES) -> None:
    """The calibration lines (lines-*.bin, 7.6 MB a pass at 3600 dpi) of older runs out of a log folder: the last `keep`
    runs keep theirs, and so does every run that failed or left no report."""
    runs = sorted({p.parent for p in logs.glob("*/lines-*.bin")}, key=lambda folder: folder.name)
    for folder in runs[:-keep]:
        try:
            said = [json.loads(p.read_text()) for p in folder.glob("*-*.json")]
            if said and all(isinstance(r, dict) and not r.get("stopped") for r in said):
                for p in folder.glob("lines-*.bin"):
                    p.unlink(missing_ok=True)
        except (OSError, ValueError):
            pass


class Run:
    """One command on one scanner: the check of the state, the log, the files. `say(text)` is told what the person should
    know while a step runs."""

    def __init__(self, io, out: Path, sleep=time.sleep, clock=time.monotonic, environ=None, say=None):
        self.io, self.out, self.sleep, self.clock, self.environ, self.say = io, Path(out), sleep, clock, environ, say

    def _known(self) -> m.Profile:
        model = self.io.model
        if model.product_id not in m.PROFILES:
            raise Refused("this is an %s, not an %s" % (model.name, " or an ".join(of.name for of in m.PROFILES.values())))
        return m.PROFILES[model.product_id]

    def _step(self, what: str) -> str:
        return f"{self.io.model.key}-{what}"

    def _run(self, step: str, work) -> dict:
        self._known()
        model = self.io.model
        if not models.step_allowed(model, step, self.environ):
            raise Refused(models.STEP_REFUSED % (model.name, step))
        self.out.mkdir(parents=True, exist_ok=True)
        log = runlog.Logged(self.io, self.out / time.strftime(f"usb-%Y%m%d-%H%M%S-{step}.log"), self.clock)
        try:
            if not profile(self.io).judged:
                log.note("firmware " + firmware(self.io))
            before = read_state(log)
            name, why = stage(before)
            log.note("stage %s %s" % (name, why))
            if name not in STARTS_FROM[step]:
                raise Refused("the scanner reads as \"%s\"%s; this starts from %s" % (name, ": " + why if why else "", " or ".join(STARTS_FROM[step])))
            if name == "ready" and step != self._step("restart") and profile(self.io).judged and before["101"] & LAMP:
                raise Refused(LEFT_ON % before["101"])
            log.step = step
            sender, result, problem, t0 = Sender(log, self.sleep, self.clock), {}, None, self.clock()
            interrupted = None
            try:
                result = work(sender, before)
            except Cancelled as e:
                result = {"cancelled": str(e), **({"disk_full": True} if isinstance(e, DiskFull) else {})}
            except usb.core.USBError as e:
                problem = UsbFailed(f"USB error at '{sender.where}': {e}")
            except Aborted as e:
                problem = e
            except BaseException as e:  # the disk, a short transfer, Ctrl-C: `work` stopped the scanner, the report says why
                problem = Aborted(f"{type(e).__name__} at '{sender.where}': {e}")
                interrupted = None if isinstance(e, Exception) else e
            if problem:
                log.note("stopped: %s" % problem)
            try:
                after = read_state(log)
            except Exception as e:  # the scanner gone: the files still say what happened
                after = {"error": str(e)}
            report = {"model": model.name, "step": step, "written": runlog.written_by(), "log": log.path.name, "before": before, "after": after,
                      "stage_after": stage(after)[0] if "error" not in after else None, "stopped": str(problem) if problem else None,
                      "wrote": sender.wrote, "seconds": round(self.clock() - t0, 3), "status": sender.status, **result}
            self._write(f"{step}.json", report, log)
        finally:
            self.io.step = None
            log.close()
        if interrupted is not None:
            raise interrupted
        if problem:
            raise Stopped(str(problem), report)
        return report

    def _write(self, name: str, what: dict, log=None) -> None:
        """A report beside the log; a disk that takes no more loses it, and must not take the place of what it tells."""
        try:
            (self.out / name).write_text(json.dumps(what, indent=1))
        except OSError as e:
            if log:
                log.note("%s not written: %s" % (name, e))

    def _settled(self) -> dict:
        """The state, after a carriage that is on its way has had time to come to rest. Reads only."""
        t0 = self.clock()
        while True:
            state = read_state(self.io)
            moves = state["101"] & MOTORENB and not state["100"] & SCANNING and not _hangs(state["101"], state["002"])
            if not moves or self.clock() - t0 > COMES_HOME_LIMIT:
                return state
            self.sleep(0.1)

    def start(self) -> dict:
        """The scanner made ready by the step its state asks for (`start_step`), each behind its own name in models.STEPS.
        The block makes the chip bring a carriage home that is not there, so the end is waited for (6.0 s in the
        recording); only a carriage that does not come has its motor stopped."""
        of = self._known()
        step, why = start_step(self._settled())
        if step is None:
            raise Refused(why)

        def work(sender, before):
            sender.io.open_like_vendor()
            sender.where = "the start"
            home = m.way_home() + [Wait(m.COMES_HOME)] if step == STEP["home"] else []
            try:
                for op in home + m.power_on(of) + [Wait(m.COMES_HOME)]:
                    sender.send(op)
            except BaseException as e:
                if sender.where != m.COMES_HOME or not self._let_come(sender, e):
                    if sender.read(REG_STATUS) & MOTORENB:
                        sender.stop()
                raise
            return {}
        return self._run(step, work)

    @staticmethod
    def _let_come(sender, e: BaseException) -> bool:
        """While the chip brings the carriage home by itself, Ctrl-C or a read that failed is no reason to stop the motor
        half way: the carriage is waited for once more, and only one that does not come in its time (Aborted) is to be
        stopped. True: it is home."""
        if isinstance(e, Aborted):
            return False
        what = sender.where
        sender.look = lambda: None
        try:
            sender.wait(what)
        except Aborted:
            return False
        return True

    def scan(self, dpi: int, infrared: bool = False, progress=None, cancelled=None, stop_at: float | None = None,
             exposure: float = 1, fine: bool = False) -> dict:
        """The recorded window at `dpi` into pass.raw. `stop_at`: the part of the pass after which it is cancelled;
        `cancelled()`: asked before the first write and during the pass: in between the
        carriage may stand just off its sensor, where only the end of a pass brings it home from.
        `exposure`: the line period times this, on the calibration of a single exposure, as VueScan's second pass of its
        multi-exposure does it (2, recorded at 1200 and in a crop at 3600, colour only; 4 on the Mac; on the 8300i 4). Any number up to
        of8200i.longest_exposure; `not_recorded` tells which have not run on a scanner, and so does the report.
        `fine`: the pass in eighth steps, a step of its own to be allowed (of8200i.image_pass).
        A pass that did not reach its end leaves no pass.raw, but for one that `stop_at` ended."""
        of = self._known()
        known = windows(self.io.model)
        if dpi not in known:
            raise Refused(f"no window is set for {dpi} dpi: {', '.join(map(str, known))} are")
        if dpi < of.preview_dpi:
            raise Refused(f"{dpi} dpi has never run on an {of.name}: {of.preview_dpi} is the smallest that has")
        if not m.exposure_allowed(exposure, dpi, of):
            raise Refused(f"exposure {exposure}: from 1 to {m.longest_exposure(dpi, of)} at {dpi} dpi")
        if infrared and exposure != 1:
            raise Refused("an infrared scan has a single exposure in every recording")
        if fine and (infrared or not m.fine_allowed(exposure, of)):
            raise Refused(f"eighth steps are for a colour pass of an 8200i at an exposure of {m.FINE_FROM} or more")
        step = self._step("infrared" if infrared else "fine" if fine else "scan")
        return self._scan(step, m.placed(known[dpi], exposure, of), infrared, progress, cancelled, stop_at, exposure, fine)

    def _scan(self, step, window, infrared, progress=None, cancelled=None, stop_at=None, exposure=1, fine=False) -> dict:
        of = self._known()
        m.check(window, exposure, of)
        measured, total, got = Measured(window, infrared, of), window.lines * window.line_bytes, [0]
        files: list = []
        folder = next((p for p in (self.out, *self.out.parents) if p.exists()), self.out)
        if reason := room_problem(folder, total + 2 * m.SHADING_LINES * window.line_bytes):
            raise Refused(reason)

        def ask(what: str) -> None:
            if cancelled and cancelled():
                raise Cancelled(what)

        told: list = []

        def look() -> None:
            """A Stop pressed before the pass: said at once, done when the pass begins."""
            if not told and not got[0] and cancelled and cancelled():
                told.append(True)
                if self.say:
                    self.say(STOPPING)

        def drop() -> None:
            """What a pass left behind that did not reach its end: a picture, in a folder of logs, on a disk that may be full."""
            close_all(files)
            try:
                (self.out / "pass.raw").unlink(missing_ok=True)
            except OSError:  # held open by a reader (Windows)
                pass

        def image(data: bytes) -> None:
            if not files:
                try:
                    files.append(open(self.out / "pass.raw", "wb"))
                except OSError as e:
                    raise DiskFull("cancelled; the pass cannot be written (%s)" % (e.strerror or e)) from e
            written(files[0], data)
            got[0] += len(data)
            if progress:
                progress(got[0] / total)
            if got[0] < total:
                ask("cancelled in the pass")
                if stop_at is not None and got[0] >= stop_at * total:
                    raise Cancelled(ON_PURPOSE)

        def work(sender, before):
            io = sender.io
            ask("cancelled before anything was sent")
            io.join()
            if before["037"] & 0x04 and not infrared:  # the infrared light of a scan that did not end
                sender.write(_w("037=%02x" % (before["037"] & ~0x04)))
            sender.look = look
            for op in m.wake(before["033"], of):
                sender.send(op)
            i, block = 0, bytearray()
            ops = m.scan(window, measured.cal, exposure, infrared, of, fine)
            try:
                while i < len(ops):
                    op, following = ops[i], ops[i + 1] if i + 1 < len(ops) else None
                    if op == START:
                        if isinstance(following, Wait) and following.what == m.AT_REFERENCE:
                            sender.drain()
                        sender.in_pass = sender.reg02 == 0x30
                    if isinstance(op, BulkIn) and len(measured.blocks) < CALIBRATION_BLOCKS:
                        block.clear()  # reg 0x02 does not tell: an 8300i's white lines are made with the pass's 30
                        sender.send(op, block.extend)
                    elif isinstance(op, Wait) and op.what == m.LINES_END:
                        # the arithmetic waits until the lines have ended: the carriage moves in the white ones
                        sender.send(op)
                        try:
                            (self.out / ("lines-%d.bin" % (len(measured.blocks) + 1))).write_bytes(block)
                        except OSError as e:  # they are for whoever reads the log; a disk that is full ends the pass, from where it comes home
                            io.note("lines-%d.bin not written: %s" % (len(measured.blocks) + 1, e))
                        measured.add(bytes(block))
                        ops = m.scan(window, measured.cal, exposure, infrared, of, fine)  # the same transfers, with what is known now
                    else:
                        sender.send(op, image, window.feed, last_upload=not isinstance(following, Bulk))
                    i += 1
            except BaseException as e:
                whole = got[0] == total  # every line is in the file: what broke off is the way home
                try:
                    came = sender.where == m.HOME and self._let_come(sender, e)
                except usb.core.USBError as worse:
                    raise Aborted("%s; and the scanner does not answer: %s" % (e, worse)) from e
                sender.where, at, sender.look = "the stop after: " + sender.where, sender.where, lambda: None
                try:
                    if came:  # as after a pass that nothing broke off
                        sender.write(_w("037=%02x" % (sender.read(0x37) & ~0x04)))
                    elif sender.in_pass and at != m.HOME:
                        self._end_pass(sender, infrared)
                    else:
                        if sender.read(REG_STATUS) & MOTORENB:
                            sender.stop()
                        self._rest(sender)
                except (usb.core.USBError, Aborted) as worse:
                    raise Aborted("%s; and the stop failed: %s" % (e, worse)) from e
                finally:
                    if str(e) != ON_PURPOSE and not whole:
                        drop()
                raise
            else:
                sender.write(_w("037=%02x" % (sender.read(0x37) & ~0x04)))
            new = m.not_recorded(window.dpi, exposure, infrared, of)
            return {"not_recorded": " and ".join(filter(None, (new, "eighth steps" if fine else "")))}

        try:
            result = self._run(step, work)
        finally:
            close_all(files)
            if measured.blocks:
                cal = measured.cal
                self._write("pass.json", {
                    "model": of.name, "written": runlog.written_by(), "dpi": window.dpi, "line_pixels": window.pixels, "lines": got[0] // window.line_bytes, "of_lines": window.lines,
                    "window": window._asdict(), "exposure": exposure, "infrared": infrared, **({"fine": True} if fine else {}), "blocks": len(measured.blocks), "gains": cal.gains,
                    "pass_gains": cal.pass_gains, "offsets": cal.offsets, "dark_offsets": cal.dark_offsets, "white_offsets": cal.white_offsets,
                    "spans": measured.spans})
            if self.out.parent.name.endswith("-logs"):  # the editor's (app/scanning/scanner.py); an owner's trials keep all they made
                tidy(self.out.parent)
        return {**result, "lines": got[0] // window.line_bytes, "of_lines": window.lines}

    @staticmethod
    def _rest(sender) -> None:
        """The scan bit, the lamp and the infrared light off; nothing moves."""
        for line in ("001=22", "003=20", "003=10", "003=00"):
            sender.write(_w(line))
        sender.write(_w("037=%02x" % (sender.read(0x37) & ~0x04)))

    @staticmethod
    def _end_pass(sender, infrared: bool) -> None:
        """The end of a pass that is cut short, and the way home; a motor that does not come home is stopped."""
        try:
            for op in m.pass_end(infrared, stopped=True, of=sender.of):
                sender.send(op)
        except Aborted:
            if sender.read(REG_STATUS) & MOTORENB:
                sender.stop()
            sender.write(_w("037=%02x" % (sender.read(0x37) & ~0x04)))
            raise
        sender.write(_w("037=%02x" % (sender.read(0x37) & ~0x04)))


def _hx(state: dict) -> str:
    return " ".join("%s=%02x" % item for item in state.items() if isinstance(item[1], int))


def command(io, args, say=print, sleep=time.sleep, clock=time.monotonic) -> int:
    """`python -m optiscan stage | start | scan` with an 8200i or an 8300i on USB. 0 done, 5 stopped, 7 nothing sent,
    130 interrupted. `args.given`: the options of `scan` that were on the command line."""
    cmd, key = args.cmd, io.model.key
    if cmd == "stage":
        state = read_state(io)
        (name, why), (step, instead) = stage(state), start_step(state)
        say(_hx(state))
        say(f"stage: {name}" + (f" ({why})" if why else ""))
        say(f"`start` would send {step}" if step else f"`start` would send nothing: {instead}")
        return 0
    if cmd not in ("start", "scan"):
        say(f"`{cmd}` is not written for an {io.model.name}: stage, start and scan are")
        return 7
    given = getattr(args, "given", {})
    if other := sorted(set(given) - {"dpi", "exposure", "infrared", "out"}):
        say(f"not for an {io.model.name}: " + ", ".join("--" + name.replace("_", "-") for name in other))
        return 7
    out = given.get("out") or Path("local/scans") / time.strftime(f"%Y%m%d-%H%M%S-{key}")
    run, seen = Run(io, out, sleep, clock, say=say), [0]

    def progress(part: float) -> None:
        if int(part * 20) != seen[0]:
            seen[0] = int(part * 20)
            say(f"pass: {seen[0] * 5} %")

    try:
        if cmd == "start":
            r = run.start()
        else:
            dpi, exposure, infrared = args.dpi, given.get("exposure", 1), bool(given.get("infrared"))
            if new := not_recorded(io.model, dpi, exposure, infrared):
                say(f"on no recording of an {io.model.name}: {new}")
            r = run.scan(dpi, infrared, progress, exposure=exposure)
    except Refused as e:
        say(f"nothing sent: {e}")
        return 7
    except Stopped as e:
        say(f"{cmd} stopped: {e}")
        say("after:  " + _hx(e.report["after"]))
        say(f"the log of the run is in {out}")
        return 5 if e.report["wrote"] else 7
    except KeyboardInterrupt:  # `Run` ended the pass and waited for the carriage before it let this through
        say(f"interrupted; `stage` says where the scanner stands, the log of the run is in {out}")
        return 130
    say(r["cancelled"] if r.get("cancelled") else f"{r['step']}: done" + (f", {r['lines']} lines of {r['of_lines']} in pass.raw" if cmd == "scan" else ""))
    say("after:  " + _hx(r["after"]) + f"  (stage: {r['stage_after']})")
    say(f"the log of the run is in {out}")
    return 5 if r.get("cancelled") else 0
