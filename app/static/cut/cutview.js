// The right half of the cut table: the chosen frame as it is cut now, whole ("Fit") or at full size ("100 %", one
// pixel of the scan to one of the screen), with a small window that shows and sets the place the full size view shows.
// The frame is one picture moved about by the page itself, so dragging, the wheel and the small window answer at
// once: the frame's preview stands stretched until the server's full-size render of the part in view
// (/api/frame/N/detail.jpg?x=…, what an export writes there) has come and lies over it. A frame comes in three steps,
// each in place of the one before: a small picture at once (0.03 s), the part in view at full size (0.2 s), then the
// whole preview under it (0.5 s) and a wider sharp part. The picture on the screen stays until the next one is
// there: after a cut the old one, under the sharp one the soft one. A request nobody waits for any more is given up
// (AbortController; "for=" lets the server stop rendering it).
// Its only contacts with the rest of the page: which frame is chosen (the .on box of the strip), the class of #app
// that says the cut table is shown, and the "optiscan:cut" event cut.js sends when the frames have been cut again.
import { zoomButtons, percentText, markZoomButtons, loupeSwitch, loupeSpot, LOUPE, MAGS, within, loupeStepper } from "../shared/viewbar.js";
import { pref, setPref } from "../shared/prefs.js";

const $ = (id) => document.getElementById(id);
const app = $("app"), view = $("cut-view"), stage = $("cut-stage"), soft = $("cut-big"), sharp = $("cut-sharp"), nav = $("cut-nav"), patch = $("cut-nav-patch");
const MARGIN = 12, TOP = 44;  // TOP: the room the zoom buttons take above the frame, whole or not: the first lines of a large frame stop below them
let frame = 0, dpi = 0, cx = 0.5, cy = 0.5, full = [1, 1], stamp = Date.now(), timer = 0, drag = null, sharpUrl = "";

const shown = () => app.classList.contains("tab-cut") && app.style.display !== "none";
const chosen = () => +(document.querySelector("#strip-box .win.on")?.dataset.n || document.querySelector("#strip-box .win")?.dataset.n || 0);
const clamp = (v, half) => (half >= 0.5 ? 0.5 : Math.min(1 - half, Math.max(half, v)));

// The bar of the view is the Scan tab's (viewbar.js): the size is "whole" (the frame in the view), "width" (its width across the
// view) or screen pixels (CSS) per pixel of the frame.
const dpr = () => window.devicePixelRatio || 1;
let mode = 1 / dpr();  // the view opens at full size
const bar = $("cut-view-bar");
bar.innerHTML = zoomButtons("cut-zoom", "frame", "one pixel of the scan to one of the screen; a double click on the picture goes there and back", false) +
  '<span id="cut-view-zoom" title="The size shown: 100 % is one pixel of the scan to one of the screen. Pinch, or hold Cmd or Ctrl and scroll, to change it (up to 800 %)"></span>' +
  '<span class="seg"><button id="cut-loupe-on" title="Loupe: a window by the pointer over the large picture shows the place under it at full size, and closer when the picture itself is that large already. Alt and the wheel change it to 200 and 400 %">Loupe</button></span>';
