// The Export window: which frames go out, in which formats and into which folders. Each format is a "target" with a
// folder of its own: "next to the scan" (the server's export/<format>/ beside the pass) or a folder the person chose
// in the dialog of macOS (the file names there begin with the name of the scan). Export writes every ticked target
// in one request: the server develops a frame once for all the formats it can. The targets are kept with the other
// choices of the page (prefs.js, key "export"); the frames ticked are kept for the scan open now. The Export button of the Edit window writes the targets for its frame.
import { lastPart } from "../shared/paths.js";
import { pref, setPref } from "../shared/prefs.js";

const $ = (id) => document.getElementById(id);
// DNG first: the format of a first start and of "+ Format" (the author's choice, 2026-12-12)
const FORMATS = { dng: "DNG: the raw scan", "tiff-prophoto": "TIFF 16 bit, ProPhoto RGB", tiff: "TIFF 16 bit, sRGB", jpeg: "JPEG full size", instagram: "JPEG for Instagram" };
const SHORT = { "tiff-prophoto": "TIFF ProPhoto", tiff: "TIFF sRGB", jpeg: "JPEG", instagram: "Instagram", dng: "DNG" };
const EXT = { "tiff-prophoto": "tif", tiff: "tif", jpeg: "jpg", instagram: "jpg", dng: "dng" };
const SUB = { "tiff-prophoto": "tiff-prophoto", tiff: "tiff-srgb", jpeg: "jpeg", instagram: "instagram", dng: "dng" };  // app/scans/exports.py EXPORT_FOLDERS
const FITS = { crop: "Crop", pad: "Pad", none: "As is" };
const FIT_TITLES = { crop: "Crop: a frame that is not 4:5 is cut to 4:5, 1080 x 1350", pad: "Pad: the whole frame inside 4:5, the rest of the 1080 x 1350 canvas filled with the border colour", none: "As is: nothing cropped, nothing added; the frame only made smaller to fit 1080 x 1350" };
const COLOURS = { white: "White", black: "Black" };

let scan = null;  // {name, path, frames} of the open scan
let ticked = new Set();
let focus = 0;  // the target the preview shows
let running = false;  // an export is on its way
let lastFrame = 0;  // the frame clicked last: the one the large picture shows (else the first)

// The targets; the export options kept before there were targets (one format, one folder) become the first.
function targets() {
  const kept = pref("export", {});
  const list = Array.isArray(kept.targets) && kept.targets.length ? kept.targets.map((t) => ({ ...t }))
    : [{ on: true, format: FORMATS[kept.format] ? kept.format : "dng", border: kept.border,
      ...(kept.folder ? { folder: kept.folder, folderText: kept.folderText } : {}) }];
  // The Instagram options: what was once one choice "border" (white, black, crop) is now fit, size and colour.
  for (const t of list) {
    if (!FITS[t.fit]) t.fit = t.border === "crop" ? "crop" : "pad";
    t.colour = COLOURS[t.colour] ? t.colour : t.border === "black" ? "black" : "white";
    t.margin = Math.min(20, Math.max(0, Number.isFinite(+t.margin) ? +t.margin : 0));
    delete t.border;
  }
  return list;
}
// What is sent for a target: the options of POST /api/export and of the preview (fit, size and colour only for Instagram).
const isTiff = (t) => EXT[t.format] === "tif";
const options = (t) => ({ format: t.format, ...(t.format === "instagram" ? { border: t.colour, fit: t.fit, margin: t.margin, margin_colour: t.colour } : {}),
  ...(isTiff(t) && t.optisave ? { optisave: true } : {}) });
const keep = (list) => setPref("export", { targets: list });

// Two ticked targets that would write the same files: the same format twice into one folder, or two formats of one
// kind (the two TIFFs, JPEG and Instagram) into one chosen folder; next to the scan every format has a folder of its own.
function clash(list) {
  const seen = new Map();
  for (const t of list.filter((t) => t.on)) {
    const key = t.folder ? `${t.folder}|${EXT[t.format]}` : `|${t.format}`;
    if (seen.has(key)) {
      const into = t.folderText || t.folder || "the folder next to the scan", other = seen.get(key).format;
      return other === t.format ? `${SHORT[t.format]} is ticked twice into ${into}: untick or remove one.`
        : `${SHORT[other]} and ${SHORT[t.format]} would write the same files into ${into}: choose another folder for one of them.`;
    }
    seen.set(key, t);
  }
  return "";
}

