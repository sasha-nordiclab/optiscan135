# How OptiScan is put together

A map for someone who opens the code for the first time: which parts there are, who talks to whom, what happens
between a press of Preview and an exported file, and where each kind of change belongs. It stays at the level of
files and classes; what a file does in detail is said at its top, and what the scanner does is in
[protocol.md](protocol.md). Every file has a line in the README of its folder; a word you do not know is in the
[glossary](glossary.md). Names are the code's own.

## The folders

| Folder | What is in it | Its files |
|---|---|---|
| `optiscan/` | the driver, the `optiscan` command and the picture maths; it does not know the editor | [optiscan/README.md](../optiscan/README.md) |
| `optiscan/plustek/` | the part of it that talks to Plustek's scanners, by chip, sequence and model | [optiscan/plustek/README.md](../optiscan/plustek/README.md) |
| `optiscan/sp500/` | the Fujifilm Frontier SP-500, being written; the editor does not know it yet | [optiscan/sp500/README.md](../optiscan/sp500/README.md) |
| `app/` | the editor: its server and its page (`app/static/`) | [app/README.md](../app/README.md) |
| `tests/` | the tests and what they share | [tests/README.md](../tests/README.md) |
| `tools/` | programs run by hand: reading passes, trials and the vendor's program, the tester for owners | [tools/README.md](../tools/README.md) |
| `packaging/` | the application's window and the builds for macOS, Linux and Windows | [packaging/README.md](../packaging/README.md) |
| `captures/`, `recordings/` | recorded USB traffic: Plustek's program on the author's 135, and what owners of a 135i and an 8200i recorded of the programs they use and of this driver | [captures/README.md](../captures/README.md), [recordings/README.md](../recordings/README.md) |
| `docs/` | this page and the others | [docs/README.md](README.md) |

Who may use whom goes one way: `packaging/optiscan_app.py` → `app/server.py` → `app/scans/` → `app/scanning/` →
`app/system/` → `optiscan/`; nothing in `optiscan/` imports the editor. Inside `optiscan/`, `core/` sends nothing and knows no
scanner's sequences. `film/` and `picture/` send nothing to one, but take the width of a line, the resolutions and the model of a scan from
`plustek/`: they were written for Plustek's scanners, and a scanner of another maker will meet these places first.

## The parts

The application is a small web server and a window that shows its page. The page is the application's screen,
not a website: it is served from this computer to this computer only.

```mermaid
flowchart LR
    person(["The person"])
    other(["Another program<br/>(NegPy)"])
    page["The application's window<br/>packaging/optiscan_app.py<br/>showing the page: app/static"]
    server["The server<br/>app/server.py, app/scans/<br/>Handler, Scan"]
    station["The scanner side<br/>app/scanning/<br/>Station, one worker thread"]
    driver["The driver<br/>optiscan/plustek/<br/>Driver, Driver135i, Driver8200i,<br/>sequences/, chip/usbio.py"]
    scanner(["The scanner<br/>(Plustek OpticFilm 135,<br/>135i, 8200i or 8300i)"])
    disk[("The scans folder")]

    person --> page
    page -->|"HTTP /api/..."| server
    other -->|"HTTP /api/scanner/..."| server
    server -->|"jobs"| station
    station -->|"one call at a time"| driver
    driver -->|"USB"| scanner
    station -->|"pass.raw, scan.json, cut.json"| disk
    server -->|"settings, cache, exports"| disk
```

- **The window** (`packaging/optiscan_app.py`) starts the server on a free local port, on a thread, and shows its page
  in a window of its own. From a checkout the same page is opened in a browser (`python app/server.py`).
- **The page** (`app/static`) is the whole screen: the windows Scan, Cut table, Edit and Export are one page
  (`index.html`), Dust is a page of its own (`dust.html`). Every script says at its top what it is for.
- **The server** (`app/server.py`) answers the page. `Handler` takes the requests; `Scan` (`app/scans/openscan.py`) is the
  scan that is open: it reads `pass.raw`, finds and develops the frames and keeps the settings. It writes the exports
  (`Exports`, its base class, in `app/scans/exports.py`). The list of scans and the project open are `app/scans/projects.py`.
