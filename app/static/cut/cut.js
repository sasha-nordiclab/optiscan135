// Cutting the frames by hand on the cut table: the boxes over the pass can always be moved, and each change is kept. Its only contact with main.js
// is the DOM (#strip-box, the .win boxes it draws, which this hides while editing) and the server: /api/cut (windows in
// the units of frames.find_windows: first line, line after the last, first pixel, pixel after the last), /api/scan
// (the size of the strip picture). Away from the cut table nothing here touches the strip.
//
// In the strip: drag a box by its body to move it (along and across the pass), drag its top or bottom edge to resize it
// along the pass and its left or right edge to resize it across; a small x or the Delete key removes the selected box;
// dragging on an empty part adds a box (along the pass as dragged, across as the other boxes have it). Split cuts the
// selected box in two at its middle along the pass, Merge with next joins it with the next box along the pass.
//
// Without crop (the whole frames, what a scan begins with) and Auto crop are for all frames or the chosen one (#cut-for); the one in force is lit.
import { pref, setPref } from "../shared/prefs.js";
import { clamp } from "../edit/ring.js";
const $ = (id) => document.getElementById(id);
const HIT = 9;  // px either side of a box edge that grab it
const CLICK = 4;  // px a pointer may wander and still be a click
let cut = null, strip = null, boxes = [], selected = -1, layer = null, drag = null, starting = false;

const minAlong = () => Math.max(1, Math.floor(cut.dpi / 10));
const minAcross = () => 100 * Math.max(1, Math.round(cut.pixels / 5184));
const numbers = () => { const order = boxes.map((b, i) => i).sort((a, b) => boxes[a].x0 - boxes[b].x0); return boxes.map((b, i) => order.indexOf(i) + 1); };  // frame number of each box

// pass units <-> fractions of the strip picture (y: lines, x: sensor pixels, turned over where the server says so)
const toFrac = (b) => {
  const sw = cut.strip_width, left = b.y0 / cut.kp / sw, right = b.y1 / cut.kp / sw;
  return { top: b.x0 / cut.kl / strip.height, h: (b.x1 - b.x0) / cut.kl / strip.height, left: cut.flipped ? 1 - right : left, w: right - left };
};

function problems() {
  const bad = new Set();
  boxes.forEach((b, i) => {
    if (b.x1 - b.x0 < minAlong() || b.y1 - b.y0 < minAcross()) bad.add(i);
    boxes.forEach((o, j) => { if (j !== i && o.x0 < b.x1 && b.x0 < o.x1) bad.add(i); });
  });
  return bad;
}

