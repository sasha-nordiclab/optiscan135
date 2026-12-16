"""The OpticFilm 8300i tried by its owner: every function of the editor run on the live scanner, with a report to send back.

    .venv/bin/python tools/live8300i.py              the scanner on USB, about 15 minutes
    .venv/bin/python tools/live8300i.py --full       also 1800, 2400 and 7200 dpi
    .venv/bin/python tools/live8300i.py --simulate   pyopticfilm's simulated scanner, no hardware

It starts the editor's own server (app/server.py) with a scans folder of its own and asks it for what the page asks for:
the same HTTP requests as the buttons Connect, Scan frame, Stop, New strip and Export. Nothing is sent to the scanner from
here, only through the program that is being tried. The person is needed to put film in, to push the holder on once, and
to answer a few yes or no questions.

Each step ends as passed, failed, skipped or "look": measured, for a person to judge. The first error the scanner itself
gives, or an unusual noise the person reports, ends the part that moves the carriage: nothing is tried again over it.

The report is a folder and a zip of it in --out (default: the home folder): report.md, report.json, the server's log, and
a small picture of each frame unless --no-pictures. Nothing is sent anywhere. The home folder's path is cut out of the
texts, and no serial number is read.

What the steps find: docs/opticfilm-8300i-test.md.
"""

from __future__ import annotations

import argparse
import http.client
import json
import os
import platform
import shutil
import signal
import socket
import subprocess
import sys
import time
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import numpy as np  # noqa: E402

from optiscan import __version__, detect, frames, of8300i  # noqa: E402

PASSED, FAILED, SKIPPED, LOOK = "passed", "failed", "skipped", "look"
FREE_GB, FREE_GB_FULL = 5, 15
CLIPPED_MOST = 0.02  # share of a frame's samples at full scale
LEVEL_LEAST = 1500  # the 99th percentile of every colour: below it the lamp was off or the light path shut
SPREAD_LEAST = 100  # between the 1st and the 99th percentile: below it the frame is one flat tone
SAME_LEAST = 0.95  # correlation of two scans of one frame, the second moved onto the first
SHIFT_MOST = 6  # pixels at 1200 dpi that the second may lie off


class Failed(Exception):
    """A step's check did not hold."""


class ScannerError(Failed):
    """The scanner, or the program that drives it, gave an error: no more motion."""


# ---- measures of a frame ----

def samples(folder: Path, number: int) -> np.ndarray:
    """Frame `number` of the strip as rows x columns x 3 words, as it lies in pass.raw (the colours not yet aligned)."""
    raw = folder / "pass.raw"
    doc, width = frames.declared(raw), frames.pass_width(raw)
    if doc is None or number > len(doc["windows"]):
        raise Failed(f"frame {number} is not in {folder.name}")
    x0, x1, y0, y1 = doc["windows"][number - 1]
    data = np.memmap(raw, dtype="<u2", mode="r").reshape(-1, width, 3)
    return np.array(data[x0:x1, y0:y1:of8300i.repeat(doc["dpi"])])


def levels(rgb: np.ndarray) -> dict:
    flat = rgb[::4, ::4].reshape(-1, 3)
    low, middle, high = np.percentile(flat, (1, 50, 99), axis=0)
    return {"size": [rgb.shape[1], rgb.shape[0]], "p1": low.round().tolist(), "median": middle.round().tolist(),
            "p99": high.round().tolist(), "clipped": [round(float(v), 5) for v in (flat >= 65500).mean(axis=0)]}


def check_levels(m: dict, light: bool = True) -> None:
    """Failed when a colour is dark, flat or cut off. `light` False: how bright it is does not matter (the simulated
    scanner's made-up picture)."""
    for colour, low, high, clipped in zip(("red", "green", "blue"), m["p1"], m["p99"], m["clipped"]):
        if light and high < LEVEL_LEAST:
            raise Failed(f"{colour} is almost black (99 % of it below {high:.0f} of 65535): no light reached the sensor")
        if high - low < SPREAD_LEAST:
            raise Failed(f"{colour} is one flat tone ({low:.0f} to {high:.0f}): no picture in the frame")
        if clipped > CLIPPED_MOST:
            raise Failed(f"{colour} is cut off at full scale in {100 * clipped:.1f} % of the frame")