- **The scanner side** (`app/scanning/scanner.py`) has no HTTP in it. A `Station` owns one driver and one worker thread. What
  a scan of frames is, how it is shown while it runs and how its passes become the files of a scan folder is
  `app/scanning/framesjob.py`; the joins themselves are `app/scanning/joins.py`, the live picture `app/scanning/livepicture.py`. Switched on in
  the settings ("Join frames during the scan"), a process of its own joins the passes of a frame while the next one
  is read (`app/scanning/ahead.py`). With `--simulate` the station is given a `SimulatedDriver` (`app/scanning/simulated.py`), which
  replays a stored pass, in place of the driver: no USB at all. `--simulate-model` 135i, 8200i or 8300i takes the one of
  that model.
- **The driver** (`optiscan/plustek/`) is what talks to the scanner. `Driver` (`driver.py`) is how a program calls it; the
  sequences (`sequences/`) are the steps themselves; `chip/usbio.py` is the only place that touches USB. On connect the same `Driver` becomes a
  `Driver135i` (`optiscan/plustek/model135i/driver135i.py`) or a `Driver8200i` (`optiscan/plustek/model8200i/editor8200i.py`, for the 8300i too) when the
  scanner is one of those, and keeps the editor's calls; `close` makes it a plain `Driver` again. The command line (`optiscan/__main__.py`)
  calls the same sequences ([driver.md](driver.md)).
- **The picture maths** (`optiscan/picture`) turns the stored negative into a picture. It exists twice on purpose:
  in numpy (`chain.py`, the reference, used for exports) and as a shader in the page (`app/static/edit/gl.js`, for the
  screen). `app/static/edit/check.js` compares the two.

## Rules the parts keep

These are what the code says of itself; a change should leave them true.

- The server listens on 127.0.0.1 only, and `Handler.guarded` refuses a request whose `Host` is not the server's own
  address or whose `Origin` is another one.
- Nothing opens USB until Connect is pressed. A job of the `Station` runs exactly the one driver method its button
  names; nothing is chained. Connect is the one exception: `Station.prepare` runs connect, start and load in a row,
  each the driver's own call with its own check.
- All USB access happens on the `Station`'s worker thread, one job at a time. `snapshot()`, `strip_view()` and `strip_changes()`, which
  the page asks for all the time, only return what is stored.
- Every `Driver` method first reads the scanner's state and sends nothing (`Refused`) when it is not the state the
  sequence was tried from. One call at a time (`Busy`).
- What is sent to the scanner is checked against recordings of the vendor's program in the tests (`captures/`,
  `tests/helpers/trace_io.py`).

## A strip from Preview to the exported file

```mermaid
sequenceDiagram
    actor P as Person
    participant Pg as Page
    participant S as Server<br/>Handler, Scan
    participant St as Station<br/>worker thread
    participant D as Driver
    participant Sc as Scanner
    participant F as Scans folder

    P->>Pg: Connect
    Pg->>S: POST /api/scanner/prepare
    S->>St: prepare (answer 202 at once)
    St->>D: connect, start, load
    D->>Sc: the cold start, the holder drawn in
    loop while anything runs
        Pg->>S: GET /api/scanner
        S-->>Pg: snapshot (what is stored)
    end

    P->>Pg: Preview
    Pg->>S: POST /api/scanner/scan (300 dpi)
    St->>D: one pass
    D->>Sc: calibration, pass
    Sc-->>D: lines
    St->>F: new folder: pass.raw, scan.json
    Pg->>S: GET /api/scanner/strip (the live strip)
    Pg->>S: POST /api/open, GET /api/scan
    S->>F: Scan reads pass.raw, finds the frames, fills OptiScan data/app-cache
    Pg->>S: GET /api/scanner/plan (frames, exposure advised)

    P->>Pg: Scan (frames ticked)
    Pg->>S: POST /api/scanner/frames
    St->>D: the passes of each frame
    St->>F: new folder: the frames joined into pass.raw, scan.json names the preview ("of")
    Pg->>S: POST /api/open

    P->>Pg: Cut, Edit, Dust
    Pg->>S: POST /api/cut, PUT /api/frame/N/settings, /api/dust/...
    S->>F: cut.json, edit.json, turns.json, OptiScan data/dust-marks/

    P->>Pg: Export
    Pg->>S: POST /api/export, then GET /api/export (how far); POST /api/export/stop ends it
    S->>F: the folder the person chose, or Export/ in the scan's folder
```

