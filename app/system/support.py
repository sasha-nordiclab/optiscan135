"""What keeps the program looked after once it is in other people's hands: a log file, a report of a problem made
of it, and the look for a newer release on GitHub.

Nothing here sends anything by itself. The log stays on the disk; a report is a zip the person attaches to an issue
with their own hands; the look for a release is one GET of GitHub's public API (no account, nothing about the person
or the scans in it) that the page asks for, and does not ask for when the setting is off.
"""
from __future__ import annotations

import fnmatch
import json
import os
import platform
import re
import shutil
import ssl
import stat
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.request
import webbrowser
import zipfile
from collections import deque
from pathlib import Path

from app.system import desktop  # app/system/desktop.py
from optiscan import __version__
from optiscan.core import runlog
from optiscan.plustek import models

REPO = "sasha-nordiclab/optiscan135"
LINKS = {  # what the page and the Mac app's Help menu may open in the browser: these and nothing else
    "repo": f"https://github.com/{REPO}",
    "releases": f"https://github.com/{REPO}/releases/latest",
    "issue": f"https://github.com/{REPO}/issues/new?template=bug_report.yml",
    "issues": f"https://github.com/{REPO}/issues",
    "support": "https://ko-fi.com/nordiclab",
    "guide": f"https://github.com/{REPO}/blob/main/docs/guide.md",  # written by tools/guide/guide.py
}
LATEST = f"https://api.github.com/repos/{REPO}/releases/latest"
CURL = shutil.which("curl") or "/usr/bin/curl"  # macOS and Windows 10 and newer have curl; most Linux systems too
LOGS = desktop.logs_dir()
LOG_NAME = "optiscan.log"
ACTIONS_NAME = "actions.jsonl"  # the journal of actions (app/system/actions.py), beside the log
LOG_LIMIT = 2_000_000  # bytes: a longer log becomes optiscan.log.1 at the next start
CHECK_EVERY = 6 * 3600  # s: GitHub is asked again no sooner, unless the person presses the button
# In the scans folder: a folder of every step sent to one of the models that are written to step by step, with the log
# of its transfers (optiscan/core/runlog.py) and its reports. Of these a report takes the files named here and no other: a
# pass that was stopped leaves its picture beside them (pass.raw).
STEP_LOGS = ("135i-logs", "8200i-logs", "8300i-logs")
STEP_TEXTS, STEP_LINES = ("*.log", "*.json"), ("lines-*.bin",)  # words; the dark and white lines of a calibration
# Bytes of each that go into a report, the newest first. A pass of an 8200i at 3600 dpi leaves 1.1 MB of words, which pack
# fifteen to one, and 7.7 MB of lines, which pack to 5.6 (an owner's, 2026-12-21): some thirty passes and the lines of
# two of them, and the zip stays under the 25 MB that GitHub takes.
TEXTS_MOST, LINES_MOST = 40_000_000, 16_000_000
NOTE_MOST = 2000  # characters of one line of the log (note)
PAGE_ERRORS, PAGE_SECONDS = 20, 60.0  # errors of the page written into the log in that time at most (page_error)
PAGE_MESSAGE, PAGE_STACK = 500, 3000  # characters of one of them

_checked: dict | None = None
_checked_at = 0.0
_lock = threading.Lock()
_page_times: deque = deque(maxlen=PAGE_ERRORS)
_page_dropped = 0


def numbers(version: str) -> tuple:
    """"v0.10.2" -> (0, 10, 2): the numbers of a version for comparing; what is not a number ends it."""
    out = []
    for part in str(version).strip().lstrip("vV").split("."):
        digits = ""
        for ch in part:
            if not ch.isdigit():
                break
            digits += ch
        if not digits:
            break
        out.append(int(digits))
    return tuple(out)


def _fetch(url: str) -> dict:
    """The JSON at `url`. A Python that has no root certificates of its own (python.org's, and the one inside the Mac
    application) cannot check GitHub's certificate: the system's curl, which uses the system's, is asked then. The
    certificate is checked either way."""
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "OptiScan-135"}
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=6) as reply:
            return json.loads(reply.read())
    except urllib.error.URLError as e:
        if not isinstance(e.reason, ssl.SSLError) or not Path(CURL).is_file():
            raise
    args = [CURL, "-fsSL", "--max-time", "6", "--proto", "=https"]
    for key, value in headers.items():
        args += ["-H", f"{key}: {value}"]
    done = subprocess.run([*args, url], capture_output=True, timeout=10)
    if done.returncode:
        raise OSError(f"curl: {done.stderr.decode(errors='replace').strip()[:120] or done.returncode}")
    return json.loads(done.stdout)


