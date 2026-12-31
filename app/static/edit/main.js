// The Edit window's entry point: the picture of the frame (renderer, textures, close view, navigator),
// its corrections and controls, the canvas gestures, the strip and the filmstrip. The other windows
// live in their own modules: scanner.js and scanview.js (Scan), cut.js (Cut table), export.js (Export).
import { createRenderer } from "./gl.js";
import { buildCurves, drawCurves } from "./curves.js";
import { createDetail } from "./detail.js";
import { count, noteOf, paint } from "./histogram.js";
import { pref, setPref } from "../shared/prefs.js";
import { action } from "../shared/settings.js";
import { openingAt, openingOver } from "../shared/opening.js";
import { clampPatch, clean, CURVES, curveTable, displayed, fineWorth, geometry, hasBrightness, hasColour, hasContrast, hasSaturation, hitSector, isIdentity, mono, slide, normalizeCmy, panPatch, patchAtScale, PATCH_SIZE, placeOf, RANGES, rangeDelta, rangeText, scaleOf, sectorSettings, shownRect, sourceUv, stepText, tagAt, TILE_ROUND, wheelSide, withoutBrightness, withoutColour, withoutContrast, withoutSaturation, zoomPatch } from "./ring.js";

const $ = (id) => document.getElementById(id);
const canvas = $("gl");
const STEPS = [20, 10, 5, 2.5];  // a large one first, to see where to go
const DETAIL = ["sharpen", "grain", "microcontrast"], TONE = ["brightness", "highlights", "shadows"];
const LIGHTS_MOST = 75, DARKS_MOST = 60;  // chain.py: what Highlights and Shadows do at 100, in units of the brightness
const ZOOMS = [0.25, 0.5, 1];  // the scale buttons: screen pixels for a pixel of the full-size frame
const LAYOUTS = ["large", "tiles", "ring"];  // ring.js geometry()
const state = { scan: null, frame: 1, settings: {}, mode: "colour", step: STEPS.includes(pref("step")) ? pref("step") : STEPS[0], cells: true, layout: LAYOUTS.includes(pref("layout")) ? pref("layout") : "large", view: "whole", range: "all", dprev: "off", preview: "display", hover: -1, lod: -1, plain: false };
const textures = new Map(); // frame number -> {tex, promise}
let renderer, detailView, geom, redrawPending = false, saveTimer = 0, version = Date.now();
const dirty = new Set();
const known = {};  // frame number -> the turn the server last said: sent back with a save, so that a turn made there meanwhile stays (takeTurn)

const json = (url, init) => fetch(url, init).then((r) => r.json());
const cur = () => state.settings[state.frame];
// What the film is: "colour" (a colour negative), "bw" (a black and white negative: the pictures without colour, the
// colour corrections put away, kept but not applied) or "positive" (a slide, E6: the light the film lets through,
// nothing turned over; contrast and saturation counted from the film's own). Two choices: `film` is the open scan's (the
// server keeps it in its scan.json; Film in the Edit window), `nextFilm` that of the film in the scanner, which the
// scans to come take (Film in the Scan window, kept in the settings). They go together while the open scan is of the
// film in the scanner; a scan made before is left alone by the choice for the next.
const FILMS = ["colour", "bw", "positive"];
const filmOf = (v, old) => (FILMS.includes(v) ? v : old === true ? "bw" : "colour");
let nextFilm = filmOf(pref("film"), pref("bw"));
let film = nextFilm;
let bw = film === "bw";
const look = (s) => (bw ? mono(s) : film === "positive" ? slide(s) : s);
function showBw() {
  $("app").classList.toggle("bw", bw);
  $("app").classList.toggle("positive", film === "positive");
  $("app").classList.toggle("next-bw", nextFilm === "bw");
  document.querySelectorAll("#film button").forEach((b) => b.classList.toggle("on", b.dataset.v === nextFilm));
  document.querySelectorAll("#scan-film button").forEach((b) => b.classList.toggle("on", b.dataset.v === film));
  filmNow();
  if (!bw) return;
  state.mode = "tone";
  const which = $("curve-which");
  if (which.value !== "master") { which.value = "master"; which.dispatchEvent(new Event("change")); }
}
function chooseNext(to) {
  nextFilm = to;
  setPref("film", to);
  showBw();
}
// `next`: chosen in the Scan window, for the film in the scanner. The server says whether the open scan is of that film
// ("same") and whether it took the choice ("scan").
function setFilm(to, next = false) {
  if (!FILMS.includes(to) || (to === film && (!next || to === nextFilm))) return;
  if (next) chooseNext(to);
  fetch("/api/film", { method: "POST", body: JSON.stringify({ film: to, next }) })
    .then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
    .then((said) => {
      if (said.same && to !== nextFilm) chooseNext(to);
      if (said.anew) { location.reload(); return; }  // a positive has its own numbers: the server opens the scan anew
      if (said.scan && to !== film) filmTaken(to);
    })
    .catch(() => { $("message").textContent = "The server did not take the kind of film"; });
}
function filmTaken(to) {
  film = to;
  bw = film === "bw";
  version = Date.now();  // the small pictures are developed as this film from now on
  for (const f of state.scan?.frames || []) refreshThumb(f.number);
  window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: state.frame, saved: true } }));
  showBw();
  if (!state.scan?.ready) return;
  state.hover = -1;
  updateUi(); requestRedraw();
  askLearned();
  if (detailView) { detailView.forget(); detailView.request(0); }
}
// The name of the open scan's film: the exports write it into their files (app/scanning/filmname.py).
let filmName = "";
const filmNow = () => { $("film-now").textContent = [{ colour: "Colour", bw: "B&W", positive: "Positive" }[film], filmName].filter(Boolean).join(" · "); };  // said in the heading, folded or not
function showFilmName(scan) {
  filmName = scan.film_name || "";
  const field = $("film-name");
  if (document.activeElement !== field) field.value = filmName;
  filmNow();
}
async function nameFilm() {
  const field = $("film-name"), name = field.value.trim();
  if (name === filmName) { field.value = filmName; return; }
  try {
    const r = await fetch("/api/film-name", { method: "POST", body: JSON.stringify({ name }) }), said = await r.json();
    if (!r.ok) throw new Error(said.error || r.status);
    showFilmName(said);
  } catch (e) {
    field.value = filmName;
    $("message").textContent = `The name of the film was not kept: ${e.message}`;
  }
}
const frameInfo = () => state.scan.frames[state.frame - 1];
const sectors = () => state.scan.sectors[state.mode];

// ---------- drawing: only when something changed ----------
// Another window of the editor is shown: nothing is drawn, and no picture of a frame is asked for (bring).
const hidden = () => !canvas.clientWidth;
function requestRedraw() {
  if (redrawPending) return;
  redrawPending = true;
  requestAnimationFrame(() => { redrawPending = false; draw(); });
}

// The picture on the canvas gives way to the next one in `ms`, not at once; `from`: the next one comes flying from there.
// What is on the canvas is kept for it, so there must be a finished picture: nothing is begun while the last one is on its way.
function pass(ms, from = null) {
  if (calm?.matches || state.still || !renderer || !geom) return;
  renderer.keep();
  state.passing = { at: performance.now(), ms, from, fresh: true };
  requestRedraw();
}
// What the canvas takes from the look the page has (look.css): the colour of the outline of the cell under the
// pointer, and round or square corners.
const lookNow = { of: null, accent: [1, 0.84, 0.04], round: TILE_ROUND };
function pageLook() {
  const now = document.documentElement.dataset.look || "";
  if (now !== lookNow.of) {
    const css = getComputedStyle(document.documentElement), v = css.getPropertyValue("--accent-rgb").split(",").map((c) => +c / 255);
    lookNow.of = now;
    if (v.length === 3 && v.every(Number.isFinite)) lookNow.accent = v;
    lookNow.round = parseFloat(css.getPropertyValue("--radius")) === 0 ? 0 : TILE_ROUND;
  }
  return lookNow;
}

// The canvas output: 0 sRGB, 1 Display P3 (a wide-gamut buffer), 2 the sRGB burn shown in a P3 buffer ("proof").
function outputMode() {
  if (renderer.space !== "p3") return 0;
  return state.preview === "proof" ? 2 : 1;
}

// The curves go to the renderer when they change; true when any is not the diagonal.
let curvesKey = "";
function uploadCurves(s) {
  const key = JSON.stringify(s.curves);
  if (key !== curvesKey) {
    curvesKey = key;
    const data = new Float32Array(1024), tables = CURVES.map((c) => curveTable(s.curves[c]));  // master, red, green, blue
    for (let i = 0; i < 256; i++) data.set([tables[1][i], tables[2][i], tables[3][i], tables[0][i]], i * 4);
    renderer.setCurves(data);
  }
  return CURVES.some((c) => !isIdentity(s.curves[c]));
}

// The layout for the present state, in CSS pixels.
function layout() {
  const s = cur(), [dw, dh] = displayed(frameInfo(), s.rotation);
  // the stored patch may be looser than the frame allows: the page tightens it (the view never leaves the photo)
  const tight = (g) => { if (g.patch && g.patch.some((v, i) => v !== s.patch[i])) s.patch = g.patch; return g; };
  // Space: the plain look, the frame fitted into the working rectangle, no cells (not saved, state.cells and the view stay)
  if (state.plain) return geometry(canvas.clientWidth, canvas.clientHeight, dw, dh, false, sectors().length, s.patch, "whole");
  return tight(geometry(canvas.clientWidth, canvas.clientHeight, dw, dh, state.cells, sectors().length, s.patch, state.view, state.layout));
}

