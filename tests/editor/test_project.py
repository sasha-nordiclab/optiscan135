"""Deleting the project (app/scans/projects.py project_info, delete_project): only the scan open, by its name, directly inside the
scans folder, with the scanner idle and no exported files inside; into the Trash, here a folder of the test's own. Temporary folders only."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app.scanning import scanner
from app.scans import openscan, projects
from app.system import desktop

openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread


def folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


class Project(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.scans = Path(self.tmp.name).resolve() / "scans"  # resolved, as the folder of a scan open is kept (a Mac's temporary folder lies behind a link)
        self.open = self.make(self.scans / "20261212-100000")
        self.other = self.make(self.scans / "20261212-110000")
        self.trash = Path(self.tmp.name).resolve() / "trash"
        self.trash.mkdir()
        put = mock.patch.object(desktop, "to_trash", lambda path: path.rename(self.trash / path.name))
        put.start()
        self.addCleanup(put.stop)

    def tearDown(self):
        self.tmp.cleanup()

    @staticmethod
    def make(folder: Path) -> Path:
        (folder / "OptiScan data" / "app-cache").mkdir(parents=True)
        (folder / "pass.raw").write_bytes(b"x" * 1000)
        (folder / "OptiScan data" / "app-cache" / "meta.json").write_text("{}")
        return folder

    def test_the_info_names_the_folder_and_its_size(self):
        info = projects.project_info(self.open, self.scans)
        self.assertEqual((info["name"], info["folder"], info["bytes"], info["exports_inside"], info["trash"]), (self.open.name, str(self.open), 1002, False, desktop.TRASH))

    def test_it_puts_the_scan_open_into_the_trash_and_only_that(self):
        status, doc = projects.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual((status, doc), (200, {"deleted": self.open.name, "bytes": 1002}))
        self.assertFalse(self.open.exists())
        self.assertEqual((self.trash / self.open.name / "pass.raw").stat().st_size, 1000)  # whole: it can be put back
        self.assertTrue((self.other / "pass.raw").exists())

    def about(self, folder: Path, of: str) -> None:
        (folder / "scan.json").write_text(json.dumps({"of": of}))

    def test_the_preview_the_scan_was_made_of_goes_with_it(self):
        preview = self.make(self.scans / "20261212-090000")
        self.about(preview, "")
        self.about(self.open, preview.name)
        info = projects.project_info(self.open, self.scans)
        self.assertEqual((info["preview"], info["preview_bytes"]), (preview.name, folder_size(preview)))
        status, doc = projects.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual((status, doc["deleted"], doc["preview"]), (200, self.open.name, preview.name))
        self.assertEqual(doc["bytes"], info["bytes"] + info["preview_bytes"])
        self.assertFalse(preview.exists())
        self.assertTrue((self.trash / preview.name / "pass.raw").exists())  # in the Trash, whole
        self.assertTrue((self.other / "pass.raw").exists())

    def test_a_preview_another_scan_was_made_of_or_with_exports_in_it_stays(self):
        preview = self.make(self.scans / "20261212-090000")
        self.about(preview, "")
        self.about(self.open, preview.name)
        self.about(self.other, preview.name)  # another scan of the same strip
        self.assertNotIn("preview", projects.project_info(self.open, self.scans))
        self.about(self.other, "")
        (preview / "export" / "jpeg").mkdir(parents=True)
        (preview / "export" / "jpeg" / "frame-1.jpg").write_bytes(b"x")
        self.assertNotIn("preview", projects.project_info(self.open, self.scans))
        status, doc = projects.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual((status, "preview" in doc), (200, False))
        self.assertTrue((preview / "pass.raw").exists())

    def test_a_name_that_is_no_scan_of_this_folder_is_not_followed(self):
        outside = self.make(Path(self.tmp.name).resolve() / "elsewhere" / "20261212-090000")
        self.about(outside, "")
        for of in ("../elsewhere/20261212-090000", str(outside), self.open.name, "20261212-080000", 5):
            self.about(self.open, of)
            self.assertNotIn("preview", projects.project_info(self.open, self.scans), of)
        (self.scans / "20261212-070000").symlink_to(outside, target_is_directory=True)
        self.about(self.open, "20261212-070000")
        self.assertNotIn("preview", projects.project_info(self.open, self.scans))
        self.assertTrue((outside / "pass.raw").exists())

    def test_without_a_trash_the_scan_stays_and_the_person_is_told(self):
        with mock.patch.object(desktop, "to_trash", side_effect=desktop.NoTrash("the disk has none")):
            status, doc = projects.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual(status, 500)
        self.assertIn("the disk has none", doc["error"])
        self.assertIn(str(self.open), doc["error"])
        self.assertTrue((self.open / "pass.raw").exists())

    def test_nothing_of_the_program_deletes_a_scan_for_good_but_the_earlier_copies(self):
        self.assertNotIn("rmtree", Path(projects.__file__).read_text(encoding="utf-8"))

    def test_a_wrong_name_deletes_nothing(self):
        for name in (None, "", self.other.name, "x", self.open.name + "/"):
            self.assertEqual(projects.delete_project(self.open, name, self.scans, None)[0], 400, name)
        self.assertTrue(self.open.exists() and self.other.exists())

    def test_no_scan_open_deletes_nothing(self):
        self.assertEqual(projects.delete_project(None, self.open.name, self.scans, None)[0], 400)
        self.assertTrue(self.open.exists())

    def test_a_folder_outside_the_scans_folder_or_deeper_is_refused(self):
        elsewhere = self.make(Path(self.tmp.name) / "elsewhere" / "20261212-120000")
        deeper = self.make(self.scans / "group" / "20261212-130000")
        for folder in (elsewhere, deeper, self.scans, Path(self.tmp.name)):
            self.assertEqual(projects.delete_project(folder, folder.name, self.scans, None)[0], 400, str(folder))
            self.assertTrue(folder.exists())
        link = self.scans / "20261212-140000"
        link.symlink_to(elsewhere, target_is_directory=True)  # a link into another folder is not a scan of this one
        self.assertEqual(projects.delete_project(link, link.name, self.scans, None)[0], 400)
        self.assertTrue((elsewhere / "pass.raw").exists())

    def test_a_scan_folder_that_became_a_link_after_it_was_opened_deletes_nothing(self):
        mine = Path(self.tmp.name).resolve() / "documents" / "keep"
        mine.mkdir(parents=True)
        (mine / "note.txt").write_text("KEEP")
        self.open.rename(self.scans / "moved")
        self.open.symlink_to(mine, target_is_directory=True)  # the folder that was opened now leads somewhere else
        status, doc = projects.delete_project(self.open, mine.name, mine.parent, None)
        self.assertEqual(status, 400)
        self.assertIn("link", doc["error"])
        self.assertEqual((mine / "note.txt").read_text(), "KEEP")

    def test_a_busy_scanner_is_refused(self):
        status, doc = projects.delete_project(self.open, self.open.name, self.scans, None, True)  # an export or a repair of it
        self.assertEqual(status, 409, doc)
        self.assertTrue(self.open.is_dir())
        status, doc = projects.delete_project(self.open, self.open.name, self.scans, "scan")
        self.assertEqual(status, 409)
        self.assertIn("busy", doc["error"])
        self.assertTrue(self.open.exists())

    def test_exported_files_inside_keep_the_project(self):
        export = self.open / "Export" / "jpeg"
        export.mkdir(parents=True)
        self.assertFalse(projects.project_info(self.open, self.scans)["exports_inside"])  # an empty folder holds no export
        (export / ".DS_Store").write_bytes(b"of the Finder")
        self.assertFalse(projects.project_info(self.open, self.scans)["exports_inside"])  # nor one the Finder has shown
        (export / "frame-1.jpg").write_bytes(b"jpg")
        self.assertTrue(projects.project_info(self.open, self.scans)["exports_inside"])
        status, doc = projects.delete_project(self.open, self.open.name, self.scans, None)
        self.assertEqual(status, 409)
        self.assertIn("Exported files", doc["error"])
        self.assertTrue((export / "frame-1.jpg").exists())

    def test_files_exported_by_an_earlier_version_keep_it_too(self):
        export = self.other / "export" / "tiff"  # up to 0.3.6, and until the scan is opened again (scanfolder.tidy)
        export.mkdir(parents=True)
        (export / "frame-1.tif").write_bytes(b"tif")
        self.assertTrue(projects.project_info(self.other, self.scans)["exports_inside"])

    def test_a_picture_the_program_did_not_write_keeps_it_and_its_own_do_not(self):
        for name in ("OptiScan data/app-cache/thumb-1.jpg", "strip.tif"):
            (self.open / name).parent.mkdir(parents=True, exist_ok=True)
            (self.open / name).write_bytes(b"own")
        self.assertFalse(projects.project_info(self.open, self.scans)["exports_inside"])
        (self.open / "for the web").mkdir()
        (self.open / "for the web" / "frame-1.jpg").write_bytes(b"jpg")  # exported there once; no setting names the folder any more
        self.assertTrue(projects.project_info(self.open, self.scans)["exports_inside"])

    def test_a_folder_chosen_for_the_export_inside_the_scan_keeps_it_too(self):
        chosen = self.open / "mine"
        chosen.mkdir()
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"export": {"targets": [{"on": True, "format": "jpeg", "folder": str(chosen)}]}}))
        self.assertTrue(projects.project_info(self.open, self.scans)["exports_inside"])
        self.assertEqual(projects.delete_project(self.open, self.open.name, self.scans, None)[0], 409)
        self.assertFalse(projects.project_info(self.other, self.scans)["exports_inside"])  # a folder in another scan is no concern of this one
        outside = Path(self.tmp.name) / "exports"
        outside.mkdir()
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"export": {"targets": [{"folder": str(outside)}]}}))
        self.assertFalse(projects.project_info(self.open, self.scans)["exports_inside"])
        films = {str(self.scans / "a film"): {"beside": True}, str(self.scans / self.open.name): {"folder": str(chosen), "text": "mine"}}
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"export_to": {"films": films}}))  # the one folder asked for a film (export.js)
        self.assertTrue(projects.project_info(self.open, self.scans)["exports_inside"])
        (self.scans / scanner.PREFS_FILE).write_text(json.dumps({"export_to": {"films": {"a film": {"folder": str(outside)}}}}))
        self.assertEqual(projects.delete_project(self.open, self.open.name, self.scans, None)[0], 200)


if __name__ == "__main__":
    unittest.main()
