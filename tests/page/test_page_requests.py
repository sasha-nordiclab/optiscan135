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
        return run(self, "import { clean, hasColour, withoutColour, RANGES } from " + json.dumps((STATIC / "edit/ring.js").as_uri()) + ";", CLOCK, """
const bw = false, state = { frame: 1, scan: { name: "a", frames: [{ number: 1 }, { number: 2 }] }, settings: {} };
const CURVE = [[0, 0], [0.5, 0.6], [1, 1]], RANGE = (cmy, brightness) => ({ cmy, brightness });
state.settings[1] = clean({ cmy: [0, 10, 4], brightness: 7, contrast: 2.1, saturation: 1.2, sharpen: 30, grain: -5, microcontrast: 12, rotation: 90, patch: [0.4, 0.6, 0.5],
  ranges: { shadows: RANGE([3, 0, 0], 2), mids: RANGE([0, 0, 0], 0), highs: RANGE([0, -4, 1], -6) }, curves: { master: CURVE, red: CURVE } });
state.settings[2] = clean({ cmy: [5, 0, 0] });
const cur = () => state.settings[state.frame], dirty = new Set(), onlyPlace = new Set(), detailView = { request() {} };
let undo = null, between = false, saveTimer = 0, copiedLast = "";
const updateUi = () => {}, requestRedraw = updateUi, save = updateUi, same = (a, b) => JSON.stringify(a) === JSON.stringify(b);
const press = () => $("reset-colour").onclick(), before = structuredClone(state.settings);
""", part("main.js", "function undoLast(", "// Moving and zooming"), part("main.js", "function changed(", "// `dirty` is emptied"),
                   part("main.js", "const inPlace =", "function learnedText("), part("main.js", "function resetTo(", "let away = false"),
                   part("main.js", '$("reset-colour").onclick', 'document.querySelectorAll("#learned-seg'), code)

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
let opening = 1, sending = null, frame = 1, note = "", marks = [old], mended = [1], mendedMarks = new Set([old]), review = [], repaired = null, repairedInfo = null, repairedOf = null, mode = "", fresh = false, ti = 2, aDown = false, hDown = false;
const get = async () => ({ review: [], repaired: { current: true } }), load = async () => "repaired", draw = () => {}, show = draw, fit = () => moves.push("fit"), showPiece = () => moves.push("piece");
const pieces = () => [], marked = () => false, verdict = marked, checked = [];
const seen = () => { const stroke = null, shown = picture, pieced = [], done = marked; """ + "\n".join([part("dust.html", "  const after = ", ", pieced = "), ";", part("dust.html", "  const seen = marks", "\n  if (seen.length)")]) + """
  return [after ? "repaired" : shown, seen.length]; };
""", part("dust.html", "function setMode(m)", "\nfunction go(d)"), part("dust.html", "async function shown(n)", "\n// What became"), """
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

    def test_redo_from_infrared_does_too(self):
        text = (STATIC / "dust.html").read_text(encoding="utf-8")
        loop = re.search(r"async function redoInfrared\(\).*?lock\(false\);", text, re.S)[0]
        self.assertIn("get('repair').catch(() => job); if (now.running !== undefined) job = now;", loop)


if __name__ == "__main__":
    unittest.main()
