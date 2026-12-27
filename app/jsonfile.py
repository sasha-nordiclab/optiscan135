"""The small JSON files the app keeps (scan.json, cut.json, pass.json beside a pass, editor.json in the scans folder),
read and changed in one place."""

from __future__ import annotations

import json
import sys
import threading
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import atomic  # noqa: E402


_changing = threading.Lock()  # the station writes a frame's entry while the page has the same file's other names changed


def read(path: Path) -> dict:
    """What the file says; {} when it is not there, cannot be read or holds something else than names and values.
    Someone else may have made it, so what is in it is still to be looked at."""
    try:
        doc = json.loads(Path(path).read_text(encoding="utf-8"))  # not the system's (cp1252 on Windows)
    except (OSError, ValueError):
        return {}
    return doc if isinstance(doc, dict) else {}


def change(path: Path, *drop: str, **values) -> None:
    """`values` written into the file, the names in `drop` taken out, everything else in it kept; whole or not at all."""
    with _changing:
        kept = {k: v for k, v in read(path).items() if k not in drop}
        atomic.write(path, json.dumps({**kept, **values}, indent=1))
