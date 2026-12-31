// The scanner section of the left column and the live strip. Talks to
// /api/scanner/* only; nothing is sent to the scanner except by a button.
// The live strip (the canvas #live) grows line by line: while a pass delivers rows they are fetched on a short cycle
// of their own and revealed row by row at the rate they arrive ("the reveal" below); the event "optiscan:live" says
// what was painted and how many rows show (`shown`).
// Which scanner answers decides what is shown: a 135's controls are the page's own; a 135i tells what it can be asked for
// (snapshot "limits"), a scanner whose holder is pushed by hand (an 8200i, an 8300i) what a frame can have ("offers").
import { openingAsked, openingOver } from "../shared/opening.js";
import { lastPart } from "../shared/paths.js";
import { pref, setPref } from "../shared/prefs.js";
import { action } from "../shared/settings.js";

const $ = (id) => document.getElementById(id);
const get = async (url) => {
  const res = await fetch(url);
  return { status: res.status, data: await res.json() };
};

const post = async (url, body) => {
  const res = await fetch(url, { method: "POST", body: JSON.stringify(body || {}) });
  return { status: res.status, data: await res.json() };
};

let snap = null, timer = 0, started = false, seenLast, seenFrames, opened = null;
const live = { canvas: null, ctx: null, rows: [], shown: 0, width: 121, height: 0, revision: 0, line: null, hand: false };  // rows: fetched; shown: how many of them are painted; hand: of a frame pushed by hand (showHand)
const tell = (name, detail) => window.dispatchEvent(new CustomEvent(name, { detail }));

