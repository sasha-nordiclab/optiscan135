"""The journal of actions: what the person did in the page (presses, choices, keys, windows, hints), a file on this
computer for a report of a problem. Off until switched on in Settings ("journal" of editor.json). Nothing is sent: the
page (app/static/shared/actions.js) tells it to this server, and it goes into the zip of a report only when the person leaves it
ticked there (support.report).

The page tells only the names of controls and the choices of its own lists; what comes is held to that here too (`clean`),
so that no name of a file or a scan and nothing typed gets in.
"""
from __future__ import annotations

import json
import re
import threading
import time
from pathlib import Path

from app.system import support  # app/system/support.py
from optiscan import __version__
from optiscan.core import atomic

PREF = "journal"
FOLDER: Path | None = None  # where the file is; None: beside the log (support.LOGS)
NAME = support.ACTIONS_NAME
LIMIT = 2_000_000  # bytes: a longer journal loses its older half
MOST = 200  # events of one request
KINDS = {"press", "press-disabled", "choose", "key", "drag", "tab", "window", "window-closed", "hint", "away", "back"}
WORDS = re.compile(r"[\w #\[\]=.:+-]{1,80}", re.ASCII)
_lock = threading.Lock()
_begun = False


def path() -> Path:
    return (FOLDER or support.LOGS) / NAME


def clean(event) -> dict | None:
    """An event as it is kept, None for one that is not of this journal."""
    if not isinstance(event, dict) or event.get("kind") not in KINDS:
        return None
    at = event.get("at")
    seconds = at / 1000 if type(at) in (int, float) and 0 < at < 1e13 else time.time()
    out = {"time": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(seconds)), "t": round(seconds, 2), "kind": event["kind"]}
    for key in ("page", "what", "to", "key", "value", "px"):
        value = event.get(key)
        if type(value) in (bool, int, float) or isinstance(value, str) and WORDS.fullmatch(value):
            out[key] = value
    return out


def write(events) -> int:
    """The events added to the file; how many were taken. The first of a run is told with the version of the program."""
    global _begun
    kept = [e for e in map(clean, events[:MOST] if isinstance(events, list) else []) if e]
    if not kept:
        return 0
    file = path()
    with _lock:
        lines = [json.dumps(e) for e in kept]
        if not _begun:
            lines.insert(0, json.dumps({"time": kept[0]["time"], "t": kept[0]["t"], "kind": "start", "version": __version__}))
        file.parent.mkdir(parents=True, exist_ok=True)
        with open(file, "a", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        _begun = True
        if file.stat().st_size > LIMIT:
            old = file.read_text(encoding="utf-8").splitlines(keepends=True)
            atomic.write(file, "".join(old[len(old) // 2:]))
    return len(kept)


def about() -> dict:
    """{"actions": how many are kept, "bytes"}: for the settings."""
    try:
        text = path().read_text(encoding="utf-8")
    except OSError:
        return {"actions": 0, "bytes": 0}
    return {"actions": sum(1 for line in text.splitlines() if '"kind": "start"' not in line), "bytes": len(text)}


def forget() -> None:
    with _lock:
        path().unlink(missing_ok=True)