function drawTargets() {
  const list = targets(), box = $("ex-targets");
  box.replaceChildren();
  list.forEach((t, i) => {
    const el = document.createElement("div");
    el.className = `ex-target${t.on ? "" : " idle"}`;
    el.innerHTML = `<div class="row"><input type="checkbox" class="on" title="Write this format at Export"${t.on ? " checked" : ""}>`
      + `<select class="fmt" title="Format">${Object.entries(FORMATS).map(([v, n]) => `<option value="${v}"${v === t.format ? " selected" : ""}>${n}</option>`).join("")}</select>`
      + `<button class="del" title="Remove this format"${list.length > 1 ? "" : " disabled"}>&times;</button></div>`
      + `<div class="row opti"${isTiff(t) ? "" : " hidden"}><label title="OptiSave: each frame is written no larger than its own detail needs. The sharpness of the frame says up to how many dpi the scanner gave detail; the TIFF is made that fine with a margin of 15 %, never below a quarter of the size, and stays at full size when that would save under 10 %. A soft frame or an Ultra scan becomes a much smaller file with the same detail"><input type="checkbox" class="optisave"${t.optisave ? " checked" : ""}> OptiSave: only as large as the detail</label></div>`
      + `<div class="saving" title="What OptiSave does with the frame shown"></div>`
      + `<div class="about"${t.format === "dng" ? "" : " hidden"} title="A DNG holds the frame as the scanner read it: linear 16 bit, still a negative, nothing developed, no dust repair. The editor's settings of the frame and the numbers of the film are kept inside the file (XMP and DNGPrivateData), and a small positive as its preview. Other programs show the negative">The frame as scanned (a negative), the editor's settings inside</div>`
      + `<div class="ig"${t.format === "instagram" ? "" : " hidden"}>`
      + `<div class="row"><span class="lab">Fit</span><span class="seg fit" title="What is done with a frame that is not 4:5">${Object.entries(FITS).map(([v, n]) => `<button data-v="${v}" title="${FIT_TITLES[v]}"${v === t.fit ? ' class="on"' : ""}>${n}</button>`).join("")}</span></div>`
      + `<div class="row"><span class="lab">Border</span><label title="Border: a margin round the picture on all four sides, in per cent of its shorter side (0 to 20)"><input type="number" class="margin" min="0" max="20" step="0.5" value="${t.margin}"> %</label>`
      + `<span class="seg quick"><button data-m="5" title="A border of 5 %">5</button><button data-m="10" title="A border of 10 %">10</button></span></div>`
      + `<div class="row"><span class="lab">Colour</span><span class="seg colour" title="The colour of the border and of the padding">${Object.entries(COLOURS).map(([v, n]) => `<button data-v="${v}"${v === t.colour ? ' class="on"' : ""}>${n}</button>`).join("")}</span></div></div>`
      + `<div class="row"><span class="lab">Folder</span><button class="folder"></button><button class="default" title="Back to the folder next to the scan"${t.folder ? "" : " hidden"}>Default</button><button class="show" title="Show this folder in the Finder">Show</button></div>`
      + `<div class="where"></div>`;
    const folder = el.querySelector(".folder");
    folder.textContent = t.folder ? `Into ${lastPart(t.folderText || t.folder)}` : "Next to the scan";
    folder.title = t.folder ? `Into ${t.folderText || t.folder}, the name of the scan first in each file name. Click to choose another folder`
      : `Into export/${SUB[t.format]} beside the pass of each scan. Click to choose a folder`;
    el.querySelector(".where").textContent = t.folder ? (t.folderText || t.folder) : `export/${SUB[t.format]} beside the scan`;
    el.querySelector(".where").title = el.querySelector(".where").textContent;
    const change = (part) => { const now = targets(); now[i] = { ...now[i], ...part }; keep(now); drawTargets(); };
    el.querySelector(".on").onchange = (e) => change({ on: e.target.checked });
    el.querySelector(".fmt").onchange = (e) => change({ format: e.target.value });
    el.querySelector(".optisave").onchange = (e) => change({ optisave: e.target.checked });
    el.querySelectorAll(".fit button").forEach((b) => (b.onclick = () => change({ fit: b.dataset.v })));
    el.querySelectorAll(".colour button").forEach((b) => (b.onclick = () => change({ colour: b.dataset.v })));
    el.querySelectorAll(".quick button").forEach((b) => (b.onclick = () => change({ margin: +b.dataset.m })));
    el.querySelector(".margin").onchange = (e) => change({ margin: Math.min(20, Math.max(0, +e.target.value || 0)) });
    el.addEventListener("pointerdown", () => { if (focus !== i) { focus = i; schedulePreview(); } });
    el.querySelector(".del").onclick = () => { const now = targets(); now.splice(i, 1); keep(now); drawTargets(); };
    el.querySelector(".default").onclick = () => { const now = targets(); delete now[i].folder; delete now[i].folderText; keep(now); drawTargets(); };
    folder.onclick = async () => {
      try {
        const r = await fetch("/api/export-folder", { method: "POST", body: "{}" }), out = await r.json();
        if (!r.ok) throw new Error(out.error || r.status);
        if (!out.cancelled) change({ folder: out.path, folderText: out.text });
      } catch (e) { note(`No folder chosen: ${e.message}`); }
    };
    el.querySelector(".show").onclick = () => reveal(t);
    box.append(el);
  });
  drawSaving();
  schedulePreview();
  const problem = clash(list);
  if (problem) note(problem);
  else if ($("ex-note").dataset.clash) note("");
  $("ex-note").dataset.clash = problem ? "1" : "";
}

