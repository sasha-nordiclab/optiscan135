"""One test of a scanner: which step is where, the recordings and what they hold, the answers, the archive. Kept in
state.json of the test's folder after every change, so that a closed window loses nothing."""

from __future__ import annotations

import errno
import json
import re
import shutil
import threading
import time
import traceback
import zipfile
from pathlib import Path

from optiscan.core import runlog

from . import drive, infrared, plan
from .mac import Problem, Unread

VERSION = "0.13.0"
END_SECONDS = 20                            # a program that was asked to quit and has not is stopped after this long
FREE_GB = 10
OFF_SECONDS = 30
ERROR_FILE = "error.txt"                    # beside the log of a command of our driver that died: the error with its traceback
MIN_TRANSFERS = 100                         # less than this is not a scan
GONE = {"e00002c0", "e00002ed"}             # no device, not responding: the scanner was switched off or unplugged
GONE |= {"c0007000", "c0000e00", "c0010000"}   # the same from Windows, and a wait for a button that was given up
_FIELD = re.compile(r"(\w+)=(\S+)")
_MAIL = re.compile(r"[\w.+-]+(?:@|%40)[\w-]+(?:\.[\w-]+)+")


def measure(log: Path) -> dict:
    """What a recording holds, counted from its log."""
    out = {"commands": 0, "image_bytes": 0, "signals": 0, "errors": 0, "disconnects": 0, "seconds": 0.0}
    try:
        lines = log.open(errors="replace")
    except OSError:
        return out
    with lines:
        for line in lines:
            parts = line.split(" ", 3)
            if len(parts) < 3 or parts[1] not in ("CTL", "BULK", "ASYNC"):
                continue
            field = dict(_FIELD.findall(line))
            try:
                out["seconds"] = round(float(field.get("t", 0)), 1)
                size = int(field.get("len", 0))
            except ValueError:   # the last line of a program that was stopped may be cut short
                continue
            code = field.get("ret", "0")
            if code in GONE:
                out["disconnects"] += 1
            elif code != "0":
                out["errors"] += 1
            elif parts[1] == "CTL":
                out["commands"] += 1
            elif parts[2] == "IN" and (field.get("kind") == "int" or field.get("pipe") == "3"):   # the interrupt pipe: buttons
                out["signals"] += 1
            elif parts[2] == "IN":
                out["image_bytes"] += size
    return out


def good(step: plan.Step, m: dict) -> bool:
    return m["commands"] >= MIN_TRANSFERS and (not step.needs_image or m["image_bytes"] >= step.least)


def _holes(lost: dict) -> str:
    """What the recorder lost, in words; a wait or two that nothing answered at the end are the usual ones for a button."""
    parts = [f"{lost['clipped']} transfers are shorter than what the scanner sent"] if lost.get("clipped") else []
    parts += ["the file ends in the middle of a transfer"] if lost.get("cut") else []
    parts += [f"{lost['unanswered']} requests have no answer"] if lost.get("unanswered", 0) > 4 else []
    return f"The recorder lost part of the data: {', '.join(parts)}. Record again if you can; a lower resolution loses less." if parts else ""


UNREACHED = "The scanner could not be reached ({}). Check that it is on and that no scanning program is open, and try again."


