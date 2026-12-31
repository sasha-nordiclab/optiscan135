// The card "Opening the scan" in the middle of the window: a scan opened for the first time takes some ten seconds, and the line at
// the top (#busy) was overlooked. It stands there from the press of Open, over the loading of the page anew (sessionStorage), until
// the first frame is on the screen. main.js says how far it is.
const KEY = "optiscan-opening";
const card = document.getElementById("opening"), part = (what) => card.querySelector(what);

function show(name) {
  part(".which").textContent = name;
  card.hidden = false;
}
// The person opens another scan, `name` in the words of the list.
export function openingAsked(name = "") {
  sessionStorage.setItem(KEY, name);
  card.classList.add("asked");
  say(null);
  show(name);
}
// What the server says while it reads the scan: {stage, done, total}.
export function say(p) {
  const bar = part("progress"), frame = /^preview of frame (\d+)/.exec(p?.stage || "");
  if (p?.total) { bar.max = p.total; bar.value = p.done; } else bar.removeAttribute("value");
  part(".what").textContent = frame ? `Developing frame ${frame[1]} of ${p.total - 1}` : p?.stage === "statistics" ? "Measuring the colours of the film" : p?.stage === "the strip" ? "Drawing the strip" : "Reading the scan";
  part(".note").textContent = frame || p?.stage === "statistics" ? "Only the first opening of a scan takes this long" : "";
}
export function openingAt(p) { say(p); if (card.hidden) show(sessionStorage.getItem(KEY) || ""); }
export function openingOver() {
  sessionStorage.removeItem(KEY);
  card.classList.remove("asked");
  card.hidden = true;
}
if (sessionStorage.getItem(KEY) !== null) openingAsked(sessionStorage.getItem(KEY));  // the page loads for it
