// The scanner section of the left column and the live strip. Talks to
// /api/scanner/* only; nothing is sent to the scanner except by a button.
// The live strip (the canvas #live) grows line by line: while a pass delivers rows they are fetched on a short cycle
// of their own and revealed row by row at the rate they arrive ("the reveal" below); the event "optiscan:live" says
// what was painted and how many rows show (`shown`).
import { pref, setPref } from "./prefs.js";

const $ = (id) => document.getElementById(id);
const get = async (url) => {
  const res = await fetch(url);
  return { status: res.status, data: await res.json() };
};

const post = async (url, body) => {
  const res = await fetch(url, { method: "POST", body: JSON.stringify(body || {}) });
  return { status: res.status, data: await res.json() };
};

let snap = null, timer = 0, started = false, seenLast, opened = null;
const live = { canvas: null, ctx: null, rows: [], shown: 0, width: 121, height: 0, revision: 0, line: null };  // rows: fetched; shown: how many of them are painted
const tell = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));

// ---------- after an Eject: the preview is dropped, the scanned strip stays ----------
// When the holder comes out the frames of the preview and its picture go (the next step is Preview again); the scan
// open and the frames scanned so far stay, and the next scans add to them. New strip is the one way to an empty strip.
function dropPreview(s, before) {
  if (before && before.holder !== false && s.holder === false && !s.busy) {
    loadPlan();
    if (!starter) resetLive();
  }
}
async function newStrip() {
  const { status } = await post("/api/scanner/new-strip");
  if (status !== 200) { $("sc-msg").hidden = !$("sc-activity").hidden; return; }
  sessionStorage.removeItem("optiscan-frame-picks");
  sessionStorage.setItem("optiscan-tab", "scan");
  location.reload();  // every window anew, with nothing open
}
$("sc-new-strip").onclick = newStrip;

// ---------- where the files of the pass go: the folder of the job running, or of the last one ----------
function showWhere(s) {
  const box = $("sc-where"), writing = !!s.busy && !!s.pass;
  const text = s.folder ? `${writing ? "Writing into" : "Last pass in"} ${s.folder.split("/").filter(Boolean).pop()}` : "";
  box.classList.toggle("empty", !text);  // its place stays: the frames below do not move
  if (box.firstElementChild.textContent !== text) {
    box.firstElementChild.textContent = text;
    box.title = s.folder ? `The raw files of the pass (pass.raw, the frames, the lines of the calibration) are in ${s.folder}` : "";
  }
  box.dataset.folder = s.folder || "";
}
$("sc-where").querySelector("a").onclick = async (e) => {
  e.preventDefault();
  const { status } = await post("/api/reveal", { path: $("sc-where").dataset.folder });
  if (status === 404) post("/api/reveal");  // the folder is made when the first lines come: the folder of the scans till then
};

// ---------- open a stored scan ----------
async function loadList() {
  const [list, current] = await Promise.all([fetch("/api/scans").then((x) => x.json()), fetch("/api/scan").then((x) => x.json())]);
  const sel = $("scan-list");
  sel.replaceChildren();
  for (const s of list) {
    const o = document.createElement("option");
    o.value = s.name;
    o.textContent = s.label || `${s.name} (${s.lines} lines)`;
    o.title = s.name;
    sel.append(o);
  }
  if (current.name) {
    if (current.elsewhere) {  // a folder that is not in the scans folder: one more entry, the full path in the note
      const o = document.createElement("option");
      o.value = `path:${current.path}`;
      o.textContent = `${current.name} (elsewhere)`;
      o.title = current.where;
      sel.prepend(o);
      $("scan-folder").textContent = `This scan: ${current.where}`;
    }
    sel.value = current.elsewhere ? `path:${current.path}` : current.name;
    opened = current.elsewhere ? { path: current.path } : { name: current.name };
    $("sc-side").value = current.mirror ? "up" : "down";  // the select shows the side of the picture on screen
  }
  $("open-scan").disabled = !list.length;
}
async function openChosen() {
  const v = $("scan-list").value;
  if (!v || v.startsWith("path:")) return;
  await post("/api/open", { name: v });
  location.reload();
}
$("open-scan").onclick = openChosen;
$("scan-list").onchange = () => { if ($("scan-list").value !== (opened?.name ?? `path:${opened?.path}`)) openChosen(); };
// Any folder with a pass.raw: the server asks macOS for it. A cancelled dialog changes nothing.
$("open-folder").onclick = async () => {
  const { status, data } = await post("/api/open-folder");
  if (data.cancelled) return;
  if (status >= 400) { $("scan-folder").textContent = data.error || "Could not open that folder"; return; }
  location.reload();
};
// Where the scans are kept (the folder is chosen in the Settings menu of the Mac app).
fetch("/api/scans/folder").then((x) => x.json()).then((f) => {
  if (!$("scan-folder").textContent) $("scan-folder").textContent = `Kept in ${f.path}`;
  if (f.problem) $("scan-folder").textContent = `Cannot list the scans in ${f.path} (${f.problem}). On a Mac: System Settings, Privacy & Security, Files and Folders, allow OptiScan 135 the folder.`;
}).catch(() => {});

// ---------- the buttons ----------
const STOPPABLE = ["load", "prepare", "scan", "calibrate"];
// The button that started the work is its Stop while a pass runs (Preview, or the scan button of the frames).
let starter = null;
const stopper = () => (snap?.busy === "scan" ? (snap.kind === "8300i" ? "sc8-go" : starter || (snap.pass?.dpi === 300 || !plan ? "sc-preview" : "sc-frames-go")) : null);
const stopNow = (eject = false) => press("cancel", { eject });  // the pass stops and the holder comes home and stays inside; with `eject` it then comes out
function paintButtons() {
  const stop = stopper(), pre = $("sc-preview"), go = $("sc-frames-go");
  for (const [b, word] of [[pre, plan ? "Preview again" : "Preview"], [go, "Scan"], [$("sc8-go"), "Scan frame"]]) {
    const on = stop === b.id, text = on ? "Stop" : word;
    b.dataset.title ??= b.title;
    if (b.textContent !== text) b.textContent = text;
    b.title = !on ? b.dataset.title : b.id === "sc8-go" ? "Stop the scan of this frame: nothing is added to the strip, and the scanner brings its carriage home"
      : "Stop the pass: the holder comes home and stays inside (a pass running backward to the home sensor stops where it is; the message then says how to get the holder out). Eject stops the scan and brings the holder out";
  }
}
// ---------- the OpticFilm 8300i (optiscan/of8300i.py, through pyopticfilm) ----------
// Its holder is pushed from frame to frame by hand: Scan frame scans the frame it stands at and adds it to the strip of
// this film, which the server opens anew in every window; New strip starts the next film in a folder of its own.
const options8 = () => ({ dpi: +$("sc8-dpi").value, exposure: $("sc8-exposure").value, passes: +$("sc8-passes").value,
  infrared: $("sc8-ir").checked, mirror: mirror() });