const loupe = document.createElement("div");
loupe.id = "cut-loupe"; loupe.hidden = true; loupe.dataset.fit = "float";
stage.dataset.tip = "";  // no hint over the picture: it would lie on it
loupe.dataset.tip = ""; loupe.innerHTML = "<canvas></canvas><span></span>";
view.append(loupe);
const glass = loupe.querySelector("canvas"), glassCtx = glass.getContext("2d");
let mag = MAGS.includes(pref("cutview-loupe-mag")) ? pref("cutview-loupe-mag") : 1, pointer = null;
const stepLoupe = loupeStepper();
const ZOOM_MOST = 8;  // the largest size, times full size
function fitZoom() { const r = view.getBoundingClientRect(); return Math.max(0.01, Math.min((r.width - 2 * MARGIN) / full[0], (r.height - MARGIN - TOP) / full[1])); }
function widthZoom() { return Math.max(0.01, (view.getBoundingClientRect().width - 2 * MARGIN) / full[0]); }
const scale = () => (mode === "whole" ? fitZoom() : mode === "width" ? widthZoom() : mode);
const loupeSw = loupeSwitch($("cut-loupe-on"), "cutview-loupe", () => paintLoupe());
const middle = (r, m = mode) => r.height / 2 + (m === "whole" ? (TOP - MARGIN) / 2 : TOP / 2);  // the height of the frame's middle in the view
function place() {  // where the picture lies in the view, and the small window's rectangle
  if (frame && typeof mode === "number" && mode < fitZoom()) mode = "whole";  // a small frame (a preview) is not shown smaller than the view
  const r = view.getBoundingClientRect(), z = scale();
  const w = full[0] * z, h = full[1] * z;
  const sw = Math.min(1, r.width / w), sh = Math.min(1, (r.height - TOP) / h);  // the frame is seen below the bar
  cx = clamp(cx, sw / 2); cy = clamp(cy, sh / 2);
  Object.assign(stage.style, { width: `${w}px`, height: `${h}px`, transform: `translate(${Math.round(r.width / 2 - cx * w)}px, ${Math.round(middle(r) - cy * h)}px)` });
  const moves = sw < 0.999 || sh < 0.999;
  $("cut-nav").hidden = !moves;  // the whole frame is on screen: nothing to navigate
  patch.hidden = !moves;
  Object.assign(patch.style, { left: `${(cx - sw / 2) * 100}%`, top: `${(cy - sh / 2) * 100}%`, width: `${sw * 100}%`, height: `${sh * 100}%` });
  stage.classList.toggle("full", moves);
  const pct = z * dpr() * 100;
  markZoomButtons(document.querySelectorAll("#cut-zoom button"), mode, pct, fitZoom() * dpr() * 1.001);
  $("cut-view-zoom").textContent = percentText(pct);
  paintLoupe();
}
// To a size ("width", "whole", or times full size), the place (x, y) of the screen staying where it is.
function zoomTo(to, x, y) {
  const r = view.getBoundingClientRect(), old = scale(), k = dpr();
  const was = middle(r), px = (x ?? r.left + r.width / 2) - r.left - r.width / 2, sy = (y ?? r.top + middle(r)) - r.top;  // the point, from the middle of the view across, from its top down
  const fx = cx + px / (full[0] * old), fy = cy + (sy - was) / (full[1] * old);  // the place of the frame under it
  if (typeof to === "number") { const z = within(to / k, fitZoom(), ZOOM_MOST / k); mode = z <= fitZoom() * 1.001 ? "whole" : z; } else mode = to;
  const z = scale();
  cx = fx - px / (full[0] * z); cy = fy - (sy - middle(r)) / (full[1] * z);
  place();
  sharpen();
}
// Zoom by a factor about a point of the screen (pinch, Ctrl or Cmd with the wheel).
function zoomBy(factor, x, y) {
  let times = scale() * dpr() * factor;
  if (Math.abs(times - 1) < 0.03 && Math.abs(Math.log(factor)) < 0.02) times = 1;  // a slow pinch settles on 100 %
  zoomTo(times, x, y);
}

