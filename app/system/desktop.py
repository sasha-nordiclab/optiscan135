"""What the editor asks of the operating system, on macOS, Linux and Windows: a dialog to choose a folder or a file, a folder or
file shown in the file manager, a text file opened, a folder put into the Trash, and where the log and the settings of the application live.

The application (packaging/optiscan_app.py) sets CHOOSER and FILE_CHOOSER to the dialogs of its own window, which work on every system;
the editor run from a checkout has no window of its own and falls back on what the system offers (AppleScript on
macOS, zenity or kdialog on Linux, PowerShell on Windows).
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import threading
from pathlib import Path

MAC, WINDOWS = sys.platform == "darwin", sys.platform == "win32"
NAME = "OptiScan 135"
FILE_MANAGER = "Finder" if MAC else "Explorer" if WINDOWS else "the file manager"
TRASH = "Recycle Bin" if WINDOWS else "Trash"  # what the system calls it

# A function (prompt) -> str | None of the application's window: the folder picked, None when the dialog was closed.
CHOOSER = None
FILE_CHOOSER = None  # the same for a TIFF


class NoDialog(Exception):
    """This system offers no dialog to choose a folder or a file (a Linux without zenity or kdialog, and no application window)."""


def choose_tiff(prompt: str) -> Path | None:
    """The TIFF the person picks in a dialog, None when they close it. The dialogs of Windows and Linux were not tried."""
    if FILE_CHOOSER is not None:
        picked = FILE_CHOOSER(prompt)
    elif MAC:
        picked = _picked(["osascript", "-e", f'POSIX path of (choose file with prompt "{prompt}" of type {{"public.tiff"}})'])
    elif WINDOWS:
        picked = _picked(_powershell(f"$d = New-Object System.Windows.Forms.OpenFileDialog; $d.Title = '{prompt}'; "
                                     "$d.Filter = 'TIFF|*.tif;*.tiff'; if ($d.ShowDialog() -eq 'OK') { $d.FileName }"), encoding="utf-8-sig", errors="replace")
    elif shutil.which("zenity"):
        picked = _picked(["zenity", "--file-selection", f"--title={prompt}", "--file-filter=TIFF | *.tif *.tiff"])
    elif shutil.which("kdialog"):
        picked = _picked(["kdialog", "--getopenfilename", str(Path.home()), "*.tif *.tiff | TIFF", "--title", prompt])
    else:
        raise NoDialog("No dialog to choose a file here: install zenity")
    return Path(picked) if picked else None


def _picked(command: list, **how) -> str | None:
    """What a dialog that is a program of its own says was picked."""
    done = subprocess.run(command, capture_output=True, text=True, **how)
    return done.stdout.strip() if done.returncode == 0 else None


def _powershell(script: str) -> list:
    return ["powershell", "-NoProfile", "-STA", "-Command",
            "[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; "  # else a name with an umlaut comes in another code page than Python reads
            "Add-Type -AssemblyName System.Windows.Forms; " + script]


def choose_folder(prompt: str) -> Path | None:
    """The folder the person picks in a dialog, None when they close it."""
    if CHOOSER is not None:
        picked = CHOOSER(prompt)
    elif MAC:
        picked = _picked(["osascript", "-e", f'POSIX path of (choose folder with prompt "{prompt}")'])
    elif WINDOWS:
        picked = _picked(_powershell(f"$d = New-Object System.Windows.Forms.FolderBrowserDialog; $d.Description = '{prompt}'; "
                                     "if ($d.ShowDialog() -eq 'OK') { $d.SelectedPath }"), encoding="utf-8-sig", errors="replace")
    elif shutil.which("zenity"):
        picked = _picked(["zenity", "--file-selection", "--directory", f"--title={prompt}"])
    elif shutil.which("kdialog"):
        picked = _picked(["kdialog", "--getexistingdirectory", str(Path.home()), "--title", prompt])
    else:
        raise NoDialog("No dialog to choose a folder here: install zenity, or type the path")
    if not picked:
        return None
    return Path(picked.rstrip("/\\") or "/")


class NoTrash(Exception):
    """The system did not take it into its Trash; the text says why. It lies where it was."""


def to_trash(path: Path) -> None:
    """Puts a file or folder into the system's Trash, from where the person can take it back. Raises NoTrash when that did not
    happen (a disk without a Trash, a system without the means): nothing is ever deleted here in its place. Windows itself asks
    the person before it deletes for good what is too large for its Recycle Bin. Tried on macOS only."""
    path = Path(path).absolute()
    if WINDOWS:
        why = _recycle(path)
    elif MAC:
        why = _trash_of_a_mac(path)
    elif shutil.which("gio"):
        why = _told(["gio", "trash", str(path)])
    else:
        why = "install gio (glib) for a Trash"
    if why or os.path.lexists(path):
        raise NoTrash(why or "the system left it where it was")


def _told(command: list) -> str:
    """Runs a program of the system: "" when it did its work, else what it said."""
    try:
        done = subprocess.run(command, capture_output=True, text=True, errors="replace", check=False)
    except OSError as e:
        return str(e.strerror or e)
    return "" if done.returncode == 0 else " ".join(done.stderr.split()) or f"{Path(command[0]).name} ended with {done.returncode}"


def _trash_of_a_mac(path: Path) -> str:
    try:
        from Foundation import NSURL, NSFileManager
    except ImportError:  # run from a checkout without pyobjc: the program macOS has for it since 15
        return _told(["/usr/bin/trash", str(path)])
    done, _, error = NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_(NSURL.fileURLWithPath_(str(path)), None, None)
    return "" if done else str(error.localizedDescription()) if error is not None else "macOS did not say why"


def _recycle(path: Path) -> str:
    import ctypes
    from ctypes import wintypes

    class Operation(ctypes.Structure):  # SHFILEOPSTRUCTW of a 64-bit Windows
        _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p), ("pTo", ctypes.c_void_p), ("fFlags", ctypes.c_uint16),
                    ("fAnyOperationsAborted", wintypes.BOOL), ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", ctypes.c_void_p)]

    names = ctypes.create_unicode_buffer(str(path), len(str(path)) + 2)  # a list of names, ended by an empty one
    delete, undo, quiet, warn = 3, 0x40, 0x04 | 0x10 | 0x400, 0x4000  # FO_DELETE; FOF_ALLOWUNDO; _SILENT, _NOCONFIRMATION, _NOERRORUI; _WANTNUKEWARNING
    what = Operation(None, delete, ctypes.addressof(names), None, undo | quiet | warn, 0, None, None)
    said = ctypes.windll.shell32.SHFileOperationW(ctypes.byref(what))
    return f"Windows says {said:#x}" if said else "it was not agreed to" if what.fAnyOperationsAborted else ""


def _start(target: str) -> None:
    if WINDOWS:
        os.startfile(target)  # noqa: S606 (a folder or file of the person's own)
    else:
        subprocess.run(["open" if MAC else "xdg-open", target], check=False)


def unblock(folder: Path) -> None:
    """Windows marks every file of a downloaded archive as coming from the internet, and .NET refuses to load a marked
    library, so that no window could open. Takes the mark off the application's own libraries."""
    for path in folder.rglob("*.dll"):
        try:
            os.remove(f"{path}:Zone.Identifier")
        except OSError:  # not marked, or the folder cannot be changed
            pass


