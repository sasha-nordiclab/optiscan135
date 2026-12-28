"""A page to look over the shoulder of a session: which step it is in, what the scanner says, what was asked of it, and the pictures.

`python -m optiscan.sp500 watch` serves it at http://127.0.0.1:8157/, to this computer only. It reads what the session writes into
its folder (session.txt, the previews, the scans) and nothing else: it has no way to the scanner, and a session neither needs it nor
notices it. Pictures need numpy."""

from __future__ import annotations

import json
import re
import struct
import sys
import zlib
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from .session import STEPS

PORT = 8157
PAGE = Path(__file__).with_name("watch.html")
MESSAGES = 400      # the last of the exchange that the page shows
ACROSS = 900        # of a scan on the page, at the most
_LINE = re.compile(r"(\d\d:\d\d:\d\d\.\d{6}) (.*)")
_STATE = re.compile(r"carrier (\w+), (light not warm|light warm|calibration wanted), film: (.*)")
_PREVIEW = re.compile(r"preview-(\d\d)(?:-(\d+))?\.bin")  # the number after it: of the strip, from the second on
_SCAN = re.compile(r"scan-\d+-frame-(\d\d)\.(json|tif)")


SELDOM = ("measure", "currents", "table", "sensor")   # steps that are shown only in a session that took them


def sessions(folder: Path) -> list[str]:
    """The names of the sessions kept in `folder`, the newest first."""
    if not folder.is_dir():
        return []
    return sorted((p.name for p in folder.iterdir() if (p / "session.txt").is_file()), reverse=True)


def story(folder: Path) -> dict:
    """What session.txt tells, for the page. A step with a beginning and no end is under way, or the program was killed in it."""
    steps = {name: {"name": name, "how": "", "seconds": None, "said": []} for name in STEPS}
    told = {"steps": [], "step": None, "simulated": False, "unit": None, "programs": None, "light": None, "carrier": None,
            "film": None, "halted": None, "closed": False, "last": None, "said": [], "messages": []}
    began = at = None
    days, before = timedelta(), None
    for line in (folder / "session.txt").read_text(encoding="utf-8", errors="replace").splitlines():
        found = _LINE.fullmatch(line)
        if not found:  # the rest of something said in several lines, as the help is
            continue
        clock, words = found.groups()
        at = datetime.strptime(clock, "%H:%M:%S.%f") + days
        if before is not None and at < before - timedelta(hours=12):  # past midnight
            days, at = days + timedelta(days=1), at + timedelta(days=1)
        before = at
        if words.startswith("--- "):
            name, _, how = words[4:].partition(":")
            if name == "closed":
                told["closed"] = True
            elif how and name in steps:
                steps[name].update(how=how.strip(), seconds=(at - began).total_seconds() if began else None)
                told["step"] = began = None
            elif (name := name.split()[0]) in steps:
                steps[name].update(how="under way", seconds=None, said=[])
                told["step"], began = name, at
        elif words.startswith("* "):
            _say(told, steps, clock[:8], words[2:])
        else:
            told["messages"].append({"at": clock[:12], "words": words})
    if began is not None:
        steps[told["step"]]["seconds"] = (at - began).total_seconds()
    told["last"] = (folder / "session.txt").stat().st_mtime
    told["messages"] = told["messages"][-MESSAGES:]
    told["steps"] = [step for step in steps.values() if step["name"] not in SELDOM or step["how"]]
    return told


def _say(told: dict, steps: dict, clock: str, words: str) -> None:
    said = words.strip()
    if said.startswith("start  "):  # the help, which the page has no use for
        return
    told["said"].append({"at": clock, "words": said})
    if told["step"]:
        steps[told["step"]]["said"].append(said)
    if said.startswith("A scanner made of code"):
        told["simulated"] = True
    elif found := re.fullmatch(r"This is unit (\d+)", said):
        told["unit"] = int(found[1])
    elif said.startswith("Programs in the scanner: "):
        told["programs"] = said.partition(": ")[2].split(" | ")
    elif said.startswith("Halted"):
        told["halted"] = said
    elif found := _STATE.fullmatch(said):
        told["carrier"], told["light"], told["film"] = found.groups()


def pictures(folder: Path) -> list[dict]:
    """The previews and the scans in the order they came, a scan with what was asked for."""
    found = []
    for path in sorted(folder.iterdir(), key=lambda path: (path.stat().st_mtime_ns, path.name)):
        if name := _PREVIEW.fullmatch(path.name):
            found.append({"what": "preview", "frame": int(name[1]), "strip": int(name[2] or 1), "picture": path.name})
        elif (name := _SCAN.fullmatch(path.name)) and name[2] == "json":
            try:
                asked = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:  # being written
                continue
            picture = path.with_suffix(".tif")
            found.append({"what": "scan", "frame": int(name[1]), "picture": picture.name if picture.exists() else None, "asked": asked})
    return found


