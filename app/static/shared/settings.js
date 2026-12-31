// The settings window and the keyboard: which key does what, which panels are shown, the start-up choices.
// Other modules name their actions with action(); this one listens to the keys and lets the person change them.
import { pref, resetPrefs, setPref } from "./prefs.js";

const $ = (id) => document.getElementById(id);

// ---------- actions and their keys ----------
const actions = new Map();  // id -> {id, label, combo (the default), down, up, repeat, everywhere, group}
// `down` runs on the key; `up`, when given, on its release; `repeat`: also while the key is held; `everywhere`: in the Dust
// window too; `group`: its heading in the list of the settings; `tab`: the one window it works in, where its key goes before
// the same key of an action of every window (the left and right arrows: the contrast in Edit, the frame elsewhere).
export function action(id, label, combo, down, options = {}) {
  actions.set(id, { id, label, combo, down, ...options });
}
// The key of an action: the person's, or the default ("" is no key).
const bound = (a) => { const keys = pref("keys", {}); return a.id in keys ? keys[a.id] : a.combo; };

// A key press as text, by the place of the key, not its letter (the same under any keyboard layout): "Shift+KeyR".
function comboOf(e) {
  if (/^(Control|Shift|Alt|Meta|OS)/.test(e.code) || !e.code) return "";
  return (e.ctrlKey ? "Ctrl+" : "") + (e.altKey ? "Alt+" : "") + (e.shiftKey ? "Shift+" : "") + (e.metaKey ? "Meta+" : "") + codeOf(e);
}
const codeOf = (e) => e.code.replace(/^Numpad(\d)$/, "Digit$1");
const NAMES = { ArrowLeft: "←", ArrowRight: "→", ArrowUp: "↑", ArrowDown: "↓", Comma: ",", Period: ".", Slash: "/", Semicolon: ";", Quote: "'", BracketLeft: "[", BracketRight: "]",
  Backslash: "\\", Backquote: "`", Minus: "-", Equal: "=", Escape: "Esc" };
function pretty(combo) {
  if (!combo) return "none";
  const parts = combo.split("+"), code = parts.pop();
  const mods = parts.map((m) => ({ Ctrl: "⌃", Alt: "⌥", Shift: "⇧", Meta: "⌘" }[m])).join("");
  return mods + (NAMES[code] || code.replace(/^(Key|Digit)/, ""));
}

const shownTab = () => document.querySelector("#tabs button.on")?.dataset.tab;
function byKey(combo) {
  const hits = [...actions.values()].filter((x) => bound(x) === combo);
  return hits.find((x) => x.tab && x.tab === shownTab()) || hits.find((x) => !x.tab);
}

// The key of an action as shown to the person, "" when it has none (for the hints).
export function keyOf(id) {
  const a = actions.get(id), key = a ? bound(a) : "";
  return key ? pretty(key) : "";
}

const tag = () => document.activeElement?.tagName || "";
const typing = () => /^(SELECT|INPUT|TEXTAREA)$/.test(tag()) && document.activeElement.type !== "range";
const dialogOpen = () => !!document.querySelector("dialog[open]");

const chosen = (a) => a.id in pref("keys", {});
const typesNothing = (combo) => /(Ctrl|Alt|Meta)\+|^(Shift\+)?F\d+$/.test(combo);
// The person gave this key to an action: it goes before the keys a window has of its own (scanview.js).
export const chosenKey = (e) => { const combo = comboOf(e); return !!combo && [...actions.values()].some((a) => chosen(a) && bound(a) === combo); };
// A key pressed in the Dust window (dust.html): true when an action that works everywhere took it. The plain keys are that
// window's own, unless the person gave them away.
window.optiscanKey = (e) => {
  if (dialogOpen()) return false;
  const combo = comboOf(e), a = combo && [...actions.values()].find((x) => x.everywhere && bound(x) === combo);
  if (!a || !(chosen(a) || typesNothing(combo))) return false;
  if (!e.repeat || a.repeat) a.down();
  return true;
};
window.addEventListener("keydown", (e) => {
  if (dialogOpen()) return;
  const combo = comboOf(e);
  if (!combo) return;
  const a = byKey(combo);
  if (!a) return;
  if (!e.metaKey && !e.ctrlKey && typing() && !(a.everywhere && typesNothing(combo) && !/^(text|search)$/.test(document.activeElement.type) && tag() !== "TEXTAREA")) return;  // the key belongs to the field; a list or a number just set keeps none of the keys that type nothing
  if (/(Space|Enter)$/.test(combo) && /^(BUTTON|SUMMARY)$/.test(tag())) return;  // it presses the focused button
  e.preventDefault();
  if (e.repeat && !a.repeat) return;
  a.down();
});
window.addEventListener("keyup", (e) => {
  const code = codeOf(e);
  for (const a of actions.values()) if (a.up && bound(a).split("+").pop() === code) a.up();
});
// A button pressed with the mouse does not keep the keyboard: Space after it is the page's key again.
document.addEventListener("click", (e) => { if (e.detail > 0) e.target.closest?.("button")?.blur(); });

