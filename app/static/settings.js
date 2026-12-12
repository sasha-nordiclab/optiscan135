// The settings window and the keyboard: which key does what, which panels are shown, the start-up choices.
// Other modules name their actions with action(); this one listens to the keys and lets the person change them.
import { pref, resetPrefs, setPref } from "./prefs.js";

const $ = (id) => document.getElementById(id);

// ---------- actions and their keys ----------
const actions = new Map();  // id -> {id, label, combo (the default), down, up, repeat}
// `down` runs on the key; `up`, when given, on its release; `repeat`: also while the key is held.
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

// The key of an action as shown to the person, "" when it has none (for the hints).
export function keyOf(id) {
  const a = actions.get(id), key = a ? bound(a) : "";
  return key ? pretty(key) : "";
}

const tag = () => document.activeElement?.tagName || "";
const typing = () => /^(SELECT|INPUT|TEXTAREA)$/.test(tag()) && document.activeElement.type !== "range";
const dialogOpen = () => !!document.querySelector("dialog[open]");

window.addEventListener("keydown", (e) => {
  if (dialogOpen()) return;
  const combo = comboOf(e);
  if (!combo) return;
  const a = [...actions.values()].find((x) => bound(x) === combo);
  if (!a) return;
  if (!e.metaKey && !e.ctrlKey && typing()) return;                              // the key belongs to the field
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
// ["scans", "Scans"] is left out since 2026-12-11: opening other scans is put away.
const PANELS = [["scanner", "Scanner"], ["quality", "Scan quality"], ["sc-frames", "Frames"], ["calibration", "Calibration"], ["frames-cut", "Cut table"], ["frame-section", "Frame"],
  ["detail-section", "Detail"], ["steps-section", "Correction steps"], ["strip", "Pass strip"], ["filmstrip", "Frame strip"],
  ["navigator", "Navigator"], ["viewbar", "View buttons"], ["status", "Status line"]];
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

function drawKeys() {
  const body = $("set-keys-body");
  body.replaceChildren();
  for (const a of actions.values()) {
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

// Gives the action this key; an action that had it is left without one.
function assign(a, combo) {
  const keys = { ...pref("keys", {}) };
  note = "";
  if (combo) {
    for (const other of actions.values()) {
      if (other !== a && bound(other) === combo) { keys[other.id] = ""; note = `${pretty(combo)} was “${other.label}”: that one has no key now.`; }
    }
  }
  if (combo === a.combo) delete keys[a.id]; else keys[a.id] = combo;
  recording = null;
  setPref("keys", keys);
  drawKeys();
}

dialog.addEventListener("keydown", (e) => {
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

// The scans folder: where the passes are written and the list of scans comes from (server.py scans_folder). The Mac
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
// buttons that change or show it. Default goes back to the folder the program starts with (DEFAULT_SCANS of server.py).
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
}
async function loadFolder() {
  try { folderInfo = await fetch("/api/scans/folder").then((r) => r.json()); } catch { return; }
  drawFolder();
}
$("set-folder-choose").onclick = () => chooseScans({});
$("set-folder-default").onclick = () => chooseScans({ default: true });
$("set-folder-show").onclick = () => fetch("/api/reveal", { method: "POST", body: "{}" });
window.addEventListener("resize", () => { if (dialog.open) drawFolder(); });

// What the items of the Mac app's Settings menu do (packaging/macos/optiscan_app.py).
window.optiscanMenu = (what) => {
  if (["keys", "panels", "general"].includes(what)) { if (!dialog.open) openSettings(); showPage(what); }
  else if (what === "look-mac" || what === "look-contrast") setLook(what.slice(5));
  else if (what === "scans-choose") chooseScans({});
  else if (what === "scans-default") chooseScans({ default: true });
  else if (what === "scans-show") fetch("/api/reveal", { method: "POST", body: "{}" });
};

export function openSettings() {
  if (dialog.open) return dialog.close();
  note = "";
  drawKeys();
  drawPanels();
  $("set-step").value = String(pref("step", 10));
  $("set-exposure").value = String(pref("exposure", 2));
  $("set-look").value = document.documentElement.dataset.look;
  $("set-autoturn").checked = pref("autoturn", true) !== false;
  $("set-reset").textContent = "Reset all settings";
  dialog.showModal();
  drawFolder();
  loadFolder();
}
$("set-close").onclick = () => dialog.close();
$("set-keys-defaults").onclick = () => { recording = null; note = ""; setPref("keys", {}); drawKeys(); };
$("set-panels-all").onclick = () => { setPref("hidden", []); applyPanels(); drawPanels(); };
$("set-step").onchange = () => setPref("step", +$("set-step").value);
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
// Two clicks: the first only asks.
$("set-reset").onclick = async () => {
  if ($("set-reset").textContent !== "Click again to reset") { $("set-reset").textContent = "Click again to reset"; return; }
  await resetPrefs();
  location.reload();
};

action("settings", "Settings", "Meta+Comma", openSettings);
action("panels", "Side panels on/off", "Tab", togglePanels);
showPage("keys");
applyPanels();
