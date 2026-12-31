"""The name of a film (app/scanning/filmname.py): written by the person, kept with every scan of the film, and written into the files
of the export. Made-up scans; the route and the field of the page are in tests/page and below."""

import json
import tempfile
import unittest
from pathlib import Path

from PIL import Image

from app import server
from app.scanning import filmname
from app.scans import openscan
from app.system import jsonfile
from optiscan.core import dng, tiffpack
from tests.editor.test_exportopts import Served

GOLD = {"film_name": "Kodak Gold 200"}


class WhatAFileSays(unittest.TestCase):
    def test_what_a_file_says_is_looked_at(self):
        self.assertEqual(filmname.said({**GOLD, "dpi": 300}), GOLD)
        self.assertEqual((filmname.said({"film_name": 5}), filmname.said({"film_name": " \n "}), filmname.said({})), ({}, {}, {}))
        self.assertEqual(filmname.clean("  Fomapan\n 100\x00  " + "x" * 200), ("Fomapan 100 " + "x" * 200)[:80])
        self.assertEqual([filmname.words(f) for f in (GOLD, {})], ["Kodak Gold 200", ""])


class OfOneFilm(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scans = Path(tmp.name)

    def scan(self, name, **about):
        (self.scans / name).mkdir()
        (self.scans / name / "scan.json").write_text(json.dumps({"dpi": 300, "film": "colour", **about}))
        return self.scans / name

    def names(self):
        return {d.name: jsonfile.read(d / "scan.json").get("film_name") for d in sorted(self.scans.iterdir())}

    def test_a_name_goes_to_every_scan_of_the_film_and_to_no_other(self):
        first = self.scan("a")
        self.scan("b", of="a"), self.scan("c", of="a"), self.scan("d", of="b"), self.scan("e"), self.scan("f", of="../a"), self.scan("g", like="a")
        self.assertEqual(filmname.name(self.scans / "d", " Kodak  Gold 200 "), {"film_name": "Kodak Gold 200"})
        self.assertEqual(self.names(), {"a": "Kodak Gold 200", "b": "Kodak Gold 200", "c": "Kodak Gold 200", "d": "Kodak Gold 200", "e": None, "f": None, "g": None})
        self.assertEqual(jsonfile.read(first / "scan.json")["film"], "colour")  # the rest of the file stays
        self.assertEqual(filmname.name(first, ""), {})
        self.assertEqual(set(self.names().values()), {None})

    def test_a_scan_that_says_nothing_takes_it_from_the_first_of_its_film_and_keeps_it(self):
        self.scan("a", film_name="Kodak Gold 200")
        self.assertEqual(filmname.told(self.scan("b", of="a")), {"film_name": "Kodak Gold 200"})
        self.assertEqual(self.names()["b"], "Kodak Gold 200")
        self.assertEqual(filmname.told(self.scan("c", of="a", film_name="Mine")), {"film_name": "Mine"})
        self.assertEqual((filmname.told(self.scan("d", of="gone")), filmname.told(self.scans / "nothing")), ({}, {}))

    def test_scans_that_name_each_other_end(self):
        self.scan("a", of="b"), self.scan("b", of="a")
        self.assertEqual(filmname.told(self.scans / "a"), {})


class Exported(Served):
    NAME = "Свема 64"  # letters that are not ASCII

    def setUp(self):
        super().setUp()
        if not (self.folder / "scan.json").exists():
            (self.folder / "scan.json").write_text(json.dumps({"dpi": 300, "mirror": False, "film": "colour"}))

    def test_the_page_names_the_film_of_the_open_scan(self):
        self.assertEqual(self.scan.info()["film_name"], "")
        status, body, _ = self.call("/api/film-name", {"name": f" {self.NAME} "})
        self.assertEqual((status, json.loads(body)["film_name"]), (200, self.NAME))
        self.assertEqual(self.scan.info()["film_name"], self.NAME)
        self.assertEqual(jsonfile.read(self.folder / "scan.json")["film_name"], self.NAME)
        self.assertEqual(openscan.Scan(self.folder, False).info()["film_name"], self.NAME)  # opened again
        self.assertEqual(self.call("/api/film-name", {"name": 5})[0], 400)
        server.Handler.scan = None
        self.assertEqual(self.call("/api/film-name", {"name": "x"})[0], 409)

    def test_every_format_says_it(self):
        self.scan.name_film(self.NAME)
        for fmt in ("tiff", "tiff-prophoto", "jpeg", "instagram"):
            with Image.open(self.export(fmt)) as im:
                said = im.getexif().get(270)
            self.assertEqual(said.encode("latin-1").decode("utf-8"), self.NAME, fmt)  # Pillow reads the bytes as Latin-1
        path = self.export("dng")
        notes = json.loads(dng.read_notes(path))
        self.assertEqual(notes["film_name"], self.NAME)
        self.assertIn(self.NAME.encode(), path.read_bytes())
        held = tiffpack.read(self.export("tiff-pack"))
        self.assertEqual((held.notes["film"]["film_name"], held.picture.about), (self.NAME, self.NAME))

    def test_without_a_name_nothing_is_said(self):
        for fmt in ("tiff", "jpeg", "dng"):
            with Image.open(self.export(fmt)) as im:
                self.assertNotIn(270, im.getexif(), fmt)
        self.assertNotIn(b"dc:description", self.export("dng").read_bytes()[:200000])


if __name__ == "__main__":
    unittest.main()
