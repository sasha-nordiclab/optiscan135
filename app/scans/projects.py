"""The folders of the scans: the list of them, what each is called, how large it is, and its removal; and the check for links
in a folder that came from elsewhere. Files only: no scan is opened here.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

from app.scanning import ahead, scanner
from app.system import desktop, jsonfile, scanfolder
from optiscan.film import frames
from optiscan.picture import defects
from optiscan.plustek.chip import session

MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
STAMP = re.compile(r"^(\d{4})(\d{2})(\d{2})-(\d{2})(\d{2})(\d{2})(?:-(.+))?$")


def scan_label(name: str, lines: int, width: int, dpi: int | None = None) -> str:
    """What the list shows for a scan folder: the date and time of YYYYMMDD-HHMMSS[-suffix], the resolution along the holder
    (`dpi`, else from the line count), a wide pass and the suffix; a name that does not parse is shown as it is."""
    dpi = dpi if isinstance(dpi, int) else next((d for d in session.PASS_DPIS if session.pass_lines(d) == lines), None)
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
    someone else, and the editor reads and writes in it by fixed names (scan.json, edit.json, OptiScan data,
    Export): through a link under such a name it would hand out or overwrite a file that lies somewhere else. The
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


PICTURES = (".tif", ".tiff", ".dng", ".jpg", ".jpeg")
OWN_PICTURES = ("strip.tif",)  # what the command line writes beside a pass (optiscan/film/frames.py)


def exports_inside(folder: Path, scans: Path) -> bool:
    """Whether exported files lie in the scan's folder: a folder in it that is not one of the working copies holds files (Export
    beside the pass, export up to 0.3.6, or one the person made and chose for an export: the choice may be forgotten since), a picture
    lies beside the pass, or a folder kept for exports in the scans folder's editor.json is inside it."""
    folder = folder.resolve()
    ours = (scanfolder.DATA, scanfolder.CACHE, scanfolder.DUST, ahead.FOLDER)
    try:
        within = [d for d in folder.iterdir() if not d.name.startswith(".")]
    except OSError:
        within = []
    for d in within:
        if d.is_file():
            if d.suffix.lower() in PICTURES and d.name not in OWN_PICTURES:
                return True
        elif d.name not in ours:
            for _, _, names in os.walk(d):
                if any(not n.startswith(".") for n in names):  # the Finder leaves its .DS_Store in every folder it showed
                    return True
    try:
        prefs = jsonfile.read(scans / scanner.PREFS_FILE)
        told = [*prefs.get("export", {}).get("targets", []), *prefs.get("export_to", {}).get("films", {}).values()]
        chosen = [t["folder"] for t in told if isinstance(t, dict) and t.get("folder")]
    except (OSError, ValueError, AttributeError, TypeError):
        chosen = []
    for text in chosen:
        try:
            Path(text).expanduser().resolve().relative_to(folder)
            return True
        except (ValueError, OSError):
            pass
    return False


def lone_preview(folder: Path, scans: Path) -> Path | None:
    """The preview the scan in `folder` was made of (scan.json "of"), when it goes with it: a folder directly inside the
    scans folder that no other scan there was made of and that holds no exported files. None otherwise: it stays.
    Until 2026-12-31 it always stayed, some 100 MB for every strip scanned and deleted, and nothing in the program
    removed it later (issue 48)."""
    try:
        of = jsonfile.read(folder / "scan.json").get("of")
        if not isinstance(of, str) or not STAMP.fullmatch(of):
            return None
        home = scans.resolve()
        preview = home / of
        if preview == folder or preview.is_symlink() or preview.resolve() != preview or not (preview / "scan.json").is_file():
            return None
        if exports_inside(preview, scans):
            return None
        for d in home.iterdir():
            if d not in (folder, preview) and d.is_dir() and jsonfile.read(d / "scan.json").get("of") == of:
                return None
        return preview
    except (OSError, ValueError, AttributeError):
        return None


def project_info(folder: Path, scans: Path) -> dict:
    """What the page asks before it offers to delete the scan open in `folder`. `trash`: what this system calls the place it goes to.
    "preview", "preview_bytes": the preview that goes with it (lone_preview), when there is one."""
    info = {"folder": str(folder), "name": folder.name, "bytes": folder_bytes(folder), "exports_inside": exports_inside(folder, scans),
            "trash": desktop.TRASH}
    preview = lone_preview(folder, scans)
    if preview is not None:
        info.update(preview=preview.name, preview_bytes=folder_bytes(preview))
    return info


def delete_project(folder: Path | None, confirm, scans: Path, busy, working: bool = False) -> tuple[int, dict]:
    """Puts the scan folder into the system's Trash (desktop.to_trash): (status, document). It is never deleted for good here:
    a scan of a film cannot always be made again. Where the system has no Trash it stays, and the person is told. Only the scan open, named by `confirm`, in a
    folder directly inside the scans folder, with the scanner idle, no export or dust repair at work on it (`working`), and
    no exported files inside it. The preview it was made of goes with it when nothing else needs it (lone_preview). `folder` is the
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
    size = folder_bytes(folder)
    preview = lone_preview(folder, scans)  # read before the scan goes: its scan.json names it
    try:
        desktop.to_trash(folder)
    except desktop.NoTrash as e:
        return 500, {"error": f"It could not be put into the {desktop.TRASH} ({e}). The scan is where it was: {folder}"}
    done = {"deleted": folder.name, "bytes": size}
    if preview is not None:
        more = folder_bytes(preview)
        try:
            desktop.to_trash(preview)
            done.update(preview=preview.name, bytes=size + more)
        except desktop.NoTrash:
            pass  # the scan is gone as asked; its preview stays in the list of scans
    return 200, done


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
        came = about.get("pack") if isinstance(about.get("pack"), dict) else None  # one frame, opened from a TIFF Pack: the lines are no whole pass
        label = scan_label(d.name, lines, width, jsonfile.read(d / "pass.json").get("dpi") if came else None)
        if came:
            label += " · TIFF Pack"
        out.append({"name": d.name, "lines": lines, "label": label, "mirror": bool(about.get("mirror")) if about else None})
    return out, problem