async function reveal(t) {
  const sub = scan ? `${scan.path}/export/${SUB[t.format]}` : "";
  for (const path of t.folder ? [t.folder] : [sub, scan ? `${scan.path}/export` : "", scan?.path].filter(Boolean)) {
    const r = await fetch("/api/reveal", { method: "POST", body: JSON.stringify({ path }) });
    if (r.ok) return;
    if (r.status !== 404) { note(`Not shown: ${(await r.json()).error || r.status}`); return; }
  }
  note(t.folder ? `The folder ${t.folderText || t.folder} is not there any more: choose another.` : "No scan is open.");
}

function note(text, title = "") {
  $("ex-note").textContent = text;
  $("ex-note").title = title;
}

// ---------- the large picture: the frame clicked in the strip as the chosen format writes it ----------
// At once the picture of the strip (loaded already), then a quick small render, then one as sharp as its place on the
// screen can show. A click on it: the frame at its full size (seconds for the first look), a click again: back.
const ROUGH = 720;  // app/scans/exports.py PREVIEW: the quick render
let previewTimer = 0, previewSeq = 0, previewOf = "", drawn = "", zoomed = false;  // drawn: what the picture shown was made from; made again from the same it does not go soft first
const zoomAt = { x: 0.5, y: 0.5 };  // the place of the picture clicked for the full size, as shares of its sides
const shownFrame = () => (scan?.frames.find((f) => f.number === lastFrame) || scan?.frames[0])?.number;
function schedulePreview(now) {
  clearTimeout(previewTimer);
  previewTimer = setTimeout(drawPreview, now ? 0 : 350);
}
function setPicture(src, mine) {  // mine: an object URL, freed when the next picture takes its place
  const img = $("ex-preview-img");
  if (img.dataset.url) URL.revokeObjectURL(img.dataset.url);
  img.dataset.url = mine ? src : "";
  img.src = src;
}
// The line under it. Without words of its own it keeps the last ones: a tick changes only its beginning.
let said = "";
function caption(more = said) {
  const list = targets(), t = list[focus] || list[0], n = shownFrame(), f = scan?.frames.find((x) => x.number === n);
  if (!f || !t) return;
  said = more;
  $("ex-preview-note").textContent = `Frame ${f.label ?? n}, ${SHORT[t.format]}${ticked.has(n) ? "" : ", not ticked: not exported"}${more}`;
}
async function drawPreview() {
  const box = $("ex-preview"), pane = $("ex-preview-box"), list = targets(), n = shownFrame(), t = list[focus] || list[0];
  box.hidden = !n || !t;
  if (box.hidden) return;
  drawSaving();
  const seq = ++previewSeq, key = `${scan.name}/${scan.at}/${n}`, want = `${key}|${JSON.stringify({ ...options(t), optisave: 0 })}`;
  if (previewOf !== key) {  // another frame: its small picture until the renders come
    previewOf = key;
    drawn = "";
    setPicture(`/api/frame/${n}/thumb.jpg?v=${scan.at}`);
  }
  const again = drawn === want;
  if (!again) box.classList.remove("zoom");
  try {
    const screen = Math.ceil(Math.max(pane.clientWidth, pane.clientHeight) * (window.devicePixelRatio || 1));
    let dust = null;
    const sizes = zoomed ? [0] : [Math.max(ROUGH, screen)];
    if (!again && (zoomed || screen > ROUGH)) sizes.unshift(ROUGH);
    for (const size of sizes) {
      if (!again || !size) caption(size === ROUGH ? "…" : size ? ", sharpening…" : ", loading the full size…");
      const r = await fetch(`/api/export/preview?${new URLSearchParams({ frame: n, size, ...options(t) })}`);
      if (seq !== previewSeq) return;
      if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || r.status);
      dust = r.headers.get("X-Dust");
      const url = URL.createObjectURL(await r.blob());
      if (seq !== previewSeq) { URL.revokeObjectURL(url); return; }
      setPicture(url, true);
      drawn = want;
      if (!size) {  // the full size: shown pixel for pixel, the place clicked in the middle
        await $("ex-preview-img").decode().catch(() => {});
        if (seq !== previewSeq) return;
        box.classList.add("zoom");
        pane.scrollLeft = zoomAt.x * pane.scrollWidth - pane.clientWidth / 2;
        pane.scrollTop = zoomAt.y * pane.scrollHeight - pane.clientHeight / 2;
      }
    }
    const about = !dust ? "" : t.format === "dng" ? ". Written as the negative, without the dust repair" : dust === "marks" ? ". Dust repair is made at export" : dust === "repaired" ? ". Dust repaired" : "";
    caption(`${about}${zoomed ? ". Full size: click to fit" : ""}`);
  } catch (e) {
    if (seq === previewSeq) caption(`. No preview: ${e.message}`);
  }
}
// Under a TIFF format with OptiSave: how large the frame shown would be written (asked once per frame: the first
// answer measures the frame's sharpness from the pass, seconds).
const savings = new Map();
async function drawSaving() {
  const n = shownFrame(), key = scan ? `${scan.name}/${n}` : "";
  const lines = [...$("ex-targets").querySelectorAll(".saving")], list = targets();
  lines.forEach((el, i) => { if (!(n && isTiff(list[i] || {}) && list[i].optisave)) el.textContent = ""; });
  if (!n || !list.some((t) => isTiff(t) && t.optisave)) return;
  if (!savings.has(key)) savings.set(key, fetch(`/api/frame/${n}/optisave`).then((r) => (r.ok ? r.json() : null)).catch(() => null));
  const o = await savings.get(key), f = scan?.frames.find((x) => x.number === n);
  if (n !== shownFrame() || !f) return;
  const text = !o ? "" : o.scale < 1 ? `Frame ${f.label ?? n}: ${Math.round(100 * o.scale)} % of the size, ${o.dpi} dpi (${o.why}); the file about ${Math.round(100 * o.scale * o.scale)} % as large`
    : `Frame ${f.label ?? n}: full size (${o.why})`;
  [...$("ex-targets").querySelectorAll(".saving")].forEach((el, i) => { const t = targets()[i]; el.textContent = t && isTiff(t) && t.optisave ? text : ""; });
}
$("ex-preview-img").onclick = (e) => {
  zoomed = !zoomed;
  const box = e.target.getBoundingClientRect();
  Object.assign(zoomAt, zoomed ? { x: (e.clientX - box.left) / box.width, y: (e.clientY - box.top) / box.height } : { x: 0.5, y: 0.5 });
  if (!zoomed) $("ex-preview").classList.remove("zoom");
  schedulePreview(true);
};

