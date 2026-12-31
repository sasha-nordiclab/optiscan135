# The editor

The editor is a small web server for this computer alone and the page it serves. In the page you connect the scanner,
preview and scan, cut the frames, correct them, remove dust and export. The application
(`packaging/optiscan_app.py`) runs the same server and shows the page in its own window. From a checkout, with `.venv`
made as the [README at the root](../README.md) says, start it and open the address it prints:

```
.venv/bin/python app/server.py [<scan folder>] [--port 8135] [--scans DIR] [--mirror]
.venv/bin/python app/server.py --simulate <pass.raw> [--simulate-preview <pass.raw>] [--simulate-model 135|135i|8200i|8300i]
```

- `--scans`: the folder the scans are kept in. Without it a checkout uses `local/scans`. Give a simulation a folder of
  its own: it writes its scans there like real ones.
- `--mirror`: the film lay the other side up. It counts for the scan folder named in the command and for scans without
  a `scan.json`.
- `--simulate`: no scanner and no USB, a stored pass is replayed. `--simulate-model` chooses which scanner is played
  (135 by default).
- `--simulate-preview`: the stored 300 dpi pass that a Preview of a simulated 135 or 135i replays. Without it Preview
  replays the pass of `--simulate`, and if that is not a 300 dpi pass, the table of frames stays empty.

Notes on single features are in [docs/editor.md](../docs/editor.md). How the editor and the driver fit together is in
[docs/architecture.md](../docs/architecture.md), common changes step by step in [docs/how-to.md](../docs/how-to.md).
Words such as pass, frame or preview are explained in [docs/glossary.md](../docs/glossary.md).

## Layers

```
server.py  ->  scans/  ->  scanning/  ->  system/  ->  optiscan/
```

A layer imports from itself and from the layers to its right, not from the left. `server.py` uses all of them.

| Layer | What it is | What it does not do |
|---|---|---|
| `server.py` | HTTP: takes the requests of the page and hands them on | It sends nothing to the scanner itself: scanner jobs go to the `Station`. |
| `scans/` | The scans on the disk, and the one that is open | It runs no scanner job. Only `scans/dust.py` answers HTTP requests (its `route`). |
| `scanning/` | The scanner side: jobs, the live picture, joining the passes | No HTTP. It does not import `scans/`. |
| `system/` | What the editor needs of the computer | It imports neither `scans/` nor `scanning/`. |
| [`optiscan/`](../optiscan/README.md) | The driver and the picture maths | It does not import `app/`. |

## server.py

| File | What it does |
|---|---|
| `server.py` | `Handler` answers the page on 127.0.0.1 and refuses other hosts and origins; holds the open `Scan` and the `Station`. `main` starts it from a checkout; the application calls `editor`. |

## scanning/

| File | What it does |
|---|---|
| `scanner.py` | `Station`: one driver, one worker thread, one scanner job at a time; the page reads its `snapshot()`. Also `SCANS` (the scans folder) and the choices kept in `editor.json`. |
| `framesjob.py` | `FramesJob`: the frames and passes of a scan of frames, what the page sees while it runs, and `put_together` into one `pass.raw`. Used by `scanner.py`. |
| `joins.py` | Works on the files after the passes: joins a frame's passes, places frames on the strip, carries cut, settings and dust marks from the scan before. Used here and by `scans/`. |
| `livepicture.py` | `LivePicture`, the part of `Station` that turns the data of a running pass into the rows and crops the page draws. |
| `filmname.py` | The name of a scan's film, written in Edit; kept in `scan.json` for every scan of the film. Used by `scans/`. |
| `later.py` | Brings changes made on the scan on screen into the next scan of the same film, made meanwhile. Used by `scanner.py` and `scans/room.py`. |
| `ahead.py` | Joins the passes of a frame in a second process while the next frame is read. Off unless switched on in Settings. Used by `scanner.py`. |
| `simulated.py` | `SimulatedDriver` (a 135) and a class for each other model: the drivers' calls, played from a stored pass. For `--simulate`, `tools/practice/` and the tests. |

## scans/

| File | What it does |
|---|---|
| `openscan.py` | `Scan`: the open scan. Reads `pass.raw`, finds and develops the frames, keeps their settings, turns and cut, and caches the pictures. |
| `exports.py` | `Exports`, the part of `Scan` that writes the frames at full size in each format, one export at a time, with progress and a preview. |
| `pack.py` | A frame as a TIFF Pack: the finished picture with the scanner's data, the dust layer and the settings inside; and a scan of that one frame made of such a file. Used by `exports.py`, `openscan.py` and `server.py`. |
| `dust.py` | Dust and scratches: the marks (by hand or from infrared), their repair (by LaMa, a neural network, where the film is not even), the `/api/dust/` requests. Exports get the same repair. |
| `projects.py` | The list of scans and their names and sizes, deleting one, and the check for links in a folder. Used by `server.py`, `openscan.py` and `room.py`. |
| `room.py` | Free room on the disk, and finding and removing scans whose frames all lie in a newer scan. Used by `server.py`. |
| `handover.py` | A frame as a linear 16-bit TIFF negative for another program (NegPy), for `GET /api/scanner/negative`. |
| `learn.py` | Notes the corrections of exported frames and offers them for other frames. Off until switched on in Settings. Used by `openscan.py` and `server.py`. |
| `orient.py` | Which way up a frame lies, told by an ONNX model when the model file is there. Used by `openscan.py`. |