// Columns of the full-size frame as it is displayed (turned).
const fullWidth = () => frameInfo().full[cur().rotation % 180 ? 1 : 0];
const pixelRatio = () => canvas.width / canvas.clientWidth;
// The scale of the present view (1: 100 %); 0 when the whole frame is shown.
const scaleNow = () => (geom && geom.patch && state.view === "zoom" && !state.plain ? scaleOf(geom, geom.patch[2], fullWidth(), pixelRatio()) : 0);

// ---------- a close view: the shown part of the frame at full size ----------
// The reduced picture of the editor is a third of the frame; closer than that the page asks the server for the
// part on screen at full size (a little wider, so that a small drag needs no new one) and the shader reads it there.
const fine = { frame: 0, rect: null, tex: null, wanted: "", timer: 0, serial: 0 };
// The part of the source picture (the texture's own coordinates) a rectangle of the displayed frame covers.
function sourceRect([u0, v0, u1, v1]) {
  const rot = cur().rotation, [a, b] = sourceUv(rot, u0, v0), [c, d] = sourceUv(rot, u1, v1);
  return [Math.min(a, c), Math.min(b, d), Math.max(a, c), Math.max(b, d)];
}
// The full-size part for this draw, or null; asks for a new one when the view has left the one at hand.
function fineFor() {
  const [dw] = displayed(frameInfo(), cur().rotation);
  if (state.lod >= 0 || (geom.frame.w * pixelRatio()) / dw <= 1.05) return null;
  // the whole frame when all of it is on screen (a small frame, such as one of a preview pass, is enlarged even then)
  const whole = !geom.patch, need = whole ? [0, 0, 1, 1] : sourceRect(shownRect(geom));
  if (!fineWorth(need, frameInfo().full, (geom.frame.w * pixelRatio()) / fullWidth())) return null;
  const have = fine.frame === state.frame && fine.tex ? fine.rect : null;
  const covered = have && need[0] >= have[0] - 1e-6 && need[1] >= have[1] - 1e-6 && need[2] <= have[2] + 1e-6 && need[3] <= have[3] + 1e-6;
  if (!covered) {
    const want = whole ? need : sourceRect(shownRect(geom, 1.6)), key = `${state.frame}:${want.map((v) => v.toFixed(4))}`;
    if (key !== fine.wanted) {
      fine.wanted = key;
      clearTimeout(fine.timer);
      const n = state.frame, mine = ++fine.serial;
      fine.timer = setTimeout(async () => {
        const r = await fetch(`/api/frame/${n}/density?crop=${want.join(",")}`);
        if (!r.ok || mine !== fine.serial) return;
        const w = +r.headers.get("X-Width"), h = +r.headers.get("X-Height"), rect = r.headers.get("X-Rect").split(",").map(Number);
        const u16 = new Uint16Array(await r.arrayBuffer());
        if (mine !== fine.serial) return;
        const data = new Float32Array(u16.length);
        for (let i = 0; i < u16.length; i++) data[i] = u16[i] / 65535;
        if (fine.tex) renderer.free(fine.tex);
        Object.assign(fine, { frame: n, rect, tex: renderer.makePlain(w, h, data) });
        requestRedraw();
      }, 120);
    }
  }
  return have ? { tex: fine.tex, rect: have } : null;
}

function draw() {
  if (!state.scan || !state.scan.ready) return;
  const entry = textures.get(state.frame);
  if (!entry || !entry.tex || hidden()) return;
  const t0 = performance.now();
  const dpr = canvas.width / canvas.clientWidth;
  const s = look(shown()), info = frameInfo(), scan = state.scan;
  // another frame, turn, layout, view or step: the new picture comes over the one on the screen, not in its place at once
  const scene = [scan.name, state.frame, s.rotation, state.layout, state.cells, state.plain, state.view, state.mode, state.step, state.range, state.preview, film, !!state.before].join();
  if (scene !== state.scene) {
    if (state.scene && !state.passing && !state.atOnce) pass(FADE);
    else if (!state.passing?.fresh) state.passing = null;
    state.scene = scene;
  }
  state.atOnce = false;
  if (state.passing) state.passing.fresh = false;
  const [dw, dh] = displayed(info, s.rotation);
  geom = layout();
  const cmy = new Float32Array(27), br = new Float32Array(9), con = new Float32Array(9);
  const rd = new Float32Array(81);
  const put = (i, o) => {
    cmy.set(o.cmy, i * 3); br[i] = o.brightness; con[i] = o.contrast;
    RANGES.forEach((r, j) => rd.set(rangeDelta(o.ranges[r]), (i * 3 + j) * 3));
  };
  sectors().forEach((sec, k) => put(k, look(sectorSettings(cur(), sec, state.step, state.range))));
  put(8, s);
  const f = geom.frame, off = new Float32Array(16);
  // A chosen tile flies to the middle, growing to its size there if it is a small one, and the others give way to their
  // new corrections meanwhile; any other change of the whole picture (another frame, layout, step) is a short fade.
  let fly = null, mix = 1;
  if (state.passing) {
    const t = Math.min(1, Math.max(0, (t0 - state.passing.at) / state.passing.ms)), e = 1 - t * t * t * (t * (6 * t - 15) + 10);
    mix = 1 - e;
    if (state.passing.from && geom.tiles) fly = [state.passing.from[0] * e * dpr, state.passing.from[1] * e * dpr, 1 - (1 - geom.k) * e];
    if (t < 1) requestRedraw(); else { state.passing = null; fly = null; mix = 1; }
  }
  $("cell-tags").classList.toggle("away", !!fly);  // the names lie over the canvas: not over the tile that flies
  geom.off.forEach((o, k) => off.set([o[0] * dpr, o[1] * dpr], k * 2));
  const [u0, v0] = sourceUv(s.rotation, 0, 0);
  const [ux, vx] = sourceUv(s.rotation, 1 / f.w, 0), [uy, vy] = sourceUv(s.rotation, 0, 1 / f.h);
  renderer.draw({
    tex: entry.tex, light: entry.light, lit: [LIGHTS_MOST * s.highlights / 100, DARKS_MOST * s.shadows / 100], frame: { x: f.x * dpr, y: f.y * dpr, w: f.w * dpr, h: f.h * dpr },
    dx: [(ux - u0) / dpr, (vx - v0) / dpr], dy: [(uy - u0) / dpr, (vy - v0) / dpr],
    sq: [geom.sc[0] * dpr, geom.sc[1] * dpr, geom.hw * dpr, geom.hh * dpr], r0: geom.r0 * dpr, off, gap: geom.gap * dpr, n: geom.n,
    lod: state.lod, px: dpr, rot: s.rotation, cells: geom.cells, tiles: !!geom.tiles, tile: [(geom.tw || 0) / 2 * dpr, (geom.th || 0) / 2 * dpr], fine: fineFor(),
    side: [(geom.sw || 0) / 2 * dpr, (geom.sh || 0) / 2 * dpr], scale: geom.k || 1, round: pageLook().round * dpr, fly, mix, accent: pageLook().accent,
    hover: state.hover, cmy, br, con, rd, curved: uploadCurves(s),
    out: outputMode(), toP3: new Float32Array(scan.colour.to_p3.flat()), lumaS: scan.colour.luma_srgb, lumaP3: scan.colour.luma_p3, sat: s.saturation, exposure: scan.strip.exposure, black: info.black, white: info.white,
    pivot: info.pivot, range: scan.strip.range, purity: scan.strip.purity,
  });
  const scale = scaleNow();
  // the view is never larger than the frame: of a small frame (a preview) the small sizes cannot be shown
  const least = geom.ref && state.view === "zoom" ? scaleOf(geom, patchAtScale(geom, [0.5, 0.5, 1], fullWidth(), pixelRatio(), 1e-6)[2], fullWidth(), pixelRatio()) : (geom.frame.w * pixelRatio()) / fullWidth();
  document.querySelectorAll("#zoom button").forEach((b) => {
    b.classList.toggle("on", b.dataset.z === "fit" ? state.view === "whole" : Math.abs(scale / +b.dataset.z - 1) < 0.01);
    b.disabled = +b.dataset.z < 0.99 * least;
  });
  $("zoom-now").textContent = scale ? `${Math.round(scale * 100)} %` : "";
  updateStatus();
  updateGuides(s);
  if (detailView) detailView.layout();
  state.lastDraw = performance.now() - t0;
  histogramSoon();
}

// The histogram of the picture in the middle as the canvas shows it (not of the cells round it); read back a moment
// after the last draw, so that dragging a slider does not wait for it.
let histogramTimer = 0;
const HISTOGRAM_TIP = $("histogram").title || $("histogram").dataset.tip || "";
function histogramSoon() {
  clearTimeout(histogramTimer);
  histogramTimer = setTimeout(histogram, 120);
}
function histogram() {
  if (!geom || !canvas.width) return;
  const dpr = canvas.width / canvas.clientWidth, f = geom.frame;
  const hw = geom.cells ? (geom.tiles ? geom.tw / 2 : geom.hw) : Infinity, hh = geom.cells ? (geom.tiles ? geom.th / 2 : geom.hh) : Infinity;
  const x0 = Math.max(f.x, geom.sc[0] - hw, 0), x1 = Math.min(f.x + f.w, geom.sc[0] + hw, canvas.clientWidth);
  const y0 = Math.max(f.y, geom.sc[1] - hh, 0), y1 = Math.min(f.y + f.h, geom.sc[1] + hh, canvas.clientHeight);
  const x = Math.ceil(x0 * dpr) + 1, y = Math.ceil(y0 * dpr) + 1, w = Math.floor(x1 * dpr) - x - 1, h = Math.floor(y1 * dpr) - y - 1;
  if (w < 8 || h < 8) return;
  const bins = count(renderer.readRect(x, y, w, h), Math.max(1, Math.floor(w * h / 400000)) | 1);  // an odd step: no column pattern
  paint($("histogram"), bins);
  $("histogram").title = [HISTOGRAM_TIP, noteOf(bins)].filter(Boolean).join(". ");  // tips.js takes a title set again over the one before
}

