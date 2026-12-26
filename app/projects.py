"""The folders of the scans: the list of them, what each is called, how large it is, and its removal; and the check for links
in a folder that came from elsewhere. Files only: no scan is opened here.
"""

from __future__ import annotations

import os
import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from optiscan import frames, session  # noqa: E402
from optiscan.picture import defects  # noqa: E402
import jsonfile  # noqa: E402  (app/jsonfile.py)
import scanner  # noqa: E402  (app/scanner.py)

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
STAMP = re.compile(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-(.+))?$")


def scan_label(name: str, lines: int, width: int) -> str:
    """What the list shows for a scan folder: the date and time of YYYYMMDD-HHMMSS[-suffix], the resolution along the holder
    (from the line count), a wide pass and the suffix; a name that does not parse is shown as it is."""
    dpi = next((d for d in session.PASS_DPIS if session.pass_lines(d) == lines), None)
    what = ["preview" if dpi == 300 else f"{dpi} dpi" if dpi else f"{lines} lines"]  # short: the list is as wide as the panel
    if width > defects.WIDTH and dpi != 7200:  # a scan at 7200 is always that wide
        what.append("10368 px")
    m = STAMP.fullmatch(name)
    if not m or not 1 <= int(m[2]) <= 12 or not 1 <= int(m[3]) <= 31 or int(m[4]) > 23 or int(m[5]) > 59:
        return " · ".join([name, *what])
    when = f"{int(m[3])} {MONTHS[int(m[2]) - 1]} {m[1]} {m[4]}:{m[5]}"
    return " · ".join([when, *what, *([m[7]] if m[7] else [])])


def link_inside(folder: Path) -> str | None:
    """The first link found in `folder`, as its path from there; None when it holds none. A scan folder may come from
    someone else, and the editor reads and writes in it by fixed names (scan.json, edit.json, app-cache, dust-marks,
    export): through a link under such a name it would hand out or overwrite a file that lies somewhere else. The
    editor and the scanner make no links themselves, so a scan of one's own never has one."""
    for at, folders, files in os.walk(folder):
        for name in sorted(folders + files):
            if os.path.islink(os.path.join(at, name)):
                return str(Path(at, name).relative_to(folder))
    return None


def linked(name: str) -> str:
    """What the person is told about a scan folder that is not opened for the link `name` in it (link_inside)."""
    return (f"This scan folder holds a link ({name}): a pointer to a file or folder somewhere else. The editor would read "
            "and write through it, so the folder is not opened. Remove the link, or copy the scan without it.")


def folder_bytes(folder: Path) -> int:
    """The bytes of the files under `folder`."""
    total = 0
    for root, _, names in os.walk(folder):
        for name in names:
            try:
                total += (Path(root) / name).stat().st_size
            except OSError:
                pass
    return total


def exports_inside(folder: Path, scans: Path) -> bool:
    """Whether exported files lie in the scan's folder: the export/ folder beside the pass holds files, or a folder
    the person chose for an export (the targets kept in the scans folder's editor.json) is inside it."""
    folder = folder.resolve()
    for root, _, names in os.walk(folder / "export"):
        if names:
            return True
    try:
        targets = jsonfile.read(scans / scanner.PREFS_FILE).get("export", {}).get("targets", [])
        chosen = [t["folder"] for t in targets if isinstance(t, dict) and t.get("folder")]
    except (OSError, ValueError, AttributeError, TypeError):
        chosen = []
    for text in chosen:
        try:
            Path(text).expanduser().resolve().relative_to(folder)
            return True
        except (ValueError, OSError):
            pass
    return False


def project_info(folder: Path, scans: Path, earlier: bool = False) -> dict:
    """What the page asks before it offers to delete the scan open in `folder`. `earlier`: it was opened from the list of
    scans, so closing the app does not ask whether to delete it."""
    return {"folder": str(folder), "name": folder.name, "bytes": folder_bytes(folder), "exports_inside": exports_inside(folder, scans),
            "earlier": earlier}


def delete_project(folder: Path | None, confirm, scans: Path, busy, working: bool = False) -> tuple[int, dict]:
    """Removes the scan folder for good (shutil.rmtree): (status, document). Only the scan open, named by `confirm`, in a
    folder directly inside the scans folder, with the scanner idle, no export or dust repair at work on it (`working`), and
    no exported files inside it. `folder` is the
    scan's folder as it was opened (Scan.dir, kept resolved): when it leads somewhere else by now, because a link took
    its place or the place of a folder above it, nothing is deleted. Looking it up again here would delete that other
    folder."""
    if folder is None:
        return 400, {"error": "No scan is open."}
    if busy:
        return 409, {"error": "The scanner is busy: delete the project when it is done."}
    if working:
        return 409, {"error": "An export or a dust repair of this scan is running: delete the project when it has ended."}
    if folder.resolve() != folder:
        return 400, {"error": "This scan's folder is a link now, or lies behind one. It is not deleted."}
    if confirm != folder.name:
        return 400, {"error": "The name does not match the scan open."}
    if folder.parent != scans.resolve() or folder.is_symlink():
        return 400, {"error": "Only a scan directly inside the scans folder can be deleted."}
    if exports_inside(folder, scans):
        return 409, {"error": "Exported files lie inside this scan's folder: move them out first, or keep the project."}
    shutil.rmtree(folder)
    return 200, {"deleted": folder.name}


def folder_text(path: Path) -> str:
    """The folder with the home folder written as ~."""
    text, home = str(path), str(Path.home())
    return "~" + text[len(home):] if text == home or text.startswith(home + "/") else text


def scan_list(scans: Path) -> tuple:
    """(the directories under `scans` that hold a pass.raw, newest first; why the folder could not be listed, None when it could)."""
    out, problem = [], None
    try:  # named, not globbed: a folder the system will not let the program list says so (a glob gives nothing, silently)
        inside = sorted((scans / name for name in os.listdir(scans)), reverse=True) if scans.is_dir() else []
    except OSError as e:
        inside, problem = [], f"{type(e).__name__}: {e.strerror or e}"
    for d in inside:
        raw = d / "pass.raw"
        if not raw.is_file():
            continue
        width = frames.pass_width(raw)
        lines = raw.stat().st_size // (width * 6)
        about = jsonfile.read(d / "scan.json")
        out.append({"name": d.name, "lines": lines, "label": scan_label(d.name, lines, width), "mirror": bool(about.get("mirror")) if about else None})
    return out, problem