// The number on the film of the n-th box, as the row of frames and the large view have it; while the boxes are not the
// frames of the page (one just added or taken away) their count.
const sameAsPage = () => boxes.length === document.querySelectorAll("#strip-box .win").length;
const onFilm = (n) => (sameAsPage() ? window.optiscanLabel?.(n) ?? n : n);
// The trim shown is the choice kept from before. On frames nobody has cut (uncut) nothing has taken it off, and the
// note says so, never over another word there.
function remind() {
  const note = $("cut-note"), trim = +$("cut-trim").value;
  if (note.textContent && !note.textContent.startsWith("Trim ")) return;
  note.textContent = uncut && trim ? `Trim ${trim} % is remembered, but new frames come untrimmed: Auto crop applies it.` : "";
}
function draw() {
  if (!layer) return;
  layer.replaceChildren();
  const bad = problems(), number = numbers();
  boxes.forEach((b, i) => {
    const f = toFrac(b), el = document.createElement("div");
    el.className = `cut-box${i === selected ? " on" : ""}${bad.has(i) ? " bad" : ""}`;
    el.dataset.i = i;
    Object.assign(el.style, { left: `${100 * f.left}%`, top: `${100 * f.top}%`, width: `${100 * f.w}%`, height: `${100 * f.h}%` });
    el.innerHTML = `<span>${onFilm(number[i])}</span>`;
    if (i === selected) {
      for (const at of ["tl", "t", "tr", "r", "br", "b", "bl", "l"]) el.insertAdjacentHTML("beforeend", `<i class="cut-grip ${at}"></i>`);
      const x = document.createElement("button");
      x.className = "cut-x"; x.textContent = "×"; x.title = "Remove this frame (or press Delete)";
      x.onpointerdown = (e) => { e.stopPropagation(); remove(i); };
      el.append(x);
    }
    layer.append(el);
  });
  // what the program found (the server's found_windows: "Strip holder · 6 frames"), while the boxes are its own
  const found = cut.found && !cut.custom && !edited ? cut.found.label : "";
  const all = found || `${boxes.length} frame${boxes.length === 1 ? "" : "s"}`, ways = {};
  for (const b of boxes) ways[WAYS[b.how]] = (ways[WAYS[b.how]] || 0) + 1;
  const kinds = Object.entries(ways);
  $("cut-count").textContent = !boxes.length ? "No frames yet: drag over the film to make one" : kinds.length === 1 ? `${all}, ${kinds[0][0]}` : `${all}: ${kinds.map(([way, n]) => `${n} ${way}`).join(", ")}`;
  $("cut-count").title = found && cut.found.notes?.length ? cut.found.notes.join("; ") : "";
  const asked = one() ? boxes.filter((_, i) => i === selected) : boxes;
  for (const [id, way] of [["cut-reset", "whole"], ["cut-auto", "auto"]]) {
    $(id).disabled = !asked.length && one();
    $(id).classList.toggle("on", asked.length > 0 && asked.every((b) => b.how === way));
  }
  const b = boxes[selected];  // lines along the pass, sensor pixels across
  $("cut-chosen").textContent = b ? `Frame ${onFilm(number[selected])}: ${b.x1 - b.x0} × ${b.y1 - b.y0} pixels` : "None: click a box in the pass";
  $("cut-remove").disabled = !b;
  $("cut-back").hidden = !removed;  // a button of its own: the page chooses another frame once it is cut, and Remove must not change its meaning under the hand
  $("cut-split").disabled = !b || b.x1 - b.x0 < 2 * minAlong();
  $("cut-merge").disabled = !b || next(selected) < 0;
  if (bad.size) $("cut-note").textContent = "Red boxes overlap another or are too small: not cut yet.";
  else {
    if ($("cut-note").textContent.startsWith("Red boxes")) $("cut-note").textContent = "";
    remind();  // also after a click on empty film, which makes a box too small for a moment
  }
}

const WAYS = { whole: "without crop", auto: "Auto crop", hand: "set by hand" };  // what openscan.py _ways says of a frame
// the box that follows box i along the pass (-1: none)
function next(i) {
  const after = boxes.map((b, j) => j).filter((j) => boxes[j].x0 > boxes[i].x0).sort((a, b) => boxes[a].x0 - boxes[b].x0);
  return after.length ? after[0] : -1;
}
// Box i in two at its middle along the pass: the first half keeps its frame's settings, the second is a new frame.
function split(i) {
  const b = boxes[i], middle = Math.round((b.x0 + b.x1) / 2);
  if (b.x1 - b.x0 < 2 * minAlong()) return;
  boxes.splice(i + 1, 0, { ...b, x0: middle, from: null, how: "hand" });
  Object.assign(b, { x1: middle, how: "hand" });
  selected = i;
  draw();
  commit();
}
// Box i and the next along the pass into one box over both (and what lies between): it keeps box i's settings.
function merge(i) {
  const j = next(i);
  if (j < 0) return;
  const a = boxes[i], o = boxes[j];
  Object.assign(a, { x0: Math.min(a.x0, o.x0), x1: Math.max(a.x1, o.x1), y0: Math.min(a.y0, o.y0), y1: Math.max(a.y1, o.y1), how: "hand" });
  boxes.splice(j, 1);
  selected = boxes.indexOf(a);
  draw();
  commit();
}

// One step back for a frame removed: its box where it was. The server knows the frame by its place and gives it its
// corrections and dust marks again (Scan.put_cut, dust.Marks.rehome). Any other change of the boxes ends it.
function remove(i) {
  const [gone] = boxes.splice(i, 1);
  selected = -1;
  commit();
  removed = gone;
  draw();
}
function putBack() {
  if (!removed) return;
  selected = boxes.push(removed) - 1;
  commit();
  draw();
}