// The sharp picture: the part of the frame in view rendered at full size by the server, laid over the stretched
// preview at its own place. Asked for when the view has rested a moment: first exactly what is seen (the quickest
// render), then, once that is shown, half as much again around it, so that a small move stays covered. While the
// picture is dragged the last one moves with it. Only the newest request counts: the one before is aborted here and
// given up by the server.
const SHARP_FROM = 0.4, AROUND = 1.5, MOST = 4096, REST = 120, WIDER = 300;
let sharpTimer = 0, sharpAsk = null, sharpBlob = "";
function sharpen() { clearTimeout(sharpTimer); sharpTimer = setTimeout(() => askSharp(1), REST); }
// A picture asked of the server as bytes, so that the request can be dropped: (url, signal) -> an object URL.
const pictureOf = (url, signal) => fetch(url, { signal }).then((r) => (r.ok ? r.blob() : Promise.reject(new Error(r.status)))).then((b) => URL.createObjectURL(b));
function dropSharp() {  // no sharp picture, and none on its way
  clearTimeout(sharpTimer); sharpAsk?.abort(); sharpAsk = null;
  sharp.hidden = true; sharp.removeAttribute("src"); sharpUrl = ""; sharpBox = null; sharpBusy = false;
  if (sharpBlob) { URL.revokeObjectURL(sharpBlob); sharpBlob = ""; }
}
function askSharp(around = 1) {
  const z = scale();
  if (!frame || softBusy) return;  // nothing of the frame is shown yet: asked when it is (the load of the soft picture)
  if (z * dpr() < SHARP_FROM) return wantBig();  // small on the screen: the preview has all that can be seen
  const r = view.getBoundingClientRect(), [W, H] = full;
  const w = Math.min(W, MOST, Math.round((r.width / z) * around)), h = Math.min(H, MOST, Math.round((r.height / z) * around));
  const x0 = Math.min(Math.max(Math.round(cx * W - w / 2), 0), W - w), y0 = Math.min(Math.max(Math.round(cy * H - h / 2), 0), H - h);  // as the server places it
  const url = `/api/frame/${frame}/detail.jpg?x=${cx.toFixed(5)}&y=${cy.toFixed(5)}&w=${w}&h=${h}&t=${stamp}&for=cut`;
  if (url === sharpUrl) return;
  if (sharpBox && !sharp.hidden && sharpBox.frame === frame && sharpBox.stamp === stamp && sharpBox.around >= around) {  // the last one still covers the view: nothing to ask
    const vx0 = cx * W - r.width / z / 2, vy0 = cy * H - r.height / z / 2;
    if (vx0 >= sharpBox.x0 - 1 && vy0 >= sharpBox.y0 - 1 && vx0 + r.width / z <= sharpBox.x0 + sharpBox.w + 1 && vy0 + r.height / z <= sharpBox.y0 + sharpBox.h + 1) return wantBig();
  }
  sharpUrl = url;
  sharpBusy = around === 1 || !sharpBox; busy();  // the wider one comes behind a sharp picture already shown: no mark for it
  sharpAsk?.abort();
  const ask = (sharpAsk = new AbortController()), box = { frame, stamp, x0, y0, w, h, around };
  pictureOf(url, ask.signal).then((src) => {
    if (sharpUrl !== url) { URL.revokeObjectURL(src); return; }
    const next = new Image();  // decoded before it takes the place of the last one: no blank between the two
    next.onload = () => {
      if (sharpUrl !== url) { URL.revokeObjectURL(src); return; }
      const old = sharpBlob;
      sharp.src = sharpBlob = src; sharpBox = box;
      Object.assign(sharp.style, { left: `${(x0 / W) * 100}%`, top: `${(y0 / H) * 100}%`, width: `${(w / W) * 100}%`, height: `${(h / H) * 100}%` });
      sharp.hidden = false;
      if (old) URL.revokeObjectURL(old);
      sharpBusy = false; busy(); paintLoupe();
      wantBig();  // what is looked at is sharp: now the whole preview under it, then the wider sharp part
      if (around < AROUND && !bigBusy) { clearTimeout(sharpTimer); sharpTimer = setTimeout(() => askSharp(AROUND), WIDER); }  // (behind the preview, when that is still to come: its load asks)
    };
    next.src = src;
  }).catch(() => { if (sharpUrl === url) { sharpUrl = ""; sharpBusy = false; busy(); wantBig(); } });  // aborted, superseded (409) or failed: the soft picture stays
}
let sharpBox = null;
// The soft picture: the frame's whole preview (thumb.jpg?size=2048, 0.5 s the first time), loaded aside and put in
// when it is whole, so that what is on the screen (the small picture of a frame just chosen, the picture of before
// of a frame cut again) stays until then. It waits for the sharp part of the view: the two rendered together took
// twice as long each.
const SMALL = 960;
let softWant = "", bigUrl = "", bigBusy = false;
const smallOf = (n) => `/api/frame/${n}/thumb.jpg?size=${SMALL}&v=${stamp}`;
// The frames on either side, small, once the one looked at is whole: the server and the browser keep them, and the next
// frame is there at the click.
const ahead = new Map();
function warm() {
  for (const n of [frame + 1, frame - 1]) {
    const url = smallOf(n);
    if (ahead.get(n) === url || !document.querySelector(`#strip-box .win[data-n="${n}"]`)) continue;
    ahead.set(n, url);
    new Image().src = url;
  }
}
function wantBig() {
  const url = softWant;
  if (!url || bigUrl === url) return;
  bigUrl = url; bigBusy = true; busy();
  const img = new Image();
  img.onload = () => { if (softWant === url) soft.src = url; };  // the server keeps it: asked again, it is there at once
  img.onerror = () => { if (softWant === url) { bigBusy = softBusy = false; busy(); } };
  img.src = url;
}
// The mark that a picture is on its way: the preview of a frame just chosen or turned, or the sharp picture of the view.
let softBusy = false, sharpBusy = false, coming = false;  // coming: another frame's first picture is loaded aside, the last frame stays on the screen
function busy() {
  view.classList.toggle("busy", coming || softBusy || sharpBusy || bigBusy);
  $("cut-view-note").textContent = coming || softBusy ? "Loading…" : sharpBusy ? "Full size…" : bigBusy ? "Loading…" : "";
}
// The soft picture has come: it is shown, a sharp one of the cut before it goes, and the sharp one of this is asked for
// (not before: the two renders together took twice as long each).
soft.addEventListener("load", () => {
  softBusy = false; soft.style.visibility = "";
  if (soft.getAttribute("src") === softWant) {
    bigBusy = false;
    if (sharpBox && sharpBox.stamp !== stamp) { sharp.hidden = true; sharpBox = null; }  // of the cut before; the one of this cut may be on its way
    setTimeout(warm, WIDER);
  }
  busy(); paintLoupe(); askSharp(sharpBox && !sharp.hidden && sharpBox.stamp === stamp ? AROUND : 1);  // the view is sharp already: the wider part
});
soft.addEventListener("error", () => { softBusy = false; busy(); wantBig(); });