## system/

| File | What it does |
|---|---|
| `desktop.py` | Asks the operating system: folder and file dialog, file manager, the Trash, notifications, staying awake, cloud folders, where logs and settings live. |
| `memory.py` | Measures the memory the program takes and lets go what nobody has asked for in a while, and more when it is over the limit set in Settings. |
| `jsonfile.py` | Reads and changes the small JSON files (`scan.json`, `cut.json`, `editor.json` and others). |
| `scanfolder.py` | Where the cache, the dust marks and the exported files lie in the folder of a scan; puts the folders of earlier versions away. |
| `support.py` | The log file, the zip of a problem report, the look for a newer release on GitHub, the project's links. |
| `actions.py` | The journal of what was pressed in the page: a local file, off until switched on in Settings. |

## The page (static/)

There is no build step and no framework: plain HTML, CSS and ES modules, served as they are. `index.html` holds the
windows Scan, Cut table, Edit and Export; a class on `#app` says which one shows. Dust is a page of its own,
`dust.html`, shown in an `<iframe>` in place of the others. The person's choices are written into `index.html` by the
server and read by `shared/prefs.js`.

| Page | What it is |
|---|---|
| `index.html` | The markup of the four windows, the Settings and the other dialogs, a small script that reports page errors, and the list of modules. |
| `dust.html` | The Dust window, with its own styles and script: paint marks, repair, check the result. |

### scan/ (the Scan window)

| File | What it does |
|---|---|
| `scanner.js` | The scanner panel and the live strip: Connect, Preview, the table of frames, Scan, Eject, the list of scans. Talks to the scanner through `/api/scanner/`. |
| `scanview.js` | The large picture of the pass, raw as the sensor read it, with zoom, full-size tiles and a loupe. |
| `quality.js` | "Scan quality": how full the sensor was in each frame, and the sharpness of the frame shown. |
| `calibration.js` | "Calibration": what is stored about the sensor, and the two ways to make it anew. |
| `room.js` | Free room on the disk, and the window that lists and removes scans that are only earlier copies. |
| `live.css` | Styles of what the scanner is doing while it works. |
| `scanview.css` | Styles of the large picture and the narrow column beside it. |

### cut/ (the Cut table)

| File | What it does |
|---|---|
| `cut.js` | The boxes over the pass: move, resize, add, split, merge, remove, Auto crop; each change is saved through `/api/cut`. |
| `cutview.js` | The chosen frame as it is cut now, whole or at 100 %, with a small navigator. |

### edit/ (the Edit window)

| File | What it does |
|---|---|
| `main.js` | Entry point of Edit: the frame on screen, its controls and gestures, the strip and the filmstrip, saving settings. |
| `gl.js` | The WebGL fragment shader that draws the frame; the same maths as `optiscan/picture/chain.py`. |
| `ring.js` | The settings of a frame, the correction cells around the picture and their geometry. Also used by `cut.js`. |
| `curves.js` | The curves editor: master, red, green, blue. |
| `detail.js` | The detail preview: a picture rendered by the server in the colours of the canvas, laid over it. |
| `histogram.js` | The histogram of the picture as shown. |
| `check.js` | Compares the shader with the server's render (`/api/frame/N/pixel`). Run from the console or with `/?check`. |

### export/ (the Export window)

| File | What it does |
|---|---|
| `export.js` | Which frames go out, the formats, the folder asked for once for a film, the preview, progress and Stop, deleting the scan's folder, the question when the application closes. |

### shared/

| File | What it does |
|---|---|
| `tabs.js` | Switches the windows, loads `dust.html` in its `<iframe>`, and wires the turn buttons of the Cut table. |
| `settings.js` | The Settings dialog and the keyboard: which key does what, panels, general options. Other files name their keys with its `action()`. |
| `prefs.js` | The person's choices: read from the page, saved with `PUT /api/prefs` (`editor.json`). |
| `keys.js` | The keys that work in every window (see [docs/keypad.md](../docs/keypad.md)). |
| `fold.js` | Folding the sections of the left column. |
| `opening.js` | The card "Opening the scan", from the press of Open until the first frame is there. |
| `tips.js` | The hint boxes of the controls. |
| `icons.js` | The drawings of the icon buttons. |
| `viewbar.js` | The zoom buttons and loupe shared by `scanview.js` and `cutview.js`. |
| `paths.js` | The last part of a path, with either slash. |
| `actions.js` | Sends the names of pressed controls to the journal when it is on. A plain script, not a module. |
| `style.css` | The layout and controls of the page. |
| `look.css` | All colours, for the two looks "Mac" and "High Contrast". |