// what a point (in px of the strip box) grabs: {i, zone} with zone one of "move", "top", "bottom", "left", "right", a corner
// ("top-left"…), or null. An edge grabs from HIT px either side of it; the chosen box is asked first, so that the
// neighbour's edge a few px away does not take the grab.
function pick(px, py, r) {
  const order = boxes.map((b, i) => i).sort((a, b) => (b === selected) - (a === selected));
  let inside = null;
  for (const i of order) {
    const f = toFrac(boxes[i]);
    const l = f.left * r.width, t = f.top * r.height, w = f.w * r.width, h = f.h * r.height;
    if (px < l - HIT || px > l + w + HIT || py < t - HIT || py > t + h + HIT) continue;
    const gx = Math.min(HIT, w / 4), gy = Math.min(HIT, h / 4);
    const zone = [py < t + gy ? "top" : py > t + h - gy ? "bottom" : "", px < l + gx ? "left" : px > l + w - gx ? "right" : ""].filter(Boolean).join("-");
    const within = px >= l && px <= l + w && py >= t && py <= t + h;
    if (zone && (i === selected || !inside)) return { i, zone };
    if (within && !inside) inside = { i, zone: "move" };
  }
  return inside;
}
const CURSORS = { move: "move", top: "ns-resize", bottom: "ns-resize", left: "ew-resize", right: "ew-resize" };
const cursorOf = (zone) => (zone && !zone.includes("-") ? CURSORS[zone] : zone ? (zone === "top-left" || zone === "bottom-right" ? "nwse-resize" : "nesw-resize") : "crosshair");

const toLines = (py, r) => (py / r.height) * strip.height * cut.kl;
const toPixels = (px, r) => {
  const sw = cut.strip_width, s = (px / r.width) * sw;
  return (cut.flipped ? sw - s : s) * cut.kp;
};

function down(e) {
  if (e.button !== 0) return;
  const r = layer.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
  const hit = pick(px, py, r);
  layer.setPointerCapture(e.pointerId);
  if (hit) {
    selected = hit.i;
    drag = { kind: hit.zone, i: hit.i, line: toLines(py, r), pix: toPixels(px, r), start: { ...boxes[hit.i] }, x: e.clientX, y: e.clientY, moved: false };
  } else {
    const across = boxes.length ? [boxes[0].y0, boxes[0].y1] : [Math.round(942 * cut.pixels / 5184), Math.round(4432 * cut.pixels / 5184)];
    const line = Math.round(toLines(py, r));
    boxes.push({ x0: line, x1: line + 1, y0: across[0], y1: across[1], from: null, how: "hand" });
    selected = boxes.length - 1;
    drag = { kind: "new", i: selected, line, start: { ...boxes[selected] }, x: e.clientX, y: e.clientY, moved: true };
  }
  draw();
}

function move(e) {
  const r = layer.getBoundingClientRect(), px = e.clientX - r.left, py = e.clientY - r.top;
  if (!drag) {
    const hit = pick(px, py, r);
    layer.style.cursor = cursorOf(hit?.zone);
    return;
  }
  if (!drag.moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < CLICK) return;  // still a click: the box stays where it is
  drag.moved = true;
  const b = boxes[drag.i], s = drag.start, line = toLines(py, r), dl = line - drag.line;
  b.how = "hand";
  if (drag.kind === "new") {
    b.x0 = Math.round(clamp(Math.min(drag.line, line), 0, cut.lines)); b.x1 = Math.round(clamp(Math.max(drag.line, line), 0, cut.lines));
  } else {
    const dp = toPixels(px, r) - drag.pix;
    const z = drag.kind;
    if (z === "move") {
      const dx = clamp(dl, -s.x0, cut.lines - s.x1), dy = clamp(dp, -s.y0, cut.pixels - s.y1);
      Object.assign(b, { x0: Math.round(s.x0 + dx), x1: Math.round(s.x1 + dx), y0: Math.round(s.y0 + dy), y1: Math.round(s.y1 + dy) });
    } else {
      if (z.includes("top")) b.x0 = Math.round(clamp(s.x0 + dl, 0, s.x1 - minAlong()));
      if (z.includes("bottom")) b.x1 = Math.round(clamp(s.x1 + dl, s.x0 + minAlong(), cut.lines));
      // dp is in pixels of the pass already; a screen edge is the pass edge it shows (the left one is y1 when the pass is turned over)
      const low = (z.includes("left") && !cut.flipped) || (z.includes("right") && cut.flipped), high = (z.includes("right") && !cut.flipped) || (z.includes("left") && cut.flipped);
      if (low) b.y0 = Math.round(clamp(s.y0 + dp, 0, s.y1 - minAcross()));
      if (high) b.y1 = Math.round(clamp(s.y1 + dp, s.y0 + minAcross(), cut.pixels));
    }
  }
  draw();
}

