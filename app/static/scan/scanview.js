// The large picture of the Scan window: the pass itself, raw, as the sensor read it (a negative), the same picture
// as the narrow column on the left, large. While the scanner works it is the rows it reads (the canvas #live of
// scanner.js), following the newest as they are revealed; with a scan open and the scanner at rest it is the raw
// picture of the whole pass (#strip-img, /api/strip.jpg?size=table&look=raw). Sizes: the width of the pass across
// the view ("Width", scrolled along the pass), all of it ("Whole"), or 25 to 200 % (100 %: one line of the pass
// to one pixel of the screen; in a scan at 3600 dpi that is one pixel of the sensor). Moved by dragging (the hand),
// the wheel, the arrow keys and the rectangle in the column; choosing a frame goes to its place in the pass.
// The two base pictures hold one line and pixel in ten of a scan at 3600 dpi; over them lie tiles of the pass at
// full resolution (/api/raw/crop.jpg), asked for when the view has rested, kept while they are near. A loupe by
// the pointer over the large picture shows the place under it at 100 % (closer where the picture is that large
// already), from the
// same tiles. Where the server has no such crops everything works on the base picture, soft. A pass under way has
// them too (a scan at both rows of the sensor from its sensor files, app/scanning/livepicture.py raw_window): a tile that still
// has lines to come (the header X-More) holds the part read so far and is asked for again.
// Its contacts with the rest of the page: the boxes of the frames in #strip-box (where the frames are, which is
// chosen; a frame is chosen by clicking its box, as everywhere), the class of #app (which window is shown, black
// and white film), the class "living" of #strip-box and the canvas #live, #strip-img, the events "optiscan:frame",
// "optiscan:live", "optiscan:snapshot" and "optiscan:live-reset", /api/scan (and /api/cut) for the size of the
// pass, and the prefs.
import { pref, setPref } from "../shared/prefs.js";
import { chosenKey } from "../shared/settings.js";
import { zoomButtons, percentText, markZoomButtons, loupeSpot, loupeStepper } from "../shared/viewbar.js";

const $ = (id) => document.getElementById(id);
const app = $("app"), view = $("scan-view"), box = $("strip-box"), stripImg = $("strip-img");
const make = (tag, id, html = "") => { const el = document.createElement(tag); el.id = id; el.innerHTML = html; return el; };

// ---------- what the view is made of ----------
const picture = make("canvas", "sv-pass");
const bar = make("div", "sv-bar",
  zoomButtons("sv-zoom", "pass", "one line of the pass to one pixel of the screen (1); in a scan at 3600 dpi one pixel of the sensor, the grain as it was read. Drag the rectangle in the pass on the left") +
  '<span id="sv-pct" title="The size shown: 100 % is one line of the pass to one pixel of the screen. Pinch, or hold Cmd or Ctrl and scroll, to change it (up to 800 %)"></span>' +
  '<span class="seg"><button id="sv-loupe-on">Loupe</button></span>' +
  '<span class="seg"><button id="sv-follow" title="Follow the rows the scanner reads now. Drag or scroll the picture to look elsewhere">Follow</button></span>' +
  '<span id="sv-note" data-fit="elide"></span><span id="sv-gap"></span><span id="sv-name" data-fit="elide"></span>');
const loupe = make("div", "sv-loupe", "<canvas></canvas><span></span>");
const empty = make("div", "sv-empty");
const patch = make("div", "sv-patch");
patch.title = "The part of the pass the large picture shows. Drag to move it";
const upright = make("canvas", "sv-upright");  // over the pass in the column: the turned frames, upright
loupe.hidden = true;
view.append(picture, loupe, bar, empty);
loupe.dataset.fit = "float";  // checked against the buttons by tests/page/uifit.mjs
for (const el of [picture, loupe]) el.dataset.tip = "";  // no hint over the picture itself: it would lie on the grain
const ctx = picture.getContext("2d"), glass = loupe.querySelector("canvas"), glassCtx = glass.getContext("2d");
const HEAD = "The pass, large and raw: the negative as the sensor read it (the frames are developed in Cut and in Edit). ";
const HANDS = "Drag: move. Wheel: along the pass. Pinch, or Cmd/Ctrl and the wheel: zoom. Click: full size at that place. Right click: back to the size before. Double click: back to the width of the pass. Arrows move, 1 is 100 %, 0 or F the width, PageUp and PageDown the frame before and after.";

const MARGIN = 10, TOP = 40;       // the room round the pass shown whole; TOP holds the buttons
const MOST = 8;                    // the largest zoom, times full size
const LOUPE = 300, MAGS = [1, 2, 4];
const TILE = 512, KEEP = 80, FLIGHTS = 3;  // pixels of a tile each way; tiles kept (about 1 MB each); requests at a time (the browser allows six to the server in all)
const dpr = () => window.devicePixelRatio || 1;
// How a frame of the column is turned to stand upright, degrees clockwise. main.js counts from the frame lying along the
// film, its first line at the left (develop.orient); in the column that line is at the top, three quarters of a turn away.
const turnOf = (n) => { const t = window.optiscanTurn?.(n); return t === undefined ? 0 : (t + 270) % 360; };
const within = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const shown = () => app.classList.contains("tab-scan") && app.style.display !== "none";
const wins = () => [...box.querySelectorAll(".win")];

// ---------- the pass shown: the rows of the scanner at work, or the open scan ----------
// A source: the base picture `el` of W × H pixels, each kl lines and kp pixels of the pass, a pixel of the pass being `wide`
// lines across (its own pixels are not square where kl was rounded: at 600 dpi); `lines` and `pixels`,
// the size of the pass; `live`, the scanner's rows (the tiles are asked with source=live).
let src = null, info = null, cutInfo = null, passes = 0, snapPass = null, busy = false, rows = 0;
let mode = "width";                // "width", "whole", or screen pixels (CSS) per line of the pass
let cx = 0.5, cy = 0;              // the place of the pass in the middle of the view, as shares
let rect = { left: 0, top: 0, width: 1, height: 1 }, at = { x: 0, y: 0, w: 1, h: 1 };  // the view, and the pass in it
let frames = [], frameNow = 0;     // the boxes of the frames, as shares of the pass
let loupeOn = pref("scanview-loupe", true) !== false, mag = MAGS.includes(pref("scanview-loupe-mag")) ? pref("scanview-loupe-mag") : 1;
let kept = null;
// jobAt: a scan of frames, where along the pass its first frame starts (a share of the pass, from the first row the
// scanner reads); goAt: that place, to bring into view once the scan opens.
let jobAt = null, goAt = null;
let settle = false;  // another scan is shown: a view left where it has no frame goes to the nearest one
let sensor = null, pointer = null, drag = null, navDrag = null, raf = 0, clickZoomed = 0, follow = true;

