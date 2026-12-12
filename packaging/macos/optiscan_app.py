"""The film editor as a Mac application: the server of app/server.py on a
free local port and a window of its own (pywebview) that shows it.

Built by packaging/macos/build.sh with PyInstaller. Nothing is sent to the
scanner until Connect is pressed in the window.

Scans are kept in ~/Documents/OptiScan, or in the folder chosen in the
Settings menu (kept in ~/Library/Application Support/OptiScan 135/
settings.json); OPTISCAN_SCANS names another folder over both. The Settings
menu of the menu bar opens the editor's settings and chooses or shows the
scans folder (the default folder is brought back in the settings window).
OPTISCAN_SELFTEST=<scan name> opens that scan (or the newest), runs the page's
shader check, prints its result and quits.
"""

from __future__ import annotations

import json
import os
import socket
import sys
import threading
from http.server import ThreadingHTTPServer
from pathlib import Path

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent.parent))
if not getattr(sys, "frozen", False):
    sys.path[:0] = [str(BUNDLE), str(BUNDLE / "app")]

import webview  # noqa: E402
from webview.menu import Menu, MenuAction, MenuSeparator  # noqa: E402

import scanner  # noqa: E402  (app/scanner.py)
import server  # noqa: E402  (app/server.py)
from optiscan import moves, usbio  # noqa: E402

NAME = "OptiScan 135"


DEFAULT_SCANS = Path.home() / "Documents" / "OptiScan"
SETTINGS = Path.home() / "Library" / "Application Support" / NAME / "settings.json"