// ---------- after an Eject: the preview is dropped, the scanned strip stays ----------
// When the holder comes out the frames of the preview and its picture go (the next step is Preview again); the scan
// open and the frames scanned so far stay, and the next scans add to them. New strip is the one way to an empty strip.
function dropPreview(s, before) {
  if (before && before.holder !== false && s.holder === false && !s.busy) {
    loadPlan();
    if (!starter) clearLive();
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
  const text = s.folder ? `${writing ? "Writing into" : "Last pass in"} ${lastPart(s.folder)}` : "";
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

// ---------- open a stored scan: the window "Open a scan", from the button at the top in every window ----------
// Until 2026-12-31 the list was a side tab of Scan, out of sight as soon as a scan was open.
const openAsk = $("open-ask");
const openFault = (text = "") => { $("open-error").textContent = text; $("open-error").hidden = !text; };
async function loadList() {
  const [list, current] = await Promise.all([fetch("/api/scans").then((x) => x.json()), fetch("/api/scan").then((x) => x.json())]);
  if (current.name) {
    opened = current.elsewhere ? { path: current.path } : { name: current.name };
    openScan = { hand: !!current.by_hand, mirror: !!current.mirror };
    putSide();
    if (current.elsewhere) list.unshift({ path: current.path, label: `${current.name} · elsewhere`, title: current.where });  // a folder that is not in the scans folder
  }
  $("scan-list").replaceChildren(...list.map((s) => {
    const row = document.createElement("button"), [when, ...more] = (s.label || `${s.name} · ${s.lines} lines`).split(" · ");
    const on = !!opened && (s.path ? s.path === opened.path : s.name === opened.name);
    const b = document.createElement("b"), what = document.createElement("span"), now = document.createElement("i");
    b.textContent = when;
    what.textContent = more.join(" · ");
    now.textContent = on ? "open now" : "";
    row.title = s.title || s.name;
    row.className = `${on ? "on" : ""}${more.includes("preview") ? " slight" : ""}`;
    row.append(b, what, now);
    row.onclick = () => openChosen(s);
    if (on) $("film-scan").textContent = s.label || s.name;  // Film in the Edit window: which scan this is
    return row;
  }));
  if (!list.length) $("scan-list").textContent = "There are no scans here yet.";
}
$("open-scan").onclick = async () => {
  openFault();
  if (!openAsk.open) openAsk.showModal();
  await loadList().catch(() => openFault("The list did not come: OptiScan does not answer."));  // some may have been made or removed meanwhile
  ($("scan-list").querySelector(".on") || $("scan-list").querySelector("button") || $("open-close")).focus();
};
$("open-close").onclick = () => openAsk.close();
// A scan that was opened and cannot be read: only Edit has a line for it, and one may be in any window.
window.optiscanOpenFault = (text) => { $("open-scan").onclick(); openFault(`The scan could not be read: ${text}`); };
openAsk.addEventListener("click", (e) => { if (e.target === openAsk && !$("open-folder").disabled) openAsk.close(); });  // beside the window; not while the system asks
async function openChosen(s) {
  openAsk.close();
  openingAsked(s.label || s.name);
  const { status, data } = await openOnServer(s.path ? { path: s.path } : { name: s.name }).catch((e) => ({ status: 503, data: { error: `The scan was not opened: ${e.message}` } }));  // the corrections of the scan on screen are kept first
  if (status >= 400) {  // the one on screen stays
    openingOver();
    openFault(data?.error || "Could not open that scan");
    openAsk.showModal();
    window.dispatchEvent(new Event("optiscan:opened"));
    return;
  }
  goOn();
}
// The page anew with the scan. It opens in the window one is in. In Edit when that is Dust, which can only be shown once a frame is
// there, and for a TIFF Pack (`pack`) asked for in Scan: there is nothing to scan of it.
function goOn(pack = false) {
  if (tabNow() === "dust" || (pack && tabNow() === "scan")) sessionStorage.setItem("optiscan-tab", "edit");
  location.reload();
}
window.addEventListener("optiscan:scans", () => loadList().catch(() => {}));  // some were removed (room.js)
// Any folder with a pass.raw, or a TIFF Pack, of which the server makes a scan (some seconds for a large one): it asks the
// system for it. A cancelled dialog changes nothing.
for (const [id, url, then] of [["open-folder", "/api/open-folder", () => goOn()], ["open-pack", "/api/open-pack", () => goOn(true)]]) {
  $(id).onclick = async () => {
    openFault();
    await window.optiscanSave?.();
    for (const b of openAsk.querySelectorAll("button")) b.disabled = true;  // the dialog of the system stands over the window
    const { status, data } = await post(url, {}).catch((e) => ({ status: 503, data: { error: e.message } }));
    for (const b of openAsk.querySelectorAll("button")) b.disabled = false;
    if (data?.cancelled) return;
    if (status >= 400) { openFault(data?.error || "Could not open that"); return; }
    openAsk.close();
    openingAsked();
    then();
  };
}
openAsk.addEventListener("cancel", (e) => { if ($("open-folder").disabled) e.preventDefault(); });  // Esc while the system asks: its answer is still to come
// Where the scans are kept (the folder is chosen in the Settings menu of the Mac app).
fetch("/api/scans/folder").then((x) => x.json()).then((f) => {
  $("scan-folder").textContent = `Kept in ${f.path}`;
  if (f.problem) $("scan-folder").textContent = `Cannot list the scans in ${f.path} (${f.problem}). On a Mac: System Settings, Privacy & Security, Files and Folders, allow OptiScan 135 the folder.`;
}).catch(() => {});

// ---------- the buttons ----------
const STOPPABLE = ["load", "prepare", "scan", "calibrate"];
// The button that started the work is its Stop while a pass runs (Preview, or the scan button of the frames).
let starter = null;
const stopper = () => (snap?.busy === "scan" ? starter || (snap.pass?.dpi === 300 || !plan ? "sc-preview" : "sc-frames-go") : null);
const stopNow = (eject = false) => press("cancel", { eject });  // the pass stops and the holder comes home and stays inside; with `eject` it then comes out
// Words and hints are written only when they change: the scanner is asked twice a second, and a hint written anew takes
// the place of the one on the screen (tips.js keeps the page's own in data-tip and drops the title).
const put = (el, text) => { if (el.textContent !== text) el.textContent = text; };
const say = (el, text) => { if ((el.getAttribute("title") ?? el.dataset.tip ?? "") !== text) { el.title = text; if (!text) delete el.dataset.tip; } };
const of135 = () => !snap?.key || snap.key === "135";
// Stop was pressed and the pass goes on: a 135i brings the holder home in it, an 8200i its carriage. The line of the job says so
const stopWaits = () => !!snap?.stopping && !of135();
function paintButtons() {
  const stop = stopper(), pre = $("sc-preview"), go = $("sc-frames-go");
  for (const [b, word] of [[pre, plan ? "Preview again" : "Preview"], [go, "Scan"]]) {
    const on = stop === b.id, text = on ? (stopWaits() ? "Stopping…" : "Stop") : word;
    b.dataset.title ??= b.title || b.dataset.tip || "";
    put(b, text);
    if (on && stopWaits()) b.disabled = true;
    say(b, on ? "Stop the pass: the holder comes home and stays inside (a pass running backward to the home sensor stops where it is; the message then says how to get the holder out). Eject stops the scan and brings the holder out" : b.dataset.title);
  }
}
// The side of the film: of the scan on screen, when it is one of the connected scanner's kind; else the side last chosen
// for that kind. At first a 135's film lies emulsion up and an 8200i's emulsion down. The picture of either has to be turned
// over then: the pass of an 8200i comes the other way round (an owner's film with writing on its edge, issue 15, 2026-12-22).
let openScan = null;  // {hand: made by an 8200i or 8300i, mirror}
const byHand = () => (snap?.key ? !!snap.by_hand : !!openScan?.hand);  // the scanner that answered last is remembered while it is off
const sideOf = (turned, hand) => (turned !== hand ? "up" : "down");
const mirror = () => $("sc-side").value === sideOf(true, byHand());
function putSide() {
  const hand = byHand(), last = (hand ? kept.sideByHand : kept.side) ?? (hand ? "down" : "up");
  $("sc-side").value = openScan && openScan.hand === hand ? sideOf(openScan.mirror, hand) : last;
}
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
  if (plan && !e.altKey && wanted().some((w) => w.exposure >= 1 && w.exposure <= most())) { scanFrames(null, true); return; }
  resetLive();
  press("scan", { dpi: 300, exposure: 1, mirror: mirror() });  // one row of the sensor
};
// ---------- an OpticFilm 8200i or 8300i: the holder pushed by hand, a frame at a time (Station.frame) ----------
// Preview: the frame in the window at 600 dpi, a scan of its own. Scan frame: the frame at the resolution and exposure
// chosen, added to the scan of this film. While a pass runs, the button that started it is its Stop.
// The resolutions, the longest exposures and the seconds are the scanner's own (snapshot "offers").
let handStarter = null, handSeen = {};
function frame(options, id) {
  if (snap?.busy === "scan") { stopNow(); return; }
  handStarter = id;
  resetLive();
  press("frame", { ...options, mirror: mirror() });
}
$("sc-hand-preview").onclick = () => frame({ dpi: 600, exposure: 1 }, "sc-hand-preview");
$("sc-hand-scan").onclick = () => {
  const { dpi, exposure, colours } = handChoice();
  frame({ dpi, exposure: exposure ?? "auto", colours }, "sc-hand-scan");
};
// What the Frame section asks for. The exposure field is empty for Auto; a number typed holds for the next frame only,
// as the exposure is the frame's own.
function handChoice() {
  const dpi = +$("sc-hand-dpi").value, typed = $("sc-hand-exp").value.trim(), most = snap?.offers?.longest?.[dpi] ?? 8;
  return { dpi, most, exposure: typed === "" ? null : Math.min(most, Math.max(1, Math.round(10 * +typed) / 10)), colours: dpi <= 3600 && $("sc-hand-colours").checked };
}
const LOUD = 3;  // an 8200i: its carriage then goes in single steps that are heard (issue 15: 3.7 and 6.8 on an owner's)
const AROUND = 9;  // seconds of what comes before and after the lines of a pass (the owners' logs, issues 15 and 16)
let offered = "";
// Said once the scanner is ready: only the 135 is the author's own, the others ran on a scanner or two of their owners
const experimental = (s, line) => (!s.error && !s.busy && s.key && s.key !== "135" && line.startsWith("Ready") ? ` Experimental on this model (${s.key}): stay beside the scanner.` : "");
// The choices of the Frame section as the scanner connected has them; what no recording of it has is said in the hint
function applyOffers(offers) {
  const key = JSON.stringify(offers);
  if (!offers || key === offered) return;
  offered = key;
  const select = $("sc-hand-dpi"), dpis = [...offers.dpis].sort((a, b) => b - a);
  select.replaceChildren(...dpis.map((dpi) => new Option(String(dpi), String(dpi))));
  select.value = dpis.includes(+kept.handDpi) ? kept.handDpi : "3600";
  const untried = dpis.filter((dpi) => offers.not_recorded?.[dpi]), slow = offers.seconds[7200] / offers.seconds[3600];
  say(select.parentElement, "The resolution of the frame." + (slow ? ` 7200 takes about ${Math.round(slow)} times as long as 3600.` : "")
    + (untried.length ? ` ${untried.join(" and ")}: not tried on this scanner yet.` : ""));
  const longest = Math.max(...Object.values(offers.longest)), less = dpis.filter((dpi) => offers.longest[dpi] < longest).map((dpi) => `${offers.longest[dpi]} at ${dpi} dpi`);
  say($("sc-hand-exp").parentElement, `How long each line is read, 1 to ${longest}${less.length ? ` (${less.join(", ")})` : ""}, tenths allowed. Empty: Auto, the longest the film of this frame takes in all three colours, from its preview, or from a quick pass made first`);
}
function handNote() {
  const { dpi, most, exposure, colours } = handChoice(), a = snap?.advice, field = $("sc-hand-exp"), offers = snap?.offers;
  if (!offers) return;
  field.max = most;
  field.placeholder = a ? `Auto (${Math.min(most, a.advised)})` : "Auto";
  $("sc-hand-colours").disabled = !!snap?.busy || dpi > 3600;
  const e = exposure ?? (a ? Math.min(most, a.advised) : null);
  let text;
  if (e === null) text = "No preview of this frame: a quick pass finds its exposure first.";
  else {
    const passes = [e, ...(colours && a ? a.sweep.filter((x) => x >= 1.3 * e) : [])];
    const infrared = pref("infrared", true) !== false && !$("app").classList.contains("next-bw");  // as scanner.infrared_wanted
    const seconds = passes.reduce((s, x) => s + offers.seconds[dpi] * x + AROUND, 0) + (infrared && !snap.infrared_ready ? offers.infrared_seconds + AROUND : 0);
    text = `${passes.length > 1 ? `Passes at ${passes.join(", ")}` : `Exposure ${e}`}: about ${seconds < 90 ? `${Math.round(seconds / 5) * 5} s` : `${(seconds / 60).toFixed(1)} min`}${!infrared ? "" : snap?.infrared_ready ? ", infrared is there from the preview" : " with infrared"}.`;
    if (a && e > a.advised) text += ` Above ${a.advised} the thinnest places are cut off.`;
    if (snap.key === "8200i" && Math.max(...passes) > LOUD) text += ` The motor is loud above exposure ${LOUD}.`;
  }
  if ($("sc-hand-note").textContent !== text) $("sc-hand-note").textContent = text;
}
for (const id of ["sc-hand-dpi", "sc-hand-exp", "sc-hand-colours"]) $(id).addEventListener("input", handNote);
for (const id of ["sc-hand-dpi", "sc-hand-colours"]) $(id).addEventListener("change", () => {  // the page loads anew after every frame
  Object.assign(kept, { handDpi: $("sc-hand-dpi").value, handColours: $("sc-hand-colours").checked });
  setPref("scanner", { ...kept });
});
// What a scanner fed by hand has not: Eject, the 135's preview of a strip, its frames and its resolutions; what it has: the Frame section
function applyHand(s) {
  const hand = !!s.by_hand;
  $("app").classList.toggle("by-hand", hand);  // style.css hides the 135's controls and shows #sc-hand
  $("sc-buttons-strip").hidden = hand;  // the settings window: the buttons of the scanner that answered
  $("sc-buttons-hand").hidden = !hand;
  if (!hand) return;
  applyOffers(s.offers);
  const busy = s.busy, ready = !!s.connected && s.holder === true;
  if (!busy) handStarter = null;
  else if (!handStarter && s.activity?.stage === "infrared") handStarter = "sc-hand-preview";  // the page was loaded anew meanwhile
  for (const [id, word] of [["sc-hand-preview", "Preview"], ["sc-hand-scan", "Scan frame"]]) {
    const b = $(id), stop = busy === "scan" && handStarter === id, text = !stop ? word : stopWaits() ? "Stopping…" : "Stop";
    put(b, text);
    b.disabled = busy ? !stop || stopWaits() : !ready;
  }
  for (const id of ["sc-hand-dpi", "sc-hand-exp"]) $(id).disabled = !!busy;
  if (s.last_scan !== handSeen.scan || s.last_frames !== handSeen.frames) {  // a frame was scanned: the number typed was for that one
    if (handSeen.scan !== undefined) $("sc-hand-exp").value = "";
    handSeen = { scan: s.last_scan, frames: s.last_frames };
  }
  handNote();
}
// ---------- frame by frame: after a preview, an exposure for each frame it found ----------
// A row per frame: whether it is scanned, its exposure (a number, tenths allowed) and OptiScan: after the pass at
// that exposure, which is as long as red can take, the frame is passed again at the longer exposures green and blue
// can take, and the passes are joined so that every colour has its own light.
let plan = null;
const most = () => plan?.longest_exposure ?? 8;  // the longest exposure a frame may be asked for
const frameRows = () => [...document.querySelectorAll("#sc-frame-list .frame-row")];
const wanted = () => frameRows().map((r) => ({
  exposure: r.querySelector(".on").checked ? Math.round(10 * +r.querySelector(".exp").value) / 10 : 0,
  colours: r.querySelector(".colours").checked,
}));
// One orange button, the next thing to do: Connect till the scanner is ready with a holder in, then Preview till the
// frames are found, then Scan. A holder of a 135i left deep inside comes out by an inch a press: then it is Eject
const comesOut = () => !!snap?.inside && !of135();
const holderIn = () => !!snap?.connected && snap.holder === true && !comesOut();  // a pass can be asked for
function nextStep() {
  const ready = holderIn(), running = snap?.busy === "scan";  // while a pass runs there is no next step: the button is its Stop
  if (snap?.by_hand) {  // an 8200i: Connect, then Scan frame for every frame the holder is pushed to
    for (const id of ["sc-connect", "sc-preview", "sc-frames-go", "sc-hand-scan"]) $(id).classList.toggle("primary", !running && id === (ready ? "sc-hand-scan" : "sc-connect"));
  }
  const next = comesOut() ? "sc-eject" : !ready ? "sc-connect" : !plan ? "sc-preview" : "sc-frames-go";
  if (!snap?.by_hand) for (const id of ["sc-connect", "sc-eject", "sc-preview", "sc-frames-go"]) $(id).classList.toggle("primary", !running && id === next);
  const connect = $("sc-connect"), word = ready ? "Connected" : "Connect";
  connect.classList.toggle("ready", ready);
  if (connect.textContent !== word) {
    connect.textContent = word;
    connect.title = ready ? "The scanner is ready with a holder in. Press to read the scanner again"
      : "Connect: starts the scanner and waits for the holder to be pushed in";
  }
}
function framesNote() {
  nextStep();
  if (!plan) return;
  const picks = wanted();
  let seconds = 60, n = 0, bad = false;
  plan.frames.forEach((f, i) => {
    const w = picks[i], row = frameRows()[i];
    const e = Math.round(10 * +row.querySelector(".exp").value) / 10, fits = e >= 1 && e <= most();
    const all = (ultra() ? 2 : 1) * (fits ? [e, ...(w.colours ? f.sweep.slice(1).filter((x) => x >= 1.3 * e) : [])].reduce((s, x) => s + f.seconds * x + 10, 0) : 0);  // ultra: twice the lines
    put(row.querySelector(".time"), fits ? `${Math.floor(all / 60)}:${String(Math.round(all % 60)).padStart(2, "0")}` : "–");
    row.querySelector(".one").disabled = !fits || !!snap?.busy || !holderIn();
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
    say(frameRows()[i].querySelector(".pick"), have.has(f.number) ? `Show frame ${f.number}. Scanned in this strip: a new scan replaces it` : `Show frame ${f.number}`);
    if (mark) again.push(f.number);
  });
  const warn = $("sc-replace");
  warn.hidden = bad || !again.length;
  put(warn, warn.hidden ? "" : `~${Math.ceil(seconds / 60)} min · replaces ${again.length > 1 ? `${again.length} scanned frames` : `frame ${again[0]}`}`);
  say(warn, `Frames ${again.join(", ")} of this strip were scanned before and are chosen again: the new scan replaces only these, the other frames stay`);
  // the holder and the frames the preview found (app/scanning/scanner.py, plan "holder"), short: "Strip holder · 4 of 6 frames, ~30 min"
  const found = plan.holder, name = !found ? "" : found.fallback ? "Holder unknown" : found.label.split(" · ")[0];
  const unit = found?.fallback ? "window" : "frame", total = plan.frames.filter((f, i) => !f.empty || picks[i].exposure).length;  // a window without film counts only when it is ticked
  put($("sc-frames-note"), bad ? `Exposure: 1 to ${most()}`
    : !found ? (n ? `${n} frame${n > 1 ? "s" : ""}, ~${Math.ceil(seconds / 60)} min` : "None chosen")
    : `${name} · ` + (n ? `${n} of ${total} ${unit}${total > 1 ? "s" : ""}, ~${Math.ceil(seconds / 60)} min` : `none of ${total} chosen`));
  say($("sc-frames-note"), found ? [found.label, ...(found.notes || [])].join(". ") + ". The holder can be named beside Frames" : "");
  $("sc-frames-go").disabled = stopper() === "sc-frames-go" ? false : bad || !n || !!snap?.busy || !holderIn();
}
// What the person chose for the frames of a preview stays through the reloads of the page (a scan reloads it).
// A new preview of the same film (as many frames) keeps the ticks and OptiScan, and an exposure set by hand; an
// exposure left as advised follows the new preview's advice.
const keepPicks = () => {
  if (!plan) return;
  const rows = frameRows();
  sessionStorage.setItem("optiscan-frame-picks", JSON.stringify({ name: plan.name,
    picks: wanted().map((w, i) => ({ ...w, empty: !!plan.frames[i].empty, set: +rows[i].querySelector(".exp").value, own: +rows[i].querySelector(".exp").value !== plan.frames[i].advised })) }));
};
function restorePicks() {
  let was = null;
  try { was = JSON.parse(sessionStorage.getItem("optiscan-frame-picks")); } catch (e) { /* none */ }
  if (!was || was.picks?.length !== plan.frames.length) return;
  const same = was.name === plan.name;
  frameRows().forEach((r, i) => {
    const w = was.picks[i], box = r.querySelector(".colours");
    if (same || !!w.empty === !!plan.frames[i].empty) r.querySelector(".on").checked = !!w.exposure;  // film where there was none, or none where there was: as the preview says
    if (w.set && (same || w.own)) r.querySelector(".exp").value = w.set;
    else if (w.exposure && same) r.querySelector(".exp").value = w.exposure;
    if (!box.disabled) box.checked = !!w.colours;
  });
}
// Before a preview the table is there already, with nothing to choose yet: the section never comes and goes.
const listHead = () => `<div class="frame-head"><span class="wide">Frame</span><span title="Exposure of the frame's pass, 1 to ${most()}, tenths allowed">Exposure</span>`
  + `<span title="OptiScan: more passes at longer exposures for green and blue, joined into one">OptiScan</span><span title="How long the frame takes with these choices">Time</span><span></span></div>`;
function emptyTable() {
  const list = $("sc-frame-list");
  list.innerHTML = listHead() + Array.from({ length: 6 }, (_, i) => `<div class="frame-row out empty"><input type="checkbox" class="on" disabled><button class="pick" disabled>${i + 1}</button>`
    + `<input type="number" class="exp" disabled placeholder="–"><label class="os"><input type="checkbox" class="colours" disabled data-none="1"></label><span class="time">–</span><button class="one" disabled>&#9654;</button></div>`).join("");
  $("sc-frames").querySelector("h3").textContent = "Frames";
  $("sc-frames-note").textContent = "Preview finds the frames";
  $("sc-frames-note").title = "";
  $("sc-replace").hidden = true;
  for (const id of ["sc-frames-go", "sc-frames-best", "sc-frames-colours"]) $(id).disabled = true;
}
// `same`: a table that already shows this very plan is left as it is, with what the person has set in it since.
async function loadPlan(same = false) {
  let got;
  try { got = (await get("/api/scanner/plan")).data; } catch (e) { got = null; }
  if (same && plan && JSON.stringify(got) === JSON.stringify(plan)) return;
  plan = got;
  if (!plan || plan.error || !plan.frames?.length) { plan = null; emptyTable(); return; }
  const list = $("sc-frame-list"), by135 = plan.not_measured?.length ? ". Worked out with a 135's numbers: the sensor of this model was not measured" : "";
  list.replaceChildren();
  // a table: a row per frame, a column per choice, and a button that scans that frame alone
  list.insertAdjacentHTML("beforeend", listHead());
  for (const f of plan.frames) {
    const row = document.createElement("div");
    row.className = "frame-row";
    row.dataset.n = f.number;
    const more = f.sweep.slice(1);
    row.innerHTML = `<input type="checkbox" class="on"${f.empty ? "" : " checked"} title="${f.empty ? `No film was seen in window ${f.number}: tick it to scan it all the same` : `Scan frame ${f.number} with Scan`}">`
      + `<button class="pick" title="Show frame ${f.number}">${f.number}</button>`
      + `<input type="number" class="exp" min="1" max="${most()}" step="0.1" value="${f.advised}" title="Exposure of frame ${f.number}, 1 to ${most()}, tenths allowed. The preview advises ${f.advised}: the longest its film takes in all three colours (red ${f.limits[0]}, green ${f.limits[1]}, blue ${f.limits[2]})${by135}">`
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
  head.textContent = "Frames";  // the time of the preview is in the hint: the holder and the buttons beside it take the panel's width
  head.title = `${head.dataset.tip || head.title || ""}`.replace(/ The preview of .*$/, "") + (plan.kept ? ` The preview of ${at}.` : "");
  framesNote();
  markShown();
  for (const id of ["sc-frames-best", "sc-frames-colours"]) $(id).disabled = !!snap?.busy;  // emptyTable() put them off
  paintButtons();
}
emptyTable();
loadPlan();
// The holder in the scanner (editor.json "holder", read by scanner.holder_choice on the server). A change finds the frames
// of the preview anew at once, and the open scan is cut anew with it (POST /api/cut/holder) unless its frames were set by
// hand in Cut: those stay as they are.
const holderPick = $("sc-holder");
holderPick.value = ["strip", "panorama", "slides"].includes(pref("holder")) ? pref("holder") : "auto";
holderPick.onchange = async () => {
  await setPref("holder", holderPick.value);
  if (!snap?.busy) loadPlan();
  try {
    const r = await (await fetch("/api/cut/holder", { method: "POST", body: "{}" })).json();
    if (r.recut) window.dispatchEvent(new Event("optiscan:opened"));  // main.js loads the scan cut anew into the page
  } catch (e) { /* no scan open: nothing to cut */ }
};
$("sc-frames-best").onclick = () => { frameRows().forEach((r, i) => { r.querySelector(".exp").value = plan.frames[i].advised; r.querySelector(".on").checked = !plan.frames[i].empty; }); framesNote(); keepPicks(); };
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
    if (!(picks[i].exposure >= 1 && picks[i].exposure <= most())) return;
  }
  if (preview && picks.some((w) => w.exposure && !(w.exposure >= 1 && w.exposure <= most()))) return;
  starter = preview ? "sc-preview" : "sc-frames-go";
  resetLive();
  press("frames", { name: plan.name, frames: picks, mirror: mirror(), ...(preview ? { preview: true } : { ultra: ultra(), half: half() }) });
}
$("sc-frames-go").onclick = (e) => { if (e.detail > 1) return; if (stopper() === "sc-frames-go") stopNow(); else scanFrames(); };
// The row of the frame shown; marked again when the table is made anew (loadPlan).
let frameNow = null;
function markShown() {
  const same = document.querySelectorAll("#strip-box .win").length === frameRows().length;  // a scan of some frames only numbers them anew
  for (const r of frameRows()) r.classList.toggle("shown", same && +r.dataset.n === frameNow);
}
window.addEventListener("optiscan:frame", (e) => { if (e.detail?.saved) return; frameNow = e.detail?.frame; markShown(); });
$("sc-eject").onclick = () => (STOPPABLE.includes(snap?.busy) ? stopNow(snap.busy === "scan") : press("eject"));  // during a scan: stop it, the holder then comes out (once the job is done if no pass reads)