// Lines of the pass between two rows of the scanner's fine picture (app/scanning/livepicture.py, fine_step), and of the raw
// picture of an open scan (app/scans/openscan.py, table_jpg): the same.
// The frame of a scanner fed by hand is another live picture (scanner.js, showHand): 300 dpi both ways, all there is to see
// while the pass runs, shown whole.
const handPass = (s) => (s.hand_picture ? { dpi: 300, fine_step: 1, line_pixels: s.hand_picture.of_rows, raw: false, hand: s.hand_picture.dpi } : null);
const fineStep = (dpi) => Math.max(1, Math.floor(Math.max(1, Math.floor((43 * dpi) / 3600)) / 4));
// Lines of the pass in the width of one of its pixels: 5184 pixels are 1.44 inches of film (10368 at Ultra).
const pixelIn = (dpi, pixels) => (dpi * 5184) / (3600 * pixels);
function findSource() {
  const c = $("live");
  let next = null;
  if (box.classList.contains("living") && c?.isConnected && c.width > 1 && c.height > 1) {
    const p = snapPass || {}, dpi = p.dpi || 3600, kl = p.fine_step || fineStep(dpi), pixels = p.line_pixels || 5184;
    next = { key: `live|${passes}`, live: true, el: c, W: c.width, H: c.height, kl, kp: Math.ceil(pixels / c.width), dpi,
      lines: p.frames_total || !p.total ? c.height * kl : Math.min(p.total, c.height * kl), total: p.frames_total ? 0 : p.total || 0, pixels, raw: p.raw !== false, hand: p.hand || 0, wide: p.hand ? 1 : pixelIn(dpi, pixels) };
  } else if (info?.ready && stripImg.complete && stripImg.naturalWidth && (stripImg.getAttribute("src") || "").includes("look=raw")) {
    const W = stripImg.naturalWidth, H = stripImg.naturalHeight, dpi = info.dpi || 3600;
    const lines = info.lines || cutInfo?.lines || H * fineStep(dpi), pixels = info.pixels || cutInfo?.pixels || 5184;
    next = { key: `scan|${info.name}|${info.mirror ? "m" : "p"}`, live: false, el: stripImg, W, H, kl: info.dpi ? fineStep(dpi) : Math.max(1, Math.round(lines / H)), kp: Math.max(1, Math.ceil(pixels / W)), dpi, lines, pixels,
      raw: info.raw !== false, wide: pixelIn(dpi, pixels), ver: `r3-${info.name}-${info.mirror ? "m" : "p"}` };
  }
  if (next?.key !== src?.key) {
    dropTiles();
    let was = src;
    if (src?.live && next && !next.live && jobAt !== null) goAt = jobAt;  // a scan of frames done: its first frame comes into view
    if (next?.live && !src?.live) jobAt = null;
    if (!was) try { was = JSON.parse(sessionStorage.getItem(VIEW_KEY)); } catch (e) {}  // the page opened again (another scan opened)
    if (src) kept = { key: src.key, mode, cx, cy };  // the same pass back (the window was another for a while): the view as it was left
    src = next;
    if (src && src.key === kept?.key) ({ mode, cx, cy } = kept);
    else if (src && was?.view && sameStrip(was, src)) ({ mode, cx, cy } = was.view);
    else if (!(src && was && !was.view && sameStrip(was, src))) {
      mode = src?.hand ? "whole" : "width"; cx = 0.5; cy = 0;
      if (src && !src.live) goAt = was?.hand ? 1 : 0;  // a scan just opened starts at its first frame, not at the empty end of the holder; a film fed by hand at the frame just added
    }
    // else another picture of the same lines (the pass just read opened as a scan, a preview frame by frame over the
    // preview before): the view stays at the size and place it had
    settle = !!src && !src.live && src.key !== kept?.key;
    follow = true;
    if (src) { src.fails = 0; src.ok = false; src.until = 0; }
  } else if (src) Object.assign(src, next);
  view.classList.toggle("none", !src);
  view.classList.toggle("live", !!src?.live);
  empty.textContent = src ? "" : info?.error && info.name ? `The scan could not be read: ${info.error}` : info?.name && !info.ready ? "Reading the scan…" : "No pass here yet. Connect the scanner and press Preview or Scan.";
  $("sv-follow").classList.toggle("on", follow);
  if (src) { document.documentElement.style.setProperty("--sv-pass", `${span().P * src.wide} / ${span().L}`); describe(); }
  else { $("sv-name").textContent = ""; patch.hidden = true; loupe.hidden = true; }
  measure();
  if (chosenAway && frames.length) {
    const n = chosenAway;
    chosenAway = 0;
    if (n !== frameNow) { frameNow = n; goFrame(n); }
  }
  note();
  draw();
  rest(60);
}
// The view as last left, for the page opened again on a picture of the same lines.
const VIEW_KEY = "optiscan-scanview";
function keepView() {
  if (!src || src.live) return;
  try { sessionStorage.setItem(VIEW_KEY, JSON.stringify({ dpi: src.dpi, H: src.H, kl: src.kl, W: src.W, kp: src.kp, view: { mode, cx, cy } })); } catch (e) {}
}
addEventListener("pagehide", keepView);
// Two pictures of the same lines of the holder: the same lines per inch and as many lines and pixels, within a little.
const sameStrip = (a, b) => a.dpi === b.dpi && Math.abs((a.H * a.kl) / (b.H * b.kl) - 1) < 0.05 && Math.abs((a.W * a.kp) / (b.W * b.kp) - 1) < 0.05;
const span = () => ({ L: src.H * src.kl, P: src.W * src.kp });  // the lines and pixels the base picture stands for
const seenLines = () => (src.live ? Math.min(src.lines, rows * src.kl) : src.lines);  // lines there are to show

