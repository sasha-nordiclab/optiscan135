"""The page that shows a session of an SP-500: what it reads out of the session's folder, and whom it answers."""

import http.client
import io
import json
import struct
import tempfile
import threading
import unittest
import zlib
from pathlib import Path

from optiscan.core import tiff
from optiscan.sp500 import __main__ as command
from optiscan.sp500 import watch
from optiscan.sp500.simulated import NUMBER


class Watching(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.folder = Path(folder.name)
        lines = iter(["start", "power", "film", "init", "calibrate", "insert", "film", "preview", "focus", "fine 6 --shots 1", "eject", "off", "quit"])
        command.main(["session", "--simulate", "--speed", "20000", "--folder", str(cls.folder)], io.StringIO(), lambda prompt: next(lines))
        cls.name = watch.sessions(cls.folder)[0]
        cls.server = watch.server(cls.folder, 0)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.addClassCleanup(cls.server.server_close)
        cls.addClassCleanup(cls.server.shutdown)

    def get(self, path, host=None):
        port = self.server.server_address[1]
        connection = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
        self.addCleanup(connection.close)
        connection.request("GET", path, headers={"Host": host or f"127.0.0.1:{port}"})
        answer = connection.getresponse()
        return answer.status, answer.read()

    def test_the_whole_session(self):
        told = json.loads(self.get("/state")[1])
        self.assertEqual({step["how"] for step in told["steps"]}, {"done"})
        self.assertEqual((told["unit"], told["simulated"], told["closed"], told["step"], told["film"]), (NUMBER, True, True, None, "none"))
        self.assertEqual([p["frame"] for p in told["pictures"] if p["what"] == "preview"], [1, 2, 3, 4, 5, 6])
        self.assertEqual(told["pictures"][-1]["asked"]["size"], [1751, 2599])

    def test_a_measurement_is_a_step_only_where_one_was_made(self):
        told = json.loads(self.get("/state")[1])
        self.assertNotIn("measure", [step["name"] for step in told["steps"]])
        folder = self.folder / "measured"
        folder.mkdir()
        self.addCleanup(lambda: ((folder / "session.txt").unlink(), folder.rmdir()))
        (folder / "session.txt").write_text("10:00:00.000000 --- measure ('leds',)\n10:00:20.000000 --- measure: done\n", encoding="utf-8")
        steps = {step["name"]: step for step in watch.story(folder)["steps"]}
        self.assertEqual((steps["measure"]["how"], steps["measure"]["seconds"]), ("done", 20.0))

    def test_a_step_under_way_and_one_refused(self):
        folder = self.folder / "cut"
        folder.mkdir()
        self.addCleanup(lambda: ((folder / "session.txt").unlink(), folder.rmdir()))
        (folder / "session.txt").write_text("23:59:58.000000 --- film \n23:59:59.000000 --- film: not now\n23:59:59.500000 --- start \n"
                                            "00:00:01.500000 *   It is starting\n", encoding="utf-8")
        told = watch.story(folder)
        steps = {step["name"]: step for step in told["steps"]}
        self.assertEqual((steps["film"]["how"], steps["start"]["how"], steps["start"]["seconds"], told["step"]), ("not now", "under way", 2.0, "start"))

    def test_pictures(self):
        for name in ("preview-01.bin", "scan-01-frame-06.tif"):
            status, data = self.get(f"/picture?session={self.name}&name={name}")
            self.assertEqual((status, data[:4]), (200, b"\x89PNG"))

    def test_a_picture_stands_as_it_was_scanned(self):
        """Brighter to the right in a scan and downwards in a preview, whatever the size."""
        width, height = 1800, 40
        row = b"".join(struct.pack("<3H", x, x + 9000, 2 * x) for x in range(width))
        tiff.write(self.folder / "scan-01-frame-01.tif", width, height, [row] * height, 1950)
        self.addCleanup((self.folder / "scan-01-frame-01.tif").unlink)
        (self.folder / "preview-01.bin").write_bytes(b"".join(struct.pack("<H", y) * 3 * 241 for y in range(384)))
        self.addCleanup((self.folder / "preview-01.bin").unlink)
        for name, size, along in (("scan-01-frame-01.tif", (900, 20), 3), ("preview-01.bin", (241, 384), 1 + 3 * 241)):
            data = watch.png(self.folder / name)
            self.assertEqual(struct.unpack_from(">II", data, 16), size)
            at = data.index(b"IDAT")
            rows = zlib.decompress(data[at + 4:at + 4 + struct.unpack_from(">I", data, at - 4)[0]])
            line = rows[1:1 + 3 * size[0]:along] if name.startswith("scan") else rows[1::along]
            self.assertEqual((list(line), line[0], line[-1]), (sorted(line), 0, 255), name)

    def test_nothing_else_is_given(self):
        for path in (f"/picture?session={self.name}&name=Luke_U_idfile.bin", f"/picture?session={self.name}&name=../x", "/picture?session=..&name=preview-01.bin", "/session.txt"):
            self.assertEqual(self.get(path)[0], 404, path)
        self.assertEqual(self.get("/state", "elsewhere.example")[0], 403)


if __name__ == "__main__":
    unittest.main()