function resize() {
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  const w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (!w || !h) return;  // the Edit window is hidden: nothing to draw, and its size is asked again when it is shown
  if (canvas.width === w && canvas.height === h) return;  // setting the size clears the canvas: only when it changed
  canvas.width = w;
  canvas.height = h;
  state.passing = null;  // the picture kept for it is of the old size
  requestRedraw();
}

// ---------- the line above the picture: what to do, and what a click would do ----------
const first = (text) => text[0].toUpperCase() + text.slice(1);
function updateStatus() {
  const s = cur();
  let text = state.before ? "Without corrections" : state.plain ? "Hold the mouse on the picture to see it without corrections. Space: back" : "";
  if (state.dprev === "100" && !state.plain && !state.before) text = "Full size, as the file will be. Drag to look elsewhere; the button of the whole frame goes back";
  else if (state.cells && !state.plain) {
    const sec = sectors()[state.hover];
    text = sec ? stepText(s, sec, state.step, state.range) : "Click the picture that looks better, until the large one is right";
  }
  if ($("status").textContent !== text) $("status").textContent = text;
}

// ---------- textures: the density with a mip chain, the last few frames kept ----------
function loadFrame(n) {
  let entry = textures.get(n);
  if (entry) { textures.delete(n); textures.set(n, entry); return entry.promise; }
  entry = { tex: null, whole: null, light: null };  // light: the light map, for Highlights and Shadows
  const level = (l) => numbers(`density?level=${l}`);
  const numbers = (what) =>
    fetch(`/api/frame/${n}/${what}`).catch(() => { throw new Error(`Frame ${n}: the server did not answer`); }).then(async (r) => {
      if (!r.ok) throw new Error(`Frame ${n}: the server answered ${r.status}`);
      const w = +r.headers.get("X-Width"), h = +r.headers.get("X-Height");
      const u16 = new Uint16Array(await r.arrayBuffer());
      const data = new Float32Array(u16.length);
      for (let i = 0; i < u16.length; i++) data[i] = u16[i] / 65535;
      return { w, h, data };
    });
  // Without its light map (a server of before there were any) a frame is shown all the same: every place is then its own surroundings.
  // The two small levels first, a sixteenth of the bytes: the frame is on the screen with them at once (a little soft
  // where it is shown large). `whole`: the two large ones have come too, and the texture of all four has taken the
  // small one's place; the picture is then the same as when the four were waited for.
  entry.promise = Promise.all([numbers("lights").catch(() => ({ w: 1, h: 1, data: new Float32Array([1, 0]) })), ...[2, 3].map(level)]).then(([light, ...small]) => {
    entry.light = renderer.makeLight(light.w, light.h, light.data);
    entry.tex = renderer.makeTexture(small);
    entry.whole = Promise.all([0, 1].map(level)).then((large) => {
      if (textures.get(n) !== entry) return;  // dropped meanwhile, and its small texture freed there
      const before = entry.tex;
      entry.tex = renderer.makeTexture([...large, ...small]);
      renderer.free(before);
      if (state.frame === n) requestRedraw();
    });
    entry.whole.catch(() => {  // the small picture must not stay as if it were the frame: tried again next time
      if (textures.get(n) !== entry) return;
      textures.delete(n);
      freed(entry);
    });
    return entry;
  });
  entry.promise.catch(() => { if (textures.get(n) === entry) textures.delete(n); });  // a failed load is tried again next time
  textures.set(n, entry);
  while (textures.size > 4) {
    const [old, e] = textures.entries().next().value;
    if (old === state.frame) break;
    textures.delete(old);
    freed(e);
  }
  return entry.promise;
}
function freed(entry) {
  for (const k of ["tex", "light"]) if (entry[k]) { renderer.free(entry[k]); entry[k] = null; }
}

async function show(n) {
  if (between) return;
  n = Math.min(state.scan.frames.length, Math.max(1, n));
  state.frame = n;
  undo = null;
  updateUi();
  window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: n } }));
  askLearned();
  await bring(n);
}
// A film fed by hand: a new frame that shows more of the film's base changes how the ones before it look. Said once, in
// Edit, for the opening of the scan it happened in (Scan.info "base").
const BASE_TOLD = "optiscan-base-told", baseKey = () => `${state.scan?.name} ${state.scan?.base?.frames?.length}`;
function baseNote() {
  // the automatic turn keeps the settings of a frame too: only one the person corrected is named
  const own = (s) => s && JSON.stringify(clean(s)) !== JSON.stringify(clean({ patch: s.patch, rotation: s.rotation }));
  const base = state.scan?.base, mine = (base?.edited || []).filter((n) => own(state.settings[n])).map((n) => label(n));
  const says = base?.note && sessionStorage.getItem(BASE_TOLD) !== baseKey() ? base.note : "";
  $("base-note").textContent = says && mine.length ? `${says} Look again at your corrections of frame${mine.length > 1 ? "s" : ""} ${mine.join(", ")}.` : says;
  $("base-note").hidden = !says;
}
// The picture of frame n onto the canvas: when the frame is chosen, and when the Edit window is shown again.
async function bring(n) {
  if (hidden()) { $("message").textContent = ""; return; }
  if (!$("base-note").hidden) sessionStorage.setItem(BASE_TOLD, baseKey());
  $("message").textContent = "";
  const late = textures.get(n)?.tex ? 0 : setTimeout(() => { if (state.frame === n) $("message").textContent = "Loading frame…"; }, 300);  // said only when it takes long
  let entry;
  try { entry = await loadFrame(n); }
  catch (e) { if (state.frame === n) $("message").textContent = e.message; return; }
  finally { clearTimeout(late); }
  if (state.frame !== n) return;
  $("message").textContent = "";
  requestRedraw();
  detailView.request(0);
  await entry.whole;  // the neighbours only after all of this frame: their bytes do not hold up the one on the screen
  if (state.frame !== n) return;
  for (const m of [n + 1, n - 1]) if (m >= 1 && m <= state.scan.frames.length) loadFrame(m);
}

// ---------- settings, saved by themselves ----------
// One step back for Reset frame, Reset colour and Copy to all frames: the settings of every frame as they were. Any other change, or
// another frame, ends it.
let undo = null, copiedLast = "";  // what the last Copy to all frames wrote, as text: it is nobody's own work in the others
function undoLast() {
  const { before, kind, step } = undo;
  for (const n of Object.keys(before).map(Number)) if (JSON.stringify(before[n]) !== JSON.stringify(state.settings[n])) { state.settings[n] = { ...before[n], patch: state.settings[n].patch }; dirty.add(n); onlyPlace.delete(n); }  // the place looked at stays
  if (step) Object.assign(ways, step);  // a reset had begun it anew
  changed(true);  // saves them and draws the frame the same way as any edit
  if (kind === "copy") copiedLast = "";  // its corrections are left in the frame they came from: that one's own again
  undo = null;
  updateUi();
}
// Moving and zooming the view is kept with the frame like its corrections, but is not one of them: the step back stays,
// and the frame's small pictures are not made again.
const onlyPlace = new Set();
function moved() {
  const kept = undo, only = onlyPlace.has(state.frame) || !dirty.has(state.frame);
  changed();
  if (only) onlyPlace.add(state.frame);
  if (kept) { undo = kept; updateUi(); }
}
// From the moment the server opens another scan (or cuts this one anew) until its first frames are here, the page still
// shows the old ones: a correction made then would be written to the new scan's frame of that number. None is taken.
let between = false;
function apart(on) {
  between = on;
  $("app").classList.toggle("switching", on);
}
function changed(flush = false) {
  if (between || !cur()) return;
  undo = null;
  onlyPlace.delete(state.frame);
  state.settings[state.frame] = clean(cur());
  dirty.add(state.frame);
  $("saved").textContent = "Saving…";
  $("saved").classList.remove("failed");
  clearTimeout(saveTimer);
  saveTimer = setTimeout(save, flush ? 0 : 400);
  updateUi();
  requestRedraw();
  detailView.request();
}

// `dirty` is emptied as soon as a save is sent: `saving` is what is still on its way to the server.
let saving = Promise.resolve();
function save() {
  const sent = send();
  saving = Promise.allSettled([saving, sent]);
  return sent;
}

async function send() {
  const todo = [...dirty], looks = todo.filter((n) => !onlyPlace.delete(n)), open = state.scan;
  dirty.clear();
  try {
    await Promise.all(todo.map(async (n) => {
      const turn = state.settings[n].rotation, was = known[n];
      let r, tries = 0;
      do {  // 503: the frames are being cut again, or the scan is only just opened
        if (tries) await new Promise((ok) => setTimeout(ok, 150));
        r = await fetch(`/api/frame/${n}/settings?scan=${encodeURIComponent(open.name)}${was == null ? "" : `&was=${was}`}`, { method: "PUT", body: JSON.stringify(state.settings[n]) });
      } while (r.status === 503 && state.scan === open && ++tries < 200);
      if (r.status === 409) return;  // another scan is open by now: the correction was of a frame no longer there
      if (!r.ok) throw new Error(String(r.status));
      const kept = (await r.json()).rotation;  // not the turn sent: the server had turned the frame, and the page had not heard
      if (kept == null) return;
      if (kept !== turn && state.settings[n]?.rotation === turn) {
        state.settings[n].rotation = kept;
        if (n === state.frame) { updateUi(); requestRedraw(); }
      }
      known[n] = kept;
    }));
  } catch {
    for (const n of todo) if (state.settings[n]) dirty.add(n);  // a frame cut away meanwhile has none
    $("saved").textContent = "Not saved";
    $("saved").classList.add("failed");
    // Once more, should the server only have been away for a moment. On the one timer of the saves, so that they do not pile
    // up, and not while the frames get other numbers (between): it would land on another frame's corrections.
    clearTimeout(saveTimer);
    saveTimer = setTimeout(() => { if (dirty.size && !between) save(); }, 2000);
    return;
  }
  $("saved").classList.remove("failed");
  if (!dirty.size) $("saved").textContent = "Saved";
  if (looks.length) version = Date.now();
  for (const n of looks) {
    refreshThumb(n);
    window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: n, saved: true } }));  // saved: not chosen just now
  }
}

