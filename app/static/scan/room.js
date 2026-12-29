// The room left on the disk of the scans: said under the list of scans, in the top bar when it is little, and the window
// that lists the scans a newer one holds whole (app/scans/room.py) and removes the ticked ones. Nothing goes by itself.
const $ = (id) => document.getElementById(id);
const size = (b) => (b >= 1e10 ? `${Math.round(b / 1e9)} GB` : b >= 1e9 ? `${(b / 1e9).toFixed(1)} GB` : `${Math.max(1, Math.round(b / 1e6))} MB`);
const EVERY = 60;  // seconds between two looks while the scanner writes

let asked = 0, busy = null;
function show(room) {
  if (!room || room.free === undefined) return;
  $("room-line").textContent = `${size(room.free)} free on the disk ·`;
  const note = $("room-note"), text = room.low ? `${size(room.free)} left on the disk` : "";
  if (note.textContent !== text) note.textContent = text;
  note.hidden = !text;
}
async function look() {
  asked = Date.now();
  try { show(await fetch("/api/room").then((r) => r.json())); } catch { /* asked again later */ }
}
window.addEventListener("optiscan:snapshot", (e) => {
  const now = e.detail.busy;
  if ((busy && !now) || (now && Date.now() - asked > EVERY * 1000)) look();
  busy = now;
});
look();

const ask = $("room-ask"), list = $("room-ask-list"), remove = $("room-remove"), wrong = $("room-ask-error");
const ticked = () => [...list.querySelectorAll("input:checked")];
function count() {
  const some = ticked();
  remove.disabled = !some.length;
  remove.textContent = some.length ? `Remove ${some.length}` : "Remove";
}
async function open() {
  wrong.hidden = true;
  list.replaceChildren();
  count();
  $("room-ask-text").textContent = "Looking through the scans…";
  if (!ask.open) ask.showModal();
  $("room-keep").focus();
  let room;
  try { room = await fetch("/api/room?copies=1").then((r) => r.json()); } catch { room = {}; }
  show(room);
  const copies = room.copies || [];
  $("room-ask-text").textContent = copies.length
    ? "All frames of these scans are also in a newer scan of the same film, with the same corrections. Removing them is for good. On a Mac's disk the copies share much of their data, so less than the sizes said may come free."
    : "No scan here is only an earlier copy of another. To make room, delete a scan you no longer need (open it, then Export › Delete project) and empty the Trash, or move files elsewhere.";
  remove.hidden = !copies.length;
  for (const c of copies) {
    const row = document.createElement("label"), box = document.createElement("input"), text = document.createElement("span"), much = document.createElement("small");
    Object.assign(box, { type: "checkbox", checked: true, value: c.name, onchange: count });
    text.textContent = c.label;
    much.textContent = size(c.bytes);
    row.title = `${c.name}: its frames are also in ${c.in}`;
    row.append(box, text, much);
    list.append(row);
  }
  count();
}
for (const id of ["room-copies", "room-note"]) $(id).onclick = (e) => { e.preventDefault(); open(); };
$("room-keep").onclick = () => ask.close();
remove.onclick = async () => {
  const names = ticked().map((b) => b.value);
  remove.disabled = true;
  $("room-ask-text").textContent = "Comparing every line once more, then removing…";
  try {
    const r = await fetch("/api/room", { method: "POST", body: JSON.stringify({ names }) }), out = await r.json();
    if (!r.ok) throw new Error(out.error || r.status);
    const kept = names.length - out.removed.length;
    window.dispatchEvent(new Event("optiscan:scans"));
    await open();
    if (kept) { wrong.textContent = `${kept} kept: not the same as the newer scan after all, or in use.`; wrong.hidden = false; }
  } catch (e) {
    await open();
    wrong.textContent = e.message;
    wrong.hidden = false;
  }
};
