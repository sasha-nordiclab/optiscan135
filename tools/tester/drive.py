"""The scanner tester's trials of OptiScan's own driver on an OpticFilm 135i (optiscan/plustek/model135i/of135i.py), an OpticFilm 8200i and
an OpticFilm 8300i (optiscan/plustek/model8200i/driver8200i.py): one command at a time, each started by the owner. `Real` opens the scanner
over libusb; `Pretend` is a made-up scanner for the tests and the page.
A command calls the functions the application calls and has no transfer of its own. It writes to the scanner only from the
stages it is for (`starts`), with the driver's lock open for the steps it needs and no other (`opens`); its log and reports
go into the folder it is given."""

from __future__ import annotations

import errno
import functools
import json
import os
import shutil
import time
from array import array
from pathlib import Path
from typing import NamedTuple


class Command(NamedTuple):
    name: str           # on its button
    step: str           # the driver's step it stands for (optiscan/plustek/models.py: STEPS), which also names its folder
    room: float = 0     # GB a scan may write
    at: str = ""        # a 135i: the stage it starts from where that takes another step too (of135i.STARTS_ALSO_FROM)
    dpi: int = 3600     # a 135i: above 3600 takes another step too (of135i.steps_needed)
    more: tuple = ()    # steps it needs besides: the way back over a strip
    scan: dict | None = None   # an 8200i, an 8300i: what driver8200i.Run.scan is asked for; None: its start