def in_browser(url: str, busy, exporting=lambda: False) -> None:
    """For a Windows where the window cannot open: the page in the person's browser, and a small message that closes the
    application, but not while busy() says that the scanner is at work or exporting() that files are being written."""
    import ctypes

    _start(url)
    text = f"{NAME} is open in your browser.\n\nKeep this message open while you work. Press OK when you have finished: it closes {NAME}."
    while True:
        ctypes.windll.user32.MessageBoxW(None, text, NAME, 0x40)
        if busy():
            text = "The scanner is still working. Wait until it has finished, or stop it in your browser, then press OK."
        elif exporting():
            text = "Frames are still being exported. Wait until the export has finished, then press OK."
        else:
            return


class Awake:
    """Keeps the computer from going to sleep by itself while the scanner works (app/scanning/scanner.py, Station.awake): asleep
    it answers no USB, and what the scanner does with a pass under way then is not known. The display may still go
    dark, and closing the lid still sends a laptop to sleep (on_sleep).

    macOS: `caffeinate`, which ends with this process whatever becomes of it (-w). Linux: `systemd-inhibit` holding
    a `tail` that ends the same way; nothing where there is no systemd. Windows: a state of the calling thread, so
    keep() is always called from the same one (the station's worker). Tried on macOS only."""

    ES_CONTINUOUS, ES_SYSTEM_REQUIRED = 0x80000000, 0x00000001

    def __init__(self):
        self._on, self._held = False, None

    @staticmethod
    def command() -> list | None:
        """The program that keeps this computer awake for as long as it runs, None when there is none."""
        me = str(os.getpid())
        if MAC:
            return ["/usr/bin/caffeinate", "-i", "-w", me]
        if shutil.which("systemd-inhibit"):
            return ["systemd-inhibit", "--what=idle:sleep", f"--who={NAME}", "--why=The scanner is working", "--mode=block",
                    "tail", f"--pid={me}", "-f", "/dev/null"]
        return None

    def keep(self, on: bool) -> None:
        """Awake from now on, or no longer. Asked again for what already is, it does nothing."""
        if on == self._on:
            return
        self._on = on
        if WINDOWS:
            import ctypes

            ctypes.windll.kernel32.SetThreadExecutionState(ctypes.c_uint(self.ES_CONTINUOUS | (self.ES_SYSTEM_REQUIRED if on else 0)))
        elif on:
            command = self.command()
            if command:
                self._held = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        elif self._held is not None:
            held, self._held = self._held, None
            held.terminate()
            held.wait(5)


