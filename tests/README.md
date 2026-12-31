# Tests

No test needs a scanner or sends anything to one. They run against recordings of scanning programs, models of the
scanner and made-up pictures.

## Running them

From the root of the repository, with `.venv` made as in [CONTRIBUTING.md](../CONTRIBUTING.md) and libusb installed (on a
Mac: `brew install libusb`):

```bash
.venv/bin/python tests/run.py                       # all of them, in several processes
.venv/bin/python tests/run.py test_page.py          # one file, named without its folder
.venv/bin/python -m unittest discover -s tests -t . # all of them in one process
```

`run.py` takes about 3 to 5 minutes with six processes on a Mac. Plain `unittest` runs the same tests and takes three to
four times as long. `run.py -j N` sets the number of processes (without it: one a core, from 2 to 6, and 2 with less
than 12 GB of memory). It fails when a test fails, when a file does not load, when a process dies, and when fewer tests
ran than there are. A run keeps its temporary files in a folder of its own, `optiscan-tests-<its process number>` in the
system's temporary folder, and removes it when it is over; a run that was stopped from outside leaves the folder, and
the next run removes it. Plain `unittest` has no such folder: a test process that is ended there leaves its folders.

The page's scripts can be checked for syntax on their own: `node --input-type=module --check < FILE.js`.

## What is skipped

| Skipped | When |
|---|---|
| tests that need image data of the owners' recordings, stored passes or logs | `local/` (not in git) does not have them |
| tests of the vendor's settings files in `driver/test_models.py` | the files are not in `local/vendor-copy/` |
| tests that run the page's scripts | `node` is not installed |
| `page/test_uifit.py` | `OPTISCAN_UI=1` is not set, or Google Chrome on macOS or Node 22 is missing |
| a few single tests | off macOS, on or off Windows, outside a git checkout |

numpy and Pillow are needed: without them many files do not load, and the run fails.

The owners' recordings are taken from `local/owners/` when it is there, else from
[`recordings/`](../recordings/README.md), which has the logs without the image data.
`OPTISCAN_RECORDINGS=repo` takes `recordings/` always.

`page/test_uifit.py` starts Chrome and takes about five minutes. Run it with `unittest`: `run.py` ends the whole run when
one part of it takes longer than five minutes.

```bash
OPTISCAN_UI=1 .venv/bin/python -m unittest discover -s tests -t . -p test_uifit.py
```

Stop it by signalling `node`, never by killing Chrome: a killed Chrome leaves a copy of itself of about 2 GB on macOS.

## How a driver is tested without a scanner

Three stand-ins take the place of the scanner. How the driver is built: [docs/driver.md](../docs/driver.md).

- **A recording played back.** `helpers/trace_io.py` reads a USB log of the vendor's program
  ([captures/](../captures/README.md), [recordings/](../recordings/README.md)). Every transfer the driver makes must be
  the next one in the log, reads are answered with the bytes the scanner returned, and the pauses must lie where the
  vendor's lie. This checks the sequences the vendor's program also has. The recordings of an 8200i are VueScan's;
  `models/test_of8200i.py` compares what the driver would send with them.
- **A model of the scanner.** `Model` in `driver/test_framescan.py` keeps registers, the holder's position and the
  status bits, and answers like a scanner. It is for passes and moves that no recording has. It shows that a sequence
  hangs together and what it sends, not that a real scanner agrees. Other files extend it. `test_start.py`,
  `test_load.py` and `test_quit.py` have small models of their own, and `models/` has made-up 135i, 8200i and 8300i.
- **A simulated driver.** `app/scanning/simulated.py` has the calls of the real drivers and replays a stored pass. The
  editor's tests use it, and so does `app/server.py --simulate` ([app/README.md](../app/README.md)).

A build sends a 135i, 8200i or 8300i only the steps that have run on a real one. `helpers/locked.py` runs a test as if
none had, to test that a step is then refused before anything is written.

## Where a new test goes

