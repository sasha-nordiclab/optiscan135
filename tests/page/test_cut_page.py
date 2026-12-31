"""The scripts of the Cut tab run whole in node over a page and a server of a few lines: answers that come in the wrong
order (cutview.js) and the note about a trim not applied (cut.js)."""
import json
import re
import shutil
import subprocess
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parents[2] / "app" / "static"

# Just what the two scripts ask of a page. Timers are only listed (none runs by itself); `answer` and `asked` are the test's.
PAGE = """
const nodes = {}, heard = {}, timers = [], observers = [];
const node = () => {
  const attrs = {}, classes = new Set();
  return { style: {}, dataset: {}, on: {}, classes, textContent: "", value: "", complete: true, naturalWidth: 960, lastChild: {},
    classList: { add: (c) => classes.add(c), remove: (c) => classes.delete(c), contains: (c) => classes.has(c), toggle: (c, on) => (on ? classes.add(c) : classes.delete(c)) },
    addEventListener(type, f) { this.on[type] = f; }, getAttribute: (k) => attrs[k] ?? null, removeAttribute: (k) => { delete attrs[k]; },
    set src(v) { attrs.src = v; }, get src() { return attrs.src ?? ""; }, querySelector: () => node(), querySelectorAll: () => [], getContext: () => ({}),
    getBoundingClientRect: () => ({ left: 0, top: 0, right: 800, bottom: 600, width: 800, height: 600 }),
    append() {}, replaceChildren() {}, insertAdjacentHTML() {}, remove() {}, setPointerCapture() {}, scrollIntoView() {} };
};
const $$ = (id) => (nodes[id] ??= node());
let chosenFrame = 1;
globalThis.document = { getElementById: $$, createElement: node, querySelectorAll: () => [],
  querySelector: (s) => (s.startsWith("#strip-box .win") ? { dataset: { n: String(chosenFrame) } } : null) };
globalThis.window = { devicePixelRatio: 1, addEventListener: (type, f) => { heard[type] = f; }, removeEventListener() {}, dispatchEvent() {} };
globalThis.MutationObserver = class { constructor(f) { observers.push(f); } observe() {} };
globalThis.requestAnimationFrame = () => {};
globalThis.setTimeout = (f, ms) => timers.push({ f, ms });
globalThis.clearTimeout = () => {};
globalThis.CustomEvent = class { constructor(type, o) { this.type = type; this.detail = o?.detail; } };
const tick = () => new Promise((r) => setImmediate(r));
const settle = async () => { for (let i = 0; i < 20; i++) await tick(); };
$$("app").classes.add("tab-cut");
"""


def run(test, script: str, stubs: str, steps: str):
    """The script with its imports replaced by `stubs`, then `steps`, which print one JSON value."""
    code = PAGE + stubs + re.sub(r"(?m)^import .*;$", "", next(STATIC.rglob(script)).read_text()) + steps
    out = subprocess.run(["node", "--input-type=module", "-"], input=code, capture_output=True, text=True, timeout=60, check=False)
    test.assertEqual(out.returncode, 0, out.stderr)
    return json.loads(out.stdout)