// ---------- panels: what is shown ----------
const PANELS = [["scanner", "Scanner"], ["quality", "Scan quality"], ["sc-frames", "Frames"], ["calibration", "Calibration"], ["frames-cut", "Cut"], ["frame-section", "Frame"],
  ["detail-section", "Detail"], ["steps-section", "Curves"], ["film-section", "Film"], ["tools", "Cell tools"], ["filmstrip", "Frame strip"],
  ["navigator", "Navigator"], ["compass", "Colour wheel"], ["cell-tags", "Names on the pictures"], ["viewbar", "View buttons"], ["status", "Status line"]];
function applyPanels() {
  const hidden = pref("hidden", []);
  for (const [id] of PANELS) $(id)?.classList.toggle("off", hidden.includes(id));
  window.dispatchEvent(new Event("resize"));  // the canvas has another size
}
// The side panels away and back at once (not kept: a look at the picture alone).
export function togglePanels() {
  $("app").classList.toggle("bare");
  window.dispatchEvent(new Event("resize"));
}

// ---------- the window ----------
const dialog = $("settings");
let recording = null;  // the action whose key is being set
let note = "";

const GROUPS = ["Windows", "Scanner", "Frame", "Picture", "Edit", "Dust", "Export", "Program"];
function drawKeys() {
  const body = $("set-keys-body");
  body.replaceChildren();
  let group = "";
  const listed = [...actions.values()], groups = [...new Set(listed.map((a) => a.group || "Edit"))].sort((a, b) => GROUPS.indexOf(a) - GROUPS.indexOf(b));
  for (const a of groups.flatMap((g) => listed.filter((x) => (x.group || "Edit") === g))) {
    if (group !== (a.group || "Edit")) {
      group = a.group || "Edit";
      const head = document.createElement("tr");
      head.innerHTML = '<th colspan="3"></th>';
      head.firstChild.textContent = group;
      body.append(head);
    }
    const key = bound(a), row = document.createElement("tr");
    row.innerHTML = `<td></td><td><button class="key" title="Click, then press the new key"></button></td><td><button class="small" title="No key">×</button><button class="small" title="Back to the default">↺</button></td>`;
    row.children[0].textContent = a.label;
    const [set] = row.children[1].children, [clear, back] = row.children[2].children;
    set.textContent = recording === a ? "Press a key…" : pretty(key);
    set.classList.toggle("on", recording === a);
    set.classList.toggle("none", !key);
    set.onclick = () => { recording = recording === a ? null : a; note = ""; drawKeys(); };
    clear.disabled = !key;
    clear.onclick = () => assign(a, "");
    back.disabled = key === a.combo;
    back.onclick = () => assign(a, a.combo);
    body.append(row);
  }
  $("set-keys-note").textContent = note || "Click a key to change it. Esc cancels.";
}

// Gives the action this key; an action that had it is left without one, but for two that come with the same key (`tab`).
function assign(a, combo) {
  const keys = { ...pref("keys", {}) };
  note = "";
  if (combo) {
    for (const other of actions.values()) {
      if (other !== a && bound(other) === combo && !(a.combo === combo && other.combo === combo)) { keys[other.id] = ""; note = `${pretty(combo)} was “${other.label}”: that one has no key now.`; }
    }
  }
  if (combo === a.combo) delete keys[a.id]; else keys[a.id] = combo;
  recording = null;
  setPref("keys", keys);
  drawKeys();
}

