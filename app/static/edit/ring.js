// Settings of a frame, the correction cells and the geometry of the canvas.
// The same rules as optiscan/picture/chain.py (the reference).

export const RANGES = ["shadows", "mids", "highs"];
export const CURVES = ["master", "red", "green", "blue"];
const hasStep = (a, b) => placeOf(a) !== placeOf(b);
const RANGE_LIMIT = 60, RANGE_K = 0.005, CURVE_MAX = 12, CURVE_GAP = 0.01;
const LUMA = [0.2126, 0.7152, 0.0722];
const IDENTITY = () => [[0, 0], [1, 1]];
export const DEFAULTS = {
  cmy: [0, 0, 0], brightness: 0, contrast: 1.8, saturation: 1.0, rotation: 0, patch: [0.5, 0.5, 0.66], grain: 0, sharpen: 0, microcontrast: 0, highlights: 0, shadows: 0,
  ranges: Object.fromEntries(RANGES.map((r) => [r, { cmy: [0, 0, 0], brightness: 0 }])),
  curves: Object.fromEntries(CURVES.map((c) => [c, IDENTITY()])),
};
export const LIMITS = { brightness: [-60, 60], contrast: [0.5, 3], saturation: [0, 2], grain: [-100, 100], sharpen: [0, 100], microcontrast: [0, 100], highlights: [-100, 100], shadows: [-100, 100] };
export const PATCH_SIZE = [0.05, 1.5];  // 1.5: a 3:2 frame fits the square in both rotations
export const clamp = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
const round4 = (v) => Math.round(v * 1e4) / 1e4;
const num = (v) => { v = Number(v); return Number.isFinite(v) ? v : 0; };

export function normalizeCmy(cmy) {
  const low = Math.min(...cmy);
  return cmy.map((v) => round4(v - low));
}

// The colour correction alone, of the whole frame and of the three ranges: whether there is any, and the settings without it.
export const hasColour = (s) => s.cmy.some(Boolean) || RANGES.some((r) => s.ranges[r].cmy.some(Boolean));
export const withoutColour = (s) => ({ ...s, cmy: [0, 0, 0], ranges: Object.fromEntries(RANGES.map((r) => [r, { ...s.ranges[r], cmy: [0, 0, 0] }])) });
// The same of the brightness (Highlights and Shadows with it), and of the contrast, which the ranges have none of.
export const hasBrightness = (s) => !!(s.brightness || s.highlights || s.shadows) || RANGES.some((r) => s.ranges[r].brightness);
export const withoutBrightness = (s) => ({ ...s, brightness: 0, highlights: 0, shadows: 0, ranges: Object.fromEntries(RANGES.map((r) => [r, { ...s.ranges[r], brightness: 0 }])) });
export const hasContrast = (s) => Math.abs(s.contrast - DEFAULTS.contrast) > 1e-6;
export const withoutContrast = (s) => ({ ...s, contrast: DEFAULTS.contrast });
export const hasSaturation = (s) => Math.abs(s.saturation - DEFAULTS.saturation) > 1e-6;
export const withoutSaturation = (s) => ({ ...s, saturation: DEFAULTS.saturation });
// Where the steps have brought a frame, as text: two alike are the same place (main.js halves the step when a frame comes back to one).
export const placeOf = (s) => JSON.stringify([s.cmy.map(round4), round4(s.brightness), round4(s.contrast), RANGES.map((r) => [s.ranges[r].cmy.map(round4), round4(s.ranges[r].brightness)])]);

export function cleanRanges(ranges) {
  const out = {};
  for (const r of RANGES) {
    const item = ranges && typeof ranges === "object" && ranges[r] && typeof ranges[r] === "object" ? ranges[r] : {};
    const cmy = [...(Array.isArray(item.cmy) ? item.cmy : []), 0, 0, 0].slice(0, 3);
    out[r] = { cmy: cmy.map((v) => round4(clamp(num(v), -RANGE_LIMIT, RANGE_LIMIT))), brightness: round4(clamp(num(item.brightness), -RANGE_LIMIT, RANGE_LIMIT)) };
  }
  return out;
}

