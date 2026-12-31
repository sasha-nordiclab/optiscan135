"""The film editor as a desktop application: the server of app/server.py on a free local port and a window of its
own (pywebview) that shows it. On macOS (built by packaging/macos/build.sh), Linux and Windows (packaging/build.py,
the builds of .github/workflows/release.yml), all with PyInstaller. Nothing is sent to the scanner until Connect is
pressed in the window.

Scans are kept in ~/OptiScan, or in the folder chosen in the settings (kept in settings.json of
desktop.settings_dir()); OPTISCAN_SCANS names another folder over both. The Settings menu opens the editor's settings
(the look and the scans folder are chosen there, in General); the Edit menu shows the scans folder in the Finder; the
Help menu opens the guide, looks for updates, reports a problem and shows the licences.
OPTISCAN_SELFTEST=<scan name> opens that scan (or the newest), runs the page's shader check, prints its result and
quits. OPTISCAN_SMOKE=1 starts the server without a window, asks it for the page and the list of scans, prints the
answer and quits: the check of a build on a machine with no screen.
"""

from __future__ import annotations

import json
import multiprocessing
import os
import sys
import threading
import time
from http.server import ThreadingHTTPServer
from pathlib import Path

if sys.platform.startswith("linux"):  # the window on Linux is Qt (PySide6), the toolkit the build carries
    os.environ.setdefault("PYWEBVIEW_GUI", "qt")
    os.environ.setdefault("QT_API", "pyside6")

BUNDLE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent.parent))
if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(BUNDLE))

import webview  # noqa: E402
from webview.menu import Menu, MenuAction, MenuSeparator  # noqa: E402

from app.scanning import scanner  # noqa: E402
from app.system import desktop  # noqa: E402
from app.system import jsonfile  # noqa: E402
from app import server  # noqa: E402
from app.system import support  # noqa: E402
from optiscan.core import libusb  # noqa: E402

NAME = "OptiScan 135"


DEFAULT_SCANS = Path.home() / "OptiScan"  # in the home folder itself: iCloud Drive and OneDrive keep Documents, Desktop, Pictures
FORMER_SCANS = Path.home() / "Documents" / "OptiScan"  # the default up to 0.2.1
SETTINGS = desktop.settings_dir() / "settings.json"


def leave_documents() -> None:
    """Once, at the first start with the new default: whoever kept the scans in the former default folder gets the new one,
    with the page's choices and the scanner's calibration. The scans stay where they are; the page says where that is
    ("scans_before" of the settings). A folder of the person's own stays chosen, and so does the former one when it is
    chosen again later.
    Choices or a calibration that could not be read (iCloud Drive had taken them off the disk, the Mac was offline, the
    Documents folder was refused) are noted ("not_carried"), the page says so, and every later start in the new folder
    tries again. The former folder is not used meanwhile: choices that cannot be read there would be written over."""
    doc = jsonfile.read(SETTINGS)
    first, late = "scans_before" not in doc, doc.get("not_carried")
    late = late if isinstance(late, list) else []
    folder = FORMER_SCANS if first else DEFAULT_SCANS
    if doc.get("scans") not in (None, str(folder), str(folder.resolve())) or not (first or doc["scans_before"]):
        return
    try:
        before = FORMER_SCANS.is_dir()
        missed = []
        if before:
            DEFAULT_SCANS.mkdir(parents=True, exist_ok=True)
            missed = server.carry_choices(FORMER_SCANS, DEFAULT_SCANS, late)
            if missed:
                print(f"not copied from {FORMER_SCANS}, the next start tries again: {', '.join(missed)}", file=sys.stderr, flush=True)
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        noted = {"not_carried": missed} if missed else {}
        if first:
            jsonfile.change(SETTINGS, "scans", scans_before=str(FORMER_SCANS) if before else "", **noted)
        elif missed != late:
            jsonfile.change(SETTINGS, "not_carried", **noted)
    except OSError as e:  # the folder in use stays in use; the next start tries again
        print(f"the scans folder stays {FORMER_SCANS}: {e}", file=sys.stderr, flush=True)


def scans_folder() -> Path:
    """OPTISCAN_SCANS, else the folder chosen in the settings (if it can be made), else ~/OptiScan."""
    if not os.environ.get("OPTISCAN_SCANS"):
        leave_documents()
    chosen = jsonfile.read(SETTINGS).get("scans")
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


