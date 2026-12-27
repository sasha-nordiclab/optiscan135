"""The journal of actions (app/actions.py, app/static/actions.js): off until switched on, held to names of controls, and in a
report only when it is asked for."""
import json
import sys
import tempfile
import threading
import unittest
import urllib.request
import zipfile
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

try:
    import numpy  # noqa: F401
except ImportError:
    raise unittest.SkipTest("numpy is not installed")

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))
import actions  # noqa: E402
import scanner  # noqa: E402
import server  # noqa: E402
import support  # noqa: E402

PRESS = {"kind": "press", "at": 1798373696000, "what": "#sc-connect"}


class Journal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder, self.scans = Path(tmp.name) / "logs", Path(tmp.name) / "scans"
        self.scans.mkdir()
        for patcher in (mock.patch.object(actions, "FOLDER", self.folder), mock.patch.object(actions, "_begun", False),
                        mock.patch.object(scanner, "SCANS", self.scans), mock.patch.object(server.Handler, "scan", None)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def lines(self):
        return [json.loads(x) for x in actions.path().read_text().splitlines()]

    def test_only_names_of_controls_are_kept(self):
        self.assertEqual(actions.write([
            {**PRESS, "text": "Anna's wedding"}, {"kind": "choose", "what": "#scan-list", "value": "/Users/anna/film"},
            {"kind": "choose", "what": "#свадьба", "value": True}, {"kind": "said", "what": "#x"}, "no event", {}]), 3)
        start, press, choose, other = self.lines()
        self.assertEqual((start["kind"], start["version"]), ("start", actions.__version__))
        self.assertEqual(set(press), {"time", "t", "kind", "what"})
        self.assertNotIn("value", choose)
        self.assertEqual((other.get("what"), other["value"]), (None, True))

    def test_a_long_journal_loses_its_older_half(self):
        with mock.patch.object(actions, "LIMIT", 2000):
            for i in range(60):
                actions.write([{**PRESS, "px": i}])
        self.assertLess(actions.path().stat().st_size, 2100)
        self.assertEqual(self.lines()[-1]["px"], 59)

    def test_nothing_is_written_until_it_is_switched_on(self):
        httpd = server.Server(("127.0.0.1", 0), server.Handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.server_close)
        self.addCleanup(httpd.shutdown)

        def ask(method, body=None):
            url = f"http://127.0.0.1:{httpd.server_address[1]}/api/journal"
            data = None if body is None else json.dumps(body).encode()
            with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method)) as r:
                return json.loads(r.read())
        self.assertEqual(ask("POST", {"events": [PRESS]}), {"written": 0})
        self.assertFalse(self.folder.exists())
        (self.scans / scanner.PREFS_FILE).write_text('{"journal": true}')
        self.assertEqual(ask("POST", {"events": [PRESS]}), {"written": 1})
        self.assertEqual(ask("GET")["actions"], 1)
        self.assertEqual(ask("DELETE"), {"actions": 0, "bytes": 0})
        self.assertFalse(actions.path().exists())

    def test_a_report_has_it_only_when_asked(self):
        self.assertFalse(support.contents(None, self.folder, actions=True)["journal"])
        actions.write([PRESS])
        told = support.contents(None, self.folder)
        self.assertEqual((told["journal"], told["files"]), (True, ["report.txt"]))
        self.assertNotIn("journal", told["text"])
        self.assertIn("the journal of your actions", support.contents(None, self.folder, actions=True)["text"])
        for asked in (False, True):
            with zipfile.ZipFile(support.report(None, self.folder, self.scans, actions=asked)) as z:
                self.assertEqual(actions.NAME in z.namelist(), asked)
        handler = SimpleNamespace(body=lambda: {}, json=lambda x: x)
        with mock.patch.object(support, "report", return_value=Path("a")) as report, mock.patch.object(support, "reveal"), \
                mock.patch.object(server.Handler, "station", SimpleNamespace(snapshot=dict), create=True):
            server.Handler.report(handler, {})
            self.assertIs(report.call_args.kwargs["actions"], False)

    def test_the_page_starts_with_it_off(self):
        read = lambda name: (server.STATIC / name).read_text(encoding="utf-8")  # noqa: E731
        self.assertIn("kept.journal === true", read("actions.js"))
        self.assertIn('pref("journal", false) === true', read("settings.js"))
        for page in ("index.html", "dust.html"):
            text = read(page)
            self.assertLess(text.index('<script src="actions.js">'), text.index('<script type="module"'))


if __name__ == "__main__":
    unittest.main()
