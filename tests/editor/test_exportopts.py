"""The options of the Instagram export (fit, margin), the preview of an export and the progress of an export with its time
(app/scans/exports.py, optiscan/picture/develop.py), on the made-up pass of tests/editor/test_dustexport.py."""

import io
import json
import threading
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest import mock

import numpy as np
from PIL import Image

from app import server
from app.scans import exports, openscan
from optiscan.picture import colour, detail, develop
from tests.editor.test_dustexport import MARK, Bed
from tests.picture.test_develop import read_tiff

ROOT = Path(__file__).resolve().parents[2]
openscan.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
openscan.BACKGROUND = False  # and without work done ahead in a thread


def old_instagram_image(words, border="white"):
    """The function as it was before fit and margin: what old requests must still give."""
    h, w = words.shape[:2]
    tall = h * 1080 > 1350 * w
    size = (round(w * 1350 / h), 1350) if tall and border != "crop" else (1080, round(h * 1080 / w))
    f = words.astype(np.float32) / 65535.0
    small = np.stack([np.asarray(Image.fromarray(np.ascontiguousarray(f[..., c]), "F").resize(size, Image.LANCZOS)) for c in range(3)], axis=-1)
    y = small @ detail.LUMA
    small = np.clip(small + (develop.SHARPEN_AMOUNT * (y - detail.gaussian(y, develop.SHARPEN_RADIUS)))[..., None], 0.0, 1.0)
    out = np.round(small * 255.0).astype(np.uint8)
    if tall and border == "crop":
        top = (out.shape[0] - 1350) // 2
        return out[top : top + 1350]
    if tall:
        canvas = np.full((1350, 1080, 3), 255 if border == "white" else 0, dtype=np.uint8)
        left = (1080 - out.shape[1]) // 2
        canvas[:, left : left + out.shape[1]] = out
        return canvas
    return out


def grey(h, w):
    """A frame of mid grey with a gentle slope, 16 bit, so that it is told from white and from black."""
    ramp = np.linspace(26000, 40000, w, dtype=np.float32)[None, :, None]
    return np.broadcast_to(ramp, (h, w, 3)).astype("<u2").copy()


