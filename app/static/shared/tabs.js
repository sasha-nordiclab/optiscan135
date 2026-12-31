// The windows of the editor. "Scan": the scanner, the quality of the scan, the calibration; the pass is shown large
// and raw, the negative as the sensor read it. "Cut table": the same pass as a positive with the frame boxes, to set
// where the frames are cut and which way up they are. "Edit": the corrections of the frames. "Export": which frames
// go out, in which formats, into which folders (export.js). "Dust":
// a page of its own (dust.html) shown in place of the editor. It stays loaded and is told the frame at every switch; for
// another scan it is loaded anew. The first four are the same page: a class on #app says which parts show (style.css).
const $ = (id) => document.getElementById(id);
const tabs = $("tabs"), app = $("app"), dust = $("dust-tab"), strip = $("strip-img");
const KEPT = "optiscan-tab";
let now = "scan";

// The picture of the pass: large and raw in Scan, large and positive on the cut table. The other windows show none: it stays as it was.
const PICTURE = { scan: "/api/strip.jpg?size=table&look=raw", cut: "/api/strip.jpg?size=table" };
function stripPicture() {
  const src = strip.getAttribute("src") || "";
  if (!src.startsWith("/api/strip.jpg") || !PICTURE[now]) return;
  const v = /[?&](v=\d+)/.exec(src)?.[1];  // main.js: which scan, so that another scan is asked for anew
  const want = v ? `${PICTURE[now]}${PICTURE[now].includes("?") ? "&" : "?"}${v}` : PICTURE[now];
  if (src !== want) strip.src = want;
}
new MutationObserver(stripPicture).observe(strip, { attributes: true, attributeFilter: ["src"] });

function show(tab) {
  sessionStorage.setItem(KEPT, tab);
  if (window.optiscanStale === true && tab !== now && tab !== "cut") {  // the frames were cut again (cut.js): the other windows read them again, in place
    window.optiscanStale = null;
    const on = document.querySelector("#filmstrip .card.on");
    window.dispatchEvent(new CustomEvent("optiscan:opened", { detail: { frame: on ? +on.dataset.n || 1 : 1 } }));  // on the frame chosen there
  }
  now = tab;
  for (const b of tabs.querySelectorAll("[data-tab]")) { b.classList.toggle("on", b.dataset.tab === tab); b.setAttribute("aria-current", b.dataset.tab === tab ? "page" : "false"); }
  app.style.display = tab === "dust" ? "none" : "";
  for (const t of ["scan", "cut", "edit", "export"]) app.classList.toggle(`tab-${t}`, tab === t);
  dust.hidden = tab !== "dust";
  window.dispatchEvent(new CustomEvent("optiscan:tab", { detail: tab }));
  if (tab === "dust") {
    // The page develops the frame from the saved corrections: one not sent yet, or still on its way, is waited for.
    Promise.resolve(window.optiscanSave?.()).catch(() => {}).then(async () => {
      if (now !== "dust") return;  // another window was chosen meanwhile: nothing is developed for a hidden page
      const on = document.querySelector("#filmstrip .card.on");  // its data-n is the number of the frame in the scan; the text is the number on the film
      const stays = await dust.contentWindow?.dustShown?.(on ? parseInt(on.dataset.n, 10) || 1 : 1).catch(() => false);
      if (now !== "dust") return;
      if (stays) { dust.contentWindow.focus(); return; }
      dust.src = `dust.html?${Date.now()}#frame=${on ? parseInt(on.dataset.n, 10) || 1 : 1}`;
      dust.onload = () => { if (now === "dust") dust.contentWindow.focus(); };
    });
  } else {
    window.focus();
    stripPicture();
    window.dispatchEvent(new Event("resize"));  // the picture area was hidden: it is measured again
  }
}

for (const b of tabs.querySelectorAll("[data-tab]")) b.onclick = () => show(b.dataset.tab);
// A double click on a frame of the cut table opens it in the Edit window.
$("strip-box").addEventListener("dblclick", (e) => { if (now === "cut" && e.target.closest(".win")) show("edit"); });

// Turning on the cut table: the buttons of the Edit window do the work, for the frame chosen there. Frames are put
// upright by the server when a scan opens (Settings, Turn frames upright).
for (const [turn, does] of [["turn-left", "rot-left"], ["turn-right", "rot-right"]]) $(turn).onclick = () => { $(does).click(); window.optiscanSave?.(); };  // saved at once: the large picture is made from what is saved
show(["scan", "cut", "edit", "export"].includes(sessionStorage.getItem(KEPT)) ? sessionStorage.getItem(KEPT) : "scan");