| Folder | For |
|---|---|
| `driver/` | the OpticFilm 135 and what every driver shares |
| `models/` | the 135i, 8200i and 8300i |
| `sp500/` | the Fujifilm Frontier SP-500 |
| `editor/` | the editor's server, its scanner side, scans and exports |
| `page/` | the page in `app/static/` |
| `picture/` | frames and the maths of the picture, on made-up data |
| `tooling/` | packaging, the test runner, the documents, the programs in `tools/` |
| `helpers/` | what several tests share; no tests |

A test file is called `test_*.py`, with a name that no other folder has (`run.py` takes names without folders). Name it
in the table below: `tooling/test_docs.py` fails when it is missing there.

## The files

`run.py` runs the tests in several processes at once. Words of the trade: [docs/glossary.md](../docs/glossary.md).

### `helpers/`

| File | What it is |
|---|---|
| `trace_io.py` | A stand-in for the scanner that answers from a USB recording and fails on any transfer that differs |
| `owners.py` | Finds an owner's recordings: `local/owners/` or `recordings/` |
| `locked.py` | Runs a test as if no step for a 135i, 8200i or 8300i had been proven on a scanner |
| `loading.py` | Waits until the editor's server has finished loading a scan in its thread |

### `driver/`

| File | What it checks |
|---|---|
| `test_afe.py` | Front-end codes worked out from the calibration levels match what the vendor wrote |
| `test_atomic.py` | Files are written whole or not at all (`optiscan/core/atomic.py`) |
| `test_backtest.py` | The trial of a pass backwards: what it sends and in which order, on the model |
| `test_behind.py` | A slow disk does not hold up the reading of a pass; a full one ends it |
| `test_calibrate.py` | Front-end calibration matches two recordings, transfer for transfer |
| `test_cli.py` | The `optiscan` command: the steps of `session`, the flags of `scan`, what is refused |
| `test_driver.py` | `optiscan/plustek/driver.py`: what it refuses, sends and reports, how it is cancelled; runs of the command line that end badly |
| `test_experiments.py` | The trials of gain codes and exposure (`sweep`, `frametest`) on the model |
| `test_framescan.py` | The scan frame by frame and its preview against the model of the scanner, which is defined here |
| `test_init.py` | The start-up registers sent by `optiscan init` are byte for byte the vendor's; the guard refuses motor and scan starts |
| `test_load.py` | The holder load matches two recordings; what aborts it |
| `test_models.py` | Which model is found, what may be written to it, and the settings read from the vendor's files |
| `test_motor_tables.py` | Motor tables computed from the vendor's curve are the recorded ones |
| `test_moves.py` | The step size of the fast moves changes the step bits, the ramp, the length and the table only |
| `test_movetest.py` | The trial of the move speed is the holder load with another table for its first move |
| `test_quit.py` | The quit matches two recordings; `eject` and the states it starts from |
| `test_runlog.py` | The first lines of a step's log name the driver, the commit and the time |
| `test_scan.py` | The whole pass matches two recordings; longer exposure, other resolutions, open light |
| `test_session.py` | The whole session equals both recordings |
| `test_shading.py` | The layout of the shading table against the recorded uploads |
| `test_speedtest.py` | The trial of sensor speed 1: what it sends, on the model |
| `test_stage.py` | `Driver.stage()` tells each state of the scanner apart and writes nothing |
| `test_start.py` | The cold start matches four recordings; a restart after the holder was taken out is stopped |
| `test_steptest.py` | The trial of motor step sizes: what it sends |
| `test_stored.py` | A raw file that goes away while it is read is an error, not a crash; cloud folders are told apart |
| `test_trials.py` | 7200 lines per inch along the holder, the registers of sensor speed 1, exposure per colour |
| `test_usbio.py` | The guard against motion in `usbio.py`: what is never sent, and how replies are read |
| `test_widescan.py` | The pass at sensor speed 1, whole and by frames, on the model |

### `models/`

`of8300i.json` holds the numbers of an 8300i owner's logs that `test_of8300i.py` compares with (no picture data).

