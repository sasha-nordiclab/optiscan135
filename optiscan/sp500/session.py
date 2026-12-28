"""One session with an SP-500, from the switch to the switch: a program that stays alive, answers the scanner all the time, and
takes the steps one at a time as they are typed.

A step is refused, with nothing sent, when it is not its turn (`NotNow`). Whatever goes otherwise than on the recorded scanner
halts the session: nothing more is sent but what gives the film back and switches off. The scanner is not asked twice for
anything. Everything is kept in the session's own folder: every byte (transcript.py), what was said here, the scanner's files,
every picture as it came. The files hold the unit's number and calibration, so the folder belongs in `local/`.

What the scanner does in each step, and where that is known from: docs/sp500.md, "From the switch to a warm light", "A strip"."""

from __future__ import annotations

import argparse
import json
import re
import shlex
import struct
import sys
import threading
import time
from array import array
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path

from . import message as m
from . import requests as r
from . import service, unit
from .blocks import BlockError
from .client import Client, Undelivered
from .guard import Refused
from .link import Disconnected, Link, LinkError, Timeout
from .transcript import Transcript

BACK = 20.0         # seconds the application may take to start and come back to USB; 6 were seen
WARM = 300.0        # the light; 130 were seen
FILM_TIME = 120.0   # for somebody to put the strip in
PLACED = 30.0
KINDS = {r.NEGATIVE: "a colour negative", r.POSITIVE: "a slide", r.BLACK_AND_WHITE: "black and white"}
OUT = 120.0          # a whole roll told that it was out after 1 to 69 s, 2026-12-27; it may wait for somebody to take the end
LIVE_EVERY = 0.06
TOO_EARLY = 0xF016    # came as a strip was put in before anybody asked for one, and went by itself, 2026-12-27; Fujifilm's notice that the dark table is taken again
IN_PASSING = {TOO_EARLY, 0x15ED, 0x15EE, 0x3202, 0x3203, 0x3204}  # messages that tell of work going on, not of a fault

HELP = """\
start               start the scanner's application (it goes from USB and comes back)
power               power and carrier; no film may be inside
init                hand the unit its own record back, take its files, warm the light up (some 3 minutes)
calibrate           45 s, no film inside
currents SET mA...  negative or slide with four numbers (red green blue infrared), live with three; `-` leaves a light as it is.
                    Until the next init or the switch; the scanner keeps nothing for good. After init, no film inside. Sent to no scanner yet
sensor LIGHT MS     one frame straight from the sensor: red, green, blue, infrared or all, a shot of MS ms (1 to 511); `--set slide|live`,
                    `--corrections N`. The scanner's maintenance mode is entered for it and left again; calibrate again after it.
                    After init, no film inside. Sent to no scanner yet
table               the currents the lights flash with now, as their board tells them; changes nothing, and may be asked after a refusal too
measure WHAT        leds (22 s), drain (masks out of the carrier first), offset, dark or grey: the scanner finds them again and tells; then only eject and off.
                    offset, dark and grey were sent to no scanner yet; grey leaves the list it found as a file in the session's folder.
                    Refused with nothing sent when the scanner's state is not what the measurement needs; `measure drain anyway` asks all the same
film                wait for a strip, then take it in up to the first frame
preview             preview every frame of the strip
focus               on the last frame
fine FRAME ...      scan one frame, from the last to the first; `fine -h` has the settings
eject               give the strip back
off                 light off, scanner off
state               what the scanner said last; sends nothing
quit                end this program"""


class NotNow(Exception):
    """It is not the turn of this step. Nothing was sent."""


class Trouble(Exception):
    """The scanner did something else than expected."""


class Stopped(Exception):
    """Somebody asked for it."""


def find_record(path: Path) -> r.UnitRecord:
    """The record of a unit: the file the scanner gives, or the folder Fujifilm's program keeps of it, `Luke<number>`, in which the
    names may begin with the number too. `path` may also be the folder above, when there is one unit in it. ValueError tells why not."""
    path = Path(path)
    if not path.is_dir():
        return r.UnitRecord.from_file(path.read_bytes())
    own = _of_program(path)
    units = [own] if own else [found for folder in sorted(p for p in path.iterdir() if p.is_dir()) if (found := _of_program(folder))]
    if not units:
        raise ValueError(f"no {r.SETUP_FILE} with {r.COUNTERS_FILE} in {path}")
    if len(units) > 1:
        raise ValueError("several units, name the folder of one: " + ", ".join(setup.parent.name for setup, _ in units))
    setup, counters = units[0]
    record = r.UnitRecord.from_program(setup.read_bytes(), counters.read_bytes())
    for name in (setup.parent.name, setup.name, counters.name):
        said = re.match(r"(?:luke)?(\d{5,})(?:_|$)", name, re.IGNORECASE)
        if said and int(said[1]) != record.number:
            raise ValueError(f"unit {record.number} in {setup.name}, and {name} is named for another")
    return record


def _of_program(folder: Path) -> tuple[Path, Path] | None:
    found = []
    for wanted in (r.SETUP_FILE, r.COUNTERS_FILE):
        files = [p for p in folder.iterdir() if p.is_file() and re.fullmatch(rf"(\d+_)?{re.escape(wanted)}", p.name, re.IGNORECASE)]
        if len(files) > 1:
            raise ValueError(f"more than one {wanted} in {folder}")
        found += files
    return tuple(found) if len(found) == 2 else None


