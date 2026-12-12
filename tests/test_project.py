"""Deleting the project (app/server.py project_info, delete_project): only the scan open, by its name, directly inside the
scans folder, with the scanner idle and no exported files inside. Temporary folders only."""

import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "app"))
import server  # noqa: E402
server.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
server.BACKGROUND = False  # and without work done ahead in a thread


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scans = Path(self.tmp.name) / "scans"
        self.open = self.make(self.scans / "20261212-100000")
        self.other = self.make(self.scans / "20261212-110000")

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def make(folder: Path) -> Path:
        (folder / "app-cache").mkdir(parents=True)
        (folder / "pass.raw").write_bytes(b"x" * 1000)
        (folder / "app-cache" / "meta.json").write_text("{}")
        return folder

    def test_the_info_names_the_folder_and_its_size(self):
        info = server.project_info(self.open, self.scans)
        self.assertEqual((info["name"], info["folder"], info["bytes"], info["exports_inside"]), (self.open.name, str(self.open), 1002, False))

    def test_it_deletes_the_scan_open_and_only_that(self):
        status, doc = server.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual((status, doc), (200, {"deleted": self.open.name}))
        self.assertFalse(self.open.exists())
        self.assertTrue((self.other / "pass.raw").exists())

    def test_a_wrong_name_deletes_nothing(self):
        for name in (None, "", self.other.name, "x", self.open.name + "/"):
            self.assertEqual(server.delete_project(self.open, name, self.scans, None)[0], 400, name)
        self.assertTrue(self.open.exists() and self.other.exists())

    def test_no_scan_open_deletes_nothing(self):
        self.assertEqual(server.delete_project(None, self.open.name, self.scans, None)[0], 400)
        self.assertTrue(self.open.exists())

    def test_a_folder_outside_the_scans_folder_or_deeper_is_refused(self):
        elsewhere = self.make(Path(self.tmp.name) / "elsewhere" / "20261212-120000")
        deeper = self.make(self.scans / "group" / "20261212-130000")
        for folder in (elsewhere, deeper, self.scans, Path(self.tmp.name)):
            self.assertEqual(server.delete_project(folder, folder.name, self.scans, None)[0], 400, str(folder))
            self.assertTrue(folder.exists())
        link = self.scans / "20261212-140000"
        link.symlink_to(elsewhere, target_is_directory=True)  # a link into another folder is not a scan of this one
        self.assertEqual(server.delete_project(link, link.name, self.scans, None)[0], 400)
        self.assertTrue((elsewhere / "pass.raw").exists())

    def test_a_busy_scanner_is_refused(self):
        status, doc = server.delete_project(self.open, self.open.name, self.scans, "scan")
        self.assertEqual(status, 409)
        self.assertIn("busy", doc["error"])
        self.assertTrue(self.open.exists())

    def test_exported_files_inside_keep_the_project(self):
        export = self.open / "export" / "jpeg"
        export.mkdir(parents=True)
        self.assertFalse(server.project_info(self.open, self.scans)["exports_inside"])  # an empty folder holds no export
        (export / "frame-1.jpg").write_bytes(b"jpg")
        self.assertTrue(server.project_info(self.open, self.scans)["exports_inside"])
        status, doc = server.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual(status, 409)
        self.assertIn("Exported files", doc["error"])
        self.assertTrue((export / "frame-1.jpg").exists())

    def test_a_folder_chosen_for_the_export_inside_the_scan_keeps_it_too(self):
        chosen = self.open / "mine"
        chosen.mkdir()
        (self.scans / server.PREFS_FILE).write_text(json.dumps({"export": {"targets": [{"on": True, "format": "jpeg", "folder": str(chosen)}]}}))
        self.assertTrue(server.project_info(self.open, self.scans)["exports_inside"])
        self.assertEqual(server.delete_project(self.open, self.open.name, self.scans, None)[0], 409)
        self.assertFalse(server.project_info(self.other, self.scans)["exports_inside"])  # a folder in another scan is no concern of this one
        outside = Path(self.tmp.name) / "exports"
        outside.mkdir()
        (self.scans / server.PREFS_FILE).write_text(json.dumps({"export": {"targets": [{"folder": str(outside)}]}}))
        self.assertEqual(server.delete_project(self.open, self.open.name, self.scans, None)[0], 200)


if __name__ == "__main__":
    unittest.main()