| File | What it checks |
|---|---|
| `test_135i.py` | The 135i's start, load, scan, stop, eject and quit against two owners' recordings |
| `test_135i_second.py` | What a 135i is sent after the first scan of a session and at other resolutions, against recordings |
| `test_135i_units.py` | A 135i whose sensor pins read otherwise: the same sequences, and refusals |
| `test_driver135i.py` | The editor's driver for a 135i on a made-up scanner: previews, frames, infrared, stops |
| `test_of135i.py` | The 135i from the command line: state read, what is refused, the log of every transfer |
| `test_of8200i.py` | The 8200i's scans are those of VueScan in an owner's recordings, transfer for transfer |
| `test_of8300i.py` | The 8300i's registers, codes and motor tables against an owner's numbers, and its driver |
| `test_driver8200i.py` | The 8200i driver on a made-up scanner, and against recorded lines |
| `test_editor8200i.py` | The editor's side of an 8200i and 8300i: sensor rows, infrared, exposure, a film frame by frame |

### `sp500/`

| File | What it tests |
|---|---|
| `test_sp500.py` | The layers of the driver one by one, and together on the scanner made of code. |
| `test_sp500_capture.py` | Recordings of USB traffic read back: USBPcap, usbmon, a session of our own. |
| `test_sp500_session.py` | A whole session on the scanner made of code, and what becomes of it when something goes wrong. |
| `test_sp500_trace.py` | What the driver sends against the recorded exchange of Fujifilm's program, byte for byte. |

`sp500_trace.json` is the exchange of Fujifilm's program with a scanner ([docs/sp500.md](../docs/sp500.md)).

### `editor/`

| File | What it checks |
|---|---|
| `test_actions.py` | The journal of actions is off until switched on and goes into a report only when asked |
| `test_ahead.py` | A frame joined while the next is scanned gives the same file as one joined afterwards |
| `test_calibration.py` | The pass over an empty holder, the file of bad pixels, and the server using it |
| `test_closing.py` | Closing the application's window while the scanner works; where scans are kept |
| `test_cut.py` | Opening a folder, cutting frames by hand, film numbers |
| `test_cut_speed.py` | A changed cut is shown without remaking the frames that did not move |
| `test_desktop.py` | Folder dialog, the Trash, keeping the computer awake, showing a folder, system paths |
| `test_remove_object.py` | Remove object: a thing painted over is replaced whole, apart from the dust, and goes with the frame |
| `test_dust.py` | Dust marks of a frame: what is replaced under a mark, the repair model, infrared marks |
| `test_dust_all.py` | Repair of all frames in one go |
| `test_dust_kept.py` | Dust marks are not lost when a scan is reopened or cut anew during a repair |
| `test_dust_speed.py` | The Dust tab does not wait for work nobody asked for, and the repair is unchanged |
| `test_dustexport.py` | The dust repair in the export; files without marks are unchanged |
| `test_exportopts.py` | Fit and margin of the Instagram export, the preview and the progress of an export |
| `test_filmname.py` | The film's name: written by the person, for every scan of the film, and in every format of the export |
| `test_faults.py` | A lost USB connection, a full disk or a bug in the middle of work |
| `test_frames8200i.py` | Frames of an 8200i are added to the film's `pass.raw` one by one |
| `test_frames_kept.py` | Frames read whole survive a stop; cut windows and dust marks follow when frames are added |
| `test_framewiring.py` | The frames found by the picture as the editor, the scan plan and the prescan use them |
| `test_handover.py` | Frames handed to another program as linear negatives |
| `test_joins.py` | A pass file is closed when it is removed after the passes of a frame are joined |
| `test_later.py` | Changes made during a scan go into the new scan; copies of earlier scans |
| `test_learn.py` | What is learned from exported frames and offered for others |
| `test_memory.py` | The memory limit, what is freed to stay under it and what goes when it rests |
| `test_notify.py` | The system notification after a long scan or repair |
| `test_open_speed.py` | A scan opened frame by frame gives the same pictures and numbers as one opened at once |
| `test_orient.py` | Turning frames upright by a model |
| `test_other_models.py` | Pictures of 135i, 8200i and 8300i scans: their levels, frames and infrared |
| `test_pack.py` | TIFF Pack in the editor: the picture, the samples and the dust layer in the file, a scan made of it that gives the same picture, and what is refused |
| `test_project.py` | Putting the open project into the Trash, and what is refused |
| `test_rawcrop.py` | Full-resolution crops of a pass, also while it is being scanned |
| `test_repair_carried.py` | A repair goes along when frames are added to a film |
| `test_scanfolder.py` | Where the cache, the dust marks and the exports lie in the folder of a scan, and the folders of earlier versions put away. |
| `test_scanner.py` | The editor's scanner side on a simulated driver and one that notes its calls: order of jobs, frames, eject |
| `test_server.py` | The HTTP layer: static files, the Host check, size limits, errors, preferences |
| `test_station135i.py` | The editor with a made-up 135i, from Connect to Eject: preview, frames, infrared, faults |
| `test_station_models.py` | What the page is told of each model, and films scanned frame by frame on an 8200i and 8300i |
| `test_support.py` | The log, the report of a problem, the look for a newer release, the links |

