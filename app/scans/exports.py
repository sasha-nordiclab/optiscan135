"""The exports of a scan open in the editor: the frames at full size in each format, one export at a time, how far it is,
and the preview of what it will write. Exports is that part of a Scan (app/scans/openscan.py).
"""

from __future__ import annotations

import io
import json
import time
from pathlib import Path

import numpy as np
from PIL import Image

from app.scanning import filmname
from app.scans import dust, pack
from app.system import scanfolder
from optiscan.core import dng
from optiscan.picture import chain, colour, develop, negative

PREVIEW = 720  # the longest side of the export preview
_running: list = []  # the folders of the scans whose frames are being exported now: the scan may not be the one open any more
_at_work: list = []  # those scans themselves (at_work)
# OptiSave: a TIFF no larger than the detail of its frame needs. The frame's own sharpness (optiscan/picture/sharpness.py)
# says up to which pitch the scanner gave detail; the file keeps that with a margin and no less than a share of the size.
OPTISAVE_MARGIN = 1.15  # pixels per inch written for each one the sharper axis of the frame holds
OPTISAVE_LEAST = 0.25  # never smaller than this share of the full size
OPTISAVE_WORTH = 0.9  # a reduction to more than this is not made: it saves little and resamples the picture


_answer: dict = {}  # what the last export of several formats answered, under the word its request came with (answer)


def keep_answer(word, out: dict) -> None:
    """Keeps the answer of an export for the page that asked for it with `word`: a window gives a request up when no
    answer has come for a minute (WKWebView), and an export to a slow disk or with dust repairs takes longer. The
    files are written all the same; without this the page could not say so (issue 51)."""
    _answer.clear()
    if isinstance(word, str) and word:
        _answer[word] = out


def answer(word) -> dict | None:
    """The answer kept for `word`, None when there is none (yet)."""
    return _answer.get(word)


def exporting(folder: Path | None = None) -> bool:
    """Whether frames are being exported, of the scan in `folder` or of any."""
    return folder in _running if folder is not None else bool(_running)


def at_work(scan):
    """The scan whose export the page asks about or stops: `scan`, the open one, unless only another is being exported
    (the scanner's new scan was taken meanwhile)."""
    at = list(_at_work)
    return at[0] if at and scan not in at else scan


def export_options(source: dict) -> dict:
    """The options of an export or of its preview, from a JSON body or a query (strings): format, border, fit, margin,
    margin_colour, optisave, and for a DNG "holds": the "developed" picture or the "scan" as it is, None: the scan
    (Exports.dng_holds). With the defaults of an export that asks for nothing. ValueError says what is wrong."""
    fmt, border = source.get("format", "tiff"), source.get("border", "white")
    fit, colour_ = source.get("fit"), source.get("margin_colour", "white")
    if fmt not in tuple(EXPORT_FOLDERS) or border not in ("white", "black", "crop"):
        raise ValueError(f"format: {', '.join(EXPORT_FOLDERS)}; border: white, black or crop")
    if fit in ("", None):
        fit = None
    elif fit not in ("crop", "pad", "none"):
        raise ValueError("fit: crop, pad or none")
    holds = source.get("holds") or None
    if holds not in (None, "developed", "scan"):
        raise ValueError("holds: developed or scan")
    if colour_ not in ("white", "black"):
        raise ValueError("margin_colour: white or black")
    try:
        margin = source.get("margin", 0)
        margin = 0.0 if margin in ("", None) else float(margin)
        if isinstance(source.get("margin"), bool) or not 0 <= margin <= 20:
            raise ValueError
    except (TypeError, ValueError):
        raise ValueError("margin: a number from 0 to 20 (percent of the picture's shorter side)") from None
    optisave = source.get("optisave") in (True, "1", "true") and fmt in ("tiff", "tiff-prophoto")
    return {"format": fmt, "border": border, "fit": fit, "margin": margin, "margin_colour": colour_, "optisave": optisave, "holds": holds if fmt == "dng" else None}