def serve() -> tuple[ThreadingHTTPServer, str]:
    """The editor's server on a thread; returns it and its address."""
    if getattr(sys, "frozen", False):
        server.STATIC = (BUNDLE / "static").resolve()  # resolved: the server compares resolved paths, and the bundle links this folder
        for name in ("libusb-1.0.dylib", "libusb-1.0.so", "libusb-1.0.so.0", "libusb-1.0.dll"):
            bundled = BUNDLE / name
            if bundled.is_file():  # the copy inside the application first
                libusb._LIBUSB_CANDIDATES = (str(bundled), *libusb._LIBUSB_CANDIDATES)
    scans = scans_folder()
    scanner.SCANS = scans
    server.SETTINGS_FILE, server.DEFAULT_SCANS = SETTINGS, DEFAULT_SCANS
    httpd = server.editor(scanner.Station(scans=scans))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    return httpd, f"http://127.0.0.1:{httpd.server_address[1]}/"


def selftest(window) -> None:
    """Opens the newest scan, runs the page's own check and quits; a failure is printed and quits too, so that a run of
    the check never waits for ever."""
    try:
        check(window)
    except Exception as e:
        print("SELFTEST " + json.dumps({"error": f"{type(e).__name__}: {e}"[:300]}), flush=True)
        Closing.allowed = True
        window.destroy()


def check(window) -> None:
    """What selftest does."""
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
        time.sleep(5)  # the page is being replaced: asking it earlier reaches the old one
        # the check draws in the Edit tab's canvas, and the page draws there only while that tab is shown
        for ready, then in (("typeof window.selfCheck === 'function' && !!(window.debug && window.debug.state.scan)", "document.querySelector('#tabs [data-tab=edit]').click()"),
                            ("!!window.debug.geom", "0")):
            for _ in range(120):
                time.sleep(1)
                if window.evaluate_js(ready):
                    break
            window.evaluate_js(then)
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
    """The questions when the window is closed, asked in the page (export.js, window.optiscanClosing). While the scanner
    works: stop it and close? The page answers by calling Api.finish. With only a scan open nothing is asked: the page saves
    the corrections made a moment ago and calls Api.quit."""

    allowed = False  # the page has answered (or there is nothing to ask): the window may close
    finishing = False  # the scanner is being brought to rest, and the window closes after that (finish)


class Api:
    """What the page may call (window.pywebview.api)."""

    def quit(self) -> None:
        Closing.allowed = True
        if webview.windows:
            webview.windows[0].destroy()

    def finish(self) -> None:
        """Stop and close: the window stays until the scanner is at rest, and the page shows what is being done."""
        if not Closing.finishing:
            Closing.finishing = True
            threading.Thread(target=finish, daemon=True).start()


def exported() -> None:
    """Waits for an export that runs: the program ends with its window, and the frames not written yet would be missing."""
    while server.exports.exporting():
        time.sleep(0.2)