function up() {
  if (!drag) return;
  const d = drag;
  drag = null;
  if (d.kind === "new" && boxes[d.i].x1 - boxes[d.i].x0 < minAlong()) { boxes.splice(d.i, 1); selected = -1; draw(); return; }  // a click on nothing
  draw();
  choose(numbers()[d.i]);  // this frame is the chosen one, in the view on the right and for the turning
  if (d.moved) commit();
}
// The frame the rest of the page works on: main.js chooses it at a click on its box of the pass (hidden while this layer is up).
function choose(n) { if (sameAsPage()) document.querySelector(`#strip-box .win[data-n="${n}"]`)?.click(); }

function key(e) {
  if (!layer || /^(INPUT|SELECT|TEXTAREA)$/.test(document.activeElement?.tagName || "")) return;
  if (document.querySelector("dialog[open]")) return;  // the key is the dialog's: a shortcut recorded in the settings, a button in it
  if ((e.key === "Delete" || e.key === "Backspace") && selected >= 0) { e.preventDefault(); remove(selected); }
  if ((e.metaKey || e.ctrlKey) && (e.key.toLowerCase() === "z" || (e.code === "KeyZ" && !/^[a-z]$/i.test(e.key))) && removed) {  // the key in its place on a layout of other letters, as in dust.html
    e.preventDefault(); putBack(); }
}