$("sc8-go").onclick = (e) => {
  if (e.detail > 1) return;
  if (stopper() === "sc8-go") { stopNow(); return; }
  starter = "sc8-go";
  press("frame8300i", options8());
};
let seen8;  // frames of the 8300i the server had written when the page last looked: one more opens the strip anew
function show8(s, opening) {
  const is8 = s.kind === "8300i", strip = s.strip8300i;
  $("app").classList.toggle("mode-8300i", is8);
  $("sc8").hidden = !is8;
  if (!is8) return;
  for (const id of ["sc8-dpi", "sc8-exposure", "sc8-passes"]) $(id).disabled = !!s.busy;
  const repeats = +$("sc8-passes").value > 1;  // pyopticfilm makes the infrared pass once only: not with repeats
  if (repeats) $("sc8-ir").checked = false;
  $("sc8-ir").disabled = !!s.busy || repeats;
  $("sc8-go").disabled = !s.connected || (!!s.busy && stopper() !== "sc8-go");
  const dpi = +$("sc8-dpi").value;
  const text = !strip ? "Push the holder to a frame, then Scan frame: the first frame starts a strip of this film."
    : strip.dpi !== dpi ? `${strip.frames} ${strip.frames === 1 ? "frame" : "frames"} at ${strip.dpi} dpi in ${strip.folder.split("/").pop()}; the next frame, at ${dpi} dpi, starts a new strip.`
    : `${strip.frames} ${strip.frames === 1 ? "frame" : "frames"} in ${strip.folder.split("/").pop()}. Push the holder to the next frame and Scan frame; New strip for other film.`;
  if ($("sc8-note").textContent !== text) $("sc8-note").textContent = text;
  const added = strip?.added ?? 0;
  if (seen8 === undefined) seen8 = added;
  if (!s.busy && added > seen8) {
    seen8 = added;
    if (!opening && !s.error) post("/api/open", { name: strip.folder.split("/").pop() }).then(openInPlace).catch(() => location.reload());
  }
}
for (const id of ["sc8-dpi", "sc8-passes"]) $(id).addEventListener("change", () => snap && show8(snap, false));
const mirror = () => $("sc-side").value === "up";
async function press(name, body) {
  const { data } = await post(`/api/scanner/${name}`, body);
  apply(data);
  schedule(true);
}
// Connect does everything up to a loaded holder: the server reads the state of the scanner and runs
// what can follow (the cold start, then the wait for the holder); from any other state it sends nothing.
$("sc-connect").onclick = () => { started = true; press("prepare"); };
// A quick look at the strip: the 300 dpi pass with the vendor's exposure (about 20 s). The holder stays inside.
// Once that pass has found the frames, Preview shows them as the table has them: a quick pass over each ticked
// frame at its exposure, with the OptiScan passes where ticked. With Alt held it is the first kind again (the
// frames are found anew).
$("sc-preview").onclick = (e) => {
  if (e.detail > 1) return;
  if (stopper() === "sc-preview") { stopNow(); return; }
  starter = "sc-preview";
  if (plan && !e.altKey && wanted().some((w) => w.exposure >= 1 && w.exposure <= 8)) { scanFrames(null, true); return; }
  resetLive();
  press("scan", { dpi: 300, exposure: 1, mirror: mirror() });  // one row of the sensor
};
// ---------- frame by frame: after a preview, an exposure for each frame it found ----------
// A row per frame: whether it is scanned, its exposure (a number, tenths allowed) and OptiScan: after the pass at
// that exposure, which is as long as red can take, the frame is passed again at the longer exposures green and blue
// can take, and the passes are joined so that every colour has its own light.
let plan = null;
const frameRows = () => [...document.querySelectorAll("#sc-frame-list .frame-row")];
const wanted = () => frameRows().map((r) => ({
  exposure: r.querySelector(".on").checked ? Math.round(10 * +r.querySelector(".exp").value) / 10 : 0,
  colours: r.querySelector(".colours").checked,
}));
// One orange button, the next thing to do: Connect till the scanner is ready with a holder in, then Preview till the
// frames are found, then Scan
function nextStep() {
  const is8 = snap?.kind === "8300i";  // the OpticFilm 8300i: its holder is pushed by hand, so connected is ready
  const ready = !!snap?.connected && (is8 || snap?.holder === true);
  const next = !ready ? "sc-connect" : is8 ? "sc8-go" : !plan ? "sc-preview" : "sc-frames-go";
  for (const id of ["sc-connect", "sc-preview", "sc-frames-go", "sc8-go"]) $(id).classList.toggle("primary", id === next);
  const connect = $("sc-connect"), word = ready ? "Connected" : "Connect";
  connect.classList.toggle("ready", ready);
  if (connect.textContent !== word || connect.dataset.kind !== String(snap?.kind)) {
    connect.textContent = word;
    connect.dataset.kind = String(snap?.kind);
    connect.title = ready ? (is8 ? `The ${snap.model || "OpticFilm 8300i"} is ready, its lamp on. Press to read it again`
      : "The scanner is ready with a holder in. Press to read the scanner again")
      : "Connect: starts the scanner and waits for the holder to be pushed in (an OpticFilm 8300i: warms it up, the lamp on)";
  }
}
function framesNote() {
  nextStep();
  if (!plan) return;
  const picks = wanted();
  let seconds = 60, n = 0, bad = false;
  plan.frames.forEach((f, i) => {
    const w = picks[i], row = frameRows()[i];
    const e = Math.round(10 * +row.querySelector(".exp").value) / 10, fits = e >= 1 && e <= 8;
    const all = (ultra() ? 2 : 1) * (fits ? [e, ...(w.colours ? f.sweep.slice(1).filter((x) => x >= 1.3 * e) : [])].reduce((s, x) => s + f.seconds * x + 10, 0) : 0);  // ultra: twice the lines
    row.querySelector(".time").textContent = fits ? `${Math.floor(all / 60)}:${String(Math.round(all % 60)).padStart(2, "0")}` : "–";
    row.querySelector(".one").disabled = !fits || !!snap?.busy;
    row.classList.toggle("out", !w.exposure);
    if (!w.exposure) return;
    if (!fits) { bad = true; return; }
    seconds += all;
    n += 1;
  });
  const have = new Set(snap?.scanned?.[ultra() ? "7200" : half() ? "1800" : "3600"] || []), again = [];
  plan.frames.forEach((f, i) => {  // rows chosen for Scan that were scanned already in this strip: the pass replaces them
    const mark = have.has(f.number) && picks[i].exposure >= 1;
    frameRows()[i].classList.toggle("scanned", have.has(f.number));
    frameRows()[i].querySelector(".pick").title = have.has(f.number) ? `Show frame ${f.number}. Scanned in this strip: a new scan replaces it` : `Show frame ${f.number}`;
    if (mark) again.push(f.number);
  });
  const warn = $("sc-replace");
  warn.hidden = !again.length;
  warn.textContent = !again.length ? "" : again.length > 1 ? `Frames ${again.join(", ")} are scanned: they will be replaced` : `Frame ${again[0]} is scanned: it will be replaced`;
  warn.title = "Frames of this strip that were scanned before and are chosen again: the new scan replaces only these, the other frames stay";
  $("sc-frames-note").textContent = bad ? "Exposure: 1 to 8" : n ? `${n} frame${n > 1 ? "s" : ""}, ~${Math.ceil(seconds / 60)} min` : "None chosen";
  $("sc-frames-go").disabled = stopper() === "sc-frames-go" ? false : bad || !n || !!snap?.busy;
}
// What the person chose for the frames of a preview stays through the reloads of the page (a scan reloads it).
// A new preview of the same film (as many frames) keeps the ticks and OptiScan, and an exposure set by hand; an
// exposure left as advised follows the new preview's advice.
const keepPicks = () => {
  if (!plan) return;
  const rows = frameRows();
  sessionStorage.setItem("optiscan-frame-picks", JSON.stringify({ name: plan.name,
    picks: wanted().map((w, i) => ({ ...w, set: +rows[i].querySelector(".exp").value, own: +rows[i].querySelector(".exp").value !== plan.frames[i].advised })) }));
};
function restorePicks() {
  let was = null;
  try { was = JSON.parse(sessionStorage.getItem("optiscan-frame-picks")); } catch (e) { /* none */ }
  if (!was || was.picks?.length !== plan.frames.length) return;
  const same = was.name === plan.name;
  frameRows().forEach((r, i) => {
    const w = was.picks[i], box = r.querySelector(".colours");
    r.querySelector(".on").checked = !!w.exposure;
    if (w.set && (same || w.own)) r.querySelector(".exp").value = w.set;
    else if (w.exposure && same) r.querySelector(".exp").value = w.exposure;
    if (!box.disabled) box.checked = !!w.colours;
  });
}
// Before a preview the table is there already, with nothing to choose yet: the section never comes and goes.
const HEAD = `<div class="frame-head"><span class="wide">Frame</span><span title="Exposure of the frame's pass, 1 to 8, tenths allowed">Exposure</span>`
  + `<span title="OptiScan: more passes at longer exposures for green and blue, joined into one">OptiScan</span><span title="How long the frame takes with these choices">Time</span><span></span></div>`;