async function readScan() {
  try {
    info = await fetch("/api/scan").then((r) => r.json());
    if (info.ready && !(info.lines && info.pixels) && cutInfo?.name !== info.name) {  // an older server says the size of the pass only here
      const c = await fetch("/api/cut").then((r) => (r.ok ? r.json() : null)).catch(() => null);
      cutInfo = c ? { ...c, name: info.name } : null;
    }
  } catch (e) { info = null; }
  findSource();
  if (info?.name && !info.ready && !info.error) setTimeout(readScan, 1000);
}

// A pass of few lines has no grain to show: said where the size of the pass is.
function describe() {
  if (src.hand) {
    $("sv-name").textContent = `${src.hand} dpi · shown at 300 while it is scanned`;
    $("sv-name").title = `The frame in the window as the scanner reads it, raw: a negative stays a negative. It is shown at 300 dpi till the pass is over, then the scan at ${src.hand} dpi takes its place. ${HANDS}`;
    $("sv-loupe-on").title = "Loupe: a window by the pointer over the large picture shows the place under it closer. While a frame is scanned there is no more than 300 dpi to see";
    return;
  }
  const few = src.dpi < 1000, twelve = Math.round(3600 / src.dpi);
  const size = `${src.pixels} × ${src.total || src.lines}`;
  $("sv-name").textContent = `${src.dpi} dpi · ${size}${few ? " · preview" : ""}`;
  const less = few ? ` This pass has few lines (${src.dpi} lines per inch, a preview: one line where a scan has ${twelve}): there is no grain in it. The grain is only there in a scan at 3600 dpi.` : "";
  $("sv-name").title = `${HEAD}Its size: ${src.pixels} pixels of the sensor across, ${src.total || src.lines} lines along the film, ${src.dpi} lines per inch.${less} ${HANDS}`;
  $("sv-loupe-on").title = `Loupe: a window by the pointer over the large picture shows the place under it at full size, one line of the pass to one pixel of the screen, and closer when the picture itself is that large already. Alt and the wheel change it to 200 and 400 %. A click below 100 % goes there at full size.${less}`;
}
// No hint over the view, its margins included: a box of text there lay over the picture (2026-12-10). What the view
// is and how it is moved is the hint of its name (sv-name) at the top.
view.dataset.tip = "";

// ---------- where the pass lies in the view, how large ----------
function measure() {
  const r = view.getBoundingClientRect();
  rect = { left: r.left, top: r.top, width: Math.max(1, r.width), height: Math.max(1, r.height) };
  const bw = box.clientWidth, bh = box.clientHeight;
  frames = src && !src.live && bw && bh ? wins().filter((w) => w.offsetWidth).map((w) => ({ n: +w.dataset.n, on: w.classList.contains("on"), x: w.offsetLeft / bw, y: w.offsetTop / bh, w: w.offsetWidth / bw, h: w.offsetHeight / bh })) : [];
  if (settle && frames.length) {
    settle = false;
    if (goAt === null && !frames.some((q) => cy >= q.y && cy <= q.y + q.h)) goAt = cy;
  }
  if (goAt !== null && frames.length) {
    const f = frames.find((q) => goAt >= q.y - 0.01 && goAt <= q.y + q.h) || frames.find((q) => q.y >= goAt) || frames[frames.length - 1];
    goAt = null;
    cx = f.x + f.w / 2; cy = f.y + f.h / 2;
  }
  for (const f of frames) f.turn = turnOf(f.n);
  drawUpright();
}

// ---------- the column: the frames upright ----------
// The film lies as it was scanned, so its photographs may stand on their heads or on their sides there. In the column of an
// open scan each turned frame is drawn upright in its own place, as large as fits it; the large picture stays the pass
// as it was read. `pictureOf` is where the photograph of a frame lies in the column, in shares of it like the frames.
function pictureOf(f) {
  if (f.turn % 180 === 0) return { x: f.x, y: f.y, w: f.w, h: f.h };
  const bw = box.clientWidth, bh = box.clientHeight, w = f.w * bw, h = f.h * bh, k = Math.min(w / h, h / w);
  return { x: f.x + (w - h * k) / 2 / bw, y: f.y + (h - w * k) / 2 / bh, w: (h * k) / bw, h: (w * k) / bh };
}
function drawUpright() {
  const turned = frames.filter((f) => f.turn), k = dpr(), W = Math.round(box.clientWidth * k), H = Math.round(box.clientHeight * k);
  upright.hidden = !turned.length;
  if (upright.hidden) return;
  if (upright.width !== W || upright.height !== H) { upright.width = W; upright.height = H; }
  const c = upright.getContext("2d"), iw = stripImg.naturalWidth, ih = stripImg.naturalHeight;
  c.clearRect(0, 0, W, H);
  c.imageSmoothingQuality = "high";
  c.fillStyle = "#000";
  for (const f of turned) {
    const p = pictureOf(f), quarter = f.turn % 180 !== 0, w = p.w * W, h = p.h * H;
    c.fillRect(f.x * W, f.y * H, f.w * W, f.h * H);
    c.save();
    c.translate((p.x + p.w / 2) * W, (p.y + p.h / 2) * H);
    c.rotate((f.turn * Math.PI) / 180);
    const [dw, dh] = quarter ? [h, w] : [w, h];
    c.drawImage(stripImg, f.x * iw, f.y * ih, f.w * iw, f.h * ih, -dw / 2, -dh / 2, dw, dh);
    c.restore();
  }
}
// A place inside a frame, as shares of it: from the film to the upright photograph, and back.
const turnedPlace = (turn, u, v) => (turn === 90 ? [1 - v, u] : turn === 180 ? [1 - u, 1 - v] : turn === 270 ? [v, 1 - u] : [u, v]);
const inside = (q, x, y) => x >= q.x && x <= q.x + q.w && y >= q.y && y <= q.y + q.h;
// The large picture shows a part of one frame only: then the rectangle and the hand go by the upright photograph. A
// larger part is a stretch of the film, and lies in the column as on the film.
const close = (f) => rect.width / at.w <= f.w && rect.height / at.h <= f.h;
// The part of the pass in view (shares of it, x0 to x1 and y0 to y1), as it lies in the column.
function inColumn(x0, y0, x1, y1) {
  const f = frames.find((q) => q.turn && close(q) && inside(q, (x0 + x1) / 2, (y0 + y1) / 2));
  if (!f) return [x0, y0, x1, y1];
  const p = pictureOf(f), of = (x, y) => turnedPlace(f.turn, within((x - f.x) / f.w, 0, 1), within((y - f.y) / f.h, 0, 1));
  const [a, b] = of(x0, y0), [c, d] = of(x1, y1);
  return [p.x + Math.min(a, c) * p.w, p.y + Math.min(b, d) * p.h, p.x + Math.max(a, c) * p.w, p.y + Math.max(b, d) * p.h];
}
// The place of the pass under a place of the column.
function onFilm(x, y) {
  const f = frames.find((q) => q.turn && close(q) && inside(q, x, y));
  if (!f) return [x, y];
  const p = pictureOf(f), [u, v] = turnedPlace((360 - f.turn) % 360, within((x - p.x) / p.w, 0, 1), within((y - p.y) / p.h, 0, 1));
  return [f.x + u * f.w, f.y + v * f.h];
}

