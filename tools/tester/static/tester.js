// The scanner tester's page: asks the server for the state and draws the checklist and the step in hand.
const $ = (id) => document.getElementById(id);
let state = null, shown = null, drawn = "", seen = null, problem = "", asking = false, stopped = false;

function el(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(props)) {
    if (key === "class") node.className = value;
    else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
    else if (key in node) node[key] = value;
    else node.setAttribute(key, value);
  }
  node.append(...children.filter((c) => c !== null && c !== undefined));
  return node;
}
const button = (text, act, main = false) => el("button", { type: "button", class: main ? "main" : "", onclick: act }, text);
const size = (bytes) => bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`;
const result = (id) => state.results[id] || {};
const sentence = (text) => text ? `${text[0].toUpperCase()}${text.slice(1).replace(/\.$/, "")}.` : "";
const windows = () => state.system === "windows";
const settled = (id) => ["done", "skipped"].includes(result(id).status);

async function ask(path, body) {
  const response = await fetch(`/api/${path}`, body === undefined ? {} :
    { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
  const value = await response.json();
  if (!response.ok) throw new Error(value.error || "The tester did not answer.");
  return value;
}

async function act(path, body = {}, then = null) {
  if (asking) return;
  asking = true;
  problem = "";
  try {
    state = await ask(path, body);
    if (then) then();
  } catch (e) { problem = e.message; }
  asking = false;
  draw(true);
}

const nextOpen = () => (state.steps.find((s) => !settled(s.id)) || state.steps.at(-1)).id;
const goNext = () => { shown = nextOpen(); };
function show(id) { shown = id; problem = ""; draw(true); $("card").focus?.(); }

async function look() {
  problem = "";
  try { seen = await ask("look"); } catch (e) { problem = e.message; }
  draw(true);
}

function list() {
  $("model").textContent = state.scanner ? state.scanner.name : "No scanner yet";
  if ($("promise")) $("promise").textContent = state.own ? "In this test OptiScan's own driver sends commands to the scanner, each one when you press its button. Nothing goes over the internet."
    : "The tester sends nothing to the scanner and nothing over the internet.";
  $("steps").replaceChildren(...state.steps.map((s, i) => {
    const status = result(s.id).status || "open";
    const mark = status === "done" ? "✓" : status === "skipped" ? "–" : ["empty", "check", "unread"].includes(status) ? "!" : i + 1;
    const said = { done: "done", skipped: "skipped", empty: "nothing recorded", check: "needs an answer", unread: "not read yet", open: "not done", part: "begun" }[status];
    const b = el("button", { type: "button", class: status, disabled: !!state.busy || (!state.scanner && i > 0) || (!state.program && i > 1), onclick: () => show(s.id) },
      el("span", { class: "mark", "aria-hidden": "true" }, String(mark)), el("span", {}, s.title));
    b.setAttribute("aria-label", `${s.title}, ${said}`);
    if (s.id === shown) b.setAttribute("aria-current", "step");
    return el("li", {}, b);
  }));
}

const todo = (step) => step.todo.length ? el("ol", { class: "todo" }, ...step.todo.map((t) => el("li", {}, t))) : null;

function modelTable() {
  const text = (m) => m.names.length ? `${m.name} (${m.names.map((n) => n.split(" ").at(-1)).join(", ")})` : m.name;
  return el("details", { id: "models" }, el("summary", {}, "Which scanners can be tested, and what is known of them"),
    el("table", {}, el("tbody", {}, ...seen.models.map((m) => el("tr", {}, el("td", {}, el("b", {}, text(m)), m.wanted ? el("span", { class: "tag" }, "Most wanted") : null,
      el("br"), el("small", { class: "dim" }, m.known)), el("td", {}, m.level, el("br"), el("small", { class: "dim" }, m.chip || "chip not known")))))));
}

// What an earlier tester left in its own folder: copies of scanning programs, removed only when the person says so.
function leftovers() {
  if (!state.leftovers.length || state.busy) return null;
  const names = state.leftovers.map((c) => `${c.name} (${size(c.bytes)})`).join(", ");
  const fast = state.leftovers.some((c) => c.kind === "SilverFast");
  return el("div", { class: "notice" }, el("p", {}, el("b", {}, "An earlier run of the tester left a copy of a scanning program: "), names, "."),
    el("p", {}, `It is in ${state.copies} and is not needed any more.${fast ? " Do not open the copy of SilverFast: it may upset the licence of your SilverFast." : ""} Removing it deletes only this copy. Your installed program, its settings and its licence are not touched.`),
    el("div", { class: "row" }, button("Remove the copy", () => act("leftovers"), true)));
}

function scannerStep() {
  if (!seen) return [el("p", {}, problem ? "The tester could not look for the scanner." : "Looking for the scanner…"), problem ? el("div", { class: "row" }, button("Look again", look, true)) : null];
  const again = el("div", { class: "row" }, button("Look again", look, !seen.devices.length));
  if (!seen.devices.length) return [el("p", {}, "No scanner this tester knows is connected. Connect its USB cable, switch it on and look again."), again, modelTable()];
  return [el("div", { class: "choices" }, ...seen.devices.map((d) => el("button", { type: "button", class: "choice", disabled: d.paper, onclick: () => act("scanner", { product: d.product }, goNext).then(look) },
    el("span", {}, el("b", {}, d.name), d.wanted ? el("span", { class: "tag" }, "Most wanted") : null, el("br"), el("small", {}, d.paper ? "A paper scanner: this test is for film scanners" : d.known)),
    el("small", {}, `${d.vendor.toString(16).padStart(4, "0")}:${d.product.toString(16).padStart(4, "0")}`)))), again, modelTable()];
}

function recorderStep(step) {
  if (state.ready) return [el("p", {}, "USBPcap is installed."), el("p", { class: "dim" }, "USBPcap listens to every device on the scanner's USB controller, which can include a keyboard. The tester keeps only what the scanner sent and received and deletes the rest before anything is packed."),
    el("div", { class: "row" }, button("Go on", () => act("recorder", {}, goNext), true))];
  return [todo(step), el("div", { class: "row" }, button("Open the download page", () => act("recorder"), true))];
}

function checksStep() {
  if (!state.program) return [el("p", {}, "Choose the scanning program first.")];
  const box = (c) => el("label", {}, el("input", { type: "checkbox", class: "check-box", value: c.id, checked: c.on }),
    el("span", {}, c.title, c.usual ? el("span", { class: "tag" }, "Needed") : null, el("br"), el("small", { class: "dim" }, c.why)));
  const label = el("input", { type: "text", id: "label", value: state.label, maxLength: 100, placeholder: state.names[0] || state.scanner.name });
  if (state.names.length) label.setAttribute("list", "names");
  return [el("label", { class: "name" }, "Name written on the scanner", label), el("datalist", { id: "names" }, ...state.names.map((n) => el("option", { value: n }))),
    state.names.length ? el("p", { class: "dim" }, `${state.names.length > 2 ? `${state.names.slice(0, -1).join(", ")} and ${state.names.at(-1)}` : state.names.join(" and ")} look the same over USB, so please write which one you have.`) : null,
    el("div", { class: "checks" }, ...state.checks.map(box)),
    el("div", { class: "row" }, button("Save and go on", () => act("checks", { checks: [...document.querySelectorAll(".check-box:checked")].map((c) => c.value), label: $("label").value }, goNext), true))];
}

function programStep() {
  if (!seen) return [el("p", {}, problem ? "The tester could not look for scanning programs." : "Looking for scanning programs…"), problem ? el("div", { class: "row" }, button("Look again", look, true)) : null];
  const again = button("Look again", look, !seen.programs.length);
  const noSilverFast = el("p", { class: "dim" }, "SilverFast cannot be used for the test, because the test may upset its licence. Please do not open it during the test.");
  if (!seen.programs.length && state.windowsOnly) return [el("p", {}, `No program for the ${state.scanner.name} runs on a Mac of today, so there is nothing to record here. Please run the tester for Windows on the computer you scan with.`), el("div", { class: "row" }, again)];
  if (!seen.programs.length) return [el("p", {}, "No QuickScan Plus or VueScan was found. Install the one you use with this scanner, check that it scans, and look again."), noSilverFast, el("div", { class: "row" }, again)];
  return [el("p", {}, windows() ? "Choose the one you normally scan with." : "Choose the one you normally scan with. For each recording the tester makes a copy of it, records the copy and deletes it when the recording has ended. The installed program itself is not changed, but the copy may share its settings and licence."),
    el("div", { class: "choices" }, ...seen.programs.map((p) => el("button", { type: "button", class: "choice", onclick: () => act("program", { path: p.path }, goNext) },
      el("span", {}, el("b", {}, p.name), p.kind === "OptiScan driver" ? el("span", { class: "tag" }, "New") : null,
        p.kind === "OptiScan driver" ? el("small", {}, el("br"), "Nothing is recorded: the commands of our own driver are sent to the scanner one at a time, each when you press its button. Some of them have not run on a scanner of this model yet, so please stay beside it.") : null),
      el("small", {}, p.version)))), noSilverFast, el("div", { class: "row" }, again)];
}

function cycleStep(step) {
  if (state.busy === "cycle") {
    const stop = el("div", { class: "row" }, button("Cancel", () => act("stop")));
    if (state.phase === "wait") return [el("div", { class: "live" }, el("b", {}, "The scanner is off. Wait."), el("b", { class: "count", id: "left" }, String(state.left))), stop];
    const on = state.phase === "on";
    return [el("div", { class: "live" }, el("b", {}, on ? "Switch the scanner on now" : "Switch the scanner off now"),
      on ? state.slot : "The tester notices by itself when it is off."), stop];
  }
  const done = result(step.id).status === "done";
  return [done ? el("p", {}, "The scanner has started afresh. Go on with the next step.") : todo(step),
    el("div", { class: "row" }, done ? button("Next step", () => show(nextOpen()), true) : button("Start", () => act("cycle"), true),
      done ? button("Do it again", () => act("cycle")) : button("Skip", () => act("skip", { step: step.id }, goNext)))];
}

function measures(m) {
  const rows = [["Commands", m.commands.toLocaleString("en")], ["Image data", size(m.image_bytes)], ["Button signals", m.signals],
    ["USB errors", m.errors], ["Length", `${Math.floor(m.seconds / 60)} min ${Math.round(m.seconds % 60)} s`]];
  return el("table", {}, el("tbody", {}, ...rows.map(([a, b]) => el("tr", {}, el("td", {}, a), el("td", {}, String(b))))));
}

function recordStep(step) {
  if (state.busy === "prepare") return [el("div", { class: "live" }, el("b", {}, windows() ? "Starting the recorder…" : "Getting the program ready…"),
    windows() ? "Answer Yes when Windows asks whether the tester may make changes." : "This takes up to a minute the first time.")];
  if (state.busy === "record") return [el("div", { class: "live" }, el("b", {}, "Recording"), el("span", { id: "recorded" }, `${size(state.recorded)} so far`)), todo(step),
    el("p", { class: "dim" }, windows() ? "If the scanner grinds or knocks, switch it off." : "If the scanner grinds or knocks, switch it off. If the program hangs, end the recording here."),
    el("div", { class: "row" }, button(windows() ? "Finish the recording" : "End the recording", () => act("stop"), windows()))];
  if (state.busy === "read") return [el("div", { class: "live" }, el("b", {}, "Checking the recording…"))];
  const r = result(step.id), start = (text, main) => button(text, () => act("record", { step: step.id }), main);
  const skip = button("Skip", () => act("skip", { step: step.id }, goNext));
  if (r.status === "unread") return [el("p", {}, "The recording has been made but could not be read yet, most likely because the disk is too full. Nothing is lost. Leave the tester open, free some disk space and read it again."),
    el("div", { class: "row" }, button("Read the recording again", () => act("reread", { step: step.id }), true), start("Record again", false), skip)];
  if (r.status === "empty") return [el("p", {}, step.needs_image ? windows() ? "No scan was recorded. The recording may have been finished before the scan." : "No scan was recorded. The program may have been closed before the scan, or macOS kept the recorder out." : "Too little was recorded. Keep the program open while you press the buttons."),
    measures(r.measured), todo(step), el("div", { class: "row" }, start("Record again", true), skip)];
  if (r.measured && r.status !== "skipped") {
    const note = el("textarea", { id: "note", value: r.note || "", maxLength: 2000 });
    const radio = (value, text) => el("label", {}, el("input", { type: "radio", name: "odd", value, checked: r.odd === (value === "yes") }), text);
    const warnings = r.warnings || [], light = r.infrared && (r.infrared.toggle || r.infrared.separate);
    return [warnings.length ? el("div", { class: "notice" }, el("p", {}, el("b", {}, "This recording is not what the step needs.")), ...warnings.map((w) => el("p", {}, w)),
      el("p", { class: "dim" }, "Record it again if you can. If it cannot be helped, answer below and keep it: it is still useful, and the report says what happened."))
      : el("p", {}, light ? "The recording is good, and infrared was on in it." : "The recording is good."), measures(r.measured),
      el("fieldset", {}, el("legend", {}, "Did the scanner sound and behave as usual?"), radio("no", "Yes, as usual"), radio("yes", "No, something was odd")),
      el("label", {}, step.id === "buttons" ? "Names of the buttons, in the order you pressed them" : "Anything to add? (optional)", note),
      el("div", { class: "row" }, button("Save and go on", () => {
        const odd = document.querySelector("input[name=odd]:checked");
        if (!odd) { problem = "Answer whether the scanner behaved as usual."; return draw(); }
        act("answer", { step: step.id, odd: odd.value === "yes", note: note.value }, goNext);
      }, !warnings.length), start("Record again", !!warnings.length))];
  }
  return [todo(step), el("div", { class: "row" }, start("Start recording", true), skip)];
}

// A trial of OptiScan's own driver: its commands one at a time, each started here. The one the scanner's state calls for is the main button.
function driveStep(step) {
  const r = result(step.id), runs = r.runs || [], seen = r.stage, name = (c) => state.command_names[c];
  const warn = el("p", { class: "dim" }, "If the scanner grinds or knocks, or the motor does not stop, switch it off with its button.");
  if (state.busy === "drive") {
    const c = state.command, load = ["load", "reload"].includes(c);
    return [el("div", { class: "live" }, el("b", {}, `${name(c)}…`),
      state.asks ? el("p", {}, sentence(state.asks)) : load ? "Push the holder gently into the slot until the scanner pulls it in." : null, state.scans ? el("progress", { id: "progress", max: 1, value: state.progress, "aria-label": "Progress" }) : null),
      c === "stage" ? null : warn, state.stoppable ? el("div", { class: "row" }, button(load ? "Cancel the wait" : "Stop the scan", () => act("stop"))) : null];
  }
  const send = (c, main) => button(name(c), () => act("drive", { step: step.id, command: c }), main);
  const now = seen ? el("p", {}, el("b", {}, "The scanner now: "), seen.stage ? state.stages[seen.stage] : "could not be read", seen.why ? ` (${seen.why})` : "",
    el("br"), el("small", { class: "dim" }, Object.entries(seen.registers || {}).map(([k, v]) => `${k}=${v}`).join(" "))) : null;
  if (step.commands.length === 1 && step.commands[0] === "stage") return [now || todo(step), el("div", { class: "row" }, seen ? button("Next step", () => show(nextOpen()), true) : null, send("stage", !seen))];
  const last = runs.at(-1), smooth = !last || last.result === "done";
  const due = smooth && r.status === "check" ? null : state.due[step.id];   // what the main button is; a step gone through waits for the answer
  const said = { done: "done", stopped: "stopped half-way", refused: "nothing sent", ended: "ended early" };
  const table = runs.length ? el("table", {}, el("tbody", {}, ...runs.map((x) => el("tr", {}, el("td", {}, name(x.command)),
    el("td", {}, `${said[x.result]}${x.lines ? `, ${x.lines} of ${x.of_lines} lines` : ""}, ${Math.round(x.seconds)} s`, x.text ? el("br") : null, x.text ? el("small", { class: "dim" }, x.text) : null))))) : null;
  const happened = { stopped: [`${name(last?.command)} stopped half-way. `, "If the motor still runs, switch the scanner off. Please write below what you saw and heard."],
    refused: ["Nothing was sent to the scanner. ", sentence(last?.text)], ended: [`${name(last?.command)} ended early. `, last?.no_room ? "The disk of this computer is full." : ""] }[last?.result];
  const notice = smooth || !happened ? null : el("div", { class: "notice" }, el("p", {}, el("b", {}, happened[0]), happened[1]), last.next ? el("p", {}, last.next) : null);
  const buttons = el("div", { class: "row" }, ...step.commands.map((c) => send(c, c === due)), send("stage", due === ""), button("Skip", () => act("skip", { step: step.id }, goNext)));
  const ends = runs.filter((x) => x.command === step.commands.at(-1) && x.result === "done").length;
  const rounds = step.rounds > 1 ? el("p", { id: "rounds" }, ends < step.rounds ? `Round ${ends + 1} of ${step.rounds}.` : `All ${step.rounds} rounds are done.`) : null;
  const body = [todo(step), rounds, now, table, notice, buttons];
  if (runs.length && ["check", "done"].includes(r.status)) {
    const note = el("textarea", { id: "note", value: r.note || "", maxLength: 2000 });
    const radio = (value, text) => el("label", {}, el("input", { type: "radio", name: "odd", value, checked: r.odd === (value === "yes") }), text);
    body.push(el("fieldset", {}, el("legend", {}, "Did the scanner sound and move as it does with your scanning program?"), radio("no", "Yes, as usual"), radio("yes", "No, something was odd")),
      el("label", {}, "What did you see and hear? (optional)", note),
      el("div", { class: "row" }, button("Save and go on", () => {
        const odd = document.querySelector("input[name=odd]:checked");
        if (!odd) { problem = "Answer whether the scanner behaved as usual."; return draw(); }
        act("answer", { step: step.id, odd: odd.value === "yes", note: note.value }, goNext);
      }, r.status === "check" && due === null)));   // one main button: the way on comes first
  }
  return body;
}

function packStep() {
  if (state.busy === "pack") return [el("div", { class: "live" }, el("b", {}, "Making the file…"), el("progress", { id: "progress", max: 1, value: state.progress, "aria-label": "Progress" }))];
  if (state.archive) return [el("p", {}, el("b", {}, state.archive.name), ` is on your Desktop (${size(state.archive.bytes)}). Thank you!`),
    el("ol", { class: "todo" }, el("li", {}, "Put the file into a cloud folder you use: Google Drive, OneDrive, iCloud Drive, Dropbox."), el("li", {}, "Make a link to it that others can open."),
      el("li", {}, "Send the link by e-mail or a private message to the person who asked you. Post it on GitHub only if you do not mind that anyone can then download the file with the pictures you scanned: what is written there is public.")),
    el("div", { class: "row" }, button("Show the file", () => act("reveal"), true), button("Open GitHub", () => act("tell"))),
    el("p", { class: "dim" }, windows() ? "After sending it you can delete the folder “OptiScan Scanner Tester” in your user folder. USBPcap can be uninstalled in Windows Settings." : "After sending it you can move the folder “OptiScan Scanner Tester” in your home folder to the Trash. The copy of your scanning program has already been deleted from it.")];
  const recorded = state.steps.filter((s) => result(s.id).measured || result(s.id).runs || result(s.id).stage);
  if (!recorded.length) return [el("p", {}, "Nothing has been recorded yet. Go back to a scan in the list.")];
  const open = state.steps.filter((s) => ["record", "drive"].includes(s.kind) && !settled(s.id));
  const pictures = state.pictures.length ? el("div", { class: "files" }, ...state.pictures.map((p) => el("label", {},
    el("input", { type: "checkbox", class: "picture", value: p.id }), `${p.name} (${size(p.bytes)})`))) : null;
  const every = state.earlier.files ? el("label", {}, el("input", { type: "checkbox", id: "every" }),
    ` Also include the earlier attempts of steps you recorded more than once (${size(state.earlier.bytes)} more). Usually not needed.`) : null;
  return [open.length ? el("p", {}, `Not finished: ${open.map((s) => s.title).join(", ")}. You can make the file without them.`) : null,
    el("p", {}, `The file holds the recordings, your answers, ${windows() ? "the processor and the version of Windows" : "what the scanning program printed while it ran, the model of this Mac and the version of macOS"}. Your user name and e-mail addresses are taken out of the texts. The recordings contain the film you scanned, so anyone with the file can see those pictures.`),
    el("p", {}, "The pictures your program saved are useful for comparison. Look for them and tick the ones to include." + (windows() ? "" : " macOS may ask for access to your folders.")),
    pictures, every, el("div", { class: "row" }, button("Make the file", () => act("pack", { pictures: [...document.querySelectorAll(".picture:checked")].map((c) => Number(c.value)), every: !!$("every")?.checked }), true),
      button("Look for saved pictures", () => act("pictures", {}, () => { if (!state.pictures.length) throw new Error("No pictures saved since this test began were found."); })))];
}

function draw(force = false) {
  if (!state) return;
  if (!shown || !state.steps.some((s) => s.id === shown)) shown = nextOpen();
  const said = problem || state.error || (stopped ? "The tester does not answer. If this stays, close this window and open the tester again." : "");
  $("error").hidden = !said;
  $("error").textContent = said;
  // redrawn only when something other than a running number changed: a half-written note must stay
  const now = JSON.stringify([shown, state.busy, state.phase, state.command, state.asks, state.results, state.scanner, state.program, state.archive, state.pictures, state.label, state.checks, state.ready, state.leftovers, state.notes, state.earlier, seen]);
  if (!force && now === drawn) {
    if ($("left")) $("left").textContent = state.left;
    if ($("recorded")) $("recorded").textContent = `${size(state.recorded)} so far`;
    if ($("progress")) $("progress").value = state.progress;
    return;
  }
  drawn = now;
  list();
  const step = state.steps.find((s) => s.id === shown);
  const body = { scanner: scannerStep, program: programStep, recorder: recorderStep, checks: checksStep, cycle: cycleStep, record: recordStep, drive: driveStep, pack: packStep }[step.kind](step);
  const first = ["scanner", "program"].includes(step.kind) ? [leftovers(), ...state.notes.map((n) => el("p", { class: "dim" }, n))] : [];
  $("card").replaceChildren(el("h2", {}, step.title), el("p", { class: "why" }, step.why), ...[...first, ...body].filter(Boolean));
}

window.stillBusy = () => { problem = "The tester is still working. Finish or end this step before you close the window."; draw(); };

async function tick() {
  if (!asking) {
    try {
      const fresh = await ask("state");
      stopped = false;
      if (!asking) { state = fresh; draw(); }
    } catch { stopped = true; draw(); }
  }
  setTimeout(tick, state?.busy ? 400 : 1500);
}
tick();
look();