def png(path: Path) -> bytes:
    """A preview or a scan to look at. The scanner's numbers are densities, larger where the negative is denser, so they show a
    positive as they are; each colour is stretched by itself, which takes the orange of the film away and judges nothing."""
    import numpy as np

    from optiscan.picture import honeycomb
    if path.suffix == ".tif":
        with path.open("rb") as f:
            head = f.read(4096)
        width, height, at = (_tag(head, tag) for tag in (256, 257, 273))
        whole = np.memmap(path, "<u2", "r", at, (height, width, 3))
        step = max(1, -(-width // ACROSS))
        down, across = height // step, width // step
        samples = whole[:down * step, :across * step].reshape(down, step, across, step, 3).mean((1, 3))
    else:
        samples = honeycomb.preview(path.read_bytes()).transpose(1, 2, 0).astype(float)
    low, high = np.percentile(samples, (0.5, 99.5), axis=(0, 1))
    shown = (np.clip((samples - low) / np.maximum(high - low, 1), 0, 1) * 255).astype(np.uint8)
    rows = b"".join(b"\x00" + row.tobytes() for row in shown)

    def chunk(name: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    size = struct.pack(">IIBBBBB", shown.shape[1], shown.shape[0], 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", size) + chunk(b"IDAT", zlib.compress(rows, 3)) + chunk(b"IEND", b"")


def _tag(head: bytes, wanted: int) -> int:
    """A number out of the directory of a TIFF of core/tiff.py."""
    count = struct.unpack_from("<H", head, 8)[0]
    for i in range(count):
        tag, _, _, value = struct.unpack_from("<HHLL", head, 10 + 12 * i)
        if tag == wanted:
            return value
    raise ValueError(f"no tag {wanted}")


class Handler(BaseHTTPRequestHandler):
    folder: Path

    def do_GET(self):
        port = self.server.server_address[1]
        if self.headers.get("Host", "") not in (f"127.0.0.1:{port}", f"localhost:{port}"):  # a page of another site, by a name of its own
            return self._send(403, "text/plain", b"not from this page")
        asked = urlparse(self.path)
        query = {name: values[0] for name, values in parse_qs(asked.query).items()}
        try:
            if asked.path == "/":
                return self._send(200, "text/html; charset=utf-8", PAGE.read_bytes())
            if asked.path == "/state":
                return self._send(200, "application/json", json.dumps(self._state(query.get("session"))).encode())
            if asked.path == "/picture":
                name = query.get("name", "")
                if query.get("session") in sessions(self.folder) and (_PREVIEW.fullmatch(name) or _SCAN.fullmatch(name)) and not name.endswith("json"):
                    return self._send(200, "image/png", png(self.folder / query["session"] / name), keep=True)
        except ImportError:
            return self._send(501, "text/plain", b"numpy is needed for pictures")
        except (OSError, ValueError, struct.error) as e:
            return self._send(500, "text/plain", f"{type(e).__name__}: {e}".encode())
        self._send(404, "text/plain", b"not here")

    def _state(self, name: str | None) -> dict:
        names = sessions(self.folder)
        name = name if name in names else names[0] if names else None
        told = {"sessions": names, "session": name, "folder": str(self.folder), "now": datetime.now().timestamp()}
        if name:
            told |= story(self.folder / name) | {"pictures": pictures(self.folder / name)}
        return told

    def _send(self, status: int, kind: str, body: bytes, keep: bool = False) -> None:
        self.send_response(status)
        for header, value in (("Content-Type", kind), ("Content-Length", str(len(body))), ("X-Content-Type-Options", "nosniff"),
                              ("Cache-Control", "max-age=86400" if keep else "no-store")):
            self.send_header(header, value)
        self.end_headers()
        try:
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):  # the page went away
            pass

    def log_message(self, *args) -> None:
        pass


def server(folder: Path, port: int = PORT) -> ThreadingHTTPServer:
    return ThreadingHTTPServer(("127.0.0.1", port), type("Watching", (Handler,), {"folder": Path(folder)}))


def watch(folder: Path, port: int, out=sys.stdout) -> int:
    try:
        serving = server(folder, port)
    except OSError as e:
        print(f"Port {port} cannot be taken: {e}", file=out)
        return 1
    print(f"http://127.0.0.1:{port}/ shows the sessions of {folder}. Ctrl-C ends it", file=out, flush=True)
    with serving:
        try:
            serving.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