const widthZoom = () => rect.width / (span().P * src.wide);
const wholeZoom = () => Math.max(1e-4, Math.min(widthZoom(), (rect.height - TOP - MARGIN) / span().L));
const scale = () => (mode === "width" ? widthZoom() : mode === "whole" ? wholeZoom() : mode);
const percent = () => scale() * dpr() * 100;
function draw() {
  if (raf) return;
  raf = requestAnimationFrame(() => {
    raf = 0;
    if (!shown() || !src) return;
    place(); paint(); paintLoupe();
  });
}

function place() {
  const z = scale(), k = dpr(), s = span(), w = s.P * z * src.wide, h = s.L * z, room = rect.height - TOP;
  let x, y;
  if (w <= rect.width) { cx = 0.5; x = (rect.width - w) / 2; }
  else { cx = within(cx, rect.width / 2 / w, 1 - rect.width / 2 / w); x = rect.width / 2 - cx * w; }
  if (h <= room) { cy = 0.5; y = TOP + (room - h) / 2 - (mode === "whole" ? MARGIN / 2 : 0); }
  else {
    if (src.live && follow) cy = (rect.height / 2 - (rect.height * (sensor?.back ? 0.2 : 0.8) - ((sensor ? sensor.row : rows) / src.H) * h)) / h;  // the rows being read low in the view, what was read above them; a backward pass: high, what was read below
    cy = within(cy, (rect.height / 2 - TOP) / h, 1 - rect.height / 2 / h);  // the first lines clear of the buttons
    y = rect.height / 2 - cy * h;
  }
  at = { x: Math.round(x * k) / k, y: Math.round(y * k) / k, w, h };
  const pct = percent(), least = wholeZoom() * k * 1.001;  // a size the whole pass is already larger than cannot be chosen
  markZoomButtons(bar.querySelectorAll("#sv-zoom button"), mode, pct, least);
  $("sv-pct").textContent = percentText(pct);
  // the rectangle in the column: the part of the pass in view
  const x0 = Math.max(0, -at.x) / w, x1 = Math.min(w, rect.width - at.x) / w, y0 = Math.max(0, -at.y) / h, y1 = Math.min(h, rect.height - at.y) / h;
  const on = x1 - x0 < 0.999 || y1 - y0 < 0.999;
  patch.hidden = !on;
  if (on) {
    const [l, t, r, b] = inColumn(x0, y0, x1, y1);
    Object.assign(patch.style, { left: `${l * 100}%`, top: `${t * 100}%`, width: `${(r - l) * 100}%`, height: `${(b - t) * 100}%` });
  }
}

// To a size ("width", "whole", or times full size), the place (x, y) of the screen staying where it is.
function zoomTo(to, x, y) {
  if (!src) return;
  place();  // where the pass lies now
  const k = dpr(), px = (x ?? rect.left + rect.width / 2) - rect.left, py = (y ?? rect.top + rect.height / 2) - rect.top;
  const fx = (px - at.x) / at.w, fy = (py - at.y) / at.h;  // the place of the pass under the point
  if (typeof to === "number") { const z = within(to / k, wholeZoom(), MOST / k); mode = z <= wholeZoom() * 1.001 ? "whole" : z; } else mode = to;
  const z = scale(), w = span().P * z * src.wide, h = span().L * z;
  cx = (rect.width / 2 - (px - fx * w)) / w; cy = (rect.height / 2 - (py - fy * h)) / h;
  draw(); rest();
}
function zoomBy(factor, x, y) {
  let times = scale() * dpr() * factor;
  if (Math.abs(times - 1) < 0.03 && Math.abs(Math.log(factor)) < 0.02) times = 1;  // a slow pinch settles on 100 %
  zoomTo(times, x, y);
}
function move(dx, dy) { if (!src) return; loose(); cx += dx / at.w; cy += dy / at.h; draw(); rest(); }
function loose() { if (follow) { follow = false; $("sv-follow").classList.remove("on"); } }
function goFrame(n) {
  const f = frames.find((q) => q.n === n);
  if (!f || !src || src.live) return;
  cx = f.x + f.w / 2; cy = f.y + f.h / 2;
  draw(); rest();
}
function step(by) {
  const all = wins(), now = all.findIndex((w) => w.classList.contains("on"));
  all[now < 0 ? 0 : now + by]?.click();  // the page's own way of choosing a frame
}