window.addEventListener("keydown", (e) => {  // the window's, not the dialog's: the button pressed is gone from the list, and the keyboard with it
  if (!recording) return;
  e.preventDefault();
  e.stopPropagation();
  if (e.code === "Escape") { recording = null; drawKeys(); return; }
  const combo = comboOf(e);
  if (combo) assign(recording, combo);
}, true);
dialog.addEventListener("cancel", (e) => { if (recording) e.preventDefault(); });
dialog.addEventListener("close", () => { recording = null; });
dialog.addEventListener("click", (e) => { if (e.target === dialog) dialog.close(); });  // a click outside the window

function drawPanels() {
  const box = $("set-panels-list"), hidden = pref("hidden", []);
  box.replaceChildren();
  for (const [id, label] of PANELS) {
    const row = document.createElement("label");
    row.className = "check";
    row.title = `Show or hide: ${label}`;
    row.innerHTML = `<input type="checkbox"><span></span>`;
    row.children[1].textContent = label;
    row.children[0].checked = !hidden.includes(id);
    row.children[0].onchange = (e) => {
      setPref("hidden", pref("hidden", []).filter((x) => x !== id).concat(e.target.checked ? [] : [id]));
      applyPanels();
    };
    box.append(row);
  }
}

function showPage(name) {
  document.querySelectorAll("#set-tabs button").forEach((b) => b.classList.toggle("on", b.dataset.v === name));
  document.querySelectorAll("#settings .set-page").forEach((p) => { p.hidden = p.id !== `set-${name}`; });
  if (name === "general") drawFolder();  // the path is cut to the width of the page, known once it is shown
}
document.querySelectorAll("#set-tabs button").forEach((b) => (b.onclick = () => showPage(b.dataset.v)));

// The scans folder: where the passes are written and the list of scans comes from (app/server.py scans_folder). The Mac
// app's Settings menu asks for it through window.optiscanMenu.
async function chooseScans(body) {
  let r, out;
  try {
    r = await fetch("/api/scans/folder", { method: "POST", body: JSON.stringify(body) });
    out = await r.json().catch(() => ({}));
  } catch { alert("The editor did not answer"); return; }
  if (out.cancelled) return;
  if (!r.ok) { alert(out.error || String(r.status)); return; }
  sessionStorage.setItem("optiscan-tab", "scan");
  location.reload();  // the list of scans and the page's choices come from the new folder
}
// The scans folder row of General: the path, cut in the middle where it does not fit (the whole path in the title), and the
// buttons that change or show it. Default goes back to the folder the program starts with (DEFAULT_SCANS of app/server.py).
function middleOf(text, el) {
  const cs = getComputedStyle(el), c = document.createElement("canvas").getContext("2d");
  c.font = `${cs.fontStyle} ${cs.fontWeight} ${cs.fontSize} ${cs.fontFamily}`;
  const room = el.clientWidth - 2;
  if (room <= 0 || c.measureText(text).width <= room) return text;
  const cut = (keep) => { const tail = Math.ceil(keep * 0.6); return `${text.slice(0, keep - tail)}…${text.slice(text.length - tail)}`; };
  let lo = 0, hi = text.length;
  while (lo < hi) { const mid = Math.ceil((lo + hi) / 2); if (c.measureText(cut(mid)).width <= room) lo = mid; else hi = mid - 1; }
  return cut(lo);
}
let folderInfo = null;
function drawFolder() {
  const f = folderInfo, row = $("set-folder");
  if (!f) return;
  row.textContent = middleOf(f.path, row);
  row.title = `${f.full || f.path}${f.problem ? ` (cannot list the scans: ${f.problem})` : ""}`;
  $("set-folder-default").disabled = !f.default || f.path === f.default;
  $("set-folder-default").title = !f.default ? "This program has no folder of its own to go back to" : f.path === f.default ? `The scans are kept in the default folder, ${f.default}` : `Go back to the folder the program starts with, ${f.default}`;
  $("set-folder-show").hidden = !f.reveal;
  drawCloud();
}
// What the move could not read in the former folder (packaging/optiscan_app.py leave_documents): the next start tries again.
function notCarried(f) {
  const names = { "editor.json": "your settings", "scanner-calibration.json": "the scanner's calibration", "learned.jsonl": "what was learned from your exports" };
  const missed = (f.not_carried || []).map((n) => names[n]).filter(Boolean).join(" and ");
  return missed ? ` Not copied from there, because the files could not be read: ${missed}. If a cloud service keeps that folder, download it; the next start of the program tries again.` : "";
}
// A scans folder in iCloud Drive (desktop.py cloud_of): macOS may take files of a scan off the disk while it runs, and a
// scan then waits for them or loses them. Said under the folder, and in the top bar until it is clicked once for this folder.
function drawCloud() {
  const f = folderInfo, line = $("set-folder-cloud"), bar = $("cloud-note");
  line.hidden = !f.cloud;
  line.textContent = f.cloud ? `This folder is kept by ${f.cloud}, which may take scans off this disk to make room, also during a scan. Better choose a folder it does not keep. The scans made so far stay where they are.` : "";
  // the default folder was Documents/OptiScan up to 0.2.1: said the same way to whoever has scans there
  $("set-folder-before").hidden = !f.before;
  $("set-folder-before").textContent = f.before ? `New scans are kept here, out of the reach of iCloud Drive and OneDrive. The scans made before are still in ${f.before}: open them with Open a scan…, Another folder….${notCarried(f)}` : "";
  bar.hidden = !(f.cloud || f.before) || pref("cloudseen", "") === f.full;
  bar.title = f.cloud ? "The scans folder is kept by a cloud service, which may take scans off this disk: open the settings" : `New scans go to ${f.path}, the earlier ones are still in ${f.before}: open the settings`;
  bar.textContent = f.cloud ? `Scans folder is in ${f.cloud}` : f.before ? `Scans folder is now ${f.path}` : "";
}
$("cloud-note").onclick = (e) => {
  e.preventDefault();
  setPref("cloudseen", folderInfo.full);
  if (!dialog.open) openSettings();
  showPage("general");
  $("set-folder").scrollIntoView();
};
async function loadFolder() {
  try { folderInfo = await fetch("/api/scans/folder").then((r) => r.json()); } catch { return; }
  drawFolder();
}
$("set-folder-choose").onclick = () => chooseScans({});
$("set-folder-default").onclick = () => chooseScans({ default: true });
$("set-folder-show").onclick = () => fetch("/api/reveal", { method: "POST", body: "{}" });
loadFolder();  // at the start: whether a cloud service keeps the folder
window.addEventListener("resize", () => { if (dialog.open) drawFolder(); });

