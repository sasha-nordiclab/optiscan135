"""`python -m optiscan.sp500 status`: what a Frontier SP-500 is doing and which programs it has. Only reads: nothing in the
scanner moves, lights or starts.

`python -m optiscan.sp500 session --record Luke_U_idfile.bin`: from the switch to the switch, a step for every word typed
(session.py). `--record` also takes the folder that Fujifilm's program keeps of the unit, `PARAM\\SCAN\\Luke<number>`. `--simulate`
takes a scanner made of code (simulated.py) for either.

`python -m optiscan.sp500 record PATH`: whose record that is, and what `session` would hand the scanner out of it. No scanner is
touched.

`python -m optiscan.sp500 service`: the service menu, Fujifilm's maintenance tools one by one and what this driver does of each
(service.py). `python -m optiscan.sp500 service PATH`: the unit's sheet, every setting the scanner keeps of itself (unit.py), out of the record it
gave: the file, or the folder of a session; with the carrier's files beside it, also the carrier's number and its faults.
`--against OTHER` lists what differs from another record of the unit. `service --json [PATH]` gives the menu, and with PATH the
unit's and the carrier's values in it, as data for a service window (service.sheet). No scanner is touched.

`python -m optiscan.sp500 read RECORDING` and `compare RECORDING RECORDING`: what Fujifilm's program said to a scanner, from a file of
Wireshark's (capture.py). No scanner is touched.

`python -m optiscan.sp500 watch`: a page that shows a session while it goes on, and the earlier ones (watch.py). It only reads their
folder."""

from __future__ import annotations

import argparse
import contextlib
import json
import signal
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from . import message as m
from . import service, unit
from .blocks import BlockError
from .client import Client, Undelivered
from .link import Link, LinkError
from .requests import ScannerError, UnitRecord
from .session import Session, converse, find_record


def status(client: Client, out) -> int:
    client.greet()
    try:
        versions = client.versions()
    except Undelivered:
        print("The loader does not answer; objects the scanner named: " + (", ".join(f"{o:04x}" for o in sorted(client.objects)) or "none"), file=out)
        return 1
    print("Application: " + ("running" if versions.application else "not started (the scanner waits for it after it is switched on)"), file=out)
    print(f"Main program:   {versions.main}\nSignal program: {versions.signal}\nMechanics:      {versions.mechanics}", file=out)
    print(f"Carrier's object: {'there' if m.CARRIER in client.objects else 'not there'}", file=out)
    if client.link.dropped:
        print(f"Stray bytes dropped: {client.link.dropped}", file=out)
    return 0