// The person's choices are the defaults from then on: kept with the other choices, put back on load.
const FIELDS = { dpi: "sc-dpi", side: "sc-side" };
const kept = { ...pref("scanner", {}) };
delete kept.sideHand;  // until 2026-12-22 the words of an 8200i's side were the wrong way round
if (kept.width === "half" || kept.width === "ultra") kept.dpi = kept.width === "ultra" ? "7200" : "1800";  // the Sensor choice of before
delete kept.width;
for (const [key, id] of Object.entries(FIELDS)) {
  if (kept[key] != null && [...$(id).options].some((o) => o.value === String(kept[key]))) $(id).value = String(kept[key]);
}
for (const [key, id] of Object.entries(FIELDS)) {
  $(id).addEventListener("change", () => {
    kept[key === "side" && byHand() ? "sideByHand" : key] = $(id).value;
    setPref("scanner", { ...kept });
  });
}

$("sc-hand-colours").checked = !!kept.handColours;  // its resolution: applyOffers

// The free buttons on the scanner, by the name the server gives a press: the three film buttons of a 135 and 135i (their
// Eject button always ejects), the two of an 8200i and 8300i. The settings window asks by the action: which button
// makes a Preview, which a Scan. Kept as {button: action}; a button does one thing and an action has one button, so
// what an older page kept otherwise (two buttons for one action, a button that ejects) reads as "none".
const BUTTON_FAMILIES = { strip: ["positive", "negative", "custom"], hand: ["intelliscan", "quickscan"] };
const BUTTON_ACTIONS = ["preview", "scan"];
const BUTTON_DEFAULTS = { positive: "preview", negative: "scan", custom: "none", intelliscan: "scan", quickscan: "preview" };
function buttonActions() {
  const kept = { ...BUTTON_DEFAULTS, ...pref("buttons", {}) }, out = {};
  for (const names of Object.values(BUTTON_FAMILIES)) {
    const taken = new Set();
    for (const name of names) {
      out[name] = BUTTON_ACTIONS.includes(kept[name]) && !taken.has(kept[name]) ? kept[name] : "none";
      taken.add(out[name]);
    }
  }
  return out;
}
function showButtons() {
  const now = buttonActions();
  for (const [family, names] of Object.entries(BUTTON_FAMILIES)) for (const action of BUTTON_ACTIONS) $(`sc-button-${family}-${action}`).value = names.find((n) => now[n] === action) || "none";
}
for (const [family, names] of Object.entries(BUTTON_FAMILIES)) for (const action of BUTTON_ACTIONS) {
  const select = $(`sc-button-${family}-${action}`);
  select.onchange = () => {
    const now = buttonActions(), before = names.find((n) => now[n] === action), chosen = select.value;
    if (before) now[before] = "none";
    if (chosen !== "none") {
      if (before && now[chosen] !== "none") now[before] = now[chosen];  // the button of the other row: the two swap
      now[chosen] = action;
    }
    setPref("buttons", now);
    showButtons();
  };
}
showButtons();
// The film side turns the opened scan over at once (the server keeps it in the scan's scan.json); during a
// pass it only turns the live strip.
$("sc-side").onchange = async () => {
  redrawLive();
  if (!opened || snap?.busy || (openScan && openScan.hand !== byHand())) return;  // the scan on screen is another scanner's
  await openOnServer({ ...opened, mirror: mirror() });
  await openInPlace().catch(() => location.reload());
};

