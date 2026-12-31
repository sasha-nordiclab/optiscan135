"""What the page does when a request fails, run in node over a server of a few lines: the saves of the corrections and Copy to
all frames (main.js), Reset colour, and the Dust page following a repair (dust.html); the close view of Edit, whose answers come late or not at all."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

from app.scans import openscan

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"

# Time is the test's: `after(ms)` lets it pass, timer by timer. A request is answered at once by `answer(url, options)`.
CLOCK = """
let now = 0, timers = [];
globalThis.setTimeout = (f, ms = 0) => { const t = { f, at: now + ms }; timers.push(t); return t; };
globalThis.clearTimeout = (t) => { timers = timers.filter((x) => x !== t); };
const settle = async () => { for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r)); };
const after = async (ms) => {
  for (const end = now + ms; ; ) {
    await settle();
    const next = timers.filter((t) => t.at <= end).sort((a, b) => a.at - b.at)[0];
    if (!next) { now = end; return; }
    timers = timers.filter((t) => t !== next); now = next.at; next.f();
  }
};
const nodes = {}, $ = (id) => (nodes[id] ??= { textContent: "", hidden: false, disabled: false, classes: new Set(), classList: { add: (c) => $(id).classes.add(c), remove: (c) => $(id).classes.delete(c), toggle() {} } });
"""
EDIT = """
const kept = {}, sent = []; let down = false, asked = [], yes = true;
globalThis.fetch = async (url, o) => {
  const n = +url.split("/")[3];
  sent.push([now, n]);
  if (down) throw new Error("no answer");
  kept[n] = JSON.parse(o.body); return { ok: true, status: 200, json: async () => ({ rotation: kept[n].rotation }) };
};
globalThis.confirm = (text) => { asked.push(text); return yes; };
globalThis.window = { dispatchEvent() {} }; globalThis.CustomEvent = class {};
const clean = (s) => ({ brightness: s.brightness ?? 0, rotation: s.rotation ?? 0, patch: s.patch ?? [0.5, 0.5, 1] });
const state = { frame: 1, scan: { name: "a", frames: [1, 2, 3].map((number) => ({ number })) }, settings: {} };
for (const n of [1, 2, 3]) state.settings[n] = clean({ rotation: 90 * n });
const cur = () => state.settings[state.frame], dirty = new Set(), known = {};
const updateUi = () => {}, requestRedraw = updateUi, refreshThumb = updateUi, detailView = { request() {} };
let version = 0, saveTimer = 0;
const correct = (n, brightness) => { state.frame = n; cur().brightness = brightness; changed(); };
const footer = () => [$("saved").textContent, $("saved").classes.has("failed")];
"""
REPAIR = """
const get = async () => { const a = answers.shift(); if (a === null) throw new Error("no answer"); return a; };
let frame = 1, marks = [1], note = "", mended = [], mendedOf = 0, mendedMarks = new Set(), fresh = false, job = null, locked = null, stop = null, showed = 0;
globalThis.setInterval = () => 0; globalThis.clearInterval = () => {};
const lock = (v) => { locked = v; }, stoppable = (v) => { stop = v; }, draw = () => {}, tick = draw, refresh = async () => {}, summary = () => "done";
const shown = async () => { showed++; throw new Error("no answer"); };
"""


def part(name: str, first: str, last: str) -> str:
    text = next(STATIC.rglob(name)).read_text(encoding="utf-8")
    i = text.index(first)
    return text[i:text.index(last, i)]


def run(test, *code):
    out = subprocess.run(["node", "--input-type=module", "-"], input="\n".join(code), capture_output=True, text=True, encoding="utf-8", timeout=60, check=False)
    test.assertEqual(out.returncode, 0, out.stderr)
    return json.loads(out.stdout)


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Saves(unittest.TestCase):
    def edit(self, steps: str):
        copy = part("main.js", '  $("copy").onclick = () => {', "  buildCanvasInput();")
        return run(self, CLOCK, EDIT, part("main.js", "let undo = null", "// ---------- controls ----------").replace(part("main.js", "function refreshThumb", "// ---------- controls ----------"), ""), copy, steps)

    def test_a_save_that_failed_is_shown_and_made_again(self):
        got = self.edit("""
down = true; correct(2, 7); await after(500); const failed = footer();
await after(1000); correct(2, 8); const again = footer(); await after(500);
down = false; await after(2500);
console.log(JSON.stringify([failed, again, footer(), kept[2].brightness, timers.length]));""")
        self.assertEqual(got, [["Not saved", True], ["Saving…", False], ["Saved", False], 8, 0])

    def test_the_tries_do_not_pile_up(self):
        got = self.edit("""
down = true; for (let i = 0; i < 50; i++) { correct(1, i); await after(500); }
const before = sent.length; await after(60000);
console.log(JSON.stringify([sent.length - before, timers.length]));""")
        self.assertLessEqual(got[0], 31)  # one every two seconds
        self.assertEqual(got[1], 1)

    def test_nothing_is_tried_again_while_the_frames_get_other_numbers(self):
        """A frame was cut away meanwhile: number 3 is another frame now, and the scan has the same name."""
        got = self.edit("""
