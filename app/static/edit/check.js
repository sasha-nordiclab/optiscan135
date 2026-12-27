// A check of the shader against the numpy reference (optiscan/picture/chain.py):
// canvas pixels are read back and compared with what the server computes for
// the same place of the frame and the same settings (/api/frame/<n>/pixel).
// Run from the console: await selfCheck(), or open the page as /?check.
import { cellAt, clean, framePoint, mirrored, sectorSettings, sourceUv } from "./ring.js";

const EDGE = 4;        // CSS pixels kept clear of the edges of a cell
const MODES = ["colour", "tone"];
const VIEWS = ["whole", "zoom"];

// A small seeded generator, so that a run can be repeated.
function mulberry32(seed) {
  return () => {
    seed = (seed + 0x6d2b79f5) | 0;
    let t = Math.imul(seed ^ (seed >>> 15), 1 | seed);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}

// A place on the canvas: a third of the points in the centre circle, the others
// over the wedges; null when it is too near an edge (the neighbours round it
// must be the same cell).
function pick(g, random, i) {
  const want = !g.cells ? -1 : i % (g.n + 1) - 1;  // the circle, then every wedge in turn
  for (let i = 0; i < 300; i++) {
    const x = g.sc[0] + (random() - 0.5) * 2 * g.hw, y = g.sc[1] + (random() - 0.5) * 2 * g.hh;
    if (cellAt(g, x, y) !== want) continue;
    let near = true;
    for (const [dx, dy] of [[1, 0], [-1, 0], [0, 1], [0, -1], [1, 1], [-1, -1], [1, -1], [-1, 1]]) if (cellAt(g, x + dx * EDGE, y + dy * EDGE) !== want) near = false;
    if (near) return [x, y];
  }
  return null;
}

const sizes = new Map();  // "frame/level" -> [w, h] of that level of the density
async function levelSize(n, level) {
  const key = `${n}/${level}`;
  if (!sizes.has(key)) {
    const r = await fetch(`/api/frame/${n}/density?level=${level}`);
    sizes.set(key, [+r.headers.get("X-Width"), +r.headers.get("X-Height")]);
    await r.arrayBuffer();
  }
  return sizes.get(key);
}

export async function selfCheck(count = 260) {
  const dbg = window.debug, state = dbg.state;
  const canvas = document.getElementById("gl");
  const saved = { layout: state.layout, mode: state.mode, view: state.view, lod: state.lod, cells: state.cells, hover: state.hover, plain: state.plain, range: state.range, preview: state.preview, settings: state.settings[state.frame] };
  // a state with ranges and curves set: the second set of combinations runs with it
  const saturated = clean({ ...saved.settings, saturation: 1.6 });
  const rich = clean({ ...saved.settings, ranges: { shadows: { cmy: [10, -5, 0], brightness: 8 }, mids: { cmy: [-6, 0, 12], brightness: 0 }, highs: { cmy: [0, 0, -10], brightness: -6 } },
    curves: { master: [[0, 0], [0.3, 0.2], [0.7, 0.85], [1, 1]], blue: [[0, 0.05], [0.5, 0.45], [0.8, 0.95], [1, 1]] } });
  const corner = (x, y) => clean({ ...saved.settings, patch: [x, y, 0.6] });  // dragged into a corner of the frame: clamped, and the wedges mirror
  const random = mulberry32(135);
  const details = [];
  let points = 0, worst = 0, off = 0;
  try {
    state.still = true;  // no fades between the states: a pixel is read right after the draw
    state.passing = null;
    dbg.setCells(true);
    const combos = [];  // mode x view x mip level, and the cells off in both views
    for (const mode of MODES) for (const view of VIEWS) for (const lod of [0, 1]) combos.push({ mode, view, lod, cells: true });
    for (const view of VIEWS) combos.push({ mode: "colour", view, lod: 0, cells: false });
    for (const mode of MODES) for (const [view, range] of [["whole", "shadows"], ["zoom", "highs"]]) combos.push({ mode, view, lod: 0, cells: true, range, rich: true });
    // the patch in the corners of the frame (the wedges reach past it and show it mirrored)
    for (const [mode, cells, at] of [["colour", true, [0, 0]], ["tone", true, [1, 1]], ["colour", true, [1, 0]], ["colour", false, [0, 1]]]) combos.push({ mode, view: "zoom", lod: 0, cells, at });
    // the tiles: both sets of sectors, the whole frame and the patch, and the patch in a corner
    for (const layout of ["tiles", "large"]) for (const mode of MODES) for (const view of VIEWS) combos.push({ mode, view, lod: 0, cells: true, layout });
    combos.push({ mode: "tone", view: "zoom", lod: 0, cells: true, layout: "large", at: [1, 0] }, { mode: "colour", view: "zoom", lod: 1, cells: true, layout: "tiles", range: "mids", rich: true });
    // Space: the plain look, from either view (it fits the whole frame, no cells)
    for (const view of VIEWS) combos.push({ mode: "colour", view, lod: 0, cells: true, plain: true });
    // saturated settings, so that colours outside sRGB are met and the gamut fit is exercised; and the sRGB proof
    for (const [mode, view, proof] of [["colour", "whole", false], ["tone", "zoom", false], ["colour", "zoom", true], ["colour", "whole", true]]) combos.push({ mode, view, lod: 0, cells: true, sat: true, proof });
    const each = Math.ceil(count / combos.length);
    for (const { mode, view, lod, cells, range = "all", rich: withRich = false, sat = false, proof = false, plain = false, at = null, layout = "ring" } of combos) {
      if (points >= count) break;
      state.settings[state.frame] = at ? corner(...at) : withRich ? rich : sat ? saturated : saved.settings;
      const space = dbg.space === "p3" ? (proof ? "p3proof" : "p3") : "srgb";
      state.range = range;
      state.preview = proof ? "proof" : "display";
      state.plain = plain;
      state.layout = layout;
      dbg.setCells(cells);
      dbg.setMode(mode);
      dbg.setView(view);
      dbg.setLod(lod);
      state.hover = -1;
      dbg.draw();
      const g = dbg.geom, cellsOn = g.cells, n = state.frame, dpr = canvas.width / canvas.clientWidth;
      const settings = state.settings[n];
      const [w, h] = await levelSize(n, lod);
      let done = 0, tries = 0;
      while (done < each && points < count && tries++ < 400) {
        const p = pick(g, random, done);
        if (!p) continue;
        const [x, y] = p;
        const px = (Math.round(x * dpr) + 0.5) / dpr, py = (Math.round(y * dpr) + 0.5) / dpr;
        const k = cellAt(g, px, py);  // -1: the centre (or cells off), the saved settings
        if (k === null) continue;
        const [ux0, uy0] = framePoint(g, k, px, py);
        const [tx, ty] = [mirrored(ux0), mirrored(uy0)];  // the wedges show the frame mirrored beyond its edges
        const s = k >= 0 && cellsOn ? sectorSettings(settings, state.scan.sectors[mode][k], state.step, range) : settings;
        if (tx < 0 || tx > 1 || ty < 0 || ty > 1) continue;  // the grey of the table
        const [u, v] = sourceUv(settings.rotation, tx, ty);
        const got = window.debugPixel(x, y);
        const url = `/api/frame/${n}/pixel?x=${u * w}&y=${v * h}&level=${lod}&settings=${encodeURIComponent(JSON.stringify(s))}&space=${space}`;
        const want = (await (await fetch(url)).json()).rgb;
        if (!want) continue;
        const diff = Math.max(...got.map((c, i) => Math.abs(c - want[i])));
        worst = Math.max(worst, diff);
        if (diff > 1) off++;
        points++; done++;
        details.push({ x: +x.toFixed(1), y: +y.toFixed(1), layout, mode, view, cells: cellsOn, plain, lod, range, rich: withRich, sat, proof, space, sector: k, got, want, diff });
      }
    }
  } finally {
    state.settings[state.frame] = saved.settings;
    state.plain = saved.plain;
    state.layout = saved.layout;
    state.range = saved.range;
    state.preview = saved.preview;
    dbg.setMode(saved.mode);
    dbg.setView(saved.view);
    dbg.setCells(saved.cells);
    dbg.setLod(saved.lod);
    state.hover = saved.hover;
    dbg.draw();
    state.still = false;
  }
  return { points, worst, off_by_more_than_1: off, details };
}