// The boxes are kept as they are changed: each change is sent when the hand lets go, the server cuts the frames again
// behind (seconds), and the thumbnails and the view on the right follow, each frame as soon as the server has made
// it (the moved one first), the pictures of before staying on the screen until then. A change made meanwhile is sent
// at once and takes the place of the one being cut (the server gives that one up); only the last one is sent.
// After a change that numbers the frames anew (one more, one less, two that changed places) main.js makes the row of
// frames below again (inPlace); from before such a change is sent until then it takes no correction (leaveNumbers).
let scope = "all";  // what the crop buttons are for: "all" frames or the chosen "one"
const one = () => scope === "one";
let pending = false, sending = false, queue = [], auto = null, removed = null;  // queue: the frames a button was pressed for one by one, sent in that order after a change by hand; removed: the frame just taken out, for one step back (putBack)
const waits = () => !!pending || queue.length > 0, sides = (b) => [b.x0, b.x1, b.y0, b.y1].join();
let uncut = false;  // no trim on these frames, nobody has cut them (start)
const POLL = 150;  // ms between two looks at the scan being cut (the answer is small)
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const scanNow = async () => { try { return await (await fetch("/api/scan")).json(); } catch (e) { return {}; } };
// Until the scan is ready (true), a newer change waits to be sent (false), or the scan could not be opened ({failed:
// why}: it will not get ready any more). `each(scan)`: at every look.
const untilReady = async (each) => {
  for (;;) {
    const scan = await scanNow();
    each?.(scan);
    if (scan.ready === true) return true;
    if (waits()) return false;
    if (scan.error) return { failed: scan.error };
    await wait(POLL);
  }
};
// A change sent to the server; while it cannot take one yet (503: the scan is only just being opened) asked again.
const post = async (url, body) => {
  for (;;) {
    const res = await fetch(`${url}?scan=${encodeURIComponent(scanName)}`, { method: "POST", body: JSON.stringify(body) });  // refused when another scan is open by now
    if (res.status !== 503) return res;
    await wait(POLL);
  }
};
const STAGES = { "finding the frames": "finding the frames", "streaks of the sensor": "reading the pass", statistics: "measuring the film", "the strip": "nearly done", "measuring the frames": "nearly done" };
const AUTO_KEY = "cut_auto";  // in prefs.js: the scan and the windows of the last Auto crop: a cut equal to them was not made by hand
let scanName = "";
const ONE_WORDS = { "cut-auto": "Auto crop of the chosen frame alone. The other frames stay", "cut-reset": "The chosen frame whole, nothing cut off. The other frames stay" };
function words() {
  for (const [id, text] of Object.entries(ONE_WORDS)) { const b = $(id); b.dataset.strip ??= b.getAttribute("title") ?? b.dataset.tip; b.title = one() ? text : b.dataset.strip; }
}
const autoMark = (windows) => `${scanName}|${JSON.stringify(windows)}`;
// The answer for all frames. A box moved by hand meanwhile stays, as long as the frames have the numbers they had; when one that was
// taken out has come back, nobody can tell whose the box is, and it goes. `asked`: the boxes and their sides when it was asked for.
function takeAll(windows, how, asked) {
  const known = waits() && windows.length === asked.size && [...asked].every(([b, was]) => {
    const [x0, x1] = was.split(",").map(Number), w = b.from && windows[b.from - 1];
    return w && w[0] < x1 && x0 < w[1];
  });
  if (known) {
    for (const [b, was] of asked) if (sides(b) === was) { const w = windows[b.from - 1]; Object.assign(b, { x0: w[0], x1: w[1], y0: w[2], y1: w[3], how: how[b.from - 1] });
      for (const q of queue) if (q.box === b && q.was === was) q.was = sides(b); }  // a button pressed for this frame meanwhile holds
    if (pending !== true) edited = false;
    draw();
    return;
  }
  if (pending === true) pending = false;
  if (!pending) { edited = false; setBoxes(windows, how); }
}
let edited = false;  // the boxes were changed by hand since the table opened: no longer what the program found
function commit() { removed = null; $("cut-back").hidden = true; pending = true; edited = true; send(); }
// The server moves the corrections with the frames when these get other numbers. main.js knows the frames by their old
// numbers until it has read them again: a turn made meanwhile would be written over another frame's corrections. So what
// it has is saved under the old numbers first, and then it takes no more ("optiscan:opening") until inPlace.
let renumbered = false;
async function leaveNumbers() {
  if (renumbered) return;
  renumbered = true;
  window.dispatchEvent(new Event("optiscan:opening"));
  await window.optiscanSave?.(true);
}
window.addEventListener("optiscan:opened", () => { renumbered = false; });  // main.js reads the frames anew, whoever asked for it: the next change begins from there
async function send() {
  if (sending) return;
  sending = true;
  let count = null, summary = "";
  try {
    while (waits()) {
      if (pending === true && problems().size) { pending = false; queue = []; break; }
      let job = pending;
      pending = false;
      if (!job) {
        const { box, was, ...ask } = queue.shift();
        if (!boxes.includes(box)) summary = "The frames were found anew meanwhile: press again for one of them.";
        if (!boxes.includes(box) || !box.from || sides(box) !== was) continue;  // taken out or moved by hand since: that holds
        job = { ...ask, frame: box.from };
      }
      const asked = new Map(boxes.map((b) => [b, sides(b)]));  // a box moved by hand while the server works stays as the hand left it, the others take the answer
      $("cut-note").textContent = "Cutting the frames…";
      let res, data;
      if (job === true) {
        const order = boxes.map((b, i) => i).sort((a, b) => boxes[a].x0 - boxes[b].x0).map((i) => boxes[i]);
        count ??= document.querySelectorAll("#strip-box .win").length;
        if (order.length !== count || order.some((b, i) => b.from !== i + 1)) await leaveNumbers();
        res = await post("/api/cut", { windows: order.map((b) => [b.x0, b.x1, b.y0, b.y1]), origin: order.map((b) => b.from) });
        data = await res.json();
        if (res.ok) {
          for (const b of [...boxes, removed]) if (b?.from && !order.includes(b)) b.from = null;  // the server has let that frame go; until it does, a frame put back is the one it was
          order.forEach((b, i) => (b.from = i + 1));
          summary = "";
        }
      } else if (job.frame) {
        count ??= document.querySelectorAll("#strip-box .win").length;
        res = await post(job.whole ? "/api/cut/reset" : "/api/cut/auto", job);
        data = await res.json();
        if (res.ok) {
          const b = boxes.find((o) => o.from === job.frame), w = data.windows?.[job.frame - 1];
          if (b && w && asked.get(b) === sides(b)) {
            Object.assign(b, { x0: w[0], x1: w[1], y0: w[2], y1: w[3], how: job.whole ? "whole" : "auto" });
            for (const q of queue) if (q.box === b) q.was = sides(b);  // pressed again for the same frame
            if (!pending) removed = null;
            draw();
          }
          const name = `Frame ${window.optiscanLabel?.(job.frame) ?? job.frame}`;
          summary = job.whole ? `${name}: whole.` : `${name}: cropped to its picture${data.trim ? `, ${data.trim} % trimmed off every side` : ""}.${data.sure ? "" : " Too dark at an edge to see where the picture ends: look at it."}`;
        }
      } else if (job.whole) {  // all frames, as they were found
        count ??= document.querySelectorAll("#strip-box .win").length;
        await leaveNumbers();
        $("cut-note").textContent = "Finding the frames…";
        res = await post("/api/cut/reset", {});
        data = await res.json();
        if (res.ok) {
          let found;
          while ((found = await untilReady()) === false) await wait(POLL);
          if (found.failed) { queue = []; pending = false; $("cut-note").textContent = `The scan could not be opened again: ${found.failed}`; return; }
          cut = await fetch("/api/cut").then((r) => r.json());
          auto = null;
          summary = "";
          takeAll(cut.windows, cut.how || [], asked);
        }
      } else {
        res = await post("/api/cut/auto", { trim: job.trim });
        data = await res.json();
        if (res.ok) {
          auto = data;
          // the frames are as Auto crop left them, unless a change by hand waits to be sent; the server calls every kept
          // cut the person's, so the page remembers which windows Auto crop made
          count ??= document.querySelectorAll("#strip-box .win").length;
          takeAll(data.windows, data.windows.map(() => "auto"), asked);
          if (!pending && cut) { cut.custom = false; setPref(AUTO_KEY, autoMark(data.windows)); }
          const moved = data.found.map((f, i) => [i + 1, Math.max(f[0], f[1])]).filter(([, most]) => most > (30 * cut.dpi) / 3600).map(([n]) => window.optiscanLabel?.(n) ?? n);
          summary = (moved.length ? `Clear film cut off in frame ${moved.join(", ")}.` : "No frame lay off its window.") + (data.trim ? ` ${data.trim} % trimmed off every side.` : "")
            + (data.unsure.length ? ` Frame ${data.unsure.map((n) => window.optiscanLabel?.(n) ?? n).join(", ")}: no picture told from clear film, left whole.` : "");
        }
      }
      if (!res.ok) {
        queue = [];
        if (!pending) await fetch("/api/cut").then((r) => r.json()).then((c) => { if (c.windows && !pending) setBoxes(c.windows, c.how); }).catch(() => {});  // the boxes as the server has them: else every later change is refused too
        $("cut-note").textContent = data.error || "Could not cut";
        return;
      }
      if ("custom" in data && cut) { cut.custom = data.custom; if (!pending) edited = false; }  // whether any frame is still cut by hand
      uncut = !!job.whole && !job.frame;  // found anew: nothing is trimmed off
      if (!renumbered) window.optiscanStale = true;  // else inPlace follows, and until then no other window reads the frames (tabs.js)
    }
    if (count === null) return;
    const same = boxes.length === count && !renumbered, v = Date.now(), shown = new Set();
    // cutview.js shows the chosen frame as it is cut now, as soon as the server has made it; so does the row of frames
    if (same) window.dispatchEvent(new Event("optiscan:cut"));
    const whole = await untilReady((scan) => {
      const stage = scan.progress?.stage || "";
      if (!scan.ready) $("cut-note").textContent = `Cutting the frames… ${STAGES[stage] ?? (stage.startsWith("preview of frame") ? "reading the pass" : "")}`;
      if (!same || waits()) return;
      for (const f of (scan.ready ? scan.frames : scan.made) || []) {
        if (shown.has(f.number)) continue;
        shown.add(f.number);
        const img = document.querySelector(`#filmstrip .card[data-n="${f.number}"] img`);
        if (img) img.src = img.src.replace(/\?v=\d+/, `?v=${v}`);
      }
    });
    if (!whole || waits()) return;  // changed again meanwhile: that change is sent now (finally)
    if (whole.failed) { $("cut-note").textContent = `The scan could not be opened again: ${whole.failed}`; return; }
    if (!same) inPlace();
    $("cut-note").textContent = summary;
    if (!summary) remind();
  } finally {
    sending = false;
    if (waits()) send();
    else if (renumbered) inPlace();  // refused, or not opened again: the page must not wait for it for ever
  }
}
// The page takes the frames as they are cut now (another count of them) without loading anew: main.js makes the row of
// frames and the boxes of the pass again and shows the frame chosen here.
function inPlace() {
  window.optiscanStale = null;
  renumbered = false;
  const n = selected >= 0 ? numbers()[selected] : Math.min(+(document.querySelector("#strip-box .win.on")?.dataset.n || 1), Math.max(1, boxes.length));
  window.dispatchEvent(new CustomEvent("optiscan:opened", { detail: { frame: n } }));
}
function setBoxes(windows, how = []) {
  boxes = windows.map(([x0, x1, y0, y1], i) => ({ x0, x1, y0, y1, from: i + 1, how: how[i] ?? "hand" }));
  removed = null;  // found or cut anew: the place it had is no longer its place
  if (selected >= boxes.length) selected = -1;
  draw();
}

