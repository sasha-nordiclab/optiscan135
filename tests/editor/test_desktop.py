"""app/system/desktop.py: what the editor asks of the system, never a real dialog or file manager in the tests."""
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.system import desktop


class ChooseFolderTests(unittest.TestCase):
    def tearDown(self):
        desktop.CHOOSER = None

    def test_the_window_dialog_comes_first(self):
        desktop.CHOOSER = lambda prompt: "/some/folder/"
        with mock.patch.object(desktop.subprocess, "run") as run:
            self.assertEqual(desktop.choose_folder("Pick"), Path("/some/folder"))
            run.assert_not_called()

    def test_a_closed_dialog_is_none(self):
        desktop.CHOOSER = lambda prompt: None
        self.assertIsNone(desktop.choose_folder("Pick"))

    def test_applescript_on_a_mac(self):
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False), mock.patch.object(desktop.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="/Users/x/Scans/\n")
            self.assertEqual(desktop.choose_folder("Pick"), Path("/Users/x/Scans"))
            self.assertEqual(run.call_args[0][0][:2], ["osascript", "-e"])
            run.return_value = mock.Mock(returncode=1, stdout="")
            self.assertIsNone(desktop.choose_folder("Pick"))

    def test_powershell_on_windows(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=True), mock.patch.object(desktop.subprocess, "run") as run:
            run.return_value = mock.Mock(returncode=0, stdout="C:\\\\Scans\\r\\n")
            self.assertIsNotNone(desktop.choose_folder("Pick"))
            self.assertEqual(run.call_args[0][0][0], "powershell")
            self.assertIn("OutputEncoding = [System.Text.Encoding]::UTF8", run.call_args[0][0][-1])  # both ends in one encoding
            self.assertEqual(run.call_args[1]["encoding"], "utf-8-sig")

    def test_linux_uses_zenity_or_says_there_is_no_dialog(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=False), mock.patch.object(desktop.subprocess, "run") as run:
            with mock.patch.object(desktop.shutil, "which", side_effect=lambda n: "/usr/bin/zenity" if n == "zenity" else None):
                run.return_value = mock.Mock(returncode=0, stdout="/home/x/Scans\n")
                self.assertEqual(desktop.choose_folder("Pick"), Path("/home/x/Scans"))
                self.assertEqual(run.call_args[0][0][0], "zenity")
            with mock.patch.object(desktop.shutil, "which", return_value=None), self.assertRaises(desktop.NoDialog):
                desktop.choose_folder("Pick")


class ChooseTiffTests(unittest.TestCase):
    """The dialog for a TIFF Pack to open."""

    def tearDown(self):
        desktop.FILE_CHOOSER = None

    def test_the_window_dialog_comes_first(self):
        with mock.patch.object(desktop.subprocess, "run") as run:
            for picked, path in (("/some/a.tif", Path("/some/a.tif")), (None, None)):
                desktop.FILE_CHOOSER = lambda prompt, picked=picked: picked
                self.assertEqual(desktop.choose_tiff("Pick"), path)
            run.assert_not_called()

    def test_each_system_has_its_own(self):
        for mac, windows, program in ((True, False, "osascript"), (False, True, "powershell"), (False, False, "zenity")):
            with mock.patch.multiple(desktop, MAC=mac, WINDOWS=windows), mock.patch.object(desktop.subprocess, "run") as run, \
                    mock.patch.object(desktop.shutil, "which", side_effect=lambda name: name if name == "zenity" else None):
                run.return_value = mock.Mock(returncode=0, stdout="/x/a.tif\n")
                self.assertEqual(desktop.choose_tiff("Pick"), Path("/x/a.tif"))
                self.assertEqual(run.call_args[0][0][0], program)
                self.assertRegex(run.call_args[0][0][-1], "tif")  # only such files are offered
                run.return_value = mock.Mock(returncode=1, stdout="")
                self.assertIsNone(desktop.choose_tiff("Pick"))
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=False), mock.patch.object(desktop.shutil, "which", return_value=None), \
                self.assertRaises(desktop.NoDialog):
            desktop.choose_tiff("Pick")