def scans_folder() -> Path:
    """OPTISCAN_SCANS, else the folder chosen in the settings (if it can be made), else ~/Documents/OptiScan."""
    chosen = None
    try:
        chosen = json.loads(SETTINGS.read_text()).get("scans")
    except (OSError, ValueError, AttributeError):
        pass
    for folder in (os.environ.get("OPTISCAN_SCANS"), chosen, DEFAULT_SCANS):
        if not folder or not isinstance(folder, (str, Path)) or not Path(folder).expanduser().is_absolute():
            continue
        folder = Path(folder).expanduser()
        try:
            Path(folder).mkdir(parents=True, exist_ok=True)
            return Path(folder)
        except OSError:  # a disk that is not there now: the next one
            continue
    return DEFAULT_SCANS


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def serve() -> tuple[ThreadingHTTPServer, str]:
    """The editor's server on a thread; returns it and its address."""
    if getattr(sys, "frozen", False):
        server.STATIC = (BUNDLE / "static").resolve()  # resolved: the server compares resolved paths, and the bundle links this folder
        bundled = BUNDLE / "libusb-1.0.dylib"
        if bundled.is_file():  # the copy inside the application first
            usbio._LIBUSB_CANDIDATES = (str(bundled), *usbio._LIBUSB_CANDIDATES)
    scans = scans_folder()
    server.SCANS = scanner.SCANS = scans
    server.SETTINGS_FILE, server.DEFAULT_SCANS = SETTINGS, DEFAULT_SCANS
    moves.select = moves.DEFAULT  # fast holder moves in eighth steps, as the commands make them
    moves.percent = moves.FAST_PERCENT  # and at the commands' top speed (before 2026-12-11 the app's were at the vendor's 80 %)
    server.Handler.station = scanner.Station(scans=scans)
    httpd = ThreadingHTTPServer(("127.0.0.1", free_port()), server.Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/"


def selftest(window) -> None:
    """Opens the newest scan, runs the page's own check and quits."""
    import time
    import urllib.request

    base = window.get_current_url().split("?")[0]
    names = json.loads(urllib.request.urlopen(base + "api/scans").read())
    result = {"error": "no scan to check with"}
    wanted = os.environ["OPTISCAN_SELFTEST"]
    name = wanted if any(n["name"] == wanted for n in names) else (names[0]["name"] if names else None)
    if name:
        body = json.dumps({"name": name}).encode()
        urllib.request.urlopen(urllib.request.Request(base + "api/open", data=body, method="POST")).read()
        window.load_url(base)
        ready = "typeof window.selfCheck === 'function' && !!(window.debug && window.debug.state.scan && window.debug.geom)"
        time.sleep(5)  # the page is being replaced: asking it earlier reaches the old one
        for _ in range(120):
            time.sleep(1)
            if window.evaluate_js(ready):
                break
        window.evaluate_js("document.querySelector('#tabs [data-tab=edit]').click()")  # the check draws in the Edit tab's canvas
        time.sleep(3)
        window.evaluate_js("window.__check = null; window.selfCheck().then(r => { window.__check = "
                           "{points: r.points, worst: r.worst, off: r.off_by_more_than_1, space: window.debug.space}; })"
                           ".catch(e => { window.__check = {error: String(e)}; });")
        for _ in range(120):
            time.sleep(1)
            result = window.evaluate_js("window.__check")
            if result:
                break
    print("SELFTEST " + json.dumps(result), flush=True)
    Closing.allowed = True
    window.destroy()


class Closing:
    """The question when the window is closed with a scan open: "Delete the project?" is asked in the page
    (export.js, window.optiscanClosing), which says its answer by calling Api.quit."""

    allowed = False  # the page has answered (or there is nothing to ask): the window may close


class Api:
    """What the page may call (window.pywebview.api)."""

    def quit(self) -> None:
        Closing.allowed = True
        if webview.windows:
            webview.windows[0].destroy()


def on_closing() -> bool:
    """The window is being closed. With a scan open and the scanner idle the close is held back and the page asks whether
    to delete the project; its answer closes the window (Api.quit). Else the window closes at once."""
    if Closing.allowed:
        return True
    try:
        scan, busy = server.Handler.scan, server.Handler.station.snapshot().get("busy")
    except Exception:
        return True
    if scan is None or busy:
        return True

    def ask() -> None:
        try:
            asked = webview.windows[0].evaluate_js("!!(window.optiscanClosing && window.optiscanClosing())")
        except Exception:
            asked = False
        if not asked:  # the page cannot ask: close as before
            Api().quit()

    threading.Thread(target=ask, daemon=True).start()
    return False


def menu() -> list:
    """The Settings menu of the menu bar: each item asks the page (settings.js, window.optiscanMenu) to do it, so the
    page and the menu do the same thing. Menu actions run on a thread of their own, so evaluate_js may wait."""
    items = [("Settings…", "general"), None,  # one window holds the keys, the panels and the rest
             ("Look: Mac", "look-mac"), ("Look: High Contrast", "look-contrast"), None,
             ("Choose Scans Folder…", "scans-choose"), ("Show Scans Folder in Finder", "scans-show")]
    actions = []
    for item in items:
        if item is None:
            actions.append(MenuSeparator())
            continue
        title, what = item

        def run(what=what):
            if webview.windows:
                webview.windows[0].evaluate_js(f"window.optiscanMenu && window.optiscanMenu({json.dumps(what)})")
        run.__name__ = "menu_" + what.replace("-", "_")
        actions.append(MenuAction(title, run))
    return [Menu("Settings", actions)]


def no_toolbar_items() -> None:
    """Takes "Show Toolbar" and "Customize Toolbar…" out of the menu bar: the window has no toolbar, and macOS puts
    the two items into the View menu by itself. A View menu left empty goes too."""
    try:
        from AppKit import NSApp
        from PyObjCTools import AppHelper
    except ImportError:
        return

    def strip():
        bar = NSApp.mainMenu()
        for top in list(bar.itemArray()) if bar else []:
            sub = top.submenu()
            if sub is None:
                continue
            for item in list(sub.itemArray()):
                if str(item.action() or "") in ("toggleToolbarShown:", "runToolbarCustomizationPalette:"):
                    sub.removeItem_(item)
            if not [i for i in sub.itemArray() if not i.isSeparatorItem()] and str(top.title()) == "View":
                bar.removeItem_(top)

    AppHelper.callAfter(strip)


def window_size() -> tuple[int, int]:
    """The window's first size: 1500 x 950 at most, and no larger than the screen leaves beside the menu bar and the
    Dock (a 13-inch MacBook leaves about 1470 x 860), so that the page is whole without moving the window."""
    width, height = 1500, 950
    try:
        import AppKit  # pywebview's Cocoa needs pyobjc, so it is there

        free = AppKit.NSScreen.mainScreen().visibleFrame().size
        width = min(width, int(free.width) - 24)
        height = min(height, int(free.height) - 28 - 12)  # the size is the page's: the title bar comes on top
    except Exception:
        pass
    return max(MIN_SIZE[0], width), max(MIN_SIZE[1], height)


MIN_SIZE = (1100, 680)


def main() -> int:
    httpd, url = serve()
    width, height = window_size()
    window = webview.create_window(f"NordicLab {NAME}", url, width=width, height=height, min_size=MIN_SIZE, confirm_close=False, menu=menu(), js_api=Api())
    window.events.closing += on_closing
    storage = Path.home() / "Library" / "Application Support" / "OptiScan"
    storage.mkdir(parents=True, exist_ok=True)
    if os.environ.get("OPTISCAN_SELFTEST"):
        webview.start(selftest, window, private_mode=False, storage_path=str(storage))
    else:
        webview.start(no_toolbar_items, private_mode=False, storage_path=str(storage))
    try:
        server.Handler.station.settle()  # a holder left at the far end by a preview goes home first
    except Exception:
        pass
    httpd.shutdown()
    # The window is gone and nothing is left to do. A thread of the webview that answered a call of the page (Api.quit
    # after "Delete the project?") can wait for the closed window for ever, and the interpreter would wait for it.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    sys.exit(main())