function setMode(m) { zoomTo(+m || m); }

// Asked again while it waits for the server or a picture (a frame turned twice in a row), the asking of before gives
// up after that wait: finishing after the later one, it laid the shape of the first turn under the sharp picture of
// the second, or said "Cutting…" of a frame that is there by now.
let asked = 0;
async function refresh(anew) {
  if (anew) stamp = Date.now();  // also while another window is shown: the pictures are other ones when this one comes back
  if (!shown()) return;
  const mine = ++asked;
  coming = false;  // of the asking before: its picture is not waited for any more
  const n = chosen();
  if (!n) { soft.removeAttribute("src"); softWant = bigUrl = ""; softBusy = bigBusy = false; dropSharp(); busy(); frame = 0; $("cut-view-name").textContent = ""; return; }
  let size;
  try {
    const scan = await fetch("/api/scan").then((r) => r.json());
    if (mine !== asked) return;
    dpi = scan.dpi || dpi;
    // while the frames are cut again the server lists each as soon as it can be shown ("made", the moved one first):
    // this frame is not waited for longer than it takes, and the picture of before stays on the screen until then
    const info = (scan.ready ? scan.frames : scan.made)?.find((f) => f.number === n);
    const settings = info ? await fetch(`/api/frame/${n}/settings`).then((r) => r.json()) : null;  // of a frame that is there: no asking in vain
    if (mine !== asked) return;
    if (!info || settings.error) { view.classList.add("busy"); $("cut-view-note").textContent = scan.error ? "" : "Cutting…"; later(scan.error || !scan.name ? 1500 : 150); return; }
    size = settings.rotation % 180 ? [info.full[1], info.full[0]] : info.full;
  } catch (e) { if (mine === asked) later(1500); return; }
  if (n !== chosen()) return later(0);  // another frame was chosen meanwhile
  if (n !== frame || size[0] !== full[0] || size[1] !== full[1]) {  // another frame, or this one turned: the picture of before stays until its first one is there
    const first = new Image();
    first.src = smallOf(n);
    coming = true; busy();
    await first.decode().catch(() => {});
    if (mine !== asked) return;  // the mark is the later asking's now
    coming = false; busy();
    if (n !== chosen()) return later(0);
  }
  const url = `/api/frame/${n}/thumb.jpg?size=2048&v=${stamp}`;
  if (n !== frame) { cx = cy = 0.5; }
  if (n !== frame || softWant !== url || size[0] !== full[0] || size[1] !== full[1]) {
    // this frame cut again or opened again: its picture of before stays until the new one has come
    const same = n === frame && size[0] === full[0] && size[1] === full[1] && soft.naturalWidth && soft.style.visibility !== "hidden";
    frame = n; full = size; softWant = url; bigUrl = ""; bigBusy = false;
    lAsk?.abort(); lbox = null; lWant = ""; lwait = false;
    $("cut-nav-img").src = `/api/frame/${n}/thumb.jpg?v=${stamp}`;
    if (same) {  // the sharp part of the view first, laid over the picture of before; the soft one follows (wantBig)
      clearTimeout(sharpTimer); sharpAsk?.abort(); sharpUrl = ""; softBusy = false;
      nameIt(); place(); askSharp(1);
      return;
    }
    dropSharp();
    softBusy = true; busy();
    soft.src = smallOf(n);  // small and at once; the sharp part and the whole preview take its place
    if (!soft.complete) soft.style.visibility = "hidden";  // not kept by the browser after all: the old picture is not shown stretched to the new shape
  }
  nameIt(); place();
  busy();  // there may be nothing left to load: a "Cutting…" of an asking before would stay
  if (!softBusy) sharpen();
}
function nameIt() {
  const n = frame;
  $("cut-view-name").textContent = `Frame ${window.optiscanLabel?.(n) ?? n} · ${dpi ? `${dpi} dpi · ` : ""}${full[0]} × ${full[1]}`;
  $("cut-view-name").title = `The frame as it is cut: ${full[0]} pixels across and ${full[1]} down${dpi ? `, at ${dpi} dpi` : ""}. This is what the export writes at full size.`;
  nav.style.aspectRatio = `${full[0]} / ${full[1]}`;
}
// The view is made anew in `ms`. Of several askings the soonest counts (the latest used to: a tab shown waited for
// the 300 ms of its resize, a page loaded for 800), and one of them `anew` makes it so.
let due = 0, wantNew = false;
function later(ms = 0, anew = false) {
  wantNew ||= anew;
  const at = performance.now() + ms;
  if (timer && at >= due) return;
  clearTimeout(timer);
  due = at;
  timer = setTimeout(() => { timer = 0; const a = wantNew; wantNew = false; refresh(a); }, ms);
}