def finish() -> None:
    """The scanner brought to rest (Station.release: the job stopped, the frames read whole put together, the holder
    out), an export that runs waited for, then the window closed."""
    try:
        server.Handler.station.release()
        server.Handler.bring_late()  # a scan made meanwhile and not opened yet
    except Exception as e:
        print(f"closing: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
    exported()
    Api().quit()


def leaving() -> None:
    """The page says that the holder comes out and the window closes by itself (export.js)."""
    try:
        webview.windows[0].evaluate_js("window.optiscanLeaving && window.optiscanLeaving()")
    except Exception:
        pass  # a page that cannot say it does not keep the holder in


def on_closing() -> bool:
    """The window is being closed. With the scanner, an export or a dust repair at work or a scan open the close is held back and the page saves what is not saved yet and asks what
    is to become of the work; its answer closes the window (Api.finish, Api.quit). With only a holder in the scanner the
    window closes when it is out. Else the window closes at once."""
    if Closing.allowed:
        return True
    if Closing.finishing:  # the close button pressed again meanwhile
        return False
    try:
        scan, now, work = server.Handler.scan, server.Handler.station.snapshot(), any(server.Handler.work().values())
    except Exception:
        return True
    if scan is None and not now.get("busy") and not work:
        if not (now.get("connected") and now.get("holder")) or now.get("by_hand"):
            return True
        # Cmd+Q ends the program as soon as this says yes, and what main does after the window would never run: the holder
        # would stay in the scanner (issue 29). So it is brought out first, while the page says so.
        Closing.finishing = True
        threading.Thread(target=leaving, daemon=True).start()
        threading.Thread(target=finish, daemon=True).start()
        return False

    def ask() -> None:
        try:
            asked = webview.windows[0].evaluate_js("!!(window.optiscanClosing && window.optiscanClosing())")
        except Exception:
            asked = False
        if not asked:  # the page cannot ask: close as before
            Api().quit()

    threading.Thread(target=ask, daemon=True).start()
    return False


def menu_items(items: list) -> list:
    """Menu actions of (title, what the page is asked for); None is a separator."""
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
    return actions


def menu() -> list:
    """The menus of the menu bar: each item asks the page (settings.js, window.optiscanMenu) to do it, so the page and
    the menu do the same thing. Menu actions run on a thread of their own, so evaluate_js may wait. The Edit menu joins
    the one with Cut, Copy and Paste that pywebview makes on macOS (no_toolbar_items)."""
    return [Menu("Edit", menu_items([("Show Scans Folder in Finder", "scans-show")])),
            Menu("Settings", menu_items([("Settings…", "general")])),  # one window holds the look, the folder, the keys, the panels
            Menu("Help", [*menu_items([("OptiScan Guide", "guide"), None, ("Check for Updates…", "update-check"), ("Report a Problem…", "report"), None,
                                       ("OptiScan on GitHub", "repo"), ("Support OptiScan on Ko-fi", "support")]),
                          MenuSeparator(), MenuAction("Open Source Licences", licences)])]


def licences() -> None:
    """The licences of OptiScan and of what the application carries (packaging/notices.py), in TextEdit."""
    notices = BUNDLE / "THIRD-PARTY-NOTICES.txt"
    if notices.is_file():
        desktop.open_text(notices)
    else:  # run from a checkout: the licence of the project
        desktop.open_text(BUNDLE / "LICENSE")


def no_toolbar_items() -> None:
    """Takes "Show Toolbar" and "Customize Toolbar…" out of the menu bar: the window has no toolbar, and macOS puts
    the two items into the View menu by itself. A View menu left empty goes too. A menu of menu() named as one already
    in the bar (Edit) is put at the end of that one, after a separator, and goes. Run at the start and again when the
    page has loaded (the window's menu bar is in place by then); a second run finds nothing left to do."""
    try:
        from AppKit import NSApp, NSMenuItem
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
        seen = {}
        for top in list(bar.itemArray()) if bar else []:
            sub = top.submenu()
            if sub is None:
                continue
            name = str(sub.title() or top.title())
            if name not in seen:
                seen[name] = sub
                continue
            first = seen[name]
            first.addItem_(NSMenuItem.separatorItem())
            for item in list(sub.itemArray()):
                sub.removeItem_(item)
                first.addItem_(item)
            bar.removeItem_(top)

    AppHelper.callAfter(strip)


def window_size() -> tuple[int, int]:
    """The window's first size: all the screen leaves beside the menu bar and the Dock (a 13-inch MacBook leaves about
    1470 x 860), so that the window opens at the size of the screen. 1500 x 950 when the screen cannot be asked."""
    width, height = 1500, 950
    try:
        import AppKit  # pywebview's Cocoa needs pyobjc, so it is there

        free = AppKit.NSScreen.mainScreen().visibleFrame().size
        width, height = int(free.width), int(free.height)  # pywebview sizes the whole window, its title bar included
    except Exception:
        pass
    return max(MIN_SIZE[0], width), max(MIN_SIZE[1], height)


def window_place() -> tuple[int, int] | tuple[None, None]:
    """Where the window's top left corner goes, from the top left of the screen (as pywebview counts): the corner of
    what the menu bar and the Dock leave free. (None, None) when the screen cannot be asked: pywebview centres it."""
    try:
        import AppKit

        screen = AppKit.NSScreen.mainScreen()
        whole, free = screen.frame(), screen.visibleFrame()
        return int(free.origin.x - whole.origin.x), int(whole.size.height - (free.origin.y - whole.origin.y) - free.size.height)
    except Exception:
        return None, None


MIN_SIZE = (1100, 680)


def choose_in(window, prompt: str) -> str | None:
    """The folder dialog of the application's own window (every system); None when it is closed."""
    picked = window.create_file_dialog(webview.FOLDER_DIALOG)
    return str(picked[0]) if picked else None


def choose_tiff_in(window, prompt: str) -> str | None:
    """The same dialog for a TIFF."""
    picked = window.create_file_dialog(webview.OPEN_DIALOG, file_types=("TIFF (*.tif;*.tiff)",))
    return str(picked[0]) if picked else None


def smoke(url: str) -> int:
    """OPTISCAN_SMOKE: the page and the list of scans asked of the server, without a window."""
    import urllib.request

    page = urllib.request.urlopen(url).read()
    scans = json.loads(urllib.request.urlopen(url + "api/scans").read())
    ok = b"OptiScan" in page
    if desktop.WINDOWS:
        import webview.platforms.winforms  # noqa: F401  (loads .NET, which fails when its libraries are blocked)
    print(f"SMOKE {'ok' if ok else 'failed'}: page {len(page)} bytes, {len(scans)} scans, log {support.LOGS}", flush=True)
    return 0 if ok else 1


def trial() -> str:
    """The steps a trial build may send to a scanner the driver is not proven on (TRIAL of packaging/macos/build.sh and
    packaging/build.py), put where the driver looks for them unless the run names its own. "" in a usual build."""
    from optiscan.plustek import models
    try:
        named = (BUNDLE / "trial.txt").read_text().strip() if getattr(sys, "frozen", False) else ""
    except OSError:
        named = ""
    if named:
        os.environ.setdefault(models.TRIAL_VARIABLE, named)
    return named


def main() -> int:
    support.start_log()
    named = trial()
    if named:
        print(f"trial build: may send {named} to a scanner the driver is not proven on", flush=True)  # the log file of desktop.logs_dir(): the app has no terminal, and a report is made of it
    if desktop.WINDOWS and getattr(sys, "frozen", False):
        desktop.unblock(BUNDLE)
    httpd, url = serve()
    if os.environ.get("OPTISCAN_SMOKE"):
        code = smoke(url)
        httpd.shutdown()
        return code
    width, height = window_size()
    x, y = window_place()
    window = webview.create_window(f"NordicLab {NAME}", url, width=width, height=height, x=x, y=y, min_size=MIN_SIZE, confirm_close=False, menu=menu(), js_api=Api(),
                                   background_color="#282828")  # --bg of app/static/shared/look.css: no white window before the page is drawn
    window.events.closing += on_closing
    window.events.loaded += no_toolbar_items  # the window's own menu bar is set once it is shown: tidied after that
    desktop.CHOOSER = lambda prompt: choose_in(window, prompt)
    desktop.FILE_CHOOSER = lambda prompt: choose_tiff_in(window, prompt)
    asleep = desktop.on_sleep(server.Handler.station.falls_asleep)  # noqa: F841  (kept until the program ends)
    storage = desktop.web_storage_dir()
    storage.mkdir(parents=True, exist_ok=True)
    if os.environ.get("OPTISCAN_SELFTEST"):
        webview.start(selftest, window, private_mode=False, storage_path=str(storage))
    else:
        try:
            webview.start(no_toolbar_items, private_mode=False, storage_path=str(storage))
        except Exception:
            if not desktop.WINDOWS or window.events.shown.is_set():
                raise
            desktop.CHOOSER = desktop.FILE_CHOOSER = None  # there is no window to show its dialogs
            desktop.in_browser(url, lambda: server.Handler.station.snapshot()["busy"] is not None, server.exports.exporting)
    try:
        server.Handler.station.release()  # a job stopped, the holder home, then out all the way (Station.release)
        server.Handler.bring_late()
    except Exception:
        pass
    httpd.shutdown()
    # The window is gone and nothing is left to do. A thread of the webview that answered a call of the page (Api.quit
    # after "Delete the project?") can wait for the closed window for ever, and the interpreter would wait for it.
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    multiprocessing.freeze_support()  # a process of app/scanning/ahead.py starts this same program: it does its work here and never gets to main
    sys.exit(main())
