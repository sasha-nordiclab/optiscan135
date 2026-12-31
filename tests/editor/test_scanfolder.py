"""Where things lie in the folder of a scan (app/system/scanfolder.py), and the folders of earlier versions put into that order."""
import os
import tempfile
import unittest
from pathlib import Path

from app.system import scanfolder

ROOT = Path(__file__).resolve().parents[2]


class Tidy(unittest.TestCase):
    def make(self, **files) -> Path:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for name, text in files.items():
            path = folder / name.replace("__", "/").replace("_", "-")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)
        return folder

    @staticmethod
    def files(folder: Path) -> dict:
        return {p.relative_to(folder).as_posix(): p.read_text() for p in folder.rglob("*") if p.is_file()}

    def test_a_folder_of_an_earlier_version_is_put_away_once(self):
        folder = self.make(pass_raw="p", app_cache__meta="c", dust_marks__marks="M", export__dng__a="x")
        when = (folder / "dust-marks" / "marks").stat().st_mtime_ns
        self.assertEqual((scanfolder.cache(folder), scanfolder.dust(folder)), (folder / "app-cache", folder / "dust-marks"))  # used where they lie till then
        self.assertEqual(len(scanfolder.tidy(folder)), 3)
        self.assertEqual(sorted(os.listdir(folder)), ["Export", "OptiScan data", "pass-raw"])
        self.assertEqual(self.files(folder), {"pass-raw": "p", "OptiScan data/app-cache/meta": "c", "OptiScan data/dust-marks/marks": "M", "Export/dng/a": "x"})
        self.assertEqual((scanfolder.dust(folder) / "marks").stat().st_mtime_ns, when)  # later.stamp goes by it
        self.assertEqual(scanfolder.tidy(folder), [])

    def test_marks_painted_in_both_places_are_all_kept(self):
        folder = self.make()
        old, ours = ('{"frames": {"1": {"marks": [%d]}}}' % n for n in (1, 2))
        for place, text in ((folder / "dust-marks", old), (folder / scanfolder.DATA / "dust-marks", ours)):
            place.mkdir(parents=True)
            (place / scanfolder.MARKS).write_text(text)
        scanfolder.tidy(folder)
        self.assertEqual((scanfolder.dust(folder) / scanfolder.MARKS).read_text(), ours)
        self.assertEqual(sorted(self.files(folder).values()), [old, ours])
        self.assertTrue(scanfolder.aside(folder))  # room.py does not offer such a folder as a copy

    def test_working_copies_without_a_mark_are_not_kept_beside_the_marks(self):
        """A look at a frame in the Dust window writes hundreds of megabytes and paints nothing."""
        painted, empty = '{"frames": {"1": {"marks": [1]}}}', '{"frames": {"1": {"marks": []}}}'
        for old, ours in ((None, painted), (empty, painted), (painted, None), (painted, empty), ("not json", empty)):
            with self.subTest(old=old, ours=ours):
                folder = self.make()
                for place, text in ((folder / "dust-marks", old), (folder / scanfolder.DATA / "dust-marks", ours)):
                    place.mkdir(parents=True)
                    (place / "frame-1.npy").write_text("words")
                    if text:
                        (place / scanfolder.MARKS).write_text(text)
                scanfolder.tidy(folder)
                self.assertEqual((scanfolder.dust(folder) / scanfolder.MARKS).read_text(), next(t for t in (old, ours) if t not in (None, empty)))
                self.assertEqual((scanfolder.aside(folder), (folder / "dust-marks").exists()), ([], False))

    @unittest.skipIf(os.name == "nt" or not hasattr(os, "geteuid") or os.geteuid() == 0, "the right to write cannot be taken away here")
    def test_a_folder_that_cannot_be_written_is_used_as_it_is(self):
        folder = self.make(app_cache__meta="c", dust_marks__marks="M")
        os.chmod(folder, 0o555)
        self.addCleanup(os.chmod, folder, 0o755)
        self.assertEqual(scanfolder.tidy(folder), [])
        self.assertEqual((scanfolder.cache(folder), scanfolder.dust(folder)), (folder / "app-cache", folder / "dust-marks"))

    def test_nothing_else_names_these_folders(self):
        """One place says where they lie: a path written out elsewhere would miss a folder that was put away."""
        for path in sorted((ROOT / "app").rglob("*.py")):
            if path.name != "scanfolder.py":
                self.assertNotRegex(path.read_text(encoding="utf-8"), r'/ "(app-cache|dust-marks|[Ee]xport)"', path.name)


if __name__ == "__main__":
    unittest.main()