# The server of the Cut view: every answer is held until the test lets it go, and says what was so when it was asked.
VIEW = """
const zoomButtons = () => "", percentText = () => "", markZoomButtons = () => {}, loupeSwitch = () => ({ on: false }), loupeSpot = () => [0, 0];
const LOUPE = 100, MAGS = [1], within = (v) => v, loupeStepper = () => () => null, pref = () => null, setPref = () => {};
let rotation = 0, cutting = false;
const held = [], pictures = [];
globalThis.fetch = (url) => {
  const data = url === "/api/scan" ? { name: "a", dpi: 3600, ready: !cutting, made: [], frames: cutting ? [] : [{ number: 1, full: [5100, 3467] }, { number: 2, full: [5100, 3467] }] } : { rotation };
  return new Promise((done) => { if (!url.includes("detail")) held.push(async () => { done({ ok: true, json: async () => data }); await settle(); }); });
};
globalThis.Image = class { decode() { return new Promise((done) => pictures.push(async () => { done(); await settle(); })); } };
"""
# An asking of the view: `go` lets its next answer through (the scan, then the frame's settings).
ASK = """
const ask = (anew = true) => { const at = held.length; refresh(anew); let next = held[at]; return { go: async () => { const n = held.length; await next?.(); next = held[n]; } }; };
const whole = async (a) => { await a.go(); await a.go(); };
const seen = () => [$$("cut-view-name").textContent.split(" · ").pop(), $$("cut-view-note").textContent];
await whole(ask()); await pictures.shift()(); $$("cut-big").on.load(); await settle();  // frame 1 is on the screen
"""
UPRIGHT, TURNED = "5100 × 3467", "3467 × 5100"


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class CutViewOvertaken(unittest.TestCase):
    def view(self, steps: str):
        return run(self, "cutview.js", VIEW, ASK + steps)

    def test_a_frame_turned_twice_keeps_the_shape_of_the_second_turn(self):
        """Issue 34: the first turn's asking still waits for its small picture when the second one is done."""
        got = self.view("""
rotation = 270; const a = ask(); await whole(a);
rotation = 180; await whole(ask());
await pictures.shift()();
console.log(JSON.stringify(seen()));""")
        self.assertEqual(got[0], UPRIGHT)
        self.assertNotEqual(got[1], "Loading…")

    def test_an_answer_of_the_server_that_comes_late_is_dropped(self):
        for waited in (0, 1):  # overtaken while it waits for the scan, and for the frame's settings
            with self.subTest(waited=waited):
                got = self.view(f"""
rotation = 270; const a = ask(); for (let i = 0; i < {waited}; i++) await a.go();
rotation = 180; await whole(ask());
for (let i = {waited}; i < 2; i++) await a.go();
for (const p of pictures.splice(0)) await p();
console.log(JSON.stringify(seen()));""")
                self.assertEqual(got[0], UPRIGHT)

    def test_a_late_answer_does_not_say_cutting_of_a_frame_that_is_there(self):
        got = self.view("""
cutting = true; const a = ask();
cutting = false; await whole(ask());
await a.go();
console.log(JSON.stringify(seen()));""")
        self.assertNotEqual(got[1], "Cutting…")

    def test_the_mark_is_the_later_askings(self):
        # the later one finds the frame being cut while the earlier one waits for its picture
        got = self.view("""
rotation = 270; await whole(ask());
cutting = true; await ask().go();
await pictures.shift()();
console.log(JSON.stringify(seen()));""")
        self.assertEqual(got, [UPRIGHT, "Cutting…"])
        # both wait for a picture, the earlier one's comes first
        got = self.view("""
rotation = 270; await whole(ask());
rotation = 90; await whole(ask());
await pictures.shift()(); const between = seen();
await pictures.shift()();
console.log(JSON.stringify([between, seen()]));""")
        self.assertEqual(got[0], [UPRIGHT, "Loading…"])
        self.assertEqual(got[1][0], TURNED)

    def test_cutting_goes_when_there_is_nothing_left_to_load(self):
        got = self.view("""
cutting = true; await ask(false).go(); const during = seen()[1];
cutting = false; await whole(ask(false));
console.log(JSON.stringify([during, seen()[1]]));""")
        self.assertEqual(got[0], "Cutting…")
        self.assertNotEqual(got[1], "Cutting…")