function refreshThumb(n) {
  const src = `/api/frame/${n}/thumb.jpg?v=${version}`;
  const card = document.querySelector(`.card[data-n="${n}"] img`);
  if (card) card.src = src;
  if (n === state.frame) $("nav-img").src = src;
}

// ---------- the step of the corrections ----------
// Every frame begins with the start step of the settings, in Colour and in Tone. When a correction by the step brings the frame
// back to where it has been, the step has shown both sides of what is wanted and the next smaller one takes its place: 20, 10,
// 5, 2.5. A step chosen by hand stays until then. Switched off in the settings: one step for all frames, as it was chosen last.
const startStep = () => (STEPS.includes(pref("step")) ? pref("step") : STEPS[0]);
const narrows = () => pref("narrow", true) !== false;
const ways = {};  // "frame mode": {step, been: the places it was at with it (ring.js placeOf)}
const way = () => (ways[`${state.frame} ${state.mode}`] ??= { step: startStep(), been: new Set() });
const beginAnew = (...keys) => { for (const k of keys.length ? keys : Object.keys(ways)) delete ways[k]; };
function setStep(v) {
  state.step = v;
  if (narrows()) Object.assign(way(), { step: v, been: new Set() });
  updateUi();
  requestRedraw();
}
// The frame with a correction by the step: a picture round the middle, the wheel, − and + of a colour.
function correct(next) {
  const w = way(), was = placeOf(cur()), there = placeOf(clean(next));
  if (between || there === was) return;
  w.been.add(was);
  if (narrows() && w.been.has(there) && w.step !== STEPS[STEPS.length - 1]) {
    w.step = STEPS[STEPS.indexOf(w.step) + 1];
    const seg = $("step");  // told where the step stands: it changed by itself
    seg.classList.remove("lower");
    void seg.offsetWidth;
    seg.classList.add("lower");
  }
  w.been.add(there);
  state.settings[state.frame] = next;
  changed();
}
window.addEventListener("optiscan:steps", () => { beginAnew(); state.step = startStep(); if (state.scan?.ready) { updateUi(); requestRedraw(); } });  // settings.js