down = true; correct(3, 7); await after(500);
between = true; down = false; await after(10000); const tries = sent.length;
console.log(JSON.stringify([tries, kept]));""")
        self.assertEqual(got, [1, {}])

    def test_a_frame_that_is_gone_is_not_asked_for_ever(self):
        got = self.edit("""
down = true; correct(3, 7); await after(400); delete state.settings[3]; await after(5000);
down = false; correct(1, 5); await after(500);
console.log(JSON.stringify([footer()[0], [...dirty], kept[1].brightness]));""")
        self.assertEqual(got, ["Saved", [], 5])

    def test_copy_asks_only_when_it_writes_over_somebodys_work(self):
        got = self.edit("""
const press = () => $("copy").onclick(), said = [], levels = () => [1, 2, 3].map((n) => state.settings[n].brightness);
correct(1, 5); press(); said.push(asked.length, levels());                    // the others hold nothing but their turn
correct(1, 6); press(); said.push(asked.length, levels());                    // nothing but the copy before
correct(3, 9); state.frame = 1; undo = null;
yes = false; press(); said.push([...asked], levels(), undo);                  // no: nothing is changed
yes = true; press(); said.push(levels(), Object.values(state.settings).map((s) => s.rotation));
press(); said.push(asked.length, levels());                                   // the step back does not ask
console.log(JSON.stringify(said));""")
        self.assertEqual(got[:4], [0, [5, 5, 5], 0, [6, 6, 6]])
        self.assertEqual(got[4:7], [["1 other frame has corrections of its own. Copy over them?"], [6, 6, 9], None])
        self.assertEqual(got[7:], [[6, 6, 6], [90, 180, 270], 2, [6, 6, 9]])

    def test_copy_asks_for_the_frame_a_copy_taken_back_came_from(self):
        got = self.edit("""
correct(2, 5); $("copy").onclick(); undoLast(); yes = false;
correct(1, 8); $("copy").onclick();
console.log(JSON.stringify([asked.length, [1, 2, 3].map((n) => state.settings[n].brightness)]));""")
        self.assertEqual(got, [1, [8, 5, 0]])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TheColourAlone(unittest.TestCase):
    def pressed(self, code):
        return run(self, "import { clean, hasBrightness, hasColour, hasContrast, hasSaturation, placeOf, RANGES, withoutBrightness, withoutColour, withoutContrast, withoutSaturation } from " + json.dumps((STATIC / "edit/ring.js").as_uri()) + ";", CLOCK, """
const bw = false, state = { frame: 1, scan: { name: "a", frames: [{ number: 1 }, { number: 2 }] }, settings: {} };
const CURVE = [[0, 0], [0.5, 0.6], [1, 1]], RANGE = (cmy, brightness) => ({ cmy, brightness });
state.settings[1] = clean({ cmy: [0, 10, 4], brightness: 7, contrast: 2.1, saturation: 1.2, sharpen: 30, grain: -5, microcontrast: 12, rotation: 90, patch: [0.4, 0.6, 0.5],
  ranges: { shadows: RANGE([3, 0, 0], 2), mids: RANGE([0, 0, 0], 0), highs: RANGE([0, -4, 1], -6) }, curves: { master: CURVE, red: CURVE } });
state.settings[2] = clean({ cmy: [5, 0, 0] });
const cur = () => state.settings[state.frame], dirty = new Set(), onlyPlace = new Set(), detailView = { request() {} };
let undo = null, between = false, saveTimer = 0, copiedLast = "";
const updateUi = () => {}, requestRedraw = updateUi, save = updateUi, same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const press = (kind = "colour") => $(`reset-${kind}`).onclick(), before = structuredClone(state.settings);
""", part("main.js", "function undoLast(", "// Moving and zooming"), part("main.js", "function changed(", "// `dirty` is emptied"),
                   part("main.js", "const inPlace =", "function learnedText("), part("main.js", "const ways =", "function setStep("), part("main.js", "function resetTo(", "let away = false"),
                   part("main.js", "const RESETS =", "function updateUi("), part("main.js", "for (const [kind, [has, without]]", 'document.querySelectorAll("#learned-seg'), code)

    def test_only_the_colour_goes_and_a_second_click_brings_it_back(self):
        got = self.pressed("""