for (const b of document.querySelectorAll("#cut-zoom button")) b.onclick = () => zoomTo(+b.dataset.v || b.dataset.v);
window.addEventListener("optiscan:view", (e) => {  // the keys of the picture (keys.js), which work in every window
  if (!shown() || !frame) return;
  const go = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] }[e.detail], r = view.getBoundingClientRect(), z = scale();
  if (go) { cx += (go[0] * r.width * 0.2) / (full[0] * z); cy += (go[1] * r.height * 0.2) / (full[1] * z); place(); sharpen(); }
  else if (e.detail === "whole" || e.detail === "full") zoomTo(e.detail === "full" ? 1 : "whole");
  else zoomBy(e.detail === "in" ? 1.25 : 0.8);
});
// the small window: click or drag sets the place
function navTo(e) {
  const r = nav.getBoundingClientRect();
  cx = (e.clientX - r.left) / r.width; cy = (e.clientY - r.top) / r.height;
  if (mode === "whole") zoomTo(1); else { place(); sharpen(); }
}
nav.addEventListener("pointerdown", (e) => { e.preventDefault(); nav.setPointerCapture(e.pointerId); drag = "nav"; navTo(e); });
nav.addEventListener("pointermove", (e) => { if (drag === "nav") navTo(e); });
nav.addEventListener("pointerup", () => { if (drag === "nav") drag = null; });
// the picture at full size: drag and the wheel move it; a double click goes between the whole frame and the place clicked
const stageSize = () => stage.getBoundingClientRect();
stage.addEventListener("pointerdown", (e) => { if (!stage.classList.contains("full") || e.button) return; e.preventDefault(); stage.setPointerCapture(e.pointerId); drag = { x: e.clientX, y: e.clientY, cx, cy }; stage.classList.add("held"); });
stage.addEventListener("pointermove", (e) => {
  if (!drag || drag === "nav") return;
  const s = stageSize();
  cx = drag.cx - (e.clientX - drag.x) / s.width; cy = drag.cy - (e.clientY - drag.y) / s.height;
  place(); sharpen();
});
const drop = () => { if (drag && drag !== "nav") { drag = null; stage.classList.remove("held"); } };
stage.addEventListener("pointerup", drop);
stage.addEventListener("pointercancel", drop);
view.addEventListener("wheel", (e) => {  // a pinch on the trackpad comes as the wheel with Ctrl; two fingers move the picture
  e.preventDefault();
  if (e.ctrlKey || e.metaKey) return zoomBy(Math.exp(-e.deltaY * 0.01), e.clientX, e.clientY);
  if (e.altKey) { const m = stepLoupe(e, mag); if (m !== null) { mag = m; setPref("cutview-loupe-mag", mag); paintLoupe(); } return; }
  if (!stage.classList.contains("full")) return;
  const s = stageSize();
  cx += e.deltaX / s.width; cy += e.deltaY / s.height;
  place(); sharpen();
}, { passive: false });
let pinch = 1;  // Safari and the Mac application's web view report a pinch as gesture events
view.addEventListener("gesturestart", (e) => { e.preventDefault(); pinch = 1; });
view.addEventListener("gesturechange", (e) => { e.preventDefault(); zoomBy(e.scale / pinch, e.clientX, e.clientY); pinch = e.scale; });
view.addEventListener("gestureend", (e) => e.preventDefault());
stage.addEventListener("dblclick", (e) => {
  if (mode !== "whole") return zoomTo("whole");
  const s = stageSize();
  cx = (e.clientX - s.left) / s.width; cy = (e.clientY - s.top) / s.height;
  zoomTo(1);
});