def alike(a: np.ndarray, b: np.ndarray) -> dict:
    """How b lies on a (the green of two scans of one size): the shift in pixels, the correlation after it, and the
    ratio of the levels."""
    a, b = a[..., 1].astype(np.float64), b[..., 1].astype(np.float64)
    h, w = min(a.shape[0], b.shape[0]), min(a.shape[1], b.shape[1])
    a, b = a[:h, :w], b[:h, :w]
    ratio = float(np.median(b) / max(1.0, np.median(a)))
    window = np.hanning(h)[:, None] * np.hanning(w)[None]
    fa, fb = (np.fft.rfft2((p - p.mean()) * window) for p in (a, b))
    peak = np.fft.irfft2(fa * np.conj(fb), s=(h, w))
    dy, dx = np.unravel_index(int(np.argmax(peak)), peak.shape)
    dy, dx = int(dy - h if dy > h // 2 else dy), int(dx - w if dx > w // 2 else dx)
    moved = np.roll(b, (dy, dx), axis=(0, 1))
    my, mx = abs(dy) + 2, abs(dx) + 2
    if 2 * my >= h or 2 * mx >= w:
        return {"shift": [dx, dy], "correlation": 0.0, "level_ratio": round(ratio, 4)}
    p, q = a[my:-my, mx:-mx].ravel(), moved[my:-my, mx:-mx].ravel()
    same = float(np.corrcoef(p, q)[0, 1]) if p.std() and q.std() else 0.0
    return {"shift": [dx, dy], "correlation": round(same, 4), "level_ratio": round(ratio, 4)}


def noise(rgb: np.ndarray) -> list:
    """The noise of each colour in its flattest parts: the spread of differences of neighbours along a line, over tiles."""
    d = np.diff(rgb.astype(np.float32), axis=1) / np.sqrt(2)
    h, w = d.shape[0] // 32 * 32, d.shape[1] // 32 * 32
    tiles = d[:h, :w].reshape(h // 32, 32, w // 32, 32, 3).std(axis=(1, 3)).reshape(-1, 3)
    return np.percentile(tiles, 10, axis=0).round(1).tolist()


# ---- the editor's server ----

class Editor:
    """app/server.py in a process of its own, asked as the page asks it."""

    def __init__(self, scans: Path, log: Path, simulate: bool):
        self.scans, self.log, self.simulate = scans, log, simulate
        self.process = self.port = self.file = None

    def start(self) -> None:
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.file = self.log.open("a")
        command = [sys.executable, str(ROOT / "app" / "server.py"), "--port", str(self.port), "--scans", str(self.scans)]
        self.process = subprocess.Popen(command + (["--simulate-8300i"] if self.simulate else []), stdout=self.file,
                                        stderr=subprocess.STDOUT, cwd=ROOT, start_new_session=True)  # a Ctrl-C here is not the server's
        end = time.monotonic() + 60
        while time.monotonic() < end:
            if self.process.poll() is not None:
                raise Failed(f"the editor did not start (exit code {self.process.returncode}): see server.log")
            try:
                self.ask("GET", "/api/scanner")
                return
            except OSError:
                time.sleep(0.2)
        raise Failed("the editor did not answer within a minute")

    def ask(self, method: str, path: str, body=None, timeout: float = 60):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        try:
            c.request(method, path, None if body is None else json.dumps(body), {"Host": f"127.0.0.1:{self.port}"})
            r = c.getresponse()
            data = r.read()
            return r.status, json.loads(data) if "json" in (r.getheader("Content-Type") or "") else data
        finally:
            c.close()

    def state(self) -> dict:
        return self.ask("GET", "/api/scanner")[1]

    def idle(self, seconds: float, what: str) -> dict:
        end = time.monotonic() + seconds
        shown = None
        while time.monotonic() < end:
            s = self.state()
            if not s["busy"]:
                if shown is not None:
                    print()
                return s
            p = s.get("pass") or {}
            if s["busy"] == "scan" and p.get("total"):
                share = 100 * p.get("got", 0) // p["total"]
                if share != shown and sys.stdout.isatty():
                    print(f"\r    {share:3d} %", end="", flush=True)
                shown = share
            time.sleep(0.3)
        self.ask("POST", "/api/scanner/cancel", {})
        raise ScannerError(f"{what} was not done after {seconds / 60:.0f} minutes; it was stopped")

    def stop(self) -> int | None:
        """Closed the way Ctrl-C closes it: the server switches the lamp off and lets the scanner go. Its exit code. SIGTERM,
        since a process started in the background of a shell does not hear SIGINT."""
        if self.process is None:
            return None
        code = self.process.poll()
        if code is None:
            self.process.send_signal(signal.SIGTERM)
            try:
                code = self.process.wait(120)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        self.process = None
        self.file.close()
        return code


# ---- the run ----

class Run:
    prefix, what = "optiscan-8300i", "test"  # the report's file name and heading; tools/collect8300i.py has its own

    def __init__(self, args):
        self.args = args
        self.name = time.strftime(f"{self.prefix}-%Y%m%d-%H%M%S")
        self.out = args.out / self.name
        self.scans = self.out / "scans"
        self.scans.mkdir(parents=True)
        self.editor = Editor(self.scans, self.out / "server.log", args.simulate)
        self.steps, self.stopped, self.pictures = [], "", 0

    # -- talking to the person
    def wait(self, text: str) -> None:
        print(f"\n{text}")
        if not self.args.yes:
            input("Press Return when done (Ctrl-C ends the test). ")

    def question(self, text: str) -> bool | None:
        """True, False, or None when nobody answers (--yes)."""
        if self.args.yes:
            return None
        while True:
            answer = input(f"{text} [y/n] ").strip().lower()
            if answer in ("y", "yes", "n", "no"):
                return answer.startswith("y")

    # -- steps
    def step(self, title: str, fn, moves: bool = True) -> bool:
        """Runs one step and notes how it ended. A step that moves the carriage is skipped once the scanner gave an error."""
        if moves and self.stopped:
            self.steps.append({"step": title, "result": SKIPPED, "note": self.stopped})
            print(f"  skipped  {title}")
            return False
        print(f"  ...      {title}", flush=True)
        start, entry = time.monotonic(), {"step": title}
        try:
            found = fn() or {}
            entry["result"] = found.pop("result", PASSED)
            entry.update(found)
        except Failed as e:
            entry.update(result=FAILED, note=str(e))
            if isinstance(e, ScannerError):
                self.stopped = f"not tried after the scanner's error in \"{title}\""
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as e:
            entry.update(result=FAILED, note=f"{type(e).__name__}: {e}")
            if moves:  # the test lost sight of the scanner: no more motion
                self.stopped = f"not tried after the error in \"{title}\""
        entry["seconds"] = round(time.monotonic() - start, 1)
        self.steps.append(entry)
        print(f"  {entry['result']:8} {title} ({entry['seconds']} s)" + (f": {entry['note']}" if entry.get("note") else ""), flush=True)
        self.write()
        return entry["result"] != FAILED

    def scanner_fine(self, s: dict) -> dict:
        if s.get("error"):
            raise ScannerError(s["error"]["text"])
        return s

    def connect(self) -> dict:
        self.editor.ask("POST", "/api/scanner/prepare", {})
        s = self.scanner_fine(self.editor.idle(180, "Connect"))
        if not s["connected"] or s["kind"] != "8300i":
            raise ScannerError(f"connected: {s['connected']}, as {s['kind']}")
        now = s["status"]["decoded"]
        if not now["at_home"] or not now["lamp_on"]:
            raise ScannerError(f"after Connect the carriage is {'home' if now['at_home'] else 'not home'} and the lamp {'on' if now['lamp_on'] else 'off'}")
        return {"model": s["model"], "driver": s["status"]["usb"]["driver"]}

    def scan(self, **options) -> dict:
        """Scan frame, then what the editor makes of it: the strip opened, the frame in it, its levels."""
        options = {"dpi": 1200, "exposure": "single", "passes": 1, "infrared": False, "mirror": True, **options}
        status, s = self.editor.ask("POST", "/api/scanner/frame8300i", options)
        if status != 202:
            raise Failed(f"Scan frame was refused: {s}")
        begun = time.monotonic()
        s = self.scanner_fine(self.editor.idle(3600, "the scan"))
        took = round(time.monotonic() - begun, 1)
        if not s["status"]["decoded"]["at_home"]:
            raise ScannerError("the carriage is not home after the scan")
        strip = s["strip8300i"]
        folder = Path(strip["folder"])
        info = self.open(folder.name)
        if info["dpi"] != options["dpi"] or len(info["frames"]) != strip["frames"]:
            raise Failed(f"the editor shows {len(info['frames'])} frames at {info['dpi']} dpi, the strip has {strip['frames']} at {options['dpi']}")
        m = levels(samples(folder, strip["frames"]))
        picture = self.picture(strip["frames"], "-".join(str(v) for v in (options["dpi"], options["exposure"], f"{options['passes']}x")))
        check_levels(m, light=not self.args.simulate)
        return {"strip": folder.name, "frame": strip["frames"], "scan_seconds": took, **m, **({"picture": picture} if picture else {})}

    def open(self, name: str) -> dict:
        status, reply = self.editor.ask("POST", "/api/open", {"name": name})
        if status != 200:
            raise Failed(f"the strip does not open: {reply}")
        end = time.monotonic() + 300
        while time.monotonic() < end:
            status, info = self.editor.ask("GET", "/api/scan")
            if status == 200 and info.get("error"):
                raise Failed(f"the editor cannot read the strip: {info['error']}")
            if status == 200 and info.get("ready"):
                return info
            time.sleep(0.3)
        raise Failed("the strip was not ready after 5 minutes")

    def picture(self, number: int, what: str) -> str | None:
        """The frame as the editor shows it, small, for the report."""
        if self.args.no_pictures:
            return None
        status, jpeg = self.editor.ask("GET", f"/api/frame/{number}/thumb.jpg?size=900")
        if status != 200:
            raise Failed(f"no picture of frame {number}: {jpeg}")
        self.pictures += 1
        name = f"{self.pictures:02d}-{what}.jpg"
        (self.out / name).write_bytes(jpeg)
        return name

    def folder(self, title: str) -> tuple[Path, int] | None:
        """Where the frame of an earlier step lies; None when that step made none."""
        found = next((s for s in self.steps if s["step"] == title and "strip" in s), None)
        return None if found is None else (self.scans / found["strip"], found["frame"])

    # -- what is tried
    def refusals(self) -> dict:
        """The buttons of the 135, and settings that do not exist, are refused with the scanner left alone."""
        for path, body in (("eject", {}), ("calibrate", {}), ("scan", {"dpi": 300, "exposure": 1}), ("frame8300i", {"dpi": 600}),
                           ("frame8300i", {"passes": 2, "infrared": True})):
            self.editor.ask("POST", f"/api/scanner/{path}", body)
            s = self.editor.idle(30, path)
            if (s.get("error") or {}).get("kind") != "refused":
                raise Failed(f"{path} {body} was not refused: {s.get('error')}")
        return {}

    def cancel(self) -> dict:
        """Stop in the middle of a scan: nothing is added, the carriage goes home."""
        before = self.editor.state()["strip8300i"]
        self.editor.ask("POST", "/api/scanner/frame8300i", {"dpi": 3600, "mirror": True})
        end, got = time.monotonic() + 600, 0
        while time.monotonic() < end:
            s = self.editor.state()
            if not s["busy"]:
                self.scanner_fine(s)
                return {"result": LOOK, "note": "the scan was over before Stop could be pressed"}
            got = (s.get("pass") or {}).get("got", 0)
            if got >= 100:  # a tenth of it
                break
            time.sleep(0.05)
        self.editor.ask("POST", "/api/scanner/cancel", {})
        pressed = time.monotonic()
        s = self.scanner_fine(self.editor.idle(300, "Stop"))
        if s["strip8300i"] != before:
            return {"result": LOOK, "note": "the frame was done before Stop reached it"}
        if not s["status"]["decoded"]["at_home"]:
            raise ScannerError("the carriage is not home after Stop")
        return {"stopped_at_per_cent": got / 10, "seconds_to_stop": round(time.monotonic() - pressed, 1)}

    def repeat(self, first: str) -> dict:
        """The same frame again: it must lie where it lay, as bright as it was."""
        found = self.scan()
        at = self.folder(first)
        if at is None:
            return {**found, "result": LOOK, "note": "there is no first scan to compare with"}
        same = alike(samples(*at), samples(self.scans / found["strip"], found["frame"]))
        if self.args.simulate:
            return {**found, **same, "note": "measured only: the simulator's picture is never the same twice"}
        if same["correlation"] < SAME_LEAST or max(map(abs, same["shift"])) > SHIFT_MOST or not 0.9 < same["level_ratio"] < 1.1:
            raise Failed(f"the second scan of the frame differs from the first: {same}")
        return {**found, **same}

    def against(self, first: str, **options) -> dict:
        """Another setting on the same frame: its noise beside that of the single pass."""
        found = self.scan(**options)
        at = self.folder(first)
        if at is not None:
            found["noise_single"] = noise(samples(*at))
            found["noise"] = noise(samples(self.scans / found["strip"], found["frame"]))
        return found

    def infrared(self) -> dict:
        found = self.scan(infrared=True)
        folder = self.scans / found["strip"]
        doc = json.loads((folder / "pass.json").read_text())
        entry = doc["frames"][found["frame"] - 1]
        if not entry["infrared"]:
            raise Failed("the scan brought no infrared plane")
        x0, x1, y0, y1 = entry["window"]
        plane = np.memmap(folder / "infrared.raw", dtype="<u2", mode="r").reshape(-1, doc["line_pixels"])[x0:x1, y0:y1:doc["repeat"]]
        low, middle, high = np.percentile(plane[::4, ::4], (1, 50, 99)).round().tolist()
        found["infrared"] = {"p1": low, "median": middle, "p99": high}
        if high < LEVEL_LEAST and not self.args.simulate:
            raise Failed(f"the infrared plane is almost black ({high:.0f} of 65535)")
        if high == low:
            raise Failed("the infrared plane is one flat value")
        return found

    def new_strip(self) -> dict:
        before = self.editor.state()["strip8300i"]
        status, s = self.editor.ask("POST", "/api/scanner/new-strip", {})
        if status != 200 or s["strip8300i"] is not None:
            raise Failed(f"New strip did not put the strip away: {s}")
        found = self.scan()
        if before and found["strip"] == Path(before["folder"]).name:
            raise Failed("the frame after New strip went into the old strip")
        return found

    def next_frame(self) -> dict:
        """The holder pushed on: another picture, in the same strip."""
        before = self.editor.state()["strip8300i"]
        found = self.scan()
        if not before or found["strip"] != Path(before["folder"]).name:
            raise Failed("the next frame did not go into the strip of the one before")
        folder = self.scans / found["strip"]
        same = alike(samples(folder, found["frame"] - 1), samples(folder, found["frame"]))
        if same["correlation"] > SAME_LEAST and max(map(abs, same["shift"])) <= SHIFT_MOST and not self.args.simulate:
            return {**found, **same, "result": LOOK, "note": "the picture is the same as before: was the holder pushed on?"}
        return {**found, **same}

    def export(self) -> dict:
        """Every kind of file the Export window writes, read back."""
        from PIL import Image

        s = self.editor.state()["strip8300i"]
        folder = Path(s["folder"])
        info = self.open(folder.name)
        sizes = {}
        for fmt in ("tiff", "jpeg", "dng"):
            status, reply = self.editor.ask("POST", "/api/export", {"format": fmt, "frames": [info["frames"][0]["number"]]}, timeout=900)
            if status != 200 or not reply.get("files"):
                raise Failed(f"{fmt} was not written: {reply}")
            path = folder / reply["files"][0]
            if fmt == "dng":
                if path.read_bytes()[:4] not in (b"II*\0", b"MM\0*"):
                    raise Failed("the DNG is not a TIFF container")
                sizes[fmt] = path.stat().st_size
                continue
            with Image.open(path) as im:
                im.load()
                sizes[fmt] = list(im.size)
                if im.size[0] <= im.size[1]:
                    raise Failed(f"the {fmt} stands upright ({im.size[0]} x {im.size[1]}): the frame must lie")
        return {"files": sizes}

    def close_and_again(self) -> dict:
        """The program closed and started anew: the scanner was let go, and Connect finds it again."""
        code = self.editor.stop()
        if code != 0:
            raise ScannerError(f"the editor ended with code {code}")
        lamp = self.question("The program is closed now. Is the scanner's lamp off?")
        self.editor.start()
        found = self.connect()
        if lamp is False:
            raise Failed("the lamp stayed on after the program was closed")
        return found

    def preflight(self) -> dict:
        module = of8300i.pyopticfilm()
        found = {"optiscan": __version__, "pyopticfilm": str(getattr(module, "__version__", "?")), "python": platform.python_version(),
                 "system": f"{platform.system()} {platform.release()} {platform.machine()}"}
        need = FREE_GB_FULL if self.args.full else FREE_GB
        free = shutil.disk_usage(self.out).free / 1e9
        if free < need:
            raise ScannerError(f"{free:.0f} GB free on the disk, {need} GB are needed")
        if self.args.simulate:
            return found
        on_usb = detect.on_usb()
        found["on_usb"] = [detect.describe(f) for f in on_usb]
        chosen = detect.choose(on_usb)
        if chosen is None or chosen.route != detect.PYOPTICFILM:
            raise ScannerError(f"Connect would not go to an OpticFilm 8300i. On USB: {'; '.join(found['on_usb']) or 'no Plustek scanner'}")
        found["firmware"] = f"{chosen.revision:04x}"
        app = of8300i.other_app_running()
        if app:
            raise ScannerError(f"{app} is running: quit it first")
        return found

    def run(self) -> int:
        a = self.args
        print(__doc__.split("\n\n")[0] + f"\n\nThe report goes to {self.out}")
        if not self.step("Before the start", self.preflight):
            return self.finish()
        self.wait("Switch the scanner on. Put a strip of colour negative film in the holder and push the holder in so that its first frame\n"
                  "is in place. The film should have detail and, if you can choose, something that shows left from right (a sign, text).\n"
                  "Stay near the scanner: if it ever grinds or knocks, switch it off.")
        first = "Scan frame, 1200 dpi"
        try:
            self.editor.start()
            self.step("Connect", self.connect)
            self.step("The buttons of the 135 are refused", self.refusals, moves=False)
            self.step(first, self.scan)
            if not self.stopped and self.question("Did the scanner sound normal, without grinding or knocking?") is False:
                self.stopped = "not tried: the person heard an unusual noise in the first scan"
                self.steps.append({"step": "The sound of the first scan", "result": FAILED, "note": "unusual noise"})
            self.step("The same frame again", lambda: self.repeat(first))
            self.step("Stop in the middle of a scan", self.cancel)
            self.step("A scan after Stop", lambda: self.repeat(first))
            self.step("Multi-exposure", lambda: self.against(first, exposure="adaptive"))
            self.step("Multi-exposure 4x", lambda: self.against(first, exposure="fixed"))
            self.step("2 passes", lambda: self.against(first, passes=2))
            self.step("Infrared", self.infrared)
            self.step("New strip", self.new_strip)
            if not self.stopped:
                self.wait("Push the holder on to the next frame.")
            self.step("The next frame of the strip", self.next_frame)
            self.step("Export: TIFF, JPEG, DNG", self.export, moves=False)
            for dpi in (1800, 2400, 3600, 7200) if a.full else (3600,):
                self.step(f"Scan frame, {dpi} dpi", lambda dpi=dpi: self.scan(dpi=dpi))
            self.look()
            self.step("The program closed and started again", self.close_and_again)
        except KeyboardInterrupt:
            print("\nEnded by Ctrl-C.")
            self.steps.append({"step": "The test", "result": FAILED, "note": "ended by Ctrl-C"})
        except Failed as e:
            self.steps.append({"step": "The editor", "result": FAILED, "note": str(e)})
            print(f"  failed   {e}")
        finally:
            self.editor.stop()
        return self.finish()

    def look(self) -> None:
        """What only a person can say: the picture in the page itself."""
        if self.args.yes or not any("strip" in s for s in self.steps):
            return
        print(f"\nOpen http://127.0.0.1:{self.editor.port}/ in a browser: the last frame is in Cut, Edit and Export.")
        for title, text in (("The picture is the right way round", "Is the picture the right way round, with text and left and right not mirrored?"),
                            ("The colours look like the scene", "Are the colours roughly those of the scene (nothing green, violet or inverted)?"),
                            ("The whole frame is there", "Is the whole frame there, without a part cut off or a piece of the holder across it?"),
                            ("The colours lie on each other", "In Edit, enlarged: are edges clean, without red, green or blue fringes?"),
                            ("The Scan panel fits the 8300i", "In Scan: are Resolution, Exposure, Passes, Infrared and Scan frame there, and no Eject or Preview?")):
            self.steps.append({"step": title, "result": PASSED if self.question(text) else FAILED, "note": "the person's answer"})
        if not self.args.no_pictures:
            print("The report holds small pictures of your frames. Run with --no-pictures to leave them out.")

    # -- the report
    def clean(self, text: str) -> str:
        return text.replace(str(self.out), "<report>").replace(str(ROOT), "<optiscan>").replace(str(Path.home()), "~")

    def write(self) -> None:
        doc = {"test": "OpticFilm 8300i", "simulated": self.args.simulate, "full": self.args.full, "date": time.strftime("%Y-%m-%d %H:%M"), "steps": self.steps}
        (self.out / "report.json").write_text(self.clean(json.dumps(doc, indent=1)) + "\n")
        count = {r: sum(s["result"] == r for s in self.steps) for r in (PASSED, FAILED, LOOK, SKIPPED)}
        lines = [f"# OpticFilm 8300i: {'simulated' if self.args.simulate else 'live'} {self.what}, {doc['date']}", "",
                 ", ".join(f"{n} {r}" for r, n in count.items() if n) + ".", "", "| Step | Result | Seconds | |", "|---|---|---|---|"]
        for s in self.steps:
            rest = "; ".join(f"{k} {json.dumps(v)}" for k, v in s.items() if k not in ("step", "result", "seconds", "note"))
            note = " ".join(x for x in (s.get("note", ""), rest) if x).replace("|", "/").replace("\n", " ")
            lines.append(f"| {s['step']} | {s['result']} | {s.get('seconds', '')} | {note} |")
        (self.out / "report.md").write_text(self.clean("\n".join(lines)) + "\n")

    def finish(self) -> int:
        self.write()
        log = self.out / "server.log"
        if log.exists():
            log.write_text(self.clean(log.read_text(errors="replace")))
        pack = self.args.out / f"{self.name}.zip"
        with zipfile.ZipFile(pack, "w", zipfile.ZIP_DEFLATED) as z:
            for path in sorted(self.out.iterdir()):
                if path.is_file():  # the scans themselves stay here: they are large
                    z.write(path, f"{self.name}/{path.name}")
        failed = [s["step"] for s in self.steps if s["result"] == FAILED]
        print(f"\n{'Failed: ' + ', '.join(failed) if failed else 'Nothing failed.'}\nAttach this file to the issue: {pack}\n"
              f"The scans are in {self.scans} and can be deleted.")
        return 1 if failed else 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--full", action="store_true", help="also 1800, 2400 and 7200 dpi (about half an hour more, 15 GB)")
    parser.add_argument("--simulate", action="store_true", help="pyopticfilm's simulated 8300i SE instead of a scanner")
    parser.add_argument("--yes", action="store_true", help="ask nothing: the steps that need a person's eyes or ears are left out")
    parser.add_argument("--no-pictures", action="store_true", help="no pictures of the frames in the report")
    parser.add_argument("--out", type=Path, default=Path.home(), help="where the report goes (default: the home folder)")
    args = parser.parse_args(argv)
    if args.yes and not args.simulate:
        parser.error("--yes goes with --simulate: a live scanner needs a person beside it")
    args.out = args.out.expanduser().resolve()
    try:
        return Run(args).run()
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    os.environ.setdefault("PYTHONUNBUFFERED", "1")
    sys.exit(main())