function emptyTable() {
  const list = $("sc-frame-list");
  list.innerHTML = HEAD + Array.from({ length: 6 }, (_, i) => `<div class="frame-row out empty"><input type="checkbox" class="on" disabled><button class="pick" disabled>${i + 1}</button>`
    + `<input type="number" class="exp" disabled placeholder="–"><label class="os"><input type="checkbox" class="colours" disabled data-none="1"></label><span class="time">–</span><button class="one" disabled>&#9654;</button></div>`).join("");
  $("sc-frames").querySelector("h3").textContent = "Frames";
  $("sc-frames-note").textContent = "Preview finds the frames";
  $("sc-replace").hidden = true;
  for (const id of ["sc-frames-go", "sc-frames-best", "sc-frames-colours"]) $(id).disabled = true;
}
async function loadPlan() {
  try { plan = (await get("/api/scanner/plan")).data; } catch (e) { plan = null; }
  if (!plan || plan.error || !plan.frames?.length) { plan = null; emptyTable(); return; }
  const list = $("sc-frame-list");
  list.replaceChildren();
  // a table: a row per frame, a column per choice, and a button that scans that frame alone
  list.insertAdjacentHTML("beforeend", HEAD);
  for (const f of plan.frames) {
    const row = document.createElement("div");
    row.className = "frame-row";
    row.dataset.n = f.number;
    const more = f.sweep.slice(1);
    row.innerHTML = `<input type="checkbox" class="on" checked title="Scan frame ${f.number} with Scan">`
      + `<button class="pick" title="Show frame ${f.number}">${f.number}</button>`
      + `<input type="number" class="exp" min="1" max="8" step="0.1" value="${f.advised}" title="Exposure of frame ${f.number}, 1 to 8, tenths allowed. The preview advises ${f.advised}: the longest its film takes in all three colours (red ${f.limits[0]}, green ${f.limits[1]}, blue ${f.limits[2]})">`
      + `<label class="os" title="OptiScan: after the pass at this exposure, ${more.length ? `pass the frame again at ${more.join(" and ")} for green and blue` : "nothing more: no colour of this frame takes a longer pass"}, and join the passes"><input type="checkbox" class="colours"${more.length ? "" : ' disabled data-none="1"'}></label>`
      + `<span class="time"></span>`
      + `<button class="one" title="Scan frame ${f.number} alone, now, with the exposure and OptiScan of this row: added to the last scan of frames of this film, the frames scanned before stay">&#9654;</button>`;
    for (const input of row.querySelectorAll("input")) input.oninput = () => { framesNote(); keepPicks(); };
    row.querySelector(".pick").onclick = () => document.querySelector(`#strip-box .win[data-label="${f.number}"]`)?.click();  // the frame of that number on the film
    row.querySelector(".one").onclick = () => scanFrames(f.number);
    list.append(row);
  }
  restorePicks();
  job.done = new Set();  // a new plan: the marks of the job before do not belong to it
  markFrames(null);
  const head = $("sc-frames").querySelector("h3"), at = `${plan.name.slice(9, 11)}:${plan.name.slice(11, 13)}`;
  head.textContent = plan.kept ? `Frames ${at}` : "Frames";  // short: the buttons beside it take most of the panel's width
  head.title = `${head.dataset.tip || head.title || ""}`.replace(/ The preview of .*$/, "") + (plan.kept ? ` The preview of ${at}.` : "");
  framesNote();
  paintButtons();
}
emptyTable();
loadPlan();
$("sc-frames-best").onclick = () => { frameRows().forEach((r, i) => { r.querySelector(".exp").value = plan.frames[i].advised; r.querySelector(".on").checked = true; }); framesNote(); keepPicks(); };
$("sc-frames-colours").onclick = () => {
  const boxes = frameRows().map((r) => r.querySelector(".colours")).filter((b) => !b.disabled), all = boxes.every((b) => b.checked);
  for (const b of boxes) b.checked = !all;
  framesNote();
  keepPicks();
};
// The chosen frames, or frame `only` alone (the button of its row), with the choices of the rows.
function scanFrames(only, preview) {
  if (!plan || snap?.busy) return;
  const picks = wanted().map((w, i) => (only == null || plan.frames[i].number === only ? w : { ...w, exposure: 0 }));
  if (only != null) {  // the row's own choice, ticked or not
    const i = plan.frames.findIndex((f) => f.number === only);
    picks[i] = { ...picks[i], exposure: Math.round(10 * +frameRows()[i].querySelector(".exp").value) / 10 };
    if (!(picks[i].exposure >= 1 && picks[i].exposure <= 8)) return;
  }
  starter = preview ? "sc-preview" : "sc-frames-go";
  resetLive();
  if (preview && picks.some((w) => w.exposure && !(w.exposure >= 1 && w.exposure <= 8))) return;
  press("frames", { name: plan.name, frames: picks, mirror: mirror(), ...(preview ? { preview: true } : { ultra: ultra(), half: half() }) });
}
$("sc-frames-go").onclick = (e) => { if (e.detail > 1) return; if (stopper() === "sc-frames-go") stopNow(); else scanFrames(); };
window.addEventListener("optiscan:frame", (e) => { 
  const same = document.querySelectorAll("#strip-box .win").length === frameRows().length;  // a scan of some frames only numbers them anew
  for (const r of frameRows()) r.classList.toggle("shown", same && +r.dataset.n === e.detail?.frame);
});
$("sc-eject").onclick = () => (STOPPABLE.includes(snap?.busy) ? stopNow(snap.busy === "scan") : press("eject"));  // during a scan: stop it, the holder then comes out (once the job is done if no pass reads)