// ---------- the frames: a strip, one under another ----------
// A click on a frame shows it large; only its box says whether it is exported.
let waiting = 0;
async function loadFrames() {
  clearTimeout(waiting);
  await window.optiscanSave?.();  // a correction made a moment ago: the pictures here are made from what is saved
  const r = await fetch("/api/scan");
  const s = r.ok ? await r.json() : null;
  if (s && !s.ready && !s.error) {  // cut again, or only just opened: what is shown stays until it is there
    if (!scan) $("ex-empty").textContent = "Opening the scan…";
    waiting = setTimeout(() => { if (shown) loadFrames(); }, 300);
    return;
  }
  $("ex-delete").hidden = !s?.ready;
  if (!s?.ready) { scan = null; drawFrames(); return; }
  const fresh = !scan || scan.name !== s.name || scan.frames.length !== s.frames.length;
  const before = scan && JSON.stringify([scan.at, scan.frames]);
  scan = { name: s.name, path: s.path, preview: s.preview, frames: s.frames, at: Math.max(fresh ? Date.now() : scan.at, window.optiscanVersion?.() || 0) };  // at: the thumbnails' version
  if (fresh) ticked = new Set(s.frames.map((f) => f.number));
  if (fresh || before !== JSON.stringify([scan.at, scan.frames])) drawFrames();  // the same frames as they were: the row stays as it is
  schedulePreview(true);
}
const cardOf = (n) => $("ex-frames").querySelector(`.ex-card[data-n="${n}"]`);
function show(n) {
  lastFrame = n;
  for (const c of $("ex-frames").children) c.classList.toggle("shown", +c.dataset.n === n);
  cardOf(n)?.scrollIntoView({ block: "nearest" });
  schedulePreview(true);
}
function tick(n, on) {
  on ? ticked.add(n) : ticked.delete(n);
  const card = cardOf(n);
  card?.classList.toggle("on", on);
  if (card) card.querySelector("input").checked = on;
  count();
  if (n === shownFrame()) caption();  // it says whether the frame is exported
}
function drawFrames() {
  const grid = $("ex-frames");
  grid.replaceChildren();
  $("ex-empty").textContent = scan ? "" : "No scan is open. Scan, or open one in the Scan window.";
  const v = scan?.at, now = shownFrame();
  for (const f of scan?.frames || []) {
    const card = document.createElement("div"), name = f.label ?? f.number;
    card.className = `ex-card${ticked.has(f.number) ? " on" : ""}${f.number === now ? " shown" : ""}`;
    card.dataset.n = f.number;
    card.title = `Frame ${name}: click to see it large`;
    card.innerHTML = `<img alt="" src="/api/frame/${f.number}/thumb.jpg?v=${v}"><span>${name}</span><label title="Export frame ${name}"><input type="checkbox"${ticked.has(f.number) ? " checked" : ""}></label>`;
    card.onclick = () => show(f.number);
    card.querySelector("label").onclick = (e) => e.stopPropagation();  // the box only ticks: it does not change the frame shown
    card.querySelector("input").onchange = (e) => tick(f.number, e.target.checked);
    grid.append(card);
  }
  count();
}
function count() {
  const n = scan ? scan.frames.filter((f) => ticked.has(f.number)).length : 0;
  $("ex-count").textContent = scan ? `${n} of ${scan.frames.length} frames of ${scan.name} ticked` : "";
  $("ex-count").title = scan ? `The open scan: ${scan.path || scan.name}` : "";
  $("ex-go").disabled = running || !scan || !n;
  $("ex-preview-only").hidden = !scan?.preview;
  if (!scan) $("ex-preview").hidden = true;
  $("ex-all").disabled = $("ex-none").disabled = !scan;
}
$("ex-all").onclick = () => { for (const f of scan?.frames || []) tick(f.number, true); };
$("ex-none").onclick = () => { for (const f of scan?.frames || []) tick(f.number, false); };
// The arrow keys go through the frames (left and right by the page's own keys of the frame, keys.js), Space ticks the one shown.
window.optiscanExportStep = (by) => { const i = (scan?.frames.findIndex((f) => f.number === shownFrame()) ?? -1) + by; if (scan?.frames[i]) show(scan.frames[i].number); };
window.optiscanExportTick = () => { const n = shownFrame(); if (n) tick(n, !ticked.has(n)); };
window.addEventListener("keydown", (e) => {
  if (!scan || !$("app").classList.contains("tab-export") || document.querySelector("dialog[open]") || e.metaKey || e.ctrlKey || e.altKey) return;
  if (e.target.closest?.("select, textarea, input:not([type=checkbox])")) return;
  const step = { ArrowUp: -1, ArrowDown: 1 }[e.key], n = shownFrame();
  if (step) window.optiscanExportStep(step);
  else if (e.key === " " && !e.target.closest?.("button, input")) tick(n, !ticked.has(n));
  else return;
  e.preventDefault();
});