// ---------- controls ----------
// The resets of one thing: whether the frame has any of it, the settings without it, the words of the button.
const RESETS = {
  colour: [hasColour, withoutColour, "Reset colour", "Undo colour reset"],
  brightness: [hasBrightness, withoutBrightness, "Reset brightness", "Undo reset"],
  contrast: [hasContrast, withoutContrast, "Reset contrast", "Undo reset"],
  saturation: [hasSaturation, withoutSaturation, "Reset saturation", "Undo reset"],
};
// Whether the frame shows anything Reset frame would take away. Not: which way up it lies and the place looked at (inPlace), the
// colour put away for a black and white film.
const seen = (s) => { const o = bw ? mono(s) : clean(s); return JSON.stringify({ ...o, contrast: o.contrast.toFixed(4) }); };
const touched = () => seen(cur()) !== seen(inPlace({}));
function updateUi() {
  const s = cur();
  if (!s) return;  // no scan is open, or none of its frames is here yet
  if (narrows()) state.step = way().step;
  for (const [kind, off, back] of [["reset", "Reset frame", "Undo reset"], ["copy", "Copy to all frames", "Undo copy"]]) {
    $(kind).textContent = undo?.kind === kind ? back : off;
    $(kind).disabled = undo?.kind !== kind && !(kind === "reset" ? touched() : state.scan?.frames?.length > 1);
  }
  for (const [kind, [has, , name, back]] of Object.entries(RESETS)) {
    const b = $(`reset-${kind}`), on = undo?.kind === kind;
    b.textContent = on ? back : name;
    b.disabled = !on && !has(s);
  }
  $("reset-ranges").hidden = !RANGES.some((r) => rangeText(s.ranges[r]) !== "0");
  $("frame-title").textContent = `Frame ${label(state.frame)}`;
  $("detail-now").textContent = DETAIL.some((k) => s[k]) ? "changed" : "";
  $("curves-now").textContent = CURVES.some((c) => !(bw && c !== "master") && !isIdentity(s.curves[c])) ? "changed" : "";
  for (const [id, own] of [["tones", state.range !== "all"], ["cells", !state.cells], ["preview", state.preview === "proof"], ["layout", state.layout !== "large"]]) $(id).classList.toggle("own", own);
  drawLearned();
  for (const k of [...TONE, "contrast", "saturation", ...DETAIL]) {
    $(k).value = s[k];
    $(k).nextElementSibling.textContent = [...TONE, ...DETAIL].includes(k) ? String(Math.round(s[k])) : s[k].toFixed(2);
  }
  document.querySelectorAll("#dprev button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.dprev));
  const unseen = state.scan?.preview ? "Sharpness and Grain show only on a scanned frame. What is set here goes over to the scans" : state.dprev === "off" && DETAIL.some((k) => cur()?.[k]) ? "Press 100 % or Fit to see it" : "";
  $("detail-unseen").textContent = unseen;
  $("detail-unseen").hidden = !unseen;
  $("preview").classList.toggle("on", state.preview === "proof");
  document.querySelectorAll("#pack .f b").forEach((b, i) => { b.textContent = `${PULLS[i]} ${+s.cmy[i].toFixed(2)}`; });
  document.querySelectorAll("#step button").forEach((b) => b.classList.toggle("on", +b.dataset.v === state.step));
  document.querySelectorAll("#mode button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.mode));
  $("cells").classList.toggle("on", state.cells);
  document.querySelectorAll("#layout button").forEach((b) => b.classList.toggle("on", state.cells && b.dataset.v === state.layout));
  document.querySelectorAll("#range button").forEach((b) => b.classList.toggle("on", b.dataset.v === state.range));
  drawCurves();
  document.querySelectorAll(".win, .card").forEach((el) => el.classList.toggle("on", +el.dataset.n === state.frame));
  document.querySelector(`.card[data-n="${state.frame}"]`)?.scrollIntoView({ block: "nearest", inline: "nearest" });
  updateNavigator();
}

// What was learned from the frames exported before (app/scans/learn.py), offered for the frame on the screen: small corrections
// on top of Auto, said as the sliders show them. Only a press of Learned applies them. There when switched on in the settings.
let offer = null;  // the server's answer for frame `offer.n` of the open scan (Scan.learned)
const alike = (a, b) => JSON.stringify(clean(a)) === JSON.stringify(clean(b));
const inPlace = (s) => ({ ...s, patch: cur().patch, rotation: cur().rotation });  // which way up it lies is no correction
function learnedText(s) {
  const none = clean({}), out = [];
  for (const [k, name, digits] of [["brightness", "brightness", 0], ["contrast", "contrast", 2], ["saturation", "saturation", 2], ["sharpen", "sharpness", 0], ["grain", "grain", 0], ["microcontrast", "microcontrast", 0]])
    if (s[k] !== none[k] && !(bw && k === "saturation")) out.push(`${name} ${s[k].toFixed(digits).replace("-", "−")}`);
  if (!bw) PULLS.forEach((name, i) => { if (s.cmy[i]) out.push(`${name.toLowerCase()} ${+s.cmy[i].toFixed(2)}`); });
  for (const r of RANGES) if (s.ranges[r].brightness || (!bw && s.ranges[r].cmy.some(Boolean))) out.push(r);
  if (CURVES.some((c) => !(bw && c !== "master") && !isIdentity(s.curves[c]))) out.push("curves");
  return out.join(", ");
}
function drawLearned() {
  $("learned").hidden = pref("learn", false) !== true;
  if ($("learned").hidden) return;
  const mine = offer?.n === state.frame ? offer : null, [auto, learned] = $("learned-seg").children;
  auto.classList.toggle("on", alike(cur(), inPlace({})));
  learned.classList.toggle("on", !!mine?.settings && alike(cur(), inPlace(mine.settings)));
  learned.disabled = !mine?.settings;
  if (!mine) return;  // the words of the frame before stay for the moment the answer takes
  const many = (n, what) => `${n} ${what}${n === 1 ? "" : "s"}`, from = `${many(mine.frames, "exported frame")} of ${many(mine.strips, "strip")}`;
  $("learned-note").textContent = mine.settings ? `From ${from}: ${learnedText(clean(mine.settings))}`
    : mine.strips > 1 ? `Nothing to apply: ${from}, and nothing done alike on them` : `Nothing to apply yet: export frames of ${mine.strips ? "one more strip" : "two strips"}`;
}
async function askLearned() {
  const n = state.frame, name = state.scan?.name;
  if (!name || pref("learn", false) !== true) { offer = null; if (name) drawLearned(); return; }
  let said;
  try { said = await json(`/api/frame/${n}/learned`); } catch { return; }
  if (n !== state.frame || name !== state.scan.name || said.error) return;  // another frame or scan meanwhile: it asks for itself
  offer = { ...said, n };
  drawLearned();
}
window.addEventListener("optiscan:learn", askLearned);  // settings.js: switched on or off, or forgotten
// The frame with `settings` in place of its corrections; the button of that `kind` (Reset frame, Reset colour) takes the step back.
function resetTo(settings, kind = "reset") {
  if (!cur()) return;
  const modes = { reset: ["colour", "tone"], colour: ["colour"], brightness: ["tone"], contrast: ["tone"] }[kind] || [];
  const step = Object.fromEntries(modes.map((mode) => `${state.frame} ${mode}`).filter((k) => ways[k]).map((k) => [k, ways[k]]));
  if (modes.length) beginAnew(...modes.map((mode) => `${state.frame} ${mode}`));
  const before = structuredClone(state.settings);
  state.settings[state.frame] = clean(inPlace(settings));
  changed(true);
  undo = { kind, before, frame: state.frame, step };
  updateUi();
}
let away = false;  // another window of the editor is shown
function buildControls() {
  document.querySelectorAll("#dprev button").forEach((b) => (b.onclick = () => { state.dprev = b.dataset.v; updateUi(); requestRedraw(); detailView.request(0); }));
  $("preview").onclick = () => { state.preview = state.preview === "proof" ? "display" : "proof"; updateUi(); requestRedraw(); detailView.request(0); };
  for (const k of [...TONE, "contrast", "saturation", ...DETAIL]) {
    $(k).addEventListener("input", () => {
      cur()[k] = +$(k).value;
      if (DETAIL.includes(k) && state.dprev === "off" && !state.scan?.preview) state.dprev = "100";  // the canvas shows no detail work: a slider moved with nothing to be seen looked broken (2026-12-30)
      changed();
    });
    $(k).addEventListener("change", () => $(k).blur());
    // anywhere on the row: the name, the slider, the number; the clicks before it have moved the slider already
    $(k).parentElement.addEventListener("dblclick", () => { cur()[k] = clean({})[k]; changed(); });
  }
  const pack = $("pack");
  [0, 1, 2].forEach((i) => {
    const f = document.createElement("span");
    f.className = "f";
    const name = PULLS[i].toLowerCase();
    f.innerHTML = `<button title="Less ${name}, by the step">−</button><b title="How much ${name}er the frame is made. All three together would be no colour: the least of them is always 0"></b><button title="More ${name}, by the step">+</button>`;
    const bump = (d) => correct({ ...cur(), cmy: normalizeCmy(cur().cmy.map((v, j) => (j === i ? v + d * state.step : v))) });
    f.children[0].onclick = () => bump(-1);
    f.children[2].onclick = () => bump(1);
    pack.append(f);
  });
  for (const v of STEPS) {
    const b = document.createElement("button");
    b.textContent = v; b.dataset.v = v; b.dataset.act = `step-${v}`;
    b.title = `Step ${v}; hold its key to use it only while held`;
    b.onclick = () => setStep(v);
    $("step").append(b);
  }
  document.querySelectorAll("#film button").forEach((b) => (b.onclick = () => setFilm(b.dataset.v, true)));
  document.querySelectorAll("#scan-film button").forEach((b) => (b.onclick = () => setFilm(b.dataset.v)));
  $("film-name").onchange = nameFilm;
  $("film-name").onkeydown = (e) => {
    if (e.key === "Escape") e.target.value = filmName;
    if (e.key === "Enter" || e.key === "Escape") { e.stopPropagation(); e.target.blur(); }
  };
  document.querySelectorAll("#mode button").forEach((b) => (b.onclick = () => { if (bw) return; state.mode = b.dataset.v; state.hover = -1; updateUi(); requestRedraw(); }));
  document.querySelectorAll("#range button").forEach((b) => (b.onclick = () => { state.range = b.dataset.v; updateUi(); requestRedraw(); }));
  $("reset-ranges").onclick = () => { beginAnew(`${state.frame} colour`, `${state.frame} tone`); cur().ranges = clean({}).ranges; changed(true); };
  buildCurves({ cur, changed });
  document.querySelectorAll("#layout button").forEach((b) => (b.onclick = () => {
    state.layout = b.dataset.v; state.cells = true; state.hover = -1;
    setPref("layout", state.layout);
    updateUi(); requestRedraw();
  }));
  $("zoom").insertAdjacentHTML("beforeend", ZOOMS.map((z) => `<button data-z="${z}" data-act="zoom-${z * 100}" title="${z === 1 ? "One pixel of the frame on one pixel of the screen" : `${z * 100} % of the full size`}">${z * 100} %</button>`).join(""));
  document.querySelectorAll("#zoom button").forEach((b) => (b.onclick = () => (b.dataset.z === "fit" ? setView("whole") : setScale(+b.dataset.z))));
  $("cells").onclick = () => { state.cells = !state.cells; state.hover = -1; updateUi(); requestRedraw(); };
  // also pressed by the buttons of Cut and by keys, which work with no scan open too
  for (const [id, by] of [["rot-left", 270], ["rot-right", 90]]) $(id).onclick = () => { if (!cur()) return; cur().rotation = (cur().rotation + by) % 360; changed(true); };
  // The second click of a double click is not taken: it would put back what the first one reset. Nor is it the row's (back to the default).
  for (const b of document.querySelectorAll("#frame-section .resets button, #frame-section .slider button, #copy")) {
    b.addEventListener("click", (e) => { if (e.detail > 1) { e.stopImmediatePropagation(); b.blur(); } }, true);
    b.addEventListener("dblclick", (e) => e.stopPropagation());
  }
  const more = (on) => { state.more = on; $("editor").classList.toggle("more", on); $("edit-more").classList.toggle("on", on); requestRedraw(); };
  more(pref("edit_more", false) === true);
  $("edit-more").onclick = () => { more(!state.more); setPref("edit_more", state.more); };
  $("no-scan-scanner").onclick = () => { for (const s of ['#tabs [data-tab="scan"]', '#side-tabs [data-v="scanner"]']) document.querySelector(s).click(); };
  $("no-scan-open").onclick = () => $("open-scan").click();
  $("film-scans").onclick = () => $("open-scan").click();
  // Detail folded away: its preview goes with it, or the pictures round the middle would be gone and nothing in sight would say why
  window.addEventListener("optiscan:fold", (e) => { if (e.detail.id === "detail-section" && e.detail.shut && state.dprev !== "off") document.querySelector('#dprev [data-v="off"]').click(); });
  $("reset").onclick = () => {
    if (undo?.kind === "reset") undoLast(); else resetTo({});
  };
  for (const [kind, [has, without]] of Object.entries(RESETS)) $(`reset-${kind}`).onclick = () => {
    if (undo?.kind === kind) undoLast(); else if (!(bw && kind === "colour") && has(cur())) resetTo(without(cur()), kind);
  };
  document.querySelectorAll("#learned-seg button").forEach((b) => (b.onclick = () => { if (!b.classList.contains("on")) resetTo(b.dataset.v === "learned" ? offer.settings : {}); }));
  $("copy").onclick = () => {
    if (undo?.kind === "copy") { undoLast(); return; }
    const before = structuredClone(state.settings);
    const text = (t) => JSON.stringify(clean(t)), copied = (n) => ({ ...cur(), patch: state.settings[n].patch, rotation: state.settings[n].rotation });
    const others = [];  // the frames whose settings will change
    for (let n = 1; n <= state.scan.frames.length; n++) if (n !== state.frame && text(state.settings[n]) !== text(copied(n))) others.push(n);
    // corrections somebody made in them are written over (not those the last copy brought); the step back holds only until the next change
    const bare = (t) => text({ ...t, patch: [0.5, 0.5, 1], rotation: 0 }), own = others.filter((n) => ![bare({}), copiedLast].includes(bare(state.settings[n]))).length;
    if (own && !confirm(`${own} other frame${own === 1 ? " has" : "s have"} corrections of ${own === 1 ? "its" : "their"} own. Copy over them?`)) return;
    for (const n of others) {
      state.settings[n] = clean(copied(n));
      dirty.add(n);
    }
    copiedLast = bare(cur());
    changed(true);
    undo = { kind: "copy", before, frame: state.frame };
    updateUi();
  };
  buildCanvasInput();
  buildWheel();
  buildKeys();
  window.addEventListener("blur", () => { held = null; setBefore(false); });
  window.addEventListener("resize", () => {  // tabs.js sends it too, when a window of the editor is shown
    resize();
    if (hidden()) { state.scene = ""; away = true; return; }  // shown again: no fade from the picture of before
    if (away) { away = false; askLearned(); }  // frames may have been exported meanwhile
    updateNavigator();
    detailView.request();
    if (state.scan?.ready && !textures.get(state.frame)?.tex) bring(state.frame).catch((e) => { $("message").textContent = String(e); });
    else requestRedraw();
  });
}

// The keys, each an action the settings window lists and the person can move to another key or switch off.
// The step keys: a short press sets the step; a key held down sets it only while it is held (for a look at a
// finer or a coarser step, or a click or two with it) and the step from before comes back.
const FLY = 240, FADE = 160;  // ms a chosen tile takes to reach the middle; ms of any other change of the whole picture
const QUICK = 500;  // ms: a choice that comes sooner after the last one changes the picture at once, and nothing flies
const calm = window.matchMedia?.("(prefers-reduced-motion: reduce)");
const HOLD = 350;  // ms: longer than this is holding
let held = null;   // {step, before, at}
function stepKey(step, down) {
  if (down) {
    held = { step, before: held ? held.before : state.step, at: performance.now() };
    setStep(step);
  } else {
    if (!held || held.step !== step) return;
    if (performance.now() - held.at > HOLD) setStep(held.before);
    held = null;
  }
}
function buildKeys() {
  const click = (selector) => () => document.querySelector(selector)?.click();
  const here = (f) => () => { if (!hidden() && cur()) f(); };  // what is seen in Edit only: pressed in another window it would change this one unseen. Nor with no scan open
  const other = (id, now) => () => [...document.querySelectorAll(`#${id} button`)].find((b) => b.dataset.v !== String(now()))?.click();
  window.optiscanStep = (by) => { if (state.scan) show(state.frame + by); };  // the keys of the frame are in keys.js
  // the arrows are the brightness and the contrast here (the author, 2026-12-31): the frames go by the keys they have in Scan
  action("edit-frame-next", "Next frame, in Edit", "PageDown", here(() => window.optiscanStep(1)), { repeat: true, tab: "edit", group: "Frame" });
  action("edit-frame-prev", "Previous frame, in Edit", "PageUp", here(() => window.optiscanStep(-1)), { repeat: true, tab: "edit", group: "Frame" });
  STEPS.forEach((v, i) => action(`step-${v}`, `Step ${v} (held: only while held)`, `Digit${i + 1}`, here(() => stepKey(v, true)), { up: () => stepKey(v, false) }));
  action("plain", "Plain look, no cells", "Space", here(() => setPlain(!state.plain)));
  action("before", "Without corrections (while held)", "Backslash", here(() => setBefore(true)), { up: () => setBefore(false) });
  action("fit", "Whole frame", "Digit0", here(() => setView("whole")));
  ZOOMS.forEach((z) => action(`zoom-${z * 100}`, `Zoom ${z * 100} %`, z === 1 ? "KeyZ" : "", here(() => setScale(z))));
  action("cells", "Cells on or off", "KeyC", here(click("#cells")));
  action("layout", "Next layout of the cells", "KeyT", here(() => click(`#layout [data-v="${LAYOUTS[(LAYOUTS.indexOf(state.layout) + 1) % LAYOUTS.length]}"]`)()));
  action("bw", "Black and white film on or off", "", () => setFilm(bw ? "colour" : "bw"));
  action("mode", "Colour or tone steps", "KeyM", here(other("mode", () => state.mode)));
  for (const r of RANGES) action(`range-${r}`, `Tones: ${r}`, "", here(click(`#range button[data-v="${r}"]`)));
  action("range-all", "Tones: all", "", here(click('#range button[data-v="all"]')));
  action("rotate-left", "Rotate left", "BracketLeft", click("#rot-left"));
  action("rotate-right", "Rotate right", "BracketRight", click("#rot-right"));
  // a pair of keys for each correction, or a knob of a pad: up and down (docs/keypad.md)
  const nudge = (k, d) => here(() => { if (!state.scan) return; const el = $(k); cur()[k] = Math.min(+el.max, Math.max(+el.min, Math.round((cur()[k] + d) * 100) / 100)); changed(); });
  for (const [k, name, d, more, less] of [["brightness", "Brightness", 2, "ArrowUp", "ArrowDown"], ["highlights", "Highlights", 5, "Alt+ArrowUp", "Alt+ArrowDown"], ["shadows", "Shadows", 5, "Alt+ArrowRight", "Alt+ArrowLeft"], ["contrast", "Contrast", 0.05, "ArrowRight", "ArrowLeft"], ["saturation", "Saturation", 0.05, "KeyY", "KeyH"]]) {
    action(`${k}-more`, `${name}: more`, more, nudge(k, d), { repeat: true, tab: "edit" });
    action(`${k}-less`, `${name}: less`, less, nudge(k, -d), { repeat: true, tab: "edit" });
  }
  [["cyan", "KeyQ", "KeyA"], ["magenta", "KeyW", "KeyS"], ["yellow", "KeyE", "KeyD"]].forEach(([id, more, less], i) => {  // the ids are of before the names were those of the pictures
    const name = PULLS[i].toLowerCase();
    const bump = (button) => here(() => { if (state.scan) $("pack").children[i].children[button].click(); });
    action(`${id}-more`, `More ${name}, by the step`, more, bump(2), { repeat: true });
    action(`${id}-less`, `Less ${name}, by the step`, less, bump(0), { repeat: true });
  });
  action("reset", "Reset frame", "", click("#reset"));
  action("reset-colour", "Reset colour", "", here(click("#reset-colour")));
  action("reset-brightness", "Reset brightness", "", here(click("#reset-brightness")));
  action("reset-contrast", "Reset contrast", "", here(click("#reset-contrast")));
  action("reset-saturation", "Reset saturation", "", here(click("#reset-saturation")));
  action("edit-more", "More tools round the picture", "", here(click("#edit-more")));
  action("export", "Export this frame", "", () => window.optiscanExport?.([state.frame]));
  window.addEventListener("keydown", (e) => { if (e.key === "Escape" && state.plain && !document.querySelector("dialog[open]")) setPlain(false); });
}

// ---------- which way a correction lies: its name on every cell, the wheel of the colours ----------
const LETTER = { "1,0,0": "R", "-1,0,0": "C", "0,1,0": "G", "0,-1,0": "M", "0,0,1": "B", "0,0,-1": "Y" };
const COLOURS = { R: "Red", Y: "Yellow", G: "Green", C: "Cyan", B: "Blue", M: "Magenta" };
const PULLS = ["Red", "Green", "Blue"];  // what each number of cmy makes more of (the filters of a darkroom work the other way round, and the names are those of the pictures)
const WHEEL_FULL = 60;  // CC of correction that puts the dot on the rim of the wheel
let guidesFor = "";
function updateGuides(s) {
  const tags = $("cell-tags"), wheel = $("compass"), secs = sectors(), colour = state.mode === "colour" && !bw;
  const shown = geom.cells && state.dprev === "off";
  tags.hidden = !(shown && (geom.tiles || !colour));  // in the ring the wheel names the colours
  wheel.style.display = shown && colour ? "" : "none";
  if (!shown) return;
  const hue = (sec) => `hsl(${sec.angle} 85% 55%)`;
  const key = [state.mode, bw, geom.tiles, geom.sw, geom.sh, geom.sc, geom.off, geom.hw, geom.hh].join();
  if (key !== guidesFor) {
    guidesFor = key;
    tags.classList.toggle("ring", !geom.tiles);
    tags.replaceChildren(...secs.map((sec, k) => {
      const el = document.createElement("span"), [x, y] = tagAt(geom, k);
      Object.assign(el.style, { left: `${x}px`, top: `${y}px` });
      if (colour) el.append(Object.assign(document.createElement("i"), { style: `background: ${hue(sec)}` }));
      el.append(colour ? COLOURS[LETTER[sec.cmy.join()]] : first(sec.name));
      return el;
    }));
    if (colour) {
      const side = `${wheelSide(geom)}px`;
      Object.assign(wheel.style, { width: side, height: side });
      const at = (deg, r) => [r * Math.cos((deg * Math.PI) / 180), -r * Math.sin((deg * Math.PI) / 180)].map((v) => v.toFixed(1));
      const half = 180 / secs.length;
      wheel.innerHTML = wheel.querySelector("title").outerHTML + `<circle class="back" r="68"/>` + secs.map((sec, k) => {
        const a = sec.angle - half, b = sec.angle + half;
        return `<path data-k="${k}" fill="${hue(sec)}" d="M${at(a, 16)} L${at(a, 46)} A46 46 0 0 0 ${at(b, 46)} L${at(b, 16)} A16 16 0 0 1 ${at(a, 16)} Z"/><text data-k="${k}" x="${at(sec.angle, 58)[0]}" y="${at(sec.angle, 58)[1]}">${LETTER[sec.cmy.join()] || ""}</text>`;
      }).join("") + `<circle class="mid" r="14"/><circle class="at" r="4"/>`;
    }
  }
  if (!colour) return;
  wheel.querySelectorAll("path").forEach((p, k) => p.classList.toggle("on", k === state.hover));
  // the correction of the frame as a place on the wheel: each sector pulls its own way by its share of the cmy
  let x = 0, y = 0;
  for (const sec of secs) {
    const d = sec.cmy.reduce((sum, v, i) => sum + Math.max(0, v * s.cmy[i]), 0), a = (sec.angle * Math.PI) / 180;
    x += d * Math.cos(a); y -= d * Math.sin(a);
  }
  const far = Math.hypot(x, y), k = far > WHEEL_FULL ? 46 / far : 46 / WHEEL_FULL;
  const dot = wheel.querySelector(".at");
  dot.setAttribute("cx", (x * k).toFixed(1)); dot.setAttribute("cy", (y * k).toFixed(1));
}

// ---------- navigator: the frame small, with the test patch ----------
function updateNavigator() {
  if (!state.scan || !state.scan.ready) return;
  const s = cur();
  const [dw, dh] = displayed(frameInfo(), s.rotation);
  // the longer side of the frame is `most` pixels: the navigator stays in its corner
  const most = Math.max(96, Math.min(180, canvas.clientWidth * 0.14));
  const nw = (most * dw) / Math.max(dw, dh), nh = (most * dh) / Math.max(dw, dh);
  Object.assign($("navigator").style, { width: `${nw}px`, height: `${nh}px` });
  // the marker is the place the view shows, in navigator pixels. Zoom with cells: the circle, `size` of the
  // frame width across its diameter. Zoom, cells off: the rectangle at that scale. 100 %: the rectangle of
  // full-size pixels, as the detail preview shows it (turned: the frame's sides swap).
  let [cx, cy, size] = s.patch;
  const turned = s.rotation % 180, [fcols, frows] = frameInfo().full;
  let mw = 0, mh = 0, round = false;
  const show = state.plain || state.dprev === "fit" ? false : state.dprev === "100" || state.view === "zoom";
  $("navigator").classList.toggle("away", !show);
  if (show && geom) {
    if (state.dprev === "100") {
      const c = detailView.crop();
      mw = (c.w / (turned ? frows : fcols)) * nw; mh = (c.h / (turned ? fcols : frows)) * nh;
      cx = c.cx; cy = c.cy;
    } else if (geom.tiles) {
      mw = size * nw; mh = mw * geom.th / geom.tw;
    } else {
      mw = (size * 2 * geom.hw / geom.ref) * nw; mh = (size * 2 * geom.hh / geom.ref) * nw;
    }
  }
  Object.assign($("nav-patch").style, { display: show ? "" : "none", left: `${cx * nw - mw / 2}px`, top: `${cy * nh - mh / 2}px`, width: `${mw}px`, height: `${mh}px`, borderRadius: round ? "50%" : "" });
  const src = `/api/frame/${state.frame}/thumb.jpg?v=${version}`;
  if (!$("nav-img").src.endsWith(src)) $("nav-img").src = src;
}

function buildNavigator() {
  const nav = $("navigator");
  const move = (e) => {
    const r = nav.getBoundingClientRect(), s = cur();
    s.patch = clampPatch(geom, [(e.clientX - r.left) / r.width, (e.clientY - r.top) / r.height, s.patch[2]]);
    moved();
  };
  nav.addEventListener("pointerdown", (e) => { nav.setPointerCapture(e.pointerId); ensureZoom(); move(e); });
  nav.addEventListener("pointermove", (e) => { if (nav.hasPointerCapture(e.pointerId)) move(e); });
  nav.addEventListener("dblclick", () => setView("whole"));  // back to the whole frame with the mouse alone
  nav.addEventListener("wheel", (e) => {
    e.preventDefault();
    ensureZoom();
    const s = cur(), size = s.patch[2] * Math.exp(-e.deltaY * 0.002);
    s.patch = clampPatch(geom, [s.patch[0], s.patch[1], Math.min(PATCH_SIZE[1], Math.max(PATCH_SIZE[0], size))]);
    moved();
  }, { passive: false });
}

// The frame in the middle without its corrections, as Reset frame would leave it, while the picture is pressed in the
// plain look or the key is held: a look at what the corrections have done. Nothing of the settings is changed.
const shown = () => (state.before ? clean({ patch: cur().patch, rotation: cur().rotation }) : cur());
function setBefore(on) {
  if (!!state.before === on) return;
  state.before = on;
  detailView.layout();  // the detail preview lies over the canvas: away while this is held
  requestRedraw();
}

// Space: a plain look at the photo; back to exactly the previous state (the view, the cells, the patch are untouched)
function setPlain(on) {
  state.plain = on;
  state.before = false;
  state.hover = -1;
  canvas.style.cursor = "";
  updateUi();
  requestRedraw();
  detailView.request(0);
}

// Whole: the frame fitted into the working rectangle. Zoom: the patch. Moving the patch or its size goes to Zoom.
function setView(v) {
  state.view = v;
  offDetail();
  updateUi();
  requestRedraw();
}
// The preview of Detail gives way to the view that was asked for: with it on, the buttons of the size changed nothing to be seen.
function offDetail() {
  if (state.dprev === "off") return;
  state.dprev = "off";
  detailView.request(0);
}
// The zoom view at a scale (1: 100 %), round the place of the patch.
function setScale(scale) {
  if (scale < 1) offDetail();
  ensureZoom();
  geom = layout();  // the layout may have changed since the last draw
  cur().patch = patchAtScale(geom, cur().patch, fullWidth(), pixelRatio(), scale);
  moved();
}
function ensureZoom() {
  if (state.view === "zoom") return;
  state.view = "zoom";
  updateUi();
  geom = layout();
}

// The keys of the picture (keys.js) while this window is shown.
window.addEventListener("optiscan:view", (e) => {
  if (hidden() || !state.scan || !geom) return;
  if (e.detail === "whole") return setView("whole");
  if (e.detail === "full") return setScale(1);
  ensureZoom();
  geom = layout();
  const [dx, dy] = { left: [-1, 0], right: [1, 0], up: [0, -1], down: [0, 1] }[e.detail] || [0, 0], [x, y, size] = cur().patch, k = { in: 0.8, out: 1.25 }[e.detail] || 1;
  cur().patch = clampPatch(geom, [x + dx * size * 0.2, y + dy * size * 0.2, Math.min(PATCH_SIZE[1], Math.max(PATCH_SIZE[0], size * k))]);
  moved();
});

// ---------- the canvas: hover, click on a cell, drag to pan, wheel and pinch to zoom ----------
// Cell k takes the middle: a click on it, or on its colour in the wheel. A choice made while the last one is still on its way ends that one:
// a picture half way there must not be kept and shown again under the next.
function pick(k) {
  const next = sectorSettings(cur(), sectors()[k], state.step, state.range), at = performance.now();
  if (placeOf(next) === placeOf(cur())) return;  // at the end of the scale
  if (state.passing || at - (state.picked ?? -QUICK) < QUICK) { state.passing = null; state.atOnce = true; }
  else pass(geom.tiles ? FLY : FADE, geom.tiles ? geom.off[k].slice() : null);
  state.picked = at;
  correct(next);
}
function buildWheel() {
  const wheel = $("compass"), of = (e) => (e.target.dataset?.k === undefined ? -1 : +e.target.dataset.k);
  const point = (k) => { if (k !== state.hover) { state.hover = k; requestRedraw(); } };  // the picture it stands for is outlined
  wheel.addEventListener("pointermove", (e) => point(of(e)));
  wheel.addEventListener("pointerleave", () => point(-1));
  wheel.addEventListener("click", (e) => { if (of(e) >= 0 && geom?.cells) pick(of(e)); });
}
function buildCanvasInput() {
  let down = null;  // {id, x, y, lx, ly, moved}
  const hover = (x, y) => {
    const k = state.cells && geom ? hitSector(geom, x, y) : -1;
    if (k !== state.hover) { state.hover = k; canvas.style.cursor = k >= 0 ? "pointer" : ""; requestRedraw(); }
  };
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0 || !geom) return;
    canvas.setPointerCapture(e.pointerId);
    if (state.plain) { setBefore(true); return; }  // held: the frame without its corrections
    down = { id: e.pointerId, x: e.offsetX, y: e.offsetY, lx: e.offsetX, ly: e.offsetY, moved: false };
  });
  canvas.addEventListener("pointermove", (e) => {
    if (!geom || state.plain) return;
    if (!down) { hover(e.offsetX, e.offsetY); return; }
    if (!down.moved && Math.hypot(e.offsetX - down.x, e.offsetY - down.y) < 4) return;
    down.moved = true;
    canvas.style.cursor = "grabbing";
    ensureZoom();
    const s = cur();
    s.patch = panPatch(geom, s.patch, e.offsetX - down.lx, e.offsetY - down.ly);
    down.lx = e.offsetX; down.ly = e.offsetY;
    moved();
  });
  canvas.addEventListener("pointerup", (e) => {
    setBefore(false);
    if (!down || e.pointerId !== down.id) return;
    const moved = down.moved;
    down = null;
    canvas.style.cursor = "";
    hover(e.offsetX, e.offsetY);
    if (moved || !geom || !state.cells) return;
    const k = hitSector(geom, e.offsetX, e.offsetY);
    if (k < 0) return;
    pick(k);
  });
  canvas.addEventListener("pointercancel", () => { down = null; setBefore(false); });
  for (const end of ["pointerup", "pointercancel"]) window.addEventListener(end, () => setBefore(false));  // pressed on the detail preview
  canvas.addEventListener("pointerleave", () => { if (!down) hover(-1, -1); });
  canvas.addEventListener("wheel", (e) => {
    e.preventDefault();
    if (!geom || state.plain) return;
    const [dw, dh] = displayed(frameInfo(), cur().rotation);
    const dy = e.deltaY * (e.deltaMode === 1 ? 16 : 1);
    const factor = Math.exp(dy * (e.ctrlKey ? -0.01 : -0.002));  // the pinch of a trackpad comes as ctrl + wheel
    ensureZoom();
    cur().patch = zoomPatch(geom, cur().patch, dw, dh, e.offsetX, e.offsetY, factor);
    moved();
    geom = layout();  // the next step of the wheel may come before the next draw
  }, { passive: false });
  // a double click outside the wedges (those would have been clicked twice) shows the whole frame
  canvas.addEventListener("dblclick", (e) => {
    if (geom && !state.plain && (!state.cells || hitSector(geom, e.offsetX, e.offsetY) < 0)) setView("whole");
  });
}

