"""Does everything of the editor fit its window? Runs tests/page/uifit.mjs (headless Chrome through the DevTools protocol) against
the editor on a simulated scanner, started here on a free port with a made-up pass in a temporary folder (no local/scans).

It takes minutes (Connect, Preview and a pass in the simulation, five window sizes, about thirty states each), so it is
not part of the quick suite: it runs only with OPTISCAN_UI=1,

    OPTISCAN_UI=1 .venv/bin/python -m unittest discover -s tests -t . -p test_uifit.py

and is skipped, with the reason, when that is not set, when Chrome (/Applications/Google Chrome.app) is not there, or when
Node is older than 22 (no built-in WebSocket). The faults are listed one to a line: state, size, element, kind, numbers
(see the header of tests/page/uifit.mjs for the kinds and for what is exempt: marked data-fit in the page).

It also fails when the run left a copy of Chrome behind (see chrome_clones): a Chrome started by hand during the run is the only
other thing that makes one."""

import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHROME = Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome")


def node_major():
    node = shutil.which("node")
    if not node:
        return 0
    try:
        return int(subprocess.run([node, "--version"], capture_output=True, text=True, timeout=10).stdout.strip().lstrip("v").split(".")[0])
    except (ValueError, subprocess.SubprocessError):
        return 0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def chrome_clones() -> set:
    """The copies of the app that Chrome on macOS makes at each start (code_sign_clone.*, about 2 GB each). Chrome deletes its copy
    only when it closes itself; a Chrome stopped by a signal leaves it (see "Chrome" in tests/page/uifit.mjs)."""
    try:
        tmp = subprocess.run(["getconf", "DARWIN_USER_TEMP_DIR"], capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return set()
    folder = Path(tmp).parent / "X" / "com.google.Chrome.code_sign_clone"
    return set(os.listdir(folder)) if tmp and folder.is_dir() else set()


def skip_reason() -> str:
    if os.environ.get("OPTISCAN_UI") != "1":
        return "the interface fit test takes minutes: set OPTISCAN_UI=1 to run it"
    if not CHROME.exists():
        return f"Google Chrome is not at {CHROME}"
    if node_major() < 22:
        return "needs Node 22 or newer (built-in WebSocket)"
    return ""


@unittest.skipIf(skip_reason(), skip_reason())
class InterfaceFits(unittest.TestCase):
    def test_nothing_goes_beyond_its_window(self):
        from tests.editor.test_cut import film_pass  # the made-up pass of the cut tests: a holder, lit windows where the frames lie

        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            scans = tmp / "scans"
            scan = scans / "20261201-000000"
            scan.mkdir(parents=True)
            film_pass(scan / "pass.raw")
            port = free_port()
            log = open(tmp / "server.log", "w")
            server = subprocess.Popen(
                [sys.executable, str(ROOT / "app" / "server.py"), str(scan), "--port", str(port), "--mirror", "--simulate", str(scan / "pass.raw"),
                 "--simulate-preview", str(scan / "pass.raw"), "--scans", str(scans)],
                stdout=log, stderr=subprocess.STDOUT, cwd=ROOT)
            try:
                end = time.time() + 60
                while time.time() < end:
                    try:
                        urllib.request.urlopen(f"http://127.0.0.1:{port}/api/scanner", timeout=2).read()
                        break
                    except OSError:
                        time.sleep(0.3)
                else:
                    self.fail("the editor did not start:\n" + (tmp / "server.log").read_text())
                clones = chrome_clones()
                # its own process group: on a timeout node is asked to stop first (it closes its Chrome, which then deletes its
                # copy of the app); only if it has not gone in 30 s are node and that Chrome killed together
                node = subprocess.Popen(["node", str(ROOT / "tests" / "page" / "uifit.mjs"), f"http://127.0.0.1:{port}/", "--json"],
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, start_new_session=True)
                try:
                    out, err = node.communicate(timeout=600)
                except subprocess.TimeoutExpired:
                    node.terminate()
                    try:
                        out, err = node.communicate(timeout=30)
                    except subprocess.TimeoutExpired:
                        os.killpg(node.pid, signal.SIGKILL)
                        out, err = node.communicate()
                    self.fail(f"the harness did not finish in 600 s:\n{err[-2000:]}")
            finally:
                server.terminate()
                try:
                    server.wait(10)
                except subprocess.TimeoutExpired:
                    server.kill()
                log.close()
        end = time.time() + 10  # a Chrome that closed itself deletes its copy a moment after it is gone
        while (left := sorted(chrome_clones() - clones)) and time.time() < end:
            time.sleep(0.5)
        self.assertEqual(left, [], "Chrome left copies of its app behind (about 2 GB each, see \"Chrome\" in tests/page/uifit.mjs)")
        self.assertIn(node.returncode, (0, 1), f"the harness itself failed:\n{err[-2000:]}")
        faults = json.loads(out or "[]")
        lines = [f"{f['state']} | {f['size']} | {f['selector']} | {f['kind']} | {f['numbers']}" for f in faults]
        self.assertEqual(lines, [], "\n" + "\n".join(lines))


if __name__ == "__main__":
    unittest.main()