// ---------- the work ----------
// numbers: the frames (null: every frame). Writes every ticked target with one request (the server develops a frame
// once for the formats that share it); the line under the button and the footer say how it went. Meanwhile the server
// is asked how far it is (GET /api/export): the bar follows the rows of the frame in work, and the time left is said
// from its first rows on. A frame with dust marked in it is repaired first, which takes minutes the first time.
const plural = (n) => (n === 1 ? "" : "s");
const clock = (sec) => `${Math.floor(sec / 60)}:${String(Math.floor(sec % 60)).padStart(2, "0")}`;
// The bar under the Export button: which frame of how many, its file, the time gone and left, and what is done to the
// frame now with how far that is (developing by its rows, the dust repair, a file being written).
// The answer of the export asked for with the word `id`, whose request was cut off: asked for until that export has
// ended. null when the server has none: the export never began, or the program is gone.
async function answered(id) {
  for (let missed = 0; missed < 10;) {
    await new Promise((done) => setTimeout(done, POLL));
    try {
      const s = await (await fetch(`/api/export?id=${encodeURIComponent(id)}`)).json();
      if (s.answer) return s.answer;
      missed = s.running ? 0 : missed + 1;  // not running and no answer: it may be kept a moment later
    } catch { missed += 1; }
  }
  return null;
}