// ---------- strip and filmstrip ----------
// The number on the film of frame n of the scan (its window): a scan of frames 2, 3 and 5 shows 2, 3, 5, not 1, 2, 3.
const label = (n) => state.scan?.frames?.find((f) => f.number === +n)?.label ?? n;
window.optiscanLabel = label;
// `from`: the frames before this one have their cards (a scan still being opened gives its frames one after another).
// The picture of the strip and the boxes on it come when the scan is whole: the strip is made of all its frames.
function buildStrips(from = 0) {
  const { width, height } = state.scan.strip;
  for (const old of document.querySelectorAll(from ? "#strip-box .win" : "#strip-box .win, #filmstrip .card")) old.remove();
  if (state.scan.strip.ratio) $("strip-box").style.setProperty("--strip-ratio", state.scan.strip.ratio);  // the film's own shape (openscan.pass_ratio)
  if (!state.scan.partial) $("strip-img").src = `/api/strip.jpg?v=${version}`;  // tabs.js picks the picture of the window shown; v: another scan is another picture
  for (const f of state.scan.partial ? [] : state.scan.frames) {
    const w = f.window, el = document.createElement("div");
    el.className = "win"; el.dataset.n = f.number; el.dataset.label = f.label ?? f.number; el.title = `Frame ${f.label ?? f.number}`;
    Object.assign(el.style, { left: `${(w.x / width) * 100}%`, top: `${(w.y / height) * 100}%`, width: `${(w.w / width) * 100}%`, height: `${(w.h / height) * 100}%` });
    el.innerHTML = `<span>${f.label ?? f.number}</span>`;
    el.onclick = () => show(f.number);
    $("strip-box").append(el);
  }
  for (const f of state.scan.frames.slice(from)) {
    const card = document.createElement("div");
    const bare = state.scan.no_infrared?.includes(f.label ?? f.number);  // a frame fed by hand whose infrared pass was not made
    card.className = "card"; card.dataset.n = f.number; card.title = `Frame ${f.label ?? f.number}${bare ? ". No infrared picture of it: its dust is marked by hand" : ""}`;
    card.innerHTML = `<img alt="" src="/api/frame/${f.number}/thumb.jpg?v=${version}"><span>${f.label ?? f.number}</span>${bare ? "<i>no infrared</i>" : ""}`;
    card.onclick = () => show(f.number);
    $("filmstrip").append(card);
  }
}