// 2 to 12 points in 0..1, sorted by x, 0.01 apart in x, the first at x = 0, the last at x = 1.
export function cleanCurve(points) {
  const pts = [];
  for (const p of Array.isArray(points) ? points : []) if (Array.isArray(p) && p.length >= 2) pts.push([clamp(num(p[0]), 0, 1), clamp(num(p[1]), 0, 1)]);
  if (pts.length < 2) return IDENTITY();
  pts.sort((a, b) => a[0] - b[0]);
  const kept = [[0, pts[0][1]]];
  for (const [x, y] of pts.slice(1, -1)) if (x - kept[kept.length - 1][0] >= CURVE_GAP && 1 - x >= CURVE_GAP && kept.length < CURVE_MAX - 1) kept.push([x, y]);
  kept.push([1, pts[pts.length - 1][1]]);
  return kept.map(([x, y]) => [round4(x), round4(y)]);
}

export const isIdentity = (points) => { const c = cleanCurve(points); return c.length === 2 && c[0][1] === 0 && c[1][1] === 1; };

// 256 values of the curve at x = i / 255: the monotone cubic Hermite interpolant
// (PCHIP), clamped to 0..1. The same arithmetic as chain.curve_table.
export function curveTable(points) {
  const pts = cleanCurve(points), n = pts.length;
  const x = pts.map((p) => p[0]), y = pts.map((p) => p[1]);
  const h = [], delta = [];
  for (let i = 0; i < n - 1; i++) { h.push(x[i + 1] - x[i]); delta.push((y[i + 1] - y[i]) / h[i]); }
  let d;
  if (n === 2) d = [delta[0], delta[0]];
  else {
    d = new Array(n).fill(0);
    for (let k = 1; k < n - 1; k++) {
      if (delta[k - 1] * delta[k] > 0) {
        const w1 = 2 * h[k] + h[k - 1], w2 = h[k] + 2 * h[k - 1];
        d[k] = (w1 + w2) / (w1 / delta[k - 1] + w2 / delta[k]);
      }
    }
    const end = (h0, h1, d0, d1) => {
      const e = ((2 * h0 + h1) * d0 - h0 * d1) / (h0 + h1);
      if (e > 0 !== d0 > 0 || e === 0) return 0;
      if (d0 > 0 !== d1 > 0 && Math.abs(e) > 3 * Math.abs(d0)) return 3 * d0;
      return e;
    };
    d[0] = end(h[0], h[1], delta[0], delta[1]);
    d[n - 1] = end(h[n - 2], h[n - 3], delta[n - 2], delta[n - 3]);
  }
  const table = new Float32Array(256);
  let seg = 0;
  for (let i = 0; i < 256; i++) {
    const v = i / 255;
    while (seg < n - 2 && v > x[seg + 1]) seg++;
    const t = clamp((v - x[seg]) / h[seg], 0, 1), t2 = t * t, t3 = t2 * t;
    table[i] = clamp((2 * t3 - 3 * t2 + 1) * y[seg] + (t3 - 2 * t2 + t) * h[seg] * d[seg] + (-2 * t3 + 3 * t2) * y[seg + 1] + (t3 - t2) * h[seg] * d[seg + 1], 0, 1);
  }
  return table;
}

// What a range adds to the sRGB value at full weight (three numbers): neutral cmy plus brightness.
export function rangeDelta(r) {
  const lum = r.cmy[0] * LUMA[0] + r.cmy[1] * LUMA[1] + r.cmy[2] * LUMA[2];
  return r.cmy.map((c) => RANGE_K * (c - lum) + RANGE_K * r.brightness);
}

export function clean(s) {
  const o = { ...DEFAULTS, ...(s || {}) };
  o.cmy = normalizeCmy((o.cmy || DEFAULTS.cmy).slice(0, 3).map(Number));
  for (const k in LIMITS) o[k] = clamp(Number(o[k]), ...LIMITS[k]);
  o.rotation = ((Math.round(o.rotation / 90) % 4) + 4) % 4 * 90;
  const [cx, cy, size] = o.patch.map(Number);
  o.patch = [clamp(cx, 0, 1), clamp(cy, 0, 1), clamp(size, ...PATCH_SIZE)];
  o.ranges = cleanRanges(o.ranges);
  const curves = o.curves && typeof o.curves === "object" ? o.curves : {};
  o.curves = Object.fromEntries(CURVES.map((c) => [c, cleanCurve(curves[c])]));
  return o;
}