def check_update(force: bool = False, fetch=_fetch, current: str = __version__) -> dict:
    """{"current", "latest", "newer", "url", "notes"} from the newest release on GitHub, or {"current", "error"} when
    GitHub cannot be reached or the project has no release. An answer is kept for CHECK_EVERY unless `force`."""
    global _checked, _checked_at
    with _lock:
        if not force and _checked is not None and time.time() - _checked_at < CHECK_EVERY:
            return _checked
    try:
        release = fetch(LATEST)
        latest = str(release["tag_name"]).lstrip("vV")
        url = str(release.get("html_url") or "")
        if not url.startswith(f"https://github.com/{REPO}/"):  # the link the page offers is the project's own, whatever came back
            url = LINKS["releases"]
        result = {"current": current, "latest": latest, "newer": numbers(latest) > numbers(current), "url": url,
                  "notes": str(release.get("body") or "")[:2000]}
    except Exception as e:  # no network, no release yet, a limit of the API: said, never raised
        text = f"{type(e).__name__}: {e}"[:200]
        result = {"current": current, "error": "no release is published yet" if "404" in text else text}
    with _lock:
        _checked, _checked_at = result, time.time()
    return result


def open_link(which: str) -> bool:
    """Open one of LINKS in the person's browser ("release": the page of the newest release the last check found)."""
    url = LINKS.get(which)
    if which == "release":
        url = (_checked or {}).get("url") or LINKS["releases"]
    if not url:
        return False
    webbrowser.open(url)
    return True


class _Tee:
    """stdout or stderr of the program, written into the log as well (the Mac app has no terminal to show them)."""

    def __init__(self, stream, log):
        self.stream, self.log = stream, log

    def write(self, text):
        try:
            self.log.write(text)
            self.log.flush()
        except (OSError, ValueError):
            pass
        return self.stream.write(text) if self.stream is not None else len(text)

    def flush(self):
        if self.stream is not None:
            self.stream.flush()

    def __getattr__(self, name):
        return getattr(self.stream, name)


def start_log(folder: Path = LOGS) -> Path | None:
    """Begin the log file of this run: the version and the Mac at the top, then everything the program prints and every
    traceback of any thread. Returns the file, None when it cannot be written (the program runs without a log)."""
    try:
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / LOG_NAME
        if path.is_file() and path.stat().st_size > LOG_LIMIT:
            path.replace(folder / (LOG_NAME + ".1"))
        log = open(path, "a", encoding="utf-8", errors="replace")
    except OSError:
        return None
    log.write(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} OptiScan 135 {__version__} ===\n{system_text()}\n")
    log.flush()
    sys.stdout, sys.stderr = _Tee(sys.stdout, log), _Tee(sys.stderr, log)

    def uncaught(kind, value, trace, thread=None):
        where = f" in thread {thread.name}" if thread is not None else ""
        sys.stderr.write(f"{time.strftime('%H:%M:%S')} uncaught{where}:\n" + "".join(traceback.format_exception(kind, value, trace)))

    sys.excepthook = uncaught
    threading.excepthook = lambda a: uncaught(a.exc_type, a.exc_value, a.exc_traceback, a.thread)
    return path


def note(text) -> None:
    """One line into the log with the time: what the person was told (Station.note) or asked for (server.Handler.asked).
    It is printed, which start_log takes into the file; run from a checkout, it shows in the terminal. Nothing is raised:
    the station calls it from the middle of its work."""
    try:
        sys.stdout.write(f"{time.strftime('%H:%M:%S')} {' '.join(str(text).split())[:NOTE_MOST]}\n")
        sys.stdout.flush()
    except (OSError, ValueError, AttributeError):  # no terminal, a closed one, or one that has not these letters
        pass


def page_error(said: dict) -> bool:
    """An error of the page's own JavaScript into the log: {"message", "where", "stack"}. False when it is dropped: a
    page that fails with every picture it draws would fill the log, so PAGE_ERRORS in PAGE_SECONDS are kept, and the
    next one written says how many were not."""
    global _page_dropped
    now = time.monotonic()
    with _lock:
        if len(_page_times) == PAGE_ERRORS and now - _page_times[0] < PAGE_SECONDS:
            _page_dropped += 1
            return False
        _page_times.append(now)
        dropped, _page_dropped = _page_dropped, 0

    def line(key: str, most: int) -> str:
        return " ".join(str(said.get(key) or "").split())[:most]
    message, where = line("message", PAGE_MESSAGE) or "no message", line("where", PAGE_MESSAGE)
    note(f"page error: {message}" + (f" ({where})" if where else "") + (f"; {dropped} more were not written" if dropped else ""))
    for part in str(said.get("stack") or "")[:PAGE_STACK].splitlines():
        if part.strip():
            note(f"page error:   {part}")
    return True


def system_text() -> str:
    """The program and the Mac in a few lines: what a report begins with."""
    try:
        model = subprocess.run(["sysctl", "-n", "hw.model"], capture_output=True, text=True, timeout=3).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        model = ""
    commit, trial = runlog.commit(), ", ".join(sorted(models.trial_steps()))
    return "\n".join([
        f"OptiScan 135 {__version__} ({'application' if getattr(sys, 'frozen', False) else 'from source'}{', commit ' + commit if commit else ''})",
        *([f"trial steps: {trial}"] if trial else []),
        f"{(('macOS ' + platform.mac_ver()[0]) if platform.mac_ver()[0] else platform.platform())}, {platform.machine()}{', ' + model if model else ''}",
        f"Python {platform.python_version()}",
    ])