This is the route of a 135 and a 135i: a scan is never changed in place by the scanner, a Preview and every Scan
of frames each make a folder of their own. An 8200i or 8300i is scanned a frame at a time instead, wherever the holder was
pushed by hand (`POST /api/scanner/frame`, `Station.frame`): its preview is a scan of its own, and each frame is
appended to `pass.raw` of the scan of that film at that resolution, while the `Station` writes `cut.json`, `pass.json` and
`scan.json` anew. While its passes run the page draws their rows from `GET /api/scanner/hand`.
What the page may offer is in the snapshot, by the scanner that answered last: `key` (the model), `limits` (a 135i's
resolutions and longest exposure), `by_hand` and `offers` (a scanner fed by hand: resolutions, seconds, longest exposures),
`notes` of the last job, `stopping` and `inside`.
Errors of the page itself go from a plain script in `index.html` to `POST /api/page-error` and into the program's log.
The page draws a frame itself (WebGL) from the densities the server sends; the detail preview, the small pictures
and the exports are developed by the server.
- A picture laid over the canvas is burned as the canvas is: on a wide screen to Display P3 with the profile in it (`space=p3` of
  `detail.jpg`), with the sRGB proof on to sRGB. Until 2026-12-29 it was always sRGB, and saturated blues and greens changed when it came.
- What is made smaller is averaged in light, not in density or in encoded values: the levels of a frame and the small pictures
  (`develop.smaller`), the preview fitted into the window (`develop.fitted`). Averaged otherwise a frame is darker from far than from near.
  The reduced exports (`develop.reduced`) are averaged as encoded, as most programs do.

## Where an OpticFilm 135 can stand

The driver knows where the scanner stands from reads alone (`Driver.stage` in `optiscan/plustek/driver.py`), and each step
starts from one of these and from nothing else. Two more are not drawn: `cold_no_holder` (switched on with no holder at the slot: the editor
asks for one and sends nothing) and `other` (a state no step starts from: nothing is sent). After `quit` the
scanner is in standby and is switched off and on before the next start.

```mermaid
stateDiagram-v2
    direction LR
    [*] --> cold: switched on, a holder at the slot
    cold --> started: start
    started --> loaded: load
    started --> started: eject (the start-up move again)
    loaded --> after_pass: scan
    after_pass --> after_pass: scan again
    loaded --> ejected: eject
    after_pass --> ejected: eject
    ejected --> loaded: load after an eject
    after_pass --> [*]: quit
```

Eject from `started` is the start-up move again (`Driver.out_move`): the holder goes an inch out and the scanner
stays `started`. The load from `ejected` is the same `load`, called with `after_eject`: it checks for the state the
eject leaves instead of the cold start's.

Between a Preview and the Scan of its frames the holder may wait away from the home sensor (an "open strip":
`Driver.strip_open`); Eject, a whole Preview, Calibrate, closing the application and ten minutes without a scan bring
it home first ([editor.md](editor.md)). Start-up registers sent to a scanner that is already started can run the
motor by themselves, which is why the order matters ([driver.md](driver.md), "A session").

### The 135i and the 8200i

The other models read stages of their own, and the editor folds them into the same names:

- **135i**: `of135i.stage` has fifteen names ("warm", "started, holder in", "scan stopped" and so on), and
  `driver135i.STAGES` maps them to the editor's. It has no `cold_no_holder`: a 135i is started without a holder, and the
  holder is pushed in afterwards; whether one is there already is `holder` of `Driver.stage`. After `quit` it reads "warm",
  which counts as `cold`, so it need not be switched off and on. Two ways on belong to steps of their own
  (`of135i.steps_needed`): a second run of passes from the home sensor (`again`) and a load straight after an eject
  (`reload`). Where the build may not send them, the first is refused and an ejected scanner counts as `cold`: Connect closes
  the session and starts anew.
- **8200i, 8300i**: `driver8200i.stage` has "not started", "ready", "away" and "moving", and `editor8200i.STAGES` maps "not
  started" to `cold`. There is no load, no eject, no strip and no quit: the holder is pushed by hand to a frame. `prepare`
  brings the scanner to "ready" from wherever it stands. An 8200i that reads "ready" but was not started by this run of the
  program is started again (`8200i-restart`), one that is "away" is brought home (`8200i-home`); where the build may not send
  these it is refused, and the person switches it off and on. An 8300i gets its start-up registers at the head of every scan
  and needs neither; from "away" it has only the switch.