def write_picture(path: Path, scan: r.Fine, shots: list[bytes]) -> str:
    """A frame as a TIFF of the scanner's own 10 bits, larger where the film is denser: its name, or why there is none. The shots
    are kept whatever becomes of it."""
    try:
        from optiscan.picture import honeycomb
    except ImportError:
        return "the shots are kept; numpy is needed to put them together"
    if len(shots) == 8:
        return "the shots are kept; eight are not put together here"
    from optiscan.core.tiff import write
    try:
        picture = honeycomb.picture(shots, *scan.window[2:])[:3].transpose(1, 2, 0) << 6
        write(path, *scan.size, (row.astype("<u2").tobytes() for row in picture), 3900 if len(shots) == 4 else 1950)
    except (OSError, ValueError) as e:
        return f"the shots are kept, the picture could not be written: {e}"
    return path.name


class Session:
    """`open_pipes` gives the pipes for link.Link and their clock, and is called again when the scanner comes back to USB. `record`
    is the unit's own (requests.UnitRecord); without it the session goes no further than the carrier."""

    ALWAYS = ("eject", "off")       # what is left when the session has halted

    def __init__(self, open_pipes: Callable[[], tuple], folder: Path, say: Callable[[str], None] = print,
                 record: r.UnitRecord | None = None, sleep: Callable[[float], None] = time.sleep, now: Callable[[], datetime] = datetime.now):
        self.folder, self.record = Path(folder), record
        self.number: int | None = None                  # of the unit, as it says itself when it is powered
        self.halted: str | None = None
        self.gone = False
        self.state: r.State | None = None
        self.shown: dict[int, str] = {}                 # messages of the scanner that it has not cleared
        self.previews: dict[int, list[bytes]] = {}
        self.done: set[str] = set()
        self.stopping = self.busy = False
        self.client: Client | None = None
        self._open_pipes, self._say, self._sleep, self._now = open_pipes, say, sleep, now
        self._last: dict[int, m.Message] = {}           # by code, what came last
        self._leaving = False                           # in eject and off
        self._ignored: set[int] = set()                 # what the scanner complained of before them
        self._next_frame = 0                            # the highest that may be scanned: the strip runs back
        self._fines = 0
        self.kind: int | None = None                    # of film, as the scanner was told last; None: not by this session
        self.currents: dict[str, tuple[int | None, ...]] = {}  # what `currents` set, in tenths of a mA, by requests.SETS
        self.maintenance = False  # the scanner is in its maintenance mode, which has to be left before anything else
        self.shots = 0            # frames taken straight from the sensor
        self.table: dict[str, tuple[int, ...]] = {}  # what `table` read last, in tenths of a mA, by requests.SETS
        self.measured: dict[str, tuple[int, ...]] = {}  # what the scanner found in `measure`, by requests.MEASURES
        self._went_on = False                           # from an earlier session, whose steps this one did not see
        self._writing = threading.Lock()
        self._attended = self._transcript = self._pipes = None
        self.folder.mkdir(parents=True, exist_ok=False)
        self._lines = (self.folder / "session.txt").open("x", encoding="utf-8", buffering=1)

    # ---- the connection

    def connect(self) -> r.Versions:
        """Find the scanner and ask what it is doing; nothing in it moves or starts."""
        self._pipes, clock = self._open_pipes()
        self._transcript = Transcript(self._pipes, self._free("bytes.txt"), clock)
        self.client = Client(Link(self._transcript, clock), now=self._now, log=self._write, keep=self._keep, heard=self._heard)
        self.client.greet()
        versions = self.client.versions()
        self.say(f"Programs in the scanner: {versions.main} | {versions.signal} | {versions.mechanics}")
        self._attended = self.client.attended()
        self._attended.__enter__()
        return versions

    def begin(self, earlier: Path | None = None) -> None:
        """`earlier`: the folder of the session that left the scanner on, to go on from where that one was."""
        running = self.connect().application
        if running and earlier is not None:
            self._take_up(Path(earlier))
        elif running:
            self.halted = ("the scanner's application was running before this session, and what it is doing cannot be told. "
                           "Take any film out (`eject`), `off`, switch it off, wait 30 s, switch it on, and begin again")
            self.say(f"Halted: {self.halted}.")
        else:
            self.say("The scanner waits to be started. Next: start")

    @staticmethod
    def _last_state(folder: Path) -> r.State | None:
        """What the scanner told last in the session of `folder`, or in the one before it: it tells of changes only."""
        for _ in range(50):
            files = sorted((p for p in folder.glob("bytes*.txt")), key=lambda path: path.stat().st_mtime_ns, reverse=True)
            for path in files:
                told = re.findall(r"^\S+ < \S+ \d+ \S*32013101b1050044([0-9a-f]{136})$", path.read_text(encoding="utf-8"), re.MULTILINE)
                if told:
                    return r.State.unpack(bytes.fromhex(told[-1]))
            before = re.search(r"Going on from (\S+)", (folder / "session.txt").read_text(encoding="utf-8"))
            if not before or not (folder.parent / before[1] / "session.txt").exists():
                return None
            folder = folder.parent / before[1]
        return None

    def _take_up(self, earlier: Path) -> None:
        """What the earlier session had done holds as long as the scanner was neither switched off nor told to be. It is written into
        this one's folder as well, so that the next can go on from here."""
        done, frames, scanned, previewed = [], [], None, False
        for line in (earlier / "session.txt").read_text(encoding="utf-8").splitlines():
            words = line.partition(" ")[2]
            if step := re.fullmatch(r"--- (\w+): done", words):
                done.append(step[1])
            elif words.startswith("--- off"):
                done = []
            elif step := re.match(r"--- (film|preview|eject)\b(?!:)", words):
                done = [d for d in done if d not in ("preview", "focus") and (d != "film" or step[1] == "preview")]
                frames, scanned, previewed = [], None, False
            elif "reply to preview" in words:  # it ended; whatever this side made of it
                previewed = True
            elif frame := re.match(r"\*   Frame (\d+)(?:, dense.*)?$", words):
                frames.append(int(frame[1]))
            elif frame := re.match(r"\* scan-\d+-frame-(\d+):", words):
                scanned = int(frame[1])
            elif unit := re.fullmatch(r"\*   This is unit (\d+)", words):
                self.number = int(unit[1])
        if "calibrate" not in done:
            self.halted = f"{earlier.name} did not leave the scanner on and calibrated"
            self.say(f"Halted: {self.halted}.")
            return
        self._went_on = True
        self.say(f"Going on from {earlier.name}")
        self.say(f"  This is unit {self.number}")
        self.done = {*done, "powered"}
        if self.state is None and (state := self._last_state(earlier)) is not None:
            self.state = state
            self.say(f"  The scanner told last: {self._state_in_words()}")
        for step in STEPS:
            if step in self.done and step not in ("preview", "focus"):
                self._write(f"--- {step}: done")
        if previewed and frames and "film" in self.done:
            self._write("--- preview (kept)")
            for frame in frames:
                files = sorted(earlier.glob(f"preview-{frame:02}*.bin"), key=lambda path: path.stat().st_mtime_ns)
                self.previews[frame] = [[path for path in files if "second" not in path.name][-1].read_bytes()]
                (self.folder / f"preview-{frame:02}.bin").write_bytes(self.previews[frame][0])
                self._write(f"*   Frame {frame}")
            self._write("  reply to preview, in the earlier session")
            self._write("--- preview: done")
            self.done.add("preview")
            self._next_frame = scanned or max(frames)
            if "focus" in self.done:
                self._write("--- focus: done")
            if scanned:
                self._write(f"* scan-00-frame-{scanned:02}: in the earlier session")
        self.say(f"{len(self.previews)} frames previewed. Next: " + ("focus" if self.previews and "focus" not in self.done else
                 f"fine {self._next_frame}" if self.previews else "eject, or film"))

    def _disconnect(self) -> None:
        attended, self._attended = self._attended, None
        if attended is not None:
            attended.__exit__(None, None, None)
        for thing in (self._transcript, self._pipes):
            if hasattr(thing, "close"):
                thing.close()
        self._transcript = self._pipes = None

    def close(self) -> None:
        if self.maintenance and not self.gone:  # never leave the scanner in its maintenance mode
            try:
                self._leave_maintenance()
            except Exception as e:  # noqa: BLE001
                self.say(f"The maintenance mode could not be left ({e or type(e).__name__}): switch the scanner off by its own switch")
        self._disconnect()
        self._write("--- closed")
        with self._writing:
            self._lines.close()

    # ---- what is said and kept

    def say(self, words: str) -> None:
        self._write(f"* {words}")
        self._say(words)

    def _write(self, line: str) -> None:
        with self._writing:
            if not self._lines.closed:
                try:
                    self._lines.write(f"{datetime.now():%H:%M:%S.%f} {line}\n")
                except OSError:
                    pass  # a full disk: the scan is worth more than its story

    def _free(self, name: str) -> Path:
        """A place in the folder where nothing is yet."""
        path, n = self.folder / name, 1
        while path.exists():
            n += 1
            path = self.folder / f"{Path(name).stem}-{n}{Path(name).suffix}"
        return path

    def _keep(self, name: str, data: bytes) -> None:
        path = self._free(Path(name.replace("\\", "/")).name or "unnamed")
        path.write_bytes(data)
        self.say(f"The scanner gave its file {name}: {path.name}, {len(data)} bytes")

    def _heard(self, message: m.Message) -> None:
        """Called for every message for this side, by whichever thread took it."""
        self._last[message.code] = message
        if message.code == m.STATE:
            before, self.state = self.state, r.State.unpack(message.body)
            if before is None or (before.film, before.ready, before.stage, before.carrier_lost) != (
                    self.state.film, self.state.ready, self.state.stage, self.state.carrier_lost):
                self.say("  " + self._state_in_words())
        elif message.code in (m.MESSAGE_SHOW, m.MESSAGE_CLEAR) and len(message.body) >= 8:
            _, number = r.shown(message)
            if message.code == m.MESSAGE_CLEAR:
                self.shown.pop(number, None)
                self._ignored.discard(number)
            else:
                self.shown[number] = r.in_words(number)
                self.say(f"  The scanner says {r.in_words(number)}")

    def _state_in_words(self) -> str:
        if self.state is None:
            return "The scanner has not told its state yet"
        carrier = "carrier lost" if self.state.carrier_lost else "carrier ready" if self.state.carrier_known else "carrier starting"
        light = "light warm" if self.state.ready else "calibration wanted" if self.state.calibration_wanted else "light not warm"
        return f"{carrier}, {light}, film: {r.FILM.get(self.state.film, self.state.film)}"

    def _carrier_in_words(self) -> str:
        if self.state is None or not self.state.carrier_known or self.state.carrier_lost:
            return "the scanner sees no carrier"
        carrier = r.Carrier(self.state.carrier)
        return (("the automatic carrier" if carrier.automatic else "a carrier that is not the automatic one")
                + (", in its place" if carrier.seated else ", not in its place") + f", mask: {r.MASKS.get(carrier.mask, carrier.mask)}")

    def sheet(self) -> dict:
        """The service sheet of this session (service.sheet): what the unit and its carrier keep, as the scanner gave it here, what
        the scanner says now, and what it measured."""
        try:
            kept = unit.read(self.folder)
        except (ValueError, OSError):
            kept = None
        try:
            beside = unit.carrier(self.folder)
        except (ValueError, OSError):
            beside = None
        sheet = service.sheet(kept, beside, self.state, self.measured, not self._went_on and self.kind is None, self.currents)
        if sheet["state"] is not None:
            sheet["state"]["currents_read"] = {name: [value / 10 for value in values] for name, values in self.table.items()}
        return sheet

    # ---- taking a step

    def stop(self) -> None:
        """End the step after the request that is under way; a request itself cannot be taken back."""
        self.stopping = True

    def run(self, name: str, *args, **more) -> None:
        """Take one step. Raises NotNow, or whatever went wrong after the session was halted for it."""
        if name not in STEPS:
            raise NotNow(f"no such step: {name}")
        if self.gone:
            raise NotNow("the scanner is gone from USB: this session is over")
        if self.halted and name not in (*self.ALWAYS, "table"):
            raise NotNow(f"the session has halted ({self.halted}); eject and off are left")
        if "measure" in self.done and name not in ("measure", "currents", "table", *self.ALWAYS):
            raise NotNow("the scanner measured, and what it tried stays set until it is switched off; measure, eject and off are left")
        self.stopping = False
        # What the scanner complains of must not keep the film inside.
        self._leaving = name in self.ALWAYS
        self._ignored = set(self.shown) if self._leaving or name == "table" else set()  # a reading is not held up by what was said already
        self._write(f"--- {name} {args or ''}{more or ''}")
        self.busy, how = True, "halted"
        try:
            self._look()
            STEPS[name](self, *args, **more)
            how = "done"
        except NotNow:
            how = "not now"
            raise
        except (Exception, KeyboardInterrupt) as e:
            self.gone = self.gone or isinstance(e, Disconnected)
            self.halted = f"{name}: {e or type(e).__name__}"
            self.say(f"Halted in {name}: {e or type(e).__name__}")
            if self.gone:
                self.say("The scanner is gone from USB. Film inside it stays there: plug the cable in and begin a new session, which can `eject`")
            raise
        finally:
            self.busy = False
            self._write(f"--- {name}: {how}")
        self.done.add(name)

    def _look(self) -> None:
        """Between two requests: go on, or not."""
        if self.stopping:
            raise Stopped("stopped by hand")
        for number, words in list(self.shown.items()):
            if number not in IN_PASSING and number not in self._ignored:
                raise Trouble(f"the scanner says {words}")
        if self.state is not None and self.state.carrier_lost and not self._leaving:
            raise Trouble("the carrier has lost its link")

    def _ask(self, code: int, body: bytes | None = None, seconds: float = 5.0) -> bytes:
        self._look()
        reply = self.client.ask(code, body, seconds)
        self._look()
        return reply

    def _wait(self, what: str, seconds: float, there: Callable[[], bool]) -> None:
        until = self.client.link.clock() + seconds
        while not there():
            self._look()
            if self.client.link.clock() >= until:
                raise Timeout(f"waited {seconds:.0f} s for {what}")
            self.client.listen(0.2)

    def _need(self, *steps: str) -> None:
        missing = [step for step in steps if step not in self.done]
        if missing:
            raise NotNow(f"first: {', '.join(missing)}")

    def _no_film(self) -> None:
        if self.state is not None and self.state.film:
            raise NotNow(f"film is in the scanner ({r.FILM.get(self.state.film, self.state.film)}): eject first")

    def _once(self, step: str) -> None:
        if step in self.done:
            raise NotNow(f"{step} was done")

    # ---- the steps

    def _start(self) -> None:
        self._once("start")
        attended, self._attended = self._attended, None
        attended.__exit__(None, None, None)
        with self.client.step("start"):
            self.client.request(m.LOADER_START, m.START_APPLICATION)
        try:
            self.client.listen(10)
        except LinkError:
            pass  # gone, as it should be; what the system calls that differs
        else:
            raise Trouble("the scanner did not leave USB to start its application")
        self._disconnect()
        self.say("  It is starting")
        until = time.monotonic() + BACK
        while True:
            self._sleep(1.0)
            try:
                versions = self.connect()
                break
            except (LinkError, OSError) as e:
                self._disconnect()
                if time.monotonic() > until:
                    raise Disconnected(f"the scanner did not come back in {BACK:.0f} s: {e}") from e
        if not versions.application:
            raise Trouble("the scanner came back, and its application does not run")
        self._wait("the scanner's main object and the carrier's", 10, lambda: {m.MAIN, m.CARRIER} <= self.client.objects)
        self.say("Started. Next: power")

    def _power(self) -> None:
        self._need("start")
        self._once("power")
        client = self.client
        with client.step("power"):
            reply = self._ask(m.POWER_ON, seconds=30)
            self.done.add("powered")
            self.number = int.from_bytes(reply[8:12], "big")
            self.say(f"  This is unit {self.number}")
            for code, body, seconds in ((m.CARRIER_ON, r.carrier_on(), 60), (m.CARRIER_FEED, r.carrier_feed(), 10)):
                self._look()
                if client.ask_carrier(code, body, seconds).lost:
                    raise Trouble("the carrier has no link: off, seat it again, and begin anew")
            self._ask(m.MODE, r.mode(0))
        self.say("The scanner and its carrier are on. Next: init")

    def _init(self) -> None:
        self._need("power")
        self._once("init")
        if self.record is None:
            raise NotNow(f"this step hands the unit its own counters and date back, and this session has none: begin with --record and the unit's {r.UNIT_FILE}, or its folder of Fujifilm's program")
        if self.record.number != self.number:
            raise NotNow(f"the record is of unit {self.record.number}, and this is unit {self.number}")
        self._no_film()
        self.say(f"  The unit's record: counters {self.record.counters}, set up {self.record.set_up}")
        with self.client.step("power"):
            self._ask(m.INITIALISE, r.initialise(self.record), 90)
            self.client.tell(m.MAIN, m.ENGINE_START, r.engine_start())
        self._compare()
        self.say("  The light warms up, two minutes and more")
        self._wait("a warm light", WARM, lambda: self.state is not None and self.state.ready)
        self.say("Ready. Next: calibrate")

    def _compare(self) -> None:
        """The record the scanner gave in this start, beside the one it was handed."""
        kept = sorted(self.folder.glob(f"{Path(r.UNIT_FILE).stem}*"), key=lambda path: path.stat().st_mtime_ns)
        if not kept:
            raise Trouble("the scanner did not give its record")
        try:
            given = find_record(kept[-1])
        except ValueError as e:
            raise Trouble(f"the record the scanner gave cannot be read: {e}") from None
        self.say(f"  The record it gave: counters {given.counters}, set up {given.set_up}")
        if (given.set_up, given.number) != (self.record.set_up, self.number):
            raise Trouble(f"it is not the one it was handed (unit {given.number}, {given.set_up}): is that record of another unit?")

    def _calibrate(self) -> None:
        self._need("init")
        self._no_film()
        if self.state is None:
            raise NotNow("the scanner has not told its state yet: eject first")
        if not self.state.ready:
            raise NotNow("the light is not warm")
        with self.client.step("calibrate"):
            self._ask(m.CALIBRATE, r.calibrate(), 120)
        with self.client.step("power"):
            self._ask(m.MODE, r.mode(1))
        self.say("Calibrated. Next: film")

    def _measure(self, what: str = "", anyway: bool = False) -> None:
        """One of requests.MEASURES: the scanner finds the numbers by itself and tells them. It keeps them only when told to, by
        requests this driver does not have; what it tried (light, lens, the sensor's settings) may stay as it was left, so the
        session then goes no further than eject and off. `leds` ran on a scanner (2026-12-28, 22 s); `drain` too, and the
        scanner refused it both times: status ffff and its message 0xf4b5, which it keeps in its list of faults. Fujifilm's
        service manual has the drain voltage found with the masks taken out of the carrier; ours were in both times. What each
        needs is in service.ACTIONS; `anyway` asks although the carrier or its masks are not as that says."""
        if what not in r.MEASURES:
            raise NotNow("it is `measure " + "` or `measure ".join(r.MEASURES) + "`")
        self._need("init")
        if self._went_on or self.kind is not None:
            raise NotNow("only in a session that began with the scanner just switched on and took no film in: the lens is then where the start left it")
        self._no_film()
        if self.state is None or not self.state.ready:
            raise NotNow("the light is not warm")
        missing = [need for need in service.ACTIONS[f"measure {what}"].needs if service.met(need, self.state, True) is False]
        if missing and not anyway:
            raise NotNow(f"it is not so: {'; '.join(missing)} ({self._carrier_in_words()}). `measure {what} anyway` asks all the same")
        code, count, seconds = r.MEASURES[what]
        with self.client.step("measure"):
            self._look()
            reply = self.client.request(m.MAIN, code, r.measure(code), seconds)
        numbers = self.measured[what] = r.measured(reply, count)
        try:
            kept = unit.read(self.folder)
        except (ValueError, OSError):
            kept = None
        if what == "grey":
            try:
                found = unit.grey_lists((self.folder / r.GREY_FILE).read_bytes())
            except (OSError, struct.error):
                raise Trouble(f"the scanner did not give {r.GREY_FILE}, or not whole") from None
            numbers = self.measured[what] = tuple(len(listed) for listed in found)
            self.say("  Found:   {} + {} + {} grey pixels".format(*numbers))
            self.say("  It kept: {} + {} + {}".format(*(len(listed) for listed in kept.grey)) + f", of {kept.grey_day or 'a day not kept'}"
                     if kept else "  What it kept before was not read")
            self.say(f"The list is {r.GREY_FILE} in the session's folder; the scanner was not told to keep it. The lens is left where the search put it. Next: off")
            return
        if what == "dark":
            self.say("The dark table was taken again, for this session only. Next: measure, or off")
            return
        if what == "offset":
            self.say(f"  Found:   {numbers[0]} (the unit of it is not known). The shutter is left shut")
            self.say("Next: measure, or off")
            return
        if what == "leds":
            def words(seven) -> str:
                return "red {}, green {}, blue {}, infrared {}; for the live picture red {}, green {}, blue {}".format(*seven)
            mine, day = kept and kept.leds, kept and kept.leds_day
        else:
            def words(two) -> str:
                return "{} and {}".format(*two)
            mine, day = kept and kept.drain, kept and kept.drain_day
        self.say(f"  Found:   {words(numbers)}")
        self.say(f"  It kept: {words(mine)}, of {day or 'a day not kept'}" if kept else "  What it kept before was not read")
        self.say("The scanner was not told to keep what it found. Next: measure, or off")

    def _sensor(self, light: str = "", ms: int = 0, currents: str = "negative", corrections: int = 0) -> None:
        """One frame straight from the sensor with one light (requests.frames), kept as it came and as a picture. The main object
        takes this only in its maintenance mode, in which it refuses the calibration, film, scans and the switching off; so the
        mode is entered here, with the engine alone told, and left again whatever happens in between. Leaving, the main object
        goes through what it does when a carrier is put on, and may want the calibration again: that step is undone here.
        Read out of the programs (docs/sp500.md, "The maintenance mode from end to end"); sent to no scanner."""
        if light not in r.LIGHTS or currents not in r.CURRENT_SETS:
            raise NotNow("it is `sensor red|green|blue|infrared|all MS`, and `--set negative|slide|live`")
        self._need("init")
        self._no_film()
        if self.kind is not None:
            raise NotNow("only before a strip was taken in: the main object takes the mode in no other state")
        try:
            body = r.frames(light, ms, currents, corrections)
        except ValueError as e:
            raise NotNow(str(e)) from None
        with self.client.step("sensor"):
            self.client.host(m.MAINTENANCE_PROGRAM)  # the replies about frames go there
            self._ask(m.MAINTENANCE_MODE, r.maintenance(True), 20)
            self.maintenance = True
            try:
                r.check_status(self.client.request(m.MAIN, m.FRAMES_BEGIN, body, 60))
                try:
                    until = self.client.link.clock() + 30
                    while (area := r.frame_area(self.client.request(m.MAIN, m.FRAME_GET, r.plain(), 60))) is None:
                        if self.client.link.clock() >= until:
                            raise Timeout("no frame from the sensor in 30 s")
                        self.client.listen(0.5)
                    data = self.client.read(area)
                finally:
                    r.check_status(self.client.request(m.MAIN, m.FRAMES_END, r.plain(), 60))
            finally:
                self._leave_maintenance()
        self.done.discard("calibrate")
        self.shots += 1
        name = f"sensor-{self.shots:02}-{light}-{ms}ms"
        (self.folder / f"{name}.bin").write_bytes(data)
        lines = r.frame_samples(data, r.SENSOR_LINES[0], signed=not corrections & 4)
        low = min(map(min, lines))
        with (self.folder / f"{name}.pgm").open("wb") as picture:  # a grey picture any viewer opens, the lowest sample as black
            picture.write(f"P5 {r.SENSOR_WIDTH} {len(lines)} 1023\n".encode())
            for line in lines:
                shifted = array("H", [value - low for value in line])
                if sys.byteorder == "little":
                    shifted.byteswap()
                picture.write(shifted.tobytes())
        middle = [value for line in lines[len(lines) // 2 - 60:len(lines) // 2 + 60] for value in line[r.SENSOR_WIDTH // 2 - 300:r.SENSOR_WIDTH // 2 + 300]]
        self.say(f"A frame of {r.SENSOR_WIDTH} x {len(lines)}, {light}, {ms} ms: {name}.bin and .pgm. Samples {low} to {max(map(max, lines))}; "
                 f"the middle 600 x 120: mean {sum(middle) / len(middle):.1f}, {min(middle)} to {max(middle)}")
        self.say("The maintenance mode is left. Next: sensor, currents, or calibrate")

    def _leave_maintenance(self) -> None:
        """0x312b {0}. Without it the engine stays in the mode until the power switch, and the main object refuses to switch off."""
        if not self.maintenance:
            return
        with self.client.step("sensor"):
            r.check_status(self.client.request(m.MAIN, m.MAINTENANCE_MODE, r.maintenance(False), 60))
        self.maintenance = False
        self.client.listen(1)  # the carrier's files may be offered again

    def _table(self) -> None:
        """The currents in the working table of the lights' board (requests.table), which is what `currents` writes, what
        initialising fills from the unit's record and what a search of the scanner's own leaves when it is refused. A reading
        only: it may be asked in a halted session too. Sent to no scanner."""
        self._need("init")
        with self.client.step("table"):
            self.table = r.table(self.client.request(m.MAIN, m.READ_LEDS, r.measure(m.READ_LEDS), 20))
        for name, values in self.table.items():
            self.say(f"  {name:9}" + ", ".join(f"{light} {value / 10:g}" for light, value in zip(unit.LED_NAMES, values, strict=False)) + " mA")

    def _currents(self, which: str = "", *values: int | None) -> None:
        """LED currents into the table of the engine's board, in tenths of a mA, None to leave a light (requests.currents). They
        hold until the scanner is initialised again or switched off, and the LEDs' own measurement puts the kept ones back as
        it ends; nothing is kept for good. The tables of `calibrate` were taken with the currents of before, so that step is
        wanted again; whether a scanner takes it twice in a session was not tried. Sent to no scanner."""
        if which not in r.SETS:
            raise NotNow("it is `currents negative R G B IR`, `currents slide R G B IR` or `currents live R G B`, in mA, `-` to leave one")
        self._need("init")
        self._no_film()
        try:
            body = r.currents(**{which: values})
        except ValueError as e:
            raise NotNow(str(e)) from None
        with self.client.step("currents"):
            r.currents_set(self.client.request(m.MAIN, m.SET_LEDS, body, 20))  # the engine gives its board 15 s
        before = self.currents.get(which, (None,) * len(values))
        self.currents[which] = tuple(old if new is None else new for new, old in zip(values, before, strict=True))
        again = "calibrate" in self.done
        self.done.discard("calibrate")
        self.say(f"Set for this session, {which}: " + ", ".join(
            f"{name} {'as it was' if value is None else f'{value / 10:g} mA'}" for name, value in zip(unit.LED_NAMES, values, strict=False))
            + ". The scanner keeps nothing of it" + ("; the calibration was of the currents before: calibrate again" if again else ""))

    def _film(self, there: bool = False, kind: int = r.NEGATIVE) -> None:
        """`there`: somebody sees the strip in the carrier's slot. The scanner tells only of changes, so a session that began after the
        strip was put in does not hear of it."""
        self._need("calibrate")
        if self.state is None and "eject" not in self.done:  # it tells when something changes: after an eject, that a strip was put in
            raise NotNow("the scanner has not told yet whether film is in it: eject first")
        if self.state is not None and self.state.film > 3:
            raise NotNow("there is a strip in the scanner")
        for step in ("film", "preview", "focus"):
            self.done.discard(step)
        self.previews, self._next_frame = {}, 0
        if kind != self.kind:
            with self.client.step("power"):
                self._ask(m.MODE, r.mode(kind))
            self.kind = kind
            self.say(f"  The scanner was told that the film is {KINDS[kind]}")
        if not there:
            self.say("  Put the strip into the carrier")
        try:
            self._wait("a strip", FILM_TIME, lambda: there or self.state is not None and self.state.film == 3 and TOO_EARLY not in self.shown)
        except (Timeout, Stopped) as e:  # nothing was sent for it
            raise NotNow(str(e)) from None
        client, taken = self.client, m.reply_to(m.TAKE_FILM)
        with client.step("film"):
            self._ask(m.LIVE_START, r.live_start(self.kind), 20)  # 8 s when it finds the strip put in too early
            self._live()
            self._last.pop(taken, None)
            self._look()
            client.tell(m.MAIN, m.TAKE_FILM, r.plain())
            until = client.link.clock() + PLACED
            while taken not in self._last:
                self._live()
                if client.link.clock() > until:
                    raise Timeout(f"the strip was not in its place after {PLACED:.0f} s")
                client.listen(LIVE_EVERY)
            r.check_status(self._last[taken])
            self._ask(m.SET_FRAME)
            self._ask(m.LIVE_END)
        self.say("The strip is in. Next: preview")

    def _live(self) -> None:
        self._look()
        area = r.live_area(self.client.request(m.MAIN, m.LIVE_GET, r.plain()))
        if area is not None:
            self.client.read(area)

    def _preview(self, again: bool = False) -> None:
        """`again`: the film is run past once more, so that its last frames can be scanned after the first ones."""
        self._need("film")
        if not again:
            self._once("preview")
        self.previews, self._next_frame = {}, 0
        self.done -= {"preview", "focus"}
        client, ended, last = self.client, m.reply_to(m.PREVIEW), False
        with client.step("film"):
            self._look()
            client.tell(m.MAIN, m.PREVIEW, r.preview(self.kind or r.NEGATIVE))
            while True:
                notice = client.receive(30)
                if notice.code == m.PREVIEW_DONE:
                    done = r.PreviewDone.unpack(notice.body)
                    self.previews[done.frame] = client.preview_pictures(done)
                    for data, which in zip(self.previews[done.frame], ("", "-second"), strict=False):
                        self._free(f"preview-{done.frame:02}{which}.bin").write_bytes(data)
                    last = done.last
                    self.say(f"  Frame {done.frame}{', dense, with a second picture' if len(done.areas) > 1 else ''}")
                elif notice.code == ended:
                    r.check_status(notice)
                    break
        if not self.previews:
            raise Trouble("the preview ended without a frame")
        if not last:  # so it was with a roll of 37 frames, all of them there, 2026-12-27
            self.say("  The scanner ended the preview without calling a frame the last")
        self._next_frame = max(self.previews)
        self.say(f"{len(self.previews)} frames. Next: focus, then fine {self._next_frame}")

    def _focus(self) -> None:
        self._need("preview")
        with self.client.step("frames"):
            word = self._ask(m.FOCUS, r.focus(max(self.previews), self.kind or r.NEGATIVE), 30)[8:12].hex()
        self.say(f"Focused; the scanner's word for it: {word}. Next: fine {max(self.previews)}")

    def _fine(self, frame: int, trial: bool = False, light: tuple[int, int, int] | None = None, **settings) -> None:
        self._need("focus")
        if frame not in self.previews:
            raise NotNow(f"frame {frame} was not previewed: there are {', '.join(map(str, sorted(self.previews)))}")
        if frame > self._next_frame and not trial:
            raise NotNow(f"the strip runs back: after frame {self._next_frame} only that one and those before it (or --trial)")
        try:
            scan = r.Fine(frame, light or self._light(frame), **settings)
        except ValueError as e:
            raise NotNow(str(e)) from None
        if r.is_trial(scan.pack()) and not trial:
            raise NotNow("nobody was seen to scan with these settings: --trial, if that is meant")
        self.say(f"  Frame {frame}: {scan.shots} shots, light {scan.light}, {scan.size[0]} x {scan.size[1]}")
        self._look()
        began = self.client.link.clock()
        with self.client.step("frames"):
            if trial:
                with self.client.step("trial"):
                    came = self.client.fine(scan)
            else:
                came = self.client.fine(scan)
        self._next_frame = frame
        self._fines += 1
        name = f"scan-{self._fines:02}-frame-{frame:02}"
        for number, shot in enumerate(came.shots, 1):
            (self.folder / f"{name}-shot-{number}.bin").write_bytes(shot)
        (self.folder / f"{name}-small.bin").write_bytes(came.small)
        told = {**asdict(scan), "size": scan.size, "light_the_scanner_named": came.light, "seconds": round(self.client.link.clock() - began, 2)}
        (self.folder / f"{name}.json").write_text(json.dumps(told, indent=1), encoding="utf-8")
        picture = write_picture(self.folder / f"{name}.tif", scan, came.shots)
        self.say(f"{name}: {told['seconds']} s, {picture}. " + (f"Next: fine {frame - 1}, or eject" if frame > min(self.previews) else "Next: eject"))

    def _light(self, frame: int) -> tuple[int, int, int]:
        try:
            from optiscan.picture import honeycomb
        except ImportError:
            raise NotNow("without numpy the light has to be given: --light RED GREEN BLUE") from None
        return honeycomb.light_for(honeycomb.preview(self.previews[frame][0]))

    def _on(self) -> None:
        if "powered" not in self.done and not self.halted:
            raise NotNow("the scanner was not powered in this session")

    def _eject(self) -> None:
        self._on()
        self._leave_maintenance()
        with self.client.step("eject"):
            self._ask(m.EJECT, seconds=30)
        self.client.listen(1)
        if self.state is not None and self.state.film:
            try:
                self._wait("the film to come out", OUT, lambda: not self.state.film)
            except Timeout:
                raise Trouble("the film did not come out: take the carrier out of the scanner with the film in it, then switch the scanner off") from None
        for step in ("film", "preview", "focus"):
            self.done.discard(step)
        self.previews = {}
        self.say("No film in the carrier. Next: film for another strip, or off" if not self.halted else "No film in the carrier. Next: off")

    def _off(self) -> None:
        self._on()
        self._no_film()
        self._leave_maintenance()
        if "init" in self.done or self.halted:
            with self.client.step("eject"):
                self.client.tell(m.MAIN, m.ENGINE_STOP, r.engine_stop())
        with self.client.step("off"):
            self._ask(m.POWER_OFF, seconds=30)
        self.done.clear()
        self.halted = "it is off"
        self.say("The scanner is off: now its own switch, then quit")


STEPS = {"start": Session._start, "power": Session._power, "init": Session._init, "calibrate": Session._calibrate,
         "measure": Session._measure, "currents": Session._currents, "table": Session._table, "sensor": Session._sensor, "film": Session._film,
         "preview": Session._preview, "focus": Session._focus, "fine": Session._fine, "eject": Session._eject, "off": Session._off}


# ---- typed by a person

class _Parser(argparse.ArgumentParser):
    """One that does not end the program when a line is wrong."""

    def exit(self, status=0, message=None):
        raise NotNow((message or "").strip())

    def error(self, message):
        raise NotNow(message)


def sensor_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="sensor", description="One frame straight from the sensor.")
    parser.add_argument("light", choices=tuple(r.LIGHTS))
    parser.add_argument("ms", type=int, help="the time of a shot, 1 to 511")
    parser.add_argument("--set", choices=tuple(r.CURRENT_SETS), default="negative", help="which set of LED currents")
    parser.add_argument("--corrections", type=int, default=0, help="the scanner's own: 1 dark, 2 grey pixels, 4 density table, 8 bright")
    return parser


def fine_parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="fine", description="Scan one frame. Lengths are in 0.01 mm.")
    parser.add_argument("frame", type=int)
    parser.add_argument("--shots", type=int, default=4, help="1, 2 or 4 (default); 8 is a trial")
    parser.add_argument("--light", type=int, nargs=3, metavar=("RED", "GREEN", "BLUE"), help="0 to 4000 each; otherwise from the preview, as Fujifilm's program")
    parser.add_argument("--window", type=int, nargs=4, metavar=("X", "Y", "WIDTH", "HEIGHT"), default=r.FULL_WINDOW, help="on the sensor")
    parser.add_argument("--whole-gate", action="store_const", const=r.WHOLE_GATE, dest="window", help="to the edges of the mask")
    parser.add_argument("--shift", type=int, default=0, help="move the film for this frame")
    parser.add_argument("--no-refocus", action="store_false", dest="refocus")
    parser.add_argument("--focus-offset", type=int, default=0)
    parser.add_argument("--no-infrared-cleaning", action="store_false", dest="infrared_cleaning", help="Fujifilm's two flags off")
    parser.add_argument("--trial", action="store_true", help="allow what follows, which nobody was seen to use, and frames out of order")
    parser.add_argument("--infrared-light", type=int, default=0)
    parser.add_argument("--corrections", type=lambda text: int(text, 0), default=0x0F,
                        help="the scanner's own corrections: 1 dark, 2 grey pixels, 4 density table, 8 bright; 0xf is all")
    parser.add_argument("--kind", type=int, default=1)
    parser.add_argument("--slot", type=int, default=0)
    return parser