// Cleaned settings as a black and white film takes them: no colour in the picture, no colour correction applied
// (chain.mono). The tone settings stay.
export function mono(s) {
  const o = clean(s);
  o.saturation = 0;
  o.cmy = [0, 0, 0];
  for (const r of RANGES) o.ranges[r].cmy = [0, 0, 0];
  for (const c of CURVES.slice(1)) o.curves[c] = [[0, 0], [1, 1]];
  return o;
}

// Cleaned settings as a positive film (a slide, E6) takes them (chain.slide): contrast and saturation counted from
// the film's own, so the defaults leave the slide as it is.
export function slide(s) {
  const o = clean(s);
  o.contrast /= DEFAULTS.contrast;
  o.saturation /= DEFAULTS.saturation;
  return o;
}

// range: "all", or "shadows" / "mids" / "highs": the cmy and brightness of the sector go to that range.
export function sectorSettings(s, sector, step, range = "all") {
  const o = clean(s);
  if (range === "all") {
    o.cmy = o.cmy.map((c, i) => c + sector.cmy[i] * step);
    o.brightness += sector.brightness * step;
  } else {
    const r = o.ranges[range];
    r.cmy = r.cmy.map((c, i) => c + sector.cmy[i] * step);
    r.brightness += sector.brightness * step;
  }
  o.contrast += (sector.contrast * 0.1 * step) / 5;
  return clean(o);
}

export const GAP = 3;          // CSS pixels between the cells
export const CENTRE = 0.24;    // radius of the centre circle, share of the shorter side of the working rectangle
const STATUS = 38, MARGIN = 14, TOP = 74; // room kept for the view buttons below, round the working rectangle, and above it for the tools of the cells and the line that says what a click does

const f1 = (v) => +v.toFixed(2);
const sgn = (v) => (v > 0 ? "+" : "") + f1(v);
// A range that is not zero, compact: `C+10 Y−5 br+5` (br: brightness).
const signed = (v) => (v > 0 ? "+" : "−") + Math.abs(f1(v));
export function rangeText(r) {
  const parts = r.cmy.map((v, i) => (f1(v) ? `${"CMY"[i]}${signed(v)}` : "")).filter(Boolean);
  if (f1(r.brightness)) parts.push(`br${signed(r.brightness)}`);
  return parts.join(" ") || "0";
}
// What a click on the sector does: "Redder by 20", "Lighter in the shadows: brightness 0 → +20", "More contrast: 1.80 → 2.20".
export function stepText(s, sector, step, range = "all") {
  const next = sectorSettings(s, sector, step, range), name = sector.name[0].toUpperCase() + sector.name.slice(1);
  if (sector.contrast) return `${name}: ${s.contrast.toFixed(2)} ${hasStep(s, next) ? `→ ${next.contrast.toFixed(2)}` : "is as far as it goes"}`;
  const where = range === "all" ? "" : ` in the ${range}`;
  if (!sector.brightness) return hasStep(s, next) ? `${name} by ${step}${where}` : `${name}${where}: as far as it goes`;
  const [a, b] = [s, next].map((v) => sgn((range === "all" ? v : v.ranges[range]).brightness).replace("-", "−"));
  return `${name}${where}: brightness ${a} ${a === b ? "is as far as it goes" : `→ ${b}`}`;
}

// Displayed size of a frame after the rotation.
export function displayed(frame, rotation) {
  return rotation % 180 ? [frame.height, frame.width] : [frame.width, frame.height];
}

