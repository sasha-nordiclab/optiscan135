// What the large views of the Scan tab (scanview.js) and the Cut table (cutview.js) share: the buttons of the size (Width, Whole, 25 to 200 %), the size shown, the Loupe switch, and the loupe's place.
import { pref, setPref } from "./prefs.js";

export const within = (v, lo, hi) => Math.min(hi, Math.max(lo, v));
export const LOUPE = 300, MAGS = [1, 2, 4];  // the loupe's side in pixels of the screen; the sizes Alt and the wheel step through

// The buttons of the size. `what` names what is shown ("pass", "frame"), `unit` one pixel's worth of it for the hints.
export function zoomButtons(id, what, unit, keys = true) {
  return `<span class="seg" id="${id}"><button data-v="width" title="The width of the ${what} across the view; scroll along it${keys ? " (0 or F)" : ""}">Width</button>` +
    `<button data-v="whole" title="The whole ${what} in the view">Whole</button>` +
    '<button data-v="0.25" title="A quarter of full size">25 %</button>' +
    '<button data-v="0.5" title="Half of full size">50 %</button>' +
    `<button data-v="1" title="Full size: ${unit}. Drag the picture, scroll, or use the small window to move">100 %</button>` +
    '<button data-v="2" title="Twice full size: every pixel as a square of 2 × 2">200 %</button></span>';
}
export const percentText = (pct) => `${pct < 10 ? pct.toFixed(1) : Math.round(pct)} %`;

// Marks the button of the size shown; a size the whole picture is already larger than (`least`, in times full size) cannot be chosen.
export function markZoomButtons(buttons, mode, pct, least) {
  for (const b of buttons) {
    const v = b.dataset.v, size = +v;
    b.classList.toggle("on", size ? typeof mode === "number" && Math.abs(pct - 100 * size) < 0.5 : mode === v);
    b.disabled = !!size && size <= least;
  }
}

// The Loupe switch: its state is kept under `key`; `change(on)` is called when it is set or pressed.
export function loupeSwitch(button, key, change) {
  let on = pref(key, true) !== false;
  const set = (v) => { on = v; button.classList.toggle("on", on); change(on); };
  button.onclick = () => { set(!on); setPref(key, on); };
  set(on);
  return { get on() { return on; }, set };
}

// Where the loupe window lies by the pointer (x, y) in a view of rect.width by rect.height: on the side where there is room,
// and never over the bar of buttons along the top (BAR pixels).
export const BAR = 40;
export function loupeSpot(x, y, rect) {
  let lx = x + 22, ly = y + 22;
  if (lx + LOUPE > rect.width - 4) lx = x - 22 - LOUPE;
  if (ly + LOUPE > rect.height - 4) ly = y - 22 - LOUPE;
  return [Math.round(within(lx, 4, Math.max(4, rect.width - LOUPE - 6))), Math.round(within(ly, BAR, Math.max(BAR, rect.height - LOUPE - 6)))];
}

// Alt and the wheel: the loupe a step closer (wheel up) or back, stopping at the ends of MAGS, at most one step in 220 ms
// (one swipe of a trackpad sends many events). `step(e, mag)` returns the new size, or null when this event does not step.
export function loupeStepper() {
  let at = 0;
  return (e, mag) => {
    const d = e.deltaY || e.deltaX, t = performance.now();
    if (!d || t - at < 220) return null;
    at = t;
    return MAGS[within(MAGS.indexOf(mag) + (d < 0 ? 1 : -1), 0, MAGS.length - 1)];
  };
}