const POLL = 300;  // ms between two questions; the answer is a few numbers kept by the server, and holds nothing up
function progress(text, s) {
  const share = s.total ? s.done / s.total : 0, pct = `${Math.round(100 * share)} %`;
  const of = s.of || 1, at = s.at || 1;
  const now = s.what === "dust" ? `Repairing dust ${pct}` : s.what === "developing" ? `Developing ${pct}`
    : s.what === "writing" ? `Writing ${SHORT[s.format] || "the file"}` : s.what === "measuring" ? "Measuring the sharpness" : "";
  const bar = $("ex-progress");
  bar.hidden = false;
  bar.querySelector("progress").value = Math.min(1, s.part ?? (at - 1) / of);
  bar.querySelector(".what").textContent = text;
  bar.querySelector(".frame").textContent = `frame ${at} of ${of}${s.file ? ` \u00b7 ${s.file}` : ""}`;
  bar.querySelector(".time").textContent = `${clock(s.elapsed || 0)} gone \u00b7 ${s.eta == null ? "estimating\u2026" : `${clock(s.eta)} left`}`;
  bar.querySelector(".dust").textContent = now;
  return `${text}: frame ${at} of ${of}${now ? `, ${now[0].toLowerCase()}${now.slice(1)}` : ""}\u2026`;
}
// What the answers say about the dust marked in the frames: where it was repaired, and where it could not be and why.
function dustText(done) {
  const repaired = [...new Set(done.flatMap((d) => d.out.dust?.repaired || []))];
  const failed = new Map();
  for (const d of done) for (const u of d.out.dust?.unrepaired || []) if (!failed.has(u.frame)) failed.set(u.frame, u.why);
  return [repaired.length ? `Dust repaired in frame${plural(repaired.length)} ${repaired.join(", ")}.` : "",
    ...[...failed].map(([frame, why]) => `Dust NOT repaired in frame ${frame}: ${why}.`)].filter(Boolean).join(" ");
}
async function run(numbers) {
  if (running) return;
  const list = targets().filter((t) => t.on);
  const problem = clash(list);
  if (!list.length || problem) {
    const text = problem || "No format is ticked in the Export window.";
    note(text);
    $("saved").textContent = text;
    return;
  }
  running = true;
  $("ex-go").disabled = true;
  $("ex-stop").disabled = false;
  $("ex-stop").textContent = "Stop";
  const done = [];
  try {
    await window.optiscanSave?.();
    const text = `Exporting ${list.map((t) => SHORT[t.format]).join(", ")}`;
    const say = (line) => { note(line); $("saved").textContent = line; };
    say(`${text}…`);
    let asking = true, r, out;
    const poll = setInterval(async () => {
      try {
        const s = await (await fetch("/api/export")).json();
        if (asking && s.running) {  // here the box with the bar says it, in the other windows the footer
          $("saved").textContent = progress(text, s);
          if ($("ex-note").textContent === `${text}…`) note("");
        }
      } catch { /* asked again at the next tick */ }
    }, POLL);
    try {
      const id = `${Date.now()}-${Math.random().toString(36).slice(2)}`;
      const body = { id, ...(numbers ? { frames: numbers } : {}), targets: list.map((t) => ({ ...options(t), ...(t.folder ? { folder: t.folder } : {}) })) };
      try {
        r = await fetch("/api/export", { method: "POST", body: JSON.stringify(body) });
        out = await r.json();
      } catch (e) {  // the window gave the request up (after a minute without an answer): the export goes on
        out = await answered(id);
        if (!out) throw e;
        r = { ok: true };
      }
    } finally {
      asking = false;
      clearInterval(poll);
      $("ex-progress").hidden = true;
    }
    if (!r.ok) throw new Error(out.error || r.status);
    // one answer for all the targets: the time and the dust are of the whole export, said with the first
    list.forEach((t, i) => done.push({ t, out: { ...out.results[i], seconds: i ? 0 : out.seconds, ...(i ? {} : { dust: out.dust }) } }));
    const files = done.reduce((n, d) => n + d.out.files.length, 0), seconds = done.reduce((n, d) => n + d.out.seconds, 0);
    const end = out.stopped ? "Export stopped" : "Exported";  // stopped: the frames written until then are whole files
    const where = done.map((d) => `${SHORT[d.t.format]}: ${d.t.folder ? d.t.folderText || d.t.folder : `export/${SUB[d.t.format]} beside the scan`}`).join("; ");
    const title = done.map((d) => d.out.files.join(", ") + (d.out.note ? `. ${d.out.note}` : "")).join("\n");
    const dust = dustText(done);  // said in the line itself, not in its tooltip: dust left in a file is to be seen
    const small = done.flatMap((d) => (d.out.optisave || []).map((o) => `${o.frame}: ${Math.round(100 * o.scale)} %`));
    const saved = done.some((d) => d.out.optisave) && (small.length || !out.stopped) ? `. OptiSave: ${small.length ? `frame${plural(small.length)} ${[...new Set(small)].join(", ")} of the full size` : "every frame needed the full size"}` : "";
    note(`${out.stopped ? "Stopped: " : ""}${files} file${plural(files)} in ${Math.round(seconds)} s. ${where}${saved}${dust ? `. ${dust}` : ""}`, title);
    $("saved").textContent = `${end}: ${files} file${plural(files)}${dust ? `. ${dust}` : ""}`;
    $("saved").title = title;
  } catch (e) {
    note(`Export failed: ${e.message}`);
    $("saved").textContent = `Export failed: ${e.message}`;
  } finally {
    running = false;
    $("ex-go").disabled = false;
    count();
  }
}
window.optiscanExport = run;
// Stop in the box with the bar: the export ends at its next step, and its request answers with what was written.
$("ex-stop").onclick = async () => {
  $("ex-stop").disabled = true;
  $("ex-stop").textContent = "Stopping…";
  const said = await fetch("/api/export/stop", { method: "POST", body: "{}" }).then((r) => r.json()).catch(() => null);
  if (!said?.stopping) { $("ex-stop").disabled = false; $("ex-stop").textContent = "Stop"; }
};