// The same shape as in the fragment shader (gl.js): q is the point against the
// middle of the working rectangle (half sides hw, hh), y up. -1: the centre circle
// of radius r0; 0..n-1: the wedge of that sector (angles k * 360 / n,
// counter-clockwise from the right, boundaries half way between), from the circle
// out to the edge of the rectangle; null: a gap or outside the rectangle.
export function cellOf(hw, hh, r0, n, gap, qx, qy) {
  if (Math.abs(qx) > hw || Math.abs(qy) > hh) return null;
  const rho = Math.hypot(qx, qy);
  if (rho <= r0 - gap / 2) return -1;
  if (rho < r0 + gap / 2) return null;
  const sec = (2 * Math.PI) / n;
  let a = Math.atan2(qy, qx);
  if (a < 0) a += 2 * Math.PI;
  const k = Math.round(a / sec) % n;
  let da = a - k * sec;
  if (da > Math.PI) da -= 2 * Math.PI;
  return rho * Math.sin(sec / 2 - Math.abs(da)) >= gap / 2 ? k : null;
}

// Layout in CSS pixels. The working rectangle is the canvas less a margin, the
// status line and the bar of view buttons. The ring: the circle of radius
// r0 = 0.24 of its shorter side, in its middle, is the picture as it is now, and
// the rest is divided by rays from the middle into n wedges, wedge k round the
// sector's angle, each with that sector's correction, out to the edge of the
// rectangle. Circle and wedges cut one picture: view "whole", the frame fitted
// (the rectangle is then the frame itself); view "zoom", the patch (cx, cy, size),
// `size` the share of the frame width across the shorter side of the rectangle.
// Cells off: the same picture without the cuts. Layouts "large" and "tiles": see tiles().
// g.frame is where the displayed frame lies.
export function geometry(W, H, dw, dh, cells, n, patch, view, layout = "ring") {
  const ahw = Math.max(20, W / 2 - MARGIN), ahh = Math.max(20, (H - STATUS - TOP) / 2 - MARGIN);  // the free area, half sides
  const sc = [W / 2, TOP + (H - STATUS - TOP) / 2], aspect = dh / dw;
  if (cells && layout !== "ring") return tiles(W, H, ahw, ahh, sc, aspect, n, patch, view, layout === "large");
  let hw = ahw, hh = ahh, fw, fh, px = 0.5, py = 0.5, ref, off, patched;
  if (view === "whole") {
    // the working rectangle is the fitted frame itself: nothing but the photo is cut into cells
    fw = Math.min(2 * ahw, 2 * ahh / aspect);
    fh = fw * aspect;
    hw = fw / 2;
    hh = fh / 2;
  }
  const r0 = CENTRE * 2 * Math.min(hw, hh);
  const g = { W, H, hw, hh, ahw, ahh, n, sc, r0, cells, view, gap: GAP, aspect, off: Array.from({ length: n }, () => [0, 0]) };
  if (view !== "whole") {
    // the ring cuts one picture: the circle and the wedges are parts of the same view, zoomed or not
    g.ref = 2 * Math.min(hw, hh);
    g.patch = patched = clampPatch(g, patch);
    fw = Math.max(1e-6, g.ref / patched[2]);
    [px, py] = patched;
    fh = fw * aspect;
  }
  g.frame = { x: sc[0] - px * fw, y: sc[1] - py * fh, w: fw, h: fh };
  return g;
}

// The side of the colour wheel, CSS pixels: 140 where the corner beside or below the pictures has the room, less where it would
// lie on them, and never too small to be clicked.
export const wheelSide = (g) => Math.round(clamp(Math.max(g.H - g.sc[1] - g.hh, g.W - g.sc[0] - g.hw) - 14, 96, 140));