// About: the version, the look for a newer one on GitHub (app/system/support.py; at start unless switched off, and by the
// button), a report of a problem and the project's pages. A newer version is said in the top bar, where a click
// opens its page in the browser.
const link = (which) => fetch("/api/link", { method: "POST", body: JSON.stringify({ which }) }).catch(() => {});
let update = null;
function drawUpdate() {
  const u = update, line = $("set-version"), bar = $("update-note");
  bar.hidden = !(u && u.newer);
  if (u && u.newer) bar.textContent = `Version ${u.latest} is out`;
  if (!u) line.textContent = "";
  else if (u.newer) line.textContent = `Version ${u.current}. Version ${u.latest} is out: brew upgrade --cask optiscan-135, or the page of the release.`;
  else if (/^no release/.test(u.error)) line.textContent = `Version ${u.current}. No release is published yet.`;
  else if (u.error) line.textContent = `Version ${u.current}. GitHub did not answer.`;
  else line.textContent = `Version ${u.current}, the newest.`;
  line.title = u?.error ? `What came back: ${u.error}` : "The version of this program and, once looked for, the newest one on GitHub";
}
async function checkUpdate(force) {
  try { update = await fetch(`/api/update${force ? "?force=1" : ""}`).then((r) => r.json()); } catch { return; }
  drawUpdate();
}
$("update-note").onclick = (e) => { e.preventDefault(); link("release"); };
$("set-update-check").onclick = () => { $("set-version").textContent = "Asking GitHub…"; checkUpdate(true); };
$("set-updates").onchange = () => setPref("updates", $("set-updates").checked);
$("set-support").onclick = (e) => { e.preventDefault(); link("support"); };
$("set-repo").onclick = (e) => { e.preventDefault(); link("repo"); };
$("set-guide").onclick = (e) => { e.preventDefault(); link("guide"); };
// The person sees what the zip will hold and agrees to it before it is written (GET /api/report, support.contents).
const report = $("report-ask");
// The journal of actions, if one is kept, is in it while its box there is ticked, and the list says so.
async function reportProblem() {
  let held;
  const box = $("report-actions");
  if (!report.open) box.checked = true;
  try { held = await fetch(`/api/report${box.checked ? "?actions=1" : ""}`).then((r) => r.json()); } catch { alert("The editor did not answer"); return; }
  if (held.error) { alert(held.error); return; }
  $("report-ask-text").replaceChildren(...held.text.split("\n").filter(Boolean).map((line) => Object.assign(document.createElement("li"), { textContent: line })));
  $("report-actions-row").hidden = held.journal !== true;
  if (!report.open) report.showModal();
}
$("report-actions").onchange = reportProblem;
$("report-keep").onclick = () => report.close();
$("report-go").onclick = () => { report.close(); makeReport(); };
async function makeReport() {
  let out;
  try { out = await fetch("/api/report", { method: "POST", body: JSON.stringify({ actions: !$("report-actions-row").hidden && $("report-actions").checked }) }).then((r) => r.json()); } catch { alert("The editor did not answer"); return; }
  if (out.error) { alert(out.error); return; }
  await link("issue");
  alert(`${out.name} is shown in its folder (${out.path}).\nAttach it to the report that opened in the browser, and say what you did and what happened.`);
}
$("set-report").onclick = reportProblem;
if (pref("updates", true) !== false) checkUpdate(false);