class Run:
    def __init__(self, system, home: Path, desktop: Path, off_seconds: float = OFF_SECONDS, driver=None):
        self.system, self.home, self.desktop, self.off_seconds = system, home, desktop, off_seconds
        self.driver = driver or getattr(system, "driver", None) or drive.Real()   # OptiScan's own driver, for the trials of its commands
        self.lock = threading.RLock()
        self.folder: Path | None = None
        self.data = self._blank()
        self.busy: str | None = None     # cycle, prepare, record, read, pack
        self.phase = ""                  # of the fresh start: off, wait, on
        self.until = 0.0
        self.error = ""
        self.process = None
        self.log: Path | None = None
        self.progress = 0.0
        self.cancel = threading.Event()
        self.found: list[Path] = []      # pictures offered for the archive
        self.copies = home / "programs"  # where the Mac's copy of the scanning program is while it is recorded
        self.leftovers: list[dict] = []  # copies found there at the start
        self.notes: list[str] = []       # what the tester did by itself, for the first page
        self.command = ""                # the command of OptiScan's own driver that is running

    @staticmethod
    def _blank() -> dict:
        return {"tester": VERSION, "started": time.time(), "scanner": None, "program": None, "chosen": None, "label": "",
                "results": {}, "archive": None}

    # ---- the state ----

    def steps(self) -> list[plan.Step]:
        return plan.steps(self.model(), self._program(), self.data.get("chosen"), self.system.by_hand)

    def model(self) -> plan.Model:
        scanner = self.data["scanner"]
        return plan.model(scanner["product"], scanner["version"]) if scanner else plan.Model("", None)

    def _program(self) -> str:
        return self.data["program"]["kind"] if self.data["program"] else "the scanning program"

    def step(self, name: str, kind: str | None = None) -> plan.Step:
        found = next((s for s in self.steps() if s.id == name and kind in (None, s.kind)), None)
        if not found:
            raise Problem("There is no such step.")
        return found

    def save(self) -> None:
        if self.folder:
            part = self.folder / "state.json.part"
            part.write_text(json.dumps(self.data, indent=1))
            part.replace(self.folder / "state.json")

    def start(self) -> None:
        """Once, when the tester opens: what an earlier one left behind."""
        with self.lock:
            self._sweep()
            self.leftovers = self.system.leftovers(self.copies)

    def _sweep(self) -> None:
        """Raw recordings of a tester that crashed, in every test of the folder; those that wait to be read stay."""
        spare = set()
        for path in self.home.glob("test-*/state.json"):
            try:
                results = json.loads(path.read_text()).get("results", {})
            except (OSError, ValueError, AttributeError):
                continue
            spare |= {path.parent / f"raw-{Path(r['raw']).stem}" for r in results.values() if isinstance(r, dict) and r.get("status") == "unread" and r.get("raw")}
        try:
            count = self.system.sweep(self.home, spare)
        except Problem as e:
            self.notes.append(str(e))
            return
        if count:
            self.notes.append("A recording that an earlier run of the tester left unfinished was deleted: it still held what other USB devices had sent.")

    def remove_leftovers(self) -> None:
        with self.lock:
            self._idle()
            self.system.remove_copies(self.copies)
            self.leftovers = self.system.leftovers(self.copies)

    def _attempts(self, every: bool = False) -> list[Path]:
        """The files of the recordings that go into the archive: of each step the last one that was whole (the last one
        made, if none was), or all of them. A file no result names, such as a half-written one, is never taken."""
        names = []
        for result in self.data["results"].values():
            files = result.get("files") or []
            kept = result.get("kept") if result.get("kept") in files else None
            names += files if every else [kept or files[-1]] if files else []
        paths = []
        for name in dict.fromkeys(names):
            for path in (self.folder / name, self.folder / f"{name}.bulk", (self.folder / name).with_suffix(".program.txt")):
                if path.is_file() and path.name.startswith("usb-"):
                    paths.append(path)
        return paths

    def _own(self) -> list[Path]:
        """What the trials of OptiScan's own driver left, without the scans themselves (their small copies go)."""
        folders = {r["folder"] for result in self.data["results"].values() for r in result.get("runs", []) if r.get("folder")}
        return [p for name in sorted(folders) for p in sorted((self.folder / name).rglob("*"))
                if p.is_file() and (p.suffix != ".raw" or p.name.startswith("small-"))
                and not (p.parent.name == "frames" and p.suffix == ".bin")]   # a strip's calibration lines, in preview/ already

    def snapshot(self) -> dict:
        with self.lock:
            recorded = 0
            if self.busy == "record" and self.log:
                recorded = self.system.recorded(self.log)
            model, picked = self.model(), {s.id for s in self.steps()}
            more = [p for p in self._attempts(True) if p not in self._attempts()] if self.folder and not self.busy else []
            return {"label": self.data.get("label", ""), "names": list(model.names), "known": model.known,
                    "checks": [{"id": c.id, "title": c.title, "why": c.why, "usual": c.usual, "on": c.id in picked}
                               for c in plan.checks(model, self._program(), self.system.by_hand)],
                    "windowsOnly": model.windows_only and self.system.name == "mac",
                    "slot": "Leave the film out." if model.strip else "Leave the film holder out.",
                    "system": self.system.name, "ready": self.system.recorder_ready(),
                    "tester": VERSION, "scanner": self.data["scanner"], "program": self.data["program"],
                    "results": self.data["results"], "archive": self.data["archive"], "busy": self.busy, "phase": self.phase,
                    "left": max(0, round(self.until - time.time())) if self.phase == "wait" else 0, "error": self.error,
                    "recorded": recorded, "progress": self.progress, "folder": str(self.folder or ""),
                    "leftovers": self.leftovers, "notes": self.notes, "copies": str(self.copies),
                    "own": self._program() == plan.OWN, "command": self.command, "stages": drive.STAGES, "command_names": drive.NAMES, "stoppable": self.command.startswith(drive.STOPPABLE),
                    "scans": bool(self.command in drive.COMMANDS and drive.COMMANDS[self.command].room), "asks": getattr(self.driver, "asks", "") if self.busy == "drive" else "",
                    "due": {s.id: self._due(s) for s in self.steps() if s.kind == "drive"},
                    "earlier": {"files": len(more), "bytes": sum(p.stat().st_size for p in more)},
                    "steps": [s._asdict() for s in self.steps()],
                    "pictures": [{"id": i, "name": p.name, "bytes": p.stat().st_size if p.exists() else 0}
                                 for i, p in enumerate(self.found)]}

    def _due(self, step: plan.Step) -> str:
        """The command to go on with in this step, "" when none starts from where the scanner stands."""
        result = self.data["results"].get(step.id, {})
        return drive.due(step.commands, [r["command"] for r in result.get("runs", []) if r["result"] == "done"], (result.get("stage") or {}).get("stage"))

    def look(self) -> dict:
        """What is on USB and installed now."""
        devices = self.system.devices()
        for d in devices:
            m = plan.model(d["product"], d["version"])
            d.update(vendor=m.vendor, name=m.name, known=m.known, wanted=m.wanted, paper=d["product"] in plan.PAPER)
        programs = [p for p in self.system.programs() if self._fits(p)]
        if self._drivable(devices):
            programs.append(dict(plan.OWN_PROGRAM))
        return {"devices": devices, "programs": programs, "models": plan.catalogue()}

    def _fits(self, program: dict) -> bool:
        """Whether a scanning program can drive the chosen scanner on this system."""
        if not self.data["scanner"]:
            return True
        m = self.model()
        return program["kind"] in m.programs and not (m.windows_only and self.system.name == "mac")

    def _drivable(self, devices: list | None = None) -> bool:
        """Whether OptiScan's own driver is offered: a model it has untried commands for, on a Mac, with libusb there."""
        products = {d["product"] for d in (self.system.devices() if devices is None else devices)}
        chosen = (self.data["scanner"] or {}).get("product")
        return self.system.name == "mac" and bool(products & plan.DRIVEN) and chosen in (None, *plan.DRIVEN) and not self.driver.available()

    def _idle(self) -> None:
        if self.busy:
            raise Problem("Something is still going on. Wait until it has finished.")

    # ---- the steps ----

    def choose_scanner(self, product: int) -> None:
        with self.lock:
            self._idle()
            device = next((d for d in self.system.devices() if d["product"] == product), None)
            if not device:
                raise Problem("The scanner is no longer connected. Check its cable and its power.")
            if product in plan.PAPER:
                raise Problem("This is one of Plustek's paper scanners. The test is for film scanners.")
            device["name"] = plan.model(product, device["version"]).name
            unfinished = [p for p in sorted(self.home.glob(f"test-{product:04x}-*/state.json"))]
            self.folder = None
            for path in reversed(unfinished):   # go on with a test that was not packed
                try:
                    data = json.loads(path.read_text())
                except (OSError, ValueError):
                    continue
                if not data.get("archive"):
                    self.folder, self.data = path.parent, data
                    self._closed_in_a_command()
                    break
            if not self.folder:
                self.folder = self.home / f"test-{product:04x}-{time.strftime('%Y%m%d-%H%M%S')}"
                self.folder.mkdir(parents=True, exist_ok=True)
                self.data = self._blank()
            self._sweep()
            self.data["scanner"], self.error, self.found = device, "", []
            self.data["results"]["scanner"] = {"status": "done"}
            self.save()

    def _closed_in_a_command(self) -> None:
        """A command of our driver that was running when the tester was closed or killed: it goes into the file as one
        that stopped, with the log it left, and the state it left the scanner in is not known."""
        for result in self.data["results"].values():
            for run in result.get("runs", []):
                if run["result"] == "running":
                    run.update(result="stopped", failed="closed", text="The tester was closed while this command ran.")
                    result.update(status="check")
                    result.pop("stage", None)

    def recorder(self) -> None:
        """Opens the page the recorder comes from, or notes that it is there."""
        with self.lock:
            self._idle()
            self._has_scanner()
            self.step("recorder")
            if not self.system.recorder_ready():
                self.system.get_recorder()
            else:
                self.data["results"]["recorder"] = {"status": "done"}
                self.save()

    def choose_program(self, path: str) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            program = next((p for p in self.system.programs() if p["path"] == path and self._fits(p)), None)
            if path == plan.OWN_PROGRAM["path"] and self._drivable():
                program = {**plan.OWN_PROGRAM, "version": VERSION}
            if not program:
                raise Problem("This program is not there any more.")
            if self.data["program"] and self.data["program"]["kind"] != program["kind"]:   # it offers other checks
                self.data["chosen"] = None
                self.data["results"].pop("checks", None)
            self.data["program"], self.error = program, ""
            self.data["results"]["program"] = {"status": "done"}
            self.save()

    def choose_checks(self, ids: list, label: str) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            if not self.data["program"]:
                raise Problem("Choose the scanning program first.")
            chosen = [c.id for c in plan.checks(self.model(), self._program(), self.system.by_hand) if c.id in ids]
            if not chosen:
                raise Problem("Tick at least one check.")
            self.data["chosen"], self.data["label"], self.error = chosen, str(label).strip()[:100], ""
            self.data["results"]["checks"] = {"status": "done"}
            self.save()

    def _has_scanner(self) -> None:
        if not self.data["scanner"]:
            raise Problem("Find the scanner first.")

    def skip(self, name: str) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            if self.step(name).kind not in ("cycle", "record", "drive"):
                raise Problem("This step cannot be skipped.")
            old = self.data["results"].get(name, {})
            self.data["results"][name] = {**old, "status": "skipped"}
            self.save()

    def answer(self, name: str, odd: bool, note: str) -> None:
        with self.lock:
            self._idle()
            kind = self.step(name).kind
            if kind not in ("record", "drive"):
                raise Problem("There is no such step.")
            result = self.data["results"].get(name)
            if not result or ("measured" not in result if kind == "record" else not result.get("runs")):
                raise Problem("Record this step first." if kind == "record" else "Run a command of this step first.")
            result.update(odd=bool(odd), note=str(note)[:2000], status="done")
            self.save()

    def _work(self, busy: str, job) -> None:
        """Runs a job on a thread; a failure ends up in `error`."""
        self.busy, self.error = busy, ""
        self.cancel.clear()

        def work():
            problem = ""
            try:
                job()
            except Problem as e:
                problem = str(e)
            except OSError as e:
                if e.errno == errno.ENOSPC:
                    problem = "The disk is full. Free some space and try again."
                elif isinstance(e, PermissionError):
                    problem = f"The tester is not allowed to write {e.filename or 'a file'}. Check that the folder can be written to, and try again."
                else:
                    problem = f"Something went wrong with a file: {e.strerror or e} ({e.filename or type(e).__name__})."
            except Exception as e:
                problem = f"Something went wrong inside the tester ({type(e).__name__}: {e}). Please tell us about it."
            with self.lock:
                self.busy, self.phase, self.process, self.error = None, "", None, problem
        threading.Thread(target=work, daemon=True).start()

    def _there(self) -> bool:
        return any(d["product"] == self.data["scanner"]["product"] for d in self.system.devices())

    def cycle(self) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            self.phase = "off"
            self._work("cycle", self._cycle)

    def _cycle(self) -> None:
        while self._there():
            if self.cancel.wait(0.5):
                return
        self.until, self.phase = time.time() + self.off_seconds, "wait"
        while time.time() < self.until:
            if self.cancel.wait(0.2):
                return
            if self._there():
                raise Problem("The scanner was switched on too early. Start this step again and wait for the countdown.")
        self.phase = "on"
        while not self._there():
            if self.cancel.wait(0.5):
                return
        with self.lock:
            self.data["results"]["cycle"] = {"status": "done"}
            self.save()

    def record(self, name: str) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            step = self.step(name, "record")
            if not self.data["program"]:
                raise Problem("Choose the scanning program first.")
            open_now = self.system.running()
            if open_now:
                raise Problem(f"{' and '.join(open_now)} is open. {"Close it" if self.system.by_hand else "Quit it with Cmd+Q"}, then start the recording.")
            if not self._there():
                raise Problem("The scanner is not connected. Check its cable and its power.")
            if shutil.disk_usage(self.folder).free < FREE_GB * 1e9:
                raise Problem(f"Recording needs {FREE_GB} GB of free disk space. Free some and try again.")
            self._work("prepare", lambda: self._record(step))

    def _record(self, step: plan.Step) -> None:
        try:
            binary = self.system.prepare(self.data["program"], self.copies)
            if self.cancel.is_set():
                return
            log = self.folder / f"usb-{time.strftime('%Y%m%d-%H%M%S')}-{step.id}.log"
            with self.lock:
                self.log, self.process = log, self.system.launch(binary, log)
                self.busy = "record"
            process, killed = self.process, False
            while process.poll() is None:
                if self.cancel.wait(0.3):
                    process.terminate()
                    killed = self._wait_for_the_end(process)
        finally:
            self.system.discard(self.copies)   # no copy of a scanning program outlives its recording
        with self.lock:
            self.busy = "read"
        self._read(step, log, {"stopped": self.cancel.is_set() and not self.system.by_hand, "killed": killed,
                               "exit": process.poll(), "cut": self.system.ended(process)})

    def _wait_for_the_end(self, process) -> bool:
        """After the program was asked to quit: waits, then stops the one the tester itself started, and never waits for
        ever. Returns whether it had to be stopped."""
        end = time.time() + END_SECONDS
        while process.poll() is None:
            if time.time() > end:
                self.system.kill(process)
                end = time.time() + 5
                while process.poll() is None:
                    if time.time() > end:
                        raise Problem("The recorder does not stop. Restart Windows and record this step again." if self.system.by_hand else
                                      "The program does not quit. Restart the Mac and record this step again.")
                    time.sleep(0.1)
                return True
            time.sleep(0.1)
        return False

    def _read(self, step: plan.Step, log: Path, how: dict) -> None:
        """Makes a result of a recording that has ended."""
        with self.lock:
            old = {k: v for k, v in self.data["results"].get(step.id, {}).items() if k in ("files", "kept")}
        try:
            lost = self.system.finish(log, self.data["scanner"]["product"])
        except Unread:
            with self.lock:
                self.data["results"][step.id] = {**old, "status": "unread", "raw": log.name, "how": how}
                self.save()
            raise
        measured = {**measure(log), **lost}
        whole = good(step, measured) and not how.get("cut")
        warnings = [w for w in (how.get("cut"), _holes(lost)) if w]
        result = {**old, "status": "check" if good(step, measured) else "empty", "measured": measured,
                  "files": [*old.get("files", []), log.name], "stopped": how.get("stopped", False)}
        if how.get("killed"):
            result["killed"] = True
        if how.get("exit"):
            result["exit"] = how["exit"]
        if whole:
            result["kept"] = log.name
        if step.infrared is not None and good(step, measured):
            seen = infrared.passes(log)
            result["infrared"] = seen
            if step.infrared and not any(seen.values()):
                warnings.append("Infrared did not switch on in this recording: the scanner was never told to use its infrared light. " + step.hint)
            elif not step.infrared and any(seen.values()):
                warnings.append("Infrared was on in this recording, and this step needs a scan without it. Switch the infrared dust removal off in the program and record again.")
        if warnings:
            result["warnings"] = warnings
        with self.lock:
            self.data["results"][step.id] = result
            self.save()

    def reread(self, name: str) -> None:
        """Reads once more a recording that could not be read, because the disk was full."""
        with self.lock:
            self._idle()
            self._has_scanner()
            step = self.step(name, "record")
            result = self.data["results"].get(name, {})
            if result.get("status") != "unread":
                raise Problem("There is no recording here that waits to be read.")
            self._work("read", lambda: self._read(step, self.folder / result["raw"], result.get("how", {})))

    def stop(self) -> None:
        """Ends the wait for the power switch, the program that is being recorded, the wait for the holder, or a scan of
        OptiScan's own driver. Nothing else can be stopped."""
        if self.busy in ("cycle", "prepare", "record") or (self.busy == "drive" and self.command.startswith(drive.STOPPABLE)):
            self.cancel.set()

    # ---- OptiScan's own driver ----

    def drive(self, name: str, command: str) -> None:
        """One command of the driver, started by the person. Reading the state writes nothing to the scanner."""
        with self.lock:
            self._idle()
            self._has_scanner()
            step = self.step(name, "drive")
            if command != "stage" and command not in step.commands:
                raise Problem("This step has no such command.")
            open_now = self.system.running()
            if open_now:
                raise Problem(f"{' and '.join(open_now)} is open. Quit it with Cmd+Q: two programs cannot drive the scanner at once.")
            if not self._there():
                raise Problem("The scanner is not connected. Check its cable and its power.")
            room = drive.COMMANDS[command].room if command != "stage" else 0
            free = shutil.disk_usage(self.folder).free / 1e9
            if room and free < room + drive.SPARE_GB:   # what writes no scan is never kept from bringing the holder out
                raise Problem(f"{drive.NAMES[command]} needs {room + drive.SPARE_GB:.1f} GB of free disk space, and {free:.1f} GB are free. Nothing was sent to the scanner. Free some space and press it again.")
            self.command, self.progress = command, 0.0
            self._work("drive", lambda: self._drive(step, command))

    def _drive(self, step: plan.Step, command: str) -> None:
        def note(**more) -> None:
            with self.lock:
                result = self.data["results"].setdefault(step.id, {})
                result.update(more)
                self.save()

        def look() -> str | None:
            """The state read and kept; None when it could not be read, which is kept too."""
            try:
                seen, said = self.driver.look(), ""
            except Exception as e:   # what is known already stands
                said = f"{type(e).__name__}: {e}"
                seen = {"stage": None, "why": said, "registers": {}}
            note(stage=seen)
            if said and command == "stage":
                raise Problem(UNREACHED.format(said))
            return seen["stage"]
        try:
            if command == "stage":
                look()
                note(status="done" if step.commands == ("stage",) else self.data["results"].get(step.id, {}).get("status", "part"))
                return
            name = f"own-{step.id}-{time.strftime('%Y%m%d-%H%M%S')}-{drive.GATE[command]}"
            folder = next(p for p in (self.folder / f"{name}{more}" for more in ("", *(f"-{n}" for n in range(2, 100)))) if not p.exists())   # two within a second
            run = {"command": command, "at": time.time(), "result": "running", "seconds": 0.0, "folder": folder.name}
            with self.lock:   # before the first transfer: a tester that is closed or killed now still knows of the log
                result = self.data["results"].setdefault(step.id, {})
                result["runs"] = [*result.get("runs", []), run]
                self.save()

            def progress(part: float) -> None:
                self.progress = part
            try:
                got = self.driver.run(command, folder, progress, self.cancel.is_set)
            except Exception as e:   # a USB error, the disk, a fault of the program: no answer of the driver's own
                got = self._died(e, folder, time.time() - run["at"])
            if folder.is_dir():
                try:
                    got["small"] = drive.smalls(folder)
                except Exception as e:   # the disk is full, or the files were cut short: the run is told all the same
                    got["small_error"] = f"{type(e).__name__}: {e}"
            run = {**run, **got}
            if not folder.is_dir():
                del run["folder"]
            with self.lock:
                result = self.data["results"][step.id]
                runs = result["runs"] = [*result["runs"][:-1], run]
                done = {r["command"] for r in runs if r["result"] == "done"}
                ends = sum(r["command"] == step.commands[-1] and r["result"] == "done" for r in runs)
                whole = ends >= step.rounds and all(c in done for c in step.commands if not c.startswith("start"))
                result["status"] = "check" if whole or got["result"] == "stopped" else "part"
                self.save()
            stage = look()
            if run["result"] != "done":   # where to go on from is told by the scanner, not by the command
                run["next"] = drive.way_on(run, step.commands, stage, self._ways_out(step))
                if run.get("failed"):
                    run["after"] = stage
                self.save()
            if run.get("failed"):
                raise Problem(f"{run['text']} {run['next']}")
        finally:
            self.command = ""

    def _ways_out(self, step: plan.Step) -> tuple:
        """The commands of other steps that help a scanner left half-way: the step's title and the command."""
        steps = [s for s in self.steps() if s.id != step.id and s.kind == "drive"]
        return tuple((s.title, c) for c in ("home8200", "out") for s in reversed(steps) if c in s.commands)   # the last with "out": for a holder that stays inside

    @staticmethod
    def _died(e: Exception, folder: Path, seconds: float) -> dict:
        """The result of a command that died with `e`: "failed" names the error. It counts as one that stopped, or as one
        that sent nothing when the driver had not begun its log yet; the traceback is laid beside that log."""
        began, said = folder.is_dir(), f"{type(e).__name__}: {e}"
        try:
            folder.mkdir(parents=True, exist_ok=True)
            (folder / ERROR_FILE).write_text(f"{runlog.written_text()}\n{''.join(traceback.format_exception(e))}", encoding="utf-8")
        except OSError:   # the disk may be what failed; the error itself is in the result
            pass
        full = drive.disk_full(e)
        text = ("The disk of this computer is full, and the command ended there. What it wrote is kept." if full
                else f"The command ended with an error the tester does not know ({said}). Its log is kept for the file you send." if began else UNREACHED.format(said))
        return {"result": "stopped" if began else "refused", "failed": type(e).__name__, "text": text, "after": None, "seconds": seconds, **({"no_room": True} if full else {})}

    # ---- the archive ----

    def look_for_pictures(self) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            self.found = self.system.pictures(self.data["started"])

    def report(self) -> str:
        scanner, program = self.data["scanner"], self.data["program"] or {}
        lines = [f"# Scanner test: {scanner['name']}", "", f"- Written on it: {' '.join(self.data.get('label', '').split()) or 'not said'}",
                 f"- USB: {plan.vendor_of(scanner['product']):04x}:{scanner['product']:04x}, version {scanner['version']:04x}, {scanner.get('usb_name') or 'no name'}",
                 f"- Program: {program.get('name', 'none')} {program.get('version', '')}".rstrip(), f"- Tester: {VERSION}",
                 f"- Its driver: {runlog.written_text()}"]
        lines += [f"- {k}: {v}" for k, v in self.system.facts().items()]
        lines += ["", "| Step | Result | Commands | Image data | Button signals | USB errors | Infrared | Odd |", "|---|---|---|---|---|---|---|---|"]
        notes = []
        picked = {s.id for s in self.steps()}
        every = [s for s in self.steps() if s.kind == "cycle"] + [
            c for c in plan.checks(self.model(), self._program(), self.system.by_hand) if c.id in picked or c.id in self.data["results"]]
        for step in every:
            r = self.data["results"].get(step.id, {})
            m = r.get("measured")
            cells = [m["commands"], f"{m['image_bytes'] / 1e6:.0f} MB", m["signals"], m["errors"]] if m else [""] * 4
            odd = "" if "odd" not in r else "yes" if r["odd"] else "no"
            seen = r.get("infrared")
            light = "" if seen is None else "no" if not any(seen.values()) else ", ".join(f"{k} {v}" for k, v in seen.items() if v)
            lines.append("| " + " | ".join(map(str, [step.title, r.get("status", "not done"), *cells, light, odd])) + " |")
            if r.get("note"):
                notes.append(f"- {step.title}: " + " ".join(r["note"].split()))
            notes += [f"- {step.title}, the tester: {w}" for w in r.get("warnings", [])]
            if len(r.get("files", [])) > 1:
                notes.append(f"- {step.title}: recorded {len(r['files'])} times; whole: {r.get('kept', 'none')}")
        tried = []
        for step in every:
            r = self.data["results"].get(step.id, {})
            if r.get("stage") and step.kind == "drive":
                seen = r["stage"]
                tried.append(f"- {step.title}: the scanner reads as \"{seen.get('stage')}\" {seen.get('why') or ''} "
                             + " ".join(f"{k}={v}" for k, v in seen.get("registers", {}).items()))
            for run in r.get("runs", []):
                how = run["result"] + (f" (failed: {run['failed']})" if run.get("failed") else "")
                tried.append(f"- {step.title}, {run['command']}: {how}, {run.get('seconds', 0):.1f} s from {time.strftime('%H:%M:%S', time.localtime(run['at']))}, then \"{run.get('after')}\""
                             + (f", {run['lines']} lines of {run['of_lines']}" if "lines" in run else "") + (f": {run['text']}" if run.get("text") else "")
                             + (f" ({run['folder']})" if run.get("folder") else ""))
        return "\n".join(lines + (["", "## OptiScan's own driver", "", *tried] if tried else []) + (["", "## Notes", "", *notes] if notes else [])) + "\n"

    def pack(self, pictures: list[int], every: bool = False) -> None:
        with self.lock:
            self._idle()
            self._has_scanner()
            if not any("measured" in r or r.get("runs") or r.get("stage") for r in self.data["results"].values()):
                raise Problem("Nothing has been recorded yet.")
            chosen = [self.found[i] for i in pictures if isinstance(i, int) and 0 <= i < len(self.found)]
            self.progress = 0.0
            self._work("pack", lambda: self._pack(chosen, bool(every)))

    def _pack(self, pictures: list[Path], every: bool = False) -> None:
        """Only the recordings the results name and the chosen pictures; of a step recorded several times the last whole
        one, unless `every`. The person's home folder and e-mail addresses are taken out of the texts."""
        name = f"scanner-test-{self.data['scanner']['product']:04x}-{time.strftime('%Y%m%d-%H%M%S')}"
        files = self._attempts(every)
        own = self._own()
        total = sum(p.stat().st_size for p in files + own + pictures) or 1
        if shutil.disk_usage(self.desktop).free < total + 1e9:
            raise Problem("There is not enough free disk space for the file. Free some and try again.")
        target, part = self.desktop / f"{name}.zip", self.desktop / f"{name}.zip.part"
        done = 0
        try:
            with zipfile.ZipFile(part, "w", zipfile.ZIP_DEFLATED, compresslevel=1) as z:
                z.writestr(f"{name}/report.md", self._private(self.report(), words=False))
                z.writestr(f"{name}/state.json", self._private(json.dumps(self.data, indent=1), words=False))
                taken = set()
                for path in files + own + pictures:
                    inside = path.relative_to(self.folder).as_posix() if path in own else path.name
                    if path in pictures:
                        n = 2
                        while inside in taken:
                            inside, n = f"{path.stem}-{n}{path.suffix}", n + 1
                        taken.add(inside)
                        inside = f"pictures/{inside}"
                    said = path in own and path.suffix in (".log", ".json", ".txt")   # an error names files and their folders
                    if said or path.name.endswith(".program.txt"):
                        z.writestr(f"{name}/{inside}", self._private(path.read_text(encoding="utf-8" if said else None, errors="replace"), words=not said))
                        done += path.stat().st_size
                        continue
                    with path.open("rb") as source, z.open(f"{name}/{inside}", "w", force_zip64=True) as sink:
                        while block := source.read(1 << 20):
                            sink.write(block)
                            done += len(block)
                            self.progress = done / total
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
        with self.lock:
            self.data["archive"] = {"path": str(target), "name": target.name, "bytes": target.stat().st_size}
            self.data["results"]["pack"] = {"status": "done"}
            self.save()

    @staticmethod
    def _private(text: str, words: bool = True) -> str:
        """Without the home folder, the user's name and e-mail addresses. `words`: the name wherever it stands as a word
        (what a program printed); otherwise only as a part of a path, so that a user called "scanner" does not rename
        the keys of state.json."""
        home = Path.home()
        text = text.replace(str(home), "~").replace(str(home).replace("\\", "\\\\"), "~")
        name = re.escape(home.name)
        text = re.sub(rf"\b{name}\b" if words else rf"(?<=[/\\]){name}(?!\w)", "user", text)
        return _MAIL.sub("(e-mail)", text)

    def reveal(self) -> None:
        if self.data["archive"]:
            self.system.reveal(Path(self.data["archive"]["path"]))

    def tell(self) -> None:
        """Opens a new issue on GitHub in the person's browser, with the scanner's name in its title and nothing else."""
        from urllib.parse import quote
        name = self.data.get("label") or (self.data["scanner"] or {}).get("name") or "a scanner"
        self.system.browse("https://github.com/sasha-nordiclab/optiscan135/issues/new?title=" + quote(f"Scanner test: {name}"))
