"""A journal of tools/practice/practice.py, or the actions.jsonl of a report, read: what the person did in order, and where the interface held them up.

    python3 tools/practice/journal.py [<journal.jsonl>] [--all]      (none: the newest; --all: hints and drags too)
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from pathlib import Path

JOURNALS = Path(__file__).resolve().parent.parent.parent / "local/practice/journals"
DOES = ("press", "press-disabled", "choose", "key", "drag", "tab", "note")  # what a person does; the rest happens to them
QUIET = ("hint", "drag", "window-closed")  # in the list only with --all
PAUSE = 15.0  # s without an action that are told as a pause
AGAIN = 3     # presses of one control within AGAIN_SECONDS that are told
AGAIN_SECONDS = 4.0


def read(path: Path) -> list:
    """The events by their time; a line cut short by the end of the program is left out."""
    events = []
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    events.sort(key=lambda e: e["t"])
    first = events[0]["t"] if events and events[0]["t"] > 1e6 else 0  # the application's own is in seconds of the clock
    return [{**e, "t": round(e["t"] - first, 2)} for e in events]


def line(e: dict) -> str:
    rest = {k: v for k, v in e.items() if k not in ("t", "kind")}
    return f"{int(e['t'] // 60):3d}:{e['t'] % 60:04.1f}  {e['kind']:14s} " + "  ".join(f"{v}" if k in ("what", "text", "to", "key") else f"{k}={v}" for k, v in rest.items())


def pauses(events: list) -> list:
    """(seconds, the action before, the action after) of every long pause while the window was in front."""
    out, last = [], None
    for e in events:
        if e["kind"] in ("away", "back"):
            last = None
        elif e["kind"] in DOES:
            if last and e["t"] - last["t"] >= PAUSE:
                out.append((e["t"] - last["t"], last, e))
            last = e
    return sorted(out, key=lambda p: -p[0])


def repeated(events: list) -> Counter:
    """Controls pressed AGAIN times or more within AGAIN_SECONDS: {what: how many times that happened}."""
    out, run = Counter(), []
    for e in (e for e in events if e["kind"] == "press"):
        if run and (e.get("what") != run[-1].get("what") or e["t"] - run[0]["t"] > AGAIN_SECONDS):
            run = []
        run.append(e)
        if len(run) == AGAIN:
            out[e.get("what")] += 1
    return out


def summary(events: list) -> str:
    def counted(kind: str, key: str = "what", most: int = 15) -> str:
        return "\n".join(f"  {n:3d}  {what}" for what, n in Counter(str(e.get(key)) for e in events if e["kind"] == kind).most_common(most))
    parts = [
        ("Notes of the person", "\n".join(line(e) for e in events if e["kind"] == "note")),
        ("Pressed while disabled", counted("press-disabled")),
        ("Refused by the server", "\n".join(line(e) for e in events if e["kind"] == "refused")),
        ("Errors of the page", "\n".join(line(e) for e in events if e["kind"] == "page-error")),
        (f"Pressed {AGAIN} times or more in {AGAIN_SECONDS:.0f} s", "\n".join(f"  {n:3d}  {what}" for what, n in repeated(events).most_common())),
        (f"Pauses of {PAUSE:.0f} s and more, the longest first (a scan may run in them)",
         "\n".join(f"  {s:5.0f} s  after {a.get('what') or a.get('to') or a.get('key')}, then {b.get('what') or b.get('to') or b.get('key')}  (at {a['t']:.0f} s)" for s, a, b in pauses(events)[:15])),
        ("Hints read", counted("hint")),
        ("Pressed most", counted("press")),
    ]
    return "\n\n".join(f"{title}\n{text}" for title, text in parts if text)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("journal", type=Path, nargs="?")
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args(argv)
    path = args.journal or max(JOURNALS.glob("*.jsonl"), default=None)
    if path is None or not path.is_file():
        print("no journal", file=sys.stderr)
        return 2
    events = read(path)
    print(f"{path.name}: {len(events)} events, {events[-1]['t'] / 60 if events else 0:.1f} min\n")
    print("\n".join(line(e) for e in events if args.all or e["kind"] not in QUIET))
    print("\n" + summary(events))
    return 0


if __name__ == "__main__":
    sys.exit(main())