STOP_AT = 0.25           # the part of the pass after which "Scan and stop early" ends it
BACK = ("frames",)
SLOW = 3.7               # the exposure at which an owner heard the motor of an 8200i loud (issue 15): OptiScan's second pass
COMMANDS = {
    "start": Command("Start the scanner", "start"),
    "load": Command("Take the holder in", "load"),
    "reload": Command("Take the next strip in", "load", at="ejected"),
    "scan:1200": Command("Scan at 1200 dpi", "scan", 0.2, dpi=1200),
    "scan:next": Command("Scan the next strip", "scan", 0.2, dpi=1200),
    "again:1200": Command("Scan again at 1200 dpi", "scan", 0.2, at="after scan", dpi=1200),
    "scan:3600": Command("Scan at 3600 dpi", "scan", 1.2),
    "scan:cancel": Command("Scan and stop early", "scan", 1.2),
    "scan:7200": Command("Scan at 7200 dpi", "scan", 4.6, dpi=7200),
    "infrared": Command("Scan with infrared", "infrared", 2.3),
    "strip:preview": Command("Make a preview", "preview", 0.3),
    "again:preview": Command("Make another preview", "preview", 0.3, at="after scan"),
    "strip:frames": Command("Scan two frames", "preview", 2, more=BACK),
    "strip:six": Command("Scan six frames", "preview", 3.5, more=BACK),
    "strip:sweeps": Command("Scan a frame three times", "preview", 2.5, more=BACK),
    "strip:infrared": Command("Scan a frame and its infrared", "preview", 1.5, more=BACK),
    "strip:cancel": Command("Preview and stop early", "preview", 0.3),
    "eject": Command("Eject the holder", "eject"),
    "quit": Command("Bring the holder out", "quit"),
    "out": Command("Move the holder an inch out", "out"),
    "start8200": Command("Start the scanner", "8200i-start"),
    "restart8200": Command("Start again", "8200i-restart"),
    "home8200": Command("Bring the carriage home", "8200i-home"),
    "scan8200:600": Command("Scan a preview", "8200i-scan", 0.1, scan={"dpi": 600}),
    "scan8200:1200": Command("Scan at 1200 dpi", "8200i-scan", 0.1, scan={"dpi": 1200}),
    "scan8200:1800": Command("Scan at 1800 dpi", "8200i-scan", 0.1, scan={"dpi": 1800}),
    "scan8200:3600": Command("Scan at 3600 dpi", "8200i-scan", 0.2, scan={"dpi": 3600}),
    "scan8200:cancel": Command("Scan and stop early", "8200i-scan", 0.2, scan={"dpi": 3600, "stop_at": STOP_AT}),
    "scan8200:halt": Command("Stop before the pass", "8200i-scan", 0.1, scan={"dpi": 1200}),
    "scan8200:exposure2": Command("Scan with twice the light", "8200i-scan", 0.1, scan={"dpi": 1200, "exposure": 2}),
    "scan8200:slow": Command("The slow scan as it is", "8200i-scan", 0.2, scan={"dpi": 3600, "exposure": SLOW}),
    "scan8200:fine": Command("The slow scan in smaller steps", "8200i-fine", 0.2, scan={"dpi": 3600, "exposure": SLOW, "fine": True}),
    "scan8200:7200": Command("Scan at 7200 dpi", "8200i-scan", 0.6, scan={"dpi": 7200}, dpi=7200),
    "scan8200:infrared": Command("Scan with infrared", "8200i-infrared", 0.2, scan={"dpi": 3600, "infrared": True}),
    "scan8200:infrared1200": Command("Infrared at 1200 dpi", "8200i-infrared", 0.1, scan={"dpi": 1200, "infrared": True}),
    "start8300": Command("Start the scanner", "8300i-start"),
    "scan8300:1200": Command("Scan at 1200 dpi", "8300i-scan", 0.1, scan={"dpi": 1200}),
    "scan8300:cancel": Command("Scan and stop early", "8300i-scan", 0.1, scan={"dpi": 1200, "stop_at": STOP_AT}),
    "scan8300:exposure2": Command("Scan with twice the light", "8300i-scan", 0.1, scan={"dpi": 1200, "exposure": 2}),
    "scan8300:infrared1200": Command("Infrared at 1200 dpi", "8300i-infrared", 0.1, scan={"dpi": 1200, "infrared": True}),
    "scan8300:3600": Command("Scan at 3600 dpi", "8300i-scan", 0.2, scan={"dpi": 3600}),
}
GATE = {command: c.step for command, c in COMMANDS.items()}
NAMES = {"stage": "Read the state", **{command: c.name for command, c in COMMANDS.items()}}
STAGES = {"cold": "just switched on", "warm": "closed by a program, no holder", "warm, holder": "closed by a program, a holder in the slot",
          "started": "started, waits for the holder", "started, holder in": "started, the holder pushed in but not taken in",
          "started, holder": "started, a holder in the slot", "loaded": "holder inside, ready to scan",
          "after scan": "holder inside, a scan is done", "scan stopped": "holder inside, a scan was stopped",
          "cold, holder": "just switched on, with a holder in it. If Move the holder an inch out is highlighted here, press it. If not, take the holder out; if it does not come easily, go to the step for a holder that stays inside",
          "started, holder out": "started, waits for the holder to be pushed in again",
          "not taken in": "the rollers did not take the holder. Press Take the holder in and push it in until it stops",
          "ejected": "the holder was ejected. Go on with the highlighted button",
          "brought out": "the holder was moved an inch outwards. Take it if it comes easily, else move it an inch more",
          "other": "a state no command starts from. Take the holder out if it comes easily, switch the scanner off, wait 30 seconds, switch it on and read the state again",
          "not started": "on, not started by our driver yet", "ready": "started, at rest, ready to scan",
          "moving": "the motor is running. Wait ten seconds and read the state again. If it says the same then, switch the scanner off, wait 30 seconds and switch it on",
          "away": "stopped with its carriage away from home. If Bring the carriage home is highlighted here, press it. If not, switch the scanner off, wait 30 seconds, switch it on and press Start the scanner"}
# The drivers' own tables, for a tester that cannot import them (`starts`): the one for Windows is built without pyusb and
# sends nothing. tests/tooling/test_tester.py compares them.
STARTS_FROM = {"start": ("cold", "warm", "warm, holder"), "load": ("started", "started, holder in", "started, holder", "started, holder out", "not taken in"), "scan": ("loaded",),
               "infrared": ("loaded",), "eject": ("loaded", "after scan", "scan stopped"),
               "quit": ("started", "started, holder", "loaded", "after scan", "scan stopped", "ejected", "started, holder out"),
               "out": ("cold, holder", "brought out", "started, holder"), "preview": ("loaded",),
               "8200i-start": ("not started",), "8200i-restart": ("ready",), "8200i-home": ("away", "moving"),
               "8200i-scan": ("ready",), "8200i-infrared": ("ready",), "8200i-fine": ("ready",),
               "8300i-start": ("not started",), "8300i-scan": ("ready",), "8300i-infrared": ("ready",)}
STARTS_ALSO_FROM = {**{step: {"after scan": "again", "scan stopped": "again"} for step in ("scan", "infrared", "preview", "frames")},
                    "load": {"ejected": "reload"}}