// What the items of the Mac app's Settings and Help menus do (packaging/optiscan_app.py).
window.optiscanMenu = (what) => {
  if (["keys", "panels", "general"].includes(what)) { if (!dialog.open) openSettings(); showPage(what); }
  else if (what === "look-mac" || what === "look-contrast") setLook(what.slice(5));
  else if (what === "scans-choose") chooseScans({});
  else if (what === "scans-default") chooseScans({ default: true });
  else if (what === "scans-show") fetch("/api/reveal", { method: "POST", body: "{}" });
  else if (what === "update-check") { if (!dialog.open) openSettings(); showPage("general"); $("set-update-check").click(); $("set-version").scrollIntoView(); }
  else if (what === "report") reportProblem();
  else if (["support", "repo", "guide"].includes(what)) link(what);
};

export function openSettings() {
  if (dialog.open) return dialog.close();
  note = "";
  drawKeys();
  drawPanels();
  $("set-step").value = String(pref("step", 20));
  $("set-narrow").checked = pref("narrow", true) !== false;
  $("set-exposure").value = String(pref("exposure", 2));
  $("set-look").value = document.documentElement.dataset.look;
  $("set-autoturn").checked = pref("autoturn", true) !== false;
  $("set-grain").checked = pref("grain", false) === true;
  $("set-joinahead").checked = pref("joinahead", false) === true;
  $("set-passorder").value = pref("passorder", "both") === "forward" ? "forward" : "both";
  $("set-motorstep").value = pref("motorstep", "vendor") === "fine" ? "fine" : "vendor";
  $("set-updates").checked = pref("updates", true) !== false;
  drawLearning();
  drawJournal();
  drawInfrared();
  drawMemory();
  drawGraphics();
  drawNotify();
  if (update) drawUpdate(); else $("set-version").textContent = "";
  $("set-reset").textContent = "Reset all settings";
  dialog.showModal();
  dialog.focus();  // the window itself, not its first tab: a ring there looks like a second chosen one
  drawFolder();
  loadFolder();
}
// Infrared (General): only where there is infrared, a scanner with its light connected or a scan with an infrared picture
// open. With an OpticFilm 135 the rows are never shown. The server says what is offered, the ways this scanner can take
// it ("modes": none where there is nothing to choose) and what holds when the person chose nothing (/api/infrared,
// scanner.infrared_choice). Kept as "infrared" (on unless switched off), "infrared_mode" and "infrared_dpi".
const WAYS = [...$("set-infrared-mode").options];
let infrared = { offered: false, modes: [] };
async function drawInfrared() {
  try { infrared = { offered: false, modes: [], ...(await (await fetch("/api/infrared")).json()) }; } catch (e) { infrared = { offered: false, modes: [] }; }  // no answer: not shown
  $("set-infrared").checked = pref("infrared", true) !== false;
  const select = $("set-infrared-mode"), ways = WAYS.filter((o) => infrared.modes.includes(o.value)), kept = infrared.modes.includes(infrared.mode);
  // a way kept from before that this scanner is not asked for: scans go without infrared till another is chosen here
  if (!kept) ways.unshift(Object.assign(new Option("Choose…", ""), { disabled: true }));
  select.replaceChildren(...ways);
  select.value = kept ? infrared.mode : "";
  $("set-infrared-dpi").value = String(infrared.dpi);
  showInfrared();
}
function showInfrared() {
  const on = infrared.offered === true && $("set-infrared").checked, mode = $("set-infrared-mode").value;
  $("set-infrared-row").hidden = infrared.offered !== true;
  $("set-infrared-mode-row").hidden = !on || !infrared.modes.length || (infrared.modes.length === 1 && infrared.modes[0] === mode);  // one way, and that is the one: nothing to choose
  $("set-infrared-dpi-row").hidden = !on || !infrared.modes.includes("separate") || mode !== "separate";  // of the separate pass only
}
// What is learned from the exports (General, "Being tried"; app/scans/learn.py): the switch, off when not said, how much there is, and
// Forget, asked for twice. main.js shows the button that applies it.
async function drawLearning(method = "GET") {
  const forget = $("set-learn-forget"), on = pref("learn", false) === true;
  $("set-learn").checked = on;
  let now = { frames: 0, strips: 0 };
  try { now = await (await fetch("/api/learned", { method })).json(); } catch (e) { /* no answer: nothing to forget */ }
  const many = (n, what) => `${n} ${what}${n === 1 ? "" : "s"}`;
  forget.textContent = "Forget";
  forget.hidden = !now.frames;
  $("set-learn-row-now").hidden = !on && !now.frames;
  $("set-learn-now").textContent = !now.frames ? "Nothing learned yet: export some frames." : `Learned from ${many(now.frames, "exported frame")} of ${many(now.strips, "strip")}${now.strips < 2 ? ": of use from the second strip on." : "."}`;
}
$("set-learn").onchange = async () => {
  await setPref("learn", $("set-learn").checked);
  drawLearning();
  window.dispatchEvent(new Event("optiscan:learn"));
};
$("set-learn-forget").onclick = async () => {
  if ($("set-learn-forget").textContent === "Forget") { $("set-learn-forget").textContent = "Click again to forget"; return; }
  await drawLearning("DELETE");
  window.dispatchEvent(new Event("optiscan:learn"));
};
// The journal of actions (General; app/system/actions.py): off when not said. actions.js tells the actions while it is on; what was
// written stays when it is switched off, until Delete.
async function drawJournal(method = "GET") {
  const on = pref("journal", false) === true;
  $("set-journal").checked = on;
  let now = { actions: 0 };
  try { now = await (await fetch("/api/journal", { method })).json(); } catch (e) { /* no answer: nothing to delete */ }
  $("set-journal-row-now").hidden = !on && !now.actions;
  $("set-journal-delete").hidden = !now.actions;
  $("set-journal-now").textContent = now.actions ? `${now.actions} action${now.actions === 1 ? "" : "s"} written down, on this computer only.` : "Nothing written down yet.";
}
$("set-journal").onchange = async () => {
  const on = $("set-journal").checked;
  await setPref("journal", on);  // the server takes no action before it has this
  window.optiscanJournal = on;
  drawJournal();
};
$("set-journal-delete").onclick = () => drawJournal("DELETE");
// A notification when a scan or repair ends (General): shown where the system can; "notify" is read by app/scanning/scanner.py (notify_end).
async function drawNotify() {
  $("set-notify").checked = pref("notify", false) === true;
  let offered = false;
  try { offered = (await (await fetch("/api/notify")).json()).offered === true; } catch (e) { /* no answer: not shown */ }
  $("set-notify-row").hidden = !offered;
}
$("set-notify").onchange = () => setPref("notify", $("set-notify").checked);
// The graphics card (General): shown where the dust repair can use one; "graphics" is read by app/scans/dust.py before a repair.
async function drawGraphics() {
  $("set-graphics").checked = pref("graphics", true) !== false;
  let offered = false;
  try { offered = (await (await fetch("/api/graphics")).json()).offered === true; } catch (e) { /* no answer: not shown */ }
  $("set-graphics-row").hidden = !offered;
}
$("set-graphics").onchange = () => setPref("graphics", $("set-graphics").checked);
// Memory (General): the limit the program aims for, in GB ("memory", read by app/server.py once a second), and what it takes
// now, told anew while the window is open. Nothing kept: the usual limit, half of the computer's memory.
let memoryTimer = 0;
async function drawMemory() {
  clearTimeout(memoryTimer);
  let now = null;
  try { const r = await fetch("/api/memory"); if (r.ok) now = await r.json(); } catch (e) { /* no answer: the row is not shown */ }
  $("set-memory-row").hidden = $("set-memory-now").hidden = !now;
  if (!now) return;
  const slider = $("set-memory");
  if (document.activeElement !== slider || !slider.max) {
    slider.min = now.least; slider.max = now.most;
    slider.value = pref("memory", now.usual);
  }
  showMemory();
  $("set-memory-now").textContent = now.used ? `The program takes ${(now.used / 2 ** 30).toFixed(1)} GB now, of ${now.most} GB in this computer.` : "";
  if (dialog.open) memoryTimer = setTimeout(drawMemory, 2000);
}
const showMemory = () => { $("set-memory-value").textContent = `${$("set-memory").value} GB`; };
$("set-memory").oninput = showMemory;
$("set-memory").onchange = () => setPref("memory", Number($("set-memory").value));
$("set-infrared").onchange = () => { setPref("infrared", $("set-infrared").checked); showInfrared(); };
$("set-infrared-mode").onchange = () => { setPref("infrared_mode", $("set-infrared-mode").value); showInfrared(); };
$("set-infrared-dpi").onchange = () => setPref("infrared_dpi", Number($("set-infrared-dpi").value));
$("set-close").onclick = () => dialog.close();
$("set-keys-defaults").onclick = () => { recording = null; note = ""; setPref("keys", {}); drawKeys(); };
$("set-panels-all").onclick = () => { setPref("hidden", []); applyPanels(); drawPanels(); };
for (const [id, name, value] of [["set-step", "step", () => +$("set-step").value], ["set-narrow", "narrow", () => $("set-narrow").checked]])
  $(id).onchange = () => { setPref(name, value()); window.dispatchEvent(new Event("optiscan:steps")); };  // main.js: the frames begin anew