// One choice of resolution: Ultra 7200 (both rows of the sensor kept, 7200 along), 3600 (both rows averaged, the
// normal scan), 1800 (the 3600 scan with its pairs of lines averaged too). Every one reads both rows at 3600 or 7200.
const ultra = () => $("sc-dpi").value === "7200";
const half = () => $("sc-dpi").value === "1800";
$("sc-dpi").addEventListener("change", framesNote);  // the frames scanned at another resolution are not replaced
// Only the resolutions the scanner connected can be asked for; while none is, those of the one before. What the person
// chose comes back with a scanner that has it.
const DPIS = [...$("sc-dpi").options], ALL_DPIS = DPIS.map((o) => +o.value);
let shownDpis = ALL_DPIS.join();
function applyLimits(s) {
  if (!s.connected || s.by_hand) return;
  const dpis = ALL_DPIS.filter((dpi) => (s.limits?.dpis || ALL_DPIS).includes(dpi)), select = $("sc-dpi"), label = $("sc-dpi-label");
  if (dpis.join() === shownDpis) return;
  shownDpis = dpis.join();
  select.replaceChildren(...DPIS.filter((o) => dpis.includes(+o.value)));
  select.value = dpis.includes(+kept.dpi) ? kept.dpi : "3600";
  label.dataset.title ??= label.title || label.dataset.tip;
  say(label, dpis.includes(7200) ? label.dataset.title : label.dataset.title.slice(label.dataset.title.indexOf("3600 dpi: both")));
}

