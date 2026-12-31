"""What a person changes on the scan on screen while the scanner makes the next one of the same film.

A scan of frames is a folder of its own: when its passes are in, the scan before is laid under it and the corrections, turns,
cuts and dust marks are copied over (Station._put_together). The page goes on with the scan before until the person takes the
new one, and what is changed in between is brought after it here, at the moment another scan is opened or the program closes.
Files only: no scanner, no scan opened.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

from app.scanning.joins import CUT_FILE, add_settings, carry_from_preview, carry_marks, cut_ways, cut_windows, film_numbers, settings_for, with_cut
from app.system import jsonfile, scanfolder
from optiscan.core import atomic

FILES = ("edit.json", "turns.json", CUT_FILE, scanfolder.MARKS)  # what a person changes in a scan


def stamp(folder: Path) -> tuple:
    """When each of FILES in `folder` was written last (0: not there)."""
    out = []
    for name in FILES:
        try:
            out.append(((scanfolder.dust(folder) if name == scanfolder.MARKS else folder) / name).stat().st_mtime_ns)
        except OSError:
            out.append(0)
    return tuple(out)


@dataclass
class Step:
    """How the scan in `out` came from the ones before it, as _put_together made it."""
    out: Path
    base: Path | None  # the scan it was laid over
    was: list          # the film numbers of the frames of `base`, in order
    now: list          # ... of `out`
    again: set         # those scanned in it: their dust marks stay behind
    previews: list     # the previews whose corrections went to the frames new to the film
    spans: dict        # {film number: (first line, line after)} of the plan, in the lines of a preview
    fresh: set         # the frames that took them
    preview: bool = False  # `out` is a preview itself
    stamps: dict = field(default_factory=dict)  # {folder: its stamp when it was copied from}
    late: dict = field(default_factory=dict)    # {folder: its stamp when its later changes were brought into `out`}


def chain(steps: dict, name: str) -> list:
    """The steps that led to the scan `name`, the newest first, as far as they are known."""
    out = []
    while name in steps and steps[name] not in out:
        out.append(steps[name])
        name = steps[name].base.name if steps[name].base else ""
    return out


def carry(steps: dict, source: Path, name: str) -> bool:
    """What was changed in the scan `source` since the scan `name` was made after it, into that one. False when there is
    nothing: no change, or `name` does not come from `source`."""
    way, now = chain(steps, name), stamp(source)
    copied = next((s.stamps[source] for s in way if source in s.stamps), now)
    if not way or way[0].late.get(source, copied) == now:
        return False
    with jsonfile.changing:  # the page may be saving a correction
        out, numbers = way[0].out, way[0].now
        for step in way:
            if source in step.previews:
                carry_from_preview(step.previews, step.spans, out, numbers, step.fresh & set(numbers))
        laid = next((i for i, s in enumerate(way) if s.base == source), None)
        if laid is not None:
            again = set().union(*(s.again for s in way[:laid + 1]))
            _onto(source, out, way[laid].was, numbers, again, way[0].preview)
    way[0].late[source] = now
    took = jsonfile.read(out / "scan.json").get("took")  # by this a copy no longer needed is known (room.py)
    jsonfile.change(out / "scan.json", took={**(took if isinstance(took, dict) else {}), source.name: max(now)})
    return True


def _numbers(source: Path, was: list) -> list:
    """The film numbers of the frames of `source` as it is cut now: a frame taken out or put in on the Cut table moves the
    places of those after it, and the corrections are kept by the place."""
    windows = jsonfile.read(source / CUT_FILE).get("windows")
    if not isinstance(windows, list) or len(windows) == len(was):
        return was
    return film_numbers(windows, jsonfile.read(source / "scan.json").get("frames"))


def _onto(source: Path, out: Path, was: list, now: list, again: set, preview: bool) -> None:
    place = {n: i for i, n in enumerate(now, 1)}
    edits, turns = settings_for(out, source)
    was = _numbers(source, was)
    # added to what `out` says: the frames `source` does not have keep theirs
    add_settings(out, {place[was[int(i) - 1]]: (v, turns.get(i)) for i, v in edits.items()
                       if i.isdigit() and 0 < int(i) <= len(was) and was[int(i) - 1] in place})
    if preview:
        return
    before = jsonfile.read(source / "scan.json")
    cut, ways = {n: w for n, w in cut_windows(source, before).items() if n in place and n not in again}, cut_ways(source, before)
    windows, listed = jsonfile.read(out / CUT_FILE).get("windows"), jsonfile.read(out / "scan.json").get("frames")
    if cut and isinstance(windows, list) and len(windows) == len(now) and isinstance(listed, list):
        kept = jsonfile.read(out / CUT_FILE)
        own = dict(zip(now, kept["how"])) if isinstance(kept.get("how"), list) and len(kept["how"]) == len(now) else {}
        how = [ways.get(n) or ("hand" if list(cut[n]) != list(w) else own.get(n)) if n in cut else own.get(n) for n, w in zip(now, windows)]
        atomic.write(out / CUT_FILE, json.dumps({**{k: v for k, v in kept.items() if k == "removed"}, "windows": [list(cut.get(n, w)) for n, w in zip(now, windows)],
                                                 **({"how": how} if all(how) else {})}))
        jsonfile.change(out / "scan.json", frames=[with_cut(f, cut[f["number"]], ways.get(f["number"])) if isinstance(f, dict) and f.get("number") in cut else f for f in listed])
    if (scanfolder.dust(source) / "marks.json").exists():  # the marks may all be gone since: those copied then are not to stay
        (scanfolder.dust(out) / "marks.json").unlink(missing_ok=True)
        carry_marks(source, out, was, now, again)