STOPPABLE = ("load", "reload", "scan", "again", "infrared", "strip")   # commands the person can end: how each begins
WHOLE = 16_000_000       # a scan of an 8200i or an 8300i up to this size goes into the file as it is, a larger one by every third pixel
WAIT_FOR_HOLDER = 90.0   # seconds the load waits for the holder to be pushed in
SMALL = 12               # every twelfth line and pixel of a scan goes into the file to send
PIECE = 1024             # pixels and lines of the piece of a scan at 7200 dpi that goes with it as it is
SPARE_GB = 1             # to be free on the disk besides what a scan writes
LOW = 300_000_000        # bytes left on the disk at which a scan is ended
WAIT_SLICE = 0.5         # seconds the wait for the holder listens before it looks for a Stop
ON_PURPOSE = "ended on purpose"              # as the drivers say it of a pass that `stop_at` ended
HALTED = "ended on purpose before the pass"
FULL = "the disk of this computer is full"
DARK_LINES = "lines-6.bin"   # the dark lines of an 8200i's calibration (driver8200i.Run writes them)


AFRESH = ("Take the holder out if it comes easily, switch the scanner off, wait 30 seconds, switch it on and press "
          "Read the state.")


def by_hand(command: str) -> bool:
    """Whether the command is of a scanner whose holder is pushed by hand (models.BY_HAND)."""
    return "8200" in command or "8300" in command


@functools.lru_cache(maxsize=None)
def starts() -> dict:
    """command -> the stages it is for, by the drivers' own tables. One that takes another step because of where it starts
    from ("again", "reload") is for those stages alone, so that a trial is always of what its button says."""
    try:
        from optiscan.plustek.model135i import of135i
        from optiscan.plustek.model8200i import driver8200i
        first, also = {**of135i.STARTS_FROM, **driver8200i.STARTS_FROM}, of135i.STARTS_ALSO_FROM
    except ImportError:
        first, also = STARTS_FROM, STARTS_ALSO_FROM
    return {command: tuple(at for at, step in also[c.step].items() if step == also[c.step][c.at]) if c.at else first[c.step] for command, c in COMMANDS.items()}


def opens(command: str) -> str:
    """The steps the driver's lock is opened for while the command runs (OPTISCAN_TRIAL): what the driver itself says it
    needs, and nothing besides."""
    c = COMMANDS[command]
    if by_hand(command):
        return c.step
    from optiscan.plustek.model135i import of135i
    return ",".join((*of135i.steps_needed(c.step, c.at or None, c.dpi), *c.more))


def fits(command: str, stage: str | None) -> bool:
    return command == "stage" or stage in starts()[command]


def first_fitting(commands: tuple, stage: str | None, at: int = 0, but: str = "") -> str:
    """The first of the commands that starts from `stage`, looked for from number `at` on and round; "" when none does."""
    return next((c for c in (*commands[at:], *commands[:at]) if c not in ("stage", but) and fits(c, stage)), "")


def due(commands: tuple, done: list, stage: str | None) -> str:
    """The command to go on with: the next one of the step after those in `done`, in their order, that starts from where the
    scanner stands."""
    if stage == "moving":   # nobody goes on with a motor that runs: the state is read again first
        return ""
    if done and done[-1] == "scan8200:halt" and stage == "ready" and "home8200" in commands:   # it came home by itself (two of three on a real 8200i): nothing to bring home yet
        return done[-1]
    at = 0
    for command in done:
        if command in commands:
            at = (commands.index(command, at) if command in commands[at:] else commands.index(command)) + 1
    if at == len(commands) and fits(commands[-1], stage):   # an inch more
        return commands[-1]
    return first_fitting(commands, stage, at)


def next_step(commands: tuple, stage: str | None, others: tuple = (), failed: str = "", refused: bool = False) -> str:
    """What the person does after a command that failed (`failed`), by the state read since: the first command of the step
    that starts from there, itself first, else one of `others` (the step's title, the command), else from the switch. One the
    driver `refused` there is not asked for again, but for a load, which is refused when nobody pushed the holder in."""
    if stage is None:
        return "The scanner does not answer now. Check its cable. " + AFRESH
    seen = f"The scanner reads as \"{STAGES.get(stage, stage).split('. ')[0]}\". "
    if stage == "moving":
        return seen + "Wait ten seconds and press Read the state. If the motor still runs then, switch the scanner off, wait 30 seconds and switch it on."
    but = failed if refused and failed not in ("load", "reload") else ""
    command = first_fitting(commands, stage, commands.index(failed) if failed in commands else 0, but)
    if command:
        return f"{seen}Go on with {NAMES[command]}."
    for title, command in others:
        if fits(command, stage):
            return f"{seen}Go on with {NAMES[command]} in the step \"{title}\"."
    return seen + AFRESH


