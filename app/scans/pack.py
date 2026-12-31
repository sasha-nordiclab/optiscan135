"""A frame of an open scan as a TIFF Pack (optiscan/core/tiffpack.py), and a scan made again from such a file.

What lies inside, in this order: "data", the scanner's samples of the whole shot, linear and a negative still, the whole
width of the line; "infrared", its infrared picture, left out where the scanner has none; "dust", what the repair painted;
"streaks", the factors that take the streaks of a strip scanner's sensor out, one line of 32-bit numbers, NaN for a bad
column. The first three share one grid: a pixel is the same place of the film in each. In pass.raw the colours of a line
are not of one place (frames.shift); here they are brought together. The samples themselves are not touched.

The notes say the rest: `noted`. `unpack` makes a scan folder of a file, with that one frame, its settings and its dust
marks, which the editor opens like any other. A file may come from someone else: what the notes say is checked there.
"""

from __future__ import annotations

import json
import re
import shutil
import time
from pathlib import Path

import numpy as np

from app.scanning import filmname, joins, scanner
from app.scans import dust
from app.system import jsonfile, scanfolder
from optiscan.core import atomic, tiff, tiffpack
from optiscan.film import frames, meter
from optiscan.picture import chain, develop, infrared
from optiscan.plustek import models
from optiscan.plustek.model8200i import editor8200i

COMING = "pass.coming"  # pass.raw of a scan that is being made of a TIFF Pack
STREAKS = "streaks.npy"  # in a scan folder made from a TIFF Pack: the streaks of the whole pass, which one frame does not show (Scan.streaks_path)
AROUND_MM, LEAST_MM = 2.0, 40.0  # of a strip: film kept before and after the frame, and in all at least: a frame cut small can be made whole again
LOCAL = 64  # lines the search for dust looks at around a frame (infrared.window_mask)
OF_A_FRAME = ("exposure", "passes", "fill", "light", "infrared_dpi")  # what scan.json says of a frame and the pack takes along
BLOCK = 64  # lines read or written at once
ABOUT = {"data": "TIFF Pack: scanner data, linear, a negative as scanned, untouched", "infrared": "TIFF Pack: infrared picture",
         "dust": "TIFF Pack: dust, 255 where the repair painted", "streaks": "TIFF Pack: factors of the sensor pixels against streaks"}