def converse(session: Session, ask: Callable[[str], str] = input) -> int:
    """Take steps as they are typed until `quit`. 1 when the session had halted for a fault."""
    session.say(HELP)
    while True:
        try:
            line = ask("sp500> ")
        except KeyboardInterrupt:
            session.say("`quit` ends this program")
            continue
        except EOFError:  # nobody is there to type any more
            line = "quit anyway"
        try:
            name, *args = shlex.split(line) or [""]
        except ValueError as e:
            session.say(str(e))
            continue
        if name == "quit":
            film = session.state is not None and session.state.film and not session.gone
            if film and args != ["anyway"]:
                session.say("Film is in the scanner: eject first, or `quit anyway`")
                continue
            return int(session.halted not in (None, "it is off"))
        try:
            if name == "state":
                session.say(session._state_in_words() + "; " + session._carrier_in_words() + "".join(f"; {words}" for words in session.shown.values()) + (f". Halted: {session.halted}" if session.halted else ""))
            elif name in ("help", "?"):
                session.say(HELP)
            elif name == "fine":
                settings = vars(fine_parser().parse_args(args))
                settings["window"] = tuple(settings["window"])
                settings["light"] = settings["light"] and tuple(settings["light"])
                session.run("fine", **settings)
            elif name == "sensor":
                wanted = sensor_parser().parse_args(args)
                session.run("sensor", wanted.light, wanted.ms, currents=wanted.set, corrections=wanted.corrections)
            elif name == "currents":
                try:
                    session.run("currents", *args[:1], *(None if word == "-" else round(float(word) * 10) for word in args[1:]))
                except ValueError:
                    raise NotNow("currents are numbers in mA, or `-`") from None
            elif name == "measure":
                if len(args) > 1 and args[1:] != ["anyway"]:
                    raise NotNow("measure takes one word")
                session.run("measure", *args[:1], anyway=len(args) > 1)
            elif name == "preview" and args == ["again"]:
                session.run("preview", again=True)
            elif name == "film" and args and set(args) <= {"there", "bw"}:
                session.run("film", there="there" in args, **({"kind": r.BLACK_AND_WHITE} if "bw" in args else {}))
            elif name:
                if args:
                    raise NotNow(f"{name} takes nothing after it")
                session.run(name)
        except NotNow as e:
            if str(e):
                session.say(f"Not now: {e}")
        except (LinkError, BlockError, r.ScannerError, Undelivered, Trouble, Stopped, Refused, OSError, struct.error, KeyboardInterrupt):
            pass  # said and written down by the session
