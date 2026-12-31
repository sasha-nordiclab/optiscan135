// What the person chose in the page (keys, panels, layout, the options of the scanner), kept by the server in
// editor.json of the scans folder. The page's own storage would not do: the application serves the page from another
// port at every start, and the browser keeps its storage per address. They come inside the page (#prefs, written there
// by server.Handler.page) and are not asked for here: with an `await` at the top of this module, which nearly every other
// imports, some WebKits may run an importer before the answer is there, and that window then stays dead (tests/page/test_page.py).
let data = {};
try {
  data = JSON.parse(document.getElementById("prefs").textContent) || {};
} catch (e) { /* a page without them: the defaults */ }

let queue = Promise.resolve(), refused = false;
const write = () => {
  const body = JSON.stringify(data);
  queue = queue.then(() => fetch("/api/prefs", { method: "PUT", body, keepalive: true })).then((r) => {
    if (r.ok || refused) return;
    refused = true;  // said once: every later change would be refused too
    const line = document.getElementById("message");
    if (line) line.textContent = "What you choose in the window is no longer kept: the scans folder did not take editor.json.";
  }).catch(() => {});
  return queue;
};

export const pref = (key, fallback) => (key in data ? data[key] : fallback);
export function setPref(key, value) {
  data[key] = value;
  return write();
}
export function resetPrefs() {
  data = {};
  return write();
}