// ---------- deleting the project: the strip just scanned is temporary ----------
// Asked inside the page (a dialog): which folder, how large, where it goes. Keep is the default, and so is closing the
// question. Asked by the button only: until 2026-12-29 closing the window asked it too, and a film scanned a moment ago went.
const ask = $("project-ask");
const size = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : bytes >= 1e6 ? `${Math.round(bytes / 1e6)} MB` : `${Math.max(1, Math.round(bytes / 1e3))} kB`);
async function askProject() {
  let info;
  try {
    const r = await fetch("/api/project");
    info = await r.json();
    if (!r.ok) throw new Error(info.error || r.status);
  } catch (e) {
    note(`Delete project: ${e.message}`);
    return;
  }
  $("project-ask-error").hidden = true;
  const del = $("project-delete");
  if (info.exports_inside) {
    $("project-ask-text").textContent = `Exported files lie inside ${info.folder}. Deleting it would delete them too, so it stays. Export into another folder first (Export, Into a folder), or keep the project.`;
    del.hidden = true;
  } else {
    const preview = info.preview ? ` The preview it was made of, ${info.preview} (${size(info.preview_bytes)}), goes with it.` : "";
    $("project-ask-text").textContent = `Put the scan ${info.name} (${size(info.bytes)}) into the ${info.trash}?${preview} The folder ${info.folder} goes there with everything in it: you can put it back until the ${info.trash} is emptied, and its room on the disk is free only then. Exported files in other folders are not touched.`;
    del.textContent = `Move to ${info.trash}`;
    del.hidden = false;
  }
  del.dataset.name = info.name;
  ask.showModal();
  $("project-keep").focus();
}
$("project-keep").onclick = () => ask.close("keep");
$("project-delete").onclick = async () => {
  const del = $("project-delete");
  del.disabled = true;
  try {
    const r = await fetch("/api/project/delete", { method: "POST", body: JSON.stringify({ confirm: del.dataset.name }) });
    const out = await r.json();
    if (!r.ok) throw new Error(out.error || r.status);
    ask.close("deleted");
    sessionStorage.removeItem("optiscan-frame-picks");
    sessionStorage.setItem("optiscan-tab", "scan");
    location.reload();  // every window anew, with nothing open
  } catch (e) {
    $("project-ask-error").textContent = `Not deleted: ${e.message}`;
    $("project-ask-error").hidden = false;
  } finally {
    del.disabled = false;
  }
};
$("ex-delete").onclick = askProject;