def private(text: str) -> str:
    """`text` without the person's home folder in its paths, and without their account's name where another path has it
    (a disk of theirs). A path is also found as JSON and Python write it: two backslashes for one, letters as numbers."""
    home = Path.home()
    if len(str(home)) < 2:  # no home folder of its own (a service on Linux)
        return text
    for said in {str(home), home.as_posix(), json.dumps(str(home))[1:-1], json.dumps(str(home), ensure_ascii=False)[1:-1]}:
        text = text.replace(said, "~")
    for name in {home.name, json.dumps(home.name)[1:-1]} - {""}:
        text = re.sub(rf"(?<=[/\\]){re.escape(name)}(?!\w)", "user", text)
    return text


def step_logs(scans: Path | None) -> tuple[dict, int]:
    """The files of STEP_LOGS that go into a report, the newest first: {name below the scans folder: bytes}, and how
    many more there are."""
    found = []
    for name in STEP_LOGS if scans is not None else ():
        for root, _, files in os.walk(Path(scans) / name):  # links are not followed
            for file in files:
                text = any(fnmatch.fnmatch(file, kind) for kind in STEP_TEXTS)
                if not text and not any(fnmatch.fnmatch(file, kind) for kind in STEP_LINES):
                    continue
                path = Path(root, file)
                try:
                    about = path.lstat()
                except OSError:  # deleted since
                    continue
                if stat.S_ISREG(about.st_mode):
                    found.append((about.st_mtime, path.relative_to(scans).as_posix(), about.st_size, text))
    room, taken = {True: TEXTS_MOST, False: LINES_MOST}, {}
    for _, name, size, text in sorted(found, reverse=True):
        if size <= room[text]:
            room[text] -= size
            taken[name] = size
    return taken, len(found) - len(taken)


def contents(scans: Path | None = None, folder: Path = LOGS, *, actions: bool = False) -> dict:
    """What a report made now holds, for the person to read before it is made: {"text", "files": the names in the zip,
    "bytes": of the step logs, before packing}. `scans`: the scans folder, where the step logs are.
    `actions`: with the journal of actions, if there is one ("journal" says whether there is)."""
    logs = [name for name in (LOG_NAME, LOG_NAME + ".1") if (folder / name).is_file()]
    journal = (folder / ACTIONS_NAME).is_file()
    steps, left = step_logs(scans)
    says = ["report.txt: the program, this computer, and what the scanner said last"]
    if logs:
        says.append(f"{' and '.join(logs)}: what the program did, this time and before")
    if journal and actions:
        says.append(f"{ACTIONS_NAME}: the journal of your actions: the controls pressed, the choices made, the keys, with the time")
    for kind in STEP_LOGS:
        mine = {name: size for name, size in steps.items() if name.startswith(kind + "/")}
        if mine:
            folders = len({name.rpartition("/")[0] for name in mine})
            says.append(f"{kind}: {len(mine)} file{'s' if len(mine) > 1 else ''} of {folders} step{'s' if folders > 1 else ''}, {sum(mine.values()) / 1e6:.1f} MB before packing: "
                        "what was sent to the scanner and what it answered, the reports and the calibration lines")
    if left:
        says.append(f"{left} more files of these logs stay out: the newest {TEXTS_MOST / 1e6:.0f} MB of logs and "
                    f"{LINES_MOST / 1e6:.0f} MB of calibration lines are taken")
    says.append("No picture and no scan. Your folders are written from \"~\".")
    return {"text": "\n".join(says), "files": ["report.txt", *logs, *([ACTIONS_NAME] if journal and actions else []), *steps],
            "bytes": sum(steps.values()), "journal": journal}


def report(scanner_state: dict | None = None, folder: Path = LOGS, scans: Path | None = None, *, actions: bool = False) -> Path:
    """Write a zip to attach to an issue: the program and the Mac, what the scanner said last, the log of this run
    and of the one before, and the logs of the steps sent to a 135i, 8200i or 8300i (step_logs), which are in the scans
    folder `scans`; the journal of actions with `actions` only. Paths are written from "~"; no picture and no scan goes in."""
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"OptiScan-report-{time.strftime('%Y%m%d-%H%M%S')}.zip"
    try:
        state = json.dumps(scanner_state, indent=1, default=str) if scanner_state is not None else "not asked"
    except (TypeError, ValueError) as e:
        state = f"could not be written: {e}"
    held = contents(scans, folder, actions=actions)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("report.txt", private(f"{system_text()}\nwritten {time.strftime('%Y-%m-%d %H:%M:%S %z')}\n\n"
                                         f"In this zip:\n{held['text']}\n\nScanner:\n{state}\n"))
        for name in held["files"][1:]:
            source = (folder if name.startswith(LOG_NAME) or name == ACTIONS_NAME else scans) / name
            try:
                z.writestr(name, source.read_bytes() if name.endswith(".bin") else
                           private(source.read_text(encoding="utf-8", errors="replace")))
            except OSError:
                continue
    return path


def reveal(path: Path) -> None:
    """Show a file in the file manager."""
    desktop.show_file(path)