const said = [hasColour(cur())]; press();
const s = cur(), was = before[1], rest = ({ cmy, ranges, ...others }) => others;
said.push(hasColour(s), s.cmy, RANGES.map((r) => s.ranges[r].cmy), RANGES.map((r) => s.ranges[r].brightness), same(rest(s), rest(was)), same(state.settings[2], before[2]), [...dirty]);
press(); said.push(same(state.settings, before), undo);
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [True, False, [0, 0, 0], [[0, 0, 0]] * 3, [2, 0, -6], True, True, [1], True, None])

    def test_a_change_after_it_ends_the_step_back_and_without_colour_nothing_is_done(self):
        got = self.pressed("""
press(); cur().brightness = 9; changed();
const said = [undo]; dirty.clear(); press();
said.push(undo, [...dirty], cur().brightness, hasColour(cur()));
cur().ranges.mids.cmy = [0, 2, 0]; changed(); press(); said.push(cur().ranges.mids.cmy);  // colour in the mids alone, 0 at the three steps
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [None, None, [], 9, False, [0, 0, 0]])

    def test_brightness_and_contrast_alone(self):
        """The brightness of the three ranges goes with it; what the other reset is of stays, and a second click takes each back."""
        got = self.pressed("""
press("brightness"); let s = cur(); const said = [[s.brightness, RANGES.map((r) => s.ranges[r].brightness), s.contrast, s.cmy, s.ranges.highs.cmy]];
press("brightness"); said.push(same(state.settings, before));
press("contrast"); s = cur(); said.push([s.contrast, s.brightness, s.ranges.highs.brightness], hasContrast(s));
press("contrast"); said.push(same(state.settings, before));
press("saturation"); s = cur(); said.push([s.saturation, s.contrast]); press("saturation"); said.push(same(state.settings, before));
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [[0, [0, 0, 0], 2.1, [0, 10, 4], [0, -4, 1]], True, [1.8, 7, -6], False, True, [1, 2.1], True])

    def test_the_step_goes_back_with_the_reset(self):
        """A reset begins the step anew; Undo reset brings back the one the frame had come down to."""
        got = self.pressed("""
ways["1 colour"] = { step: 5, been: new Set() }; ways["1 tone"] = { step: 10, been: new Set() }; const said = [];
press(); said.push(ways["1 colour"] === undefined, ways["1 tone"].step); press(); said.push(ways["1 colour"].step);
press("brightness"); said.push(ways["1 colour"].step, ways["1 tone"] === undefined); press("brightness"); said.push(ways["1 tone"].step);
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [True, 10, 5, 5, True, 10])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TheStep(unittest.TestCase):
    """The step of the corrections (main.js): 20 at first in every frame, the next smaller one when a frame comes back to where it has been."""

    def went(self, code, prefs="{}"):
        return run(self, "import { clean, placeOf, sectorSettings } from " + json.dumps((STATIC / "edit/ring.js").as_uri()) + ";", CLOCK, f"""
const STEPS = [20, 10, 5, 2.5], prefs = {prefs}, pref = (k, other) => (k in prefs ? prefs[k] : other);
const state = {{ frame: 1, mode: "tone", step: 20, range: "all", scan: {{ ready: true }}, settings: {{ 1: clean({{}}), 2: clean({{}}) }} }};
const cur = () => state.settings[state.frame], between = false, requestRedraw = () => {{}};
const updateUi = () => {{ if (narrows()) state.step = way().step; }}, changed = () => {{ state.settings[state.frame] = clean(cur()); updateUi(); }};
$("step").classList.remove = () => {{}};
const LIGHTER = {{ cmy: [0, 0, 0], brightness: 1, contrast: 0 }}, DARKER = {{ cmy: [0, 0, 0], brightness: -1, contrast: 0 }}, MORE = {{ cmy: [0, 0, 0], brightness: 0, contrast: 1 }};
const go = (...ways) => ways.map((sector) => {{ correct(sectorSettings(cur(), sector, state.step)); return [state.step, cur().brightness]; }});
""", part("main.js", "const startStep =", 'window.addEventListener("optiscan:steps"'), code)

    def test_there_and_back_halves_it_down_to_the_smallest(self):
        got = self.went("""
const said = [go(LIGHTER, DARKER, LIGHTER, DARKER, LIGHTER, DARKER, LIGHTER, DARKER)];
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [[[20, 20], [10, 0], [10, 10], [5, 0], [5, 5], [2.5, 0], [2.5, 2.5], [2.5, 0]]])

    def test_on_and_on_one_way_keeps_it(self):
        got = self.went("console.log(JSON.stringify([go(LIGHTER, LIGHTER, MORE, LIGHTER, LIGHTER), cur().contrast]));")
        self.assertEqual(got, [[[20, 20], [20, 40], [20, 40], [20, 60], [20, 60]], 2.2])  # the last one at the end of the scale: nothing done

    def test_each_frame_and_each_kind_has_its_own(self):
        got = self.went("""
go(LIGHTER, DARKER); const said = [state.step];
state.mode = "colour"; updateUi(); said.push(state.step);
state.frame = 2; state.mode = "tone"; updateUi(); said.push(state.step);
state.frame = 1; updateUi(); said.push(state.step);
setStep(5); go(LIGHTER); said.push(state.step); go(DARKER); said.push(state.step);  // one chosen by hand begins from there
beginAnew("1 tone"); updateUi(); said.push(state.step);
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [10, 20, 20, 10, 5, 2.5, 20])

    def test_switched_off_it_is_one_step_for_all(self):
        got = self.went("""
go(LIGHTER, DARKER, LIGHTER, DARKER); const said = [state.step];
setStep(5); state.frame = 2; updateUi(); said.push(state.step);
console.log(JSON.stringify(said));""", '{ "narrow": false }')
        self.assertEqual(got, [20, 5])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class NoScan(unittest.TestCase):
    """Edit with no scan open (2026-12-30: a press of Step ended in a page error in the author's window)."""

    def test_the_controls_do_nothing_and_do_not_fail(self):
        got = run(self, "import { clean } from " + json.dumps((STATIC / "edit/ring.js").as_uri()) + ";", CLOCK, """
const STEPS = [20, 10, 5, 2.5], pref = (k, other) => other;
const state = { frame: 1, mode: "colour", step: 20, scan: null, settings: {} }, cur = () => state.settings[state.frame];
let undo = null, saveTimer = 0;
const dirty = new Set(), save = () => {}, requestRedraw = save, drawLearned = save;
""", part("main.js", "const startStep =", "// The frame with a correction by the step"), part("main.js", "const onlyPlace =", "let saving ="),
                  part("main.js", "function resetTo(", "let away ="), part("main.js", "const inPlace =", "function learnedText("), part("main.js", "function updateUi(", "$(\"frame-title\")") + "}",
                  part("main.js", "for (const [id, by] of [[\"rot-left\"", "// The second click"), """
setStep(5); changed(); moved(); resetTo({}); $("rot-left").onclick(); $("rot-right").onclick(); updateUi();
console.log(JSON.stringify([state.step, state.settings, dirty.size, timers.length]));""")
        self.assertEqual(got, [5, {}, 0, 0])

    def test_the_windows_say_where_to_begin(self):
        html, css = (STATIC / "index.html").read_text(encoding="utf-8"), (STATIC / "shared/style.css").read_text(encoding="utf-8")
        self.assertIn('<div id="app" class="tab-scan empty">', html)  # until the first frame is there (openScan)
        self.assertIn('id="no-scan-open"', html)
        self.assertIn("#app.no-scan:is(.tab-cut, .tab-edit) #no-scan {", css)
        self.assertIn('$("app").classList.remove("empty")', part("main.js", "async function openScan(", "let opening ="))


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class Opening(unittest.TestCase):
    """The card "Opening the scan" (opening.js): from the press of Open, over the loading of the page anew, to the first frame."""

    def test_it_stands_until_the_first_frame_and_says_how_far_it_is(self):
        code = part("opening.js", "const KEY", "if (sessionStorage.getItem(KEY)").replace("export ", "")
        last = part("opening.js", "if (sessionStorage.getItem(KEY)", "  // the page loads for it")
        got = run(self, """
const kept = {}, sessionStorage = { getItem: (k) => kept[k] ?? null, setItem: (k, v) => { kept[k] = v; }, removeItem: (k) => { delete kept[k]; } };
const parts = {}, page = () => ({ hidden: true, has: new Set(), classList: { add(c) { node.has.add(c); }, remove(c) { node.has.delete(c); } }, querySelector: (k) => (parts[k] ??= { textContent: "", removeAttribute(a) { delete this[a]; } }) });
let node = page(); const document = { getElementById: () => node };""", code, """
const seen = [], see = () => seen.push([card.hidden, card.has.has("asked"), parts[".which"]?.textContent ?? "", parts.progress?.value ?? null, parts[".what"]?.textContent ?? ""]);
openingAsked("30 Dec"); see();
card.hidden = true; card.has.clear();  // the page is loaded anew
""", last, """
see(); openingAt({ stage: "preview of frame 13", done: 12, total: 26 }); see(); openingAt({ stage: "statistics", done: 25, total: 26 }); see(); openingOver(); see();
console.log(JSON.stringify([seen, kept]));""")
        self.assertEqual(got, [[[False, True, "30 Dec", None, "Reading the scan"], [False, True, "30 Dec", None, "Reading the scan"], [False, True, "30 Dec", 12, "Developing frame 13 of 25"],
                                [False, True, "30 Dec", 25, "Measuring the colours of the film"], [True, False, "30 Dec", 25, "Measuring the colours of the film"]], {}])

    def test_every_way_out_of_the_opening_takes_it_away(self):
        page = part("main.js", "async function openScan(", "let opening =")
        for line in ('if (none) { openingOver();', 'busy(""); openingOver();', "first.then(openingOver, openingOver)", "if (!first) { openingOver();"):
            self.assertIn(line, page)
        press = part("scanner.js", "async function openChosen(", "function goOn(")
        self.assertLess(press.index("openingAsked("), press.index("await openOnServer("))  # at the press, before the server has answered
        self.assertIn("openingOver();", press[press.index("status >= 400"):])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CutLoupe(unittest.TestCase):
    """The loupe of the Cut table over the edge of a frame (2026-12-30: it fell back to the blurred picture there)."""

    def glass(self, x: float, y: float, sharp: bool = True):
        return run(self, f"const pointer = {{ x: {x}, y: {y} }}, sharp = {{ hidden: {str(not sharp).lower()}, complete: true, naturalWidth: 1000, naturalHeight: 700 }};", """
const drawn = [], asked = [], LOUPE = 300, stage = { getBoundingClientRect: () => ({ left: 0, top: 0, right: 1000, bottom: 700, width: 1000, height: 700 }) }, view = stage;
const glassCtx = { fillRect() {}, drawImage: (img, ...at) => drawn.push([img === sharp ? "sharp" : "soft", ...at.map((v) => Math.round(v * 100) / 100)]) };
const full = [5000, 3500], frame = 1, stamp = 1, drag = null, loupeSw = { on: true }, loupe = { lastChild: {}, style: {} }, glass = {}, soft = { naturalWidth: 1000, naturalHeight: 350 };
const sharpBox = { frame: 1, stamp: 1, x0: 0, y0: 0, w: 5000, h: 3500 }, lbox = null, lglass = {}, lwait = false;
const shown = () => true, dpr = () => 1, loupeMag = () => 1, askLoupe = (...a) => asked.push(a), loupeSpot = () => [0, 0];
""", part("cutview.js", "function paintLoupe()", 'view.addEventListener("pointermove"'), "paintLoupe(); console.log(JSON.stringify([drawn, asked.length, loupe.lastChild.textContent]));")

    def test_the_edge_is_as_sharp_as_the_middle(self):
        # a corner of the frame under the pointer: a quarter of the glass shows it, at the scale of the middle (a pixel of the frame a pixel of the glass)
        self.assertEqual(self.glass(0, 0), [[["sharp", 0, 0, 30, 30, 150, 150, 150, 150]], 0, "100 %"])
        self.assertEqual(self.glass(500, 350), [[["sharp", 470, 320, 60, 60, 0, 0, 300, 300]], 0, "100 %"])

    def test_the_blurred_picture_keeps_the_proportions_of_the_frame(self):
        drawn, asked, _ = self.glass(500, 350, sharp=False)
        self.assertEqual((drawn, asked), ([["soft", 470, 160, 60, 30, 0, 0, 300, 300]], 1))


class CutTable(unittest.TestCase):
    def test_nothing_is_laid_over_the_picture_of_a_frame(self):
        css = (STATIC / "shared/style.css").read_text(encoding="utf-8")
        for box in (".cut-box.on {", ".cut-box.bad {"):
            self.assertNotIn("background", css[css.index(box):css.index("}", css.index(box))])

    def test_it_opens_on_the_chosen_frame(self):
        self.assertIn('(layer?.querySelector(".cut-box.on") ?? layer?.querySelector(".cut-box"))?.scrollIntoView(', (STATIC / "cut/cut.js").read_text(encoding="utf-8"))  # one selector for both gave the first box


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CloseView(unittest.TestCase):
    """The full-size part of a frame (fineFor in main.js) and the server's picture over the canvas (detail.js)."""
    RING = (STATIC / "edit" / "ring.js").as_uri()
    VIEW = """
const made = [], freed = [], asked = []; let answer = null, shown = [0.4, 0.4, 0.6, 0.6];
globalThis.fetch = (url) => { asked.push(url); return new Promise((r) => { answer = () => r({ ok: true, headers: { get: (k) => ({ "X-Width": 1, "X-Height": 1, "X-Rect": "0.3,0.3,0.7,0.7" })[k] }, arrayBuffer: async () => new Uint16Array(3).buffer }); }); };
const state = { lod: -1, frame: 1, scan: {} }, dirty = new Set(), textures = new Map(), saveTimer = 0, requestRedraw = () => {};
const geom = { frame: { w: 5618 }, patch: [0.5, 0.5, 1] }, frameInfo = () => ({ full: [5618, 3800] }), cur = () => ({ rotation: 0 });
const displayed = () => [1888, 1266], pixelRatio = () => 1, fullWidth = () => 5618, shownRect = () => shown;
const renderer = { makePlain: () => { made.push(1); return "texture"; }, free: (t) => freed.push(t) }, detailView = { forget() {} };
"""
    PICTURE = """
let space = "p3", ok = true, urls = [], images = [];
const img = { style: {}, addEventListener() {}, set src(v) { images.push(v); } }, note = { style: {}, dataset: {} };
globalThis.document = { getElementById: (id) => (id === "detail-img" ? img : note) };
globalThis.URL.createObjectURL = () => `picture ${urls.length}`; globalThis.URL.revokeObjectURL = () => {};
globalThis.fetch = async (url) => { urls.push(url); if (!ok) return { ok: false, status: 503, json: async () => ({ error: "busy" }) }; return { ok: true, blob: async () => ({}) }; };
const state = { dprev: "fit", scan: { name: "a" }, frame: 1 }, canvas = { width: 1000, clientWidth: 1000, style: {} };
const view = createDetail({ state, cur: () => ({ rotation: 0, patch: [0.5, 0.5, 1] }), geom: () => ({ sc: [500, 300], ahw: 400, ahh: 250 }), canvas, frameInfo: () => ({ full: [5618, 3800] }), moved() {}, before() {}, space: () => space });
const over = () => !img.hidden;
"""

    def fine(self, code: str):
        return run(self, f'import {{ fineWorth, sourceUv }} from "{self.RING}";', CLOCK, self.VIEW, part("main.js", "const fine = {", "function draw()"),
                   part("main.js", "    const forget = () => {", "    if (!had && state.scan) forget();"), code)

    def picture(self, code: str):
        return run(self, f'import {{ createDetail }} from "{(STATIC / "edit" / "detail.js").as_uri()}";', CLOCK, self.PICTURE, code)

    def test_a_part_of_the_scan_of_before_is_not_taken(self):
        got = self.fine("""
const first = fineFor(); await after(200); answer(); await after(0); const here = fineFor()?.tex;
shown = [0.1, 0.1, 0.3, 0.3]; fineFor(); await after(200); forget(); answer(); await after(0);  // asked of the old scan, answered after
const left = [made.length, freed.length, fine.tex, asked.length];
shown = [0.4, 0.4, 0.6, 0.6]; fineFor(); forget(); await after(200);  // not even asked for any more
console.log(JSON.stringify([first, here, left, asked.length]));""")
        self.assertEqual(got, [None, "texture", [1, 1, None, 2], 2])

    def test_more_than_the_server_sends_at_once_is_not_asked_for_small(self):
        self.assertIn(f"FINE_SIDE = {openscan.FINE_SIDE};", (STATIC / "edit" / "ring.js").read_text(encoding="utf-8"))
        got = self.fine("""
geom.patch = null; geom.frame.w = 2400; fineFor(); await after(200); const whole = asked.length;  // the frame fitted into a large window
geom.patch = [0.5, 0.5, 1]; geom.frame.w = 2809; shown = [0.1, 0.1, 0.9, 0.9]; fineFor(); await after(200); const half = asked.length;  // 50 %
geom.frame.w = 5618; fineFor(); await after(200);  // 100 %
console.log(JSON.stringify([whole, half, asked.length, fineWorth([0, 0, 1, 1], [354, 234], 0.5)]));""")
        self.assertEqual(got, [0, 0, 1, True])

    def test_the_picture_is_asked_for_in_the_colours_of_the_canvas(self):
        got = self.picture("""
view.request(0); await after(10); const before = over(); img.onload(); const there = over();
space = "srgb"; view.layout(); const other = over(); view.request(0); await after(10); img.onload();  // the sRGB proof: the one in P3 is not it
console.log(JSON.stringify([before, there, other, over(), urls.map((u) => new URLSearchParams(u.split("?")[1]).get("space"))]));""")
        self.assertEqual(got, [False, True, False, True, ["p3", "srgb"]])

    def test_a_picture_that_is_not_the_frame_any_more_leaves_the_canvas_in_sight(self):
        got = self.picture("""
view.request(0); await after(10); img.onload(); const there = [over(), canvas.style.visibility];
ok = false; view.request(0); await after(10); const failed = [over(), canvas.style.visibility, note.textContent];
ok = true; view.request(0); await after(10); view.forget(); img.onload();  // the scan opened anew while the picture was read
const anew = over(); view.request(0); await after(10); img.onload();
console.log(JSON.stringify([there, failed, anew, over()]));""")
        self.assertEqual(got, [[True, "hidden"], [False, "", "Preview failed: busy"], False, True])


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class DustFollowsItsRepair(unittest.TestCase):
    def test_to_the_end_past_answers_that_say_nothing_of_it(self):
        """One request without an answer, one while no scan is open for a moment (409), and a picture that does not come."""
        got = run(self, CLOCK, """
const begun = { what: "repair", running: true, frame: 1, queue: [1, 2], repaired: [], boxes: [] };
const answers = [begun, null, { error: "no scan is open yet" }, { ...begun, frame: 2, repaired: [1] }, null, { ...begun, running: false, frame: 2, repaired: [1, 2] }];
""", REPAIR, part("dust.html", "async function follow(n)", "\n// "), """
job = begun; const done = follow(1); await after(5000); await done;
console.log(JSON.stringify([locked, stop, note, showed, answers.length]));""")
        self.assertEqual(got, [False, False, "done", 1, 0])

    def test_a_picture_that_does_not_come_is_said(self):
        got = run(self, CLOCK, """
const begun = { what: "repair", running: true, frame: 1 }, answers = [{ ...begun, running: false }];
""", REPAIR, part("dust.html", "async function follow(n)", "\n// "), """
job = begun; const done = follow(1); await after(5000); await done;
console.log(JSON.stringify([locked, showed, note]));""")
        self.assertEqual(got, [False, 1, "The frame is repaired, but its picture did not come: open the frame again."])

    def test_the_view_stays_as_the_person_has_it(self):
        """Whole and Mark show the repaired frame where they stand, its marks out of the way; a view that is chosen is as ever."""
        got = run(self, CLOCK, """
const API = "/api/dust/", app = {}, old = {}, late = {}, picture = "developed", moves = [];
let opening = 1, sending = null, frame = 1, note = "", marks = [old], mended = [1], mendedMarks = new Set([old]), review = [], repaired = null, repairedInfo = null, repairedOf = null, removed = new Set(), mode = "", fresh = false, ti = 2, aDown = false, hDown = false;
const get = async () => ({ review: [], repaired: { current: true } }), load = async () => "repaired", draw = () => {}, show = draw, fit = () => moves.push("fit"), showPiece = () => moves.push("piece");
const pieces = () => [], marked = () => false, verdict = marked, checked = [];
const seen = () => { const stroke = null, shown = picture, pieced = [], done = marked; """ + "\n".join([part("dust.html", "  const after = ", ", pieced = "), ";", part("dust.html", "  const seen = marks", "\n  if (seen.length)")]) + """
  return [after ? "repaired" : shown, seen.length]; };
""", part("dust.html", "function setMode(m)", "\nfunction go(d)"), part("dust.html", "const takenOut =", "\n// What became"), part("dust.html", "const inRepair =", "\n"), """
const out = {};
for (const m of ["whole", "mark", "check"]) {
  mode = m; fresh = false; repaired = null; marks = [old]; moves.length = 0;
  await shown(1); marks = [old, late];  // and one more speck marked after it
  out[m] = [mode, ti, moves.length, ...seen()];
}
mode = "whole"; await shown(1); setMode("whole"); out.chosen = [mode, ...seen()];
console.log(JSON.stringify(out));""")
        self.assertEqual(got, {"whole": ["whole", 2, 0, "repaired", 1], "mark": ["mark", 2, 0, "repaired", 1], "check": ["check", 2, 0, "repaired", 1],
                               "chosen": ["whole", "developed", 2]})

    def test_a_large_thing_is_drawn_round_and_taken_out_in_one_step(self):
        """A line that comes back to its start goes round a thing. However many strokes a thing took, Undo brings it back at once, and the dust marked between them stays."""
        got = run(self, """
const devicePixelRatio = 1, zoom = 0.2, draw = () => {}, save = draw;
let marks = [], checked = [], review = [], repairedOf = null, removed = new Set(), note = "said", history = [], undone = [];
const line = (r, ...points) => ({ kind: "object", r, points });
""", part("dust.html", "function closed(m)", "\nfunction rub(p)"), part("dust.html", "function inside(p, x, y)", "\nfunction near("),
                  part("dust.html", "function undo()", "\nfunction redo()"), part("dust.html", "const inRepair =", "\nlet said"), part("dust.html", "function asOne()", "\nfunction remove()"), """
const round = Array.from({ length: 41 }, (_, i) => [1000 + 400 * Math.cos(i / 20 * Math.PI), 1000 + 400 * Math.sin(i / 20 * Math.PI)]);
const said = [closed(line(20, ...round)), closed(line(20, ...round.slice(0, 30))), closed(line(20, [5, 5])), closed(line(20, [0, 0], [30, 0], [0, 0])), inside(round, 1000, 1000), inside(round, 1500, 1000)];
const add = (m) => { history.push([marks, checked, review]); marks = marks.concat([m]); };
const speck = { kind: "dust", r: 6, points: [[1, 1]] }, before = { kind: "dust", r: 6, points: [[2, 2]] };
add(before); add(line(20, [10, 10], [90, 10])); add(speck); add(line(20, [10, 40], [90, 40]));
asOne(); undo(); said.push(marks.map((m) => m.kind), marks[1] === speck);
undo(); undo(); said.push(marks.length, note);
// one speck rubbed out and another made between two strokes: as many marks as before, and not the same
history = []; marks = []; add(before); add(line(20, [10, 10], [90, 10]));
history.push([marks, checked, review]); marks = [marks[1], speck]; add(line(20, [10, 40], [90, 40]));
asOne(); undo(); said.push(marks.length == 1 && marks[0] === speck); undo(); said.push(marks.length == 1 && marks[0] === before);
// a thing taken out stays out when a speck is marked after it and the repair is not of the marks of now any more
const thing = line(20, [1, 1]), other = line(20, [5, 5]); removed = new Set([thing]);
said.push([thing, other, speck].map(isRemoved), [thing, other, speck].map(toRemove));
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [True, False, False, False, True, False, ["dust", "dust"], True, 0, "", True, True, [True, False, False], [False, True, False]])

    def test_redo_from_infrared_does_too(self):
        text = (STATIC / "dust.html").read_text(encoding="utf-8")
        loop = re.search(r"async function redoInfrared\(\).*?lock\(false\);", text, re.S)[0]
        self.assertIn("get('repair').catch(() => job); if (now.running !== undefined) job = now;", loop)



class EditArrows(unittest.TestCase):
    """The arrows in Edit are the brightness and the contrast; elsewhere left and right are the frame (the author, 2026-12-31)."""

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_key_of_one_window_goes_before_that_of_all(self):
        code = """
let tab = "edit", keys = {}; const pref = () => keys;
const document = { querySelector: () => ({ dataset: { tab } }) };
""" + part("settings.js", "const actions = new Map()", "\nexport function action") + """
const action = (id, combo, options = {}) => actions.set(id, { id, combo, ...options });
""" + part("settings.js", "const bound =", "\n") + "\n" + part("settings.js", "const shownTab", "\n// The key of an action as shown") + """
action("frame-next", "ArrowRight"); action("contrast-more", "ArrowRight", { tab: "edit" }); action("brightness-more", "ArrowUp", { tab: "edit" });
const out = [byKey("ArrowRight").id, byKey("ArrowUp").id];
tab = "cut"; out.push(byKey("ArrowRight").id, byKey("ArrowUp") === undefined);
console.log(JSON.stringify(out));"""
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), ["contrast-more", "brightness-more", "frame-next", True])
        js = (STATIC / "edit/main.js").read_text(encoding="utf-8")
        self.assertIn('["contrast", "Contrast", 0.05, "ArrowRight", "ArrowLeft"]', js)
        self.assertIn('["highlights", "Highlights", 5, "Alt+ArrowUp", "Alt+ArrowDown"], ["shadows", "Shadows", 5, "Alt+ArrowRight", "Alt+ArrowLeft"]', js)


class ExportAfterACut(unittest.TestCase):
    """Frames trimmed or cut anew, as many as before: Export showed them as they were (the author, 2026-12-31)."""

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_a_new_cut_is_another_version_of_the_pictures(self):
        line = part("export.js", 'for (const name of ["optiscan:opened"', "\n")
        out = subprocess.run(["node", "-e", """
const window = new EventTarget(); let shown = false, scan = { at: 1 }, loads = 0; const loadFrames = () => (loads += 1);
""" + line + """
window.dispatchEvent(new Event("optiscan:cut")); const at = scan.at; shown = true; window.dispatchEvent(new Event("optiscan:cut"));
console.log(JSON.stringify([at > 1, loads]));"""], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [True, 1])


class ExportBorder(unittest.TestCase):
    """The border of a post while it is moved (the author, 2026-12-31: the button lagged): drawn by the page, laid out as the export does."""

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_the_page_lays_a_post_out_as_the_export_does(self):
        import numpy as np

        from optiscan.picture import develop
        cases = [(w, h, fit, m) for w, h in ((1500, 1000), (1000, 1500), (1100, 1300)) for fit in ("pad", "crop", "none") for m in (0, 5, 12.5, 20)]
        code = part("export.js", "const POST =", "\nlet bare") + f"""
console.log(JSON.stringify({json.dumps(cases)}.map((c) => postOf(...c))));"""
        out = json.loads(subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout)
        for case, got in zip(cases, out):
            w, h, fit, m = case
            post = develop.instagram_image(np.full((h, w, 3), 30000, np.uint16), "white", fit, m, "white")
            inside = np.argwhere(post[..., 0] < 200)
            (y0, x0), (y1, x1) = inside.min(0), inside.max(0) + 1
            x, y, pw, ph = got["at"]
            for a, b in zip((post.shape[1], post.shape[0], x0, y0, x1 - x0, y1 - y0), (*got["size"], x, y, pw, ph)):
                self.assertLessEqual(abs(a - b), 3, (case, got))


class DustArrows(unittest.TestCase):
    """The arrow keys of the Dust window (dust.html), the author's words of 2026-12-31."""

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_they_go_from_piece_to_piece_and_stay_in_the_frame(self):
        code = """
const TILE = [100, 100], picture = { width: 300, height: 200 }, c = { width: 100, height: 100 }, $ = () => ({});
let mode = 'check', ti = 1, note = '', zoom = 1, ox = 0, oy = 0, checked = [], marks = [];
const dims = () => [picture.width, picture.height], draw = () => {}, showPiece = () => {}, change = () => {};
""" + part("dust.html", "function pieces()", "\nfunction touches") + part("dust.html", "function go(d)", "\nfunction judge(v)") + part("dust.html", "function step(dx", "\nfunction hold") + """
const at = [];
goRow(-1); at.push(ti); goRow(1); at.push(ti); goRow(1); at.push(ti); go(1); at.push(ti); goRow(-1); at.push(ti); go(1); at.push(ti);
const seen = [];
step(0, -1); seen.push(oy); step(0, 1); seen.push(oy); step(0, 1); seen.push(oy); zoom = 0.2; ox = 20; step(1, 0); seen.push(ox);
console.log(JSON.stringify([at, seen]));"""
        out = subprocess.run(["node", "-e", code], capture_output=True, text=True, check=True).stdout
        self.assertEqual(json.loads(out), [[1, 4, 4, 5, 2, 3], [0, -80, -100, 20]])
        page = (STATIC / "dust.html").read_text(encoding="utf-8")
        self.assertIn("k == 'arrowdown') steps ? goRow(1) : step(0, 1)", page)


if __name__ == "__main__":
    unittest.main()