// ---------- closing the app while the scanner works ----------
// The window stays open till the scanner is at rest: Api.finish (packaging/optiscan_app.py) stops the job, waits for the
// frames to be put together and brings the holder out, and what it does is shown here meanwhile.
// The same with an export or a dust repair at work (/api/work): the app ends with its window, and what is not made yet
// would be missing. "Close when done" waits for it here, then closes as ever.
// With nothing at work it closes without a question, and every scan stays.
const leave = $("closing-ask");
const quit = () => window.pywebview?.api?.quit?.();
const SAVES = 3000;  // ms the window waits at most for a correction made a moment ago to be saved
async function closeNow() {
  await Promise.race([Promise.resolve(window.optiscanSave?.()).catch(() => {}), new Promise((ok) => setTimeout(ok, SAVES))]);
  quit();
}
const STOPS = ["load", "prepare", "scan", "calibrate"];  // the jobs a Stop ends (Station.cancel); the others run to their end
let finishing = false, watch = 0;
let whenDone = false, asked = "";  // closes when the work is done; what the question is about: "scanner" or "work"
const WORK = { export: "Frames are being exported.", dust: "Dust is being repaired." };
const working = (s) => (s.work?.export ? WORK.export : s.work?.dust ? WORK.dust : "");
function tellWork(s) {
  const on = working(s);
  if (!on && whenDone) { whenDone = false; leave.close(); closeNow(); return; }
  $("closing-ask-text").textContent = !on ? "It is done." : whenDone ? `${on} OptiScan closes when this is done.`
    : `${on} Closing now leaves ${s.work.export ? "the frames not written yet out" : "the rest of the dust as it is"}.`;
  $("closing-go").textContent = on ? "Close when done" : "Close";
  $("closing-go").hidden = whenDone;
  $("closing-now").hidden = !on;
}
function tellClosing(s) {
  if (asked === "work" && !finishing) { tellWork(s); return; }
  const now = s.activity?.text ? `: ${s.activity.text}` : "";
  const out = !s.by_hand;  // the holder of an 8200i or an 8300i is moved by hand
  const stops = STOPS.includes(s.busy) && s.activity?.stage !== "joining";
  $("closing-ask-text").textContent = finishing ? `Closing${now || (s.work?.export ? ": the export is being finished" : "")}. The window closes by itself.`
    : !s.busy ? "The scanner has finished."
    : stops ? `The scanner is working${now}. Closing stops it${s.busy === "scan" ? ": the frames read to the end are kept" : ""}${out ? ", and the holder comes out" : ""}.`
    : `The scanner is working${now}. OptiScan closes when this is done${out ? " and the holder is out" : ""}.`;
  if (!finishing && s.work?.export) $("closing-ask-text").textContent += " The export is finished too.";
  if (!finishing && !s.work?.export && s.work?.dust) $("closing-ask-text").textContent += " The dust not repaired yet stays as it is.";
  $("closing-go").textContent = !s.busy ? "Close" : stops ? "Stop and close" : "Close when done";
}
const scannerNow = async () => {
  const [s, work] = await Promise.all([fetch("/api/scanner").then((r) => r.json()), fetch("/api/work").then((r) => r.json()).catch(() => ({}))]);
  return { ...s, work };
};
// An answer that comes after Keep open (or Esc) is of a question no longer asked: the close event may be half a second late.
const tellNow = () => scannerNow().then((s) => { if (leave.open) tellClosing(s); }, () => {});
async function askClosing() {
  if (leave.open) return;
  let s;
  try { s = await scannerNow(); } catch { quit(); return; }  // no server to ask: the app closes, and waits for the scanner as it does
  if (!s.busy && !working(s)) { await closeNow(); return; }
  asked = s.busy ? "scanner" : "work";
  whenDone = false;
  $("closing-go").hidden = false;
  $("closing-now").hidden = true;
  tellClosing(s);
  leave.showModal();
  $("closing-keep").focus();
  clearInterval(watch);
  watch = setInterval(tellNow, 500);
}
leave.addEventListener("cancel", (e) => { if (finishing) e.preventDefault(); });
leave.addEventListener("close", () => clearInterval(watch));
$("closing-keep").onclick = () => leave.close();
$("closing-now").onclick = () => quit();
$("closing-go").onclick = () => {
  if (asked === "work") { whenDone = true; tellNow(); return; }
  finishing = true;
  $("closing-ask-row").hidden = true;
  tellNow();
  window.pywebview?.api?.finish?.();
};
window.optiscanLeaving = () => {  // the app is closing with only a holder in the scanner: nothing to ask, only to say
  finishing = true;
  $("closing-ask-row").hidden = true;
  $("closing-ask-text").textContent = "The holder is coming out. The window closes by itself.";
  if (!leave.open) leave.showModal();
  clearInterval(watch);
  watch = setInterval(tellNow, 500);
};
window.optiscanClosing = () => { askClosing(); return true; };  // the app's window is closing with a scan open or something at work
$("ex-go").onclick = () => run(scan ? scan.frames.filter((f) => ticked.has(f.number)).map((f) => f.number) : []);
$("ex-add").onclick = () => {
  const now = targets(), used = new Set(now.map((t) => t.format));
  now.push({ on: true, format: Object.keys(FORMATS).find((f) => !used.has(f)) || "jpeg", fit: "pad", colour: "white", margin: 0 });
  keep(now);
  drawTargets();
};

// The window is filled when it is shown, and again when another scan opens while it shows.
const app = $("app");
let shown = false;
const look = () => {
  const now = app.classList.contains("tab-export");
  if (now && !shown) { drawTargets(); loadFrames(); }
  shown = now;
};
new MutationObserver(look).observe(app, { attributes: true, attributeFilter: ["class"] });
window.addEventListener("optiscan:opened", () => { if (scan) scan.at = Date.now(); if (shown) loadFrames(); });
drawTargets();
count();
look();  // the page may open on this window (tabs.js keeps the window of the last visit)
