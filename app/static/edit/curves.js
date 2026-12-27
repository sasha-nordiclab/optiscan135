// The curves editor: master, red, green, blue on a square canvas; the tables
// are the ones the renderer uses (ring.js curveTable), so what is drawn is applied.
import { CURVES, curveTable } from "./ring.js";

const SIZE = 240, PAD = 10, HIT = 9;
const COLOURS = { master: "#e6e6e6", red: "#e8645a", green: "#5ab86a", blue: "#5a8ae8" };
let host = null, which = "master", ctx = null;

const plot = SIZE - 2 * PAD;
const px = (x) => PAD + x * plot, py = (y) => PAD + (1 - y) * plot;
const fromPx = (x, y) => [Math.min(1, Math.max(0, (x - PAD) / plot)), Math.min(1, Math.max(0, 1 - (y - PAD) / plot))];

function line(c, points, colour, width) {
  const table = curveTable(points);
  c.beginPath();
  for (let i = 0; i < 256; i++) (i ? c.lineTo : c.moveTo).call(c, px(i / 255), py(table[i]));
  c.strokeStyle = colour;
  c.lineWidth = width;
  c.stroke();
}

export function drawCurves() {
  if (!host || !host.cur() || !ctx) return;
  const curves = host.cur().curves, c = ctx;
  c.setTransform(host.dpr, 0, 0, host.dpr, 0, 0);
  c.clearRect(0, 0, SIZE, SIZE);
  c.fillStyle = "#1c1c1c";
  c.fillRect(PAD, PAD, plot, plot);
  c.lineWidth = 1;
  c.strokeStyle = "#333";
  for (let i = 0; i <= 4; i++) {
    c.beginPath(); c.moveTo(px(i / 4), py(0)); c.lineTo(px(i / 4), py(1));
    c.moveTo(px(0), py(i / 4)); c.lineTo(px(1), py(i / 4)); c.stroke();
  }
  c.strokeStyle = "#555";
  c.beginPath(); c.moveTo(px(0), py(0)); c.lineTo(px(1), py(1)); c.stroke();
  for (const name of CURVES) if (name !== which) line(c, curves[name], COLOURS[name] + "55", 1);
  line(c, curves[which], COLOURS[which], 2);
  c.fillStyle = "#111";
  c.strokeStyle = COLOURS[which];
  for (const [x, y] of curves[which]) { c.beginPath(); c.arc(px(x), py(y), 4, 0, 2 * Math.PI); c.fill(); c.stroke(); }
}

// cb: { cur() -> the settings of the frame, changed() }
export function buildCurves(cb) {
  const canvas = document.getElementById("curve-canvas"), select = document.getElementById("curve-which");
  const dpr = Math.min(2, window.devicePixelRatio || 1);
  canvas.width = SIZE * dpr; canvas.height = SIZE * dpr;
  canvas.style.width = canvas.style.height = `${SIZE}px`;
  ctx = canvas.getContext("2d");
  host = { cur: cb.cur, dpr };
  select.onchange = () => { which = select.value; drawCurves(); };
  document.getElementById("reset-curve").onclick = () => { cb.cur().curves[which] = [[0, 0], [1, 1]]; cb.changed(true); };
  const points = () => cb.cur().curves[which];
  const nearest = (x, y) => points().findIndex(([a, b]) => Math.hypot(px(a) - x, py(b) - y) <= HIT);
  let drag = -1;
  canvas.addEventListener("pointerdown", (e) => {
    if (e.button !== 0) return;
    let i = nearest(e.offsetX, e.offsetY);
    if (i < 0) {  // empty space: a new point there, unless too near a neighbour in x
      const [x, y] = fromPx(e.offsetX, e.offsetY), pts = points();
      if (pts.length >= 12 || pts.some(([a]) => Math.abs(a - x) < 0.015)) return;
      pts.push([x, y]);
      pts.sort((a, b) => a[0] - b[0]);
      i = pts.findIndex(([a]) => a === x);
      cb.changed();
    }
    drag = i;
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", (e) => {
    if (drag < 0) { canvas.style.cursor = nearest(e.offsetX, e.offsetY) >= 0 ? "pointer" : "crosshair"; return; }
    const pts = points(), [x, y] = fromPx(e.offsetX, e.offsetY), last = pts.length - 1;
    const lo = drag === 0 ? 0 : pts[drag - 1][0] + 0.015, hi = drag === last ? 1 : pts[drag + 1][0] - 0.015;
    pts[drag] = [drag === 0 ? 0 : drag === last ? 1 : Math.min(hi, Math.max(lo, x)), y];
    cb.changed();
  });
  const up = () => { drag = -1; };
  canvas.addEventListener("pointerup", up);
  canvas.addEventListener("pointercancel", up);
  const remove = (e) => {
    e.preventDefault();
    const pts = points(), i = nearest(e.offsetX, e.offsetY);
    if (i > 0 && i < pts.length - 1) { pts.splice(i, 1); cb.changed(true); }
  };
  canvas.addEventListener("dblclick", remove);
  canvas.addEventListener("contextmenu", remove);
  drawCurves();
}
