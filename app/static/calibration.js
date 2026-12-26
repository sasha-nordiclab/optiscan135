// The "Calibration" section: what is stored about the sensor of this scanner (read noise, bad pixels left out of
// every picture) and the two ways to make it: a quick pass over an empty holder, or the dark and white lines that
// every scan already carries. Needs /api/calibration, /api/calibration/from-scan, /api/scanner/calibrate and the
// scanner snapshot that scanner.js passes on as the window event "optiscan:snapshot".
const $ = (id) => document.getElementById(id);
let state = null, snap = null, scanName = null, target = null, scanHand = false;  // target: what /api/open and from-scan take for the open scan; scanHand: it was made by a scanner fed by hand

async function load() {
  try { state = await (await fetch("/api/calibration")).json(); } catch (e) { return; }
  show();
}

let shown = "";
function show() {
  const box = $("cal-state");
  // the text and its button are built anew only when what they say changes: a snapshot comes every half second, and a
  // button replaced under the pointer loses the click
  const hand = !!snap?.by_hand, key = JSON.stringify([state?.date, state?.applied, state?.columns?.length, scanName, hand]);
  if (key !== shown) { shown = key; draw(box, hand); }
  const busy = !!snap?.busy;
  $("cal-run").hidden = hand || snap?.limits?.whole_pass === false;  // a scanner that makes no pass over an empty holder
  $("cal-run").disabled = busy || !snap?.connected;
  $("cal-scan").hidden = hand;
  $("cal-scan").disabled = busy || !scanName || scanHand;  // a frame of a scanner fed by hand carries no such lines
}
function draw(box, hand) {
  box.replaceChildren();
  const line = (text) => { const d = document.createElement("div"); d.textContent = text; box.append(d); return d; };
  if (hand) { line("This scanner is calibrated before every pass: there is nothing to do here."); return; }
  if (!state || !state.date) {
    line("Not calibrated");
  } else {
    const s = state.summary || {};
    const noise = ["red", "green", "blue"].map((c) => (s[c] ? s[c].dark_noise.toFixed(0) : "?")).join(" / ");
    line(`Calibrated ${state.date.replace("T", " ").slice(0, 16)}${state.model && state.model !== "135" ? `, an OpticFilm ${state.model}` : ""}`);
    line(`Read noise R/G/B ${noise} counts`);
    const n = state.columns.length;
    line(n ? `${n} bad ${n === 1 ? "pixel" : "pixels"} left out` : "No bad sensor pixels");
    if (scanName && state.columns.length && state.applied !== state.date) {
      const again = line("This scan lacks it: ");
      const b = document.createElement("button");
      b.textContent = "Open again";
      b.title = "Open the scan again with the bad sensor pixels left out";
      b.onclick = async () => {
        await fetch("/api/open", { method: "POST", body: JSON.stringify(target) });
        location.reload();
      };
      again.append(b);
    }
  }
}

$("cal-run").onclick = async () => {
  $("cal-run").disabled = true;
  try {
    window.dispatchEvent(new Event("optiscan:reset-live"));  // scanner.js: the live strip starts again
    await (await fetch("/api/scanner/calibrate", { method: "POST", body: "{}" })).json();
  } catch (e) { /* the next snapshot says what happened */ }
};
$("cal-scan").onclick = async () => {
  const res = await fetch("/api/calibration/from-scan", { method: "POST", body: JSON.stringify(target) });
  const data = await res.json();
  if (!res.ok) { $("cal-state").textContent = data.error || "Could not calibrate from this scan"; return; }  // stays until what it shows changes
  location.reload();
};

window.addEventListener("optiscan:snapshot", (e) => {
  const before = snap;
  snap = e.detail;
  if (before?.busy === "calibrate" && !snap.busy) load();  // a new calibration was stored
  else show();
});
const readScan = () => fetch("/api/scan").then((x) => x.json()).then((info) => { scanName = info.name || null; scanHand = !!info.by_hand; target = info.elsewhere ? { path: info.path } : { name: info.name }; show(); }).catch(() => {});
readScan();
load();
window.addEventListener("optiscan:opened", () => { readScan().then(load); });  // another scan was opened in this page (scanner.js)
