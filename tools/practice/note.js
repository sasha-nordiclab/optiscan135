// The practice run's own part of the page (tools/practice/practice.py): the Note button, for the person's remarks with the
// time and the tab they were made in, and the errors of the page. The actions are told by app/static/shared/actions.js.
(() => {
  const tell = (kind, more) => fetch("/practice/note", { method: "POST", body: JSON.stringify({ kind, ...more }), keepalive: true }).catch(() => {});
  window.addEventListener("error", (e) => { if (e.message) tell("page-error", { text: `${e.message} (${e.filename}:${e.lineno})` }); });
  window.addEventListener("unhandledrejection", (e) => tell("page-error", { text: String((e.reason && (e.reason.stack || e.reason.message)) || e.reason) }));
  if (window !== window.parent) return;
  const box = document.createElement("div");
  box.dataset.journal = "no";
  box.style.cssText = "position:fixed;right:10px;bottom:10px;z-index:60;display:flex;gap:6px;align-items:end";
  box.innerHTML = '<textarea rows="3" cols="34" hidden placeholder="What is wrong or unclear here? Cmd+Enter keeps it"></textarea><button type="button">Note</button>';
  const text = box.querySelector("textarea"), button = box.querySelector("button");
  const keep = () => {
    if (text.value.trim()) tell("note", { text: text.value.trim(), tab: document.querySelector("#tabs button.on")?.dataset.tab });
    text.value = "";
    text.hidden = true;
    button.textContent = "Note";
  };
  button.onclick = () => { if (!text.hidden) return keep(); text.hidden = false; button.textContent = "Keep"; text.focus(); };
  text.addEventListener("keydown", (e) => {
    e.stopPropagation();
    if (e.key === "Enter" && (e.metaKey || e.ctrlKey)) keep();
    if (e.key === "Escape") { text.value = ""; keep(); }
  });
  document.body.append(box);
})();
