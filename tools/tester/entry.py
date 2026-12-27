"""The scanner tester as an application: tools/tester/server.py on a free port and a window that shows it. On Windows the
same program, started with --record, is the recorder that runs as administrator (windows.py)."""

from __future__ import annotations

import os
import sys
import threading
import urllib.request
from pathlib import Path

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[2]))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(BUNDLE))

from tools.tester import server  # noqa: E402

NAME = "OptiScan Scanner Tester"
BUSY = ("prepare", "record", "read", "pack", "drive")   # the tester must not be closed now


def unblock(folder: Path) -> None:
    """Windows marks every file of a downloaded archive as coming from the internet, and .NET refuses to load a marked
    library, so that no window could open. Takes the mark off the tester's own libraries."""
    for path in folder.rglob("*.dll"):
        try:
            os.remove(f"{path}:Zone.Identifier")
        except OSError:   # not marked, or the folder cannot be changed
            pass


def in_browser(run, url: str) -> None:
    """For a Windows where the window cannot open: the page in the person's browser, and a small message that ends the tester."""
    import ctypes
    run.system.browse(url)
    text = "The tester is open in your browser.\n\nKeep this message open while you work. Press OK when you have finished: it closes the tester."
    while True:
        ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x40)
        if run.busy not in BUSY:
            return
        text = "The tester is still working. Finish the recording in your browser first, then press OK."


def smoke(url: str) -> int:
    """The check of a build: the page, the state and what is on USB, without a window."""
    good = all(urllib.request.urlopen(url + p).read() for p in ("", "tester.js", "tester.css", "api/state", "api/look"))
    good = good and (sys.platform == "win32" or (BUNDLE / "libusbtrace-universal.dylib").is_file())
    if sys.platform == "darwin":   # OptiScan's own driver and its libusb, for the trials of its commands
        import numpy  # noqa: F401  (the passes of a strip on a 135i are written with it)
        from optiscan.plustek.model135i import of135i, strip135i, toggle  # noqa: F401
        from optiscan.plustek.model8200i import driver8200i  # noqa: F401
        from tools.tester import drive
        why = drive.Real().available()
        if why and sys.stdout:
            print(f"SMOKE driver: {why}", flush=True)
        good = good and not why
    if sys.platform == "win32":
        import webview.platforms.winforms  # noqa: F401  (loads .NET, which fails when its libraries are blocked)
    if sys.stdout:
        print(f"SMOKE {'ok' if good else 'failed'}", flush=True)
    return 0 if good else 1


def main() -> int:
    if sys.platform == "win32" and len(sys.argv) == 4 and sys.argv[1] == "--record":
        from tools.tester import windows
        return windows.record(Path(sys.argv[2]), int(sys.argv[3]))
    frozen = getattr(sys, "frozen", False)
    if frozen and sys.platform == "win32":
        unblock(BUNDLE)
    if frozen and (BUNDLE / "libusb-1.0.dylib").is_file():   # for the trials of OptiScan's own driver: the copy inside the application
        from optiscan.plustek.chip import usbio
        usbio._LIBUSB_CANDIDATES = (str(BUNDLE / "libusb-1.0.dylib"), *usbio._LIBUSB_CANDIDATES)
    run = server.here(BUNDLE / "libusbtrace-universal.dylib" if frozen else server.RECORDER)
    httpd = server.make(run, static=BUNDLE / "static" if frozen else server.STATIC)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{httpd.server_address[1]}/"
    if os.environ.get("OPTISCAN_SMOKE"):
        return smoke(url)
    import webview
    window = webview.create_window(NAME, url, width=1000, height=720, min_size=(820, 600))

    def closing() -> bool:
        if run.busy in BUSY:
            # on a thread: this is the window's own thread, and the page could not answer it
            threading.Thread(target=window.evaluate_js, args=("window.stillBusy && window.stillBusy()",), daemon=True).start()
            return False
        return True
    window.events.closing += closing
    try:
        webview.start()
    except Exception:
        if sys.platform != "win32" or window.events.shown.is_set():
            raise
        in_browser(run, url)
    httpd.shutdown()
    return 0


if __name__ == "__main__":
    sys.exit(main())
