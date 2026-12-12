"""HTTP layer of the editor (app/server.py): static files, the Host check, body limit, query errors, 500 answers, prefs."""

import http.client
import json
import sys
import tempfile
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import server  # noqa: E402
server.AUTO_TURN = False  # the tests open scans without asking the turn model about every frame
server.BACKGROUND = False  # and without work done ahead in a thread


class FakeScan:
    ready = True
    density = {1: None}

    def thumb(self, n, size):
        return b""

    def level(self, n, level):
        raise RuntimeError("boom")


class HttpTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old = (server.SCANS, server.Handler.scan)
        server.SCANS = Path(self.tmp.name)
        server.Handler.scan = None
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        self.port = self.httpd.server_address[1]
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def tearDown(self):
        self.httpd.shutdown()
        self.httpd.server_close()
        server.SCANS, server.Handler.scan = self.old
        self.tmp.cleanup()

    def ask(self, method, path, body=None, headers=None):
        h = {"Host": f"127.0.0.1:{self.port}", **(headers or {})}
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.request(method, path, body=body, headers=h)
            r = c.getresponse()
            return r.status, r.read()
        finally:
            c.close()

    def test_static_and_missing(self):
        status, data = self.ask("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", data.lower())
        self.assertEqual(self.ask("GET", "/nothing.js")[0], 404)
        self.assertEqual(self.ask("GET", "/../server.py")[0], 404)

    def test_foreign_host_refused(self):
        self.assertEqual(self.ask("GET", "/", headers={"Host": "example.com"})[0], 403)
        self.assertEqual(self.ask("GET", "/", headers={"Host": "127.0.0.1:1"})[0], 403)
        self.assertEqual(self.ask("GET", "/", headers={"Origin": "http://evil.example"})[0], 403)

    def test_body_limit(self):
        for length in (server.BODY_LIMIT + 1, -5):  # the claim is refused before any body is read
            status, data = self.ask("PUT", "/api/prefs", headers={"Content-Length": str(length)})
            self.assertEqual(status, 413)
            self.assertIn("error", json.loads(data))
        self.assertEqual(self.ask("PUT", "/api/prefs", body=b"[]")[0], 400)  # not an object

    def test_bad_query_is_400_with_a_message(self):
        server.Handler.scan = FakeScan()
        status, data = self.ask("GET", "/api/frame/1/density?level=abc")
        self.assertEqual(status, 400)
        self.assertIn("level", json.loads(data)["error"])
        status, data = self.ask("GET", "/api/frame/1/thumb.jpg?size=x")
        self.assertEqual((status, "size" in json.loads(data)["error"]), (400, True))

    def test_body_of_the_wrong_shape_is_400(self):
        # a list where an object is expected: .get() on it is an AttributeError, a bad request and not a fault
        status, data = self.ask("POST", "/api/bw", body=b"[1]", headers={"Content-Type": "application/json"})
        self.assertEqual(status, 400)
        self.assertIn("error", json.loads(data))

    def test_internal_error_is_500_json(self):
        server.Handler.scan = FakeScan()
        err = sys.stderr
        sys.stderr = open(self.tmp.name + "/err.txt", "w")  # the traceback is meant to be printed
        try:
            status, data = self.ask("GET", "/api/frame/1/density")
        finally:
            sys.stderr.close()
            sys.stderr = err
        self.assertEqual(status, 500)
        self.assertIn("boom", json.loads(data)["error"])

    def test_prefs_round_trip(self):
        self.assertEqual(json.loads(self.ask("GET", "/api/prefs")[1]), {})
        self.assertEqual(self.ask("PUT", "/api/prefs", body=json.dumps({"a": 1}).encode())[0], 200)
        self.assertEqual(json.loads(self.ask("GET", "/api/prefs")[1]), {"a": 1})


if __name__ == "__main__":
    unittest.main()