// The person's choices are the defaults from then on: kept with the other choices, put back on load.
const FIELDS = { dpi: "sc-dpi", side: "sc-side" };
const kept = { ...pref("scanner", {}) };
if (kept.width === "half" || kept.width === "ultra") kept.dpi = kept.width === "ultra" ? "7200" : "1800";  // the Sensor choice of before
delete kept.width;
for (const [key, id] of Object.entries(FIELDS)) {
  if (kept[key] != null && [...$(id).options].some((o) => o.value === String(kept[key]))) $(id).value = String(kept[key]);
}
for (const [key, id] of Object.entries(FIELDS)) {
  $(id).addEventListener("change", () => {
    kept[key] = $(id).value;
    setPref("scanner", { ...kept });
  });
}

// What the three free buttons on the scanner do (its Eject button always ejects); set in the settings window.
const BUTTON_DEFAULTS = { positive: "preview", negative: "scan", custom: "none" };
const buttonActions = () => ({ ...BUTTON_DEFAULTS, ...pref("buttons", {}) });
for (const name of Object.keys(BUTTON_DEFAULTS)) {
  const select = $(`sc-button-${name}`);
  select.value = buttonActions()[name];
  select.onchange = () => setPref("buttons", { ...buttonActions(), [name]: select.value });
}
// The film side turns the opened scan over at once (the server keeps it in the scan's scan.json); during a
// pass it only turns the live strip.
$("sc-side").onchange = async () => {
  redrawLive();
  if (!opened || snap?.busy) return;
  await post("/api/open", { ...opened, mirror: mirror() });
  location.reload();
};

// One choice of resolution: Ultra 7200 (both rows of the sensor kept, 7200 along), 3600 (both rows averaged, the
// normal scan), 1800 (the 3600 scan with its pairs of lines averaged too). Every one reads both rows at 3600 or 7200.
const ultra = () => $("sc-dpi").value === "7200";
const half = () => $("sc-dpi").value === "1800";
$("sc-dpi").addEventListener("change", framesNote);  // the frames scanned at another resolution are not replaced