def way_on(run: dict, commands: tuple, stage: str | None, others: tuple = ()) -> str:
    """The same for a run as it is kept: "command", "result", and "no_room" and "failed", with which it was no answer to
    where the scanner stands."""
    room = "Free some space on the disk first. " if run.get("no_room") else ""
    return room + next_step(commands, stage, others, run["command"], run["result"] == "refused" and not room and not run.get("failed"))


def small(raw: Path, pixels: int, target: Path, first: int = 0, every: int = SMALL, lines_step: int = SMALL) -> dict:
    """A small copy of a scan (16 bits, three values a pixel) without numpy: every `every`-th pixel of every
    `lines_step`-th line from line `first`. Returns its size."""
    line_bytes, count = pixels * 6, 0
    total = raw.stat().st_size // line_bytes
    with raw.open("rb") as source, target.open("wb") as sink:
        for n in range(first, total, lines_step):
            source.seek(n * line_bytes)
            line = array("H", source.read(line_bytes))
            if len(line) != pixels * 3:
                break
            kept = array("H")
            for i in range(0, pixels, every):
                kept.extend(line[3 * i:3 * i + 3])
            sink.write(kept.tobytes())
            count += 1
    return {"file": target.name, "pixels": len(range(0, pixels, every)), "lines": count, "of_lines": total, "every": every, "first": first,
            "lines_step": lines_step}