// The layer is up whenever the cut table is shown and the scan is ready.
async function start() {
  if (layer || starting) return;
  starting = true;
  try {
    let c, scan;
    try {
      [c, scan] = await Promise.all([fetch("/api/cut").then((r) => r.json()), fetch("/api/scan").then((r) => r.json())]);
    } catch { setTimeout(watch, 1000); return; }
    if (c.error || !scan.strip || !scan.ready) { setTimeout(watch, 1000); return; }
    // Cut left and shown again with nothing changed meanwhile: what was removed can still be put back.
    const still = (scan.name || "") === scanName && !pending && !sending && JSON.stringify(c.windows) === JSON.stringify(boxes.map(({ x0, x1, y0, y1 }) => [x0, x1, y0, y1])) ? removed : null;
    if ((scan.name || "") !== scanName) { auto = null; edited = false; $("cut-note").textContent = ""; scope = "all"; forWhom(); }  // another scan opened in place: nothing of the last one's Auto crop, hand work or note
    cut = c; strip = scan.strip; scanName = scan.name || "";
    // c.custom as the server has it: an Auto crop is a kept cut too. The cut.json a scan writes for itself is not (custom is
    // false then): new frames have the windows the preview found, whole, also when the preview was trimmed (Station.plan).
    // Only frames kept from a scan before may be trimmed in it, so the note speaks of new ones.
    uncut = !c.custom && !(c.how || []).includes("auto");
    if (c.custom && scanName && pref(AUTO_KEY) === autoMark(c.windows)) c.custom = false;
    layer = document.createElement("div");
    layer.id = "cut-layer";
    layer.addEventListener("pointerdown", down);
    layer.addEventListener("pointermove", move);
    layer.addEventListener("pointerup", up);
    layer.addEventListener("pointercancel", up);
    layer.addEventListener("dblclick", (e) => {  // into the editing of that frame
      const r = layer.getBoundingClientRect(), hit = pick(e.clientX - r.left, e.clientY - r.top, r);
      if (hit && !pending && !sending) { choose(numbers()[hit.i]); document.querySelector('#tabs [data-tab="edit"]')?.click(); }
    });
    $("strip-box").append(layer);
    $("strip-box").classList.add("cutting");
    window.addEventListener("keydown", key, true);
    setBoxes(c.windows, c.how);
    removed = still;
    selected = Math.max(0, +(document.querySelector("#strip-box .win.on")?.dataset.n || 1) - 1);
    draw();
    // the table opens on the chosen frame: in a scan frame by frame the first one may lie far down the pass
    requestAnimationFrame(() => (layer?.querySelector(".cut-box.on") ?? layer?.querySelector(".cut-box"))?.scrollIntoView({ block: "center" }));
  } finally { starting = false; }
}
function stop() {
  layer?.remove();
  layer = null;
  $("strip-box").classList.remove("cutting");
  window.removeEventListener("keydown", key, true);
}
const watch = () => ($("app").classList.contains("tab-cut") ? start() : stop());
new MutationObserver(watch).observe($("app"), { attributes: true, attributeFilter: ["class"] });
// the chosen frame follows a click on the row of frames below
window.addEventListener("optiscan:frame", (e) => {  // also by a key, or by the page itself when it has read the frames again
  if (!layer || drag || e.detail?.saved || !sameAsPage()) return;
  const i = numbers().indexOf(e.detail?.frame);
  if (i >= 0 && i !== selected) { selected = i; layer.querySelector(".cut-box.on")?.classList.remove("on"); }
  draw();
  layer.querySelector(".cut-box.on")?.scrollIntoView({ block: "nearest" });
});
watch();