// ---------- the picture: the base and the tiles over it (no boxes of the frames: those are the Cut table's) ----------
// Draws the pass into a canvas: pixel P and line L of the pass at (ox + P * sx, oy + L * sy), device pixels.
function render(c, ox, oy, sx, sy, cw, ch, exact) {
  const s = span(), bx = sx * src.kp, by = sy * src.kl;  // device pixels per pixel of the base picture
  c.fillStyle = "#1a1a1a";
  c.fillRect(Math.max(0, ox), Math.max(0, oy), Math.min(cw, ox + s.P * sx) - Math.max(0, ox), Math.min(ch, oy + s.L * sy) - Math.max(0, oy));
  const x0 = Math.max(0, Math.floor(-ox / bx)), x1 = Math.min(src.W, Math.ceil((cw - ox) / bx)), y0 = Math.max(0, Math.floor(-oy / by)), y1 = Math.min(src.H, Math.ceil((ch - oy) / by));
  if (x1 > x0 && y1 > y0 && (src.live || (src.el.complete && src.el.naturalWidth))) {
    c.imageSmoothingEnabled = true;
    c.imageSmoothingQuality = by < 1 ? "high" : "low";
    c.drawImage(src.el, x0, y0, x1 - x0, y1 - y0, ox + x0 * bx, oy + y0 * by, (x1 - x0) * bx, (y1 - y0) * by);
  }
  const top = seenLines();
  let drawn = [];
  for (const t of tiles.values()) {
    const l1 = Math.min(t.line + t.lines, t.have, top);
    if (l1 <= t.line || oy + l1 * sy <= 0 || oy + t.line * sy >= ch || ox + (t.pixel + t.pixels) * sx <= 0 || ox + t.pixel * sx >= cw) continue;
    drawn.push(t);
  }
  drawn.sort((a, b) => b.step - a.step);  // the finer over the coarser
  for (const t of drawn) {
    const l1 = Math.min(t.line + t.lines, t.have, top), part = (l1 - t.line) / t.lines;
    const left = Math.round(ox + t.pixel * sx), right = Math.round(ox + (t.pixel + t.pixels) * sx), up = Math.round(oy + t.line * sy), down = Math.round(oy + l1 * sy);
    c.imageSmoothingEnabled = !(exact && t.step === 1 && sy > 1.01);  // above full size the pixels of the pass stay squares
    c.imageSmoothingQuality = "high";
    c.drawImage(t.bmp, 0, 0, t.bmp.width, t.bmp.height * part, left, up, right - left, down - up);
    t.used = ++clock;
  }
}
function paint() {
  const k = dpr(), cw = Math.round(rect.width * k), ch = Math.round(rect.height * k), s = span();
  if (picture.width !== cw || picture.height !== ch) { picture.width = cw; picture.height = ch; }
  ctx.fillStyle = "#333";
  ctx.fillRect(0, 0, cw, ch);
  const ox = at.x * k, oy = at.y * k, sx = (at.w * k) / s.P, sy = (at.h * k) / s.L;
  render(ctx, ox, oy, sx, sy, cw, ch, true);
  // where the scanner reads now: a line across the pass, grey while the holder moves
  if (src.live && sensor) {
    const y = Math.round(oy + (sensor.row / src.H) * at.h * k), x0 = Math.max(0, ox), x1 = Math.min(cw, ox + at.w * k), t = Math.max(2, Math.round(2 * k));
    if (y >= -t && y <= ch + t) {
      ctx.save();
      if (!sensor.dim) { ctx.shadowColor = "rgba(237, 107, 33, .9)"; ctx.shadowBlur = 8 * k; }
      ctx.fillStyle = sensor.dim ? "rgba(170, 170, 170, .5)" : "#ffe066";
      ctx.fillRect(x0, y - t / 2, x1 - x0, t);
      ctx.restore();
    }
  }
}