Every step to these models goes through `models.step_allowed`: `models.PROVEN` or the names in `OPTISCAN_TRIAL`
([driver.md](driver.md), "Other models").

## What lies in the scans folder

The application keeps the scans in `~/OptiScan` (up to 0.2.1 `~/Documents/OptiScan`; `leave_documents` of `packaging/optiscan_app.py`), or in the
folder chosen in the settings, or in `OPTISCAN_SCANS`. From a checkout `app/server.py` keeps them in `local/scans`, or in the folder of `--scans`.

| File | Written by | What it is |
|---|---|---|
| `editor.json` | server (`Handler.prefs`) | the person's choices in the page: keys, panels, look, holder, folded sections (`folds`), smaller steps when one goes back (`narrow`), the export folder of each film (`export_to`) |
| `scanner-calibration.json` | `Station` | what the last calibration of the sensor found |
| `135i-logs/`, `8200i-logs/`, `8300i-logs/` | the drivers of those models | the log of every step they take |
| `<date>-<time>[-suffix]/` | `Station` | one folder per scan: a preview, a whole pass, or frames |

In a scan's folder:

| File | Written by | What it is |
|---|---|---|
| `pass.raw` | `Station` | the lines as the sensor read them; the pictures and the cache are made from it (an 8200i's frames are appended to it) |
| `scan.json` | `Station`, server | resolution, exposure, side of the film, kind of film, the frames, the preview it was made of (`of`), the name of the film when the person wrote one (`film_name`); of a frame taken along cut, the window it was scanned with (`whole`) and how it was cut (`way`); the `model` that made it (none: a 135), the `table_level` of a 135i's passes, and the film base (`base`) of a film scanned by hand ([editor.md](editor.md)) |
| `dark-lines.bin`, `white-lines.bin` | driver | the calibration lines of the pass |
| `sensor.raw`, `sensor.json` | driver | both rows of the sensor; `sensor.raw` is deleted once `pass.raw` is made of it |
| `frame-N.raw`, `part-F.raw`, `passes.json`, `pass.json` | driver, `Station` | the passes of a scan frame by frame, and their join |
| `infrared.raw` | `Station`, or `optiscan scan --infrared` | the infrared picture beside the pass, of a 135i, an 8200i or an 8300i; see below (`optiscan/picture/infrared.py` holds the format) |
| `cut.json` | `Station`, server | the frame windows: those of the scan's plan, written by every scan of frames (`join_frames`, `join_preview`, an 8200i's frame), then those the person sets on the Cut table; `how` each came to be (`whole`, `auto`, `hand`), and how many were `removed` |
| `edit.json` | server | the settings of each frame; when frames are added to a scan, `carry_settings` copies them from that scan into the new one |
| `turns.json` | server | who turned each frame last: `auto` or `hand`; copied the same way |
| `streaks.npy` | `app/scans/pack.py` | only in a scan made of a TIFF Pack: the streaks of the pass its frame is from |
| `OptiScan data/dust-marks/` | `app/scans/dust.py` | `marks.json` and the repair of each frame |
| `OptiScan data/app-cache/` | server | previews, measures, strip and table pictures; made again when missing or of an older version; of another model than the 135 the names end in `-<model>v1` |
| `Export/<format>/` | server | exported files, when "Beside the scan, in Export" is chosen |

Where these three lie is said in one place, `app/system/scanfolder.py`. Up to 0.3.6 they lay beside `pass.raw` as `dust-marks`, `app-cache` and `export`:
`scanfolder.tidy` puts them away when such a scan is opened, and until then (a disk that cannot be written, a scan that is being exported) they are used where they lie.
A version up to 0.3.6 does not look there: it shows no dust marks of a scan put in order, and makes its cache anew.

`infrared.raw` is written in three places, and `app/scans/dust.py` only reads it. A scan of a 135 never has one.

- A 135i with infrared as a pass of its own, in the editor: the driver writes the infrared pass as `frame-N.raw`, and
  the `Station` makes `infrared.raw` of it (`infrared_parts`, `join_infrared` in `app/scanning/joins.py`).
- A 135i with the vendor's Toggle pass (colour and infrared lines in turn), from the command line
  (`optiscan scan --infrared`): `picture.infrared.write_toggle` splits the lines into `pass.raw` and `infrared.raw`.
