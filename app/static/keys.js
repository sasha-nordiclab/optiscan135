// The keys that work in every window, so that the whole program can be run from the keyboard or from a pad of keys and knobs
// that sends keys (docs/keypad.md): the windows, the frame, the picture, the scanner's Export and the dust repair. The
// scanner's own are in scanner.js, those of the corrections in main.js. Their first keys are held with Alt (Option), which
// types nothing here; each can be moved in Settings, Keys. The Dust window is a page of its own: it passes its keys on
// (window.optiscanKey, settings.js) and is told what to do by dustStep, dustView and dustPress of dust.html.
import { action } from "./settings.js";

const $ = (id) => document.getElementById(id);
const tabs = () => [...document.querySelectorAll("#tabs button[data-tab]")];
const now = () => tabs().findIndex((b) => b.classList.contains("on"));
const tab = () => tabs()[now()]?.dataset.tab;
const dust = () => $("dust-tab").contentWindow;
const all = { everywhere: true };
const held = { everywhere: true, repeat: true };

const WINDOWS = [["scan", "Scan"], ["cut", "Cut"], ["edit", "Edit"], ["dust", "Dust"], ["export", "Export"]];
WINDOWS.forEach(([id, name], i) => action(`tab-${id}`, `${name} window`, `Alt+Digit${i + 1}`, () => document.querySelector(`#tabs [data-tab="${id}"]`)?.click(), { ...all, group: "Windows" }));
const turn = (by) => () => { const list = tabs(); list[(now() + by + list.length) % list.length]?.click(); };
action("tab-next", "Next window", "Alt+PageDown", turn(1), { ...all, group: "Windows" });
action("tab-prev", "Window before", "Alt+PageUp", turn(-1), { ...all, group: "Windows" });

// The frame: each window goes through its own.
const frame = (by) => () => {
  if (tab() === "dust") dust()?.dustStep?.(by);
  else if (tab() === "export") window.optiscanExportStep?.(by);
  else window.optiscanStep?.(by);
};
action("frame-next", "Next frame", "ArrowRight", frame(1), { ...held, group: "Frame" });
action("frame-prev", "Previous frame", "ArrowLeft", frame(-1), { ...held, group: "Frame" });
action("frame-tick", "Tick the frame: to be scanned (Scan), to be exported (Export)", "Alt+KeyX", () => {
  if (tab() === "export") window.optiscanExportTick?.();
  else if (tab() === "scan") document.querySelector("#sc-frame-list .frame-row.shown .on:not(:disabled)")?.click();
}, { ...all, group: "Frame" });

// The large picture of the window shown: scanview.js, cutview.js and main.js listen.
const view = (what) => () => { if (tab() === "dust") dust()?.dustView?.(what); else window.dispatchEvent(new CustomEvent("optiscan:view", { detail: what })); };
for (const [what, name, key] of [["left", "Picture: look further left", "Alt+ArrowLeft"], ["right", "Picture: look further right", "Alt+ArrowRight"], ["up", "Picture: look further up", "Alt+ArrowUp"],
  ["down", "Picture: look further down", "Alt+ArrowDown"], ["in", "Picture: closer", "Alt+Equal"], ["out", "Picture: further away", "Alt+Minus"]]) action(`view-${what}`, name, key, view(what), { ...held, group: "Picture" });
action("view-whole", "Picture: all of it", "Alt+Digit0", view("whole"), { ...all, group: "Picture" });
action("view-full", "Picture: 100 %", "Alt+KeyZ", view("full"), { ...all, group: "Picture" });

action("export-ticked", "Export the ticked frames", "", () => { if (tab() === "export") $("ex-go").click(); else document.querySelector('#tabs [data-tab="export"]')?.click(); }, { ...all, group: "Export" });
action("dust-repair", "Dust: repair this frame", "", () => { if (tab() === "dust") dust()?.dustPress?.("repair"); }, { ...all, group: "Dust" });