# ---- a frame into a file ----
def shot(scan, data, n: int) -> tuple[int, int]:
    """(first line, line after) of the pass `data` that go into the pack of frame n: of a scan made frame by frame the whole shot, as
    far as the bars of holder it was laid between (a shot reaches past the window of its frame), of a strip the frame with
    AROUND_MM of film before and after it, LEAST_MM in all."""
    x0, x1 = scan.windows[n - 1][:2]
    end, lag = frames.last_line(len(data), scan.dpi), frames.shift(scan.dpi)
    if scan.by_hand:
        others = [w for i, w in enumerate(scan.windows, 1) if i != n]
        lo, hi = max([0, *(w[1] for w in others if w[1] <= x0)]), min([end, *(w[0] for w in others if w[0] >= x1)])

        def bars(a, b):  # the lines from a to b that are nothing but holder
            return a + np.flatnonzero(np.all([(data[a + late:b + late, :, c] == editor8200i.HOLDER).all(axis=1) for c, late in enumerate(lag)], axis=0))

        before, after = bars(lo, x0), bars(x1, hi)
        return int(before[-1]) + 1 if len(before) else max(lo, x0 - LOCAL), int(after[0]) if len(after) else min(hi, x1 + LOCAL)
    around = max(LOCAL, round(AROUND_MM / 25.4 * scan.dpi), (round(LEAST_MM / 25.4 * scan.dpi) - (x1 - x0)) // 2)
    return max(0, x0 - around), min(end, x1 + around)


def _listed(scan, n: int) -> dict:
    """What scan.json says of frame n."""
    return next((f for f in scan._listed() if isinstance(f, dict) and f.get("number") == _label(scan, n)), {})


def _label(scan, n: int) -> int:
    return scan.labels[n - 1] if n <= len(scan.labels) else n


def _data_rows(data, first: int, last: int, dpi: int, go_on):
    """The lines of the pass with the three colours of a place together."""
    lag = frames.shift(dpi)
    for y in range(first, last, BLOCK):
        go_on()
        end = min(last, y + BLOCK)
        block = np.stack([data[y + late:end + late, :, c] for c, late in enumerate(lag)], axis=-1)
        yield from (row.tobytes() for row in block)


def _rows(a):
    return (np.ascontiguousarray(row).tobytes() for row in a)


def painted(scan, n: int, s: dict, size: tuple) -> tuple[np.ndarray, str]:
    """(mask of the exported frame, `size` = (rows, columns); how it came): "repaired", the pixels the repair replaced; "marks", what is
    marked, where no repair was made; "none", when there is nothing or the marks are of another cut."""
    mask, marks = np.zeros(size, np.uint8), dust.marks_of(scan)
    try:
        marks.fit(n, s)
    except dust.Misfit:
        return mask, "none"
    if not marks.marked(n):
        return mask, "none"
    if (patch := marks.kept_patch(n, s)) is not None:
        mask[patch["rows"], patch["cols"]] = 255
        return mask, "repaired"
    for m in marks.to_repair(n):
        (xa, ya), (xb, yb) = np.min(m["points"], axis=0) - m["r"] - 1, np.max(m["points"], axis=0) + m["r"] + 2
        x0, y0, x1, y1 = max(0, int(xa)), max(0, int(ya)), min(size[1], int(xb)), min(size[0], int(yb))
        if x1 > x0 and y1 > y0:
            mask[y0:y1, x0:x1][dust.brushed(m, x0, y0, x1 - x0, y1 - y0)] = 255
    return mask, "marks"


def on_film(mask: np.ndarray, scan, n: int, s: dict, first: int, last: int) -> np.ndarray:
    """A mask of the exported frame laid back on the lines `first` to `last` of the pass, as the scanner's data lie."""
    x0, _, y0, _ = scan.windows[n - 1]
    across, along = frames.picture_steps(scan.dpi, scan.width)
    a = np.rot90(mask, s["rotation"] // 90)  # develop.orient backwards
    a = (a[::-1] if scan.mirror else a).T.repeat(along, axis=0).repeat(across, axis=1)
    out = np.zeros((last - first, scan.width), np.uint8)
    out[x0 - first:x0 - first + a.shape[0], y0:y0 + a.shape[1]] = a
    return out


def _moved(entry: dict, by: int) -> dict:
    """A record of dust marks (dust.Marks) with its windows `by` lines later."""
    later = lambda w: [w[0] + by, w[1] + by, w[2], w[3]]  # noqa: E731
    out = {k: entry[k] for k in ("size", "mirror", "rotation", "marks", "checked", "review") if k in entry}
    if isinstance(entry.get("window"), list):
        out["window"] = later(entry["window"])
    if isinstance(found := entry.get("infrared"), dict):
        out["infrared"] = {**found, **({"window": later(found["window"])} if isinstance(found.get("window"), list) else {})}
    if entry.get("searched"):
        out["searched"] = [later(w) for w in entry["searched"]]
    return out


def noted(scan, n: int, own: dict, first: int, dust_layer: str, infra: bool) -> dict:
    """The notes of the pack of frame n: `own` its settings as the person made them. Lines are counted from `first`, the first of the pack."""
    about, numbers = jsonfile.read(scan.dir / "scan.json"), scan.numbers
    came = about.get("pack") if isinstance(about.get("pack"), dict) else {}  # a frame packed again keeps the name of its scan
    x0, x1, y0, y1 = (int(v) for v in scan.windows[n - 1])
    record = dust.marks_of(scan).entry(n) if dust_layer != "none" or dust.marks_of(scan).infrared_done(n) else {}
    return {
        "program": "NordicLab OptiScan 135", "scan": came.get("scan") or scan.dir.name, "frame": _label(scan, n),
        "scanner": scan.scanner_name(), "model": scan.model.key, "dpi": scan.dpi, "picture_dpi": develop.pitch_dpi(scan.dpi, scan.width),
        "film": {"kind": scan.film, **scan.film_named, "numbers": {k: numbers[k] for k in ("auto", "low", "high", "balance", "exposure") if k in numbers},
                 **({"base": scan.base} if scan.base else {}), **({"base_density": about["base_density"]} if "base_density" in about else {})},
        "window": {"first_line": x0 - first, "lines": x1 - x0, "first_pixel": y0, "pixels": y1 - y0},
        "mirror": bool(scan.mirror), "grain_from": dust.grain_from(scan.dir, n), "settings": own, "exposure": scan.used, "of_frame": {k: v for k, v in _listed(scan, n).items() if k in OF_A_FRAME},
        **({"preview": True} if scan.only_preview else {}),
        "picture": "finished: colour, crop, turn and dust repair, sRGB", "infrared": infra,
        "dust": {"layer": dust_layer, "record": _moved(record, -first)},
    }


def write(scan, data, n: int, own: dict, s: dict, path: Path, words: np.ndarray, go_on=lambda: None) -> None:
    """Frame n as a TIFF Pack: `words`, the finished frame as the 16-bit TIFF of the export holds it (sRGB, turned, repaired), with `data`,
    the open pass, inside. `own`, `s`: its settings, before and after Scan.look. `go_on` is called as the work goes, and may raise."""
    first, last = shot(scan, data, n)
    ir = infrared.stored(scan.dir, scan.width, len(data))
    mask, how = painted(scan, n, s, words.shape[:2])
    layer = on_film(mask, scan, n, s, first, last)
    pitch = develop.pitch_dpi(scan.dpi, scan.width)
    grid = (round(frames.DPI * scan.width / frames.WIDTH), scan.dpi)  # pixels of a line, lines
    plane = lambda name, rows, channels, bits: tiffpack.Plane(scan.width, last - first, channels, bits, rows, grid, ABOUT[name])  # noqa: E731
    inside = {"data": plane("data", _data_rows(data, first, last, scan.dpi, go_on), 3, 16)}
    if ir is not None:
        inside["infrared"] = plane("infrared", _rows(ir[first:last]), 1, 16)
    inside["dust"] = plane("dust", _rows(layer), 1, 8)
    if not scan.by_hand and scan.gains is not None:
        inside["streaks"] = tiffpack.Plane(scan.width, 1, 3, 32, [scan.gains.astype("<f4").tobytes()], grid, ABOUT["streaks"])
    height, width = words.shape[:2]
    finished = tiffpack.Plane(width, height, 3, 16, _rows(words.astype("<u2", copy=False)), (pitch, pitch), "TIFF Pack: the finished picture")
    notes = json.loads(json.dumps(noted(scan, n, own, first, how, ir is not None), default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v)))
    tiffpack.write(path, finished, inside, notes, develop.tiff_profile("srgb"), tiff.made_by(scan.scanner_name(), filmname.words(scan.film_named)))


# ---- a scan from a file ----
def film_numbers(about: dict, positive: bool) -> dict | None:
    """The numbers of the whole film that scan.json `about` of an unpacked frame has, for the kind of film they are of; None without."""
    kept = about.get("numbers")
    good = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1e9  # noqa: E731
    if not isinstance(kept, dict) or kept.get("positive") is not positive or not good(kept.get("exposure")):
        return None
    if not all(isinstance(kept.get(k), list) and len(kept[k]) == 3 and all(map(good, kept[k])) for k in ("low", "high")):
        return None
    near = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e3  # noqa: E731
    curve = kept.get("balance")
    if not (isinstance(curve, list) and 2 <= len(curve) <= 1000 and all(isinstance(at, list) and len(at) == 3 and all(map(near, at)) for at in curve)):
        return None
    return {k: v for k, v in kept.items() if k != "positive"}


def _sound(notes: dict, planes: dict) -> tuple:
    """(model, dpi, the window in the data, the frame's number) of a file; Refused when the notes do not go with its pictures."""
    data, ir, streaks = planes.get("data"), planes.get("infrared"), planes.get("streaks")
    whole = lambda v, lo, hi: isinstance(v, int) and not isinstance(v, bool) and lo <= v <= hi  # noqa: E731
    model, dpi, at, number = meter.model_named(notes.get("model")), notes.get("dpi"), notes.get("window"), notes.get("frame")
    if model is None:
        raise tiffpack.Refused(f"This TIFF Pack is of a scanner this version of OptiScan does not know ({notes.get('scanner') or notes.get('model')}).")
    if not (data and (data.channels, data.bits) == (3, 16) and (ir is None or (ir.width, ir.height, ir.channels, ir.bits) == (data.width, data.height, 1, 16))
            and (streaks is None or (streaks.width, streaks.height, streaks.channels, streaks.bits) == (data.width, 1, 3, 32))
            and whole(dpi, 50, 20000) and whole(number, 1, 9999) and isinstance(at, dict) and isinstance(notes.get("film"), dict)
            and all(whole(at.get(k), 0, 1 << 24) for k in ("first_line", "lines", "first_pixel", "pixels"))
            and at["first_line"] + at["lines"] <= data.height and at["first_pixel"] + at["pixels"] <= data.width
            and at["lines"] >= 8 and at["pixels"] >= 8):
        raise tiffpack.Refused(tiffpack.DAMAGED)
    return model, dpi, [at["first_line"], at["first_line"] + at["lines"], at["first_pixel"], at["first_pixel"] + at["pixels"]], number


def positive_number(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool) and 0 < v < 1e9


def _sound_frame(told) -> dict:
    """What a file says of its frame (OF_A_FRAME), less what is no such thing: the scan opens without it."""
    told = dict(told) if isinstance(told, dict) else {}
    if "passes" in told and not (isinstance(told["passes"], list) and all(map(positive_number, told["passes"]))):
        del told["passes"]
    if "exposure" in told and not positive_number(told["exposure"]):
        del told["exposure"]
    return told


def _sound_base(base) -> bool:
    """Whether the base of a film scanned by hand (joins.film_base) can be reckoned with; without one it is measured."""
    if base is None:
        return True
    return (isinstance(base, dict) and all(isinstance(base.get(k), list) and len(base[k]) == 3 and all(map(positive_number, base[k])) for k in ("low", "high"))
            and ("exposure" not in base or (positive_number(base["exposure"]) and base["exposure"] < 1e6)))


def _sweep(scans: Path) -> None:
    """Takes away what an unpacking left that the program did not live to end: a folder with the pass still COMING. One at work
    in this program is younger than an hour."""
    for part in scans.glob("*-frame-*.part"):
        try:
            if not part.is_symlink() and (part / COMING).is_file() and time.time() - (part / COMING).stat().st_mtime > 3600:
                shutil.rmtree(part, ignore_errors=True)
        except OSError:
            continue


def _place(scans: Path, scan, number: int) -> Path:
    """A free name in `scans` for frame `number` of the scan the file names: a file may name anything."""
    base = re.sub(r"[^\w-]+", "-", str(scan or ""))[:60].strip("-_") or "scan"
    name, k = f"{base}-frame-{number:02}", 1
    while (scans / (free := name if k == 1 else f"{name}-{k}")).exists() or (scans / f"{free}.part").exists():
        k += 1
    return scans / free


def _blocks(rows, height: int, width: int, channels: int, before: int, after: int, fill: int):
    """The rows of a picture as arrays of up to BLOCK lines, with `before` and `after` lines of `fill` around them."""
    shape = (width, channels) if channels > 1 else (width,)
    if before:
        yield np.full((before, *shape), fill, "<u2")
    for y in range(0, height, BLOCK):
        yield np.frombuffer(b"".join(next(rows) for _ in range(min(BLOCK, height - y))), "<u2").reshape(-1, *shape)
    if after:
        yield np.full((after, *shape), fill, "<u2")


def unpack(path: Path, scans: Path) -> Path:
    """A new scan folder in `scans` with the frame of the TIFF Pack `path`, whole or not at all. Never into the folder of an
    earlier opening of the same file: there may be work in it. tiffpack.Refused says what is wrong with a file."""
    path = Path(path)
    pack = tiffpack.read(path)
    notes, data = pack.notes, pack.inside.get("data")
    model, dpi, window, number = _sound(notes, pack.inside)
    ir, streaks, film = pack.inside.get("infrared"), pack.inside.get("streaks"), notes["film"]
    by_hand, lag = model.key in models.BY_HAND, frames.shift(dpi)
    bar, fill = (editor8200i.BAR, editor8200i.HOLDER) if by_hand else (0, 0)  # a shot lies between bars of holder there
    lines, late = bar + data.height + bar + max(lag), max(lag)
    size = lines * data.width * (8 if ir else 6)
    scans.mkdir(parents=True, exist_ok=True)
    _sweep(scans)
    if shutil.disk_usage(scans).free < size * 1.1:
        raise OSError(f"{size / 1e9:.1f} GB are needed in {scans}")
    kind = film.get("kind") if film.get("kind") in scanner.FILMS else "colour"
    window = [window[0] + bar, window[1] + bar, *window[2:]]
    of_frame = _sound_frame(notes.get("of_frame"))
    if not (positive_number(notes.get("exposure")) or notes.get("exposure") is None) or (by_hand and not _sound_base(film.get("base"))):
        raise tiffpack.Refused(tiffpack.DAMAGED)
    about = {"dpi": dpi, "exposure": notes.get("exposure"), "model": model.key, "mirror": bool(notes.get("mirror")), "film": kind, **filmname.said(film),
             "pack": {"file": path.name, "scan": str(notes.get("scan") or ""), "layout": tiffpack.LAYOUT, "grain_from": notes.get("grain_from")},
             **({"preview": True} if notes.get("preview") is True else {}),
             "frames": [{"number": number, "window": window, **{k: v for k, v in of_frame.items() if k in OF_A_FRAME}}]}
    if by_hand:  # "like": the exposure of the whole film stands, whatever this one frame would say (Scan._hand_numbers)
        about.update({"like": about["pack"]["scan"] or path.name}, **{k: film[k] for k in ("base", "base_density") if k in film})
    elif isinstance(film.get("numbers"), dict):
        about["numbers"] = {**film["numbers"], "positive": kind == "positive"}
    try:
        settings = chain.clean(notes.get("settings") if isinstance(notes.get("settings"), dict) else None)
    except (TypeError, ValueError):
        raise tiffpack.Refused(tiffpack.DAMAGED) from None
    told = notes.get("dust") if isinstance(notes.get("dust"), dict) else {}
    out = _place(scans, about["pack"]["scan"], number)
    part = out.with_name(out.name + ".part")
    part.mkdir()
    try:
        with open(part / COMING, "wb") as f:  # a folder with a pass.raw is a scan (projects.scan_list): this one is not yet
            held = np.full((late, data.width, 3), fill, "<u2")
            for block in _blocks(data.rows(), data.height, data.width, 3, bar, bar + late, fill):
                here = np.concatenate([held, block])  # the colours apart again, each `lag` lines later
                f.write(np.stack([here[late - s:len(here) - s, :, c] for c, s in enumerate(lag)], axis=-1).tobytes())
                held = here[len(here) - late:]
        if ir:
            with open(part / infrared.FILE, "wb") as f:
                for block in _blocks(ir.rows(), ir.height, ir.width, 1, bar, bar + late, fill):
                    f.write(block.tobytes())
        if streaks:
            np.save(part / STREAKS, np.frombuffer(b"".join(streaks.rows()), "<f4").reshape(-1, 3).astype(np.float32))
        atomic.write(part / "pass.json", json.dumps({"line_pixels": data.width, "dpi": dpi, "lines": lines}, indent=1))
        atomic.write(part / joins.CUT_FILE, json.dumps({"windows": [window]}))
        atomic.write(part / "scan.json", json.dumps(about, indent=1))
        atomic.write(part / "edit.json", json.dumps({"frames": {"1": settings}}, indent=1))
        atomic.write(part / "turns.json", json.dumps({"1": "hand"}, indent=1))  # as the file has it: not turned by itself again
        if record := _sound_marks(told.get("record"), bar, window):
            marks = scanfolder.dust(part)
            marks.mkdir(parents=True)
            atomic.write(marks / "marks.json", json.dumps({"frames": {"1": record}}, indent=1))
        (part / COMING).rename(part / "pass.raw")
        part.rename(out)
    except BaseException:
        shutil.rmtree(part, ignore_errors=True)  # only what was written here
        raise
    return out


def _sound_marks(record, by: int, window: list) -> dict | None:
    """The record of dust marks of a file, for the frame in `window` of the pass made of it; None when there is none, it is of
    another cut or it is not what dust.Marks keeps."""
    try:
        out = _moved(record, by)
        number = lambda v: isinstance(v, (int, float)) and not isinstance(v, bool) and abs(v) < 1e7  # noqa: E731
        point = lambda p, many: isinstance(p, list) and len(p) == many and all(map(number, p))  # noqa: E731
        whole = all(m["kind"] in dust.KINDS and number(m["r"]) and m["points"] and all(point(p, 2) for p in m["points"]) for m in out.get("marks", []))
        whole = whole and all(point(b, 4) for b in [*out.get("checked", []), *(v["box"] for v in out.get("review", [])), *out.get("searched", [])])
        return out if whole and out["window"] == window and point(out["size"], 2) and out["rotation"] in (0, 90, 180, 270) else None
    except (KeyError, TypeError, AttributeError, IndexError, ValueError):
        return None