// ---------- the state ----------
let seenButton;  // the serial of the last press handled; the first snapshot only sets it
let msgSince = Date.now();  // when the line of the scanner last changed
const MSG_SECONDS = 20;  // how long an idle scanner's last line stays over the picture
function apply(s) {
  const before = snap;
  if (before?.busy && !s.busy) starter = null;
  snap = s;
  window.dispatchEvent(new CustomEvent("optiscan:snapshot", { detail: s }));
  if (seenLast === undefined) seenLast = s.last_scan;
  if (before && s.loads !== before.loads) loadPlan();  // a holder loaded again: the frames of the open preview may be of other film
  const busy = s.busy;
  const status = $("sc-status");
  const shown = JSON.stringify([s.connected, s.holder, s.kind]);
  const redraw = shown !== status.dataset.shown;  // every half second the same answer: leave the page alone
  status.dataset.shown = shown;
  if (redraw) status.replaceChildren();
  // two answers, yes or no, then at most one short line: what is going on, or what went wrong (the 8300i: its holder
  // is pushed by hand and the scanner cannot tell whether it is in)
  const yn = (v) => (v === true ? ["Yes", "yes"] : v === false ? ["No", "no"] : ["?", ""]);
  const answers = [["Connected", !!s.connected], ["Holder in", s.connected ? s.holder : s.holder === false ? false : null]];
  for (const [label, v] of s.kind === "8300i" ? answers.slice(0, 1) : answers) {
    const row = document.createElement("div"), [text, cls] = yn(v);
    row.className = `yn ${cls}`;
    row.textContent = label;
    row.title = `${label}: ${text}`;
    if (redraw) status.append(row);
  }
  // the one line of what went on (or wrong) shares a place of fixed height with the activity of a job (#sc-slot), so
  // nothing below moves when either comes or goes
  const line = s.error ? s.error.text : s.message || "", msg = $("sc-msg");
  if (msg.textContent !== line) { msg.textContent = line; msg.title = line; msgSince = Date.now(); }
  const old = !s.error && !busy && Date.now() - msgSince > MSG_SECONDS * 1000;
  msg.className = `text ${s.error ? "err" : "note"}`;
  const p = s.pass;
  if ($("sc-progress").textContent) $("sc-progress").textContent = "";  // what it showed is in the activity block now
  showActivity(s, before);
  dropPreview(s, before);
  msg.hidden = !$("sc-activity").hidden || old;
  framesNote();
  if (plan) for (const s of document.querySelectorAll("#sc-frame-list input, #sc-frames-best, #sc-frames-colours")) s.disabled = !!busy || s.dataset.none === "1";
  for (const id of ["connect", "preview"]) $(`sc-${id}`).disabled = !!busy && stopper() !== `sc-${id}`;
  // Eject during a pass stops it and brings the holder out (the Stop of Preview and Scan keeps it inside); a load or
  // a calibration it only stops, and says so
  const stop = STOPPABLE.includes(busy), eject = $("sc-eject"), word = stop && busy !== "scan" ? "Stop" : "Eject";
  eject.disabled = !!busy && !stop;
  if (eject.textContent !== word) eject.textContent = word;
  nextStep();
  paintButtons();
  for (const id of ["sc-dpi", "sc-side"]) $(id).disabled = !!busy;
  // The raw rows show while a pass runs, and stay after one that ended with nothing to open (stopped, cancelled); a
  // finished scan is opened, and its strip with the frame boxes takes the place back (the cut table needs them).
  const opening = !busy && before?.busy === "scan" && s.last_scan && s.last_scan !== seenLast && !s.error;  // the page is about to load anew with this scan: the rows stay till then
  // The rows the page holds are those of one pass (pass.id). A pass that was asked for starts a moment after the
  // server says it is busy: rows pulled in between were the pass before's, and the new one's never came, no picture
  // and no line (the author, 2026-12-12). Rows of another pass are dropped here.
  if (p && Number.isFinite(p.id) && live.pass !== p.id) {
    Object.assign(live, { rows: [], shown: 0, revision: 0, edge: null, pass: p.id });
    if (live.canvas?.isConnected) redrawLive();
  }
  if (p && p.of_rows && (busy || s.error)) { showLive(); pullRows(); }
  else if (!busy && !opening && !inPlace) hideLive();
  placeLine();
  showWhere(s);
  dropPreview(s, before);
  $("sc-new-strip").disabled = !!busy;
  // a button on the scanner: the same as the page's own button, with the options the page shows
  const pressed = s.button?.serial ?? 0;
  if (seenButton !== undefined && pressed !== seenButton && !busy) {
    const action = s.button.name === "eject" ? "eject" : buttonActions()[s.button.name];
    const b = $({ eject: "sc-eject", preview: "sc-preview", scan: "sc-frames-go" }[action] || "");
    if (b && !b.disabled) setTimeout(() => b.click());
  }
  seenButton = pressed;
  if (opening) {
    seenLast = s.last_scan;
    pullRows().then(() => post("/api/open", { name: s.last_scan.split("/").pop() })).then(openInPlace).catch(() => location.reload());
  }
  show8(s, opening);
}

// The scan just made, into the page without loading it anew: the rows of the pass stay on the screen until the
// server has developed the frames and the picture of the pass has come, then the picture takes their place. Only
// the Scan window is brought up to date so; the other windows load anew when they are next shown (tabs.js).
async function openInPlace() {
  if (!$("app").classList.contains("tab-scan")) { location.reload(); return; }
  inPlace = true;
  try {
    for (;;) {
      const scan = await fetch("/api/scan").then((r) => r.json());
      if (scan.ready) break;
      if (scan.error) throw new Error(scan.error);
      $("sc-progress").textContent = scan.progress ? `${scan.progress.stage} (${scan.progress.done}/${scan.progress.total})` : "Opening the scan…";
      await new Promise((r) => setTimeout(r, 400));
    }
    const img = $("strip-img"), before = img.getAttribute("src");
    window.dispatchEvent(new Event("optiscan:opened"));
    const until = performance.now() + 6000;  // the picture of the new scan has come (or never will): then the rows go
    while (performance.now() < until && (img.getAttribute("src") === before || !img.complete || !img.naturalWidth)) await new Promise((r) => setTimeout(r, 40));
    window.optiscanStale = "scan";
    loadPlan();  // the frame table and the list of scans, as a page loaded anew has them
    loadList().catch(() => {});
  } finally {
    inPlace = false;
    hideLive();
  }
}
let inPlace = false;  // the scan just made is being opened: the rows stay