@contextlib.contextmanager
def awake():
    """A computer that goes to sleep does not answer the scanner. macOS only; elsewhere the person has to see to it."""
    if sys.platform != "darwin":
        yield
        return
    held = subprocess.Popen(["/usr/bin/caffeinate", "-dims"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        yield
    finally:
        held.terminate()
        held.wait(5)


@contextlib.contextmanager
def interruptible(session: Session):
    """Ctrl-C in a step ends it after the request under way: cut in the middle, the exchange could not go on."""
    def interrupted(number, frame):
        if not session.busy or session.stopping:
            raise KeyboardInterrupt
        session.stop()
        session.say("Stops after the request under way. Ctrl-C again stops at once; the scanner then has to be switched off and on")

    before = signal.signal(signal.SIGINT, interrupted)
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, before)


def show_record(path: Path, out) -> int:
    try:
        record = find_record(path)
    except (OSError, ValueError) as e:
        print(f"The record cannot be read: {e}", file=out)
        return 1
    print(f"Unit {record.number}, set up {record.set_up}, counters {record.counters}", file=out)
    return 0


def show_service_data(path: Path | None, out) -> int:
    """service.sheet as JSON: the menu alone, or with what a record or a session's folder holds of the unit and its carrier."""
    record = beside = None
    if path is not None:
        try:
            beside = unit.carrier(path if path.is_dir() else path.parent)
        except (OSError, ValueError):
            beside = None
        try:
            record = unit.read(path)
        except (OSError, ValueError) as e:
            if beside is None:
                print(f"The record cannot be read: {e}", file=out)
                return 1
    print(json.dumps(service.sheet(record, beside), indent=1), file=out)
    return 0


def show_service(path: Path, against: Path | None, out) -> int:
    """The unit's sheet, and the carrier's when its files lie beside the record. A session that went on from an earlier one has the
    carrier's files only."""
    try:
        beside = unit.carrier(path if path.is_dir() else path.parent)
    except (OSError, ValueError) as e:
        print(f"The carrier's files cannot be read: {e}", file=out)
        beside = None
    try:
        record = unit.read(path)
        other = unit.read(against) if against else None
    except (OSError, ValueError) as e:
        print(f"The record cannot be read: {e}", file=out)
        if beside is None or against:
            return 1
        record = other = None
    if record is not None:
        print("\n".join(unit.sheet(record)), file=out)
    if beside is not None:
        print("\n".join(beside.sheet()), file=out)
    if other is not None:
        differs = unit.changes(other, record)
        print(f"Against {unit.find(against)}:" + ("".join(f"\n  {line}" for line in differs) if differs else " the same"), file=out)
    return 0


def run_session(args, open_pipes, faults: tuple, out, ask=input) -> int:
    def say(words):
        print(words, file=out, flush=True)

    try:
        record = find_record(args.record) if args.record else None
    except (OSError, ValueError) as e:
        say(f"The record cannot be read: {e}")
        return 1
    more, held = {}, awake()
    if args.simulate:
        from .simulated import COUNTERS, NUMBER, SET_UP, Paced, Scanner
        scanner = Scanner()
        open_pipes, held = Paced(scanner, args.speed).open, contextlib.nullcontext()
        record, more, typed = record or UnitRecord(COUNTERS, SET_UP, NUMBER), {"sleep": lambda seconds: None}, ask

        def ask(prompt):
            line = typed(prompt)
            if line.strip() != "insert":
                return line
            if scanner.film:
                say("There is a strip in it")
            else:
                session.client.aside(scanner.insert)
            return ""
    session = Session(open_pipes, args.folder / f"{datetime.now():%Y%m%d-%H%M%S-%f}", say, record, **more)
    say(f"Everything is kept in {session.folder}")
    if args.simulate:
        session.say(f"A scanner made of code, its time {args.speed:g} times as fast. `insert` puts a strip of six frames into it")
    try:
        with held, interruptible(session):
            session.begin(args.resume)
            return converse(session, ask)
    except faults as e:
        say(str(e))
        return 1
    finally:
        session.close()


def main(argv: list[str] | None = None, out=sys.stdout, ask=input) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] in ("read", "compare"):
        from .capture import main as recording
        return recording(argv, out)
    parser = argparse.ArgumentParser(prog="python -m optiscan.sp500", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["status", "session", "record", "service", "watch"])
    parser.add_argument("path", type=Path, nargs="?", help="record: the unit's file or folder; service: the unit's file or a session's folder")
    parser.add_argument("--against", type=Path, help="service: another record of the unit, to list what differs")
    parser.add_argument("--json", action="store_true", help="service: the menu, and with PATH the unit's values in it, as data")
    parser.add_argument("--simulate", action="store_true", help="a scanner made of code, not the one on USB")
    parser.add_argument("--speed", type=float, default=20.0, help="of the time of that scanner in a session")
    parser.add_argument("--log", action="store_true", help="status: print every message")
    parser.add_argument("--record", type=Path, help="session: the unit's own Luke_U_idfile.bin or its folder of Fujifilm's program, for the step init")
    parser.add_argument("--resume", type=Path, help="session: the folder of an earlier one that left the scanner on and calibrated, to go on from there")
    parser.add_argument("--folder", type=Path, default=Path("local/sp500"), help="session: where its folder goes; watch: where the sessions are (local/sp500)")
    parser.add_argument("--port", type=int, default=8157, help="watch: of the page, on this computer only")
    args = parser.parse_args(argv)
    if args.path is None and args.command == "record" or args.path is not None and args.command not in ("record", "service"):
        parser.error("`record` takes the unit's file or folder, `service` may, and nothing else does")
    if args.against and args.path is None:
        parser.error("`--against` goes with `service PATH`")
    if args.command == "record":
        return show_record(args.path, out)
    if args.command == "service":
        if args.json:
            return show_service_data(args.path, out)
        if args.path is None:
            print("\n".join(service.menu()), file=out)
            return 0
        return show_service(args.path, args.against, out)
    if args.command == "watch":
        from .watch import watch
        return watch(args.folder, args.port, out)
    faults = (LinkError, ScannerError, BlockError, OSError)
    if args.command == "session" and args.simulate:
        return run_session(args, None, faults, out, ask)
    log = (lambda line: print(line, file=out)) if args.log else None
    if args.simulate:
        from .simulated import Scanner
        scanner = Scanner()
        return status(Client(Link(scanner, scanner.clock), log=log), out)
    from optiscan.core.libusb import LibusbNotFound

    from .usb import NotFound, Usb
    if args.command == "session":
        return run_session(args, lambda: (Usb.open(), time.monotonic), (*faults, NotFound, LibusbNotFound), out, ask)
    try:
        pipes = Usb.open()
    except (NotFound, LibusbNotFound) as e:
        print(e, file=out)
        return 1
    try:
        return status(Client(Link(pipes), log=log), out)
    except (LinkError, ScannerError) as e:
        print(f"The exchange failed: {e}", file=out)
        return 1
    finally:
        pipes.close()


if __name__ == "__main__":
    sys.exit(main())
