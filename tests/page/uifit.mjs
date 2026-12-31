// Does everything of the editor fit its window? Drives headless Chrome through the DevTools protocol (Node 22+, no packages),
// walks the interface at several window sizes and reports text and controls that go beyond the visible area.
//
//   node tests/page/uifit.mjs URL [--sizes 1280x760,1440x780] [--only text] [--phases disconnected,connected,running] [--json] [--shots DIR] [--chrome PATH] [--quick] [--inject FILE.js: run in the page after it loads, to plant a fault and see it found]
//
// URL is an editor running on a simulated scanner (see the header of tests/page/test_uifit.py: app/server.py --simulate ...).
// Exit code 1 if any fault is found, 2 if the harness itself could not run. One line per fault:
//   state | size | selector | kind | numbers
// Kinds: covered (a control with something else over it), sticks-out (text or a control leaves the box of its parent), status
// (a request answered 400 or more), outside-viewport, clipped-by (outside a box that clips it: an ancestor that is not meant to scroll), text-overflow
// (text wider or taller than its own box), select-clipped (the widest option does not fit the select), input-clipped,
// overlap (two controls, or a control and a floating box, share area), scrolls (the left panel of the Scan tab scrolls where it
// must fit: windows 760 high or more), under-bar (a picture cannot be scrolled out from under the bar over it), console,
// request (failed request or an error in the console).
//
// What is exempt is marked in the page, not listed here: data-fit="scroll-x" / "scroll-y" (meant to scroll along that axis only,
// read from the clipping box itself, not from its parents: a long list, the left panel), data-fit="elide" (text cut with an ellipsis on purpose, the whole text in the title), data-fit="float"
// (not an exemption: a box that lies over the pictures; it is checked against the controls for overlap).
//
// The states: before Connect, after Connect and Preview, a pass running, each tab, each side tab, folded sections, the
// Settings pages, the loupe at several places, the frame turned, the Export targets. tests/page/test_uifit.py runs it (about five
// minutes: gated behind OPTISCAN_UI=1, see there; Chrome is started so that a display gone to sleep does not stop it, and every
// DevTools call has a 30 s timeout: a hang ends the run with exit code 2). Stop a run by signalling node (Ctrl-C, SIGTERM), never
// by killing its Chrome: node closes Chrome itself (see "Chrome" below for why).
import { spawn } from "node:child_process";
import { mkdtempSync, readFileSync, writeFileSync, mkdirSync, existsSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome";

function minSize() {
  try {
    const m = /MIN_SIZE\s*=\s*\((\d+),\s*(\d+)\)/.exec(readFileSync(join(HERE, "../../packaging/optiscan_app.py"), "utf8"));
    if (m) return [+m[1], +m[2]];
  } catch { /* the default below */ }
  return [1100, 680];
}

const args = process.argv.slice(2);
const flag = (n) => { const i = args.indexOf(n); return i < 0 ? null : args.splice(i, 1) && true; };
const opt = (n) => { const i = args.indexOf(n); if (i < 0) return null; const v = args[i + 1]; args.splice(i, 2); return v; };
const asJson = flag("--json"), quick = flag("--quick");
const injectArg = opt("--inject"), phasesArg = opt("--phases"), shotsDir = opt("--shots"), only = opt("--only"), chromePath = opt("--chrome") || CHROME, sizeArg = opt("--sizes");
const url = args.find((a) => /^https?:/.test(a));
if (!url) { console.error("usage: node tests/page/uifit.mjs URL [--sizes WxH,...] [--only text] [--json] [--shots DIR] [--chrome PATH]"); process.exit(2); }
if (!existsSync(chromePath)) { console.error(`no Chrome at ${chromePath}`); process.exit(2); }
if (typeof WebSocket === "undefined") { console.error("this Node has no WebSocket (needs 22 or newer)"); process.exit(2); }
const [mw, mh] = minSize();
const SIZES = (sizeArg ? sizeArg.split(",") : ["1280x760", "1440x780", "1440x900", "1728x1000", `${mw}x${mh}`]).map((s) => s.split("x").map(Number));
if (shotsDir) mkdirSync(shotsDir, { recursive: true });

// ---------------------------------------------------------------- Chrome
// On macOS each start of Chrome copies its app bundle (about 2 GB, into $(getconf DARWIN_USER_TEMP_DIR)/../X/com.google.Chrome.code_sign_clone),
// and only a Chrome that closes itself deletes its copy: one stopped by SIGTERM or SIGKILL leaves it behind (on 12.12.2026 runs of
// this harness left 106 of them, 280 GB, and filled the disk). So the copy is switched off (MacAppCodeSignClone), and Chrome is
// closed through DevTools (Browser.close) and waited for; signals only if it has not gone after that. tests/page/test_uifit.py checks
// that no copy is left.
const profile = mkdtempSync(join(tmpdir(), "uifit-"));
const chrome = spawn(chromePath, ["--headless=new", "--remote-debugging-port=0", `--user-data-dir=${profile}`, "--no-first-run", "--no-default-browser-check",
  "--disable-features=MacAppCodeSignClone",
  "--use-angle=swiftshader", "--enable-unsafe-swiftshader", "--ignore-gpu-blocklist", "--hide-scrollbars=false", "--disable-backgrounding-occluded-windows", "--disable-renderer-backgrounding", "--disable-background-timer-throttling", "--force-device-scale-factor=1", "about:blank"], { stdio: "ignore" });
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
let cdp, chromeGone = false;
const chromeExit = new Promise((r) => chrome.once("exit", () => { chromeGone = true; r(); }));
async function closeChrome() {
  if (!chromeGone && cdp) {
    try { cdp.send("Browser.close").catch(() => { /* the socket closes with Chrome */ }); } catch { /* socket gone */ }
    await Promise.race([chromeExit, sleep(10000)]);
  }
  for (const sig of ["SIGTERM", "SIGKILL"]) {
    if (chromeGone) break;
    try { chrome.kill(sig); } catch { /* gone */ }
    await Promise.race([chromeExit, sleep(5000)]);
  }
  try { rmSync(profile, { recursive: true, force: true }); } catch { /* busy */ }
}
// the last resort when node ends without closeChrome (an uncaught error): better a leftover copy than a Chrome left running
process.on("exit", () => { if (!chromeGone) try { chrome.kill(); } catch { /* gone */ } try { rmSync(profile, { recursive: true, force: true }); } catch { /* busy */ } });
for (const sig of ["SIGINT", "SIGTERM", "SIGHUP"]) process.on(sig, async () => { await closeChrome(); process.exit(2); });

async function browserSocket() {
  const file = join(profile, "DevToolsActivePort");
  for (let i = 0; i < 100; i++) {
    if (existsSync(file)) { const [port, path] = readFileSync(file, "utf8").trim().split("\n"); return `ws://127.0.0.1:${port}${path}`; }
    await sleep(100);
  }
  throw new Error("Chrome did not start");
}

class Cdp {
  constructor(ws) { this.ws = ws; this.n = 0; this.wait = new Map(); this.on = []; ws.onmessage = (m) => this.got(JSON.parse(m.data)); }
  got(m) {
    if (m.id && this.wait.has(m.id)) { const [ok, bad] = this.wait.get(m.id); this.wait.delete(m.id); m.error ? bad(new Error(m.error.message)) : ok(m.result); }
    else if (m.method) for (const f of this.on) f(m);
  }
  send(method, params = {}, sessionId) {
    const id = ++this.n;
    this.ws.send(JSON.stringify({ id, method, params, sessionId }));
    return new Promise((ok, bad) => {
      const t = setTimeout(() => { this.wait.delete(id); bad(new Error(`${method} did not answer in 30 s`)); }, 30000);
      this.wait.set(id, [(v) => { clearTimeout(t); ok(v); }, (e) => { clearTimeout(t); bad(e); }]);
    });
  }
}

// ---------------------------------------------------------------- what runs in the page
// Returns the faults of the page as it stands. Written as one function so that it can be sent as text.
function measure(opts) {
  const faults = [], TOL = 1.5, vw = innerWidth, vh = innerHeight;
  const fit = (el, what) => (el.dataset.fit || "").split(/\s+/).includes(what);
  const fitUp = (el, what) => { const m = el.closest("[data-fit]"); return !!m && fit(m, what); };  // elide: the text of a marked box and of what it holds
  const name = (el) => {
    const parts = [];
    if (el === document.body) return "body";
    for (let e = el; e && e !== document.body; e = e.parentElement) {
      let s = e.tagName.toLowerCase();
      if (e.id) { parts.unshift(`${s}#${e.id}`); break; }
      const c = [...e.classList].slice(0, 2).join(".");
      if (c) s += `.${c}`;
      if (e.parentElement) { const same = [...e.parentElement.children].filter((x) => x.tagName === e.tagName); if (same.length > 1) s += `:nth(${same.indexOf(e) + 1})`; }
      parts.unshift(s);
      if (parts.length >= 3) break;
    }
    const text = (el.value ?? el.textContent ?? "").toString().trim().replace(/\s+/g, " ").slice(0, 24);
    return `${parts.join(" > ")}${text ? ` "${text}"` : ""}`;
  };
  const n = (v) => Math.round(v * 10) / 10;
  const add = (el, kind, nums) => faults.push({ selector: name(el), kind, numbers: nums });
  const CONTROL = "button, select, input:not([type=hidden]), textarea, summary, a[href], [role=button]";
  const skipTag = new Set(["SCRIPT", "STYLE", "OPTION", "OPTGROUP", "HEAD", "META", "LINK", "TITLE", "NOSCRIPT", "PATH", "SVG", "BR"]);
  const items = [];
  for (const el of document.body.querySelectorAll("*")) {
    if (skipTag.has(el.tagName.toUpperCase()) || el.closest("svg, #tip") || el.parentElement?.closest("select")) continue;
    if (!el.checkVisibility({ visibilityProperty: true })) continue;
    const r = el.getBoundingClientRect();
    if (r.width <= 0 || r.height <= 0) continue;
    const own = [...el.childNodes].filter((c) => c.nodeType === 3 && c.textContent.trim());
    const control = el.matches(CONTROL), float = (el.dataset.fit || "").split(/\s+/).includes("float");
    if (!own.length && !control && !float) continue;
    items.push({ el, r, own, control, float: !!float });
  }
  // the boxes that clip an element: the parents up to the containing block rules of position
  const isBlockOfAbs = (ps) => ps.position !== "static" || ps.transform !== "none" || ps.filter !== "none" || /transform/.test(ps.willChange);
  function clippers(el) {
    const out = [];
    let needCB = getComputedStyle(el).position === "absolute";
    if (getComputedStyle(el).position === "fixed") return out;
    for (let p = el.parentElement; p && p !== document.documentElement; p = p.parentElement) {
      const ps = getComputedStyle(p);
      if (needCB) { if (!isBlockOfAbs(ps)) continue; needCB = false; }
      if (ps.overflowX !== "visible" || ps.overflowY !== "visible") out.push([p, ps]);
      if (ps.position === "absolute") needCB = true;
      else if (ps.position === "fixed") break;
    }
    return out;
  }
  const pad = (p) => { const r = p.getBoundingClientRect(); return { l: r.left + p.clientLeft, t: r.top + p.clientTop, r: r.left + p.clientLeft + p.clientWidth, b: r.top + p.clientTop + p.clientHeight }; };
  const out = (b, ref) => ({ l: b.l - ref.l, t: b.t - ref.t, r: ref.r - b.r, b: ref.b - b.b });  // negative: beyond
  const beyond = (d) => d.l < -TOL || d.t < -TOL || d.r < -TOL || d.b < -TOL;
  const side = (d) => Object.entries({ left: d.l, top: d.t, right: d.r, bottom: d.b }).filter(([, v]) => v < -TOL).map(([k, v]) => `${k} ${n(-v)}px`).join(", ");
  for (const it of items) {
    const { el, r, own } = it;
    const box = { l: r.left, t: r.top, r: r.right, b: r.bottom };
    // 1. outside the window, or outside a box that clips it and is not meant to scroll
    {
      // inner to outer: a box that clips and is not meant to scroll must hold the element; one that scrolls only cuts the
      // part of the element that is in view there (what lies beyond is reached by scrolling), and the outer boxes judge that part
      let cur = { ...box };
      const scrolls = ["auto", "scroll"];
      let reported = false;
      for (const [p, ps] of clippers(el)) {
        const b = pad(p);
        const xs = ps.overflowX !== "visible", ys = ps.overflowY !== "visible";
        const xscroll = xs && fit(p, "scroll-x") && scrolls.includes(ps.overflowX), yscroll = ys && fit(p, "scroll-y") && scrolls.includes(ps.overflowY);
        const d2 = out(cur, b);
        const xclip = xs && !xscroll, yclip = ys && !yscroll;
        const bad = (xclip && (d2.l < -TOL || d2.r < -TOL)) || (yclip && (d2.t < -TOL || d2.b < -TOL));
        if (bad) { add(el, "clipped-by", `${name(p).split(" ")[0]}: ${side({ l: xclip ? d2.l : 0, r: xclip ? d2.r : 0, t: yclip ? d2.t : 0, b: yclip ? d2.b : 0 })}`); reported = true; break; }
        if (xscroll) { cur.l = Math.min(Math.max(cur.l, b.l), b.r); cur.r = Math.min(Math.max(cur.r, b.l), b.r); }
        if (yscroll) { cur.t = Math.min(Math.max(cur.t, b.t), b.b); cur.b = Math.min(Math.max(cur.b, b.t), b.b); }
      }
      if (!reported) {
        const d = out(cur, { l: 0, t: 0, r: vw, b: vh });
        if (beyond(d)) add(el, "outside-viewport", side(d));
      }
    }
    // 2. text beyond its own box
    if (own.length && !fitUp(el, "elide")) {
      let l = 1e9, t = 1e9, rr = -1e9, bb = -1e9;
      for (const node of own) {
        const g = document.createRange(); g.selectNodeContents(node);
        for (const q of g.getClientRects()) { if (q.width <= 0) continue; l = Math.min(l, q.left); t = Math.min(t, q.top); rr = Math.max(rr, q.right); bb = Math.max(bb, q.bottom); }
      }
      if (l < 1e9) {
        let host = el;
        while (host !== document.body && getComputedStyle(host).display.startsWith("inline") && !host.matches("button, select, input")) host = host.parentElement;
        const hs = getComputedStyle(host);
        const pb = pad(host);
        let ref = pb;
        if (hs.textOverflow === "ellipsis" || hs.webkitLineClamp !== "none" && hs.display.includes("box")) {
          ref = { l: pb.l + parseFloat(hs.paddingLeft), t: pb.t + parseFloat(hs.paddingTop), r: pb.r - parseFloat(hs.paddingRight), b: pb.b - parseFloat(hs.paddingBottom) };
        }
        const d = out({ l, t, r: rr, b: bb }, ref);
        const clips = hs.overflowY !== "visible" || ref !== pb;
        if (!clips) { const slack = parseFloat(hs.fontSize) * 0.3; if (d.t > -slack) d.t = 0; if (d.b > -slack) d.b = 0; }  // glyphs a little taller than a tight line box: nothing is cut
        if (beyond(d)) add(el, "text-overflow", side(d));
      }
    }
    // select: the widest option; inputs: the value
    if (el.tagName === "SELECT") {
      const cs = getComputedStyle(el), c = document.createElement("canvas").getContext("2d");
      c.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
      const wide = Math.max(...[...el.options].map((o) => c.measureText(o.textContent).width));
      const room = el.clientWidth - parseFloat(cs.paddingLeft) - parseFloat(cs.paddingRight) - 18;  // the arrow takes about 18 px
      if (wide > room + TOL) add(el, "select-clipped", `widest option ${n(wide)}px, room ${n(room)}px`);
    } else if ((el.tagName === "INPUT" && /^(text|number|search|email|url|)$/.test(el.type) || el.tagName === "TEXTAREA") && el.scrollWidth > el.clientWidth + TOL && !fitUp(el, "elide")) {
      add(el, "input-clipped", `text ${el.scrollWidth}px, room ${el.clientWidth}px`);
    }
  }
  // 3. two controls, or a control and a floating box, over each other
  const modal = document.querySelector("dialog[open]");
  const stuck = (el) => { for (let e = el; e && e !== document.body; e = e.parentElement) if (getComputedStyle(e).position === "sticky") return true; return false; };
  const boxes = items.filter((i) => i.control || i.float);
  for (let i = 0; i < boxes.length; i++) for (let j = i + 1; j < boxes.length; j++) {
    const a = boxes[i], b = boxes[j];
    if (a.el.contains(b.el) || b.el.contains(a.el)) continue;
    if (!a.float && !b.float && !(a.control && b.control)) continue;
    if (a.float && b.float) continue;
    if (modal && modal.contains(a.el) !== modal.contains(b.el)) continue;  // the page behind an open window
    if (stuck(a.el) !== stuck(b.el)) continue;  // rows that scroll away under a bar that stays (the Scan button in a low window)
    const w = Math.min(a.r.right, b.r.right) - Math.max(a.r.left, b.r.left), h = Math.min(a.r.bottom, b.r.bottom) - Math.max(a.r.top, b.r.top);
    if (w > TOL && h > TOL) faults.push({ selector: name(a.el), kind: "overlap", numbers: `with ${name(b.el)}: ${n(w)} x ${n(h)}px` });
  }
  // 3b. a control covered by something that is not part of it (a modal dialog open: only what is in the dialog is tried)
  for (const it of items) {
    const { el, r } = it;
    if (!it.control || el.disabled || getComputedStyle(el).pointerEvents === "none" || (modal && !modal.contains(el))) continue;
    if (r.right < 0 || r.bottom < 0 || r.left > vw || r.top > vh) continue;
    const cl = clippers(el);
    const points = [[0.5, 0.5], [0.15, 0.3], [0.85, 0.3], [0.15, 0.7], [0.85, 0.7]];
    let bad = null;
    for (const [fx, fy] of points) {
      const x = r.left + r.width * fx, y = r.top + r.height * fy;
      if (x < 0 || y < 0 || x >= vw || y >= vh) continue;
      if (cl.some(([p]) => { const b = pad(p); return x < b.l || x > b.r || y < b.t || y > b.b; })) continue;  // scrolled out of its box there
      const hit = document.elementFromPoint(x, y);
      if (!hit || hit === el || el.contains(hit) || hit.contains(el)) continue;
      if (el.labels && [...el.labels].some((l) => l.contains(hit))) continue;
      if (hit.closest("label")?.contains(el)) continue;
      if (stuck(hit) && !stuck(el)) continue;
      bad = `at ${Math.round(x)},${Math.round(y)} lies ${name(hit)}`; break;
    }
    if (bad) add(el, "covered", bad);
  }
  // 3c. text or a control that leaves the box of its parent where the parent does not clip it (the parent's own box is what the
  // eye takes for the row): not for boxes placed absolutely, nor along an axis the parent scrolls
  for (const it of items) {
    const { el, r } = it, par = el.parentElement;
    if (!par || par === document.body || par === document.documentElement) continue;
    const cs = getComputedStyle(el), ps = getComputedStyle(par);
    if (cs.position === "absolute" || cs.position === "fixed" || ps.display === "contents" || ps.display.startsWith("inline") || fit(el, "float")) continue;
    const b = pad(par);
    const d = out({ l: r.left, t: r.top, r: r.right, b: r.bottom }, b);
    const xs = ps.overflowX !== "visible" && fit(par, "scroll-x"), ys = ps.overflowY !== "visible" && fit(par, "scroll-y");
    const dd = { l: xs ? 0 : d.l, r: xs ? 0 : d.r, t: ys ? 0 : d.t, b: ys ? 0 : d.b };
    if (beyond(dd)) add(el, "sticks-out", `of ${name(par).split(" ")[0]}: ${side(dd)}`);
  }
  // 4. the left panel of the Scan tab must fit where the design says so
  const app = document.getElementById("app"), panel = document.getElementById("controls");
  if (app?.classList.contains("tab-scan") && panel && vh >= 760 && opts.mustFit && panel.scrollHeight > panel.clientHeight + 1)
    faults.push({ selector: "aside#controls", kind: "scrolls", numbers: `content ${panel.scrollHeight}px, room ${panel.clientHeight}px` });
  return faults;
}

// The part of a picture that cannot be reached: scrolled as far as it goes, does the picture lie under the bar over it?
function underBar(spec) {
  const bar = document.querySelector(spec.bar), pic = document.querySelector(spec.picture);
  if (!bar || !pic || !bar.checkVisibility() || !pic.checkVisibility()) return null;
  const kids = [...bar.children].filter((c) => c.checkVisibility() && c.getBoundingClientRect().height > 0);
  if (!kids.length) return null;
  const bottom = Math.max(...kids.map((c) => c.getBoundingClientRect().bottom)), top = pic.getBoundingClientRect().top;
  return { bottom, top, under: Math.round((bottom - top) * 10) / 10 };
}

// ---------------------------------------------------------------- walking
const results = [], seen = [];
let checks = 0;
let sid, navigating = false, size = [0, 0];
const ev = async (expr) => {
  const r = await cdp.send("Runtime.evaluate", { expression: expr, awaitPromise: true, returnByValue: true }, sid);
  if (r.exceptionDetails) throw new Error(`${expr.slice(0, 80)}: ${r.exceptionDetails.exception?.description || r.exceptionDetails.text}`);
  return r.result.value;
};
const wait = async (cond, ms = 15000, what = cond) => {
  const end = Date.now() + ms;
  while (Date.now() < end) { if (await ev(`!!(${cond})`).catch(() => false)) return true; await sleep(150); }
  throw new Error(`timed out waiting for ${what}`);
};
const click = (sel) => ev(`(() => { const e = document.querySelector(${JSON.stringify(sel)}); if (!e) throw new Error("no such element"); e.click(); return true; })()`).catch((e) => { throw new Error(`${e.message} ${sel}`); });
const mouse = (type, x, y, extra = {}) => cdp.send("Input.dispatchMouseEvent", { type, x, y, ...extra }, sid);
const rect = (sel) => ev(`(() => { const r = document.querySelector(${JSON.stringify(sel)})?.getBoundingClientRect(); return r && [r.left, r.top, r.width, r.height]; })()`);

async function shot(state) {
  if (!shotsDir) return;
  const r = await cdp.send("Page.captureScreenshot", { format: "png" }, sid);
  writeFileSync(join(shotsDir, `${state.replace(/[^\w.-]+/g, "_")}-${size.join("x")}.png`), Buffer.from(r.data, "base64"));
}

// Measures the page now, under the name `state`.
async function check(state, opts = {}) {
  if (only && !state.includes(only)) return;
  await sleep(opts.settle ?? 250);
  checks++;
  const faults = await ev(`(${measure.toString()})(${JSON.stringify({ mustFit: true, ...opts })})`);
  for (const f of seen.splice(0)) faults.push(f);
  for (const f of faults) results.push({ state, size: size.join("x"), ...f });
  if (faults.length) await shot(state);
}

// Opens the page. The dev server now and then drops a keep-alive connection under a module being fetched and the page is left
// without its scripts: then the page is loaded again (up to three times).
async function load(path = "/") {
  for (let attempt = 1; ; attempt++) {
    navigating = true;
    await cdp.send("Page.navigate", { url: new URL(path, url).href }, sid);
    await sleep(300);
    try {
      await wait(`document.readyState === "complete" && document.querySelector("#tabs")`, 60000, "the page");
      await wait(`document.querySelector("#cut-zoom button") && document.querySelector("#sv-zoom button") && typeof window.optiscanMenu === "function"`, attempt < 3 ? 25000 : 120000, "the scripts of the page");
      break;
    } catch (e) {
      if (attempt >= 3) {
        const have = await ev(`JSON.stringify({ tabs: !!document.querySelector("#tabs"), cut: !!document.querySelector("#cut-zoom button"), scan: !!document.querySelector("#sv-zoom button"), menu: typeof window.optiscanMenu })`).catch(() => "(page gone)");
        throw new Error(`${e.message} (${have}); ${seen.map((f) => `${f.kind}: ${f.numbers}`).join("; ")}`);
      }
    }
  }
  await sleep(700);
  if (injectArg) await ev(readFileSync(injectArg, "utf8"));  // a fault planted on purpose, to see that it is found
  navigating = false;
  for (let i = seen.length - 1; i >= 0; i--) if (seen[i].kind === "request" && /connection reset|failed: net::ERR_(CONNECTION_RESET|SOCKET_NOT_CONNECTED|CONNECTION_CLOSED|EMPTY_RESPONSE)/i.test(seen[i].numbers)) seen.splice(i, 1);  // a connection lost while the page loaded is not the page's fault; a 404 (kind status) is
}
async function resize([w, h]) {
  size = [w, h];
  await cdp.send("Emulation.setDeviceMetricsOverride", { width: w, height: h, deviceScaleFactor: 1, mobile: false }, sid);
  await sleep(150);
}
const tab = async (t) => { await click(`#tabs button[data-tab=${t}]`); await sleep(500); };
const side = async (v) => { await click(`#side-tabs button[data-v=${v}]`); await sleep(250); };
const opened = async (T) => { await click("#open-scan"); await sleep(600); await check(`${T} open a scan`); await ev(`document.getElementById("open-ask").close()`); };
const settingsOpen = async (page) => { await wait(`typeof window.optiscanMenu === "function"`, 40000, "settings.js"); return ev(`window.optiscanMenu(${JSON.stringify(page)}); document.getElementById("settings").open`); };

// every section folded, measured, and unfolded again
async function folded(state) {
  const heads = await ev(`[...document.querySelectorAll("#controls > section > h2")].filter((h) => h.checkVisibility()).map((h) => h.parentElement.id)`);
  if (!heads.length) return;
  await ev(`for (const id of ${JSON.stringify(heads)}) { const s = document.getElementById(id); if (!s.classList.contains("shut")) s.firstElementChild.click(); }`);
  await check(`${state} / folded`);
  await ev(`for (const id of ${JSON.stringify(heads)}) { const s = document.getElementById(id); if (s.classList.contains("shut")) s.firstElementChild.click(); }`);
}

async function settings(prefix) {
  for (const page of ["keys", "panels", "general"]) {
    await settingsOpen(page);
    await sleep(200);
    await check(`${prefix} settings ${page}`);
    if (page === "keys") {  // a key being recorded says more in the same row
      await ev(`document.querySelector("#set-keys-body button")?.click()`);
      await check(`${prefix} settings keys recording`, { settle: 100 });
      await ev(`document.dispatchEvent(new KeyboardEvent("keydown", { code: "Escape", key: "Escape" })); document.getElementById("settings").dispatchEvent(new KeyboardEvent("keydown", { code: "Escape", key: "Escape", bubbles: true }))`);
    }
    await ev(`document.getElementById("settings").close()`);
    await sleep(100);
  }
}

// the loupe and the bar over a picture: pointer at several places, the picture scrolled to its ends
async function loupe(prefix, view, bar, picture, wheelAt) {
  const r = await rect(view);
  if (!r) return;
  const [x, y, w, h] = r;
  const spots = { topleft: [x + 30, y + 70], topright: [x + w - 30, y + 70], middle: [x + w / 2, y + h / 2], bottomleft: [x + 30, y + h - 30], bottomright: [x + w - 30, y + h - 30], top: [x + w / 2, y + 50] };
  for (const [nm, [px, py]] of Object.entries(spots)) {
    await mouse("mouseMoved", px, py);
    await sleep(120);
    await mouse("mouseMoved", px + 2, py + 2);
    await check(`${prefix} loupe ${nm}`, { settle: 150 });
  }
  await mouse("mouseMoved", 5, 5);
  // scrolled to the top of the picture: nothing of it may lie under the bar
  for (let i = 0; i < 4; i++) await mouse("mouseWheel", x + w / 2, y + h / 2, { deltaX: -3000, deltaY: -3000 });
  await sleep(300);
  const u = picture && await ev(`(${underBar.toString()})(${JSON.stringify({ bar, picture })})`);  // the Scan view's picture is its whole canvas: it keeps the first lines clear of the bar itself
  if (u && u.under > 1.5 && (!only || `${prefix} under bar`.includes(only))) results.push({ state: `${prefix} scrolled to the top`, size: size.join("x"), selector: picture, kind: "under-bar", numbers: `${u.under}px of the picture lie under the bar (bar ends ${Math.round(u.bottom)}, picture starts ${Math.round(u.top)})` });
  await check(`${prefix} scrolled to the top`, { settle: 100 });
}

// every visible slider to one end, so that the status line under the picture and the value labels are at their longest
const sliders = async (end) => {
  // the server answers 503 ("not ready") for a moment after a scan is opened: the sliders save their frame's settings, so wait for it
  for (let i = 0; i < 100 && await ev(`fetch("/api/frame/1/settings").then((r) => r.status === 503)`).catch(() => false); i++) await sleep(200);
  await sliderSet(end);
};
const sliderSet = (end) => ev(`for (const r of document.querySelectorAll("input[type=range]")) if (r.checkVisibility()) { r.value = r.${end}; r.dispatchEvent(new Event("input", { bubbles: true })); r.dispatchEvent(new Event("change", { bubbles: true })); }`);
// the full-size frames of the open scan: the loupe and the bar at every zoom, the frame on its side
async function cutZooms(T) {
  for (const z of ["width", "whole", "1", "2"]) {
    await click(`#cut-zoom button[data-v="${z}"]`);
    await sleep(600);
    await loupe(`${T} cut table ${z}`, "#cut-view", "#cut-view-bar", "#cut-stage");
  }
  await click("#turn-right"); await sleep(1500);
  for (const z of ["width", "2"]) {
    await click(`#cut-zoom button[data-v="${z}"]`); await sleep(600);
    await check(`${T} cut table, frame on its side ${z}`);
    await loupe(`${T} cut table, frame on its side, ${z}`, "#cut-view", "#cut-view-bar", "#cut-stage");
  }
  await click("#turn-left"); await sleep(1500);
}
// long texts where the program writes a line of its own: the card and the activity line of the Scan view, the folder lines
async function longTexts(T) {
  await tab("scan");
  await ev(`(() => {
    const long = "Something went wrong with a very long explanation that goes on and on: " + "the scanner said a thing that has no spaces in it ".repeat(3) + "/Users/someone/Documents/OptiScan/20261212-120000/a-very-long-folder-name-that-has-no-break/pass.raw";
    const set = (id, t) => { const e = document.getElementById(id); if (e) { e.hidden = false; e.textContent = t; } };
    set("sc-msg", long); set("sc-activity", long); set("sc-progress", long);
    const w = document.querySelector("#sc-where span"); if (w) w.textContent = long;
    set("set-folder", long);
  })()`);
  await check(`${T} scan, long texts`);
  await settingsOpen("general");
  await check(`${T} settings general, long folder`);
  await ev(`document.getElementById("settings").close()`);
}

async function walk(phase) {
  for (const sz of SIZES) {
    await resize(sz);
    await load();
    const T = `[${phase}]`;
    if (phase === "disconnected") {
      await tab("scan");
      await check(`${T} scan`);
      await folded(`${T} scan`);
      await opened(T);
      await side("calibration");
      await check(`${T} scan / calibration`);
      await side("scanner");
      await settings(T);
      await tab("cut"); await check(`${T} cut table`); await folded(`${T} cut table`);
      await cutZooms(T);
      await tab("edit"); await check(`${T} edit`, { settle: 800 }); await folded(`${T} edit`);
      for (const end of ["min", "max"]) { await sliders(end); await check(`${T} edit, sliders at ${end}`, { settle: 500 }); }
      await tab("export"); await check(`${T} export`);
      await ev(`document.getElementById("ex-add").click()`);
      await check(`${T} export / format added`);
      await ev(`document.querySelector("#ex-targets .ex-target:last-child .ex-x, #ex-targets .ex-target:last-child button[title*=emove]")?.click()`);
      await ev(`(() => { const d = document.getElementById("ex-ask"); document.getElementById("ex-ask-text").textContent = "36 frames of 20261212-120000 as TIFF ProPhoto, Instagram, DNG. The answer is kept for this film."; document.getElementById("ex-ask-path-row").hidden = false; const e = document.getElementById("ex-ask-error"); e.hidden = false; e.textContent = "The export folder is not there: /Users/someone/Pictures/a-very-long-folder-name-that-has-no-break. Choose another."; d.showModal(); })()`);
      await check(`${T} export / where to`);
      await ev(`document.getElementById("ex-ask").close()`);
      await longTexts(T);
    } else {  // connected: the preview's frames are in the table, a scan is open
      await tab("scan");
      await check(`${T} scan`);
      await folded(`${T} scan`);
      await loupe(`${T} scan view`, "#scan-view", "#sv-bar", null);
      await opened(T); await side("calibration"); await check(`${T} scan / calibration`); await side("scanner");
      await tab("cut");
      await check(`${T} cut table`);
      await folded(`${T} cut table`);
      await cutZooms(T);
      await tab("edit");
      await check(`${T} edit`, { settle: 800 });
      for (const end of ["min", "max"]) { await sliders(end); await check(`${T} edit, sliders at ${end}`, { settle: 500 }); }
      await folded(`${T} edit`);
      for (const [id, nm] of [["#layout button[data-v=ring]", "ring"], ["#layout button[data-v=tiles]", "tiles"], ["#layout button[data-v=large]", "large"]]) { await click(id); await check(`${T} edit ${nm}`, { settle: 600 }); }
      await ev(`document.querySelector("#curves-box summary")?.click()`);
      await check(`${T} edit curves open`);
      await ev(`document.querySelector("#curves-box summary")?.click()`);
      await tab("export");
      await check(`${T} export`, { settle: 500 });
      await ev(`document.getElementById("ex-add").click()`);
      await check(`${T} export / format added`);
      await tab("scan");
      await settings(T);
    }
  }
}

// the simulated pass: Connect, Preview, then a pass in which Stop shows
async function connect() {
  await resize(SIZES[0]);
  await load();
  await tab("scan");
  await wait(`!document.getElementById("sc-connect").disabled`, 30000, "the Connect button");
  for (let i = 0; i < 4; i++) {  // the page's scripts may still be binding the button
    await click("#sc-connect");
    await sleep(2500);
    if (await ev(`fetch("/api/scanner").then((r) => r.json()).then((d) => d.connected || !!d.busy)`)) break;
  }
  await wait(`document.getElementById("sc-connect").classList.contains("ready") && !document.getElementById("sc-preview").disabled`, 90000, "Connect to finish");
  await click("#sc-preview");
  await wait(`document.querySelectorAll("#sc-frame-list .frame-row input.exp:not([disabled])").length > 0`, 120000, "the preview's frames");
  await wait(`!document.getElementById("sc-preview").disabled`, 90000, "Preview to finish");
}
async function running() {
  const T = "[pass running]";
  for (const sz of SIZES) {
    await resize(sz);
    await load();
    await tab("scan");
    await click("#sc-frames-go");
    try { await wait(`document.getElementById("sc-frames-go").textContent === "Stop"`, 20000, "Stop"); }  // the button that began the pass ends it
    catch { results.push({ state: T, size: size.join("x"), selector: "#sc-frames-go", kind: "harness", numbers: "no pass started: Stop never showed" }); continue; }
    await check(`${T} scan`, { settle: 400 });
    await check(`${T} scan (again)`, { settle: 600 });
    await tab("cut"); await check(`${T} cut table`);
    await tab("scan");
    await click("#sc-frames-go");  // Stop: the pass is cancelled, the holder comes home and stays inside
    await wait(`document.getElementById("sc-frames-go").textContent !== "Stop"`, 60000, "the pass to stop").catch(() => {});
    await sleep(800);
    await check(`${T} after Stop`);
    // Connect again for the next size, when the scanner says it is out
    if (await ev(`!document.getElementById("sc-connect").disabled`)) {
      await click("#sc-connect").catch(() => {});
      await wait(`!document.getElementById("sc-preview").disabled`, 60000, "Connect").catch(() => {});
    }
  }
}

// ---------------------------------------------------------------- main
try {
  const ws = new WebSocket(await browserSocket());
  await new Promise((ok, bad) => { ws.onopen = ok; ws.onerror = () => bad(new Error("DevTools socket")); });
  cdp = new Cdp(ws);
  const { targetId } = await cdp.send("Target.createTarget", { url: "about:blank" });
  sid = (await cdp.send("Target.attachToTarget", { targetId, flatten: true })).sessionId;
  for (const d of ["Page", "Runtime", "Network", "Log"]) await cdp.send(`${d}.enable`, {}, sid);
  cdp.on.push((m) => {
    if (m.sessionId !== sid) return;
    if (m.method === "Runtime.exceptionThrown" && !/Failed to fetch/.test(m.params.exceptionDetails.exception?.description || "")) seen.push({ selector: "(page)", kind: "console", numbers: m.params.exceptionDetails.exception?.description?.split("\n")[0] || m.params.exceptionDetails.text });
    else if (m.method === "Runtime.consoleAPICalled" && m.params.type === "error" && !/Failed to load resource: net::ERR_(CONNECTION|SOCKET|EMPTY)/.test(m.params.args.map((a) => a.value ?? a.description).join(" "))) seen.push({ selector: "(page)", kind: "console", numbers: m.params.args.map((a) => a.value ?? a.description).join(" ").slice(0, 200) });
    else if (m.method === "Network.loadingFailed" && !m.params.canceled && !navigating && !/ERR_(CONNECTION_RESET|SOCKET_NOT_CONNECTED|CONNECTION_CLOSED|EMPTY_RESPONSE)/.test(m.params.errorText)) seen.push({ selector: "(network)", kind: "request", numbers: `failed: ${m.params.errorText} ${m.params.requestId}` });  // the errors of a reused keep-alive connection are left out: the dev server closes an idle keep-alive connection as Chrome reuses it, not the page
    else if (m.method === "Network.responseReceived" && m.params.response.status >= 400 && !/\/api\/(scans\/folder|frame\/\d+\/detail|raw\/crop\.jpg\?source=live)/.test(m.params.response.url)) seen.push({ selector: "(network)", kind: "status", numbers: `${m.params.response.status} ${m.params.response.url.replace(url, "/")}` });
  });
  await cdp.send("Network.setCacheDisabled", { cacheDisabled: true }, sid);
  const phases = (phasesArg || "disconnected,connected,running").split(",");
  if (phases.includes("disconnected")) await walk("disconnected");
  if (phases.some((p) => p !== "disconnected")) await connect();
  if (phases.includes("connected")) await walk("connected");
  if (phases.includes("running") && !quick) await running();
} catch (e) {
  console.error(`harness failed: ${e.message}`);
  for (const f of seen) console.error(`  page: ${f.kind} ${f.numbers}`);
  if (!asJson) { for (const r of results) console.log(`${r.state} | ${r.size} | ${r.selector} | ${r.kind} | ${r.numbers}`); }
  await closeChrome();
  process.exit(2);
}
await closeChrome();
// the same fault in the same place in every state of a size is told once, with the number of states
const merged = new Map();
for (const r of results) {
  const key = `${r.size}|${r.selector}|${r.kind}|${r.numbers}`;
  const m = merged.get(key);
  if (m) m.states.push(r.state); else merged.set(key, { ...r, states: [r.state] });
}
const list = [...merged.values()];
if (asJson) console.log(JSON.stringify(list.map(({ states, ...r }) => ({ ...r, state: states[0], states })), null, 1));
else {
  for (const r of list) console.log(`${r.states[0]}${r.states.length > 1 ? ` (+${r.states.length - 1} more states)` : ""} | ${r.size} | ${r.selector} | ${r.kind} | ${r.numbers}`);
  console.log(list.length ? `${list.length} faults in ${checks} checks` : `no faults in ${checks} checks`);
}
process.exit(list.length ? 1 : 0);