class TrashTests(unittest.TestCase):
    """The means of each system asked as it wants to be; nothing is put into a real Trash."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scan = Path(tmp.name) / "20261212-100000"
        self.scan.mkdir()

    def gone(self, *args, **kwargs):
        self.scan.rmdir()
        return mock.Mock(returncode=0, stderr="")

    def test_a_mac_with_and_without_pyobjc(self):
        manager = mock.MagicMock()
        put = manager.NSFileManager.defaultManager().trashItemAtURL_resultingItemURL_error_
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False), mock.patch.object(desktop.subprocess, "run") as run:
            with mock.patch.dict(sys.modules, {"Foundation": manager}):
                put.side_effect = lambda *a: (False, None, mock.Mock(localizedDescription=lambda: "no Trash on this disk"))
                with self.assertRaisesRegex(desktop.NoTrash, "no Trash on this disk"):
                    desktop.to_trash(self.scan)
                put.side_effect = lambda *a: (self.gone(), None, None)
                desktop.to_trash(self.scan)
                self.assertEqual(manager.NSURL.fileURLWithPath_.call_args[0][0], str(self.scan))
                run.assert_not_called()
            self.scan.mkdir()
            with mock.patch.dict(sys.modules, {"Foundation": None}):
                run.side_effect = self.gone
                desktop.to_trash(self.scan)
                self.assertEqual(run.call_args[0][0], ["/usr/bin/trash", str(self.scan)])
                run.side_effect = FileNotFoundError(2, "No such file or directory")  # a macOS before 15
                self.scan.mkdir()
                with self.assertRaisesRegex(desktop.NoTrash, "No such file"):
                    desktop.to_trash(self.scan)

    def test_linux_asks_gio_or_leaves_it(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=False), mock.patch.object(desktop.subprocess, "run") as run:
            with mock.patch.object(desktop.shutil, "which", return_value=None), self.assertRaisesRegex(desktop.NoTrash, "gio"):
                desktop.to_trash(self.scan)
            run.assert_not_called()
            with mock.patch.object(desktop.shutil, "which", return_value="/usr/bin/gio"):
                run.return_value = mock.Mock(returncode=1, stderr="gio: Trashing on system internal mounts is not supported\n")
                with self.assertRaisesRegex(desktop.NoTrash, "not supported"):
                    desktop.to_trash(self.scan)
                run.return_value = mock.Mock(returncode=0, stderr="")  # it says yes, and the folder is there still
                with self.assertRaises(desktop.NoTrash):
                    desktop.to_trash(self.scan)
                run.side_effect = self.gone
                desktop.to_trash(self.scan)
                self.assertEqual(run.call_args[0][0], ["gio", "trash", str(self.scan)])

    def test_windows_is_asked_to_keep_it_and_to_warn_before_it_cannot(self):
        import ctypes
        asked = []

        def operation(at, said=0, no=False):
            what = at._obj
            asked.append((what.wFunc, what.fFlags, ctypes.wstring_at(what.pFrom, len(str(self.scan)) + 2)))
            if no:
                what.fAnyOperationsAborted = 1
            elif not said:
                self.gone()
            return said

        shell = mock.Mock()
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=True), mock.patch.object(ctypes, "windll", mock.Mock(shell32=shell), create=True):
            for how, words in (({"said": 0x78}, "0x78"), ({"no": True}, "not agreed")):
                shell.SHFileOperationW.side_effect = lambda at, how=how: operation(at, **how)
                with self.assertRaisesRegex(desktop.NoTrash, words):
                    desktop.to_trash(self.scan)
                self.assertTrue(self.scan.exists())
            shell.SHFileOperationW.side_effect = operation
            desktop.to_trash(self.scan)
        self.assertEqual(asked[-1], (3, 0x4454, str(self.scan) + "\0\0"))  # FO_DELETE; ALLOWUNDO, WANTNUKEWARNING and no other question; a list of one


class AwakeTests(unittest.TestCase):
    """The computer kept from sleeping while the scanner works; no program is started and no state set here."""

    def test_a_mac_holds_one_program_that_ends_with_this_one(self):
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False), mock.patch.object(desktop.subprocess, "Popen") as popen:
            awake = desktop.Awake()
            awake.keep(False)
            popen.assert_not_called()
            awake.keep(True)
            awake.keep(True)
            popen.assert_called_once()
            self.assertEqual(popen.call_args[0][0], ["/usr/bin/caffeinate", "-i", "-w", str(os.getpid())])
            awake.keep(False)
            popen.return_value.terminate.assert_called_once()
            awake.keep(True)
            self.assertEqual(popen.call_count, 2)

    def test_linux_with_and_without_systemd(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=False), mock.patch.object(desktop.subprocess, "Popen") as popen:
            with mock.patch.object(desktop.shutil, "which", return_value=None):
                awake = desktop.Awake()
                awake.keep(True)
                awake.keep(False)
                popen.assert_not_called()
            with mock.patch.object(desktop.shutil, "which", return_value="/usr/bin/systemd-inhibit"):
                desktop.Awake().keep(True)
                command = popen.call_args[0][0]
                self.assertEqual(command[0], "systemd-inhibit")
                self.assertIn(f"--pid={os.getpid()}", command)

    def test_windows_sets_and_clears_the_state_of_the_thread(self):
        import ctypes
        kernel = mock.Mock()
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=True), \
                mock.patch.object(ctypes, "windll", mock.Mock(kernel32=kernel), create=True):
            awake = desktop.Awake()
            awake.keep(True)
            awake.keep(False)
        self.assertEqual([c[0][0].value for c in kernel.SetThreadExecutionState.call_args_list], [0x80000001, 0x80000000])


class SleepTests(unittest.TestCase):
    def test_a_mac_calls_before_it_sleeps(self):
        appkit, called = mock.MagicMock(), []
        with mock.patch.object(desktop, "MAC", True), mock.patch.dict(sys.modules, {"AppKit": appkit}):
            self.assertIsNotNone(desktop.on_sleep(lambda: called.append(1)))
        add = appkit.NSWorkspace.sharedWorkspace().notificationCenter().addObserverForName_object_queue_usingBlock_
        add.call_args[0][3]("the notice")
        self.assertEqual(called, [1])

    def test_nothing_elsewhere_or_without_a_window(self):
        with mock.patch.object(desktop, "MAC", False):
            self.assertIsNone(desktop.on_sleep(print))
        with mock.patch.object(desktop, "MAC", True), mock.patch.dict(sys.modules, {"AppKit": None}):
            self.assertIsNone(desktop.on_sleep(print))


class ShowFolderTests(unittest.TestCase):
    """Showing a folder must never start anything: the folder may be one another program named, and it may have been
    changed since it was looked at."""

    def test_a_mac_reveals_the_folder_and_does_not_open_it(self):
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False), mock.patch.object(desktop.subprocess, "run") as run:
            desktop.show_folder(Path("/Users/x/Scans"))
        self.assertEqual(run.call_args[0][0], ["open", "-R", str(Path("/Users/x/Scans"))])

    def test_windows_selects_the_folder_and_starts_no_file(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=True), mock.patch.object(desktop.subprocess, "run") as run, \
                mock.patch.object(desktop.os, "startfile", create=True) as start:
            desktop.show_folder(Path("C:/Scans"))
        start.assert_not_called()
        self.assertEqual(run.call_args[0][0], ["explorer", f"/select,{Path('C:/Scans')}"])


class PlacesTests(unittest.TestCase):
    def test_the_mac_keeps_its_folders(self):
        with mock.patch.multiple(desktop, MAC=True, WINDOWS=False):
            self.assertEqual(desktop.logs_dir(), Path.home() / "Library" / "Logs" / "OptiScan 135")
            self.assertEqual(desktop.settings_dir(), Path.home() / "Library" / "Application Support" / "OptiScan 135")
            self.assertEqual(desktop.web_storage_dir(), Path.home() / "Library" / "Application Support" / "OptiScan")

    def test_linux_follows_xdg(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=False), \
                mock.patch.dict(desktop.os.environ, {"XDG_STATE_HOME": "/s", "XDG_CONFIG_HOME": "/c"}):
            self.assertEqual(desktop.logs_dir(), Path("/s/optiscan-135/logs"))
            self.assertEqual(desktop.settings_dir(), Path("/c/optiscan-135"))

    def test_windows_uses_appdata(self):
        with mock.patch.multiple(desktop, MAC=False, WINDOWS=True), \
                mock.patch.dict(desktop.os.environ, {"LOCALAPPDATA": "/L", "APPDATA": "/R"}):
            self.assertEqual(desktop.logs_dir(), Path("/L/OptiScan 135/Logs"))
            self.assertEqual(desktop.settings_dir(), Path("/R/OptiScan 135"))


class BlockedLibraryTests(unittest.TestCase):
    def test_takes_the_mark_off_libraries_only(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("a.dll", "b.txt"):
                Path(d, name).write_text("x")
                Path(d, f"{name}:Zone.Identifier").write_text("mark")
            desktop.unblock(Path(d))
            desktop.unblock(Path(d))  # nothing marked any more
            self.assertEqual(Path(d, "a.dll").read_text(), "x")
            self.assertFalse(Path(d, "a.dll:Zone.Identifier").exists())
            self.assertTrue(Path(d, "b.txt:Zone.Identifier").exists())

    def test_the_browser_stays_while_the_scanner_works(self):
        box, busy = mock.Mock(), mock.Mock(side_effect=[True, False])
        with mock.patch("ctypes.windll", mock.Mock(user32=mock.Mock(MessageBoxW=box)), create=True), \
                mock.patch.object(desktop, "_start") as start:
            desktop.in_browser("http://127.0.0.1:1/", busy)
        start.assert_called_once_with("http://127.0.0.1:1/")
        self.assertEqual(box.call_count, 2)


if __name__ == "__main__":
    unittest.main()