// Auto crop: the server finds the picture inside every window of the holder and keeps that as the cut.
const trimmedWindow = ([x0, x1, y0, y1], trim) => { const dx = Math.round(((x1 - x0) * trim) / 100), dy = Math.round(((y1 - y0) * trim) / 100); return [x0 + dx, x1 - dx, y0 + dy, y1 - dy]; };
// Before the frames set by hand are dropped. True: go on.
const dropByHand = () => !(edited || cut?.custom) || confirm("This cuts the frames again and drops the frames you set by hand. Go on?");
// The buttons for the chosen frame alone. The number of the frame is looked up when its turn has come (send): it may be another by then.
function forOne(job) {
  const box = boxes[selected];
  if (!box || (job.whole && box.how === "whole" && !sending && !waits())) return;
  queue.push({ ...job, box, was: sides(box) });
  send();
}
for (const b of $("cut-for").querySelectorAll("button")) b.onclick = () => {
  scope = b.dataset.v;
  forWhom();
  draw();
};
function forWhom() {
  for (const o of $("cut-for").querySelectorAll("button")) o.classList.toggle("on", o.dataset.v === scope);
  words();
}
$("cut-auto").onclick = () => {
  if (one()) return forOne({ trim: +$("cut-trim").value });
  if (!dropByHand()) return;
  queue = [];
  pending = { trim: +$("cut-trim").value };
  send();
};
$("cut-trim").value = pref("cut_trim", "0");  // the person's choice is the default from then on
let trimBefore = $("cut-trim").value;
// Frames that Auto crop has cropped are trimmed anew at once; the menu crops no others, for these it is remembered.
$("cut-trim").onchange = () => {  // the boxes move at once; the frames are cut again behind
  const those = one() ? [boxes[selected]] : boxes, cropped = those.length > 0 && those.every((b) => b?.how === "auto");
  if (cropped && !one() && !dropByHand()) { $("cut-trim").value = trimBefore; return; }
  trimBefore = $("cut-trim").value;
  setPref("cut_trim", $("cut-trim").value);
  if (!cropped) {
    if (uncut) remind();
    else $("cut-note").textContent = +trimBefore ? `Trim ${trimBefore} % is remembered: Auto crop applies it.` : "";
    return;
  }
  if (one()) return forOne({ trim: +$("cut-trim").value });
  const trim = +$("cut-trim").value;
  if (auto && layer) setBoxes(auto.windows_untrimmed.map((w) => trimmedWindow(w, trim)), boxes.map(() => "auto"));
  queue = [];
  pending = { trim };
  send();
};
// The second click of a double click is not one: the row changes under it, and it would take back what the first did.
$("cut-remove").onclick = (e) => { if (!(e?.detail > 1) && selected >= 0) remove(selected); };
$("cut-back").onclick = (e) => { if (!(e?.detail > 1)) putBack(); };
$("cut-split").onclick = () => { if (selected >= 0) split(selected); };
$("cut-merge").onclick = () => { if (selected >= 0) merge(selected); };
$("cut-reset").onclick = () => {
  if (one()) return forOne({ whole: true });
  if (!dropByHand()) return;
  queue = [];
  pending = { whole: true };
  send();
};