// ---------- the state ----------
let seenButton;  // the serial of the last press handled; the first snapshot only sets it
let msgSince = Date.now(), msgLine = "";  // when the line of the scanner last changed
const MSG_SECONDS = 20;  // how long an idle scanner's last line stays over the picture
function apply(s) {
  const before = snap;
  if (before?.busy && !s.busy) starter = null;
  const kind = byHand();
  snap = s;
  if (byHand() !== kind) putSide();  // another kind of scanner answers
  window.dispatchEvent(new CustomEvent("optiscan:snapshot", { detail: s }));
  applyLimits(s);
  if (seenLast === undefined) { seenLast = s.last_scan; seenFrames = s.last_frames; }
  if (before && s.loads !== before.loads) loadPlan();  // a holder loaded again: the frames of the open preview may be of other film
  const busy = s.busy;
  const status = $("sc-status");
  const model = s.model || "";  // the server tells it whenever a scanner answered, a refused 135i too (Station.snapshot)
  const shown = JSON.stringify([s.connected, s.holder, model]);
  const redraw = shown !== status.dataset.shown;  // every half second the same answer: leave the page alone
  status.dataset.shown = shown;
  if (redraw) status.replaceChildren();
  // two answers, yes or no, then at most one short line: what is going on, or what went wrong
  for (const [yes, no, v] of redraw ? [["Connected", "Not connected", !!s.connected], ["Holder in", "No holder", s.connected ? s.holder : s.holder === false ? false : null]] : []) {
    if (v === null || v === undefined) continue;  // not known: nothing is said
    const row = document.createElement("div");
    row.className = `yn ${v ? "yes" : "no"}`;
    row.textContent = row.title = v ? yes : no;
    status.append(row);
  }
  if (redraw && model) {  // which scanner answers: the name the scanner gave on the USB (the 135i is only read)
    const m = document.createElement("div");
    m.className = "model";
    m.textContent = model.replace(/^OpticFilm /, "").replace(/ \(.*$/, "");  // short: "135", "135i"; the whole name in the title
    m.title = `The scanner connected: ${model}`;
    status.append(m);
  }
  // the one line of what went on (or wrong) shares a place of fixed height with the activity of a job (#sc-slot), so
  // nothing below moves when either comes or goes
  const line = s.error ? s.error.text : s.message || "", msg = $("sc-msg"), notes = (s.notes || []).join(" ");
  if (msgLine !== line) { msgLine = line; msgSince = Date.now(); }
  const old = !s.error && !busy && Date.now() - msgSince > MSG_SECONDS * 1000;
  const says = old && notes ? notes : line + experimental(s, line);  // what the person should know of the last scan (no infrared, another exposure) stays till the next
  if (msg.textContent !== says) msg.textContent = msg.title = says;
  msg.className = `text ${s.error ? "err" : "note"}`;
  const p = s.pass;
  if ($("sc-progress").textContent) $("sc-progress").textContent = "";  // what it showed is in the activity block now
  showActivity(s, before);
  dropPreview(s, before);
  msg.hidden = !$("sc-activity").hidden || (old && !notes);
  framesNote();
  if (plan) for (const s of document.querySelectorAll("#sc-frame-list input, #sc-frames-best, #sc-frames-colours")) s.disabled = !!busy || s.dataset.none === "1";
  $("sc-connect").disabled = !!busy;
  $("sc-preview").disabled = busy ? stopper() !== "sc-preview" : !holderIn();
  // Eject during a pass stops it and brings the holder out (the Stop of Preview and Scan keeps it inside); a load or
  // a calibration it only stops, and says so
  const stop = STOPPABLE.includes(busy), eject = $("sc-eject"), word = stop && busy !== "scan" ? "Stop" : "Eject";
  eject.disabled = !!busy && !stop;
  if (eject.textContent !== word) eject.textContent = word;
  eject.dataset.title ??= eject.title || eject.dataset.tip;
  say(eject, comesOut() ? "The holder is still inside: every press brings it an inch out. Once it stands at the slot, take it out, then press Connect" : eject.dataset.title);
  applyHand(s);
  nextStep();
  paintButtons();
  for (const id of ["sc-dpi", "sc-side"]) $(id).disabled = !!busy;
  // The raw rows show while a pass runs, and stay after one that ended with nothing to open (stopped, cancelled); a
  // finished scan is opened, and its strip with the frame boxes takes the place back (the cut table needs them).
  // `opening`: the page is about to load anew with this scan: the rows stay till then. An 8200i's frame goes into the folder
  // of the frame before it: there the number of frames tells that the scan has grown. It is kept also when a pass after
  // its first failed: the scan is opened then with the error told.
  const infraredOn = busy === "scan" && s.activity?.stage === "infrared";  // an 8200i's preview is there, its infrared pass still runs
  const opening = (infraredOn || (!busy && before?.busy === "scan")) && s.last_scan && (s.last_scan !== seenLast || s.last_frames !== seenFrames) && (!s.error || s.by_hand);
  // by hand the snapshot tells of the picture made last, also of one before this job (`handOld`), which is not shown again
  const hand = s.by_hand ? s.hand_picture : null;
  if (busy && !before?.busy) handOld = before?.hand_picture?.id;
  const handOn = !!hand && hand.id !== handOld && !infraredOn && (busy === "scan" || !!s.error);
  if (opening || (!busy && !s.error)) handOld = hand?.id;
  // The rows the page holds are those of one pass (pass.id). A pass that was asked for starts a moment after the
  // server says it is busy: rows pulled in between were the pass before's, and the new one's never came, no picture
  // and no line (the author, 2026-12-12). Rows of another pass are dropped here.
  const rowsOf = s.by_hand ? (handOn ? hand : null) : p;
  if (rowsOf && Number.isFinite(rowsOf.id) && live.pass !== rowsOf.id) {
    Object.assign(live, { rows: [], shown: 0, revision: 0, edge: null, pass: rowsOf.id });
    if (live.canvas?.isConnected) redrawLive();
  }
  if (handOn) { showHand(hand); pullRows(); }
  else if (!s.by_hand && p && p.of_rows && (busy || s.error)) { showLive(); pullRows(); }
  else if (!busy && !opening && !inPlace) hideLive();
  placeLine();
  showWhere(s);
  dropPreview(s, before);
  $("sc-new-strip").disabled = !!busy;
  // a button on the scanner: the same as the page's own button, with the options the page shows
  const pressed = s.button?.serial ?? 0;
  if (seenButton !== undefined && pressed !== seenButton && !busy) {
    const action = s.button.name === "eject" ? "eject" : buttonActions()[s.button.name];  // Eject is not the person's to set
    pressFor(action);
  }
  seenButton = pressed;
  if (opening) {
    seenLast = s.last_scan;
    seenFrames = s.last_frames;
    if (tabNow() !== "scan" && opened) hold(s);
    else {
      held = null;
      showHeld();
      if (s.by_hand) inPlace = true;  // the picture of the frame stays till its scan is there, also while an infrared pass goes on
      pullRows().then(() => openOnServer({ name: lastPart(s.last_scan) })).then(() => openInPlace(s.by_hand && s.last_frames || 1)).catch(() => location.reload());
    }
  } else if (!before && s.unopened && !busy) hold(s);  // the page was loaded anew meanwhile
  if (held && !busy && !inPlace && tabNow() === "scan") takeHeld();
}

// The page's button for "preview", "scan" or "eject" pressed for the person, by a button of the scanner or by a key. False: it cannot be pressed now.
function pressFor(what) {
  const b = $((snap?.by_hand ? { preview: "sc-hand-preview", scan: "sc-hand-scan" } : { eject: "sc-eject", preview: "sc-preview", scan: "sc-frames-go" })[what] || "");
  if (!b || b.disabled) return false;
  // a preview that waits to be shown is what the press is about: its frames are the ones to scan
  (held?.preview ? takeHeld() : Promise.resolve()).then(() => setTimeout(() => b.click()));
  return true;
}
// The keys of the scanner (Settings, Keys), in every window. Preview and Scan only begin: the page's buttons are Stop while a
// pass runs, and a key pressed twice would end a scan of minutes; Stop has a key of its own. What cannot be done now
// opens the Scan window, which shows why.
const orShow = (did) => { if (!did) document.querySelector('#tabs [data-tab="scan"]').click(); };
const KEY = { everywhere: true, group: "Scanner" };
action("sc-connect", "Connect", "Alt+KeyC", () => { const b = $("sc-connect"); if (!snap?.busy && !b.disabled) b.click(); }, KEY);
action("sc-preview", "Preview", "Alt+KeyP", () => { if (!snap?.busy) orShow(pressFor("preview")); }, KEY);
action("sc-scan", "Scan the ticked frames", "Alt+KeyS", () => { if (!snap?.busy) orShow(pressFor("scan")); }, KEY);
action("sc-stop", "Stop: the holder stays inside", "Alt+Period", () => { if (STOPPABLE.includes(snap?.busy) && !stopWaits()) stopNow(); }, KEY);
action("sc-eject", "Eject", "Alt+KeyE", () => { if (!snap?.by_hand && !snap?.busy) pressFor("eject"); }, KEY);
const row = () => (tabNow() === "scan" ? document.querySelector("#sc-frame-list .frame-row.shown") : null);
const expose = (by) => () => {
  const input = row()?.querySelector(".exp");
  if (!input || input.disabled) return;
  input.value = Math.min(+input.max, Math.max(+input.min, Math.round((+input.value + by) * 10) / 10));
  input.dispatchEvent(new Event("input"));
};
action("exposure-more", "Exposure of the frame: longer", "Alt+BracketRight", expose(0.1), { ...KEY, repeat: true });
action("exposure-less", "Exposure of the frame: shorter", "Alt+BracketLeft", expose(-0.1), { ...KEY, repeat: true });
action("frame-optiscan", "OptiScan of the frame on or off", "Alt+KeyO", () => row()?.querySelector(".colours:not(:disabled)")?.click(), KEY);

// ---------- a scan that ends while the person works in another window ----------
// Edit, Cut, Dust and Export stay as they are: the top bar says what was scanned, and a click there, or going to Scan,
// takes the new scan. What was changed in the old one meanwhile goes along (app/scanning/later.py, when the server opens it).
let held = null, taking = false;  // held: {name, frames: numbers on the film, preview, frame: the one to show, of a film fed by hand}
const tabNow = () => document.querySelector("#tabs button.on")?.dataset.tab || "scan";
function hold(s) {
  const u = s.unopened || { name: lastPart(s.last_scan), frames: [], preview: false };
  held = { ...u, frame: s.by_hand ? s.last_frames : null };
  showHeld();
}
function showHeld(why = "") {
  const note = $("scanned-note");
  note.hidden = !held;
  if (!held) return;
  const n = held.frames, many = n.length > 1 ? `Frames ${n.slice(0, -1).join(", ")} and ${n.at(-1)}` : `Frame ${n[0]}`;
  note.textContent = why || `${held.preview ? "Preview ready" : n.length ? `${many} scanned` : "Scan ready"} · Show`;
  note.title = "The scanner is done with this. Click to take it into every window, with what you changed meanwhile; you stay in the window and on the frame you are at";
}
async function takeHeld() {
  if (!held || taking) return;
  taking = true;
  try {
    // a repair under way writes into the scan on screen: what it mends would stay behind
    const repair = await fetch("/api/dust/repair").then((r) => r.json()).catch(() => null);
    if (repair?.running && repair.what === "repair") { showHeld("Scan ready · after the dust repair"); return; }
    const { name, frames, frame } = held, at = window.optiscanFrame?.();
    held = null;
    showHeld();
    await $("dust-tab").contentWindow?.dustSaved?.();
    await openOnServer({ name });
    await openInPlace(frame || 1, frame && tabNow() === "scan" ? [] : [at?.label, ...frames]);
  } catch {
    location.reload();
  } finally {
    taking = false;
  }
}
$("scanned-note").onclick = (e) => { e.preventDefault(); takeHeld(); };
window.addEventListener("optiscan:tab", (e) => { if (e.detail === "scan" && held && snap && !snap.busy) takeHeld(); });

// Another scan, or this one turned over, on the server: the corrections made so far are kept first, and from then on the
// other windows take none for the frames they still show ("optiscan:opening", main.js).
async function openOnServer(what) {
  await window.optiscanSave?.();
  window.dispatchEvent(new Event("optiscan:opening"));
  return post("/api/open", what);
}

// The scan just made, into the page without loading it anew: the rows of the pass stay on the screen until the
// server has developed the frames and the picture of the pass has come, then the picture takes their place. The other
// windows take the new scan at "optiscan:opened" or when they are next shown; only the two that show the old scan's own
// things over it, Cut (its boxes) and Dust, are loaded anew when the person takes the scan there.
async function openInPlace(frame = 1, labels = []) {  // frame: the one to show, of a film fed by hand the one just added; labels: numbers on the film, the first the scan has is shown instead
  const app = $("app");
  let name;
  if (app.classList.contains("tab-cut")) { location.reload(); return; }
  inPlace = true;
  loadPlan();  // the frame table needs the open scan, not a ready one: it is there while the frames are developed
  try {
    for (;;) {
      const scan = await fetch("/api/scan").then((r) => r.json());
      if (scan.ready) {
        const has = labels.map((l) => scan.frames.findIndex((f) => f.label === l) + 1).find((n) => n > 0);
        frame = has || frame;
        name = scan.name;
        break;
      }
      if (scan.error) throw new Error(scan.error);
      $("sc-progress").textContent = scan.progress ? `${scan.progress.stage} (${scan.progress.done}/${scan.progress.total})` : "Opening the scan…";
      await new Promise((r) => setTimeout(r, 150));
    }
    const img = $("strip-img"), before = img.getAttribute("src");
    window.dispatchEvent(new CustomEvent("optiscan:opened", { detail: { frame } }));
    if (app.style.display === "none") {  // Dust: a page of its own, loaded anew once the frame it is told is of the new scan
      for (const end = performance.now() + 20000; performance.now() < end; await new Promise((r) => setTimeout(r, 40))) {
        const on = window.optiscanFrame?.();
        if (on?.scan === name && on.number === frame) break;
      }
      if (tabNow() === "dust") document.querySelector('#tabs [data-tab="dust"]').click();
    }
    const until = performance.now() + 6000;  // the picture of the new scan has come (or never will): then the rows go
    while (performance.now() < until && (img.getAttribute("src") === before || !img.complete || !img.naturalWidth)) await new Promise((r) => setTimeout(r, 40));
    await loadPlan(true);  // the frame table and the list of scans, as a page loaded anew has them
    loadList().catch(() => {});
  } finally {
    inPlace = false;
    hideLive();
  }
}
let inPlace = false;  // the scan just made is being opened: the rows stay
let handOld;  // the picture of a frame pushed by hand that is not to be shown any more: its scan is open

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
const STAGES = { infrared: "Infrared", connecting: "Connecting", starting: "Starting up", loading: "Loading the holder", calibrating: "Calibrating",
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
  say(q(".act-text"), text);
  const seconds = a?.seconds ?? p?.seconds;
  set(q(".act-clock"), Number.isFinite(+seconds) && seconds != null ? mmss(+seconds) : "");
  const bar = q(".act-bar");
  bar.classList.toggle("wait", !total);
  q(".act-bar i").style.width = total ? `${Math.min(100, (100 * got) / total)}%` : "";
  set(q(".act-pct"), total ? `${Math.floor((100 * got) / total)} %, ${got} of ${total} lines` : "");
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
  const on = !!snap?.busy && live.canvas?.isConnected && live.height > 0 && !live.hand;  // by hand the picture grows sideways: its edge is seen
  el.hidden = !on;
  if (!on) { tell("optiscan:sensor", { on: false }); return; }
  const dim = sensorStage !== "pass" && sensorStage !== "calibrating", row = sensorRow();
  el.classList.toggle("dim", dim);
  el.style.top = `${Math.min(100, (100 * row) / live.height)}%`;
  tell("optiscan:sensor", { on: true, row, dim, back: !!snap?.pass?.backward });
}

// ---------- the live strip: the raw rows as the sensor gives them ----------
function putCanvas() {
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
}
function showLive() {
  putCanvas();
  if (live.hand) Object.assign(live, { hand: false, height: 0 });  // the scanner before was fed by hand
  const h = snap.pass.of_fine || snap.pass.of_rows;  // the fine picture: the Scan window shows it large
  if (live.height !== h) {
    live.height = h;
    live.canvas.width = live.width;
    live.canvas.height = h;
    redrawLive();
  }
}
// The frame in the window of a scanner fed by hand, 300 dpi (snapshot "hand_picture", GET /api/scanner/hand). A line of that
// scanner goes along the frame's long side: it stands as a column here, as the frame lies in the pass when its scan is open.
function showHand(p) {
  putCanvas();
  if (live.hand && live.height === p.of_rows && live.width === p.width) return;
  Object.assign(live, { hand: true, height: p.of_rows, width: p.width });
  live.canvas.width = p.of_rows;
  live.canvas.height = p.width;
  redrawLive();
}
function hideLive() {
  live.canvas?.remove();
  if (live.line) live.line.hidden = true;
  $("strip-box").classList.remove("living");
}
function resetLive() {
  clearLive();
  window.dispatchEvent(new CustomEvent("optiscan:pass-start"));  // a pass was asked for: what the snapshot still holds is the one before
}
function clearLive() {
  live.rows = [];
  live.shown = 0;
  live.height = 0;
  live.revision = 0;
  Object.assign(flow, { rate: 0, at: 0, acc: 0, batch: 0 });
  newJob();
  window.dispatchEvent(new CustomEvent("optiscan:live-reset"));  // for scanview.js: also after an Eject, when no pass was asked for
}
window.addEventListener("optiscan:reset-live", resetLive);

// One fetch chain: new rows first, then the rows a later pass of a frame has rewritten (better green and blue).
// The snapshot calls it at its own pace (every half second); while rows keep coming, pullSoon calls it again every
// tenth of a second, so that a block of lines shows soon after the scanner delivered it.
let pulling = null;
function pullRows() {
  if (pulling) return pulling;
  if (live.hand && live.height && live.rows.length >= live.height) return Promise.resolve();  // all of it is here
  pulling = (async () => {
    try {
      const rows = live.rows;
      const res = await fetch(live.hand ? `/api/scanner/hand?id=${live.pass}&since=${live.rows.length}` : `/api/scanner/strip?fine=1&since=${live.rows.length}`);
      if (rows !== live.rows || (live.hand && +res.headers.get("X-Id") !== live.pass)) return;  // another pass began meanwhile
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
      if (!live.hand && Number.isFinite(want) && want > live.revision) await pullChanges(want);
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
  const w = live.width, flip = !mirror();  // as openscan.Scan.flipped
  if (live.hand) { paintHand(from, to, w, flip); return; }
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
function paintHand(from, to, w, flip) {  // the rows are columns: from the left, from the right where the pass is turned over
  const n = to - from, img = live.ctx.createImageData(n, w);
  for (let r = 0; r < n; r++) {
    const row = live.rows[from + r], x = flip ? n - 1 - r : r;
    for (let y = 0; y < w; y++) {
      const o = (y * n + x) * 4;
      img.data[o] = LUT[row[3 * y]]; img.data[o + 1] = LUT[row[3 * y + 1]]; img.data[o + 2] = LUT[row[3 * y + 2]]; img.data[o + 3] = 255;
    }
  }
  live.ctx.putImageData(img, flip ? live.height - to : from, 0);
}
function redrawLive() {
  if (!live.ctx || !live.height) return;
  live.ctx.fillStyle = "#1a1a1a";  // the part not yet scanned
  live.ctx.fillRect(0, 0, live.canvas.width, live.canvas.height);
  if (live.shown) { paint(0, live.shown); painted(0, live.shown); }
}

// ---------- start: one look at what the server stored; no scanner access ----------
loadList().catch(() => {});
get("/api/scanner").then(({ data }) => { apply(data); schedule(false); }).catch(() => {});

// The panel of the Scan tab: the scanner step by step, or the calibration; kept between starts.
{
  const SIDE = "optiscan-side", seg = document.getElementById("side-tabs");
  const set = (v) => {
    if (!seg.querySelector(`[data-v="${v}"]`)) v = "scanner";  // "scans" of before: the list has a window of its own
    document.getElementById("app").classList.toggle("side-calibration", v === "calibration");
    for (const b of seg.querySelectorAll("button")) b.classList.toggle("on", b.dataset.v === v);
    try { localStorage.setItem(SIDE, v); } catch (e) {}
  };
  seg.addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) set(b.dataset.v); });
  let v = "scanner";
  try { v = localStorage.getItem(SIDE) || v; } catch (e) {}
  set(v);
}
$("sc-dpi").addEventListener("change", framesNote);