// what makes the view anew: another frame chosen, the cut table shown, the frames cut again or turned, the window resized
// (at once: the click and the class are handled by the time a timer of 0 runs; the turn is saved by main.js first)
window.addEventListener("optiscan:frame", (e) => later(0, !!e.detail?.saved));  // main.js: a frame chosen (by the mouse or a key), or its settings saved (a turn, a correction): then its pictures are other ones
new MutationObserver(() => later(0)).observe(app, { attributes: true, attributeFilter: ["class", "style"] });
window.addEventListener("optiscan:cut", () => later(0, true));
window.addEventListener("optiscan:opened", () => later(0, true));  // another scan, or this one opened again, in place: the same frame number is another picture
window.addEventListener("resize", () => { place(); if (!softBusy) sharpen(); later(300); });
new MutationObserver(() => later(0)).observe($("strip-box"), { childList: true });  // main.js has drawn the frames of the scan: the chosen one is known
later(0);

// ---------- the loupe ----------
// Where the sharp picture does not reach, the loupe asks the server for the place under the pointer after a short rest:
// a square of a few loupe spans, kept as a second picture with its own box, so that small moves stay covered.
const lglass = new Image();
let lbox = null, lwait = false, lTimer = 0, lWant = "", lAsk = null, lBlob = "";
function askLoupe(fx, fy, span) {
  const [W, H] = full, side = Math.min(W, H, MOST, Math.max(600, Math.round(span * 4)));
  const x0 = Math.min(Math.max(Math.round(fx - side / 2), 0), W - side), y0 = Math.min(Math.max(Math.round(fy - side / 2), 0), H - side);
  const url = `/api/frame/${frame}/detail.jpg?x=${((x0 + side / 2) / W).toFixed(5)}&y=${((y0 + side / 2) / H).toFixed(5)}&w=${side}&h=${side}&t=${stamp}&for=loupe`;
  if (url === lWant) return;
  lWant = url; lwait = true;
  clearTimeout(lTimer);
  lAsk?.abort();  // the place asked for before is no longer under the pointer
  lTimer = setTimeout(() => {
    const box = { frame, stamp, x0, y0, w: side, h: side }, ask = (lAsk = new AbortController());
    pictureOf(url, ask.signal).then((src) => {
      if (lWant !== url) { URL.revokeObjectURL(src); return; }
      const old = lBlob;
      lglass.onload = () => { if (old) URL.revokeObjectURL(old); if (lWant !== url) return; lbox = box; lwait = false; paintLoupe(); };
      lbox = null;  // the glass changes its picture: the old box is not drawn from the new one
      lglass.src = lBlob = src;
    }).catch(() => { if (lWant === url) { lwait = false; lWant = ""; paintLoupe(); } });
  }, 150);
}
// The place of the frame under the pointer at full size, or closer by twos until it is about twice as close as the view is.
function loupeMag() { let m = mag; const pct = scale() * dpr() * 100; while (m * 100 < pct * 1.9 && m < 32) m *= 2; return m; }
function paintLoupe() {
  const s = stage.getBoundingClientRect(), r = view.getBoundingClientRect();
  const over = pointer && !drag && loupeSw.on && frame && shown() && pointer.x >= s.left && pointer.x < s.right && pointer.y >= s.top && pointer.y < s.bottom;
  loupe.hidden = !over;
  if (!over) return;
  const [W, H] = full, d = Math.round(LOUPE * dpr()), m = loupeMag();
  if (glass.width !== d) glass.width = glass.height = d;
  const fx = ((pointer.x - s.left) / s.width) * W, fy = ((pointer.y - s.top) / s.height) * H;  // the pixel of the frame under the pointer
  const span = d / dpr() / m;  // pixels of the frame the window shows, each way
  const x0 = fx - span / 2, y0 = fy - span / 2;
  glassCtx.fillStyle = "#222"; glassCtx.fillRect(0, 0, d, d);
  glassCtx.imageSmoothingEnabled = m < 1;
  // the part of the frame the glass shows: at its edges less than the glass, and the rest of it stays grey
  const left = Math.max(0, x0), top = Math.max(0, y0), right = Math.min(W, x0 + span), end = Math.min(H, y0 + span);
  const covers = (b) => b && b.frame === frame && b.stamp === stamp && left >= b.x0 && top >= b.y0 && right <= b.x0 + b.w && end <= b.y0 + b.h;
  const pour = (img, b) => {  // from the picture `img` of the part `b` of the frame, in its own proportions each way
    const kx = img.naturalWidth / b.w, ky = img.naturalHeight / b.h, g = d / span;
    if (right > left && end > top) glassCtx.drawImage(img, (left - b.x0) * kx, (top - b.y0) * ky, (right - left) * kx, (end - top) * ky, (left - x0) * g, (top - y0) * g, (right - left) * g, (end - top) * g);
  };
  const hard = covers(sharpBox) && !sharp.hidden && sharp.complete;
  const near = !hard && covers(lbox) && lglass.complete;
  if (hard) pour(sharp, sharpBox);
  else if (near) pour(lglass, lbox);
  else {
    if (soft.naturalWidth) { glassCtx.imageSmoothingEnabled = true; pour(soft, { x0: 0, y0: 0, w: W, h: H }); }
    askLoupe(fx, fy, span);
  }
  loupe.lastChild.textContent = `${m * 100} %${hard || near ? "" : lwait ? " · loading…" : " · soft"}`;
  const x = pointer.x - r.left, y = pointer.y - r.top;
  const [lx, ly] = loupeSpot(x, y, r);
  loupe.style.transform = `translate(${lx}px, ${ly}px)`;
}
view.addEventListener("pointermove", (e) => { pointer = e.target.closest("#cut-view-bar, #cut-nav") ? null : { x: e.clientX, y: e.clientY }; paintLoupe(); });
view.addEventListener("pointerleave", () => { pointer = null; paintLoupe(); });
view.addEventListener("pointerdown", () => { loupe.hidden = true; });
view.addEventListener("pointerup", () => paintLoupe());
