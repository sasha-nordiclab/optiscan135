"""`python -m optiscan.sp500 status`: what a Frontier SP-500 is doing and which programs it has. Only reads: nothing in the
scanner moves, lights or starts. `--simulate` asks a scanner made of code (simulated.py) instead."""

from __future__ import annotations

import argparse
import sys

from . import message as m
from .client import Client, Undelivered
from .link import Link, LinkError
from .requests import ScannerError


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


def main(argv: list[str] | None = None, out=sys.stdout) -> int:
    parser = argparse.ArgumentParser(prog="python -m optiscan.sp500", description=__doc__.split("\n\n")[0])
    parser.add_argument("command", choices=["status"])
    parser.add_argument("--simulate", action="store_true", help="a scanner made of code, not the one on USB")
    parser.add_argument("--log", action="store_true", help="print every message")
    args = parser.parse_args(argv)
    log = (lambda line: print(line, file=out)) if args.log else None
    if args.simulate:
        from .simulated import Scanner
        scanner = Scanner()
        return status(Client(Link(scanner, scanner.clock), log=log), out)
    from ..usbio import LibusbNotFound
    from .usb import NotFound, Usb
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