# The folder of each format of the export beside a scan, in <scan dir>/Export/: two formats never write over each other.
EXPORT_FOLDERS = {"tiff-prophoto": "tiff-prophoto", "tiff": "tiff-srgb", "jpeg": "jpeg", "instagram": "instagram", "dng": "dng", "tiff-pack": "tiff-pack"}
EXPORT_EXT = {"tiff-prophoto": "tif", "tiff": "tif", "dng": "dng", "tiff-pack": "tiffpack.tif"}  # the others: jpg
# The bar of an export inside one frame (Scan.export_many, export_progress): up to where the rows of its develop fill it
# (the rest is the writing of its files), the same when its dust repair is still to be made, and where that repair ends.
EXPORT_ROWS, EXPORT_ROWS_MENDING, EXPORT_MENDED = 0.9, 0.1, 0.95


class Stopped(dust.Stopped):
    """The person stopped the export (Exports.stop_export). For the dust repair it is its own Stop: the pieces filled so far are kept."""


class Exports:
    export_stop = False  # Stop was pressed: the running export ends at its next step
    export_stopped = False  # the last export was ended that way

    def stop_export(self) -> bool:
        """Ends the running export at its next step (a block of rows, a piece of the dust repair, a file). The files
        of the frames already written stay; what was begun of the frame in work is taken away. False when none runs."""
        running = self.export_lock.locked()
        if running:
            self.export_stop = True
        return running

    def dng_holds(self, asked: str | None) -> str:
        """What a DNG holds when nothing is said: the scan."""
        return asked or "scan"

    @staticmethod
    def unused(path: Path) -> Path:
        """`path`, or with "-v2", "-v3"... before its ending when such a file is there: an export never writes over the one before."""
        k, free = 1, path
        while free.exists():
            k += 1
            free = path.with_name(f"{path.stem}-v{k}{path.suffix}")
        return free

    def optisave(self, n: int) -> dict:
        """How large OptiSave writes frame n: {"scale" (1: at full size), "dpi" (of the file), "detail_dpi" (what the
        sharper axis of the frame holds, None when not measured), "why"}. A frame whose sharpness could not be measured,
        or whose detail reaches the pixel pitch, stays at full size."""
        s = self.sharpness(n)
        pitch = s.get("nominal_dpi") or self.dpi
        found = [s[a]["detail_dpi"] for a in ("across", "along") if s.get(a, {}).get("status") == "cutoff" and s[a].get("detail_dpi")]
        full = any(s.get(a, {}).get("status") == "full" for a in ("across", "along"))
        if full or len(found) < 2:  # one axis without a cut-off: nothing says the frame holds less there
            return {"scale": 1.0, "dpi": pitch, "detail_dpi": None, "why": "detail up to the pixel pitch" if full else "sharpness not measured"}
        detail_dpi = max(found)
        scale = max(OPTISAVE_LEAST, min(1.0, OPTISAVE_MARGIN * detail_dpi / pitch))
        if scale > OPTISAVE_WORTH:
            return {"scale": 1.0, "dpi": pitch, "detail_dpi": detail_dpi, "why": "the frame needs nearly the full size"}
        return {"scale": round(scale, 3), "dpi": round(pitch * scale), "detail_dpi": detail_dpi, "why": f"detail up to {detail_dpi} dpi"}

    def final_size(self, n: int, rotation: int) -> tuple[int, int]:
        """(width, height) of frame n as exported."""
        rows, cols = develop.frame_size(self.windows[n - 1], self.dpi, self.width)
        return (cols, rows) if rotation % 180 == 0 else (rows, cols)

    def export(self, numbers: list[int], fmt: str = "tiff", border: str = "white", into: Path | None = None,
               fit: str | None = None, margin: float = 0, margin_colour: str = "white", optisave: bool = False, holds: str | None = None) -> list[str] | None:
        # "tiff": 16 bit, tagged sRGB; "tiff-prophoto": 16 bit, ProPhoto RGB (same colours, converted last)
        """Writes the frames at full size, with the numbers of the strip and the saved settings, into a folder of
        its own for each format in <scan dir>/Export/ (EXPORT_FOLDERS): fmt "tiff" (16 bit), "tiff-pack" (app/scans/pack.py), "jpeg" (quality 95,
        sRGB), "instagram" (see develop.instagram_image, which `border`, `fit`, `margin` and `margin_colour` are for). `into`: a folder the person chose instead of <scan dir>/Export; the names there
        begin with the name of the scan, so that the frames of two films do not take each other's place. The files
        are named relative to the scan's folder when they are in it, else by their whole path. One export at a time:
        None when another is running. One format of export_many."""
        done = self.export_many(numbers, [{"format": fmt, "border": border, "into": into, "fit": fit, "margin": margin,
                                           "margin_colour": margin_colour, "optisave": optisave, "holds": holds}])
        if done is None:
            return None
        if "note" in done[0]:
            self.export_note = done[0]["note"]
        return done[0]["files"]

    def export_many(self, numbers: list[int], targets: list[dict]) -> list[dict] | None:
        """The frames in every target at once: a target is the options of one format ({"format", "border", "fit",
        "margin", "margin_colour", "optisave", "holds"} as export_options gives them, and "into", see `export`). Each frame is
        developed once for all the formats of one colour space (sRGB TIFF, JPEG and Instagram are one 16-bit frame
        written three ways), and for the two spaces together the frame is rendered once and burned twice: the files
        are those of one export per format, byte for byte. The dust repair is laid in once per space, before any
        file of it is written. Returns for each target {"format", "files", and "note", "optisave" when there is
        something to say}; None when another export is running. export_state follows the rows of the frame. An export
        that was stopped (stop_export) returns what it had written, and export_stopped says so."""
        if not self.export_lock.acquire(blocking=False):
            return None
        _running.append(self.dir)
        self.export_stop = self.export_stopped = False
        _at_work.append(self)
        begun = []  # the files of the frame in work
        try:
            from optiscan.core import tiff

            self.export_dust = {"repaired": [], "unrepaired": []}
            self.export_saved = []  # OptiSave: per frame written smaller, its label, share of the full size and pixels
            self.export_started, self.export_ends = time.time(), []
            self.export_state = {"running": True, "format": targets[0]["format"], "formats": [t["format"] for t in targets], "frame": "", "at": 1,
                                 "of": len(numbers), "what": "measuring", "done": 0, "total": 0, "share": 0.0, "file": "", "started": self.export_started}
            jobs, taken = [], set()
            for t in targets:
                fmt, into = t["format"], t.get("into")
                tif = fmt in ("tiff", "tiff-prophoto")
                ext = EXPORT_EXT.get(fmt, "jpg")
                folder = into if into is not None else scanfolder.export(self.dir) / EXPORT_FOLDERS[fmt]
                if into is not None and fmt in ("instagram", "tiff-prophoto"):  # their files are called as those of JPEG and of TIFF sRGB: always here, whatever goes out with them
                    folder = into / EXPORT_FOLDERS[fmt]
                k, first = 1, folder
                while (folder, ext) in taken:  # one format twice, with other options
                    k += 1
                    folder = into / f"{EXPORT_FOLDERS[fmt]}-{k}" if into is not None else first.with_name(f"{first.name}-{k}")  # in the folder chosen, never beside it
                taken.add((folder, ext))
                job = {"format": fmt, "options": t, "space": ("prophoto" if self.dng_holds(t.get("holds")) == "developed" else None) if fmt == "dng" else "prophoto" if fmt == "tiff-prophoto" else "srgb",  # None: not developed
                       "folder": folder,
                       "stem": f"{self.dir.name}-frame" if into is not None else "frame", "ext": ext,
                       "sizes": {n: self.optisave(n) for n in numbers if not self.export_stop} if t.get("optisave") and tif else {},  # measured before the pass is held
                       "out": {"format": fmt, "files": []}}
                if t.get("optisave") and tif:
                    job["out"]["optisave"] = []
                if fmt == "tiff" and develop.tiff_profile("srgb") is None:
                    job["out"]["note"] = "Pillow is missing: the sRGB TIFF is written untagged"
                job["folder"].mkdir(parents=True, exist_ok=True)
                jobs.append(job)
            raw, dev = [j for j in jobs if not j["space"]], [j for j in jobs if j["space"]]
            spaces = [sp for sp in ("srgb", "prophoto") if any(j["space"] == sp for j in dev)]  # sRGB first: the dust repair is made on it

            def go_on():
                if self.export_stop:
                    raise Stopped

            def say(**now):  # only this thread writes the state while the export runs, and always as one new dict
                go_on()
                self.export_state = {**self.export_state, **now}

            def rows(lo, hi):  # develop's progress(done, in all) as the share lo..hi of the frame; the bar never goes back
                return lambda done, total: say(what="developing", done=done, total=total,
                                               share=max(self.export_state["share"], lo + (hi - lo) * done / max(1, total)))

            def work(samples, data):
                pitch, film = develop.pitch_dpi(self.dpi, data.shape[1]), filmname.words(self.film_named)
                for i, n in enumerate(numbers, 1):
                    go_on()
                    own = self.settings(n)  # read once: an edit made while the frame is written does not part the picture from its key
                    s = self.look(own, n)
                    label = self.labels[n - 1] if n <= len(self.labels) else n  # the number on the film
                    window = self.windows[n - 1]
                    path = {id(j): self.unused(j["folder"] / f"{j['stem']}-{label}.{j['ext']}") for j in jobs}
                    begun[:] = path.values()

                    def done(job, p):
                        job["out"]["files"].append(str(p.relative_to(self.dir)) if p.is_relative_to(self.dir) else str(p))

                    def put(job, words):  # one file of the developed frame (16 bit, turned, the dust repair in it)
                        fmt, p = job["format"], path[id(job)]
                        mended = self.export_state["what"] == "dust" and self.export_state["total"]  # a repair was just made: its share stays
                        say(what="writing", format=fmt, file=p.name, done=0, total=0, share=EXPORT_MENDED if mended else self.export_state["share"])
                        if job["ext"] == "tif":  # as develop.export_frame writes it
                            scale = job["sizes"].get(n, {}).get("scale", 1.0)
                            out = develop.reduced(words, scale) if scale < 1 else words
                            height, width = out.shape[:2]
                            tiff.write(p, width, height, (np.ascontiguousarray(row).tobytes() for row in out),
                                       max(1, round(pitch * min(1.0, scale))), None, develop.tiff_profile(job["space"]), tiff.made_by(self.scanner_name(), film))
                            saved(job, scale, (width, height))
                        elif fmt == "dng":
                            light = colour.prophoto_light()
                            self._dng_file(p, (light[row] for row in words), words.shape, n, s, label, pitch, True)
                        elif fmt == "tiff-pack":  # the scanner's data go in with the picture, so that the work can be redone from the file
                            pack.write(self, data, n, own, s, p, words, go_on)
                        elif fmt == "jpeg":
                            develop.save_jpeg(develop.to_8bit(words), p, 95, pitch, self.scanner_name(), film)
                        else:
                            o = job["options"]
                            develop.save_jpeg(develop.instagram_image(words, o.get("border", "white"), o.get("fit"), o.get("margin", 0), o.get("margin_colour", "white")), p, 92, scanner=self.scanner_name(), film=film)
                        done(job, p)

                    def saved(job, scale, size):
                        if scale < 1:
                            entry = {"frame": label, "scale": scale, "size": list(size), "dpi": job["sizes"][n]["dpi"]}
                            job["out"]["optisave"].append(entry)
                            self.export_saved.append(entry)

                    lead = (dev or raw)[0]
                    self.export_state = {"running": True, "format": lead["format"], "formats": [j["format"] for j in jobs], "frame": label, "at": i,
                                         "of": len(numbers), "what": "developing", "done": 0, "total": 0, "share": 0.0,
                                         "file": path[id(lead)].name, "started": self.export_started}
                    for job in raw:  # the scanner's samples as they are: nothing developed, no dust repair, no grain
                        go_on()
                        self._dng(data, n, s, label, path[id(job)])
                        done(job, path[id(job)])
                    if dev:
                        grain = self.grain_level(n, s) if self.needs_grain(s) else None
                        touch = {sp: self._dust(n, s, grain, label, sp, data) for sp in spaces}
                        # the rows fill the bar of the frame up to here; a repair still to be made takes far longer than they do
                        top = EXPORT_ROWS_MENDING if touch[spaces[0]] and self._to_mend(n, s) else EXPORT_ROWS
                        args = (data, window, self.dpi, self.mirror, self.gains, self.numbers, n, s)
                    if len(dev) == 1 and dev[0]["ext"] == "tif":  # one TIFF: written from the blocks, the frame held once
                        job, sp = dev[0], spaces[0]
                        scale = job["sizes"].get(n, {}).get("scale", 1.0)
                        size = develop.export_frame(*args, path[id(job)], grain=grain, space=sp, touch=touch[sp], scale=scale, progress=rows(0.0, top), scanner=self.scanner_name(), film=film)
                        saved(job, scale, size)
                        done(job, path[id(job)])
                    elif len(spaces) == 1:  # one frame for every format of the space
                        sp = spaces[0]
                        words = develop.developed(*args, grain, space=sp, progress=rows(0.0, top))
                        if touch[sp]:  # at 16 bit, before the picture is made smaller or rounded
                            touch[sp](words)
                        for job in dev:
                            put(job, words)
                    elif dev:  # both spaces: the burn is all that differs, so the frame is rendered once (in float) and burned twice
                        v = develop.render_float(data, window, self.dpi, self.gains, self.numbers, n, s, None, grain, progress=rows(0.0, top / 2))
                        for k, sp in enumerate(spaces):
                            words = develop.burn_rows(v, sp, True, progress=rows(top * (2 + k) / 4, top * (3 + k) / 4))
                            if sp == spaces[-1]:
                                del v
                            words = np.ascontiguousarray(develop.orient(words, self.mirror, s["rotation"]))
                            if touch[sp]:
                                touch[sp](words)
                            for job in dev:
                                if job["space"] == sp:
                                    put(job, words)
                            del words
                    self.export_ends.append(time.time())
                    self.exported(n, own, bool(dev))

            try:
                self.with_pass(work)
            except Stopped:
                self.export_stopped = True
                written = {self.dir / f for j in jobs for f in j["out"]["files"]}
                mended = {self.dir / f for j in jobs if j["space"] for f in j["out"]["files"]}  # the scan as it is has no repair in it
                for p in begun:  # a file of the frame in work that is whole is kept
                    if p not in written:
                        p.unlink(missing_ok=True)
                if mended.isdisjoint(begun):  # repaired, but in no file
                    self.export_dust["repaired"] = [n for n in self.export_dust["repaired"] if n != self.export_state["frame"]]
            for kind, said in self.export_dust.items():  # once for a frame, whatever the number of its spaces
                first = {}
                for e in said:
                    first.setdefault(e["frame"] if isinstance(e, dict) else e, e)
                self.export_dust[kind] = list(first.values())
            return [j["out"] for j in jobs]
        finally:
            self.export_state = {"running": False}
            _running.remove(self.dir)
            _at_work.remove(self)
            self.export_lock.release()
            self.let_go()  # the frames are written: only the one Edit shows stays in memory
            dust.lama_done()

    def _to_mend(self, n: int, s: dict) -> bool:
        """Whether the dust repair of frame n is still to be made (no patch kept for the frame as it is now)."""
        try:
            return dust.marks_of(self).kept_patch(n, s) is None
        except Exception:
            return True

    def _dng(self, data, n: int, s: dict, label, path: Path) -> None:
        """Frame n as a DNG that holds the scan (optiscan/core/dng.py): the samples of the pass inside the frame's window, linear and a negative
        still (streaks taken out as in every picture of the frame, turned and mirrored as the export puts it), a small
        positive as the file's preview, and inside the file what the editor needs to develop it the same way again:
        the settings of the frame and the numbers of the film."""
        x0, x1, y0, y1 = self.windows[n - 1]
        picture = negative.window(data, x0, x1, y0, y1, self.dpi, False, self.gains)
        words = np.ascontiguousarray(develop.orient(np.clip(np.round(picture), 0, 65535).astype("<u2"), self.mirror, s["rotation"]))
        self._dng_file(path, words, words.shape, n, s, label, develop.pitch_dpi(self.dpi, data.shape[1]), False)

    def _dng_file(self, path: Path, rows, shape, n: int, s: dict, label, pitch: int, developed: bool) -> None:
        """The file itself. `rows`: 16-bit rows as they are to be seen: the samples of the scan, or `developed` the finished picture
        (detail work and dust repair in it) in linear ProPhoto RGB."""
        with Image.open(io.BytesIO(self.preview(n, "jpeg", size=1024)[0])) as small:
            small = small.convert("RGB")
            preview = (*small.size, small.tobytes())
        notes = json.dumps({"program": "NordicLab OptiScan 135", "notes": 1, "scan": self.dir.name, "frame": label,
                            "picture": "developed, linear ProPhoto RGB" if developed else "the scanner's samples, linear: a positive film as scanned" if self.positive else "the scanner's samples, linear: a negative as scanned, not developed",
                            "dpi": pitch, "mirror": bool(self.mirror), "settings": s, "film": self.numbers, **self.film_named},
                           default=lambda v: v.tolist() if hasattr(v, "tolist") else str(v))
        height, width = shape[:2]
        dng.write(path, width, height, (np.ascontiguousarray(row).tobytes() for row in rows), pitch, preview, notes,
                  self.scanner_name(), film=filmname.words(self.film_named), developed=developed)

    def scanner_name(self) -> str:
        """The scanner a file names as the one that made it: an 8200i Ai and an SE answer alike."""
        return self.model.name.removesuffix(" Ai")

    def export_progress(self) -> dict:
        """export_state for the page, with the time: "started" (epoch s), "elapsed", "file" (being written), "part"
        (0..1 of the whole export: the frames written and the share of the one in work, which follows its rows) and
        "eta" (seconds left: the frame in work by its own pace from its first rows on, the frames after it by the
        mean time of those already written, else by that pace too; None until there is either)."""
        state = dict(self.export_state)
        if not state.get("running"):
            return state
        now, ends = time.time(), list(self.export_ends)
        ends = ends[: max(0, state["at"] - 1)]  # the state was read first: a frame ended since is still the one in work here
        done, total = state.get("done") or 0, state.get("total") or 0
        share = min(1.0, max(0.0, state.pop("share", 0.0)))
        if state.get("what") == "dust" and total:  # the repair fills what the rows left of the frame's bar
            share += (EXPORT_MENDED - share) * done / total
        state["part"] = round(min(1.0, (state["at"] - 1 + share) / max(1, state["of"])), 4)
        state["elapsed"] = round(now - state["started"], 1)
        spent = now - (ends[-1] if ends else state["started"])  # in the frame in work
        left = state["of"] - len(ends) - 1  # frames after it
        mean = (ends[-1] - state["started"]) / len(ends) if ends else None
        state["eta"] = None
        if state.get("what") == "dust":  # a repair takes far longer than a frame: its own progress says what is left of it
            state["eta"] = round(spent * (total - done) / done + (mean * left if ends else 0.0), 1) if done else None
        elif share > 0:
            whole = spent / share  # this frame from start to end, at its pace so far
            state["eta"] = round(whole - spent + (mean if ends else whole) * left, 1)
        elif ends:
            state["eta"] = round(max(0.0, mean * (left + 1) - spent), 1)
        return state

    def preview(self, n: int, fmt: str, border: str = "white", fit: str | None = None, margin: float = 0, margin_colour: str = "white",
                size: int = PREVIEW) -> tuple[bytes, str | None]:
        """What the export would write for frame n, as a JPEG whose longest side is at most `size` pixels (0: the frame at
        its full size, which takes seconds), made from a reduced render (never the full develop: no detail settings); the
        other formats give the reduced frame as is. The kept patch of the
        dust repair is put in when there is one for the frame as it is now, and never made here. Returns the JPEG and
        what is known of the dust: "repaired", "marks" (marked, no current patch) or None."""
        d = self.density[n]
        s = self.look(self.settings(n), n)
        rgb = chain.to_bytes(self.render(n, self.smaller(d, max(1, -(-max(d.shape[:2]) // size)) if size else 1)))
        rgb = np.ascontiguousarray(np.rot90(rgb, -s["rotation"] // 90))
        state = None
        marks = dust.marks_of(self)
        if marks.marked(n):
            state = "marks"
            p = marks.kept_patch(n, s)
            if p is not None:
                W, H = self.final_size(n, s["rotation"])
                h, w = rgb.shape[:2]
                rgb[p["rows"].astype(np.int64) * h // H, p["cols"].astype(np.int64) * w // W] = np.round(p["words"] / 257.0).astype(np.uint8)
                state = "repaired"
        if fmt == "instagram":
            out = develop.instagram_image(rgb.astype(np.uint16) * 257, border, fit, margin, margin_colour)
            h, w = out.shape[:2]
            if size and max(h, w) > size:
                f = size / max(h, w)
                out = np.asarray(Image.fromarray(out).resize((max(1, round(w * f)), max(1, round(h * f))), Image.LANCZOS))
            rgb = out
        return develop.page_picture(rgb, quality=88), state

    def _dust(self, n: int, s: dict, grain, label, space: str, data):
        """What puts the dust repair (app/scans/dust.py) into the developed frame n just before it is written:
        touch(words) for develop.export_frame; None when nothing is marked in the frame, and then nothing of the
        repair is loaded. The repair is made once for a frame, its marks and its settings (the Dust page's Repair
        counts) and laid into every format. Where it cannot be made (no model, the frame cut anew since it was
        marked) the frame is written without it, and export_dust says why."""
        try:
            marks = dust.marks_of(self)
            if not marks.marked(n):
                return None
        except Exception as e:
            self.export_dust["unrepaired"].append({"frame": label, "why": str(e) or type(e).__name__})
            return None

        def go_on():
            if self.export_stop:
                raise Stopped

        def progress(done, total):
            go_on()
            self.export_state = {**self.export_state, "what": "dust", "done": done, "total": total}

        def touch(words):
            # the repair works on sRGB: for a ProPhoto file on the sRGB twin of the frame, made only when there is no patch yet
            frame = (lambda: words) if space != "prophoto" else (lambda: develop.developed(
                data, self.windows[n - 1], self.dpi, self.mirror, self.gains, self.numbers, n, s, grain))
            try:
                if marks.mend(n, s, words, space, frame, progress, waiting=go_on):
                    self.export_dust["repaired"].append(label)
            except Stopped:
                raise
            except Exception as e:  # whatever goes wrong here, the file is written all the same
                self.export_dust["unrepaired"].append({"frame": label, "why": str(e) or type(e).__name__})

        return touch