// The tiles: rectangles of the frame's own shape (a wide frame gives wide cells, a tall one tall cells; at most TILE_LONG
// times longer than wide), each the same place of the photo. The picture as it is now is always the middle of the board.
// The four sectors of the tones stand in pairs in both layouts, what gives less on the left and what gives more on the
// right: darker and lighter above, less and more contrast below (PAIRS). The six of the colours stand by their angle:
// "tiles": all of one size, as large as the free area allows. Two boards, the one with the larger cells is taken:
// three rows, tile k in the direction of sector k's angle (two above, one each side, two below), which suits a wide frame;
// two rows in five columns, which suits a tall frame: the picture as it is now alone in the middle column, half a row
// down from the upper tiles, one tile at each end at the height of the middle, two above and two below beside it.
// "large": the picture as it is now large, the sectors small in a column on each side of it, on the side of their angle,
// three as high as the picture. The two of the tones are of the same size: going from Colour to Tone moves nothing but them.
// `size` of the patch is the share of the frame width across the middle tile; view "whole": the whole frame in each cell
// (g.patch is then not set: the stored patch is kept for the zoom). g.sc is the middle of the tile with the picture
// as it is now, g.off[k] the middle of tile k against it, g.tw and g.th the sides of the middle tile, g.sw and g.sh those
// of the others, g.k their scale against it.
const TILE_LONG = 1.6, TILE_GAP = 6;
const PAIRS = [[1, 0.5], [1, -0.5], [-1, 0.5], [-1, -0.5]];  // the side and the row (from the middle, down) of more contrast, lighter, less contrast, darker
export const TILE_ROUND = 5;  // CSS pixels: the radius of a tile's corners
function tiles(W, H, ahw, ahh, sc, aspect, n, patch, view, large) {
  const shape = clamp(aspect, 1 / TILE_LONG, TILE_LONG), G = TILE_GAP;  // height over width of a cell
  let tw, th, sw, sh, off;
  if (large) {
    const m = 3, angles = Array.from({ length: n }, (_, k) => (k * 2 * Math.PI) / n);
    sh = Math.max(12, Math.floor(Math.min((2 * ahh - (m - 1) * G) / m, (2 * ahw - 2 * G - ((m - 1) * G) / shape) * shape / (m + 2))));
    sw = Math.round(sh / shape); th = m * sh + (m - 1) * G; tw = Math.round(th / shape);
    off = n === 4 ? PAIRS.map(([side, row]) => [side * ((tw + sw) / 2 + G), row * (sh + G)]) : angles.map((a) => {
      const side = Math.sign(Math.cos(a)), row = angles.filter((b) => Math.sign(Math.cos(b)) === side && Math.sin(b) > Math.sin(a) + 1e-6).length;
      return [side * ((tw + sw) / 2 + G), (row - (m - 1) / 2) * (sh + G)];
    });
  } else {
    const fit = (cols, rows) => Math.floor(Math.min((2 * ahw - (cols - 1) * G) / cols, (2 * ahh - (rows - 1) * G) / rows / shape));
    const three = n === 4 ? 0 : fit(3, 3), two = fit(n === 4 ? 3 : 5, 2), rows = two > three ? 2 : 3;
    tw = sw = Math.max(20, Math.max(three, two)); th = sh = Math.max(20, Math.round(tw * shape));
    const px = tw + G, py = th + G;
    off = n === 4 ? PAIRS.map(([side, row]) => [side * px, row * py]) : Array.from({ length: n }, (_, k) => {
      const a = (k * 2 * Math.PI) / n, c = Math.cos(a), sn = Math.sin(a);
      if (rows === 3) return [(Math.round(2 * c) / 2) * px, -Math.round(sn) * py];
      return [Math.sign(c) * (Math.abs(c) > 0.7 ? 2 : 1) * px, Math.abs(sn) < 1e-6 ? 0 : (-Math.sign(sn) * py) / 2];
    });
  }
  const reach = (i, half, mid) => Math.max(mid, ...off.map((o) => Math.abs(o[i]) + half));
  const g = { W, H, hw: reach(0, sw / 2, tw / 2), hh: reach(1, sh / 2, th / 2), ahw, ahh, n, sc, r0: Math.min(tw, th) / 2, cells: true, tiles: true,
              tw, th, sw, sh, k: sw / tw, view, gap: G, aspect, ref: tw, off };
  const shown = clampPatch(g, view === "whole" ? [0.5, 0.5, PATCH_SIZE[1]] : patch);
  if (view !== "whole") g.patch = shown;
  const fw = Math.max(1e-6, tw / shown[2]), fh = fw * aspect;
  g.frame = { x: sc[0] - shown[0] * fw, y: sc[1] - shown[1] * fh, w: fw, h: fh };
  return g;
}