### `page/`

| File | What it checks |
|---|---|
| `test_page.py` | What is where on the editor's page, read from its files; some scripts run in `node` |
| `test_cut_page.py` | The Cut tab's scripts when answers arrive in the wrong order |
| `test_page_requests.py` | What the page does when a request fails or its answer comes late; Reset colour and the other resets, the step that gets smaller, no scan open, the card of the opening, the loupe of Cut |
| `test_undo_page.py` | The wiring of the one-step undo and of the question before Trim cuts again |
| `test_uifit.py` | Runs `uifit.mjs` against the editor on a simulated scanner (`OPTISCAN_UI=1`) |
| `uifit.mjs` | Drives headless Chrome at several window sizes and reports controls and text that do not fit |

### `picture/`

| File | What it checks |
|---|---|
| `test_app.py` | The picture maths and the colour ring of the editor (`optiscan/picture/chain.py`) |
| `test_crop.py` | Trimming a window of the holder to the picture |
| `test_defects.py` | Bad pixels of the sensor: found, repaired, stored |
| `test_detail.py` | Detail controls, JPEG outputs and colour profiles |
| `test_develop.py` | The numbers of a strip and the export of a frame |
| `test_develop_speed.py` | The faster ways of developing give the same bits as the plain ones |
| `test_framefind.py` | Frames and the holder found by the picture |
| `test_frames.py` | Frame cutting at several resolutions, and the TIFF writer |
| `test_lights.py` | Highlights and Shadows: what is light is parted, the rest stays; the same map for a part, a block and the page |
| `test_honeycomb.py` | The picture of a Frontier SP-500 from its shots: a made-up scene taken apart and put together. |
| `test_infrared.py` | Dust from an infrared pass, on synthetic film |
| `test_merge.py` | Merging passes of different exposures |
| `test_meter.py` | The measurement of a prescan and the plan of exposures |
| `test_noise.py` | The signal-to-noise figure of a frame |
| `test_place.py` | Passes put on each other to a fraction of a line and of a pixel, with the tilt |
| `test_positive.py` | The last steps of `tools/passes/positive.py` |
| `test_preview.py` | The tone table, the PNG and the picture of a preview |
| `test_quality.py` | The scan-quality numbers: sharpness and how full the converter was |
| `test_stripes.py` | Streaks of single sensor pixels: found and taken out |
| `test_tiff.py` | The TIFF files written, header and errors |
| `test_tiffpack.py` | TIFF Pack: written and read back bit for bit, the finished picture first, and what is refused |
| `test_wide.py` | Joining the two sensor rows of a pass at sensor speed 1 |

### `tooling/`

| File | What it checks |
|---|---|
| `test_docs.py` | Every source file is named in a README; links, paths and protocol sections exist |
| `test_guide.py` | `docs/guide.md` is what `tools/guide/guide.py` writes from the page now, and no tooltip is left out |
| `test_names.py` | Every `module.name` taken from the project's own modules is there, also in lines that run only in a built program |
| `test_packaging.py` | The version, how libusb is found, what `packaging/build.py` would build, that the Linux and Windows instructions name every scanner |
| `test_practice.py` | The practice run (`tools/practice/`) and the reading of its journal |
| `test_run.py` | `run.py` does not say OK when a test was not run or did not pass |
| `test_speedtest_tool.py` | `tools/trials/speedtest.py` on made-up sensors |
| `test_tester.py` | The scanner tester (`tools/tester/`) on its made-up scanner |