def small_strip(folder: Path) -> list[dict]:
    """The small copies of a round over a strip (optiscan/plustek/model135i/strip135i.py), all at 300 dots an inch across: the preview
    with every line it has, the frames and the infrared pass with as many lines an inch."""
    out = []
    for raw in sorted([*folder.glob("preview/pass.raw"), *folder.glob("frames/frame-*.raw")]):
        about = raw.with_suffix(".json")
        if raw.name.endswith("-sensor.raw") or not about.is_file():   # a pass that was cut short
            continue
        said = json.loads(about.read_text())
        name = "small-preview.raw" if raw.parent.name == "preview" else f"small-{raw.name}"
        out.append({**small(raw, said["line_pixels"], folder / name, 0, SMALL, max(1, said.get("dpi", 3600) // 300)), "dpi": said.get("dpi", 3600)})
    (folder / "small.json").write_text(json.dumps(out, indent=1))
    return out


def piece(raw: Path, pixels: int, target: Path) -> dict:
    """PIECE pixels of PIECE lines as they are, from the middle of the third frame: what a copy of every twelfth pixel cannot
    show, how the two rows of the sensor lie beside each other at 7200 dpi."""
    line_bytes = pixels * 6
    total = raw.stat().st_size // line_bytes
    first, left, count = total * 7 // 15, max(0, pixels - PIECE) // 2, 0
    with raw.open("rb") as source, target.open("wb") as sink:
        for n in range(first, min(total, first + PIECE)):
            source.seek(n * line_bytes + left * 6)
            sink.write(source.read(min(PIECE, pixels) * 6))
            count += 1
    return {"file": target.name, "pixels": min(PIECE, pixels), "lines": count, "of_lines": total, "every": 1, "first": first, "left": left, "lines_step": 1}


def smalls(folder: Path) -> list[dict]:
    """The small copies of what a scan left in `folder`; the whole scan stays there and is not sent."""
    if (folder / "strip.json").is_file():
        return small_strip(folder)
    try:
        about = json.loads((folder / "pass.json").read_text())
    except (OSError, ValueError):
        return []
    pixels, out = about["line_pixels"], []
    if about.get("window"):   # a scan of an 8200i or an 8300i: one frame
        raw = folder / "pass.raw"
        if raw.is_file():
            every = 1 if raw.stat().st_size <= WHOLE else 3
            out.append(small(raw, pixels, folder / "small-colour.raw", 0, every, every))
        (folder / "small.json").write_text(json.dumps(out, indent=1))
        return out
    if (folder / "toggle.raw").is_file():   # an infrared and a colour line in turn
        out.append(small(folder / "toggle.raw", pixels, folder / "small-infrared.raw", 0))
        out.append(small(folder / "toggle.raw", pixels, folder / "small-colour.raw", 1))
    elif (folder / "pass.raw").is_file():
        out.append(small(folder / "pass.raw", pixels, folder / "small-colour.raw"))
        if about.get("dpi", 0) > 3600:
            out.append(piece(folder / "pass.raw", pixels, folder / "small-piece.raw"))
    (folder / "small.json").write_text(json.dumps(out, indent=1))
    return out


def disk_full(e: BaseException) -> bool:
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, errno.EDQUOT)


def _low(folder: Path) -> bool:
    """Whether the disk is about to fill: a scan is ended then while the holder can still be brought home."""
    try:
        return shutil.disk_usage(folder).free < LOW
    except OSError:
        return False


def _ended(early: str, after, command: str = "", **more) -> dict:
    """The result of a command that came to its end. `early`: why a scan has not all its lines. A `command` that is there to be
    stopped is done when the person stops it too, before the tester does: an owner did, and three steps counted as skipped."""
    meant = early in (ON_PURPOSE, HALTED) or command.endswith(":cancel") and not more.get("no_room")
    return {"result": "ended" if early and not meant else "done", "text": early, "after": after, **more}


class Real:
    """The scanner on this computer. `asks`: what the person is to do while a command runs, as the driver says it."""

    def __init__(self, sleep=time.sleep, clock=time.monotonic):
        self.sleep, self.clock, self.asks = sleep, clock, ""

    def available(self) -> str:
        """"" when the driver can be used here, else why not."""
        try:
            from optiscan.plustek.chip import usbio
            usbio.find_backend()
        except Exception as e:
            return f"{type(e).__name__}: {e}"
        return ""

    def _open(self):
        from optiscan.plustek import models
        from optiscan.plustek.chip import usbio
        return usbio.UsbIo.open({**models.MODELS, **models.TRIAL_MODELS})

    def look(self) -> dict:
        """Reads the registers that tell where the scanner stands. Nothing is written."""
        from optiscan.plustek import models
        from optiscan.plustek.model135i import of135i
        from optiscan.plustek.model8200i import driver8200i
        io = self._open()
        try:
            driver = driver8200i if io.model.key in models.BY_HAND else of135i
            state = driver.read_state(io)
        finally:
            io.close()
        name, why = driver.stage(state)
        return {"stage": name, "why": why, "registers": {k: f"{v:02x}" for k, v in state.items()}}

    def run(self, command: str, out: Path, progress=None, cancelled=None) -> dict:
        """One command. Returns {"result": done | ended | stopped | refused, "text", "after", "seconds", ...}, with "no_room"
        where the disk was the reason. The driver's own lock on writing (optiscan/plustek/models.py) is opened for the steps of this
        command alone (`opens`) and closed again."""
        from optiscan.plustek import models
        c, self.asks, t0 = COMMANDS[command], "", self.clock()
        io = self._open()
        before = os.environ.get(models.TRIAL_VARIABLE)
        try:
            if io.model.key != models.step_model(c.step):
                r = {"result": "refused", "text": f"this command is not for an {io.model.name}"}
            elif reason := self._elsewhere(io, command):
                r = {"result": "refused", "text": reason}
            else:
                os.environ[models.TRIAL_VARIABLE] = opens(command)
                closed = next((step for step in (c.step, *c.more) if not models.step_allowed(io.model, step)), None)
                if closed:   # the driver would refuse a strip's frames only after its preview
                    r = {"result": "refused", "text": models.STEP_REFUSED % (io.model.name, closed)}
                else:
                    way = self._by_hand if io.model.key in models.BY_HAND else self._strip if c.step == "preview" else self._vendors
                    r = way(io, command, out, progress, cancelled)
            return {**r, "seconds": self.clock() - t0}
        finally:
            if before is None:
                os.environ.pop(models.TRIAL_VARIABLE, None)
            else:
                os.environ[models.TRIAL_VARIABLE] = before
            self.asks = ""
            io.close()

    def _elsewhere(self, io, command: str) -> str:
        """Why a command does not start here for which the driver itself takes the way the state asks for (a second scan,
        preview or load; the start of an 8200i, again or from away): the trial would be of something else than its button
        says. Reads only."""
        from optiscan.plustek.model135i import of135i
        from optiscan.plustek.model8200i import driver8200i
        c = COMMANDS[command]
        if not (c.at or by_hand(command) and c.scan is None):
            return ""
        driver = driver8200i if by_hand(command) else of135i
        name, _ = driver.stage(driver.read_state(io))
        return "" if fits(command, name) else f"the scanner reads as \"{name}\"; this starts from {' or '.join(starts()[command])}"

    def _vendors(self, io, command: str, out: Path, progress, cancelled) -> dict:
        """A step of the vendor's program on a 135i (optiscan/plustek/model135i/of135i.py)."""
        from optiscan.plustek.model135i import of135i
        from optiscan.plustek.sequences import load as load_seq
        from optiscan.plustek.chip.sequence import Aborted
        c, said, full = COMMANDS[command], [], []

        def say(text: str) -> None:
            said.append(text)
            self.asks = text

        def wait(io, seconds, found=None):
            """As the application waits (optiscan/plustek/model135i/driver135i.py), with this window's Stop."""
            end = self.clock() + seconds
            while self.clock() < end:
                if cancelled and cancelled():
                    raise Aborted("before any write: the wait for the holder was cancelled")
                if load_seq.wait_for_insert(io, WAIT_SLICE, self.clock, drop_others=True, found=found):
                    self.asks = ""
                    return True
            return False

        def data(got, total):
            if progress:
                progress(got / total)

        def ends() -> bool:
            if not full and _low(out):  # a write that fails stops the motor where the holder is
                full.append(True)
            return bool(full) or bool(cancelled and cancelled())

        run = of135i.Run(io, out, self.sleep, self.clock, say=say)
        run.split = False   # the lines go into the file as they came; two more files of 1 GB would stay on the owner's disk
        steps = {"start": run.start, "load": lambda: run.load(WAIT_FOR_HOLDER, wait), "eject": run.eject, "quit": run.quit, "out": run.out_,
                 "scan": lambda: run.scan(c.dpi, data, cancelled=ends, stop_at=STOP_AT if command == "scan:cancel" else None),
                 "infrared": lambda: run.scan(3600, data, True, ends)}
        try:
            r = steps[c.step]()
        except of135i.Refused as e:
            return {"result": "refused", "text": str(e)}
        except of135i.Stopped as e:
            refused = "before any write" in str(e)
            return {"result": "refused" if refused else "stopped", "text": str(e), "after": e.report.get("stage_after"), "said": said}
        early = r.get("cancelled", "")
        return _ended(FULL if full and early else early, r.get("stage_after"), command, said=said, **({"no_room": True} if full and early else {}),
                      **{k: r[k] for k in ("lines", "of_lines", "pass_seconds", "return_seconds", "move_seconds") if k in r})

    def _strip(self, io, command: str, out: Path, progress, cancelled) -> dict:
        """A round of the editor's own passes on a 135i (optiscan/plustek/model135i/strip135i.py)."""
        from optiscan.plustek.model135i import strip135i
        from optiscan.plustek.driver import Refused, Stopped
        try:
            r = strip135i.run(io, command.partition(":")[2], out, progress, cancelled, self.sleep, self.clock)
        except (Refused, Stopped) as e:
            sent = isinstance(e, Stopped) or (out / "preview").is_dir()
            return {"result": "stopped" if sent else "refused", "text": str(e), "after": getattr(e, "stage_after", None)}
        early = r["cancelled"]
        full = early == ON_PURPOSE and command != "strip:cancel" or "disk is full" in early  # nobody asked for it: the driver ends a pass so on a full disk
        lines = {"lines": r["preview_lines"] + r.get("frame_lines", 0), "of_lines": r["preview_lines"] + r.get("of_frame_lines", 0)} if "preview_lines" in r else {}
        return _ended(FULL if full else early, r["stage_after"], command, **({"no_room": True} if full else {}), **lines)

    def _by_hand(self, io, command: str, out: Path, progress, cancelled) -> dict:
        """A start or a scan of an 8200i or an 8300i (optiscan/plustek/model8200i/driver8200i.py)."""
        from optiscan.plustek.model135i import of135i
        from optiscan.plustek.model8200i import driver8200i
        from optiscan.plustek.chip.sequence import Aborted

        def ends() -> bool:
            if command == "scan8200:halt" and (out / DARK_LINES).is_file():
                raise Aborted(HALTED)
            return bool(cancelled and cancelled())

        run, how = driver8200i.Run(io, out, self.sleep, self.clock, say=lambda text: setattr(self, "asks", text)), COMMANDS[command].scan
        try:
            r = run.start() if how is None else run.scan(progress=progress, cancelled=ends, **how)
        except of135i.Refused as e:
            return {"result": "refused", "text": str(e), **({"no_room": True} if "not enough room" in str(e) else {})}
        except of135i.Stopped as e:
            if HALTED in str(e) and "the stop failed" not in str(e):
                return _ended(HALTED, e.report["stage_after"])
            return {"result": "stopped" if e.report["wrote"] else "refused", "text": str(e), "after": e.report["stage_after"]}
        full = r.get("disk_full", False)
        return _ended(FULL if full else r.get("cancelled", ""), r["stage_after"], command, **({"no_room": True} if full else {}),
                      **({k: r[k] for k in ("lines", "of_lines")} if r.get("of_lines") else {}))


class Pretend:
    """A made-up 135i, 8200i or 8300i that goes from stage to stage as the commands say."""

    AFTER = {"start": "started", "load": "loaded", "scan": "after scan", "infrared": "after scan", "preview": "after scan",
             "eject": "ejected", "quit": "warm, holder", "out": "started, holder"}   # by the driver's step; else "ready"
    CUT = {"scan:cancel": "scan stopped", "strip:cancel": "scan stopped", "scan8200:halt": "away"}

    def __init__(self, seconds: float = 0.0, product: int = 0x1436):
        self.stage = "cold" if product == 0x1436 else "not started"
        self.seconds, self.stops, self.asks = seconds, set(), ""   # `stops`: commands that stop half-way
        self.fails: dict = {}   # command -> the error it dies with half-way, one the driver has no answer for

    def available(self) -> str:
        return ""

    def look(self) -> dict:
        return {"stage": self.stage, "why": "", "registers": {"101": "e8"}}

    def run(self, command: str, out: Path, progress=None, cancelled=None) -> dict:
        c = COMMANDS[command]
        if not fits(command, self.stage):
            return {"result": "refused", "text": f"the scanner is not where `{c.step}` starts from", "seconds": 0.0}
        out.mkdir(parents=True, exist_ok=True)
        (out / f"usb-{time.strftime('%Y%m%d-%H%M%S')}-{c.step}.log").write_text("NOTE pretend\n")
        for i in range(10):
            time.sleep(self.seconds / 10)
            if progress and c.room:
                progress((i + 1) / 10)
        if command in self.fails or command in self.stops:
            self.stage = "away" if by_hand(command) else "other"
        if command in self.fails:
            raise self.fails[command]
        if command in self.stops:
            return {"result": "stopped", "text": "pretend: reg 0x101 = d9, expected f8", "after": self.stage, "seconds": self.seconds}
        (out / f"{c.step}.json").write_text(json.dumps({"step": c.step}))
        if c.step in ("scan", "infrared"):
            lines = 48 if command == "infrared" else 24
            (out / ("toggle.raw" if command == "infrared" else "pass.raw")).write_bytes(bytes(lines * 24 * 6))
            (out / "pass.json").write_text(json.dumps({"line_pixels": 24, "dpi": c.dpi}))
        if c.step == "preview":
            for name, dpi in (("preview/pass", 300), *((("frames/frame-1", 3600),) if c.more else ())):
                (out / name).parent.mkdir(exist_ok=True)
                (out / f"{name}.raw").write_bytes(bytes(24 * 24 * 6))
                (out / f"{name}.json").write_text(json.dumps({"line_pixels": 24, "dpi": dpi}))
            (out / "strip.json").write_text(json.dumps({"round": command.partition(":")[2]}))
        if c.scan and command != "scan8200:halt":
            (out / "pass.raw").write_bytes(bytes(24 * 24 * 6))
            (out / "pass.json").write_text(json.dumps({"line_pixels": 24, "window": {"dpi": c.scan["dpi"]}, "dpi": c.scan["dpi"]}))
        self.stage = self.CUT.get(command) or self.AFTER.get(c.step, "ready")
        return _ended(HALTED if self.stage == "away" else ON_PURPOSE if command.endswith(":cancel") else "", self.stage, seconds=self.seconds)