// How far inside a rectangle of half sides hw, hh with round corners a point (dx, dy from its middle) is, in pixels;
// negative outside (the shader has the same test).
export function depthIn(hw, hh, round, dx, dy) {
  const x = Math.abs(dx) - hw + round, y = Math.abs(dy) - hh + round;
  return round - Math.hypot(Math.max(x, 0), Math.max(y, 0)) - Math.min(Math.max(x, y), 0);
}

// Keep a window of half sides (halfW, halfH) (fractions of the frame's width and height) inside the frame: the centre moved in.
export const clampCentre = (cx, cy, halfW, halfH) => [clamp(cx, Math.min(halfW, 0.5), Math.max(1 - halfW, 0.5)), clamp(cy, Math.min(halfH, 0.5), Math.max(1 - halfH, 0.5))];

// The patch of the zoom view tightened so that the view never leaves the frame: a tile of the tiles (the box
// round it inside the frame), otherwise the whole rectangle. g is a zoom geometry
// (g.ref, g.hw, g.hh, g.r0, g.aspect = frame height over width); without g.ref the patch is returned as it is.
export function clampPatch(g, patch) {
  if (!g.ref) return patch;
  const a = g.aspect, wide = g.tiles ? 1 : (2 * g.hw) / g.ref, tall = g.tiles ? g.th / g.tw : (2 * g.hh) / g.ref;  // the view's sides, in units of `size` frame widths
  const size = clamp(patch[2], PATCH_SIZE[0], Math.max(PATCH_SIZE[0], Math.min(PATCH_SIZE[1], 1 / wide, a / tall)));
  const [cx, cy] = clampCentre(patch[0], patch[1], (size * wide) / 2, (size * tall) / 2 / a);
  return [cx, cy, size];
}

// Reflect a coordinate of the displayed frame back into 0..1 (mirrored repetition): what the wedges show beyond the frame.
export const mirrored = (t) => { const f = ((t % 2) + 2) % 2; return f > 1 ? 2 - f : f; };

// The cell under a point: -1 the centre, 0..n-1 a wedge, null in a gap or outside.
// Cells off: -1 anywhere in the rectangle.
export function cellAt(g, x, y) {
  const qx = x - g.sc[0], qy = g.sc[1] - y;
  if (!g.cells) return Math.abs(qx) <= g.hw && Math.abs(qy) <= g.hh ? -1 : null;
  if (g.tiles) {
    if (depthIn(g.tw / 2, g.th / 2, TILE_ROUND, x - g.sc[0], y - g.sc[1]) >= 0) return -1;
    const k = g.off.findIndex((o) => depthIn(g.sw / 2, g.sh / 2, TILE_ROUND, x - g.sc[0] - o[0], y - g.sc[1] - o[1]) >= 0);
    return k < 0 ? null : k;
  }
  return cellOf(g.hw, g.hh, g.r0, g.n, g.gap, qx, qy);
}

// Where the name of cell k stands: in the upper left corner of a tile, near the outer end of a wedge (its middle).
export function tagAt(g, k) {
  if (g.tiles) return [g.sc[0] + g.off[k][0] - g.sw / 2 + 6, g.sc[1] + g.off[k][1] - g.sh / 2 + 6];
  const a = (k * 2 * Math.PI) / g.n, c = Math.cos(a), sn = Math.sin(a);
  const far = Math.min(Math.abs(c) > 1e-6 ? (g.hw - 44) / Math.abs(c) : Infinity, Math.abs(sn) > 1e-6 ? (g.hh - 16) / Math.abs(sn) : Infinity);
  return [g.sc[0] + c * far, g.sc[1] - sn * far];
}

// Which sector (0..n-1) is at the point, or -1.
export function hitSector(g, x, y) {
  const k = cellAt(g, x, y);
  return k === null || !g.cells ? -1 : k;
}