## From a button to a file

Preview on an OpticFilm 135, before any frames are found:

1. `static/scan/scanner.js`: the button `#sc-preview` sends `POST /api/scanner/scan` with `{dpi: 300, ...}`.
2. `server.py`: `Handler.scanner_route` calls `Station.scan(options)` and answers 202 at once (409 if it is busy).
3. `scanning/scanner.py`: the worker thread runs `Station._scan`. It makes a new scan folder and calls the driver's
   `strip_preview`.
4. `optiscan/plustek/driver.py`: `Driver.strip_preview` runs the pass and writes `pass.raw` into that folder.
   The `Station` then writes `scan.json`.
5. Meanwhile the page polls `GET /api/scanner`. When the job is over and `last_scan` names a new folder, it sends
   `POST /api/open`, and `Scan` (`scans/openscan.py`) reads `pass.raw` and finds the frames. While another window shows
   a scan, it waits for a click on "Preview ready" in the top bar or for the Scan window.
6. `scanner.js` fills the table of frames, with the exposure advised for each, from `GET /api/scanner/plan`
   (`Station.plan`).

Pressed again once frames are found, the same button scans the ticked frames at 300 dpi (`POST /api/scanner/frames`);
with Alt held it previews the whole strip anew. The sequences behind the driver calls are described in
[docs/driver.md](../docs/driver.md).

## HTTP routes

All under `/api/`. Any other path is a file of `static/` (`Handler.page`). The methods named below are those of
`Handler` unless said otherwise. A change (not a GET) whose `?scan=` names another scan than the open one gets 409
(`Handler.route`); `/api/scanner/` is answered before that check.

| Routes | What for | Answered by |
|---|---|---|
| `scanner`, `scanner/...` | State of the scanner; its buttons (`connect`, `prepare`, `start`, `load`, `eject`, `calibrate`, `scan`, `frames`, `frame`, `cancel`, `new-strip`); the frames of the preview (`plan`); the rows of the running pass (`strip`, `hand`) | `scanner_route` |
| `scanner/negative` | A frame as a linear TIFF for another program | `negative` |
| `raw/crop.jpg` | A part of the raw pass at full resolution, of the open scan or of the running pass | `raw_crop` |
| `dust/...` | Marks, frames, repair and infrared of the Dust window | `route` in `scans/dust.py` |
| `scan` | What the open scan is and holds | `scan_route` |
| `frame/N/...` | Densities, thumbnail, settings, detail render, pixel, sharpness, noise, OptiSave, learned start of frame N, the light map of Highlights and Shadows | `frame_route` |
| `strip.jpg`, `upright` | The picture of the whole pass; turning frames upright | `scan_route` |
| `cut`, `cut/auto`, `cut/reset` | The windows of the frames; Auto crop and Without crop, of all frames or of one (`frame`) | `cut_route` |
| `cut/holder` | Another holder was chosen in the Scan window: find the frames again, unless they were cut by hand | `holder_changed` |
| `export` | Start an export (POST), ask how far it is (GET) | `export`; progress: `scan_route` |
| `export/preview`, `export/stop` | What an export would write; end the running one | `export_preview`; stop: `scan_route` |
| `open`, `open-folder` | Make a scan the open one, by name, path or dialog | `open`, `open_folder` |
| `open-pack` | Makes a scan of a TIFF Pack, by path or dialog, and opens it | `open_pack` |
| `film` | Colour, black and white or positive film | `film` |
| `film-name` | The name of the film, for every scan of it | `film_name` |
| `export-folder`, `reveal` | A folder dialog for exports; show a folder in the file manager | `export_folder`, `reveal` |
| `scans`, `scans/folder` | The list of scans; where they are kept | `scan_list` in `scans/projects.py`; `where_scans`, `scans_folder` |
| `project`, `project/delete` | About the open scan's folder; delete it | `project`, `project_deleted` |
| `room` | Free disk room; remove earlier copies | `room`, `room_made` |
| `work` | Whether an export or a repair is running | `work` |
| `calibration`, `calibration/from-scan` | The stored calibration; make it from a scan's lines | `calibration`, `calibrate_from` |
| `prefs`, `journal`, `learned` | Saved choices, the journal of actions, what was learned from exports | `prefs`, `journal`; `learned`: `learn.told`, `forget_learned` |
| `infrared`, `memory`, `notify`, `graphics` | What the Settings dialog offers and shows | `infrared`; the others: one-line entries of `PROGRAM`, the route table in `server.py` |
| `update`, `link` | Look for a newer release; open a project page in the browser | `support.check_update`; `link` |
| `report`, `page-error` | The problem report zip; errors of the page into the log | `report_contents`, `report`, `page_error` |