- An 8200i or 8300i in the editor, with infrared capture chosen and the film not black and white: `Station._frame` makes a second pass of the same window and
  appends it (`editor8200i.infrared_layer`, `as_infrared`).

The lines of a frame that has no infrared are 65535 there, clear film without marks: frames added to a scan without
infrared leave what it has.

Outside the scans folder the application keeps `settings.json` (which scans folder was chosen) and its log, in the
places `app/system/desktop.py` names for each system.

## Threads

- One thread per request (`ThreadingHTTPServer`).
- The `Station`'s worker (`scanner`): every scanner job, and the joining of the passes.
- Opening a scan (`Scan.load`) runs on a thread of its own, with a small pool for the frames, and two more that
  write the cache and develop the frames ahead of the page.
- An export runs in the request that asked for it (`Scan.export_lock`: one at a time; the page asks how far it is
  meanwhile). A dust repair runs on a thread of its own (`app/scans/dust.py`). A change of the cut is one at a time
  (`Handler.cut_lock`).
- In the desktop application the window owns the main thread and the server runs beside it.

## Where a change belongs

| To change | Look at |
|---|---|
| what is sent to the scanner | the sequence in `optiscan/plustek/sequences/` (`start.py`, `load.py`, `calibrate.py`, `scan.py`, `framescan.py`, `quit.py`), after [protocol.md](protocol.md); a test against a recording |
| a button of the Scan panel | `app/static/scan/scanner.js` → `Handler.scanner_route` → `Station` |
| how the frames are found | `optiscan/film/framefind.py`, `optiscan/film/frames.py` |
| the colour of a negative | `optiscan/picture/develop.py`, `negative.py`, `chain.py`; the shader `app/static/edit/gl.js` must give the same |
| a control of Edit | `app/static/edit/main.js`, `ring.js`, `curves.js`; the layout is described by `tests/page/test_page.py` |
| the Cut table | `app/static/cut/cut.js`, `cutview.js` → `Handler.cut_route` → `Scan.put_cut` (`app/scans/openscan.py`) |
| how the passes of a frame become one, where a frame lies in the scan | `app/scanning/framesjob.py`, `app/scanning/joins.py`; `optiscan/picture/merge.py`, `place.py`; tests `test_merge.py` and `test_place.py` in `tests/picture/` for the arithmetic, `tests/editor/test_faults.py` and `test_joins.py` for the editor |
| dust | `app/static/dust.html`, `app/scans/dust.py` |
| an export format | `app/static/export/export.js` → `Exports.export_many` (`app/scans/exports.py`); `optiscan/core/tiff.py`, `optiscan/core/dng.py`, `optiscan/core/tiffpack.py` (with `app/scans/pack.py`), `optiscan/picture/colour.py`. The resolution in a file comes from `pitch_dpi` in `optiscan/film/frames.py` |
| settings and keys | `app/static/shared/settings.js`, `prefs.js` → `Handler.prefs` |
| dialogs, the file manager, where files live | `app/system/desktop.py` |
| the log, the problem report, the look for updates | `app/system/support.py` |
| the window and the menus | `packaging/optiscan_app.py` |
| frames for another program | `app/scans/handover.py` |
| the 135i | `optiscan/plustek/models.py`; `of135i.py`, `driver135i.py`, `toggle.py` in `optiscan/plustek/model135i/` |
| the 8200i and the 8300i (a frame at a time, the holder pushed by hand) | `of8200i.py` (a profile for each), `driver8200i.py`, `editor8200i.py` in `optiscan/plustek/model8200i/`; `Station.frame` in `app/scanning/scanner.py`; [their notes](protocol/opticfilm-8200i.md) |
| which steps a build may send to a model | `optiscan/plustek/models.py` (`STEPS`, `PROVEN`, `step_allowed`) |
| what an owner of another model tries | `tools/tester/plan.py`, `drive.py` |
| a scanner of another maker | a folder of its own beside `optiscan/plustek/`, as `optiscan/sp500/`; what is known of the way: [how-to.md](how-to.md) |
| working without a scanner | `SimulatedDriver` and one for each other model in `app/scanning/simulated.py`; `app/server.py --simulate <pass.raw>`, with `--simulate-model 135i`, `8200i` or `8300i` |