function schedule(force) {
  clearTimeout(timer);
  if (!force && !started && !snap?.connected && !snap?.busy) return;  // before the first Connect the page asks nothing
  timer = setTimeout(poll, snap?.busy || snap?.holder ? 500 : 3000);  // with a holder in, the scanner's buttons are listened to
}
async function poll() {
  try {
    apply((await get("/api/scanner")).data);
  } catch (e) { /* the server is gone; try again */ }
  schedule(true);
}

// ---------- what is happening: the activity block, the frame table, the sensor's line ----------
const STAGES = { connecting: "Connecting", starting: "Starting up", loading: "Loading the holder", calibrating: "Calibrating",
  moving: "Moving to the frame", pass: "Scanning", returning: "Returning the holder", joining: "Joining the passes", ejecting: "Ejecting" };
const BUSY_STAGE = { prepare: "connecting", load: "loading", calibrate: "calibrating", scan: "pass", eject: "ejecting", frames: "pass" };
const BUSY_TEXT = { prepare: "Preparing the scanner", load: "Loading the holder", calibrate: "Calibrating", scan: "Scanning", eject: "Ejecting the holder", frames: "Scanning the frames" };
const mmss = (t) => `${Math.floor(t / 60)}:${String(Math.round(t % 60)).padStart(2, "0")}`;
const job = { active: false, done: new Set(), order: [], rate: null };
function newJob() {
  job.done = new Set();
  job.order = [];
  job.rate = null;
  markFrames(null);
}
// The frame table: the row being scanned is `now`, the ones finished in this job `done`.
function markFrames(now) {
  for (const r of frameRows()) {
    const n = +r.dataset.n;
    r.classList.toggle("now", n === now);
    r.classList.toggle("done", n !== now && job.done.has(n));
  }
}
// Lines per second, smoothed; the estimate shows only once the rate has held for a few seconds.
function estimate(p) {
  const t = performance.now() / 1000;
  let r = job.rate;
  if (!r || p.got < r.got || p.total !== r.total) r = job.rate = { total: p.total, t0: t, got0: p.got, t, got: p.got, ema: 0, steady: 0 };
  const dt = t - r.t;
  if (dt >= 0.3 && p.got > r.got) {
    const inst = (p.got - r.got) / dt;
    const prev = r.ema;
    r.ema = prev ? 0.85 * prev + 0.15 * inst : inst;
    r.steady = prev && Math.abs(inst - prev) < 0.25 * prev ? r.steady + dt : 0;
    r.t = t;
    r.got = p.got;
  } else if (dt >= 0.3 && p.got === r.got) { r.steady = 0; r.t = t; }
  if (r.steady < 4 || !r.ema || t - r.t0 < 5 || p.got >= p.total) return null;
  return (p.total - p.got) / r.ema;
}
function showActivity(s, before) {
  const box = $("sc-activity"), p = s.pass, a = s.activity || null;
  const busy = s.busy;
  if (busy && !before?.busy) newJob();
  if (!busy && !a) {
    if (job.active) {  // the job has ended: its last frame is done too
      const last = before?.activity?.frame ?? before?.pass?.frame;
      if (last != null && before?.pass?.frames_total && !s.error) job.done.add(last);
      job.active = false;
      markFrames(null);
    }
    box.hidden = true;
    return;
  }
  job.active = true;
  if (!box.firstChild) {
    box.innerHTML = `<div class="act-head"><i class="act-dot"></i><b class="act-stage"></b><span class="act-clock"></span></div>`
      + `<div class="act-text"></div><div class="act-bar"><i></i></div><div class="act-meta"><span class="act-pct"></span><span class="act-eta"></span></div>`
      + `<div class="act-steps"></div>`;
  }
  box.hidden = false;
  const stage = a?.stage || BUSY_STAGE[busy] || (p ? "pass" : "starting");
  const text = a?.text || (stage === "pass" && p?.frames_total ? `Frame ${p.frame}, exposure ${p.exposure}` : BUSY_TEXT[busy] || "Working");
  const total = p?.total || 0, got = p?.got || 0;
  const q = (sel) => box.querySelector(sel);
  const set = (el, v) => { if (el.textContent !== v) el.textContent = v; };
  box.dataset.stage = stage;
  set(q(".act-stage"), STAGES[stage] || stage);
  set(q(".act-text"), text);
  const seconds = a?.seconds ?? p?.seconds;
  set(q(".act-clock"), Number.isFinite(+seconds) && seconds != null ? mmss(+seconds) : "");
  const bar = q(".act-bar");
  bar.classList.toggle("wait", !total);
  q(".act-bar i").style.width = total ? `${Math.min(100, (100 * got) / total)}%` : "";
  // the 8300i's scan says how far it is as a share (pyopticfilm's progress), not in lines
  set(q(".act-pct"), total ? `${Math.floor((100 * got) / total)} %` + (p?.unit === "share" ? "" : `, ${got} of ${total} lines`) : "");
  const left = total && stage === "pass" ? estimate(p) : null;
  set(q(".act-eta"), left != null ? `about ${left >= 90 ? `${Math.round(left / 60)} min` : `${Math.max(1, Math.round(left / 5) * 5)} s`} left` : "");
  // the frame being scanned, and the cells of the job: one per frame, the running one with its passes
  const n = a?.frames_total ?? p?.frames_total ?? 0, frame = a?.frame ?? p?.frame ?? null;
  if (n > 0 && frame != null && !job.order.includes(frame)) {
    if (job.order.length) job.done.add(job.order[job.order.length - 1]);
    job.order.push(frame);
  }
  const cur = Number.isFinite(a?.frame_index) ? a.frame_index : job.order.length;  // from 1
  const steps = q(".act-steps"), passes = a?.passes_of_frame > 1 ? a.passes_of_frame : 0, pass = Math.max(0, (a?.pass_of_frame ?? 1) - 1);  // the server counts the passes of a frame from 1
  const key = JSON.stringify([n, cur, passes, pass]);
  if (steps.dataset.key !== key) {
    steps.dataset.key = key;
    steps.replaceChildren();
    for (let i = 1; i <= n; i++) {
      const c = document.createElement("span");
      c.className = `step ${i < cur ? "done" : i === cur ? "run" : "next"}`;
      c.title = i < cur ? `Frame ${i} of ${n}: done` : i === cur ? `Frame ${i} of ${n}: ${passes ? `pass ${pass + 1} of ${passes}` : "scanning"}` : `Frame ${i} of ${n}: to come`;
      if (i === cur && passes) {
        for (let k = 0; k < passes; k++) {
          const pip = document.createElement("i");
          pip.className = k < pass ? "done" : k === pass ? "run" : "";
          c.append(pip);
        }
      }
      steps.append(c);
    }
  }
  steps.hidden = n < 2;
  markFrames(n > 0 ? frame : null);
  sensorStage = stage;
}
let sensorStage = "pass";
// The row of the live strip the scanner reads now: the newest row shown; in a later pass of a frame, whose rows are
// there already, and in a backward pass, which comes up the strip, the row the server tells (pass.at_fine).
// The rows themselves come by another request, after the snapshot that tells the row: a line put at the row told
// stood behind the picture (below it in a backward pass: the author, 2026-12-12). The line stands at the edge of
// the rows rewritten last (live.edge, pullChanges) when that is further on in the way the pass goes.
function sensorRow() {
  const at = snap?.pass?.at_fine;
  const back = !!snap?.pass?.backward;
  // A pass forward over rows that are there already (the frames of a strip scanned before it, kept in the same
  // picture) is told by the server too: the newest row shown is the end of those (the author, 2026-12-13).
  const over = Number.isFinite(snap?.pass?.fine_rows) && snap.pass.fine_rows > at + 2;
  if (!(back || over || (snap?.activity?.pass_of_frame ?? 1) > 1) || !Number.isFinite(at)) return live.shown;
  const edge = live.edge && live.edge.rows === live.rows && live.edge.back === back ? live.edge : null;
  const row = !edge ? at : back ? Math.min(at, edge.first) : Math.max(at, edge.last);
  return Math.max(0, Math.min(live.height, row));
}
// A thin line across the live strip where the scanner reads; dimmed while the holder moves. The Scan window draws
// the same line in its large picture (the event "optiscan:sensor").
function placeLine() {
  const el = live.line;
  if (!el) return;
  const on = !!snap?.busy && live.canvas?.isConnected && live.height > 0;
  el.hidden = !on;
  if (!on) { tell("optiscan:sensor", { on: false }); return; }
  const dim = sensorStage !== "pass" && sensorStage !== "calibrating", row = sensorRow();
  el.classList.toggle("dim", dim);
  el.style.top = `${Math.min(100, (100 * row) / live.height)}%`;
  tell("optiscan:sensor", { on: true, row, dim, back: !!snap?.pass?.backward });
}