# The Cut tab's server: one scan of two frames; `scan` is what /api/scan says of it, `custom` what /api/cut says.
TABLE = """
const clamp = (v, a, b) => Math.min(b, Math.max(a, v)), kept = { cut_trim: "1" };
const pref = (k, d) => kept[k] ?? d ?? null, setPref = (k, v) => { kept[k] = v; };
const windows = [[0, 900, 100, 5000], [1000, 1900, 100, 5000]];
let scan = { name: "a", ready: true, preview: true, custom_cut: true, strip: { height: 600 } }, custom = false, refuse = "";
globalThis.Event = class { constructor(type) { this.type = type; } };
globalThis.confirm = () => true;
globalThis.fetch = async (url) => {
  const say = (data, status = 200) => ({ ok: status === 200, status, json: async () => data });
  if (url === "/api/scan") return say({ ...scan });
  if (url === "/api/cut") return say({ custom, windows, dpi: 3600, pixels: 5184, lines: 2000, strip_width: 500, kp: 10, kl: 10, flipped: false, found: null });
  if (refuse) return say({ error: refuse }, 409);
  custom = !url.startsWith("/api/cut/reset");
  return say({ windows, windows_untrimmed: windows, found: [], unsure: [], trim: 1 });
};
"""
TAB = """
const app = $$("app"), note = () => $$("cut-note").textContent;
const tab = async (on) => { on ? app.classes.add("tab-cut") : app.classes.delete("tab-cut"); observers[0](); await settle(); };
const again = async () => { await tab(false); await tab(true); return note(); };
const press = async (id) => { await $$(id).onclick(); await settle(); return note(); };
await settle();
"""
REMINDER = "Trim 1 % is remembered, but new frames come untrimmed: Auto crop applies it."


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TrimNotApplied(unittest.TestCase):
    def table(self, steps: str, before: str = ""):
        return run(self, "cut.js", TABLE + before, TAB + steps)

    def test_said_of_a_scan_nobody_has_cut_until_auto_crop(self):
        """Issue 36."""
        got = self.table('console.log(JSON.stringify([note(), await press("cut-auto"), await again()]));')
        self.assertEqual(got[0], REMINDER)
        self.assertTrue(got[1].startswith("No frame lay off") and got[2] == got[1], got)

    def test_a_frame_too_dark_to_tell_is_named(self):
        got = self.table('console.log(JSON.stringify(await press("cut-auto")));', """const plain = globalThis.fetch;
globalThis.fetch = async (url) => { const res = await plain(url); return { ...res, json: async () => ({ ...await res.json(), unsure: [2] }) }; };
""")
        self.assertIn("Frame 2: ", got)
        self.assertIn("left whole", got)

    def test_a_scan_without_a_cut_kept_and_one_that_wrote_its_own(self):
        got = self.table("""
const said = [note()];
scan = { ...scan, name: "b", preview: false, custom_cut: false }; said.push(await again());
scan = { ...scan, name: "c", custom_cut: true }; said.push(await again());  // a scan of frames writes the windows of the plan, untrimmed
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [REMINDER] * 3)

    def test_the_select_and_a_cut_by_hand(self):
        got = self.table("""
const said = [note()];
$$("cut-trim").value = "0"; said.push(await again());
$$("cut-trim").value = "1"; said.push(await again());
said.push(await press("cut-remove"), await again());
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [REMINDER, "", REMINDER, "", ""])

    def test_no_trim_chosen_is_no_note(self):
        got = self.table('const first = note(); $$("cut-trim").value = "3"; console.log(JSON.stringify([first, await again()]));', 'kept.cut_trim = "0";\n')
        self.assertEqual(got, ["", REMINDER.replace("1 %", "3 %")])

    def test_it_does_not_stay_beside_another_scan_and_returns_after_find_again(self):
        got = self.table("""
const said = [note()];
scan = { ...scan, name: "b", preview: false }; custom = true; said.push(await again());
said.push(await press("cut-reset"));
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [REMINDER, "", REMINDER])

    def test_a_word_that_matters_more_stays(self):
        got = self.table("""
refuse = "Another scan is open"; const said = [note(), await press("cut-auto"), await again()];
console.log(JSON.stringify(said));""")
        self.assertEqual(got, [REMINDER, "Another scan is open", "Another scan is open"])

    def test_a_click_on_empty_film_leaves_it(self):
        """The box begun by the click is too small for a moment, and the note about red boxes takes the line."""
        got = self.table("""
const layers = [], make = document.createElement;
document.createElement = () => { const n = make(); layers.push(n); return n; };
await again();
layers[0].on.pointerdown({ button: 0, clientX: 5, clientY: 500, pointerId: 1 }); const during = note();
layers[0].on.pointerup({});
console.log(JSON.stringify([during, note()]));""")
        self.assertTrue(got[0].startswith("Red boxes"), got)
        self.assertEqual(got[1], REMINDER)

    def test_whole_and_auto_crop_for_the_chosen_frame_alone(self):
        got = self.table("""
const sent = [], plain = globalThis.fetch;
globalThis.fetch = async (url, o) => {
  if (o) sent.push([url.split("?")[0], JSON.parse(o.body)]);
  const res = await plain(url, o);
  return url.startsWith("/api/cut/") ? { ...res, json: async () => ({ ...await res.json(), sure: true }) } : res;
};
const lit = () => ["cut-reset", "cut-auto"].map((id) => $$(id).classes.has("on"));
heard["optiscan:frame"]({ detail: { frame: 2 } });
const [all, single] = $$("cut-for").querySelectorAll("button");
single.onclick();
const said = [lit()];
said.push(await press("cut-auto"), lit(), await press("cut-reset"), lit());
console.log(JSON.stringify([said, sent]));""", """
const ways = ["all", "one"].map((v) => { const n = node(); n.dataset.v = v; return n; });
$$("cut-for").querySelectorAll = () => ways;
document.querySelectorAll = (q) => (q === "#strip-box .win" ? [node(), node()] : []);
""")
        self.assertEqual(got[0], [[False, False], "Frame 2: cropped to its picture, 1 % trimmed off every side.", [False, True], "Frame 2: whole.", [True, False]])
        self.assertEqual(got[1], [["/api/cut/auto", {"trim": 1, "frame": 2}], ["/api/cut/reset", {"whole": True, "frame": 2}]])

    def test_a_removed_frame_is_put_back_by_a_button_of_its_own(self):
        """The page chooses the next frame as soon as the cut is made: Remove must go on meaning Remove then."""
        got = self.table("""
const sent = [], ask = globalThis.fetch;
globalThis.fetch = (url, o) => { if (url.startsWith("/api/cut?")) sent.push(JSON.parse(o.body)); return ask(url, o); };
const back = () => !$$("cut-back").hidden;
let wins = 2; document.querySelectorAll = (q) => (q === "#strip-box .win" ? Array.from({ length: wins }, node) : []);
const said = [back()];
await press("cut-remove"); said.push(back());                       // frame 1 is out
wins = 1; heard["optiscan:frame"]({ detail: { frame: 1 } }); // the page took the frames anew and chose one
said.push(back(), $$("cut-remove").disabled);
await press("cut-back"); said.push(back());                         // where it was, as a new frame
await press("cut-back");                                            // nothing left to put back
await press("cut-remove"); $$("cut-split").onclick(); await settle(); said.push(back());  // nothing chosen: no change
heard["optiscan:frame"]({ detail: { frame: 1 } }); await press("cut-split"); said.push(back());  // any other change ends it
console.log(JSON.stringify([said, sent]));""")
        self.assertEqual(got[0], [False, True, True, False, False, True, False])
        one, two = [0, 900, 100, 5000], [1000, 1900, 100, 5000]
        self.assertEqual(got[1][:2], [{"windows": [two], "origin": [2]}, {"windows": [one, two], "origin": [None, 1]}])
        self.assertEqual(len(got[1]), 4)

    def test_the_second_click_of_a_double_click_is_none(self):
        got = self.table("""
const says = [], click = async (id, detail) => { $$(id).onclick({ detail }); await settle(); says.push(!$$("cut-back").hidden); };
await click("cut-remove", 2); await click("cut-remove", 1); await click("cut-back", 2); await click("cut-back", 1);
console.log(JSON.stringify(says));""")
        self.assertEqual(got, [False, True, True, False])

    def test_a_look_at_another_window_leaves_what_can_be_put_back(self):
        got = self.table("""
const ask = globalThis.fetch, says = [];
let now = null; globalThis.fetch = (url, o) => { if (url.startsWith("/api/cut?")) now = JSON.parse(o.body).windows; return url === "/api/cut" && now ? Promise.resolve({ json: async () => ({ windows: now, custom: true }) }) : ask(url, o); };
const away = async () => { $$("app").classes.delete("tab-cut"); observers[0](); $$("app").classes.add("tab-cut"); observers[0](); await settle(); says.push(!$$("cut-back").hidden); };
await press("cut-remove"); for (const t of timers.splice(0)) t.f(); await settle();
await away(); now = [[5, 900, 100, 5000]]; await away();   // cut anew elsewhere meanwhile
console.log(JSON.stringify(says));""")
        self.assertEqual(got, [True, False])


THREE = """
const clamp = (v, a, b) => Math.min(b, Math.max(a, v)), kept = {}; const pref = (k, d) => kept[k] ?? d ?? null, setPref = (k, v) => { kept[k] = v; };
let windows = [[0, 900, 100, 5000], [1000, 1900, 100, 5000], [2000, 2900, 100, 5000]]; const seen = []; let free = null;
globalThis.Event = class { constructor(type) { this.type = type; } }; globalThis.confirm = () => true;
globalThis.fetch = async (url, o) => {
  const say = (data) => ({ ok: true, status: 200, json: async () => data });
  if (url === "/api/scan") return say({ name: "a", ready: true, strip: { height: 600 } });
  if (url === "/api/cut") return say({ custom: false, how: ["whole", "whole", "whole"], windows, dpi: 3600, pixels: 5184, lines: 3000, strip_width: 500, kp: 10, kl: 10, flipped: false, found: null });
  const b = JSON.parse(o.body); seen.push(b.windows ? "boxes " + b.windows.map((w) => w[2]).join(",") : url.split("?")[0].slice(9) + " " + (b.frame ?? "all"));
  if (seen.length === 1) await new Promise((r) => { free = r; });
  if (b.windows) windows = b.windows; else windows = windows.map((w, i) => (!b.frame || b.frame === i + 1 ? [w[0] + 50, w[1] - 50, 150, 4950] : w));
  return say({ windows, trim: b.trim ?? 0, sure: true, unsure: [], found: b.frame ? [0, 0, 0, 0] : windows.map(() => [0, 0, 0, 0]) });
};
"""


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class QuickClicks(unittest.TestCase):
    """The first search of a strip takes some seconds: whoever presses on is not to lose a click, nor a box moved meanwhile."""

    def test_frames_cropped_one_after_another_while_the_first_is_searched(self):
        got = run(self, "cut.js", THREE, """
await settle(); scope = "one";
for (const i of [0, 1, 2]) { selected = i; $$("cut-auto").onclick(); await settle(); }
free(); for (let i = 0; i < 6; i++) await settle();
console.log(JSON.stringify([seen, windows.map((w) => w[2]), boxes.map((b) => b.how), $$("cut-count").textContent]));""")
        self.assertEqual(got, [["auto 1", "auto 2", "auto 3"], [150, 150, 150], ["auto"] * 3, "3 frames, Auto crop"])

    def test_a_box_moved_while_another_frame_is_searched(self):
        got = run(self, "cut.js", THREE, """
await settle(); scope = "one"; selected = 0; $$("cut-auto").onclick(); await settle();
boxes[2].y0 = 200; boxes[2].how = "hand"; commit(); await settle();
free(); for (let i = 0; i < 6; i++) await settle();
console.log(JSON.stringify([seen, windows.map((w) => w[2]), $$("cut-count").textContent]));""")
        self.assertEqual(got, [["auto 1", "boxes 150,100,200"], [150, 100, 200], "3 frames: 1 Auto crop, 1 without crop, 1 set by hand"])

    def test_a_box_moved_after_its_own_crop_was_asked_for_stays_as_it_was_moved(self):
        got = run(self, "cut.js", THREE, """
await settle(); scope = "one";
for (const i of [0, 1]) { selected = i; $$("cut-auto").onclick(); await settle(); }
boxes[1].y0 = 300; boxes[1].how = "hand"; commit(); await settle();
free(); for (let i = 0; i < 6; i++) await settle();
console.log(JSON.stringify([seen, windows.map((w) => w[2])]));""")
        self.assertEqual(got, [["auto 1", "boxes 150,300,100"], [150, 300, 100]])

    def test_a_box_moved_while_all_frames_are_cropped_or_made_whole(self):
        for button, first in (("cut-auto", "auto all"), ("cut-reset", "reset all")):
            got = run(self, "cut.js", THREE, f"""
await settle(); $$("{button}").onclick(); await settle();
boxes[1].y0 = 300; boxes[1].how = "hand"; commit(); await settle();
free(); for (let i = 0; i < 6; i++) await settle();
console.log(JSON.stringify([seen, windows.map((w) => w[2])]));""")
            self.assertEqual(got, [[first, "boxes 150,300,150"], [150, 300, 150]])

    def test_a_frame_that_comes_back_while_a_box_is_moved_moves_no_corrections(self):
        """All frames brings back one that was taken out. The numbers of the boxes are then those of other photographs: nothing is sent with them."""
        for button, first in (("cut-auto", "auto all"), ("cut-reset", "reset all")):
            got = run(self, "cut.js", THREE, f"""
await settle(); $$("{button}").onclick(); await settle();
windows.push([3000, 3900, 100, 5000]); boxes[1].y0 = 300; boxes[1].how = "hand"; commit(); await settle();
free(); for (let i = 0; i < 6; i++) await settle();
console.log(JSON.stringify([seen, boxes.map((b) => b.y0)]));""")
            self.assertEqual(got, [[first], [150] * 4])

    def test_the_trim_menu_crops_nothing_that_is_not_cropped(self):
        got = run(self, "cut.js", THREE, """
const menu = async (v) => { $$("cut-trim").value = v; $$("cut-trim").onchange(); await settle(); return [seen.length, $$("cut-note").textContent]; };
await settle(); const said = [await menu("2")];
scope = "one"; selected = 0; $$("cut-auto").onclick(); await settle(); free(); for (let i = 0; i < 4; i++) await settle();
said.push(await menu("1")); scope = "all"; said.push(await menu("0.5"));
console.log(JSON.stringify([said, seen, boxes.map((b) => b.how), kept.cut_trim]));""")
        self.assertEqual(got[0][0], [0, REMINDER.replace("1 %", "2 %")])
        self.assertEqual(got[0][2], [2, "Trim 0.5 % is remembered: Auto crop applies it."])
        self.assertEqual(got[1:], [["auto 1", "auto 1"], ["auto", "whole", "whole"], "0.5"])  # the cropped one is trimmed anew, all frames are not


if __name__ == "__main__":
    unittest.main()