class Options(unittest.TestCase):
    FRAMES = {"landscape": grey(300, 450), "portrait": grey(500, 330), "tall": grey(700, 300), "wide": grey(200, 600)}

    def test_old_requests_give_the_same_pictures(self):
        for name, words in self.FRAMES.items():
            for border in ("white", "black", "crop"):
                same = np.array_equal(develop.instagram_image(words, border), old_instagram_image(words, border))
                self.assertTrue(same, (name, border))
                fit = {"crop": "crop"}.get(border, "pad")
                self.assertTrue(np.array_equal(develop.instagram_image(words, border, fit), old_instagram_image(words, border)), (name, border, fit))

    def test_none_keeps_the_whole_frame_and_adds_nothing(self):
        for name, words in self.FRAMES.items():
            out = develop.instagram_image(words, "white", "none")
            h, w = words.shape[:2]
            self.assertLessEqual(out.shape[1], 1080)
            self.assertLessEqual(out.shape[0], 1350)
            self.assertAlmostEqual(out.shape[1] / out.shape[0], w / h, delta=0.01, msg=name)
            self.assertLess(abs(int(out[0, 0, 0]) - 255), 255)  # no white or black bar at the edge
            self.assertTrue(((out[:, 0] > 60) & (out[:, 0] < 240)).all(), name)

    def test_the_margin_is_on_all_four_sides(self):
        for name in ("landscape", "portrait"):
            words = self.FRAMES[name]
            for fit in ("crop", "pad", "none"):
                for colour, value in (("white", 255), ("black", 0)):
                    out = develop.instagram_image(words, "white", fit, 10, colour)
                    for side in (out[:4], out[-4:], out[:, :4], out[:, -4:]):
                        self.assertTrue((side == value).all(), (name, fit, colour))
                    centre = out[out.shape[0] // 2, out.shape[1] // 2]
                    self.assertTrue(((centre > 60) & (centre < 240)).all(), (name, fit, colour))
                    # the margin is a tenth of the shorter side of the picture: the picture starts well in from every edge
                    inside = np.argwhere(np.abs(out[..., 0].astype(int) - value) > 20)
                    (top, left), (bottom, right) = inside.min(axis=0), inside.max(axis=0)
                    for gap in (top, left, out.shape[0] - 1 - bottom, out.shape[1] - 1 - right):
                        self.assertGreater(gap, 0.05 * min(out.shape[:2]), (name, fit, colour))

    def test_nothing_is_larger_than_a_post(self):
        for words in self.FRAMES.values():
            for fit in ("crop", "pad", "none"):
                for margin in (0, 5, 20):
                    out = develop.instagram_image(words, "white", fit, margin, "black")
                    self.assertLessEqual(out.shape[1], 1080)
                    self.assertLessEqual(out.shape[0], 1350)
                    if fit != "none":
                        self.assertEqual(out.shape[1], 1080)

    def test_bad_values_are_refused(self):
        words = self.FRAMES["landscape"]
        for kw in ({"fit": "stretch"}, {"margin": -1}, {"margin": 21}, {"margin_colour": "red"}):
            with self.assertRaises(ValueError):
                develop.instagram_image(words, "white", **{"margin": 0, **kw})
        for query in ({"fit": "x"}, {"margin": "21"}, {"margin": "abc"}, {"margin": "nan"}, {"margin_colour": "grey"}, {"border": "red"}, {"format": "png"}):
            with self.assertRaises(ValueError, msg=query):
                exports.export_options(query)
        self.assertEqual(exports.export_options({"margin": "7.5", "fit": "none"})["margin"], 7.5)


class Served(Bed):
    def setUp(self):
        super().setUp()
        server.Handler.scan = self.scan
        self.http = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.addCleanup(self.http.server_close)
        self.addCleanup(self.http.shutdown)
        self.addCleanup(setattr, server.Handler, "scan", None)

    def call(self, path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{self.http.server_address[1]}{path}", method="GET" if body is None else "POST",
                                     data=None if body is None else json.dumps(body).encode())
        try:
            with urllib.request.urlopen(req) as r:
                return r.status, r.read(), r.headers
        except urllib.error.HTTPError as e:
            return e.code, e.read(), e.headers

    def test_an_old_request_writes_the_file_it_always_did(self):
        for border in ("white", "black", "crop"):
            status, body, _ = self.call("/api/export", {"frames": [1], "format": "instagram", "border": border})
            self.assertEqual(status, 200)
            old = np.asarray(Image.open(self.folder / json.loads(body)["files"][0]).convert("RGB"))
            self.scan.export([1], "instagram", border, None, fit="crop" if border == "crop" else "pad")
            self.assertTrue(np.array_equal(old, np.asarray(Image.open(self.folder / "Export" / "instagram" / "frame-1.jpg").convert("RGB"))))

    def test_the_new_options_reach_the_file_and_bad_ones_are_a_400(self):
        status, body, _ = self.call("/api/export", {"frames": [1], "format": "instagram", "fit": "none", "margin": 10, "margin_colour": "black"})
        self.assertEqual(status, 200)
        img = np.asarray(Image.open(self.folder / json.loads(body)["files"][0]).convert("RGB"))
        self.assertTrue((img[:3] < 20).all() and (img[:, :3] < 20).all() and (img[-3:] < 20).all() and (img[:, -3:] < 20).all())
        for bad in ({"fit": "x"}, {"margin": 30}, {"margin": "wide"}, {"margin_colour": "pink"}):
            status, body, _ = self.call("/api/export", {"frames": [1], "format": "instagram", **bad})
            self.assertEqual(status, 400, bad)
            self.assertTrue(json.loads(body)["error"])
        for query in ("frame=1&format=instagram&margin=99", "frame=1&format=instagram&fit=x", "frame=99&format=instagram", "frame=abc"):
            self.assertEqual(self.call("/api/export/preview?" + query)[0], 400, query)

    def test_optisave_writes_a_tiff_as_large_as_the_detail_of_the_frame_needs(self):
        def sharp(across, along, status="cutoff"):
            return {"nominal_dpi": 3600, "across": {"status": status, "detail_dpi": across}, "along": {"status": status, "detail_dpi": along}}

        with mock.patch.object(self.scan, "sharpness", return_value=sharp(1500, 1800)):
            o = self.scan.optisave(1)
            self.assertEqual((o["scale"], o["dpi"], o["detail_dpi"]), (0.575, 2070, 1800))  # the sharper axis, 15 % above it
            status, body, _ = self.call("/api/export", {"frames": [1], "format": "tiff", "optisave": True})
            self.assertEqual(status, 200)
            out = json.loads(body)
            with Image.open(self.folder / out["files"][0]) as im:
                small = im.size
            self.assertEqual(out["optisave"], [{"frame": out["optisave"][0]["frame"], "scale": 0.575, "size": list(small), "dpi": 2070}])
            status, body, _ = self.call("/api/export", {"frames": [1], "format": "tiff"})
            with Image.open(self.folder / json.loads(body)["files"][0]) as im:
                full = im.size
            self.assertNotIn("optisave", json.loads(body))
            self.assertEqual(small, (round(full[0] * 0.575), round(full[1] * 0.575)))
            self.assertEqual(json.loads(self.call("/api/frame/1/optisave")[1])["scale"], 0.575)
        for found, why in ((sharp(3000, 3100), "nearly the full size"), (sharp(None, None, "full"), "pixel pitch"), (sharp(None, None, "none"), "not measured"),
                           (sharp(100, 200), None)):
            with mock.patch.object(self.scan, "sharpness", return_value=found):
                o = self.scan.optisave(1)
                self.assertEqual(o["scale"], 1.0 if why else exports.OPTISAVE_LEAST, found)
                if why:
                    self.assertIn(why, o["why"])
        self.assertFalse(exports.export_options({"format": "jpeg", "optisave": True})["optisave"])  # for the TIFFs only

    def test_a_dng_holds_the_scan_as_it_is_a_preview_and_the_settings(self):
        from optiscan.core import dng

        status, body, _ = self.call("/api/export", {"frames": [1], "format": "dng"})
        self.assertEqual(status, 200)
        path = self.folder / json.loads(body)["files"][0]
        self.assertEqual((path.suffix, path.parent.name), (".dng", "dng"))
        notes = json.loads(dng.read_notes(path))
        self.assertEqual(notes["settings"], self.scan.look(self.scan.settings(1)))
        self.assertEqual((notes["scan"], notes["program"]), (self.folder.name, "NordicLab OptiScan 135"))
        self.assertIn("film", notes)
        with Image.open(path) as im:  # the first directory: the small positive
            self.assertEqual(im.mode, "RGB")
            self.assertLessEqual(max(im.size), 1024)
            tags = dict(im.tag_v2)
        self.assertEqual(tuple(tags[50706]), (1, 4, 0, 0))  # DNGVersion
        self.assertEqual((tags[272], tags[50708]), ("OpticFilm 135", "Plustek OpticFilm 135"))  # Model, UniqueCameraModel
        self.assertIn(b"optiscan:Settings", bytes(tags[700]))
        with Image.open(self.folder / json.loads(self.call("/api/export", {"frames": [1], "format": "tiff"})[1])["files"][0]) as full:
            size = full.size
        self.assertEqual(notes["picture"].split(",")[0], "the scanner's samples")  # the scan, unless the finished picture is asked for
        self.assertEqual(self.call("/api/export", {"frames": [1], "format": "dng", "holds": "all"})[0], 400)
        more = self.folder / json.loads(self.call("/api/export", {"frames": [1], "format": "dng", "holds": "developed"})[1])["files"][0]
        self.assertEqual(json.loads(dng.read_notes(more))["picture"].split(",")[0], "developed")
        tif = self.folder / json.loads(self.call("/api/export", {"frames": [1], "format": "tiff-prophoto"})[1])["files"][0]
        self.assertTrue(np.array_equal(np.frombuffer(more.read_bytes()[-size[0] * size[1] * 6:], dtype="<u2").reshape(size[1], size[0], 3), colour.prophoto_light()[read_tiff(tif)]))  # the picture of the TIFF, as light
        raw = np.frombuffer(path.read_bytes()[-size[0] * size[1] * 6:], dtype="<u2")  # the raw picture is the end of the file
        self.assertGreater(int(raw.max()), 255)  # 16 bit samples of the pass, as large as the developed frame
        self.assertEqual(self.call("/api/export/preview?frame=1&format=dng")[0], 200)

    def test_the_preview_is_a_small_jpeg_with_the_proportions_of_the_export(self):
        for query in ("", "&fit=none&margin=8&margin_colour=black", "&fit=crop&border=crop&margin=5", "&border=black"):
            status, body, headers = self.call(f"/api/export/preview?frame=1&format=instagram{query}")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Content-Type"], "image/jpeg")
            img = Image.open(io.BytesIO(body))
            self.assertEqual(img.format, "JPEG")
            self.assertLessEqual(max(img.size), 720)
            opts = exports.export_options({k: v for k, v in (p.split("=") for p in query.split("&") if p)})
            file, = self.scan.export([1], "instagram", opts["border"], None, opts["fit"], opts["margin"], opts["margin_colour"])
            with Image.open(self.folder / file) as real:
                self.assertAlmostEqual(img.size[0] / img.size[1], real.size[0] / real.size[1], delta=0.02, msg=query)
            self.assertNotIn("X-Dust", headers)
        status, body, _ = self.call("/api/export/preview?frame=1&format=jpeg")
        self.assertLessEqual(max(Image.open(io.BytesIO(body)).size), 720)

    def test_the_preview_shows_the_kept_patch_and_never_makes_one(self):
        self.marks.put(1, {"marks": [MARK]})
        before = self.calls
        status, plain, headers = self.call("/api/export/preview?frame=1&format=jpeg")
        self.assertEqual((status, headers["X-Dust"], self.calls), (200, "marks", before))
        self.export("tiff")  # makes the patch
        made = self.calls
        status, mended, headers = self.call("/api/export/preview?frame=1&format=jpeg")
        self.assertEqual((status, headers["X-Dust"], self.calls), (200, "repaired", made))
        self.assertNotEqual(plain, mended)
        self.assertEqual(self.call("/api/export/preview?frame=2&format=jpeg")[2].get("X-Dust"), None)

    def test_the_state_says_when_it_began_how_long_it_has_gone_on_and_what_is_left(self):
        seen = []
        real = openscan.Scan._dust

        def watch(scan, n, *a, **k):
            seen.append(scan.export_progress())
            return real(scan, n, *a, **k)

        with mock.patch.object(openscan.Scan, "_dust", watch):
            self.scan.export([1, 2], "jpeg")
        first, second = seen
        for state in seen:
            self.assertTrue({"running", "format", "frame", "at", "of", "what", "done", "total", "started", "elapsed", "file", "eta"} <= set(state))
        self.assertEqual((first["file"], second["file"]), ("frame-1.jpg", "frame-2.jpg"))
        self.assertIsNone(first["eta"])
        self.assertGreaterEqual(second["eta"], 0)
        self.assertGreater(second["started"], 1e9)
        self.assertGreaterEqual(second["elapsed"], 0)
        status, body, _ = self.call("/api/export")
        self.assertEqual(json.loads(body), {"running": False})

    def test_the_answer_of_an_export_is_kept_for_the_page_whose_request_was_cut_off(self):
        status, body, _ = self.call("/api/export", {"id": "word-1", "frames": [1], "targets": [{"format": "jpeg"}]})
        self.assertEqual(status, 200)
        answer = json.loads(body)
        self.assertEqual(json.loads(self.call("/api/export?id=word-1")[1]), {"running": False, "answer": answer})
        self.assertEqual(answer["results"][0]["files"], ["Export/jpeg/frame-1.jpg"])
        for other in ("/api/export", "/api/export?id=word-2"):  # the bar of another window, and another export's word
            self.assertEqual(json.loads(self.call(other)[1]), {"running": False}, other)
        self.call("/api/export", {"id": "word-2", "frames": [2], "targets": [{"format": "jpeg"}]})
        self.assertEqual(json.loads(self.call("/api/export?id=word-1")[1]), {"running": False})  # only the last is kept

    def test_a_stopped_export_keeps_the_frames_written_and_leaves_the_one_in_work_out(self):
        self.assertEqual(json.loads(self.call("/api/export/stop", {})[1]), {"stopping": False})  # none runs
        real = openscan.Scan._dust

        def watch(scan, n, *a, **k):
            if n == 2:
                self.assertEqual(json.loads(self.call("/api/export/stop", {})[1]), {"stopping": True})
            return real(scan, n, *a, **k)

        with mock.patch.object(openscan.Scan, "_dust", watch):
            status, body, _ = self.call("/api/export", {"frames": [1, 2, 3], "targets": [{"format": "jpeg"}, {"format": "tiff"}]})
        out = json.loads(body)
        self.assertEqual((status, out.get("stopped")), (200, True))
        self.assertEqual([r["files"] for r in out["results"]], [["Export/jpeg/frame-1.jpg"], ["Export/tiff-srgb/frame-1.tif"]])
        self.assertEqual(sorted(p.name for p in (self.scan.dir / "Export").rglob("frame-*")), ["frame-1.jpg", "frame-1.tif"])
        self.assertEqual(json.loads(self.call("/api/export")[1]), {"running": False})
        real_dng = openscan.Scan._dng

        def raw(scan, data, n, *a, **k):  # a DNG is written without a step that says how far it is
            real_dng(scan, data, n, *a, **k)
            self.call("/api/export/stop", {})

        with mock.patch.object(openscan.Scan, "_dng", raw):
            out = json.loads(self.call("/api/export", {"frames": [1, 2, 3], "format": "dng"})[1])
        self.assertEqual((out["files"], out.get("stopped")), (["Export/dng/frame-1.dng"], True))
        out = json.loads(self.call("/api/export", {"frames": [2], "format": "jpeg"})[1])  # the next one runs to its end
        self.assertEqual((out["files"], "stopped" in out), (["Export/jpeg/frame-2.jpg"], False))

    def test_stop_and_the_bar_reach_an_export_of_a_scan_no_longer_open(self):
        """The scanner's new scan is taken while the old one is exported: the page asks about the export that runs."""
        real, other, said = openscan.Scan._dust, mock.Mock(ready=False), []

        def watch(scan, n, *a, **k):
            if n == 2:
                for server.Handler.scan in (other, None):
                    said.append(json.loads(self.call("/api/export")[1]).get("at"))
                said.append(json.loads(self.call("/api/export/stop", {})[1]))
            return real(scan, n, *a, **k)

        with mock.patch.object(openscan.Scan, "_dust", watch):
            out = json.loads(self.call("/api/export", {"frames": [1, 2, 3], "format": "jpeg"})[1])
        self.assertEqual((said, out["files"], out["stopped"]), ([2, 2, {"stopping": True}], ["Export/jpeg/frame-1.jpg"], True))
        self.assertEqual((exports._at_work, exports._running), ([], []))
        self.assertEqual(self.call("/api/export")[0], 503)  # none runs, none is open

    def test_a_stop_while_the_sharpness_is_measured(self):
        measured = []

        def optisave(scan, n):
            measured.append(n)
            self.call("/api/export/stop", {})
            return {"scale": 1.0}

        with mock.patch.object(openscan.Scan, "optisave", optisave):
            out = json.loads(self.call("/api/export", {"frames": [1, 2, 3], "format": "tiff", "optisave": True})[1])
        self.assertEqual((measured, out["files"], out["stopped"]), ([1], [], True))


if __name__ == "__main__":
    unittest.main()
