"""The application on a simulated, quick scanner, with a journal of what the person does in it: to try the whole
interface without a scanner. No USB, no scan of the person's own touched, nothing sent anywhere.

    local/appbuild/venv/bin/python tools/practice/practice.py [--model 135|135i|8200i|8300i] [--seconds 4]
    .venv/bin/python tools/practice/practice.py --browser --port 8142     (in a browser, without pywebview)

The scans, the log and the journals go to local/practice (--folder). A journal is journals/<date>-<time>.jsonl, a line
for each action, message of the scanner and refusal; tools/practice/journal.py reads one. The actions are told by the
application's own app/static/shared/actions.js, here switched on from the start whatever the settings say; note.js adds the
Note button, which the application has not.
"""

from __future__ import annotations

import argparse
import json
import sys
import threading
import time
from pathlib import Path
from urllib.parse import urlparse

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "packaging")]  # packaging/ for optiscan_app: the name of the folder is taken by a package of PyPI
from app.system import actions
from app.scanning import scanner
from app import server
from app.system import support

from optiscan.plustek import models

PASS, PREVIEW = (ROOT / "local/scans" / name / "pass.raw" for name in ("20261209-003015", "20261209-002732"))
ON = b"<head>\n<script>window.optiscanJournal = true;</script>"  # before actions.js looks at the settings
SCRIPT = b'<script src="/practice/note.js"></script>\n'


class Journal:
    """The file of one run: a line of JSON for each event, with the seconds since the start ("t")."""

    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.path, self._start, self._lock = path, time.time(), threading.Lock()

    def write(self, kind: str, at: float | None = None, **more) -> None:
        """`at`: when it happened (seconds of the clock), now by default."""
        line = json.dumps({**more, "t": round((at or time.time()) - self._start, 2), "kind": kind}, ensure_ascii=False)
        with self._lock, open(self.path, "a", encoding="utf-8") as f:
            f.write(line + "\n")


class PracticeHandler(server.Handler):
    """The editor's own handler, which also serves note.js, keeps the actions in the journal of the run and notes what was refused."""

    journal: Journal

    def route(self, method: str):
        path = urlparse(self.path).path
        if path == "/practice/note.js" and method == "GET":
            return self.send((HERE / "note.js").read_bytes(), "text/javascript")
        if path == "/practice/note" and method == "POST":
            said = self.body()
            self.journal.write("note" if said.get("kind") == "note" else "page-error", text=str(said.get("text")), tab=said.get("tab"))
            return self.json({"ok": True})
        if path == "/api/journal" and method == "POST":
            for event in filter(None, map(actions.clean, self.body(server.ACTIONS_LIMIT).get("events", []))):
                event.pop("time")
                self.journal.write(event.pop("kind"), event.pop("t"), **event)
            return self.json({"ok": True})
        return super().route(method)

    def send(self, body: bytes, kind: str, status: int = 200, headers: dict | None = None):
        if kind == "text/html":
            body = body.replace(b"<head>", ON, 1).replace(b"</body>", SCRIPT + b"</body>", 1)
        super().send(body, kind, status, headers)

    def json(self, obj, status: int = 200):
        if status >= 500 and status != 503 or status >= 400 and self.command != "GET":  # a GET with nothing there yet (no scan, no lines) is the page's own asking
            self.journal.write("refused", asked=f"{self.command} {urlparse(self.path).path}", status=status, why=str(obj.get("error")))
        super().json(obj, status)


def quick(model: str, seconds: float, pass_raw: Path, preview_raw: Path | None):
    """A maker of simulated drivers whose passes take about `seconds`, and the holder's ways in proportion."""
    kind = getattr(server.simulated, server.SIMULATED[model])

    def make(report):
        if model in models.BY_HAND:
            return kind(pass_raw, report=report, seconds=seconds)
        driver = kind(pass_raw, report=report, seconds=seconds, load_seconds=min(2.0, seconds / 4), preview_raw=preview_raw)
        driver.return_seconds = min(8.0, seconds / 4)
        return driver
    return make


def serve(args, port: int = 0) -> server.Server:
    """The editor's server on the simulated scanner, with the journal."""
    scanner.SCANS = (args.folder / "scans").resolve()
    scanner.SCANS.mkdir(parents=True, exist_ok=True)
    actions.FOLDER = args.folder / "logs"
    server.Handler.mirror = True  # as the stored pass lay
    PracticeHandler.journal = journal = Journal(args.folder / "journals" / f"{time.strftime('%Y%m%d-%H%M%S')}.jsonl")
    journal.write("start", model=args.model, seconds=args.seconds)
    station = scanner.Station(quick(args.model, args.seconds, args.passed, args.preview), scanner.SCANS)
    httpd = server.editor(station, port)

    def note(text) -> None:
        support.note(text)
        journal.write("said", text=str(text))
    station.note = note
    httpd.RequestHandlerClass = PracticeHandler
    print(f"journal: {journal.path}", flush=True)
    return httpd


def window(args) -> int:
    """The application itself (packaging/optiscan_app.py) on this server; its log and page storage in --folder."""
    import optiscan_app as shell

    logs = args.folder / "logs"
    for call in (support.start_log, support.contents, support.report):  # not the log of the person's own OptiScan
        call.__defaults__ = tuple(logs if value == support.LOGS else value for value in call.__defaults__)
    shell.desktop.web_storage_dir = lambda: args.folder / "webview"
    shell.NAME = "OptiScan 135: SIMULATION, no scanner"

    def begin():
        httpd = serve(args)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/"
    shell.serve = begin
    return shell.main()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--model", choices=tuple(server.SIMULATED), default="135")
    parser.add_argument("--seconds", type=float, default=4.0, help="how long a pass takes, about (a scanner: minutes)")
    parser.add_argument("--pass", dest="passed", type=Path, default=PASS, help="the stored pass at 3600 dpi that is played")
    parser.add_argument("--preview", type=Path, default=PREVIEW, help="the stored pass at 300 dpi of the same strip")
    parser.add_argument("--folder", type=Path, default=ROOT / "local/practice")
    parser.add_argument("--browser", action="store_true", help="no window: only the server, for a browser")
    parser.add_argument("--port", type=int, default=8142, help="with --browser")
    args = parser.parse_args(argv)
    for path in (args.passed, args.preview):
        if not path.is_file():
            print(f"no such file: {path}", file=sys.stderr)
            return 2
    if args.seconds <= 0:
        parser.error("--seconds is more than 0")
    args.folder = args.folder.resolve()
    if not args.browser:
        return window(args)
    httpd = serve(args, args.port)
    print(f"http://127.0.0.1:{httpd.server_address[1]}/", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