// ---------- the live strip: the raw rows as the sensor gives them ----------
function showLive() {
  if (!live.canvas) {
    live.canvas = document.createElement("canvas");
    live.canvas.id = "live";
    live.ctx = live.canvas.getContext("2d");
  }
  const box = $("strip-box");
  if (!live.canvas.isConnected) box.append(live.canvas);
  box.classList.add("living");  // live.css: in the Scan window the raw rows stand in place of the strip and its frame boxes
  if (!live.line) {
    live.line = document.createElement("div");
    live.line.id = "sensor-line";
    live.line.hidden = true;
  }
  if (!live.line.isConnected) box.append(live.line);
  const h = snap.pass.of_fine || snap.pass.of_rows;  // the fine picture: the Scan window shows it large
  if (live.height !== h) {
    live.height = h;
    live.canvas.width = live.width;
    live.canvas.height = h;
    redrawLive();
  }
}
function hideLive() {
  live.canvas?.remove();
  if (live.line) live.line.hidden = true;
  $("strip-box").classList.remove("living");
}
function resetLive() {
  live.rows = [];
  live.shown = 0;
  live.height = 0;
  live.revision = 0;
  Object.assign(flow, { rate: 0, at: 0, acc: 0, batch: 0 });
  newJob();
  window.dispatchEvent(new CustomEvent("optiscan:pass-start"));  // a pass was asked for: what the snapshot still holds is the one before
}
window.addEventListener("optiscan:reset-live", resetLive);

// One fetch chain: new rows first, then the rows a later pass of a frame has rewritten (better green and blue).
// The snapshot calls it at its own pace (every half second); while rows keep coming, pullSoon calls it again every
// tenth of a second, so that a block of lines shows soon after the scanner delivered it.
let pulling = null;
function pullRows() {
  if (pulling) return pulling;
  pulling = (async () => {
    try {
      const rows = live.rows;
      const res = await fetch(`/api/scanner/strip?fine=1&since=${live.rows.length}`);
      if (rows !== live.rows) return;  // another pass began meanwhile
      const first = +res.headers.get("X-First"), n = +res.headers.get("X-Rows");
      const width = +res.headers.get("X-Width") || live.width;
      if (width !== live.width) { live.width = width; if (live.canvas) { live.canvas.width = width; redrawLive(); } }
      const all = new Uint16Array(await res.arrayBuffer());
      if (rows !== live.rows) return;
      if (first === live.rows.length && n) {
        const per = live.width * 3;
        for (let i = 0; i < n; i++) live.rows.push(all.subarray(i * per, (i + 1) * per));
        arrived(n);
      }
      const want = snap?.pass?.revision;  // absent on an old server: nothing to fetch
      if (Number.isFinite(want) && want > live.revision) await pullChanges(want);
    } finally { pulling = null; }
  })();
  return pulling;
}
async function pullChanges(want) {
  const held = live.revision, rows = live.rows;
  const res = await fetch(`/api/scanner/strip?fine=1&changed_after=${held}`);
  if (!res.ok || rows !== live.rows || held !== live.revision) return;  // a new pass began meanwhile
  const first = +res.headers.get("X-First"), n = +res.headers.get("X-Rows"), width = +res.headers.get("X-Width") || live.width;
  const revision = +res.headers.get("X-Revision");
  const all = new Uint16Array(await res.arrayBuffer());
  if (rows !== live.rows || held !== live.revision) return;
  live.revision = Number.isFinite(revision) && res.headers.has("X-Revision") ? revision : want;
  if (!n || width !== live.width || !Number.isFinite(first)) return;
  const per = live.width * 3, last = Math.min(first + n, live.rows.length);
  for (let i = first; i < last; i++) live.rows[i] = all.subarray((i - first) * per, (i - first + 1) * per);
  const seen = Math.min(last, live.shown);  // rewritten rows that show are painted at once; the others when their turn comes
  live.edge = { rows: live.rows, first, last, back: !!snap?.pass?.backward };  // where the pass is: sensorRow
  if (seen > first) { paint(first, seen); painted(first, seen); placeLine(); }
}
function painted(from, to) {
  tell("optiscan:live", { from, to, rows: live.rows.length, shown: live.shown, height: live.height, width: live.width });
}
let quick = 0;
function pullSoon() {
  if (quick || !snap?.busy || !live.canvas?.isConnected || performance.now() / 1000 - flow.at > 3) return;  // nothing for a few seconds: back to the snapshot's pace
  quick = setTimeout(() => { quick = 0; pullRows().then(pullSoon, pullSoon); }, 100);
}

