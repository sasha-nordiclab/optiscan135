// The histogram of the Edit tab: red, green and blue of the picture as it is shown (after every correction), and
// how much of each stands at the ends of the scale.
const COLOURS = ["#e8645a", "#5ab86a", "#5a8ae8"], NAMES = ["R", "G", "B"];
const CLIPPED = 0.002;  // the share of a colour at an end of the scale from which the note names it

// counts: three arrays of 256 from RGBA pixels, every `step`-th pixel.
export function count(pixels, step = 1) {
  const bins = [new Uint32Array(256), new Uint32Array(256), new Uint32Array(256)];
  for (let i = 0; i < pixels.length; i += 4 * step) {
    bins[0][pixels[i]]++; bins[1][pixels[i + 1]]++; bins[2][pixels[i + 2]]++;
  }
  return bins;
}

// The share of each colour at 0 and at 255.
export function ends(bins) {
  return bins.map((b) => {
    let n = 0;
    for (const v of b) n += v;
    return n ? [b[0] / n, b[255] / n] : [0, 0];
  });
}

export function noteOf(bins) {
  const e = ends(bins), part = (k, word) => {
    const hit = e.map((v, c) => (v[k] >= CLIPPED ? `${NAMES[c]} ${(v[k] * 100).toFixed(v[k] < 0.1 ? 1 : 0)} %` : "")).filter(Boolean);
    return hit.length ? `${word} ${hit.join(" ")}` : "";
  };
  return [part(0, "At black:"), part(1, "At white:")].filter(Boolean).join(" · ");
}

export function paint(canvas, bins) {
  const dpr = Math.min(2, window.devicePixelRatio || 1), w = Math.round(canvas.clientWidth * dpr), h = Math.round(canvas.clientHeight * dpr);
  if (!w || !h) return;
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h; }
  const c = canvas.getContext("2d");
  c.globalCompositeOperation = "source-over";
  c.fillStyle = "#161616";
  c.fillRect(0, 0, w, h);
  // the ends of the scale are left out of the height: a clipped colour would flatten everything else
  let top = 1;
  for (const b of bins) for (let i = 1; i < 255; i++) top = Math.max(top, b[i]);
  c.globalCompositeOperation = "lighter";
  bins.forEach((b, k) => {
    c.beginPath();
    c.moveTo(0, h);
    for (let i = 0; i < 256; i++) c.lineTo((i + 0.5) / 256 * w, h - Math.min(1, Math.sqrt(b[i] / top)) * (h - 2));
    c.lineTo(w, h);
    c.closePath();
    c.fillStyle = COLOURS[k];
    c.globalAlpha = 0.75;
    c.fill();
  });
  c.globalAlpha = 1;
  c.globalCompositeOperation = "source-over";
}
