"""The practice run (tools/practice): the page with its script, the journal of what it tells, and the reading of one."""
import argparse
import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

try:
    import numpy  # noqa: F401
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "app"), str(ROOT / "tools" / "practice")]
import practice
import scanner
import server

import journal


class Practice(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        for patcher in (mock.patch.object(scanner, "SCANS", scanner.SCANS), mock.patch.object(server.Handler, "mirror", False),
                        mock.patch.object(server.Handler, "station", None, create=True), mock.patch.object(server.Handler, "scan", None),
                        mock.patch.object(practice.actions, "FOLDER", None), mock.patch.object(practice.PracticeHandler, "journal", None, create=True),
                        mock.patch.object(server, "look_after_memory"), mock.patch.object(server.desktop, "no_nap")):
            patcher.start()
            self.addCleanup(patcher.stop)
        self.httpd = practice.serve(argparse.Namespace(folder=Path(tmp.name), model="135", seconds=1.0, passed=Path("a"), preview=Path("b")))
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.path = practice.PracticeHandler.journal.path

    def ask(self, path, body=None):
        url = f"http://127.0.0.1:{self.httpd.server_address[1]}{path}"
        return urllib.request.urlopen(urllib.request.Request(url, data=None if body is None else json.dumps(body).encode())).read()

    def test_the_script_is_in_both_pages_of_the_practice_only(self):
        for page in ("/", "/dust.html"):
            self.assertEqual(self.ask(page).count(practice.SCRIPT), 1)
        self.assertIn(practice.ON, self.ask("/"))
        self.assertIn(b"/practice/note", self.ask("/practice/note.js"))
        for page in ("index.html", "dust.html"):
            self.assertNotIn(b"practice", (server.STATIC / page).read_bytes())

    def test_actions_messages_and_refusals_are_kept(self):
        self.ask("/api/journal", {"events": [{"kind": "press", "what": "#sc-connect"}]})
        self.ask("/practice/note", {"kind": "note", "text": "тут непонятно"})
        server.Handler.station.note("Preview done")
        with self.assertRaises(urllib.error.HTTPError) as e:
            self.ask("/api/link", {"which": "nowhere"})
        e.exception.close()
        events = journal.read(self.path)
        kinds = [e["kind"] for e in events]
        self.assertCountEqual(kinds, ["start", "press", "note", "said", "refused"])
        told = next(e for e in events if e["kind"] == "refused")
        self.assertEqual((told["asked"], told["status"]), ("POST /api/link", 400))


class Reading(unittest.TestCase):
    def test_the_summary(self):
        events = [{"t": 0, "kind": "press", "what": "#a"}, {"t": 1, "kind": "press", "what": "#a"}, {"t": 2, "kind": "press", "what": "#a"},
                  {"t": 40, "kind": "press-disabled", "what": "#b"}, {"t": 41, "kind": "away"}, {"t": 400, "kind": "back"}, {"t": 401, "kind": "key", "key": "KeyR"}]
        self.assertEqual(dict(journal.repeated(events)), {"#a": 1})
        self.assertEqual([round(s) for s, _, _ in journal.pauses(events)], [38])  # the time away is no pause
        text = journal.summary(events)
        self.assertIn("Pressed while disabled\n    1  #b", text)
        self.assertNotIn("Refused", text)


if __name__ == "__main__":
    unittest.main()