_activity = None  # held for as long as the program runs


def no_nap() -> None:
    """Asks macOS not to slow the program down while its window is hidden (App Nap): work goes on there, and a repair took
    26 s and more where it takes 9 (2026-12-25). When nothing is being done this costs nothing. The computer may still
    go to sleep; Awake sees to that while the scanner works. Nothing on other systems."""
    global _activity
    if not MAC or _activity is not None:
        return
    try:
        from Foundation import NSProcessInfo
    except ImportError:  # run from a checkout without pyobjc: a plain process is not put to nap
        return
    allowing_sleep = 0x00FFFFFF & ~(1 << 20)  # NSActivityUserInitiatedAllowingIdleSystemSleep
    _activity = NSProcessInfo.processInfo().beginActivityWithOptions_reason_(allowing_sleep, "Scans are read and worked on in the background")


def _attribute(path: Path, name: str) -> bytes | None:
    """The extended attribute `name` of `path` on a Mac (Python has no call for it there), None without one."""
    import ctypes

    libc = ctypes.CDLL(None, use_errno=True)
    libc.getxattr.restype = ctypes.c_ssize_t
    libc.getxattr.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_uint32, ctypes.c_int]
    value = ctypes.create_string_buffer(1024)
    size = libc.getxattr(os.fsencode(path), name.encode(), value, len(value), 0, 0)
    return value.raw[:size] if size >= 0 else None


def cloud_of(folder: Path) -> str:
    """The service that keeps `folder` on a Mac and may take the contents of its files off the disk to make room, "" when
    none does: iCloud Drive with "Optimise Mac Storage" on, or another one's folder. Told by where the folder lies, and by
    the mark macOS puts on a folder it keeps (Documents and Desktop in iCloud; the mark is as sipkewoudstra read it on
    macOS 14, issue 31, not seen on another Mac)."""
    if not MAC:
        return ""
    folder, library = Path(folder).resolve(), Path.home().resolve() / "Library"
    found = ""
    if folder.is_relative_to(library / "Mobile Documents"):
        found = "iCloud Drive"
    elif folder.is_relative_to(library / "CloudStorage"):
        found = "a cloud service"
    else:
        for place in (folder, *folder.parents):
            mark = _attribute(place, "com.apple.file-provider-domain-id")
            if mark:
                found = "iCloud Drive" if b"CloudDocs" in mark else "a cloud service"
                break
    if found == "iCloud Drive":
        try:
            said = subprocess.run(["/usr/bin/defaults", "read", "com.apple.bird", "optimize-storage"], capture_output=True, text=True, timeout=5)
            if said.returncode == 0 and said.stdout.strip() == "0":
                return ""  # everything stays on this disk
        except (OSError, subprocess.SubprocessError):
            pass
    return found