// ---------- the reveal: the rows that arrived are shown one after another, not a batch at once ----------
// The scanner delivers blocks of lines and the page fetches them in batches; painted as they come the picture would
// grow in jumps. So a batch only extends live.rows, and every animation frame paints the next rows at the rate the
// rows arrive (rows per second, smoothed over about a second), a little faster the further behind it is: it stays
// about LAG seconds of rows behind what has arrived, and what is left when the pass ends follows within a moment.
// What is no pass arriving (the first batch, a page opened during a pass, a window that was hidden) is painted at once,
// and so is everything when the system asks for reduced motion.
const LAG = 0.2;
const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)");
const flow = { rate: 0, at: 0, acc: 0, batch: 0, t: 0, raf: 0 };
function arrived(n) {
  const t = performance.now() / 1000, dt = t - flow.at;
  if (flow.at && dt < 3) {
    const now = n / Math.max(0.05, dt);
    flow.rate = flow.rate ? flow.rate + (now - flow.rate) * (1 - Math.exp(-dt)) : now;
  }
  flow.at = t;
  flow.batch = n;
  if (!flow.raf) { flow.t = t; flow.raf = requestAnimationFrame(reveal); }
  else if (t - flow.t > 1) { cancelAnimationFrame(flow.raf); reveal(t * 1000); }  // no animation frames (the window is covered): the canvas is kept up all the same
  pullSoon();
}
function reveal(now) {
  flow.raf = 0;
  const t = now / 1000, dt = Math.min(0.1, Math.max(0, t - flow.t)), behind = live.rows.length - live.shown;
  flow.t = t;
  if (behind <= 0) { flow.acc = 0; return; }
  let n;
  if (calm?.matches || !flow.rate) n = behind;
  else if (behind > Math.max(8, 2 * flow.batch, 0.6 * flow.rate)) n = behind - Math.round(flow.rate * LAG);  // far behind: up to the place it would be at
  else {
    flow.acc += flow.rate * (0.5 + (0.5 * behind) / Math.max(1, flow.rate * LAG)) * dt;
    n = Math.min(behind, Math.floor(flow.acc));
    flow.acc -= n;
  }
  if (n > 0) {
    const from = live.shown;
    live.shown += n;
    paint(from, live.shown);
    painted(from, live.shown);
    placeLine();
  }
  if (live.shown < live.rows.length) flow.raf = requestAnimationFrame(reveal);
}

// Raw value / 65535 with a plain display gamma of 1/2.2: no inversion, no normalisation.
const LUT = Uint8ClampedArray.from({ length: 65536 }, (_, v) => 255 * Math.pow(v / 65535, 1 / 2.2));
function paint(from, to) {
  if (!live.ctx || !live.height) return;
  const w = live.width, flip = mirror();
  const img = live.ctx.createImageData(w, to - from);
  for (let y = from; y < to; y++) {
    const row = live.rows[y];
    for (let x = 0; x < w; x++) {
      const src = (flip ? w - 1 - x : x) * 3, o = ((y - from) * w + x) * 4;
      img.data[o] = LUT[row[src]]; img.data[o + 1] = LUT[row[src + 1]]; img.data[o + 2] = LUT[row[src + 2]]; img.data[o + 3] = 255;
    }
  }
  live.ctx.putImageData(img, 0, from);
}
function redrawLive() {
  if (!live.ctx || !live.height) return;
  live.ctx.fillStyle = "#1a1a1a";  // the part not yet scanned
  live.ctx.fillRect(0, 0, live.width, live.height);
  if (live.shown) { paint(0, live.shown); painted(0, live.shown); }
}

// ---------- start: one look at what the server stored; no scanner access ----------
loadList().catch(() => {});
get("/api/scanner").then(({ data }) => { apply(data); schedule(false); }).catch(() => {});

// The panel of the Scan tab: the scanner step by step, the scans made before, or the calibration; kept between starts.
{
  const SIDE = "optiscan-side", seg = document.getElementById("side-tabs");
  const set = (v) => {
    if (!seg.querySelector(`[data-v="${v}"]`)) v = "scanner";  // "more" of before: the scans and the calibration were one
    for (const name of ["scans", "calibration"]) document.getElementById("app").classList.toggle(`side-${name}`, v === name);
    for (const b of seg.querySelectorAll("button")) b.classList.toggle("on", b.dataset.v === v);
    try { localStorage.setItem(SIDE, v); } catch (e) {}
  };
  seg.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) set(b.dataset.v); });
  let v = "scanner";
  try { v = localStorage.getItem(SIDE) || v; } catch (e) {}
  set(v);
}
$("sc-dpi").addEventListener("change", framesNote);
