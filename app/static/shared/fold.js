// The sections of the left column fold: a click on a heading shuts or opens its section. Kept with the other choices ("folds":
// a section by its id, true for shut). One nobody has touched is as the page has it: shut with `data-shut`, else open.
import { pref, setPref } from "./prefs.js";

// up to 0.3.6 the shut ones were kept as a list, "folded"
let folds = { ...Object.fromEntries(pref("folded", []).map((id) => [id, true])), ...pref("folds", {}) };
document.querySelectorAll("#controls > section").forEach((section, i) => {
  const head = section.querySelector(":scope > h2");
  if (!head) return;
  head.title = "Fold or unfold this section";
  const id = section.id || `section-${i}`;
  section.classList.toggle("shut", folds[id] ?? "shut" in section.dataset);
  head.addEventListener("click", () => {
    const shut = section.classList.toggle("shut");
    folds = { ...folds, [id]: shut };
    setPref("folds", folds);
    window.dispatchEvent(new CustomEvent("optiscan:fold", { detail: { id, shut } }));
    window.dispatchEvent(new Event("resize"));  // what is drawn inside (the curve) measures itself again
  });
});