// ---------- start ----------
async function start() {
  buildControls();
  buildNavigator();
  renderer = createRenderer(canvas);
  detailView = createDetail({ state, cur, geom: () => geom, canvas, frameInfo, moved, before: setBefore, space: () => (outputMode() === 1 ? "p3" : "srgb") });
  resize();
  await openScan();
}

// The scan the server has open, into the page: at the start, and again when the scanner has made another one while
// the Scan window shows (scanner.js, "optiscan:opened"): the pass stays on the screen and the new scan takes its
// place, where loading the whole page anew made everything vanish and come back.
async function openScan(want = 1) {  // want: the frame to show first
  undo = offer = null;  // what was kept belongs to the scan that was open
  copiedLast = "";
  const mine = ++opening;
  const again = !!state.scan;  // the frames of the one before stay on the screen meanwhile
  if (again) apart(true);
  let scan = await json("/api/scan");
  const none = scan.error === "no scan";
  $("app").classList.toggle("no-scan", none);
  if (none) { openingOver(); $("message").textContent = ""; return; }
  // The frames the server has since the last look, into the page. Before the scan is ready these are its first frames,
  // each with the numbers it keeps (Scan.info): the first is shown while the others are made, and the filmstrip
  // grows as they come.
  let had = 0, first = null;
  const take = async () => {
    const news = scan.frames.slice(had), settings = {};
    const forget = () => {  // another scan in place of the open one: nothing of the old one may stay
      clearTimeout(saveTimer);  // the server has the new scan open already: an edit still unsent would land on its frames
      dirty.clear();
      for (const e of textures.values()) freed(e);
      textures.clear();
      if (fine.tex) renderer.free(fine.tex);
      clearTimeout(fine.timer);
      Object.assign(fine, { frame: 0, rect: null, tex: null, wanted: "", serial: fine.serial + 1 });  // a part of the old one still on its way is not taken
      detailView.forget();
    };
    if (!had && state.scan) forget();  // before the first frame of the new scan is asked for: the old one's is not taken for it
    if (news.some((f) => f.number === want) && !hidden()) loadFrame(want).catch(() => {});  // its bytes come while the settings are asked for
    await Promise.all(news.map(async (f) => { settings[f.number] = clean(await json(`/api/frame/${f.number}/settings`)); }));
    if (mine !== opening) return;
    if (!had) {
      clearTimeout(saveTimer);  // an edit made on the old scan while the settings were asked for
      dirty.clear();
      $("saved").classList.remove("failed");
      version = Date.now();
      state.settings = {};
      state.frame = 1;
      beginAnew();
      for (const n of Object.keys(known)) delete known[n];
      film = filmOf(scan.film, scan.bw);
      bw = film === "bw";
      showBw();
      apart(false);
      $("app").classList.remove("empty");
    }
    for (const f of news) { state.settings[f.number] = settings[f.number]; known[f.number] = settings[f.number].rotation; }
    state.scan = scan.ready ? scan : { ...scan, ready: true, partial: true };  // ready: the page draws the frames it has
    $("preview-only").hidden = !scan.preview;
    showFilmName(scan);
    baseNote();
    buildStrips(had);
    had = scan.frames.length;
    if (!first && had && (had >= want || scan.ready)) { $("message").textContent = ""; first = show(Math.min(want, had)); first.then(openingOver, openingOver); }
  };
  while (!scan.ready) {
    if (scan.error) { busy(""); openingOver(); $("message").textContent = scan.error; window.optiscanOpenFault?.(scan.error); return; }
    // not the scan whose frames were taken (another was opened meanwhile, or this one cut anew): all anew
    if (had && (state.scan?.name !== scan.name || (scan.frames?.length || 0) < had)) { had = 0; first = null; }
    if ((scan.frames?.length || 0) > had) await take();
    if (mine !== opening) return;
    const p = scan.progress, text = p ? `${p.stage} (${p.done}/${p.total})` : "Opening the scan…";
    if (had) busy(`Opening the scan: ${text}`); else if (again) $("message").textContent = text; else openingAt(p);  // with a frame on the screen the line at the top says it
    await new Promise((r) => setTimeout(r, 150));  // the question costs the server a millisecond
    scan = await json("/api/scan");
  }
  if (had && state.scan?.name !== scan.name) { had = 0; first = null; }  // not the scan whose frames were taken: all anew
  const early = had;  // frames taken before the scan was ready: their settings were read before any turn
  await take();
  if (mine !== opening) return;
  busy("");
  if (!first) { openingOver(); $("message").textContent = ""; }
  if (scan.turning || (early && scan.turned?.length)) followTurn(mine);  // also a turn that ended before this look
  await first;
}
let opening = 0;  // which openScan is at work: one begun later ends the waiting of the one before

