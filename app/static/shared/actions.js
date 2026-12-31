// The journal of actions (Settings, General; off until switched on): the names of the controls pressed, chosen and rested
// on, the keys and the windows, for app/system/actions.py, which keeps them in a file on this computer. Nothing is sent anywhere.
// What is typed, the names of scans and folders and the pictures are never taken. A plain script ahead of the modules, in
// the editor and in the Dust window inside it; window.optiscanJournal of the editor says whether it is on.
(() => {
  const HINT = 1500;  // ms the pointer rests on a control before it counts as looking for help (the hint shows after 1000)
  const inFrame = window !== window.parent, top = window.parent;
  if (!inFrame) {
    let kept = {};
    try { kept = JSON.parse(document.getElementById("prefs").textContent) || {}; } catch (e) { /* without them: off */ }
    window.optiscanJournal ??= kept.journal === true;
  }
  // The choices the page itself comes with: an option added later may be the name of a scan, and is told by its place.
  const known = new Set([...document.querySelectorAll("option[value]")].map((o) => o.value));
  let waiting = [];
  const send = () => {
    if (!waiting.length) return;
    const body = JSON.stringify({ events: waiting.splice(0, 200) });
    fetch("/api/journal", { method: "POST", body, keepalive: true }).catch(() => {});
  };
  const tell = (kind, more = {}) => { if (top.optiscanJournal === true) waiting.push({ kind, at: Date.now(), ...(inFrame && { page: "dust" }), ...more }); };
  setInterval(send, 1000);
  window.addEventListener("pagehide", send);

  const CONTROL = "button, a, select, input, textarea, label, summary, canvas, img, [role=button], [data-n], [data-tab], [data-act], [data-v], [id]";
  // {what}: "#id", or the tag with its data and the nearest thing that has an id
  function name(target) {
    const el = target.closest(CONTROL);
    if (!el) return { what: target.tagName.toLowerCase() };
    if (el.id) return { what: `#${el.id}` };
    const data = ["n", "tab", "act", "v"].filter((k) => el.dataset[k]).map((k) => `[${k}=${el.dataset[k]}]`).join("");
    const home = el.parentElement?.closest("[id]");
    return { what: `${home ? `#${home.id} ` : ""}${el.tagName.toLowerCase()}${data}` };
  }
  const own = (e) => !(e.target instanceof Element) || e.target.closest("[data-journal=no]");
  // A disabled control takes no pointer events: it is looked for by its place, as tips.js does.
  const disabledAt = (e) => [...e.target.querySelectorAll(":disabled")].find((el) => {
    const r = el.getBoundingClientRect();
    return e.clientX >= r.left && e.clientX < r.right && e.clientY >= r.top && e.clientY < r.bottom && getComputedStyle(el).visibility !== "hidden";
  }) || e.target.closest(":disabled");

  let down = null;
  window.addEventListener("pointerdown", (e) => {
    down = [e.clientX, e.clientY];
    const off = top.optiscanJournal === true && !own(e) && disabledAt(e);
    if (off) tell("press-disabled", name(off));
  }, true);
  window.addEventListener("pointerup", (e) => {
    const from = down;
    down = null;
    if (!from || own(e)) return;
    const px = Math.round(Math.hypot(e.clientX - from[0], e.clientY - from[1]));
    if (px > 6 && !e.target.closest("input, select, textarea")) tell("drag", { ...name(e.target), px });
  }, true);
  window.addEventListener("click", (e) => { if (!own(e) && !e.target.closest("select")) tell("press", name(e.target)); }, true);
  window.addEventListener("change", (e) => {
    if (own(e)) return;
    const el = e.target;
    let value;
    if (el.matches("select")) value = known.has(el.value) ? el.value : `option ${el.selectedIndex + 1}`;
    else if (el.matches("input[type=checkbox], input[type=radio]")) value = el.checked;
    else if (el.matches("input[type=range], input[type=number]")) value = Number(el.value);
    tell("choose", { ...name(el), ...(value !== undefined && { value }) });
  }, true);
  window.addEventListener("keydown", (e) => {
    const typing = e.target instanceof Element && e.target.closest("input:not([type=checkbox]):not([type=range]), textarea");
    if (own(e) || e.repeat || (typing && !e.metaKey && !e.ctrlKey) || ["Shift", "Meta", "Control", "Alt"].includes(e.key)) return;
    tell("key", { key: `${e.metaKey ? "Cmd+" : ""}${e.ctrlKey ? "Ctrl+" : ""}${e.altKey ? "Alt+" : ""}${e.shiftKey ? "Shift+" : ""}${e.code}` });
  }, true);
  let resting = 0, over = null;
  window.addEventListener("pointermove", (e) => {
    clearTimeout(resting);
    if (top.optiscanJournal !== true || own(e)) return;
    const el = disabledAt(e) || e.target.closest("[title], [data-tip]");
    if (el && el !== over && !e.buttons) resting = setTimeout(() => { over = el; tell("hint", name(el)); }, HINT);
    if (!el) over = null;
  }, true);
  window.addEventListener("optiscan:tab", (e) => tell("tab", { to: e.detail }));
  document.addEventListener("visibilitychange", () => { if (!inFrame) tell(document.hidden ? "away" : "back"); send(); });
  document.addEventListener("DOMContentLoaded", () => {
    for (const d of document.querySelectorAll("dialog")) {
      new MutationObserver(() => tell(d.open ? "window" : "window-closed", { what: `#${d.id}` })).observe(d, { attributes: true, attributeFilter: ["open"] });
    }
  });
})();