// ---------- the tiles: the pass at full resolution, where the view or the loupe looks ----------
const tiles = new Map();    // key → { step, line, pixel, lines, pixels: what it holds; have: lines of the pass there were; bmp; at, used }
const flights = new Map();  // key → AbortController
const missing = new Map();  // key → the time before which it is not asked for again
let wanted = [], clock = 0, restTimer = 0, renewed = 0;
function dropTiles() {
  for (const t of tiles.values()) t.bmp.close?.();
  tiles.clear(); missing.clear(); wanted = [];
  for (const c of flights.values()) c.abort();
}
const sharper = () => !!src && src.kl > 1 && src.raw && !(src.until > performance.now());  // the base picture already holds every line of a pass of few lines
// The largest step that is still as fine as the screen (a little coarser allowed), and finer than the base picture.
function stepFor(perLine) {
  const lines = 1.25 / perLine;  // lines of the pass per pixel of the screen
  let s = lines >= 8 ? 8 : lines >= 4 ? 4 : lines >= 2 ? 2 : 1;
  while (s > 1 && s >= src.kl) s /= 2;
  return s;
}
function tilesOver(step, p0, l0, p1, l1, first) {
  const side = TILE * step, out = [];
  p0 = Math.max(0, p0); l0 = Math.max(0, l0); p1 = Math.min(src.pixels, p1); l1 = Math.min(seenLines(), l1);
  const mp = (p0 + p1) / 2, ml = (l0 + l1) / 2;
  for (let ty = Math.floor(l0 / side); ty * side < l1; ty++) {
    for (let tx = Math.floor(p0 / side); tx * side < p1; tx++) {
      out.push({ key: `${src.key}|${step}|${tx}|${ty}`, step, line: ty * side, pixel: tx * side, first, far: Math.hypot((tx + 0.5) * side - mp, (ty + 0.5) * side - ml) });
    }
  }
  return out.sort((a, b) => a.far - b.far);  // from the middle outwards
}
function loupeTiles() {
  const p = loupePlace();
  if (!p || !sharper()) return [];
  const d = (LOUPE * dpr()) / loupeMag(), dp = d / src.wide;
  return tilesOver(1, p.P - dp / 2, p.L - d / 2, p.P + dp / 2, p.L + d / 2, true);
}
// What the view and the loupe need now; what is in flight for neither is given up.
function ask() {
  clearTimeout(restTimer); restTimer = 0;
  wanted = [];
  if (src && shown() && sharper()) {
    const k = dpr(), s = span(), z = at.h / s.L;
    wanted = loupeTiles();
    if (z * k * src.kl > 1.05) {  // the base picture is shown larger than it is
      const sx = at.w / s.P;
      wanted.push(...tilesOver(stepFor(z * k), -at.x / sx, -at.y / z, (rect.width - at.x) / sx, (rect.height - at.y) / z, false));
    }
  }
  for (const [key, c] of flights) if (!wanted.some((j) => j.key === key)) c.abort();
  pump();
}
function rest(ms = 120) { clearTimeout(restTimer); restTimer = setTimeout(ask, ms); }  // when the view has rested
function soon() { if (!restTimer) restTimer = setTimeout(ask, 250); }                  // while the pass grows: now and then
function pump() {
  if (!src) return;
  const now = performance.now(), top = seenLines();
  for (const job of wanted) {
    if (flights.size >= FLIGHTS || src.until > now) break;
    if (flights.has(job.key) || missing.get(job.key) > now) continue;
    const t = tiles.get(job.key);
    if (t) {
      t.used = ++clock;
      // a tile that reached into lines not yet scanned: asked for again when more are there, at most once a second
      // (and four such in a second in all: the server is reading the scanner)
      // (t.more: the server says so itself, for a pass that fills the tile from its far side or leaves a part to come)
      if (!(src.live && (t.more || (t.have < job.line + TILE * job.step && top >= t.have + src.kl)) && now - t.at >= 1000 && now - renewed >= 250)) continue;
      renewed = now;
    }
    load(job);
  }
  note();
}
async function load(job) {
  const s = src, c = new AbortController(), side = TILE * job.step;
  flights.set(job.key, c);
  const url = `/api/raw/crop.jpg?source=${s.live ? "live" : "scan"}&line=${job.line}&pixel=${job.pixel}&lines=${side}&pixels=${side}&step=${job.step}${s.live ? "" : `&v=${encodeURIComponent(s.ver)}`}`;
  try {
    const res = await fetch(url, { signal: c.signal, cache: s.live ? "no-store" : "default" });
    if (!res.ok || !/^image\//.test(res.headers.get("Content-Type") || "")) throw new Error("none");
    const bmp = await createImageBitmap(await res.blob());
    if (s !== src) { bmp.close?.(); return; }
    const head = (name, or) => (res.headers.has(name) && Number.isFinite(+res.headers.get(name)) ? +res.headers.get(name) : or);
    const line = head("X-Line", job.line), pixel = head("X-Pixel", job.pixel);
    const t = { step: job.step, line, pixel, lines: head("X-Lines", Math.min(side, s.lines - line)), pixels: head("X-Pixels", Math.min(side, s.pixels - pixel)),
      have: head("X-Have-Lines", Infinity), more: res.headers.has("X-More"), bmp, at: performance.now(), used: ++clock };
    tiles.get(job.key)?.bmp.close?.();
    tiles.set(job.key, t);
    s.ok = true;
    if (tiles.size > KEEP) {  // the ones longest out of use go
      const keep = new Set(wanted.map((j) => j.key));
      for (const [key, old] of [...tiles].sort((a, b) => a[1].used - b[1].used)) {
        if (tiles.size <= KEEP) break;
        if (!keep.has(key)) { old.bmp.close?.(); tiles.delete(key); }
      }
    }
  } catch (e) {
    if (e.name !== "AbortError" && s === src) {
      // that part is not there (not scanned yet, no raw of this pass), or the server has no such crops at all
      missing.set(job.key, s.live ? performance.now() + 1000 : Infinity);
      if (!s.ok && ++s.fails >= 2) s.until = s.live ? performance.now() + 3000 : Infinity;  // a pass under way: the view may stand where nothing is read yet
    }
  } finally {
    if (flights.get(job.key) === c) flights.delete(job.key);
    if (s === src) { pump(); draw(); }
  }
}

function note() {
  let text = "";
  if (src?.live && busy && snapPass) {
    const p = snapPass;
    text = p.frames_total ? `${p.frame ? `Frame ${p.frame}: line` : "Line"} ${p.got} of ${p.total}` : p.total ? `Line ${Math.min(p.total, rows * src.kl)} of ${p.total}` : "";
  } else if (src && !src.live && flights.size) text = "Full resolution…";
  if ($("sv-note").textContent !== text) { $("sv-note").textContent = text; $("sv-note").title = text; }
  view.classList.toggle("busy", !!text && !src?.live);
}

// ---------- the loupe ----------
// The place of the pass the loupe shows: under the pointer in the large picture. It is not shown over the column.
// How close it looks: the chosen size, or closer by twos until it is about twice as close as the large picture is.
function loupeMag() {
  let m = mag;
  while (m * 100 < percent() * 1.9 && m < 32) m *= 2;
  return m;
}
function loupePlace() {
  if (!loupeOn || !src || drag || navDrag) return null;
  const s = span(), p = pointer;
  if (!p || p.x < at.x || p.y < at.y || p.x >= at.x + at.w || p.y >= at.y + at.h) return null;
  return { P: ((p.x - at.x) / at.w) * s.P, L: ((p.y - at.y) / at.h) * s.L };
}
function paintLoupe() {
  const p = loupePlace();
  loupe.hidden = !p;
  if (!p) return;
  const d = Math.round(LOUPE * dpr());
  if (glass.width !== d) glass.width = glass.height = d;
  glassCtx.fillStyle = "#222";
  glassCtx.fillRect(0, 0, d, d);
  const m = loupeMag(), sy = m, sx = m * src.wide;  // one line of the pass to `m` pixels of the screen
  render(glassCtx, Math.round(d / 2 - p.P * sx), Math.round(d / 2 - p.L * sy), sx, sy, d, d, true);
  const wait = sharper() && loupeTiles().some((j) => !tiles.has(j.key) && !(missing.get(j.key) > performance.now()));
  loupe.lastChild.textContent = `${m * 100} %${wait ? " · loading…" : src.kl > 1 && !loupeTiles().some((j) => tiles.has(j.key)) ? " · soft" : ""}`;
  loupe.classList.toggle("wait", wait);
  const [lx, ly] = loupeSpot(pointer.x, pointer.y, rect);
  loupe.style.transform = `translate(${lx}px, ${ly}px)`;
}
function setLoupe(on) {
  loupeOn = on;
  $("sv-loupe-on").classList.toggle("on", on);
  draw();
}
$("sv-loupe-on").onclick = () => { setLoupe(!loupeOn); setPref("scanview-loupe", loupeOn); };
setLoupe(loupeOn);

// ---------- while the scanner works ----------
$("sv-follow").onclick = () => { follow = true; $("sv-follow").classList.add("on"); draw(); rest(); };
window.addEventListener("optiscan:live", (e) => {
  const d = e.detail || {};
  rows = Number.isFinite(d.shown) ? d.shown : Number.isFinite(d.rows) ? d.rows : rows;
  if (!src?.live || !shown()) return;
  note(); draw(); soon();
});
window.addEventListener("optiscan:snapshot", (e) => {
  const s = e.detail || {};
  busy = !!s.busy; snapPass = (s.by_hand ? handPass(s) : s.pass) || null;
  const c = $("live"), living = box.classList.contains("living") && !!c?.isConnected;
  if (living !== !!src?.live || (living && (c.width !== src.W || c.height !== src.H))) findSource();
  else if (src?.live) { Object.assign(src, { raw: snapPass?.raw !== false }); note(); }
});
window.addEventListener("optiscan:sensor", (e) => {  // scanner.js: the row of the live picture the scanner reads now
  const d = e.detail || {}, was = sensor;
  sensor = d.on ? { row: d.row, dim: !!d.dim, back: !!d.back } : null;
  if (src?.live && sensor && !sensor.dim && sensor.row > 0 && snapPass?.frames_total && jobAt === null) jobAt = sensor.row / src.H;
  if (src?.live && shown() && (sensor || was)) draw();
});
window.addEventListener("optiscan:live-reset", () => { passes += 1; rows = 0; if (src?.live) findSource(); });

// ---------- the mouse, the wheel, the keys ----------
for (const b of bar.querySelectorAll("#sv-zoom button")) b.onclick = () => zoomTo(+b.dataset.v || b.dataset.v);
const local = (e) => ({ x: e.clientX - rect.left, y: e.clientY - rect.top });
view.addEventListener("pointerdown", (e) => {
  if (e.button || !src || e.target.closest("#sv-bar")) return;
  e.preventDefault();
  view.setPointerCapture(e.pointerId);
  drag = { x: e.clientX, y: e.clientY, cx, cy, moved: false };
});
view.addEventListener("pointermove", (e) => {
  pointer = e.target.closest?.("#sv-bar") ? null : local(e);
  if (drag) {
    const dx = e.clientX - drag.x, dy = e.clientY - drag.y;
    if (!drag.moved && Math.hypot(dx, dy) < 4) return;
    if (!drag.moved) { drag.moved = true; view.classList.add("held"); loose(); }
    cx = drag.cx - dx / at.w; cy = drag.cy - dy / at.h;
    draw(); rest();
    return;
  }
  draw();
  if (loupeOn && src) rest(60);
});
function drop(e) {
  if (!drag) return;
  const d = drag;
  drag = null;
  view.classList.remove("held");
  if (!d.moved && e.type === "pointerup" && percent() < 99.5) {  // a click below full size: full size at that place
    clickZoomed = performance.now();
    loose();
    before = { mode, cx, cy };  // the right button goes back to this
    zoomTo(1, e.clientX, e.clientY);
  }
  draw();
}
view.addEventListener("pointerup", drop);
view.addEventListener("pointercancel", drop);
view.addEventListener("pointerleave", () => { if (!drag) { pointer = null; draw(); } });
// The right button: back to the size and place the picture had before a click took it to full size; the width of the
// pass where there was no such click.
let before = null;
view.addEventListener("contextmenu", (e) => {
  if (e.target.closest("#sv-bar")) return;
  e.preventDefault();
  if (!src) return;
  const b = before;
  before = null;
  loose();
  if (b) { mode = b.mode; cx = b.cx; cy = b.cy; draw(); rest(); }
  else if (mode !== "width") zoomTo("width", e.clientX, e.clientY);
});
view.addEventListener("dblclick", (e) => {
  if (!src || e.target.closest("#sv-bar") || performance.now() - clickZoomed < 700) return;  // its first click has just gone to full size
  if (percent() >= 99.5) zoomTo("width", e.clientX, e.clientY);
});
const stepLoupe = loupeStepper();
function magnify(e) {  // the loupe closer and back
  const m = stepLoupe(e, mag);
  if (m === null) return;
  mag = m;
  setPref("scanview-loupe-mag", mag);
  draw(); rest(60);
}
view.addEventListener("wheel", (e) => {  // a pinch on the trackpad comes as the wheel with Ctrl; two fingers move the picture
  e.preventDefault();
  if (!src) return;
  if (e.altKey) return magnify(e);
  if (e.ctrlKey || e.metaKey) return zoomBy(Math.exp(-e.deltaY * 0.01), e.clientX, e.clientY);
  move(e.deltaX, e.deltaY);
}, { passive: false });
let pinch = 1;  // Safari and the Mac application's web view report a pinch as gesture events
view.addEventListener("gesturestart", (e) => { e.preventDefault(); pinch = 1; });
view.addEventListener("gesturechange", (e) => { e.preventDefault(); if (src) zoomBy(e.scale / pinch, e.clientX, e.clientY); pinch = e.scale; });
view.addEventListener("gestureend", (e) => e.preventDefault());

// The column: the rectangle marks the part in view. Dragging it, or anywhere in the column, moves the large picture;
// a click beside the frames goes there; a click on a frame chooses it (the page's own) and goes to its place.
function navTo(e) {
  const r = box.getBoundingClientRect();
  loose();
  [cx, cy] = onFilm((e.clientX - navDrag.dx - r.left) / r.width, (e.clientY - navDrag.dy - r.top) / r.height);
  draw(); rest();
}
function navStart(e, grab) {
  measure();
  const p = patch.getBoundingClientRect();
  navDrag = grab ? { dx: e.clientX - (p.left + p.width / 2), dy: e.clientY - (p.top + p.height / 2) } : { dx: 0, dy: 0 };
  patch.hidden = false;
  try { patch.setPointerCapture(e.pointerId); } catch (err) { /* the pointer is gone */ }
  patch.classList.add("held");
  navTo(e);
}
let navDown = null;
box.addEventListener("pointerdown", (e) => {
  if (e.button || !shown() || !src) return;
  const onPatch = e.target === patch;
  if (!onPatch && e.target.closest(".win")) { navDown = { x: e.clientX, y: e.clientY, id: e.pointerId }; return; }  // a click chooses the frame; a drag moves the view
  e.preventDefault();
  navStart(e, onPatch);
});
box.addEventListener("pointermove", (e) => {
  if (!shown()) return;
  if (navDown && !navDrag && e.pointerId === navDown.id && Math.hypot(e.clientX - navDown.x, e.clientY - navDown.y) >= 4) { navDown = null; navStart(e, false); }
  if (navDrag) navTo(e);
});
box.addEventListener("pointerleave", () => { navDown = null; });
const navDrop = () => { navDrag = null; navDown = null; patch.classList.remove("held"); draw(); };
box.addEventListener("pointerup", navDrop);
box.addEventListener("pointercancel", navDrop);
patch.addEventListener("click", (e) => e.stopPropagation());
box.addEventListener("click", (e) => {  // after the page has chosen the frame
  const w = e.target.closest?.(".win");
  if (w && shown()) { measure(); frameNow = +w.dataset.n; goFrame(frameNow); }
});
box.addEventListener("wheel", (e) => {
  if (!shown() || !src) return;
  if (e.altKey) { e.preventDefault(); magnify(e); }
}, { passive: false });

// The keys of the Scan window, before the page's own (settings.js): there the same keys work the editor, which is
// not shown here. Left and right, when the pass is no wider than the view, are left to the page.
const typing = () => /^(SELECT|INPUT|TEXTAREA)$/.test(document.activeElement?.tagName || "") && document.activeElement.type !== "range";
window.addEventListener("keydown", (e) => {
  if (!shown() || !src || e.metaKey || e.ctrlKey || e.altKey || typing() || document.querySelector("dialog[open]") || chosenKey(e)) return;
  const code = e.code.replace(/^Numpad(\d)$/, "Digit$1"), far = e.shiftKey ? 400 : 80;
  const arrow = { ArrowLeft: [-1, 0], ArrowRight: [1, 0], ArrowUp: [0, -1], ArrowDown: [0, 1] }[code];
  if (code === "Digit1" && !e.shiftKey) zoomTo(1, pointer ? pointer.x + rect.left : undefined, pointer ? pointer.y + rect.top : undefined);
  else if ((code === "Digit0" || code === "KeyF") && !e.shiftKey) zoomTo("width");
  else if ((code === "PageUp" || code === "PageDown") && !src.live) step(code === "PageUp" ? -1 : 1);
  else if (arrow && (arrow[0] ? at.w > rect.width + 1 : at.h > rect.height - TOP + 1)) move(arrow[0] * far, arrow[1] * far);
  else return;
  e.preventDefault();
  e.stopImmediatePropagation();
}, true);

window.addEventListener("optiscan:view", (e) => {  // the keys of the picture (keys.js), which work in every window
  if (!shown() || !src) return;
  const w = rect.width * 0.2, h = rect.height * 0.2, go = { left: [-w, 0], right: [w, 0], up: [0, -h], down: [0, h] }[e.detail];
  if (go) move(...go);
  else if (e.detail === "whole" || e.detail === "full") zoomTo(e.detail === "full" ? 1 : "whole");
  else zoomBy(e.detail === "in" ? 1.25 : 0.8);
});

// ---------- what makes the view anew ----------
box.append(upright, patch);
patch.hidden = upright.hidden = true;
let was = shown();
new MutationObserver(() => {  // the window shown: the view was hidden, or is now
  const on = shown();
  if (on !== was) { was = on; if (on) setTimeout(() => { findSource(); if (!info) readScan(); }, 60); }
}).observe(app, { attributes: true, attributeFilter: ["class", "style"] });
new MutationObserver((list) => {  // the boxes of the frames come when the scan is read; the rows of the scanner come and go
  if (!patch.isConnected) box.append(upright, patch);
  if (list.some((m) => m.type === "attributes" || [...m.addedNodes, ...m.removedNodes].some((n) => n !== patch && n !== upright))) setTimeout(findSource, 0);
}).observe(box, { childList: true, attributes: true, attributeFilter: ["class"] });
// A frame chosen by the hand (a click or a key, just now) takes the view to it; one the page chooses by itself (frame 1
// when a scan opens, a frame saved) does not: the view stays where it was put.
let handAt = -Infinity;
let chosenAway = 0;  // a frame chosen in another window: the view goes to it when this one is shown again
for (const kind of ["pointerdown", "keydown"]) window.addEventListener(kind, () => { handAt = performance.now(); }, true);
window.addEventListener("optiscan:frame", (e) => {
  if (e.detail?.saved) { if (shown()) { measure(); draw(); } return; }  // its turn may be another one now
  const byHand = performance.now() - handAt < 1000;
  setTimeout(() => {
    const n = e.detail?.frame;
    if (!shown()) {
      if (n && (byHand || chosenAway)) chosenAway = n;  // also one the page chose after it: another scan was opened, or this one cut anew
      else if (n) frameNow = n;
      return;
    }
    measure();
    if (n && n !== frameNow) { frameNow = n; if (byHand) goFrame(n); }
    draw();
  }, 30);
});
window.addEventListener("resize", () => { if (!shown()) return; measure(); draw(); rest(); });
new ResizeObserver(() => { if (!shown()) return; measure(); draw(); rest(); }).observe(view);
stripImg.addEventListener("load", readScan);
readScan();