def on_sleep(call) -> object | None:
    """call() before this Mac goes to sleep (the lid closed, Sleep chosen); the system waits for it, half a minute at the
    most. Called in the main thread of the application, whose window brings AppKit with it. Returns what is to be kept
    for as long as the calls are wanted, None where there is no such notice."""
    if not MAC:
        return None
    try:
        import AppKit
    except ImportError:  # the editor run from a checkout
        return None
    centre = AppKit.NSWorkspace.sharedWorkspace().notificationCenter()
    return centre.addObserverForName_object_queue_usingBlock_(AppKit.NSWorkspaceWillSleepNotification, None, None, lambda notice: call())


NOTIFY_AFTER = 20.0  # seconds: the end of work that took less was watched, and is not told


def notifies() -> bool:
    """Whether this system can show a notification of ours: a Mac, and a Linux with notify-send. Not Windows yet."""
    return MAC or (not WINDOWS and shutil.which("notify-send") is not None)


def notify(text: str) -> None:
    """A notification of the system, for the person who went to do something else. A Mac shows it as Script Editor's
    (osascript; the words go as an argument, not into the script). Nothing is raised and nothing waits for it."""
    if not notifies():
        return
    command = (["osascript", "-e", "on run argv", "-e", f'display notification (item 1 of argv) with title "{NAME}"', "-e", "end run", text]
               if MAC else ["notify-send", "--app-name", NAME, "--", NAME, text])

    def show() -> None:
        try:
            subprocess.run(command, capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
    threading.Thread(target=show, daemon=True, name="notify").start()


def folder_text(path: Path, home: Path | None = None) -> str:
    """The folder as the person is shown it, with the home folder written as ~. The two are compared as paths, so that
    the separators of Windows and its indifference to the case of names are those of the system."""
    home = Path.home() if home is None else home
    if home.parent == home or not path.is_relative_to(home):  # no home folder of its own (a service on Linux): as it is
        return str(path)
    return str(type(path)("~", path.relative_to(home)))


def show_folder(path: Path) -> None:
    """Show a folder in the file manager: on a Mac and on Windows selected in the folder it lies in, as show_file does.
    Not the plain `open` of a Mac nor os.startfile: both act like a double click, so a folder that is an application,
    or a file that took the folder's place after it was looked at, would be started and not shown."""
    if MAC or WINDOWS:
        show_file(path)
    else:
        _start(str(path))


def show_file(path: Path) -> None:
    """Show a file in its folder, selected where the file manager can do that."""
    if MAC:
        subprocess.run(["open", "-R", str(path)], check=False)
    elif WINDOWS:
        subprocess.run(["explorer", f"/select,{path}"], check=False)
    else:
        _start(str(Path(path).parent))


def open_text(path: Path) -> None:
    """Open a text file in the system's text editor."""
    if MAC:
        subprocess.run(["open", "-e", str(path)], check=False)
    else:
        _start(str(path))


def logs_dir() -> Path:
    """~/Library/Logs/OptiScan 135, %LOCALAPPDATA%/OptiScan 135/Logs, $XDG_STATE_HOME/optiscan-135/logs."""
    if MAC:
        return Path.home() / "Library" / "Logs" / NAME
    if WINDOWS:
        return Path(os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local") / NAME / "Logs"
    return Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "optiscan-135" / "logs"


def settings_dir() -> Path:
    """~/Library/Application Support/OptiScan 135, %APPDATA%/OptiScan 135, $XDG_CONFIG_HOME/optiscan-135."""
    if MAC:
        return Path.home() / "Library" / "Application Support" / NAME
    if WINDOWS:
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "optiscan-135"


def web_storage_dir() -> Path:
    """Where the window keeps the page's storage (macOS: as before, ~/Library/Application Support/OptiScan)."""
    if MAC:
        return Path.home() / "Library" / "Application Support" / "OptiScan"
    return settings_dir() / "web"
