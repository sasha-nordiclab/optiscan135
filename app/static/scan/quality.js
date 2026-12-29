// The "Scan quality" section: for every frame of the opened scan a small set of bars (red, green, blue: how full
// the sensor was in that pass, measured on its lines; nothing worked out for other exposures) and the sharpness of
// the frame shown. Reads /api/scan and /api/frame/<n>/sharpness|noise; hears the scanner snapshot that scanner.js passes on
// ("optiscan:snapshot") only to know that a pass is under way. Nothing here talks to the scanner.
const $ = (id) => document.getElementById(id);
const COLOURS = ["red", "green", "blue"];  // the channels of a fill, in this order: a bar's colour is its place, never text of the scan
const NAMES = { red: "Red", green: "Green", blue: "Blue" };
const HEADROOM = 0.9;      // meter.HEADROOM: the thinnest place of the film should stay below this share
const LOW = 0.5;           // the range to keep the fullest colour in starts at this share of the headroom
const SHOW_CLIPPED = 0.001; // a clipped share above this is shown red

let scanning = false;
const pct = (v) => `${Math.round(100 * v)} %`;

let frameNow = 0, frameFills = {}, hand = false, bare = new Set();  // hand: a scan of a scanner fed by hand; bare: its frames without the infrared picture that was asked for
const frameNoise = {};
const stops = (a, b) => (a > 0 && b > 0 ? Math.log2(a / b).toFixed(1) : "–");

// The bars of a frame show how full the sensor is: the share of the converter's scale or of the pixel's well,
// whichever is fuller (at the gain of the long exposures red, green and blue fill the pixel before the converter).
const unknown = (f) => !!f.not_measured?.includes("well");  // a model whose pixel nobody measured: the converter alone is shown
const sensor = (f, e) => (f.well && f.basis === "film" ? f.well[e > 2 ? 1 : 0].map((w) => Math.max(1, w)) : [1, 1, 1]);
function onSensor(f, each) {  // each: the exposure of every colour
  return f.channels.map((ch, i) => {
    const w = sensor(f, each[i])[i];
    return { ...ch, peak: ch.peak * w, typical: ch.typical * w, floor: (ch.floor ?? 0) * w };
  });
}
function hint(n, f) {
  const nz = frameNoise[n];
  const lines = f.channels.map((ch, i) => {
    const z = nz && nz[i];
    return `${NAMES[COLOURS[i]]}: ${Math.round(100 * (ch.floor ?? 0))}–${Math.round(100 * ch.peak)} % of the scale, ${stops(ch.peak, ch.floor ?? 0)} stops`
      + (z ? `; signal to noise ${Math.round(z.snr)}, ${Math.round(z.dense_snr)} in the densest film; ${stops(ch.peak * 65535, z.dense_noise)} stops above the noise` : "");
  });
  const then = (f.passes?.length > 1 ? `\nScanned with OptiScan, passes at ${f.passes.join(", ")}: `
    + (f.each ? `each colour is shown in its own pass (red at ${f.each[0]}, green at ${f.each[1]}, blue at ${f.each[2]}).` : "the bars are the first pass.") : "")
    + (unknown(f) ? "\nThe bars show how full the converter is. How much light the pixel itself holds is not measured on this model."
      : hand ? "\nThe bars show how full the converter is." : "\nThe bars show how full the sensor is: the pixel or the converter, whichever fills first.")
    + (bare.has(window.optiscanLabel?.(n) ?? n) ? "\nNo infrared picture of this frame: its dust is marked by hand." : "");
  return `Frame ${window.optiscanLabel?.(n) ?? n}, as scanned at exposure ${f.exposure ?? "?"}\n${lines.join("\n")}\nNoise is that of the scanner and the grain of the film together.${then}`;
}
function show() {
  const box = $("q-sets");
  box.replaceChildren();
  const head = document.createElement("div");
  head.className = "note";
  const none = !Object.keys(frameFills).length;
  head.textContent = scanning ? "Measured after the pass" : none ? "No scan open"
    : Object.values(frameFills).some(unknown) ? "Pixel not measured on this model"
    : hand ? "Converter fill as scanned" : "Sensor fill as scanned";
  box.append(head);
  box.classList.toggle("waiting", scanning);
  for (const [n, measured] of Object.entries(frameFills)) {
    const f = { ...measured, channels: onSensor(measured, measured.each || Array(3).fill(measured.exposure ?? 1)) };
    const top = f.headroom ?? HEADROOM, low = top * LOW;
    const lead = f.channels.reduce((a, b) => (b.peak > a.peak ? b : a));
    const set = document.createElement("div");
    set.className = `q-set${+n === frameNow ? " on" : ""}`;
    set.title = hint(n, measured);
    const cut = f.channels.some((ch) => ch.clipped > SHOW_CLIPPED || (ch.zero ?? 0) > SHOW_CLIPPED);
    let html = `<span class="q-set-n">${window.optiscanLabel?.(n) ?? n}</span><div class="q-set-bars">`;
    f.channels.forEach((ch, i) => {
      const from = Math.min(100, 100 * (ch.floor ?? 0));
      html += `<div class="q-bar mini ${COLOURS[i]}"><div class="q-zone" style="left:${100 * low}%;width:${100 * (top - low)}%"></div>`
        + `<div class="q-fill" style="left:${from}%;width:${Math.max(0.5, Math.min(100, 100 * ch.peak) - from)}%"></div>`
        + `<div class="q-tick" style="left:${100 * top}%"></div></div>`;
    });
    const where = lead.peak > top ? "over" : lead.peak < low ? "under" : "good";
    html += `</div><span class="q-num ${cut ? "over" : where}">${pct(lead.peak)}</span>`;
    set.innerHTML = html;
    set.onclick = () => document.querySelector(`#strip-box .win[data-n="${n}"]`)?.click();  // chooses the frame for the whole page
    box.append(set);
  }
  for (let i = 1; none && i <= 6; i++) {  // nothing measured yet: the places of six frames, faint
    const set = document.createElement("div");
    set.className = "q-set empty";
    set.innerHTML = `<span class="q-set-n">${i}</span><div class="q-set-bars">${'<div class="q-bar mini"></div>'.repeat(3)}</div><span class="q-num">–</span>`;
    box.append(set);
  }
}