// Where a canvas point is in the displayed frame (0..1) for the cell k.
export const framePoint = (g, k, x, y) => {
  if (k >= 0 && g.tiles) return [(g.sc[0] + (x - g.sc[0] - g.off[k][0]) / g.k - g.frame.x) / g.frame.w, (g.sc[1] + (y - g.sc[1] - g.off[k][1]) / g.k - g.frame.y) / g.frame.h];
  const o = k >= 0 ? g.off[k] : [0, 0];
  return [(x - o[0] - g.frame.x) / g.frame.w, (y - o[1] - g.frame.y) / g.frame.h];
};

// A new patch (zoom view) after zooming by `factor` (> 1: closer): about the
// point when it is over the centre square, otherwise about the patch centre.
export function zoomPatch(g, patch, dw, dh, x, y, factor) {
  const size = Math.min(PATCH_SIZE[1], Math.max(PATCH_SIZE[0], patch[2] / factor));
  if (cellAt(g, x, y) !== -1) return clampPatch(g, [patch[0], patch[1], size]);
  const [tx, ty] = framePoint(g, -1, x, y);
  const fw = g.ref / size, fh = (fw * dh) / dw;  // (about the cursor; clampPatch then keeps the view in the frame)
  return clampPatch(g, [Math.min(1, Math.max(0, tx - (x - g.sc[0]) / fw)), Math.min(1, Math.max(0, ty - (y - g.sc[1]) / fh)), size]);
}

// The scale of the view: device pixels of the screen for one pixel of the full-size frame (1: 100 %).
// fullWidth: columns of the full-size frame as displayed (turned); dpr: device pixels in a CSS pixel.
export const scaleOf = (g, size, fullWidth, dpr) => (g.ref * dpr) / (size * fullWidth);
// The patch that shows the frame at that scale, round the same place (as near as the frame and the limits allow).
export const patchAtScale = (g, patch, fullWidth, dpr, scale) => clampPatch(g, [patch[0], patch[1], clamp((g.ref * dpr) / (scale * fullWidth), ...PATCH_SIZE)]);

// The part of the displayed frame (u0, v0, u1, v1; 0..1) the zoom view shows in its middle cell, `margin` times
// wider (room to drag before a new part is needed), cut to the frame.
export function shownRect(g, margin = 1) {
  const hx = ((g.tiles ? g.tw / 2 : g.hw) * margin) / g.frame.w, hy = ((g.tiles ? g.th / 2 : g.hh) * margin) / g.frame.h;
  const cx = (g.sc[0] - g.frame.x) / g.frame.w, cy = (g.sc[1] - g.frame.y) / g.frame.h;
  return [clamp(cx - hx, 0, 1), clamp(cy - hy, 0, 1), clamp(cx + hx, 0, 1), clamp(cy + hy, 0, 1)];
}

// Whether the full-size pixels of a part of the frame are worth asking for. `need`: the part on the screen, as shares (u0, v0, u1,
// v1) of the source picture, whose columns and rows are `full`; `scale`: scaleOf. The server sends FINE_SIDE pixels a side
// (openscan.FINE_SIDE), cut out of the middle. Where more is shown the middle would stand there in coarser grain than the rim, so
// the reduced picture serves for all of it; from SHARP on, a middle at its full sharpness is worth that.
export const FINE_SIDE = 2048;
const SHARP = 0.75;
export const fineWorth = (need, full, scale) => scale >= SHARP || Math.max((need[2] - need[0]) * full[0], (need[3] - need[1]) * full[1]) <= FINE_SIDE + 1;

// A new patch after dragging the picture by (dx, dy) canvas pixels.
export const panPatch = (g, patch, dx, dy) => clampPatch(g, [Math.min(1, Math.max(0, patch[0] - dx / g.frame.w)), Math.min(1, Math.max(0, patch[1] - dy / g.frame.h)), patch[2]]);

// Texture coordinates of a displayed position (0..1) in the source picture.
export function sourceUv(rot, u, v) {
  switch (rot) {
    case 90: return [v, 1 - u];
    case 180: return [1 - u, 1 - v];
    case 270: return [1 - v, u];
    default: return [u, v];
  }
}