// The automatic turn works on after the scan is shown (Scan._warm): the frames it turns are taken as they come.
async function followTurn(mine) {
  const taken = new Set();
  for (let tries = 0; tries < 600; tries++) {
    await new Promise((r) => setTimeout(r, 300));
    if (mine !== opening) return;
    let info;
    try { info = await json("/api/scan"); } catch { continue; }
    if (mine !== opening || info.name !== state.scan?.name || !info.ready) return;
    for (const n of info.turned || []) if (!taken.has(n)) { taken.add(n); await takeTurn(n).catch(() => taken.delete(n)); }
    if (!info.turning) return;
  }
}
// The turn of frame n as the server has it now. Only the turn is taken: the other settings are the page's own, and a
// turn the person made meanwhile (not the one the server last said) stays and is saved as a turn by hand.
async function takeTurn(n) {
  const got = clean(await json(`/api/frame/${n}/settings`));
  if (!state.settings[n]) return;
  if (state.settings[n].rotation === known[n]) state.settings[n].rotation = got.rotation;
  known[n] = got.rotation;
  version = Date.now();
  refreshThumb(n);
  window.dispatchEvent(new CustomEvent("optiscan:frame", { detail: { frame: n, saved: true } }));  // its pictures are other ones, also those the Cut view has loaded ahead
  if (n !== state.frame) return;
  updateUi();
  requestRedraw();
  detailView.request();
}

// The line at the top that says the page is at work: while a scan is read into the page, and when the page loads anew.
const busy = (text) => { $("busy").textContent = text; $("busy").hidden = !text; };
window.addEventListener("optiscan:opened", (e) => { busy("Loading the scan…"); openScan(e.detail?.frame).catch((e) => { console.error(e); location.reload(); }).finally(() => busy("")); });
// The server is about to open another one. An openScan still at work is of the one before: it must not end the waiting.
window.addEventListener("optiscan:opening", () => { opening++; busy("Loading the scan…"); apart(true); });
window.addEventListener("beforeunload", () => busy("Loading…"));

showBw();
start()
  .finally(() => busy(""))
  .then(() => { if (new URLSearchParams(location.search).has("check")) runCheck(); })
  .catch((e) => { console.error(e); openingOver(); $("message").textContent = String(e); });

// ---------- export: the formats, folders and the work are export.js's; the corrections are saved first ----------
// The frame on screen: of which scan, its place there and its number on the film; null while another scan is being opened.
window.optiscanFrame = () => (between || !state.scan ? null : { scan: state.scan.name, number: state.frame, label: state.scan.frames[state.frame - 1]?.label ?? state.frame });
window.optiscanVersion = () => version;  // when the small pictures changed last (export.js shows the same ones)
window.optiscanSave = async (last = false) => {  // last: also after "optiscan:opening", while the server still has the scan of before (cut.js)
  clearTimeout(saveTimer);
  await saving;  // a save already sent: the server may not have it yet
  if (dirty.size && (last || !between)) await save();  // the server develops with the saved settings
  if (state.scan && !between && $("film-name").value.trim() !== filmName) await nameFilm();  // typed, and the window closed from within the field
};

// ---------- the check of the shader against the server's numpy render ----------
async function runCheck() {
  $("message").textContent = "Checking the shader…";
  const result = await window.selfCheck();
  console.log(JSON.stringify(result));
  $("message").textContent = `Shader check: ${result.points} points, worst difference ${result.worst}, ${result.off_by_more_than_1} off by more than 1`;
  return result;
}
// check.js is loaded only when the check is asked for (the console, /?check, the app self-test).
window.selfCheck = async (count) => (await import("./check.js")).selfCheck(count);

// Debugging: the colour of a canvas pixel (CSS pixels), compared in the checks with /api/frame/<n>/pixel.
window.debugPixel = (x, y) => {
  draw();
  const dpr = canvas.width / canvas.clientWidth;
  return renderer.read(Math.round(x * dpr), Math.round(y * dpr));
};
window.debug = {
  state, textures, get geom() { return geom; }, draw, setLod: (l) => { state.lod = l; draw(); }, time: () => state.lastDraw,
  setMode: (m) => { state.mode = m; state.hover = -1; updateUi(); draw(); },
  setView: (v) => { state.view = v; updateUi(); draw(); },
  setPreview: (p) => { state.preview = p; updateUi(); draw(); },
  get outputMode() { return outputMode(); }, get space() { return renderer.space; },
  setRange: (r) => { state.range = r; updateUi(); draw(); },
  setPlain,
  setCells: (w) => { state.cells = w; state.hover = -1; updateUi(); draw(); },
  setLayout: (l) => { state.layout = l; state.hover = -1; updateUi(); draw(); },
  setScale, get scale() { return scaleNow(); }, fine,
};