$("set-exposure").onchange = () => setPref("exposure", +$("set-exposure").value);
// The look of the page (look.css): here, in the Dust window inside it, and kept for the next start.
function setLook(look) {
  document.documentElement.dataset.look = look;
  const inner = $("dust-tab")?.contentDocument?.documentElement;
  if (inner) inner.dataset.look = look;
  $("set-look").value = look;
  setPref("look", look);
}
$("set-look").onchange = () => setLook($("set-look").value);
$("set-autoturn").onchange = () => setPref("autoturn", $("set-autoturn").checked);
// Parts being tried: hidden until switched on here (style.css hides by the classes), kept for the next start.
function applyTrials() {
  document.documentElement.classList.toggle("no-grain", pref("grain", false) !== true);
}
applyTrials();
$("set-grain").onchange = () => { setPref("grain", $("set-grain").checked); applyTrials(); };
$("set-passorder").onchange = () => setPref("passorder", $("set-passorder").value);  // read by app/scanning/scanner.py before a scan
$("set-motorstep").onchange = () => setPref("motorstep", $("set-motorstep").value);  // read by app/scanning/scanner.py before every job
$("set-joinahead").onchange = () => setPref("joinahead", $("set-joinahead").checked);  // read by app/scanning/scanner.py before a scan
// Two clicks: the first only asks.
$("set-reset").onclick = async () => {
  if ($("set-reset").textContent !== "Click again to reset") { $("set-reset").textContent = "Click again to reset"; return; }
  await resetPrefs();
  location.reload();
};

action("settings", "Settings", "Meta+Comma", openSettings, { everywhere: true, group: "Program" });
action("panels", "Side panels on/off", "Tab", togglePanels, { group: "Program" });
showPage("keys");
applyPanels();
