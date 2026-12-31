"""Which film a scan is of: its name.

In scan.json: "film_name", what the person wrote in Edit. No name is guessed: without one there is none. The name is the film's, so
it goes to every scan made of the same film (`same_film`). The exports write it into their files (Exports.export_many)."""

from __future__ import annotations

from pathlib import Path

from app.system import jsonfile

MOST = 80  # characters of a name


def clean(name) -> str:
    """A name as it is kept: one line, no longer than MOST; "" for what is none."""
    return " ".join("".join(c if c.isprintable() else " " for c in name).split())[:MOST].strip() if isinstance(name, str) else ""


def said(about: dict) -> dict:
    """{"film_name"} of a scan.json (or of the notes of a file), if it is there and sound."""
    out = {"film_name": clean(about.get("film_name"))}
    return {k: v for k, v in out.items() if v}


def first(folder: Path) -> str:
    """The name of the scan the film's others go back to: scan.json "of" (a strip), as far as it leads."""
    name, seen = folder.name, set()
    while name not in seen:
        seen.add(name)
        up = jsonfile.read(folder.parent / name / "scan.json").get("of")
        if not isinstance(up, str) or not up or up != Path(up).name or up in (".", ".."):
            break
        name = up
    return name


def same_film(folder: Path) -> list[Path]:
    """The scans beside `folder` that are of the same film, itself among them."""
    begins = first(folder)
    others = [p.parent for p in folder.parent.glob("*/scan.json") if p.parent.name != folder.name and not p.parent.is_symlink()]
    return [folder, *(d for d in others if first(d) == begins)]


def told(folder: Path) -> dict:
    """`said` of the scan in `folder`. One that says nothing takes it from the first scan of its film, a preview named before the
    frames were scanned, and keeps it: the preview may be deleted."""
    own = said(jsonfile.read(folder / "scan.json"))
    if own or (begins := first(folder)) == folder.name:
        return own
    if kept := said(jsonfile.read(folder.parent / begins / "scan.json")):
        try:
            jsonfile.change(folder / "scan.json", **kept)
        except OSError:
            pass
    return kept


def name(folder: Path, wanted) -> dict:
    """The person's name for the film of `folder`, into every scan of it. An empty one takes it out. Returns `said` of it now."""
    wanted = clean(wanted)
    for one in same_film(folder):
        jsonfile.change(one / "scan.json", "film_name", **({"film_name": wanted} if wanted else {}))
    return said(jsonfile.read(folder / "scan.json"))


def words(film: dict) -> str:
    """What a file says of the film (`said`): its name, else ""."""
    return film.get("film_name") or ""
