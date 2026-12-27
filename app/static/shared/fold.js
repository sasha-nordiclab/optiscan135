// The sections of the left column fold: a click on a heading shuts or opens its section. Kept with the other choices.
import { pref, setPref } from "./prefs.js";

let shut = pref("folded", []);
document.querySelectorAll("#controls > section").forEach((section, i) => {
  const head = section.querySelector("h2");
  if (!head) return;
  head.title = "Fold or unfold this section";
  const id = section.id || `section-${i}`;
  section.classList.toggle("shut", shut.includes(id));
  head.addEventListener("click", () => {
    const now = section.classList.toggle("shut");
    shut = shut.filter((x) => x !== id).concat(now ? [id] : []);
    setPref("folded", shut);
    window.dispatchEvent(new Event("resize"));  // what is drawn inside (the curve) measures itself again
  });
});