// ---------- the opened scan ----------
async function loadFill() {
  try {
    const info = await (await fetch("/api/scan")).json();
    if (info.ready) {
      hand = !!info.by_hand;
      bare = new Set(info.no_infrared || []);
      frameFills = Object.fromEntries((info.frames || []).filter((f) => f.fill).map((f) => [f.number, f.fill]));
      show();
      measureNoise();
      return;
    }
    if (info.error === "no scan") { show(); return; }
  } catch (e) { /* the server is busy; ask again */ }
  setTimeout(loadFill, 1000);
}
show();
loadFill();
// another scan was opened in this page (scanner.js): nothing measured on the one before holds
window.addEventListener("optiscan:opened", () => {
  sharpCache.clear();
  for (const n of Object.keys(frameNoise)) delete frameNoise[n];
  loadFill();
});

// ---------- a pass under way: the sets stay where they are, dimmed; the new scan brings its own when it opens ----------
let pressed = 0;
window.addEventListener("optiscan:pass-start", () => { pressed = 6; setScanning(true); });
window.addEventListener("optiscan:snapshot", (e) => {
  if (e.detail.busy === "scan") pressed = 0;
  setScanning(e.detail.busy === "scan" || pressed-- > 0);
});
function setScanning(on) {
  if (on === scanning) return;  // the snapshot comes every half second: draw only on a change
  scanning = on;
  show();
}

// ---------- the sharpness of the frame shown ----------
const sharpCache = new Map();
let wanted = 0;
function describe(r) {  // [the line, its hint]
  const dpi = (a) => (a.status === "cutoff" ? `~${a.detail_dpi}` : a.status === "full" ? `${r.nominal_dpi}` : null);  // null: no number to give
  const axis = (a) => (a.status === "full" ? `full ${dpi(a)} dpi` : dpi(a) ? `${dpi(a)} dpi` : "no detail above the noise");
  const [across, along] = [r.across, r.along];
  if (across.status === "small") return ["Sharpness: frame too small", "The frame is too small to measure its grain"];
  if (across.status === "flat" && along.status === "flat") return ["Sharpness: flat picture", "A flat picture: nothing to measure"];
  const line = across.status === "full" && along.status === "full" ? `full, ${r.nominal_dpi} dpi`
    : dpi(across) ? `${dpi(across)} dpi across, ${dpi(along) ?? "none"} along`
    : dpi(along) ? `none across, ${dpi(along)} dpi along` : "no detail above the noise";
  return [`Sharpness: ${line}`,
    `Detail to ${axis(across)} across the film and ${axis(along)} along it, of the ${r.nominal_dpi} dpi of the scan; measured from the grain`];
}
async function sharpness(n) {
  wanted = n;
  const line = $("q-sharp");
  if (!sharpCache.has(n)) {
    line.textContent = "Sharpness: measuring…";
    sharpCache.set(n, fetch(`/api/frame/${n}/sharpness`).then((r) => (r.ok ? r.json() : Promise.reject(r.status))));
  }
  try {
    const r = await sharpCache.get(n);
    if (wanted === n) [line.textContent, line.title] = describe(r);
  } catch (e) {
    sharpCache.delete(n);
    if (wanted === n) line.textContent = "Sharpness: not measured";
  }
}
// ---------- the signal to noise of the frames: measured one after another, for the hints of the sets ----------
let noiseRun = 0;
async function measureNoise() {
  const run = ++noiseRun;
  for (const n of Object.keys(frameFills)) {
    if (frameNoise[n]) continue;
    try {
      const r = await fetch(`/api/frame/${n}/noise`).then((x) => (x.ok ? x.json() : Promise.reject(x.status)));
      if (run !== noiseRun) return;
      if (r.channels.length) frameNoise[n] = r.channels;
      const set = $("q-sets").querySelectorAll(".q-set")[Object.keys(frameFills).indexOf(n)];
      if (set) set.title = hint(n, frameFills[n]);
    } catch (e) { return; }
  }
}
window.addEventListener("optiscan:frame", (e) => { if (e.detail?.frame && !e.detail.saved) { frameNow = e.detail.frame; show(); sharpness(e.detail.frame); } });
