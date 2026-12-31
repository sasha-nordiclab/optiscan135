"""What is where on the editor's web page (app/static), read from the files without a browser.

The tests are a description of the layout the author asked for: a later change that moves or drops a part of it fails
one of them.  index.html is parsed into a small tree.
"""
import ast
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
STATIC = ROOT / "app" / "static"
VOID = {"br", "hr", "img", "input", "link", "meta", "source", "area", "base", "col", "embed", "wbr"}


class Node:
    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.parent = tag, dict(attrs), parent
        self.children, self.parts = [], []
        self.index = 0

    @property
    def classes(self):
        return (self.attrs.get("class") or "").split()

    @property
    def text(self):
        """All the text inside, children included, spaces folded."""
        out = []
        for p in self.parts:
            out.append(p if isinstance(p, str) else p.text)
        return " ".join("".join(out).split())

    def walk(self):
        yield self
        for c in self.children:
            yield from c.walk()

    def inside(self, other):
        n = self.parent
        while n:
            if n is other:
                return True
            n = n.parent
        return False


class Tree(HTMLParser):
    def __init__(self, source):
        super().__init__(convert_charrefs=True)
        self.root = Node("#root", [], None)
        self.cur = self.root
        self.count = 0
        self.feed(source)

    def handle_starttag(self, tag, attrs):
        node = Node(tag, attrs, self.cur)
        self.count += 1
        node.index = self.count
        self.cur.children.append(node)
        self.cur.parts.append(node)
        if tag not in VOID:
            self.cur = node

    def handle_endtag(self, tag):
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, data):
        self.cur.parts.append(data)
    # comments are dropped on purpose: handle_comment is not overridden


def read(name):
    return next(STATIC.rglob(name)).read_text(encoding="utf-8")


HTML = read("index.html")
TREE = Tree(HTML)
ALL = list(TREE.root.walk())
SCRIPTS = {p.name: p.read_text(encoding="utf-8") for p in sorted(STATIC.rglob("*.js"))}
SHEETS = {p.name: p.read_text(encoding="utf-8") for p in sorted(STATIC.rglob("*.css"))}


def by_id(i):
    found = [n for n in ALL if n.attrs.get("id") == i]
    return found[0] if found else None


def need(test, i):
    n = by_id(i)
    test.assertIsNotNone(n, f"#{i} is not on the page")
    return n


def under(node, tag=None, pred=None):
    return [n for n in node.walk() if n is not node and (tag is None or n.tag == tag) and (pred is None or pred(n))]


def in_order(test, nodes, what):
    idx = [n.index for n in nodes]
    test.assertEqual(idx, sorted(idx), f"{what}: not in this order in the file")


class ModuleTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_no_module_waits_at_its_top(self):
        """No `await` outside a function in the page's modules. WebKit before Safari 27 (bug 242740) runs an importer of
        such a module before it is ready when several scripts import it: on an owner's macOS 26.7 Edit and the large view
        of Scan stayed dead, "Loading..." for good (issue 3, 2026-12-22)."""
        # the body of a plain function: `await` is a syntax error there unless it stands in an async function of its own
        check = """const fs = require("fs"), bad = [];
for (const f of process.argv.slice(1)) {
  const text = fs.readFileSync(f, "utf8").replace(/^import [^;]*;/gm, "").replace(/^export (?=const|let|function|async|class)/gm, "").replace(/^export \\{[^}]*\\};?/gm, "");
  try { new Function('"use strict";' + text); } catch (e) { bad.push(f + ": " + e.message); }
}
console.log(JSON.stringify(bad));"""
        files = sorted(str(f) for f in STATIC.rglob("*.js"))
        out = subprocess.run(["node", "-e", check, *files], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(json.loads(out.stdout or "null"), [], out.stderr)


class Addresses(unittest.TestCase):
    def test_every_file_a_page_or_a_script_asks_for_is_there(self):
        """A module whose import is not found does not run at all, and nothing on the page says so."""
        asks = re.compile(r"""(?:\bfrom\s*|\bimport\s*\(?\s*)["'](\.{1,2}/[^"']+)["']|\b(?:src|href)=["']([\w./-]+\.(?:js|css))["']|\burl\(["']?(\.{0,2}[\w./-]+)["']?\)""")
        found = 0
        for path in sorted(p for p in STATIC.rglob("*") if p.suffix in (".js", ".css", ".html")):
            for m in asks.finditer(path.read_text(encoding="utf-8")):
                name = next(filter(None, m.groups()))
                found += 1
                with self.subTest(f"{path.relative_to(STATIC).as_posix()}: {name}"):
                    self.assertTrue((path.parent / name).resolve().is_file())
        self.assertGreater(found, 50)  # the pattern still sees them


class PathTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_name_at_the_end_of_a_path(self):
        """The server writes a path as its system does. On Windows the scan just made was asked for by its whole path, which
        names no scan: the page loaded itself again and stood empty (found and first repaired by tsaijack, PR 27)."""
        paths = {"/Users/a/Scans/20261222-044407": "20261222-044407", "~/Scans/": "Scans", "20261222-044407": "20261222-044407",
                 "C:\\Users\\a\\Scans\\20261222-044407": "20261222-044407", "C:\\Scans\\": "Scans", "/": "/"}
        run = SCRIPTS["paths.js"].replace("export const", "const") + "console.log(JSON.stringify(JSON.parse(process.argv[1]).map(lastPart)));"
        out = subprocess.run(["node", "-e", run, json.dumps(list(paths))], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(json.loads(out.stdout or "null"), list(paths.values()), out.stderr)

    def test_no_script_takes_a_path_apart_by_itself(self):
        for name, text in SCRIPTS.items():
            self.assertNotIn('split("/")', text, name)


class TopBarTests(unittest.TestCase):
    def test_title(self):
        """The window title starts with the product's name."""
        title = [n for n in ALL if n.tag == "title"][0]
        self.assertTrue(title.text.startswith("NordicLab OptiScan 135"))

    def test_logo_reads_the_name_in_order(self):
        """The logo says NordicLab, OptiScan, 135, left to right."""
        logo = need(self, "logo")
        self.assertEqual([c.text for c in logo.children], ["NordicLab", "OptiScan", "135"])
        self.assertTrue(logo.inside(need(self, "tabs")))

    def test_logo_is_set_in_impact(self):
        """The author asked for the logo in Impact."""
        rules = re.findall(r"#logo[^{]*\{([^}]*)\}", SHEETS["style.css"])
        self.assertTrue(any(re.search(r"font-family[^;]*Impact", r) for r in rules))

    def test_tabs_follow_the_work(self):
        """Scan, Cut table, Edit, Export: the order a film goes through; Dust before Export, a window of its own, always there (2026-12-13)."""
        nav = need(self, "tabs")
        buttons = [b for b in under(nav, "button") if "data-tab" in b.attrs]  # beside them stands Open a scan…, no window
        self.assertEqual([b.attrs.get("data-tab") for b in buttons], ["scan", "cut", "edit", "dust", "export"])
        self.assertEqual([b.text for b in buttons], ["Scan", "Cut", "Edit", "Dust", "Export"])


class ScannerPanelTests(unittest.TestCase):
    def setUp(self):
        self.panel = need(self, "controls")
        self.scanner = need(self, "scanner")

    def test_panel_is_an_aside_with_side_tabs(self):
        """Scanner and Calibration are the side tabs of the left panel (the scans made before have a window of their own since 2026-12-31)."""
        self.assertEqual(self.panel.tag, "aside")
        tabs = under(need(self, "side-tabs"), "button")
        self.assertEqual([b.attrs.get("data-v") for b in tabs], ["scanner", "calibration"])
        self.assertEqual([b.text for b in tabs], ["Scanner", "Calibration"])
        self.assertTrue(need(self, "side-tabs").inside(self.panel))

    def test_step_headings_in_order(self):
        """The scanner's four steps read top to bottom as the work goes."""
        heads = [h for h in ALL if h.tag == "h3" and "step" in h.classes and (h.inside(self.scanner) or h.inside(need(self, "sc-frames")))]
        self.assertEqual([h.text for h in heads], ["Connect", "Settings", "Preview", "Frames"])
        in_order(self, heads, "step headings")

    def test_step_1_connect(self):
        """Step 1: the status, then the large Connect button, before Eject and New strip."""
        status, conn = need(self, "sc-status"), need(self, "sc-connect")
        eject, new = need(self, "sc-eject"), need(self, "sc-new-strip")
        self.assertIn("big", conn.classes)
        in_order(self, [status, conn, eject, new], "status, Connect, Eject, New strip")
        h1 = [h for h in under(self.scanner, "h3") if h.text == "Connect"][0]
        h2 = [h for h in under(self.scanner, "h3") if h.text == "Settings"][0]
        for n in (status, conn, eject, new):
            self.assertTrue(h1.index <= n.index < h2.index, n.attrs["id"])

    def test_step_2_options(self):
        """Step 2: resolution, emulsion side and the film segment are in #sc-options; no separate sensor choice."""
        opts = need(self, "sc-options")
        for i in ("sc-dpi", "sc-side", "film"):
            self.assertTrue(need(self, i).inside(opts), i)
        self.assertEqual([b.attrs.get("data-v") for b in under(need(self, "film"), "button")], ["colour", "bw", "positive"])
        self.assertNotIn("sc-width", HTML)
        self.assertIsNone(by_id("sc-exposure"))
        self.assertIsNotNone(by_id("set-exposure"))

    def test_the_order_of_the_passes_is_a_setting(self):
        """General: the passes of the frames there and back (as ever) or forward only; app/scanning/scanner.py reads "passorder"."""
        select = need(self, "set-passorder")
        self.assertTrue(select.inside(need(self, "set-general")))
        self.assertEqual([o.attrs.get("value") for o in under(select, "option")], ["both", "forward"])
        settings = (ROOT / "app/static/shared/settings.js").read_text(encoding="utf-8")
        self.assertIn('setPref("passorder", $("set-passorder").value)', settings)
        self.assertIn('pref("passorder", "both") === "forward"', settings)

    def test_the_step_of_the_motor_is_a_setting(self):
        """General: the vendor's half steps, unless the person chose eighth steps; app/scanning/scanner.py reads "motorstep"."""
        select = need(self, "set-motorstep")
        self.assertTrue(select.inside(need(self, "set-general")))
        self.assertEqual([o.attrs.get("value") for o in under(select, "option")], ["vendor", "fine"])
        settings = (ROOT / "app/static/shared/settings.js").read_text(encoding="utf-8")
        self.assertIn('setPref("motorstep", $("set-motorstep").value)', settings)
        self.assertIn('pref("motorstep", "vendor") === "fine"', settings)

    def test_the_film_of_the_open_scan_and_of_the_next_are_two_choices(self):
        edit = need(self, "scan-film")
        self.assertTrue(edit.inside(need(self, "film-section")))  # shown in the Edit window only
        self.assertEqual([b.attrs.get("data-v") for b in under(edit, "button")], ["colour", "bw", "positive"])
        main = SCRIPTS["main.js"]
        self.assertIn('"#film button").forEach((b) => (b.onclick = () => setFilm(b.dataset.v, true)))', main)
        self.assertIn('"#scan-film button").forEach((b) => (b.onclick = () => setFilm(b.dataset.v)))', main)
        self.assertIn('b.dataset.v === nextFilm)', main)

    def test_the_film_can_be_named_beside_its_kind(self):
        field, main = need(self, "film-name"), SCRIPTS["main.js"]
        self.assertTrue(field.inside(need(self, "film-section")))
        self.assertEqual((field.attrs.get("type"), field.attrs.get("maxlength")), ("text", "80"))  # filmname.MOST
        self.assertIn('$("film-name").onchange = nameFilm;', main)
        self.assertIn('fetch("/api/film-name"', main)

    def test_what_is_folded_away_says_what_it_holds(self):
        """Edit begins with the corrections alone; Detail, Curves and Film are folded, their headings say what is set in them."""
        for i in ("detail-section", "film-section"):
            self.assertIn("data-shut", need(self, i).attrs)
        for i, section in (("detail-now", "detail-section"), ("curves-now", "steps-section"), ("film-now", "film-section")):
            self.assertTrue(need(self, i).inside(need(self, section)))
        js = SCRIPTS["main.js"]
        self.assertIn("filmNow();", js.split("function showBw() {")[1].split("if (!bw) return;")[0])  # a change of the kind comes this way (filmTaken)

    def test_another_scan_asked_for_in_edit_opens_in_edit(self):
        """It opens in the window one is in; only a TIFF Pack asked for in Scan opens in Edit: there is nothing to scan of it."""
        self.assertIn('$("film-scans").onclick = () => $("open-scan").click();', SCRIPTS["main.js"])
        js = SCRIPTS["scanner.js"]
        chosen, on = js[js.index("async function openChosen("):js.index('window.addEventListener("optiscan:scans"')].split("function goOn(")
        self.assertNotIn("optiscan-tab", chosen)
        self.assertIn("goOn();", chosen)
        self.assertIn('if (tabNow() === "dust" || (pack && tabNow() === "scan")) sessionStorage.setItem("optiscan-tab", "edit");\n  location.reload();', on)
        self.assertIn('["open-pack", "/api/open-pack", () => goOn(true)]', js)

    def test_a_scan_can_be_opened_from_every_window(self):
        """The list was a side tab of Scan, gone from sight once a scan was open (the author, 2026-12-31): now a button of the top bar, and no window hides it."""
        self.assertTrue(need(self, "open-scan").inside(need(self, "tabs")))
        self.assertNotIn("data-tab", need(self, "open-scan").attrs)
        self.assertNotIn('querySelectorAll("button")', SCRIPTS["tabs.js"])  # it is no window: a press of it does not switch to one
        self.assertNotRegex(read("style.css"), r"#open-scan[^{]*\{[^}]*display: none")

    def test_the_graphics_card_can_be_switched_off(self):
        """General: read by app/scans/dust.py as "graphics", on unless switched off, shown only where there is something to switch."""
        box = need(self, "set-graphics")
        self.assertEqual(box.attrs.get("type"), "checkbox")
        self.assertTrue(box.inside(need(self, "set-general")))
        self.assertIn("hidden", need(self, "set-graphics-row").attrs)
        settings = SCRIPTS["settings.js"]
        self.assertIn('fetch("/api/graphics")', settings)
        self.assertIn('pref("graphics", true) !== false', settings)
        self.assertIn('setPref("graphics", $("set-graphics").checked)', settings)

    def test_notifications_are_off_until_switched_on(self):
        """General: read by app/scanning/scanner.py as "notify", shown only where the system can show one."""
        box = need(self, "set-notify")
        self.assertEqual(box.attrs.get("type"), "checkbox")
        self.assertTrue(box.inside(need(self, "set-general")))
        self.assertIn("hidden", need(self, "set-notify-row").attrs)
        settings = SCRIPTS["settings.js"]
        self.assertIn('fetch("/api/notify")', settings)
        self.assertIn('pref("notify", false) === true', settings)
        self.assertIn('setPref("notify", $("set-notify").checked)', settings)

    def test_a_scan_that_is_only_a_preview_is_said_to_be_one(self):
        """Edit, Export and Dust: a note, hidden for a scan (Scan.only_preview)."""
        for name, section in (("preview-only", "frame-section"), ("ex-preview-only", None)):
            note = need(self, name)
            self.assertIn("hidden", note.attrs)
            if section:
                self.assertTrue(note.inside(need(self, section)))
        self.assertIn('$("preview-only").hidden = !scan.preview;', SCRIPTS["main.js"])
        self.assertIn('$("ex-preview-only").hidden = !scan?.preview;', SCRIPTS["export.js"])
        self.assertIn("el.hidden = !info.preview && !small();", (STATIC / "dust.html").read_text(encoding="utf-8"))

    def test_the_memory_limit_is_a_slider(self):
        """General: the limit in GB, read by the server as "memory", its bounds and what is taken now from /api/memory."""
        slider = need(self, "set-memory")
        self.assertEqual((slider.attrs.get("type"), slider.attrs.get("step")), ("range", "1"))
        self.assertTrue(slider.inside(need(self, "set-general")))
        settings = SCRIPTS["settings.js"]
        self.assertIn('fetch("/api/memory")', settings)
        self.assertIn('setPref("memory", Number($("set-memory").value))', settings)

    def test_resolution_is_one_choice(self):
        """One Resolution select: Ultra 7200 (both rows kept), 3600 (both rows averaged), 1800 (and the lines averaged)."""
        select = need(self, "sc-dpi")
        self.assertEqual([(o.attrs.get("value"), o.text.strip()) for o in under(select, "option")],
                         [("7200", "7200 Ultra"), ("3600", "3600"), ("1800", "1800")])

    def test_step_3_preview_then_scan(self):
        """Step 3: Preview comes after the options and before Scan quality and the frames; no strip scan."""
        self.assertIsNone(by_id("sc-scan"))
        in_order(self, [need(self, "sc-options"), need(self, "sc-preview"), need(self, "quality"), need(self, "sc-frames")],
                 "options, Preview, quality, frames")

    def test_no_question_after_an_eject_and_a_warning_before_a_frame_is_replaced(self):
        """After Eject nothing is asked (New strip is its own button); frames chosen again are warned about beside Scan."""
        for gone in ("sc-next", "sc-next-new", "sc-next-same"):
            self.assertIsNone(by_id(gone), gone)
        self.assertNotIn("same-film", (STATIC / "scan/scanner.js").read_text(encoding="utf-8"))
        in_order(self, [need(self, "sc-frames-note"), need(self, "sc-replace"), need(self, "sc-frames-go")], "note, warning, Scan")
        self.assertTrue(need(self, "sc-replace").inside(need(self, "sc-frames")))

    def test_the_project_can_be_deleted_after_an_export_with_an_asking_dialog(self):
        """Export tab: Delete project... (hidden while no scan is open), asked in a dialog with Delete and Keep, Keep focused."""
        button, ask = need(self, "ex-delete"), need(self, "project-ask")
        self.assertIn("hidden", button.attrs)
        self.assertTrue(button.attrs.get("title"))
        self.assertEqual(ask.tag, "dialog")
        keep, delete = need(self, "project-keep"), need(self, "project-delete")
        for b in (keep, delete):
            self.assertTrue(b.inside(ask) and b.attrs.get("title"), b.attrs["id"])
        self.assertIn("autofocus", keep.attrs)
        in_order(self, [delete, keep], "Delete, Keep")

    def test_step_4_frame_by_frame(self):
        """Step 4: Optimal and OptiScan all above the list, the large Scan these frames last."""
        frames = need(self, "sc-frames")
        parts = [need(self, i) for i in ("sc-frames-best", "sc-frames-colours", "sc-frame-list", "sc-frames-go")]
        for p in parts:
            self.assertTrue(p.inside(frames), p.attrs["id"])
        in_order(self, parts, "step 4")
        self.assertIn("big", parts[-1].classes)
        last = [n for n in under(frames, "button")][-1]
        self.assertIs(last, parts[-1])

    def test_quality_follows_the_scanner(self):
        """Scan quality sits right after the scanner section, and the frames after it, in the same panel."""
        q = need(self, "quality")
        self.assertEqual(q.tag, "section")
        siblings = [c for c in self.panel.children if c.tag == "section"]
        self.assertEqual(siblings.index(q), siblings.index(self.scanner) + 1)
        self.assertEqual(siblings.index(need(self, "sc-frames")), siblings.index(q) + 1)

    def test_the_quality_bars_take_no_markup_from_the_scan(self):
        """The bars are written as HTML; the name of a channel comes from scan.json, which may be someone else's file.
        The colour of a bar is its place (red, green, blue), never text of the scan."""
        js = SCRIPTS["quality.js"]
        self.assertFalse("${ch.name}" in js, "a channel's name from the scan is written into the HTML of the bars")
        self.assertTrue('const COLOURS = ["red", "green", "blue"];' in js, "the colours of the bars, by place")


class WordsTests(unittest.TestCase):
    def test_scan_tab_buttons_are_words(self):
        """The buttons of the Scan tab's panels (scanner, calibration) and of the window that opens scans are words, not icons: the author could not
        tell what the old icons did."""
        for panel in ("scanner", "open-ask", "calibration"):
            for n in under(need(self, panel), "button"):
                self.assertNotIn("data-icon", n.attrs, f"#{panel}: {n.attrs.get('id') or n.text}")
                self.assertTrue(n.text, f"#{panel}: a button without words: {n.attrs.get('id')}")

    def test_scans_made_before_can_be_opened(self):
        """The window "Open a scan" has the list of scans; the corrections of the scan on screen are kept before another is opened."""
        self.assertEqual(need(self, "open-ask").tag, "dialog")
        self.assertEqual(need(self, "scan-list").attrs.get("data-journal"), "no")  # the name of a scan is nobody's business but its owner's
        js = (STATIC / "scan/scanner.js").read_text(encoding="utf-8")
        self.assertIn("await openOnServer(s.path ? { path: s.path } : { name: s.name })", js)
        self.assertIn('["open-pack", "/api/open-pack"', js)
        for i in ("scan-list", "open-folder", "open-pack", "open-close", "open-error"):
            self.assertTrue(need(self, i).inside(need(self, "open-ask")))

    def test_settings_window_has_a_fixed_size(self):
        """The Settings window keeps its size whichever page is shown, so that its header does not move, and never outgrows the
        window: a height fixed in pixels would stand over the edge of a short one, so it is capped by the viewport, and the page
        inside (not the window) scrolls."""
        css = (STATIC / "shared/style.css").read_text(encoding="utf-8")
        rule = css[css.index("#settings {"):].split("}")[0]
        self.assertRegex(rule, r"\n?\s*height: min\(\d+px, calc\(100vh - \d+px\)\)", "a height, capped by the viewport")
        self.assertNotIn("max-height", rule)
        self.assertIn("width: 460px", rule)
        self.assertIn("max-width: calc(100vw - 40px)", rule)
        self.assertIn("overflow: hidden", rule)
        flex = css[css.index("#settings[open]"):].split("}")[0]
        self.assertIn("flex-direction: column", flex)
        page = css[css.index(".set-page {"):].split("}")[0]
        self.assertIn("min-height: 0", page)  # without it a flex child does not shrink below its content and pushes the window out
        self.assertIn("overflow-y: auto", page)
        self.assertIn("overflow-x: hidden", page)  # a row too wide is cut by the page, never scrolls it sideways (tests/page/uifit.mjs sees that)
        for i in ("set-keys", "set-panels", "set-general"):  # tests/page/uifit.mjs: the pages scroll along y only
            self.assertEqual(need(self, i).attrs.get("data-fit"), "scroll-y")
        self.assertEqual(need(self, "export-view").attrs.get("data-fit"), "scroll-y")
        self.assertIn("overflow-x: hidden", css[css.index("#app.tab-export #export-view"):].split("}")[0])
        slider = css[css.index(".slider {"):].split("}")[0]
        self.assertIn("minmax(0, 1fr)", slider)  # else the range input's own width pushes the value label out of its row

    def test_settings_general_has_the_scans_folder(self):
        """General shows the scans folder with Choose, Default and Show, as the Mac app's menu item did before it was removed."""
        for i in ("set-folder", "set-folder-before", "set-folder-choose", "set-folder-default", "set-folder-show"):
            self.assertTrue(need(self, i).inside(need(self, "set-general")), i)
        js = (STATIC / "shared/settings.js").read_text(encoding="utf-8")
        self.assertIn("chooseScans({})", js)
        self.assertIn("chooseScans({ default: true })", js)
        self.assertIn("/api/scans/folder", js)
        self.assertIn("f.path === f.default", js)  # Default is disabled when the folder already is the default

    def test_settings_about_is_in_general(self):
        """The About controls (version, updates, report, Ko-fi and GitHub) are in the General page of Settings."""
        for i in ("set-version", "set-updates", "set-update-check", "set-report", "set-support", "set-repo"):
            self.assertTrue(need(self, i).inside(need(self, "set-general")), i)

    def test_update_note_is_in_the_top_bar_and_hidden(self):
        """A newer version is said by #update-note in the top bar, hidden until the check finds one."""
        note = need(self, "update-note")
        self.assertTrue(note.inside(need(self, "tabs")))
        self.assertIn("hidden", note.attrs)

    def test_update_check_follows_the_setting_and_links_go_through_the_server(self):
        """settings.js asks /api/update only unless the setting is off; links open through /api/link, not from the page."""
        js = (STATIC / "shared/settings.js").read_text(encoding="utf-8")
        self.assertIn('if (pref("updates", true) !== false) checkUpdate(false);', js)
        self.assertEqual(js.count("/api/update"), 1)
        self.assertIn("/api/link", js)
        self.assertNotIn("window.open", js)
        for i in ("set-support", "set-repo", "set-guide", "update-note"):
            self.assertNotIn("target", need(self, i).attrs, i)
            self.assertNotIn("http", need(self, i).attrs.get("href") or "", i)

    def test_cut_loupe_keeps_clear_of_the_bar(self):
        """The loupe's place is the shared loupeSpot, which keeps it below the bar of buttons; the Cut table does not place it itself."""
        bar = (STATIC / "shared/viewbar.js").read_text(encoding="utf-8")
        self.assertIn("export const BAR", bar)
        self.assertIn("within(ly, BAR,", bar)
        cut = (STATIC / "cut/cutview.js").read_text(encoding="utf-8")
        self.assertIn("loupeSpot(x, y, r)", cut)
        self.assertNotIn("x + 22", cut)

    def test_cut_frame_clears_the_bar_at_every_size(self):
        """The Cut table's frame is placed below the bar (TOP) in every size, not only when shown whole, so that its first lines can be scrolled clear of the buttons."""
        js = (STATIC / "cut/cutview.js").read_text(encoding="utf-8")
        self.assertIn("(r.height - TOP) / h", js)
        self.assertIn("const middle = ", js)

    def test_cut_view_has_no_hint_over_the_picture(self):
        """The Cut table's picture carries no hint, as the Scan view's: it would lie over the frame beside the loupe."""
        self.assertEqual(need(self, "cut-view").attrs.get("data-tip"), "")
        self.assertNotIn("title", need(self, "cut-view").attrs)
        self.assertIn('stage.dataset.tip = ""', (STATIC / "cut/cutview.js").read_text(encoding="utf-8"))

    def test_empty_scan_view_does_not_offer_opening_scans(self):
        """Opening scans is put away: the empty Scan view must not say so."""
        self.assertNotIn("or open a scan", (STATIC / "scan/scanview.js").read_text(encoding="utf-8"))

    def test_cut_view_shares_the_scan_views_bar(self):
        """The Cut table's large view has the Scan view's buttons from viewbar.js."""
        js = (STATIC / "cut/cutview.js").read_text(encoding="utf-8")
        self.assertIn('from "../shared/viewbar.js"', js)
        self.assertIn('from "../shared/viewbar.js"', (STATIC / "scan/scanview.js").read_text(encoding="utf-8"))
        self.assertIn('"cut-zoom"', js)
        self.assertIn("cut-loupe-on", js)

    def test_scan_strip_says_what_it_scans(self):
        """The frames' scan button says just Scan."""
        self.assertEqual(need(self, "sc-frames-go").text, "Scan")

    def test_export_says_which_scan(self):
        """The Export tab names the scan its frames come from: the open scan is not shown anywhere else there."""
        self.assertRegex(SCRIPTS["export.js"], r'\$\("ex-count"\)\.textContent = scan \? `[^`]*\$\{scan\.name\}')


class EditAndExportControlsTests(unittest.TestCase):
    def test_view_section_is_gone_and_its_controls_are_in_the_top_bar(self):
        """The bottom View section duplicated the top bar: Cells and the sRGB proof are buttons there now."""
        self.assertIsNone(by_id("view-section"))
        bar = need(self, "viewbar")
        for i in ("cells", "preview"):
            self.assertTrue(need(self, i).inside(bar), i)
            self.assertTrue(need(self, i).attrs.get("title"), i)
        self.assertIn("proof", need(self, "preview").attrs["title"].lower())

    def test_cell_tools_stand_above_the_picture(self):
        """Colour / Tone are large tabs above the picture, with the step and the tones in boxes of their own beside them."""
        tools = need(self, "tools")
        for i in ("mode", "step", "range", "reset-ranges"):
            self.assertTrue(need(self, i).inside(tools), i)
        self.assertTrue(tools.inside(need(self, "editor")))
        self.assertIn("tabs", need(self, "mode").classes)

    def test_export_has_progress_preview_and_instagram_options(self):
        """Export: a progress bar and a preview, and fit, border size and colour for Instagram, all with titles."""
        self.assertTrue(need(self, "ex-progress").inside(need(self, "export-section")))
        self.assertTrue(need(self, "ex-stop").inside(need(self, "ex-progress")))  # only there while an export runs
        self.assertTrue(need(self, "ex-preview").inside(need(self, "export-view")))
        self.assertTrue(need(self, "ex-frames").inside(need(self, "export-view")))  # the strip beside the large picture
        self.assertIn('card.querySelector("label").onclick = (e) => e.stopPropagation()', SCRIPTS["export.js"])  # the box ticks, a click on the frame only shows it
        js = SCRIPTS["export.js"]
        for word in ("/api/export/preview", "margin_colour", "As is", "estimating", "X-Dust"):
            self.assertIn(word, js)
        self.assertIn("title=\"Border", js)

    def test_frames_are_turned_upright_by_a_setting_not_a_button(self):
        """The cut table has no Auto button: the settings window switches the turn at opening on and off."""
        self.assertIsNone(by_id("turn-auto"))
        self.assertIsNone(by_id("turn-undo"))
        self.assertEqual(need(self, "set-autoturn").attrs.get("type"), "checkbox")
        self.assertIn('setPref("autoturn"', SCRIPTS["settings.js"])
        self.assertNotIn("/api/upright", SCRIPTS["tabs.js"])

    def test_what_was_learned_is_applied_by_a_button_and_switched_on_in_the_settings(self):
        """Learned from the exports: off when nothing is said, here as in app/scans/learn.py; switched on, Edit has a button that applies
        it to the frame and one that goes back to Auto. Nothing but the press applies it."""
        row = need(self, "learned")
        self.assertTrue(row.inside(need(self, "frame-section")))
        self.assertIn("hidden", row.attrs)
        for i in ("learned-seg", "learned-note"):
            self.assertTrue(need(self, i).inside(row))
        js, settings = SCRIPTS["main.js"], SCRIPTS["settings.js"]
        self.assertIn('$("learned").hidden = pref("learn", false) !== true', js)
        self.assertEqual(js.count("offer.settings"), 1)  # applied in one place only, by the button
        self.assertEqual(need(self, "set-learn").attrs.get("type"), "checkbox")
        self.assertIn('pref("learn", false) === true', settings)
        self.assertIn('await setPref("learn"', settings)  # written before the frames are asked for again
        self.assertIn("/api/learned", settings)
        self.assertIn('"optiscan:learn"', settings)
        self.assertIn('"optiscan:learn"', js)
        self.assertEqual(need(self, "set-learn-forget").tag, "button")
        self.assertFalse(need(self, "set-learn-forget").inside(need(self, "set-learn-row")))  # a click on the words of a label presses its first button

    def test_parts_being_tried_are_off_until_the_settings_switch_them_on(self):
        """Grain softening (noise reduction): a checkbox in the settings, off when not said, and the style sheet
        hides the slider by the class settings.js sets."""
        js, css = SCRIPTS["settings.js"], read("style.css")
        for name in ("grain",):
            self.assertEqual(need(self, f"set-{name}").attrs.get("type"), "checkbox")
            self.assertIn(f'pref("{name}", false) !== true', js)
            self.assertIn(f'setPref("{name}"', js)
            self.assertIn(f".no-{name} ", css)
        self.assertIn(".no-grain .slider:has(#grain)", css)

    def test_the_colour_has_a_reset_of_its_own_above_its_steps(self):
        """Reset frame takes every correction. This one stands in words above red, green and blue, and goes with them for a black and white film."""
        order = [n.attrs.get("id") for n in need(self, "frame-section").children if n.attrs.get("id")]
        self.assertEqual(order[order.index("pack") - 1], "colour-row")
        self.assertIn('const PULLS = ["Red", "Green", "Blue"];', SCRIPTS["main.js"])  # the names of the pictures round the middle, not of darkroom filters
        button = need(self, "reset-colour")
        self.assertTrue(button.inside(need(self, "colour-row")))
        self.assertNotIn("data-icon", button.attrs)
        self.assertIn(">Reset colour</button>", read("index.html"))
        self.assertIn("#app.bw #colour-row", read("style.css"))
        self.assertIn('action("reset-colour", "Reset colour"', SCRIPTS["main.js"])

    def test_brightness_contrast_and_saturation_have_resets_of_their_own_beside_their_numbers(self):
        """There only while there is something to put back; the place stays, so that nothing moves, and no hint shows over an empty one."""
        self.assertIn("#frame-section :is(.resets, .slider) button:disabled { visibility: hidden; }", read("style.css"))
        for script in ("tips.js", "actions.js"):
            self.assertIn('getComputedStyle(el).visibility !== "hidden"', SCRIPTS[script])
        for kind in ("brightness", "contrast", "saturation"):
            row = next(n for n in need(self, "frame-section").children if need(self, kind).inside(n))
            self.assertTrue(need(self, f"reset-{kind}").inside(row))
            self.assertIn(f">Reset {kind}</button>", read("index.html"))
            self.assertIn(f'action("reset-{kind}"', SCRIPTS["main.js"])

    def test_the_steps_stand_in_one_order(self):
        """20 first, to see where to go; the settings, the page and the server's list alike."""
        from optiscan.picture import chain

        js = SCRIPTS["main.js"]
        steps = json.loads(re.search(r"const STEPS = (\[.*?\]);", js).group(1))
        self.assertEqual(steps, list(chain.STEPS))
        found = re.search(r'id="set-step">(.*?)</select>', read("index.html")).group(1)
        self.assertEqual([float(v) for v in re.findall(r"<option>([\d.]+)</option>", found)], steps)
        self.assertIn('pref("step", 20)', SCRIPTS["settings.js"])
        self.assertIn('pref("narrow", true) !== false', js)
        self.assertIn('pref("narrow", true) !== false', SCRIPTS["settings.js"])

    def test_a_double_click_puts_a_slider_back_to_its_default(self):
        """Every slider of Edit, on its whole row; the hint says so. The default is the one Reset frame uses (clean of ring.js)."""
        for i in ("brightness", "contrast", "saturation", "sharpen", "grain", "microcontrast"):
            self.assertIn("Double click: back to the default", need(self, i).parent.attrs["title"], i)
        self.assertRegex(SCRIPTS["main.js"], r'parentElement\.addEventListener\("dblclick", \(\) => \{ cur\(\)\[k\] = clean\(\{\}\)\[k\]; changed\(\); \}\)')

    def test_dust_is_marked_by_hand_and_always_there(self):
        """Dust (2026-12-13): a window of the editor with no setting to switch it on; marks are put by hand and
        repaired. The finder (Find dust, Take all, its rings and sensitivity) and the samples kept for it are not
        on the page: it took gaps in foliage for dust."""
        page, js, css = read("dust.html"), SCRIPTS["settings.js"], read("style.css")
        self.assertNotIn("set-dust", read("index.html") + js)
        self.assertNotIn("no-dust", js + css)
        for word in ('id="repair"', 'data-kind="dust"', 'data-kind="scratch"', 'id="erase"', 'id="undo"', "marks/"):
            self.assertIn(word, page)
        self.assertIn(">Erase mark</button>", page)  # "Erase" alone reads as "erase from the picture"
        for word in ('id="object"', 'id="remove"', 'id="tool"', "#remove-row[hidden] { display: none; }"):  # Remove object; without the rule .row shows the hidden row
            self.assertIn(word, page)
        self.assertNotIn('data-kind="area"', page)  # it marked a part as looked through, for the samples of the finder: nothing read it any more
        for word in ("Find dust", "Take all", "found/", "find/", "samples", "Sensitivity", "Rings", "finder"):
            self.assertNotIn(word, page)

    def test_infrared_is_offered_only_where_there_is_infrared(self):
        """The settings start hidden and settings.js shows them when the server says infrared is offered; the Dust
        window's Infrared section starts hidden and is shown for a scan with an infrared picture. With an OpticFilm 135
        none of it is ever seen."""
        js, page = SCRIPTS["settings.js"], read("dust.html")
        for name in ("set-infrared-row", "set-infrared-mode-row", "set-infrared-dpi-row"):
            self.assertIn("hidden", need(self, name).attrs)
            self.assertIn(f"#{name}[hidden]", read("style.css"))
        self.assertEqual(need(self, "set-infrared").attrs.get("type"), "checkbox")
        self.assertEqual(re.findall(r'<option value="(\w+)">', re.search(r'id="set-infrared-mode">(.*?)</select>', read("index.html")).group(1)), ["toggle", "separate"])
        self.assertEqual(re.findall(r'<option value="(\w+)">', re.search(r'id="set-infrared-dpi">(.*?)</select>', read("index.html")).group(1)),
                         ["3600", "1800"])  # scanner.INFRARED_DPIS
        self.assertIn('setPref("infrared_dpi", Number(', js)
        for word in ("/api/infrared", 'setPref("infrared"', 'setPref("infrared_mode"', 'pref("infrared", true) !== false'):
            self.assertIn(word, js)
        self.assertIn('<section id="ir" hidden>', page)
        for word in ('id="redo-ir"', "$('ir').hidden = !info.infrared", "infrared/"):
            self.assertIn(word, page)

    def test_the_ways_of_infrared_are_the_servers(self):
        """The page has no default of its own for the way and the resolution, and shows only the ways the scanner can be
        asked for (scanner.infrared_choice): of one way that is the one already there is nothing to choose."""
        js = SCRIPTS["settings.js"]
        for word in ("infrared.modes.includes(o.value)", "infrared.mode", "String(infrared.dpi)", 'infrared.modes.includes("separate")'):
            self.assertIn(word, js)
        for word in ('pref("infrared_mode"', 'pref("infrared_dpi"'):
            self.assertNotIn(word, js)
        self.assertNotIn("135i", need(self, "set-infrared-row").attrs["title"])  # an 8200i and an 8300i have the light too

    def test_a_report_is_agreed_to_before_it_is_written(self):
        """The person sees what the zip will hold (GET /api/report) and only the button of that window writes it."""
        js, ask = SCRIPTS["settings.js"], need(self, "report-ask")
        self.assertEqual(ask.tag, "dialog")
        for i in ("report-ask-text", "report-go", "report-keep"):
            self.assertTrue(need(self, i).inside(ask), i)
        self.assertIn("autofocus", need(self, "report-keep").attrs)
        first, then = js.split("async function reportProblem()")[1].split("async function makeReport()")
        self.assertIn('fetch(`/api/report${box.checked ? "?actions=1" : ""}`)', first)
        self.assertIn('$("report-actions-row").hidden = held.journal !== true', first)  # the journal of actions: offered when there is one
        self.assertTrue(need(self, "report-actions").inside(ask))
        self.assertNotIn("POST", first)
        self.assertIn('fetch("/api/report", { method: "POST"', then)
        self.assertIn("textContent: line", first)  # what the server says is never read as HTML
        self.assertIn("logs of the steps", need(self, "set-report").attrs["title"])

    def test_the_scanner_is_named_whenever_one_answered(self):
        """The name under the status rows is the snapshot's "model" and nothing else: the server tells it from the
        first answer of a scanner until it is gone (tests/editor/test_scanner.py), a 135i that is only read included. It
        does not hang on the wording of a message."""
        js = SCRIPTS["scanner.js"]
        self.assertIn('const model = s.model || "";', js)
        self.assertIn("const shown = JSON.stringify([s.connected, s.holder, model]);", js)
        self.assertIn('if (redraw && model) {', js)
        self.assertIn('m.textContent = model.replace(/^OpticFilm /, "")', js)  # short ("135i"); the whole name in the title
        self.assertNotIn("Reading only", js)
        self.assertIn("#sc-status .model", read("style.css"))

    def test_an_opening_of_a_dust_frame_that_was_overtaken_changes_nothing(self):
        """The marks of one frame must not arrive under another (code review of 2026-12-18): the first opening of a
        frame with an infrared picture takes seconds on the server, and the next stroke would save them there. Every
        await of open() is followed by a check that no later opening began; the page says what it waits for."""
        page = read("dust.html")
        body = re.search(r"async function open\(n\) \{(.*?)\n\n", page, re.S).group(1)
        self.assertTrue(body.startswith(" const turn = ++opening;"))
        stops = re.findall(r"await [^;]+;\s*(if \(turn != opening\) return;)?", body)
        self.assertEqual(len(stops), 2)
        self.assertTrue(all(stops), body)
        self.assertLess(body.index("if (turn != opening) return;\n  if (kept.error)"), body.index("finding = false; marks = kept.marks"))
        self.assertLess(body.index("finding = false; marks = kept.marks"), body.index("picture = img"))
        self.assertIn(".then(i => { if (turn == opening)", body)
        self.assertIn("finding ? 'Finding dust in infrared…'", page)
        self.assertIn("finding = !!info.infrared", body)
        # the other waits of the page: what comes back is of the frame that asked, or is dropped
        for name in ("repair", "redoInfrared"):
            tail = re.search(rf"async function {name}\(\) \{{(.*?)\n\n", page, re.S).group(1).split("const turn = opening;")[1]
            self.assertTrue(tail.startswith(" if (frame != n) return;"))
            waits = re.findall(r"await [^;]+;\s*(if \(turn != opening\) return;)?", tail)
            self.assertTrue(waits and all(waits), tail)
        # a saving counts the marks of the frame it was made in, at that moment; the answer may come when another is open
        save = re.search(r"function save\(more\) \{(.*?)\}\n", page, re.S).group(1)
        self.assertIn("waiting.set(frame, {", save)
        self.assertIn("m: marks.length, k: checked.length", save)
        send = re.search(r"async function send\(\) \{(.*?)\n  sending = null;", page, re.S).group(1)
        self.assertIn("info.marked[n] = w.m; info.checked[n] = w.k", send.split("await")[1])
        self.assertIn("kept.infrared_bw", page)

    def test_the_cut_panel_says_what_is_there_and_what_the_mouse_does(self):
        """Frames (how many, Without crop, Auto crop, Trim), the chosen frame (its size, the turns, Remove) and a list
        of what the mouse does on the pass."""
        for i in ("cut-count", "cut-auto", "cut-reset", "cut-trim", "cut-note", "cut-chosen", "turn-left", "turn-right", "cut-remove", "cut-help"):
            need(self, i)
        js = SCRIPTS["cut.js"]
        self.assertIn('$("cut-remove").onclick', js)
        self.assertIn('$("cut-chosen").textContent', js)
        self.assertIn('$("cut-count").textContent', js)


    def test_the_cut_panel_splits_and_merges_frames(self):
        """Split (the chosen frame in two) and Merge with next sit beside Remove, and the help names them."""
        for i in ("cut-split", "cut-merge"):
            self.assertTrue(need(self, i).inside(need(self, "frames-cut")), i)
        js = SCRIPTS["cut.js"]
        self.assertIn('$("cut-split").onclick', js)
        self.assertIn('$("cut-merge").onclick', js)
        self.assertIn("Split, Merge", HTML)

    def test_the_holder_is_chosen_beside_the_frames_and_the_frames_say_it(self):
        """Scan › Frames: the holder (Auto, Strip, Panorama, Slides) beside the heading, kept as "holder" (decision of
        2026-12-18: not in Settings); a change finds the preview's frames anew and asks the server to cut the open scan
        anew. The note under the frames says what the preview found, on one line."""
        select = need(self, "sc-holder")
        self.assertTrue(select.inside(need(self, "sc-frames")))
        self.assertIsNone(by_id("set-holder"))
        self.assertEqual(re.findall(r'<option value="(\w+)">', HTML[HTML.index('id="sc-holder"') :].split("</select>")[0]),
                         ["auto", "strip", "panorama", "slides"])
        js = SCRIPTS["scanner.js"]
        self.assertIn('setPref("holder"', js)
        self.assertIn('"/api/cut/holder"', js)
        self.assertIn("plan.holder", js)
        self.assertEqual(need(self, "sc-frames-note").attrs.get("data-fit"), "elide")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_what_a_click_does_is_said_also_at_the_end_of_the_scale(self):
        """In the shadows, mids and highs a colour ends at 60: the line above the pictures then does not promise a step."""
        code = """import { clean, geometry, stepText, wheelSide } from %s;
const red = { name: "redder", cmy: [1, 0, 0], brightness: 0, contrast: 0 }, s = clean({}); s.ranges.shadows.cmy = [60, 0, 0];
const side = (W, H, dw, dh) => { const g = geometry(W, H, dw, dh, true, 6, [0.5, 0.5, 1], "whole", "large"), w = wheelSide(g); return [w, W - 10 - w >= g.sc[0] + g.hw || H - 6 - w >= g.sc[1] + g.hh]; };
console.log(JSON.stringify([stepText(s, red, 20, "all"), stepText(s, red, 20, "shadows"), stepText(clean({}), red, 20, "shadows"), side(1160, 740, 2, 3), side(1160, 740, 3, 2), side(580, 480, 3, 2)]));"""
        out = subprocess.run(["node", "--input-type=module", "-e", code % json.dumps((STATIC / "edit" / "ring.js").as_uri())], capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
        self.assertEqual(out.returncode, 0, out.stderr)
        *said, tall, wide, small = json.loads(out.stdout)
        self.assertEqual(said, ["Redder by 20", "Redder in the shadows: as far as it goes", "Redder by 20 in the shadows"])
        self.assertEqual(tall, [140, True])  # beside a tall frame, and under a wide one no larger than the room there
        self.assertTrue(96 <= wide[0] <= 140 and 96 <= small[0] <= 140, (wide, small))

    def test_the_tiles_are_drawn_with_the_settings_a_click_gives(self):
        """A tile is drawn as look(sectorSettings(cur(), ...)), the settings a click on it gives (main.js `pick`), not
        from settings that went through look() already: on a slide look() divides the contrast, and twice made the
        "more contrast" tile flatter than the middle."""
        js = SCRIPTS["main.js"]
        self.assertTrue("put(k, look(sectorSettings(cur(), sec, state.step, state.range)))" in js, "the tiles of draw()")
        self.assertFalse("look(sectorSettings(s," in js, "a tile from settings that went through look() already")

    def test_the_cells_of_edit_have_three_layouts_and_large_comes_first(self):
        """Large (the picture in the middle, the corrections small beside it), Tiles, Ring: buttons of the view bar in the
        order key T goes through them; without a stored choice the first."""
        found = re.search(r'id="layout">(.*?)</span>', read("index.html"), re.S).group(1)
        self.assertEqual(re.findall(r'data-v="(\w+)"', found), ["large", "tiles", "ring"])
        self.assertIn('const LAYOUTS = ["large", "tiles", "ring"];', SCRIPTS["main.js"])
        self.assertIn('pref("layout") : "large"', SCRIPTS["main.js"])
        for name in re.findall(r'data-icon="(\w+)"', found):
            self.assertRegex(SCRIPTS["icons.js"], rf"\b{name}: `<")

    def test_the_formats_of_the_export_are_the_servers(self):
        """docs/how-to.md: the page names the folder and the ending of a file as the server writes them."""
        from app.scans import exports

        js = SCRIPTS["export.js"]

        def table(name):
            return dict((k or q, v) for q, k, v in re.findall(r'(?:"([\w-]+)"|(\w+)): "([^"]*)"', re.search(rf"const {name} = \{{(.*?)\}}", js, re.S)[1]))

        self.assertEqual(table("EXT"), {k: exports.EXPORT_EXT.get(k, "jpg") for k in exports.EXPORT_FOLDERS})
        self.assertEqual((set(table("FORMATS")), set(table("SHORT"))), (set(exports.EXPORT_FOLDERS),) * 2)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_a_dng_holds_the_scan_until_the_finished_picture_is_chosen(self):
        js = SCRIPTS["export.js"]
        code = "let scan = null;\n" + js[js.index("const FORMATS = "):js.index("let scan = null;")] + js[js.index("const isTiff = "):js.index("const keep = ")] + """
const out = [];
for (const held of [undefined, "scan", "developed", "other"]) out.push(options({ format: "dng", holds: held }).holds);
out.push(options({ format: "jpeg" }).holds ?? null);
console.log(JSON.stringify(out));
"""
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual((done.stderr, json.loads(done.stdout or "[]")), ("", ["scan", "scan", "developed", "scan", None]))

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_the_export_asks_for_the_folder_once_for_a_film(self):
        """Nothing is written before the person said where to; a folder of another film, or one kept by 0.3.6, is never used by itself."""
        js = SCRIPTS["export.js"]
        body = js[js.index("const $ = "):js.index("function drawTargets()")] + js[js.index("const plural = "):js.index("window.optiscanExport = ")]
        code = """
const nodes = {}, sent = []; let picks = [], gone = [], kept = { export: { targets: [{ on: true, format: "jpeg", folder: "/old", folderText: "~/old" }, { on: true, format: "dng" }] } };
const node = () => ({ open: false, heard: [], textContent: "", addEventListener(k, f) { this.heard.push(f); }, showModal() { this.open = true; act.shift()?.(); },
  close() { this.open = false; for (const f of this.heard.splice(0)) f(); }, focus() {}, querySelector: () => ({}) });
globalThis.document = { getElementById: (id) => nodes[id] ??= node() };
globalThis.window = {};
const pref = (k, other) => kept[k] ?? other, setPref = (k, v) => { kept[k] = v; }, count = () => drawWhere(), note = () => {}, lastPart = (path) => path.split("/").pop();
let now = { ready: true, name: "b", path: "/scans/b", film_of: "a", frames: [1, 2] }, act = [];
globalThis.fetch = async (url, o) => {
  const body = o?.body && JSON.parse(o.body);
  if (url === "/api/scan") return { ok: true, json: async () => now };
  if (url === "/api/export-folder") return { ok: true, status: 200, json: async () => picks.shift() };
  if (o?.method === "POST") {
    sent.push([url, body.targets.map((t) => t.folder ?? null)]);
    const lost = gone.shift();
    return { ok: !lost, status: lost ? 400 : 200, json: async () => (lost ? { error: "not there", gone: true } : { seconds: 1, results: body.targets.map(() => ({ files: ["f"] })) }) };
  }
  return { ok: true, json: async () => ({ running: false }) };
};
""" + body + """
const out = {}, press = (id) => () => $(id).onclick();
act = [press("ex-ask-cancel")]; await run([1]); out.cancelled = [sent.length, $("saved").textContent];
picks = [{ cancelled: true }, { path: "/pics", text: "~/pics" }];
act = [async () => { await $("ex-ask-choose").onclick(); await new Promise((r) => setTimeout(r, 5)); out.open = whereAsk.open; $("ex-ask-choose").onclick(); }];
await run([1]); out.chosen = sent.splice(0);
now = { ...now, name: "c", path: "/scans/c" }; await run([1]); out.same = sent.splice(0);  // another scan of the film: not asked
now = { ...now, name: "d", path: "/scans/d", film_of: "d" }; act = [press("ex-ask-beside")]; await run([1]); out.other = sent.splice(0);
now = { ...now, name: "c", path: "/scans/c", film_of: "a" }; gone = [true]; act = [() => { out.why = $("ex-ask-error").textContent; out.again = $("ex-ask-last-row").hidden; $("ex-ask-beside").onclick(); }];
await run([1]); out.gone = sent.splice(0);
kept.export_to.films["/scans/z"] = { folder: "/pics/two", text: "~/pics/two" }; now = { ...now, name: "e", path: "/scans/e", film_of: "e" };
act = [() => { out.last = [$("ex-ask-last-row").hidden, $("ex-ask-last").textContent]; $("ex-ask-last").onclick(); }]; await run([1]); out.last.push(sent.splice(0), $("saved").textContent);
delete kept.export_to.films["/scans/z"]; delete kept.export_to.films["/scans/e"];
out.kept = kept.export_to.films;
console.log(JSON.stringify(out));
"""
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stderr, "")
        got = json.loads(done.stdout)
        self.assertEqual(got["cancelled"], [0, "Not exported: no folder was chosen."])
        self.assertTrue(got["open"])  # the dialog of the system closed without a folder: the question stands
        self.assertEqual(got["chosen"], [["/api/export?scan=b", ["/pics", "/pics"]]])
        self.assertEqual(got["same"], [["/api/export?scan=c", ["/pics", "/pics"]]])
        self.assertEqual(got["other"], [["/api/export?scan=d", [None, None]]])
        self.assertEqual((got["why"], got["gone"]), ("not there", [["/api/export?scan=c", ["/pics", "/pics"]], ["/api/export?scan=c", [None, None]]]))
        self.assertTrue(got["again"])  # the folder that is gone is not offered
        self.assertEqual(got["last"], [False, "Into two again", [["/api/export?scan=e", ["/pics/two", "/pics/two"]]], "Exported: 2 files into two"])  # by one press, never by itself
        self.assertEqual(got["kept"], {"/scans/d": {"beside": True}, "/scans/a": {"beside": True}})

    def test_the_question_of_the_folder_lies_over_every_window(self):
        """Edit's "Export this frame" asks it too: it is a dialog of the page, not a part of the Export window."""
        ask = need(self, "ex-ask")
        self.assertEqual(ask.tag, "dialog")
        self.assertFalse(ask.inside(need(self, "app")))
        for i in ("ex-ask-choose", "ex-ask-beside", "ex-ask-cancel"):
            self.assertTrue(need(self, i).inside(ask), i)
        in_order(self, [need(self, "ex-where"), need(self, "ex-go")], "the folder, Export")

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_closing_waits_for_an_export(self):
        js = SCRIPTS["export.js"]
        body = js[js.index("const leave = $("):js.index("window.optiscanLeaving = ")]
        code = """
const nodes = {}, log = []; let slow = 0;
const node = () => ({ open: false, addEventListener() {}, showModal() { this.open = true; }, close() { this.open = false; }, focus() {} });
const $ = (id) => nodes[id] ??= node();
globalThis.window = { pywebview: { api: { finish: () => log.push("finish"), quit: () => log.push("quit") } },
  optiscanSave: async () => { await new Promise((r) => setTimeout(r, slow)); log.push("saved"); } };
let work = { export: true, dust: false }, busy = null;
globalThis.fetch = async (url) => ({ json: async () => (url === "/api/work" ? work : { busy }) });
const later = () => new Promise((r) => setTimeout(r, 5));
""" + body + """
const said = [], see = async () => { tellClosing(await scannerNow()); said.push([$("closing-ask-text").textContent, $("closing-go").hidden, $("closing-now").hidden]); };
await askClosing(); await see();
$("closing-go").onclick(); await later(); await see();
work = {}; tellClosing(await scannerNow()); tellClosing(await scannerNow()); await later();
const waited = [...log], shut = !leave.open; log.length = 0;
await askClosing(); const plain = [...log]; log.length = 0;
work = { dust: true }; await askClosing(); await see(); $("closing-now").onclick(); const last = [...log];
log.length = 0; leave.open = false; work = { export: true }; await askClosing(); $("closing-go").onclick(); await later();
$("closing-keep").onclick(); work = {}; await new Promise((r) => setTimeout(r, 1100)); const kept = [...log];  // no close event yet
clearInterval(watch);
console.log(JSON.stringify({ said, waited, shut, plain, last, kept }));
"""
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stderr, "")
        got = json.loads(done.stdout)
        self.assertEqual(got["said"], [["Frames are being exported. Closing now leaves the frames not written yet out.", False, False],
                                       ["Frames are being exported. OptiScan closes when this is done.", True, False],
                                       ["Dust is being repaired. Closing now leaves the rest of the dust as it is.", False, False]])
        self.assertEqual((got["waited"], got["shut"], got["plain"], got["last"]), (["saved", "quit"], True, ["saved", "quit"], ["quit"]))
        self.assertEqual(got["kept"], [])  # Keep open is meant: the end of the export closes nothing

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_closing_never_offers_to_delete_the_scan(self):
        """A film scanned a moment ago went from the disk with the window (2026-12-29). Only the button of Export asks, and a save that hangs or fails
        keeps the window no longer than SAVES."""
        js = SCRIPTS["export.js"]
        self.assertEqual(re.findall(r".*askProject.*", js), ["async function askProject() {", '$("ex-delete").onclick = askProject;'])
        body = js[js.index("const quit = ("):js.index("const STOPS = ")]
        code = """
const log = [], timers = []; let save;
globalThis.window = { pywebview: { api: { quit: () => log.push("quit") } }, optiscanSave: () => save() };
globalThis.setTimeout = (f, ms) => timers.push([f, ms]);
const settle = async () => { for (let i = 0; i < 9; i++) await null; };
""" + body + """
save = () => new Promise(() => {}); closeNow(); await settle();
const held = [...log], [end, ms] = timers[0]; end(); await settle();
const after = log.splice(0); save = async () => { throw new Error("disk"); }; await closeNow();
console.log(JSON.stringify([held, ms, after, log]));
"""
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stderr, "")
        self.assertEqual(json.loads(done.stdout), [[], 3000, ["quit"], ["quit"]])

    def test_closing_promises_no_way_out_of_a_holder_moved_by_hand(self):
        """The question at closing (issue 25): only a scanner that moves the holder brings it out."""
        js = SCRIPTS["export.js"]
        body = js[js.index("const STOPS = "):js.index("const scannerNow")]
        code = """
const nodes = {}, $ = (id) => nodes[id] ??= {};
""" + body + """
const said = (s) => { tellClosing(s); return nodes["closing-ask-text"].textContent; };
console.log(JSON.stringify([true, false].map((by_hand) => ["scan", "prepare", "frames"].map((busy) => said({ by_hand, busy })))
  .concat([[said({ busy: "scan", work: { export: true } }), said({ busy: "scan", work: { dust: true } })]])));
"""
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stderr, "")
        hand, driven, (export, dust) = json.loads(done.stdout)
        self.assertTrue(export.endswith("The export is finished too."), export)
        self.assertTrue(dust.endswith("The dust not repaired yet stays as it is."), dust)
        self.assertEqual(hand, ["The scanner is working. Closing stops it: the frames read to the end are kept.",
                                "The scanner is working. Closing stops it.",
                                "The scanner is working. OptiScan closes when this is done."])
        self.assertTrue(all("holder" in text for text in driven), driven)

    @unittest.skipUnless(shutil.which("node"), "node is not installed")
    def test_no_cell_lies_over_another_or_outside(self):
        """ring.js geometry(), the two layouts of tiles: wide, tall, square and long frames, six and four sectors, a small
        and a large window. The cells do not overlap, stay in the free area, a point in the middle of each is found in it,
        and in "large" the middle one is the largest."""
        code = SCRIPTS["ring.js"] + """
const out = [];
for (const [W, H] of [[680, 520], [1040, 790], [1900, 1300]]) for (const [dw, dh] of [[3, 2], [2, 3], [1, 1], [3, 1], [1, 3]])
  for (const n of [6, 4]) for (const layout of ["large", "tiles"]) for (const view of ["whole", "zoom"]) {
    const g = geometry(W, H, dw * 900, dh * 900, true, n, [0.5, 0.5, 0.4], view, layout), name = [W, H, dw, dh, n, layout, view].join(" ");
    const box = [[0, 0, g.tw, g.th], ...g.off.map((o) => [o[0], o[1], g.sw, g.sh])];
    box.forEach((a, i) => {
      if (Math.abs(a[0]) + a[2] / 2 > g.ahw + 1 || Math.abs(a[1]) + a[3] / 2 > g.ahh + 1) out.push(`${name}: cell ${i} is outside`);
      if (cellAt(g, g.sc[0] + a[0], g.sc[1] + a[1]) !== i - 1) out.push(`${name}: cell ${i} is not found at its middle`);
      for (const b of box.slice(i + 1)) if (Math.abs(a[0] - b[0]) < (a[2] + b[2]) / 2 && Math.abs(a[1] - b[1]) < (a[3] + b[3]) / 2) out.push(`${name}: cell ${i} lies over another`);
    });
    if (layout === "large" && g.tw < 2 * g.sw) out.push(`${name}: the middle is not large`);
  }
console.log(JSON.stringify(out));
"""
        done = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(done.stderr, "")
        self.assertEqual(json.loads(done.stdout), [])

    def test_edit_does_no_work_while_another_window_is_shown(self):
        """No drawing and no density of a frame (24 MB each) while the canvas has no size; the window shown again asks
        for the frame chosen meanwhile."""
        js = SCRIPTS["main.js"]
        self.assertIn("const hidden = () => !canvas.clientWidth;", js)
        self.assertIn("if (!entry || !entry.tex || hidden()) return;", js)
        self.assertIn("if (state.scan?.ready && !textures.get(state.frame)?.tex) bring(state.frame)", js)

    def test_a_view_moved_is_not_a_correction(self):
        """Moving and zooming keep the step back (Undo reset) and do not have the small pictures made again."""
        js = SCRIPTS["main.js"]
        self.assertIn("if (kept) { undo = kept; updateUi(); }", js)
        self.assertIn("looks = todo.filter((n) => !onlyPlace.delete(n))", js)
        body = js[js.index("function buildCanvasInput()"):]
        self.assertEqual(body[:body.index("\n}\n")].count("moved();"), 2)  # a drag and the wheel
        self.assertIn("h.moved();", SCRIPTS["detail.js"])

    def test_the_keys_of_edit_do_nothing_in_another_window(self):
        js = SCRIPTS["main.js"]
        keys = js[js.index("function buildKeys()"):]
        keys = keys[:keys.index("\n}\n")]
        self.assertIn("const here = (f) => () => { if (!hidden() && cur()) f(); };", keys)
        for name in ("plain", "before", "fit", "cells", "layout", "mode"):
            line = next(v for v in keys.splitlines() if f'action("{name}"' in v)
            self.assertIn("here(", line, name)
        line = next(v for v in keys.splitlines() if 'action("rotate-left"' in v)  # this one is for Cut too
        self.assertNotIn("here(", line)

    def test_the_frame_without_its_corrections_shows_only_while_it_is_held(self):
        js = SCRIPTS["main.js"]
        self.assertIn('{ up: () => setBefore(false) }', js)
        for end in ('window.addEventListener("blur", () => { held = null; setBefore(false); });',
                    'canvas.addEventListener("pointercancel", () => { down = null; setBefore(false); });'):
            self.assertIn(end, js)
        up = js[js.index('canvas.addEventListener("pointerup"'):]
        self.assertIn("setBefore(false);", up[:up.index("if (!down")])
        body = js[js.index("function setBefore(on)"):]
        self.assertNotIn("settings", body[:body.index("\n}\n")])  # a look, not a change
        self.assertIn("detailView.layout();", body[:body.index("\n}\n")])  # the detail preview goes out of its way
        self.assertIn("has === key() && !h.state.before", SCRIPTS["detail.js"])

    def test_the_cut_view_keeps_the_old_picture_until_the_new_one_is_there(self):
        js = SCRIPTS["cutview.js"]
        self.assertIn("await first.decode()", js)
        self.assertIn('window.addEventListener("optiscan:frame"', js)
        self.assertNotIn("turnTimer", js)

    def test_no_correction_is_taken_while_another_scan_is_opened(self):
        """The page shows the old frames until the new scan's first are here: a correction made then was written to the
        new scan's frame of the same number (2026-12-22)."""
        js, scan = SCRIPTS["main.js"], SCRIPTS["scanner.js"]
        self.assertIn("function changed(flush = false) {\n  if (between || !cur()) return;", js)
        self.assertIn("if (again) apart(true);", js)
        self.assertIn('addEventListener("optiscan:opening"', js)
        self.assertIn("settings?scan=${encodeURIComponent(open.name)}", js)  # and the server refuses it (test_cut.py)
        body = scan[scan.index("async function openOnServer("):]
        self.assertLess(body.index("optiscanSave"), body.index("optiscan:opening"))
        self.assertLess(body.index("optiscan:opening"), body.index('post("/api/open"'))

    def cut_run(self, steps: str) -> dict:
        """cut.js's own code from commit() to setBoxes(), run in node over a server and a page made of a few lines: six frames,
        `log` what is asked of either in its order."""
        js = SCRIPTS["cut.js"]
        part = js[js.index("let pending = false, sending = false"):js.index("function setBoxes(")]
        run = """
const log = [], notes = {}, answers = [];
const $ = (id) => (notes[id] ??= { textContent: "" });
let ready = true, page = 6, server = 6, selected = -1, cut = {}, layer = {};
let boxes = Array.from({ length: 6 }, (_, i) => ({ x0: i * 100, x1: i * 100 + 90, y0: 0, y1: 9, from: i + 1 }));
const problems = () => new Set(boxes.some((b) => b.bad) ? [0] : []);
const numbers = () => boxes.map((b, i) => i + 1), draw = () => {}, setPref = () => {}, setBoxes = () => {}, remind = () => {};
class CustomEvent { constructor(type, o) { this.type = type; this.detail = o?.detail; } }
globalThis.Event = class { constructor(type) { this.type = type; } };
globalThis.document = { querySelectorAll: () => ({ length: page }), querySelector: () => null };
const heard = {};
globalThis.window = { addEventListener: (name, f) => { heard[name] = f; }, dispatchEvent: (e) => { log.push(e.type); if (e.type === "optiscan:opened") page = server; heard[e.type]?.(e); },
  optiscanSave: async (last) => { await new Promise((r) => setTimeout(r, 5)); log.push(`save ${last}`); } };
globalThis.fetch = async (url, o) => {
  if (url === "/api/scan") return { json: async () => ({ ready, frames: [] }) };
  const status = answers.shift() || 200, body = JSON.parse(o.body);
  log.push(`${status} ${body.origin}`);
  if (status === 200) server = body.origin.length;
  return { status, ok: status === 200, json: async () => (status === 200 ? {} : { error: "refused" }) };
};
const rest = async () => { do await new Promise((r) => setTimeout(r, 20)); while (sending || pending); };
""" + part + steps + """
console.log(JSON.stringify({ log, note: $("cut-note").textContent }));
"""
        out = subprocess.run(["node", "--input-type=module", "-e", run], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_no_correction_is_taken_while_the_frames_get_other_numbers(self):
        """A turn made while a frame was being taken out was written over the corrections of the next one: the server had
        moved them, the page still counted the old way."""
        apart, saved, there = "optiscan:opening", "save true", "optiscan:opened"
        self.assertEqual(self.cut_run("boxes.splice(0, 1); commit(); await rest();")["log"], [apart, saved, "200 2,3,4,5,6", there])
        # only moved: the numbers hold, and corrections go on being taken
        self.assertEqual(self.cut_run("boxes[0].x1 -= 5; commit(); await rest();")["log"], ["200 1,2,3,4,5,6", "optiscan:cut"])
        # as many as before, others: one taken out, one added
        got = self.cut_run("boxes.splice(0, 1); boxes.push({ x0: 900, x1: 990, y0: 0, y1: 9, from: null }); commit(); await rest();")
        self.assertEqual(got["log"], [apart, saved, "200 2,3,4,5,6,", there])
        # a second change before the first is made: told once, and read again once, at the end
        got = self.cut_run("boxes.splice(0, 1); commit(); await new Promise((r) => setTimeout(r, 2)); boxes.splice(0, 1); commit(); await rest();")
        self.assertEqual((got["log"][:2], got["log"][-1], got["log"].count(apart), got["log"].count(there)), ([apart, saved], there, 1, 1))

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_frames_read_anew_between_two_changes_of_the_numbers_are_told_of_the_second(self):
        """Going to Edit and back while the first cut was made let main.js take corrections during the second one."""
        got = self.cut_run("""
ready = false; boxes.splice(0, 1); commit(); await new Promise((r) => setTimeout(r, 30));  // accepted, being made
log.push(`stale ${window.optiscanStale}`); window.dispatchEvent(new Event("optiscan:opened"));
boxes.splice(0, 1); commit(); await new Promise((r) => setTimeout(r, 30)); ready = true; await rest();""")["log"]
        apart, saved, there = "optiscan:opening", "save true", "optiscan:opened"
        self.assertEqual(got, [apart, saved, "200 2,3,4,5,6", "stale undefined", there, apart, saved, "200 2,3,4,5", there])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_takes_corrections_again_after_a_cut_that_was_refused(self):
        got = self.cut_run("answers.push(409); boxes.splice(0, 1); commit(); await rest();")
        self.assertEqual(got["log"], ["optiscan:opening", "save true", "409 2,3,4,5,6", "optiscan:opened"])
        self.assertEqual(got["note"], "refused")
        # the first change made, the next one of overlapping boxes: not sent, and the page still reads the frames again
        got = self.cut_run("boxes.splice(0, 1); commit(); await new Promise((r) => setTimeout(r, 2)); boxes[0].bad = true; commit(); await rest();")
        self.assertEqual(got["log"][-1], "optiscan:opened")

    def test_an_opening_overtaken_by_the_next_change_does_not_end_the_waiting(self):
        self.assertIn('window.addEventListener("optiscan:opening", () => { opening++;', SCRIPTS["main.js"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_delete_belongs_to_the_dialog_that_is_open(self):
        js = SCRIPTS["cut.js"]
        part = js[js.index("function key(e)"):js.index("// The boxes are kept as they are changed")]
        run = """
let open = true; const gone = [], layer = {}, selected = 2, remove = (i) => gone.push(i);
globalThis.document = { activeElement: { tagName: "BUTTON" }, querySelector: (s) => (s === "dialog[open]" && open ? {} : null) };
""" + part + """
const press = (k) => key({ key: k, preventDefault() {} });
press("Delete"); press("Backspace"); const during = gone.length; open = false; press("Delete");
console.log(JSON.stringify([during, gone]));
"""
        out = subprocess.run(["node", "--input-type=module", "-e", run], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [0, [2]])

    def test_a_change_names_the_scan_it_was_made_on(self):
        dust = (STATIC / "dust.html").read_text(encoding="utf-8")
        self.assertEqual(re.findall(r"fetch\(API[^)]*method: '(?:PUT|POST)'", dust), ["fetch(API + 'stop', { method: 'POST'"])
        self.assertIn("`${url}?scan=${encodeURIComponent(scanName)}`", SCRIPTS["cut.js"])

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_an_eject_clears_the_live_picture_and_asks_for_no_pass(self):
        js = SCRIPTS["scanner.js"]
        code = """
const told = [], live = {}, flow = {}, newJob = () => {}, loadPlan = () => {}; let starter = null;
globalThis.CustomEvent = class { constructor(type) { this.type = type; } };
globalThis.window = { dispatchEvent: (e) => told.push(e.type) };
""" + js[js.index("function dropPreview("):js.index("async function newStrip(")] + js[js.index("function resetLive("):js.index('window.addEventListener("optiscan:reset-live"')] + """
dropPreview({ holder: false, busy: null }, { holder: true });
const ejected = told.splice(0); resetLive();
console.log(JSON.stringify([ejected, told]));
"""
        out = subprocess.run(["node", "--input-type=module", "-e", code], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [["optiscan:live-reset"], ["optiscan:live-reset", "optiscan:pass-start"]])
        self.assertIn('addEventListener("optiscan:live-reset"', SCRIPTS["scanview.js"])
        self.assertNotIn("live-reset", SCRIPTS["quality.js"])

    def test_the_calibration_is_of_the_scan_that_is_open(self):
        self.assertIn('window.addEventListener("optiscan:opened", () => { readScan().then(load); });', SCRIPTS["calibration.js"])

    def test_the_dust_window_stays_loaded(self):
        tabs = SCRIPTS["tabs.js"]
        self.assertIn("dustShown?.(", tabs)
        self.assertNotIn('removeAttribute("src")', tabs)
        page = (STATIC / "dust.html").read_text(encoding="utf-8")
        self.assertIn("window.dustShown = async n =>", page)
        self.assertIn("if (!b.width) return;", page)  # nothing is measured while the window is hidden
        self.assertIn("if (b.children[1].textContent != says)", page)  # frames cut anew: the cards say their new numbers

    def test_the_pass_strip_is_not_in_edit(self):
        """Edit has the frames along the bottom; the pass is the column of Scan and the cut table."""
        css = read("style.css")
        self.assertIn("#strip { display: none;", css)
        self.assertIn("grid-template-columns: 280px 0 minmax(0, 1fr); grid-template-rows: minmax(0, 1fr) 110px", css)
        self.assertNotIn('["strip",', SCRIPTS["settings.js"])  # nothing to hide there

    def test_every_window_and_the_scanner_have_keys(self):
        keys, scanner, settings = SCRIPTS["keys.js"], SCRIPTS["scanner.js"], SCRIPTS["settings.js"]
        for name in ("frame-next", "frame-prev", "frame-tick", "tab-next", "tab-prev", "export-ticked", "dust-repair"):
            self.assertIn(f'action("{name}"', keys)
        for name in ("sc-connect", "sc-preview", "sc-scan", "sc-stop", "sc-eject"):
            line = next(v for v in scanner.splitlines() if f'action("{name}"' in v)
            self.assertIn("snap?.busy", line, name)  # a key pressed again neither stops a pass nor starts another
        first = re.findall(r'"(Alt\+[A-Za-z0-9]+)"', keys + scanner)
        self.assertEqual(len(first), len(set(first)))  # no key for two actions
        self.assertFalse([v for v in first if re.fullmatch(r"Alt\+Digit[1-5]", v)])  # those are the windows' (keys.js counts them out)
        self.assertIn("window.parent.optiscanKey?.(e)", (STATIC / "dust.html").read_text(encoding="utf-8"))
        self.assertIn("chosenKey(e)", SCRIPTS["scanview.js"])
        self.assertIn("window.optiscanKey = ", settings)
        for name in ("scanview.js", "cutview.js", "main.js"):
            self.assertIn('window.addEventListener("optiscan:view"', SCRIPTS[name], name)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_column_of_scan_shows_the_frames_upright(self):
        """A place of a frame on the film and in its upright picture (scanview.js): there and back is the same place, and a
        quarter turn clockwise takes the top left corner to the top right."""
        js = SCRIPTS["scanview.js"]
        code = next(line for line in js.splitlines() if line.startswith("const turnedPlace"))
        out = subprocess.run(["node", "-e", code + """
const back = [0, 90, 180, 270].map((t) => turnedPlace((360 - t) % 360, ...turnedPlace(t, 0.25, 0.125)));
console.log(JSON.stringify([back, [90, 180, 270].map((t) => turnedPlace(t, 0, 0))]));"""], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [[[0.25, 0.125]] * 4, [[1, 0], [1, 1], [0, 1]]])
        self.assertIn("window.optiscanTurn = (n) => state.settings[n]?.rotation", SCRIPTS["main.js"])

    def test_the_page_says_when_it_is_loading(self):
        """A line over the top bar from the first paint, and a cut change is read in place instead of a page reload."""
        self.assertEqual(need(self, "busy").text.strip(), "Loading…")
        self.assertIn('busy("Loading the scan…")', SCRIPTS["main.js"])
        self.assertIn('window.optiscanStale === true && tab !== now', SCRIPTS["tabs.js"])
        self.assertNotIn("location.reload", SCRIPTS["tabs.js"] + SCRIPTS["cut.js"])


    def test_the_look_is_chosen_in_the_settings(self):
        """Colours are variables of look.css; the settings window and the Mac menu choose between Mac and High Contrast."""
        css = (STATIC / "shared/look.css").read_text(encoding="utf-8")
        for word in ('html[data-look="contrast"]', "--accent:", "--surround:"):
            self.assertIn(word, css)
        self.assertNotIn("#ed6b21", (STATIC / "shared/style.css").read_text(encoding="utf-8"))  # no orange left
        self.assertIn('data-look="mac"', (STATIC / "index.html").read_text(encoding="utf-8"))
        self.assertIn('data-look="mac"', (STATIC / "dust.html").read_text(encoding="utf-8"))
        self.assertEqual([o.attrs.get("value") for o in need(self, "set-look").children if o.tag == "option"], ["mac", "contrast"])
        self.assertIn('setPref("look"', SCRIPTS["settings.js"])


class GoneStaysGoneTests(unittest.TestCase):
    def test_no_cancel_button(self):
        """Eject also stops a pass, so the separate Cancel button stays removed."""
        self.assertIsNone(by_id("sc-cancel"))
        for name, src in SCRIPTS.items():
            self.assertNotIn("sc-cancel", src, name)

    def test_footer_holds_only_saved(self):
        """The footer is the Saved note alone; Export lives on its own tab."""
        footer = [n for n in ALL if n.tag == "footer" and n.inside(need(self, "controls"))]
        self.assertEqual(len(footer), 1)
        self.assertEqual([n.attrs.get("id") for n in under(footer[0])], ["saved"])
        self.assertIsNone(by_id("export"))

    def test_footer_only_where_corrections_are_made(self):
        """"Saved" is about the corrections of Edit: the footer is hidden in Scan, Cut table and Export."""
        self.assertRegex(SHEETS["style.css"], r"#app:is\(\.tab-scan, \.tab-cut, \.tab-export\) footer \{ display: none; \}")

    def test_export_go_is_large(self):
        """The Export tab's button is the large one and the only one that writes."""
        self.assertIn("big", need(self, "ex-go").classes)
        self.assertTrue(need(self, "ex-go").inside(need(self, "export-section")))

    def test_message_card_sits_over_the_picture(self):
        """The scanner's message card is outside the left panel: it lies over the picture."""
        slot = need(self, "sc-slot")
        self.assertFalse(slot.inside(need(self, "controls")))
        self.assertTrue(slot.inside(need(self, "app")))


class HygieneTests(unittest.TestCase):
    def test_ids_are_unique(self):
        """A repeated id makes getElementById and the style sheets pick the wrong element."""
        ids = [n.attrs["id"] for n in ALL if "id" in n.attrs]
        dup = sorted({i for i in ids if ids.count(i) > 1})
        self.assertEqual(dup, [])

    def test_buttons_say_what_they_are(self):
        """A button has visible text or a title, so that a person (or a screen reader) can tell what it does."""
        bad = [n.attrs.get("id") or n.attrs.get("data-v") or n.attrs.get("data-tab")
               for n in ALL if n.tag == "button" and not n.text and not n.attrs.get("title")]
        self.assertEqual(bad, [])

    def test_scanner_buttons_have_tooltips(self):
        """Every button on the scanner panel has a title: the tooltip says what it does."""
        bad = [n.attrs.get("id") or n.text for n in under(need(self, "scanner"), "button") if not n.attrs.get("title")]
        self.assertEqual(bad, [])

    def known_ids(self):
        ids = {n.attrs["id"] for n in ALL if "id" in n.attrs}
        for src in SCRIPTS.values():
            ids.update(re.findall(r"""\bid=\\?["']([\w-]+)""", src))
            ids.update(re.findall(r"""\.id\s*=\s*["']([\w-]+)["']""", src))
            ids.update(re.findall(r"""\bmake\(\s*["'][\w-]+["']\s*,\s*["']([\w-]+)["']""", src))  # scanview.js's helper
            ids.update(re.findall(r"""\bzoomButtons\(\s*["']([\w-]+)["']""", src))  # viewbar.js's buttons of the size
            ids.update(re.findall(r"""setAttribute\(\s*["']id["']\s*,\s*["']([\w-]+)["']""", src))
        return ids

    def test_scripts_look_up_ids_that_exist(self):
        """A script that asks for a removed element breaks at run time: every static lookup must name a real id."""
        known = self.known_ids()
        missing = []
        for name, src in SCRIPTS.items():
            for i in re.findall(r"""(?<![\w.])\$\(\s*["']([\w-]+)["']\s*\)""", src):
                if i not in known:
                    missing.append((name, i))
            for i in re.findall(r"""getElementById\(\s*["']([\w-]+)["']\s*\)""", src):
                if i not in known:
                    missing.append((name, i))
        self.assertEqual(sorted(set(missing)), [])

    # Ids made by dust.html, the Dust window's own page, which the main sheets also style.
    OTHER_PAGES = set(re.findall(r"""\bid=["']([\w-]+)["']""", read("dust.html")))

    def test_style_sheets_name_ids_that_exist(self):
        """A rule for an id that is gone is a leftover: every #id in a selector is on the page or made by a script."""
        known = self.known_ids() | self.OTHER_PAGES
        missing = []
        for name, css in SHEETS.items():
            css = re.sub(r"/\*.*?\*/", "", css, flags=re.S)
            for prelude in re.findall(r"([^{};]+)\{", css):
                if prelude.strip().startswith("@"):
                    continue
                prelude = re.sub(r"""\[[^\]]*\]|"[^"]*"|'[^']*'""", "", prelude)
                for i in re.findall(r"#([A-Za-z_][\w-]*)", prelude):
                    if i not in known:
                        missing.append((name, i))
        self.assertEqual(sorted(set(missing)), [])

    def test_what_the_cut_table_keeps_between_starts_is_kept_by_the_server(self):
        """The application serves the page from another port at every start and the browser keeps localStorage per
        address (prefs.js), so the Trim of Auto crop and the mark of the last Auto crop go through prefs.js."""
        js = SCRIPTS["cut.js"]
        self.assertNotIn("localStorage", js)
        for word in ('pref("cut_trim", "0")', 'setPref("cut_trim"', 'AUTO_KEY = "cut_auto"', "pref(AUTO_KEY)", "setPref(AUTO_KEY"):
            self.assertIn(word, js)


class NextStepTests(unittest.TestCase):
    def test_next_step_names_the_three_buttons_in_order(self):
        """The orange button moves Connect, Preview, Scan as the work goes."""
        src = SCRIPTS["scanner.js"]
        m = re.search(r"function nextStep\(\)\s*\{(.*?)\n\}", src, flags=re.S)
        self.assertIsNotNone(m, "nextStep() is gone from scanner.js")
        body = m.group(1)
        pos = [body.find(f'"{i}"') for i in ("sc-connect", "sc-preview", "sc-frames-go")]
        self.assertTrue(all(p >= 0 for p in pos), pos)
        self.assertEqual(pos, sorted(pos))
        self.assertIn("primary", body)

    def test_connect_says_connected_when_ready(self):
        """Once the scanner is ready with a holder in, Connect says so instead of asking to connect again."""
        m = re.search(r"function nextStep\(\)\s*\{(.*?)\n\}", SCRIPTS["scanner.js"], flags=re.S)
        self.assertIsNotNone(m)
        self.assertIn('"Connected"', m.group(1))
        self.assertRegex(SHEETS["style.css"], r"#sc-connect\.ready")

    def test_idle_message_leaves_the_picture(self):
        """The last line of an idle scanner lies over the picture for a while, then goes; an error stays."""
        src = SCRIPTS["scanner.js"]
        self.assertRegex(src, r"const MSG_SECONDS = \d+;")
        self.assertRegex(src, r"const old = !s\.error && !busy && ")

    def test_primary_button_has_a_rule(self):
        """The class nextStep() toggles must be styled, or the orange hint never shows."""
        self.assertRegex(SHEETS["style.css"], r"button\.primary")


class OtherModelsTests(unittest.TestCase):
    """What a 135i, an 8200i and an 8300i change on the page, and that a 135 is left as it is."""
    js = SCRIPTS["scanner.js"]

    def body(self, name, src=None):
        m = re.search(rf"function {name}\(.*?\)\s*\{{(.*?)\n\}}", src or self.js, flags=re.S)
        self.assertIsNotNone(m, f"{name}() is gone")
        return m.group(1)

    def test_the_resolutions_are_those_the_scanner_can_be_asked_for(self):
        """A 135i has no 7200. The choices are taken out of the list: WebKit shows a hidden option all the same."""
        body = self.body("applyLimits")
        self.assertIn("s.limits?.dpis || ALL_DPIS", body)
        self.assertIn("if (dpis.join() === shownDpis) return;", body)  # nothing is touched for a 135
        self.assertIn("select.replaceChildren(", body)
        self.assertEqual([n.attrs["value"] for n in under(need(self, "sc-dpi"), "option")], ["7200", "3600", "1800"])
        self.assertIn("3600 dpi: both", need(self, "sc-dpi-label").attrs["title"])  # where the sentence of 7200 is cut off

    def test_the_longest_exposure_is_the_plans(self):
        self.assertIn("const most = () => plan?.longest_exposure ?? 8;", self.js)
        for word in ("<= 8", 'max="8"', '"Exposure: 1 to 8"', ", 1 to 8,"):
            self.assertNotIn(word, self.js)

    def test_a_frame_by_hand_goes_by_the_scanners_own_numbers(self):
        """Resolutions, exposures and seconds come with the snapshot ("offers"), for the model that is connected."""
        for word in ("offers.dpis", "offers.longest", "offers.seconds[dpi]", "offers.infrared_seconds", "offers.not_recorded", "not tried on this scanner yet"):
            self.assertIn(word, self.js)
        for word in ("HAND_SECONDS", "HAND_INFRARED", "4.6"):
            self.assertNotIn(word, self.js)
        words = " ".join(n.attrs.get("title", "") for n in under(need(self, "sc-hand")))
        for word in ("8200i", "4.6", "11 seconds", "14 seconds"):
            self.assertNotIn(word, words)

    def test_the_scanners_own_buttons_press_what_the_settings_say(self):
        """The settings ask by the action: which button of the scanner makes a Preview, which a Scan; the three film buttons of a
        135 and 135i, the two of an 8200i and 8300i, of which only the scanner that answered is shown. Eject is no action to
        give a button and no button to set. Out of the box they press what they did before they could be set."""
        families = {"strip": ["none", "positive", "negative", "custom"], "hand": ["none", "intelliscan", "quickscan"]}
        for family, values in families.items():
            group = need(self, f"sc-buttons-{family}")
            self.assertTrue(group.inside(need(self, "set-general")), family)
            self.assertEqual("hidden" in group.attrs, family == "hand")  # until a scanner fed by hand answers (applyHand)
            for action in ("preview", "scan"):
                select = need(self, f"sc-button-{family}-{action}")
                self.assertTrue(select.inside(group), select.attrs["id"])
                self.assertEqual([o.attrs["value"] for o in under(select, "option")], values, select.attrs["id"])
        self.assertEqual([n.attrs["id"] for n in under(need(self, "set-general"), "select") if "eject" in n.attrs.get("id", "")], [])
        for word in ('$("sc-buttons-strip").hidden = hand;', '$("sc-buttons-hand").hidden = !hand;', 'const BUTTON_ACTIONS = ["preview", "scan"];',
                     'const BUTTON_FAMILIES = { strip: ["positive", "negative", "custom"], hand: ["intelliscan", "quickscan"] };'):
            self.assertIn(word, self.js)
        self.assertIn('const BUTTON_DEFAULTS = { positive: "preview", negative: "scan", custom: "none", intelliscan: "scan", quickscan: "preview" };', self.js)
        self.assertIn('s.button.name === "eject" ? "eject" : buttonActions()[s.button.name]', self.js)
        self.assertIn('{ preview: "sc-hand-preview", scan: "sc-hand-scan" }', self.js)
        self.assertNotIn("button.action", self.js)

    def test_the_frame_under_the_light_is_shown_while_it_is_scanned(self):
        """Its rows are asked for by the number of the picture, and an answer about another one is dropped."""
        body = self.body("pullRows")
        self.assertIn("/api/scanner/hand?id=${live.pass}&since=${live.rows.length}", body)
        self.assertIn('+res.headers.get("X-Id") !== live.pass', body)
        self.assertIn("hand.id !== handOld", self.js)
        self.assertIn("handPass(s)", SCRIPTS["scanview.js"])

    def test_the_frame_lies_as_in_the_stored_pass(self):
        """A line of the scanner is a column: from the left, and from the right on a film turned over
        (editor8200i.as_pass), never upside down."""
        body = self.body("paintHand")
        self.assertIn("x = flip ? n - 1 - r : r", body)
        self.assertIn("flip ? live.height - to : from, 0)", body)

    def test_a_holder_left_inside_leads_to_eject(self):
        """A 135i brings it out by an inch a press: Eject is then the next step. Of a 135 the button never is."""
        self.assertIn("const comesOut = () => !!snap?.inside && !of135();", self.js)
        self.assertIn('comesOut() ? "sc-eject"', self.body("nextStep"))

    def test_stop_says_that_it_waits(self):
        self.assertIn("const stopWaits = () => !!snap?.stopping && !of135();", self.js)
        for name in ("paintButtons", "applyHand"):
            self.assertIn("Stopping…", self.body(name))

    def test_what_is_to_be_known_of_a_scan_stays_after_its_message(self):
        self.assertIn('(s.notes || []).join(" ")', self.js)
        self.assertIn("(old && !notes)", self.js)

    def test_calibration_only_where_it_is_made(self):
        js = SCRIPTS["calibration.js"]
        self.assertIn('$("cal-run").hidden = hand || snap?.limits?.whole_pass === false;', js)
        self.assertIn("calibrated before every pass", js)

    def test_quality_names_what_is_not_measured_on_the_model(self):
        js = SCRIPTS["quality.js"]
        self.assertIn('f.not_measured?.includes("well")', js)
        self.assertIn("not measured on this model", js)
        self.assertIn("Sensor fill as scanned", js)

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_sharpness_line_gives_the_dpi(self):
        full, cut, none, flat, small = ({"status": s, "detail_dpi": 2900 if s == "cutoff" else None} for s in ("full", "cutoff", "none", "flat", "small"))
        lines = [(full, full, "full, 3901 dpi"), (cut, full, "~2900 dpi across, 3901 along"), (full, cut, "3901 dpi across, ~2900 along"),
                 (cut, none, "~2900 dpi across, none along"), (none, full, "none across, 3901 dpi along"),
                 (none, none, "no detail above the noise"), (flat, flat, "flat picture"), (small, small, "frame too small")]
        run = ("function describe(r) {" + self.body("describe", SCRIPTS["quality.js"]) + "}\n"
               "console.log(JSON.stringify(JSON.parse(process.argv[1]).map((r) => describe(r)[0])))")
        asked = json.dumps([{"nominal_dpi": 3901, "across": a, "along": b} for a, b, _ in lines])
        out = subprocess.run(["node", "-e", run, asked], capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        self.assertEqual(json.loads(out.stdout), [f"Sharpness: {said}" for _, _, said in lines])

    def test_a_moved_detail_slider_shows_its_work_at_once(self):
        """The canvas shows no detail work: a slider moved with nothing to be seen looked broken (2026-12-30)."""
        js = SCRIPTS["main.js"]
        self.assertIn('if (DETAIL.includes(k) && state.dprev === "off" && !state.scan?.preview) state.dprev = "100";', js)
        self.assertIn("  state.view = v;\n  offDetail();\n", js)  # the button of the whole frame goes back from there

    def test_the_note_of_the_films_base_is_quiet_and_in_edit_only(self):
        note, js = need(self, "base-note"), SCRIPTS["main.js"]
        self.assertIn("hidden", note.attrs)
        self.assertIn("note", note.classes)
        self.assertRegex(SHEETS["style.css"], r"#app:is\(\.tab-scan, \.tab-cut, \.tab-export\) #base-note \{ display: none; \}")
        self.assertIn("sessionStorage.getItem(BASE_TOLD) !== baseKey()", js)  # once
        self.assertIn("rotation: s.rotation", self.body("baseNote", js))  # a frame only turned upright is no correction

    def test_a_frame_without_infrared_shows_it(self):
        """The server tells the numbers on the film of the frames whose infrared pass was not made (scan.json), of a
        scan of frames fed by hand only; the card in Edit and the hint in Scan quality say it."""
        self.assertIn("no_infrared?.includes(f.label ?? f.number)", SCRIPTS["main.js"])
        self.assertIn("No infrared picture of this frame", SCRIPTS["quality.js"])
        from app import server
        with tempfile.TemporaryDirectory() as folder:
            scan = SimpleNamespace(dir=Path(folder), by_hand=True)
            self.assertEqual(server.without_infrared(scan), {"no_infrared": []})  # no scan.json
            (scan.dir / "scan.json").write_text(json.dumps({"frames": [{"number": 3, "infrared": "missing"}, {"number": 4, "infrared": "infrared.raw"}, {"number": 5}, None]}))
            self.assertEqual(server.without_infrared(scan), {"no_infrared": [3]})
            scan.by_hand = False
            self.assertEqual(server.without_infrared(scan), {})


class PageErrorTests(unittest.TestCase):
    """The plain script that sends the page's errors to the program's log."""

    def script(self):
        found = re.findall(r"<script>(.*?)</script>", HTML, flags=re.S)
        mine = [s for s in found if "/api/page-error" in s]
        self.assertEqual(len(mine), 1)
        return mine[0]

    def test_it_stands_before_the_modules(self):
        """So that a module that does not load or does not parse is told too."""
        self.assertLess(HTML.index("/api/page-error"), HTML.index('<script type="module"'))

    @unittest.skipUnless(shutil.which("node"), "node is not here")
    def test_a_few_a_minute_and_no_error_of_its_own(self):
        run = """
const on = {}, sent = []; let now = 1000, fail = false;
globalThis.window = { addEventListener: (name, f) => { on[name] = f; } };
Date.now = () => now;
globalThis.fetch = (url, o) => { if (fail) throw new Error("no fetch"); sent.push([url, o.method, JSON.parse(o.body)]); return Promise.reject(new Error("no server")); };
""" + self.script() + """
const error = (message) => on.error({ target: window, message, filename: "a.js", lineno: 1, colno: 2, error: { stack: "s".repeat(9000) } });
for (let i = 0; i < 20; i++) error("x".repeat(2000));
const first = sent.length;
now += 61000;
on.unhandledrejection({ reason: undefined }); on.unhandledrejection({ reason: new Error("late") });
on.error({ target: { tagName: "SCRIPT", src: "main.js" } }); on.error({ target: { tagName: "IMG", src: "a.jpg" } });
const then = sent.length - first;
fail = true; error("again");
console.log(JSON.stringify({ first, then, one: sent[0], size: JSON.stringify(sent[0][2]).length, last: sent.slice(first).map((s) => s[2].message) }));
"""
        out = subprocess.run(["node", "--input-type=module", "-e", run], capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout)
        self.assertEqual((got["first"], got["then"]), (6, 3))
        self.assertEqual(got["one"][:2], ["/api/page-error", "POST"])
        self.assertLess(got["size"], 16384)  # the server refuses more
        self.assertEqual(got["last"], ["undefined", "late", "a script did not load"])


class FitTests(unittest.TestCase):
    def test_short_screen_block(self):
        """A MacBook's short screen gets its own compact rules."""
        self.assertIn("@media (max-height: 840px)", SHEETS["style.css"])

    def window_size(self, free):
        """window_size() from the app's source with AppKit stubbed: pywebview is not needed."""
        src = (ROOT / "packaging" / "optiscan_app.py").read_text(encoding="utf-8")
        mod = ast.parse(src)
        keep = [n for n in mod.body
                if (isinstance(n, ast.FunctionDef) and n.name == "window_size")
                or (isinstance(n, ast.Assign) and any(getattr(t, "id", "") in ("MIN_SIZE",) for t in n.targets))]
        ns = {}
        exec(compile(ast.Module(keep, []), "optiscan_app.py", "exec"), ns)
        if free is None:
            appkit = None
        else:
            size = SimpleNamespace(width=free[0], height=free[1])
            screen = SimpleNamespace(visibleFrame=lambda: SimpleNamespace(size=size))
            appkit = SimpleNamespace(NSScreen=SimpleNamespace(mainScreen=lambda: screen))
        with mock.patch.dict(sys.modules, {"AppKit": appkit}):
            return ns["window_size"](), ns["MIN_SIZE"]

    def test_macbook_window_fits_the_free_area(self):
        """On a 1470 x 860 free area the window, its title bar included (pywebview sizes the frame), takes all of it."""
        (w, h), _ = self.window_size((1470, 860))
        self.assertEqual((w, h), (1470, 860))

    def test_large_screen_is_filled_too(self):
        """The window opens at the size of the screen, however large: all the free area, the title bar included."""
        (size, _) = self.window_size((2560, 1400))
        self.assertEqual(size, (2560, 1400))

    def test_never_below_the_minimum(self):
        """A tiny free area still gives the minimum size the window allows."""
        (size, mn) = self.window_size((600, 400))
        self.assertEqual(size, tuple(mn))
        self.assertEqual(self.window_size(None)[0], (1500, 950))


if __name__ == "__main__":
    unittest.main()
