# How to

Recipes for the common jobs. Each has its steps, the files to open and the test that tells it is right. Commands are run
from the root of the repository, on macOS or Linux. How the parts fit together is in [architecture.md](architecture.md);
a word you do not know is in the [glossary](glossary.md).

**Running it**
[Set up a checkout](#set-up-a-checkout) ·
[Run the editor without a scanner](#run-the-editor-without-a-scanner) ·
[Try the application with a journal of actions](#try-the-application-with-a-journal-of-actions) ·
[Run the tests](#run-the-tests) ·
[Scan from the command line](#scan-from-the-command-line)

**Finding out**
[Find where a thing is done](#find-where-a-thing-is-done) ·
[Read the log of a step, or a USB recording](#read-the-log-of-a-step-or-a-usb-recording) ·
[Record the vendor's program](#record-the-vendors-program) ·
[Measure something on a scanner](#measure-something-on-a-scanner)

**Changing the editor**
[Add a control to the page](#add-a-control-to-the-page) ·
[Add a setting](#add-a-setting) ·
[Change the colour of a negative](#change-the-colour-of-a-negative) ·
[Add an export format](#add-an-export-format)

**Changing the driver**
[Change what is sent to the scanner](#change-what-is-sent-to-the-scanner) ·
[Add a model of the same family](#add-a-model-of-the-same-family) ·
[Add a scanner of another maker](#add-a-scanner-of-another-maker)

**The rest**
[Make a release](#make-a-release) ·
[Report a problem](#report-a-problem)

## Set up a checkout

You need Python 3.11 or newer. Node is needed only for the tests that run the page's scripts.

1. Get the code and its packages:

   ```bash
   git clone https://github.com/sasha-nordiclab/optiscan135 && cd optiscan135
   python3 -m venv .venv
   .venv/bin/pip install -e ".[editor,picture]"
   ```

2. Get libusb: `brew install libusb` on a Mac. Without Homebrew, `.venv/bin/pip install -e ".[bundled-libusb]"` puts one
   inside Python.
3. Check: `.venv/bin/python -m optiscan --version` prints the version.

The driver needs pyusb, and numpy for the default scan, `prescan` and `meter`. `editor` brings numpy, Pillow and scipy. The other extras are in `pyproject.toml`.
What a scanner needs on Linux and Windows: [linux-windows.md](linux-windows.md).

`local/` is not in git. Scans, recordings and builds go there.

## Run the editor without a scanner

The editor can play a stored scan in place of a scanner. It needs a `pass.raw`: the lines of a whole pass at 3600 dpi,
1.1 GB.

**No file in the repository can serve.** `captures/` and `recordings/` have the USB logs without the image data. So
take a scan of your own (`pass.raw` in its folder), or make one up as below.

1. Make a pass up. Save this as `local/made_up_pass.py`:

   ```python
   import sys
   from pathlib import Path

   import numpy as np

   from optiscan.film import frames
   from optiscan.plustek.chip import session

   folder = Path(sys.argv[1])
   folder.mkdir(parents=True, exist_ok=True)
   random = np.random.default_rng(1)
   clear = np.array([40000, 25000, 16000])  # clear film: orange, as the base of a colour negative
   # six frames of 24 x 16 patches: a tone for each patch, and a little colour
   patches = random.uniform(0.1, 0.8, (6, 24, 16, 1)) * random.uniform(0.8, 1.2, (6, 24, 16, 3))
   x0, x1 = frames.ACROSS  # the pixels of a line in which the film lies

   for name, dpi in (("pass.raw", 3600), ("preview.raw", 300)):
       shape = (session.pass_lines(dpi), session.LINE_PIXELS, 3)
       data = np.memmap(folder / name, "<u2", "w+", shape=shape)
       data[:] = 600  # the holder is dark
       for frame, (first, last) in enumerate(frames._windows(dpi)):  # the six windows of the strip holder
           down = np.arange(last - first) * 24 // (last - first)
           across = np.arange(x1 - x0) * 16 // (x1 - x0)
           grain = random.normal(1, 0.03, (last - first, x1 - x0))
           for colour, late in enumerate(frames.shift(dpi)):  # red and green are read some lines after blue
               light = clear[colour] * patches[frame, :, :, colour]
               data[first + late : last + late, x0:x1, colour] = light[down][:, across] * grain
       data.flush()
       print(folder / name, shape)
   ```

   and run it: `.venv/bin/python local/made_up_pass.py local/made-up`. It writes two files, 1.2 GB together.
2. Start the editor:

   ```bash
   .venv/bin/python app/server.py --port 8137 --simulate local/made-up/pass.raw \
       --simulate-preview local/made-up/preview.raw --scans local/simulated-scans
   ```

3. Open the address it prints. Press Connect, then Preview: six frames of coloured patches appear. Tick some and press
   Scan. The new scan opens in Cut table, Edit, Dust and Export like a real one.

| Option | What it is for |
|---|---|
| `--simulate-preview` | The pass at 300 dpi that Preview plays. Without it Preview plays the whole pass and offers no frames to scan. |
| `--simulate-model` | `135` (the default), `135i`, `8200i` or `8300i`. The last two take frame after frame out of the same pass and need no preview. |
| `--scans` | The folder of the scans. Without it they go to `local/scans`, among your own. |
| `--mirror` | For a stored scan with the film the other side up. |

Every simulated scan makes files of its own, up to 1.1 GB, so empty the folder now and then.

- **Files**: `simulation` in `app/server.py` picks a class of `app/scanning/simulated.py`.
- **Tests**: `tests/editor/test_scanner.py`, `tests/editor/test_station_models.py`.

## Try the application with a journal of actions

`tools/practice/practice.py` plays the same simulation with passes of a few seconds and writes down what you do. Use
it to see where the interface holds a person up.

1. Start it with the two files of the recipe above:

   ```bash
   .venv/bin/python tools/practice/practice.py --browser --pass local/made-up/pass.raw --preview local/made-up/preview.raw
   ```

   Name both files: the default ones are the author's own scans. Without `--browser` it opens the application's
   window, which needs pywebview (`pip install -e ".[packaging]"`). `--model` and `--seconds` set the scanner and the
   length of a pass.
2. Open the address it prints and work. The Note button keeps a remark of yours.
3. Stop it with Ctrl-C and read the newest journal: `python3 tools/practice/journal.py`. `--all` lists hints and drags
   too.

Scans and journals are in `local/practice/`. The application keeps the same kind of journal of a real run only when it
is switched on in Settings › General (`app/system/actions.py`, `app/static/shared/actions.js`). `journal.py` reads
that file too.

- **Test**: `tests/tooling/test_practice.py`.

## Run the tests

No test needs a scanner.

```bash
.venv/bin/python tests/run.py                       # all, in several processes: a few minutes
.venv/bin/python tests/run.py test_page.py          # one file, by its name without the folder
.venv/bin/python -m unittest tests.driver.test_quit.QuitMatchesRecordings.test_transfers   # one test
node --input-type=module --check < app/static/scan/scanner.js                              # the syntax of a script
```

What is skipped and when, which file tests what and where a new test goes: [tests/README.md](../tests/README.md).

## Scan from the command line

This is for an OpticFilm 135. The film is in the holder, Plustek's QuickScan Plus is closed.

1. Put the holder 10 to 15 mm into the slot, then switch the scanner on. With less the start-up move stops.
2. Read where it stands. This sends nothing to the registers and is safe at any time:

   ```bash
   .venv/bin/python -m optiscan status
   ```

3. Make the scan, all steps in one go. Push the holder in when it asks:

   ```bash
   .venv/bin/python -m optiscan session
   ```

   Or one step at a time: `start`, `load`, `scan`. After a good scan the holder comes out by itself; `scan --keep`
   leaves it inside, and `quit` brings it out.
4. The result is in `local/scans/<time>/`: `pass.raw` and six 16-bit TIFF negatives. Look at them, or open the folder
   in the editor: `.venv/bin/python app/server.py local/scans/<time>`.
5. Switch the scanner off and on before the next `start`.

Two commands work on a stored scan, without a scanner: `frames <pass.raw>` cuts it again, `meter <pass.raw>` says what
exposure the film can take. All commands and options, and those of the other models: [driver.md](driver.md). If the
holder is stuck: switch off, wait 30 seconds, switch on, `.venv/bin/python -m optiscan eject`.

- **Files**: `optiscan/__main__.py`, then `optiscan/plustek/driver.py`.
- **Tests**: `tests/driver/test_cli.py`, `tests/driver/test_driver.py`.

## Find where a thing is done

Follow it from the page inward. This is Eject on an OpticFilm 135, from the button to the register. Search for the
word in the second column to get to the next line.

| Where | Look for | What happens |
|---|---|---|
| `app/static/index.html` | `sc-eject` | the button; its `id` is the word to search for |
| `app/static/scan/scanner.js` | `$("sc-eject").onclick` | calls `press("eject")`, which sends `POST /api/scanner/eject`. While a pass runs it is `stopNow` instead, a `cancel` that brings the holder out afterwards |
| `app/server.py` | `def scanner_route` | the table `jobs` there turns `eject` into `station.eject` |
| `app/scanning/scanner.py` | `def eject` | puts `_eject` in the queue of the worker thread and answers at once |
| `app/scanning/scanner.py` | `def _eject` | first `_strip_home`, for a holder left in the strip; then by the stage: `d.start()` for a scanner just switched on, `d.out_move()` after the start-up move, `d.eject()` after a load or a pass |
| `optiscan/plustek/driver.py` | `def eject` | is `quit` without the standby: reads the registers, refuses a wrong state, runs the sequence |
| `optiscan/plustek/sequences/quit.py` | `class Quit` | `steps` is the list of what is sent: `self.write((0x03, 0x00))` and so on |
| `optiscan/plustek/chip/sequence.py` | `def write`, `def run_motor` | the parts all sequences are made of; `run_motor` starts the motor and watches it |
| `optiscan/plustek/chip/usbio.py` | `def control_out` | the guard (`check_no_motion`), then the USB transfer |

The answer goes back another way: the page asks `GET /api/scanner` again and again and gets `Station.snapshot`.

What to search for in other cases:

- **a button or a text of the page**: the `id` next to the text in `index.html`, then that `id` in `app/static/`;
- **a request**: its last word in `app/server.py`; the table of routes is in [app/README.md](../app/README.md);
- **a register**: it is written as a number or inside a string, so search for both: `rg -i '0x7d|\b07d=' optiscan/plustek`;
  its name and bits in [protocol/chip.md](protocol/chip.md);
- **a file in a scan's folder**: the table "What lies in the scans folder" in [architecture.md](architecture.md);
- **why it is so**: the comment beside the line often names a section, as `docs/protocol.md, "Motor tables"`. Look the
  name up on that [page of contents](protocol.md).

The same way for Preview is told in [app/README.md](../app/README.md).

## Read the log of a step, or a USB recording

Both have one format, a line for every USB transfer. It is described in [tools/usbtrace](../tools/usbtrace/README.md).

Where logs come from:

| Log | Where it is |
|---|---|
| recordings of Plustek's program, the author's 135 | `captures/` ([list](../captures/README.md)) |
| recordings and driver logs of owners' scanners | `recordings/` ([list](../recordings/README.md)) |
| what our driver sent to a 135i, 8200i or 8300i, from the editor | `135i-logs/`, `8200i-logs/`, `8300i-logs/` in the scans folder |
| the same, from the command line | the folder of the command, `local/scans/<time>-135i` for example |
| a recording you made | `local/captures/` |

Our driver writes no such log for a 135.

1. Print a log as register writes (`W`), reads (`R`) and bulk transfers, here the first two seconds of a session:

   ```bash
   .venv/bin/python tools/vendor/tracelog.py captures/2026-12-07-full-strip-3600/usb.log --from 0 --to 2
   ```

   `--regs` gives one register write per line.
2. Look the registers up in [protocol/chip.md](protocol/chip.md), and the order of a session in
   [protocol/session.md](protocol/session.md).
3. A log of our driver tells more in its `NOTE` lines, printed after a `#`: the version and the commit, the stage read,
   the step (`optiscan/core/runlog.py`). The file `<step>.json` beside it has the registers before and after, and why
   the step stopped. Examples are in the folders `own-...` under `recordings/8200i-banenaa/driver-20261221/`; their logs
   have no line with the version.

Two things need the `.bulk` file beside the log, which is not in the repository: `tools/vendor/scandata.py`, which makes
a picture of the last scan in a recording, and `tracelog.py --bulk-out DIR`, which saves the tables that were sent. For
the two scans recorded in `captures/` the tables are there already, in `bulk-out/`.

## Record the vendor's program

On a Mac with Plustek's QuickScan Plus and a scanner:

1. Build the recorder and a re-signed copy of the program once: "Set up" in
   [tools/usbtrace](../tools/usbtrace/README.md). The installed program is not changed.
2. Quit QuickScan Plus if it is open, and switch the scanner off and on.
3. `tools/usbtrace/run-traced.sh one-frame-3600`, make one thing in the window, quit with Cmd+Q.
4. Read `local/captures/usb-<time>-one-frame-3600.log` as above.

One recording for one thing, with a label that says which. Write down what you did and what the scanner did.

Without a terminal, for another program or on Windows, use the [Scanner Tester](../tools/tester/README.md): it records
and packs everything itself.

To let the tests replay a recording, put its log into a folder of its own in `captures/`, with the tables that were sent
(`tracelog.py --bulk-out`), and a line in [its README](../captures/README.md). The image data stays out of git.

## Change what is sent to the scanner

A wrong move can drive the holder against the end of its travel. So the order of these steps matters.

1. Read ["Safety"](protocol/session.md#safety), then the section on the step you want to change
   ([contents](protocol.md)). Find out what Plustek's program does there: in a recording, or in its driver.
2. Change the sequence. All are in `optiscan/plustek/sequences/`, one file for each thing the scanner does. A sequence
   is a class with a method `steps`, made of the calls of `Sequence` in `optiscan/plustek/chip/sequence.py`:
   - `write` writes registers; `expect` reads one and stops the run when the value is not a known one;
   - `upload` sends a table; `run_motor` starts the motor with a time limit;
   - the values of a whole scan are functions of what was measured, in `optiscan/plustek/chip/session.py`.
3. Keep the check of the state in front of it, a function whose name ends in `_problem`. It names the registers and
   the values the sequence may start from. Anything else is refused.
4. Leave the guard alone: `check_no_motion` in `optiscan/plustek/chip/usbio.py` refuses a motor start or a scan start
   that the caller has not named as such, and every request it does not know, those to the flash among them.
5. Write the test. `TraceIo` in `tests/helpers/trace_io.py` plays a recording: every transfer must be the next one in
   the log. `tests/driver/test_quit.py` is a short example. For something no recording has, `Model` in
   `tests/driver/test_framescan.py` is a made-up scanner; say in the test that it is one.
6. Say in the notes what the change is based on and whether it has run on a scanner.
7. On a scanner: its owner has to agree to that very step and stand beside it.

- **Tests**: the file of the sequence in `tests/driver/`; `tests/driver/test_session.py` rebuilds two whole sessions.

## Add a model of the same family

"The same family" is a Plustek scanner with this chip. There are two examples to follow: the 135i, which moves the
holder with a motor as the 135 does, and the 8200i and 8300i, whose holder is pushed by hand.

1. Get recordings of its vendor's program from an owner, with the [Scanner Tester](../tools/tester/README.md). Compare
   them with a known model: `tools/vendor/tracelog.py` for the traffic, `tools/vendor/vendor_config.py` for the
   settings file.
2. Name it in `optiscan/plustek/models.py`:
   - a `Model` with `writable=False`, its USB id in `KEYS`, and a place in `MODELS` or `TRIAL_MODELS`; `BY_HAND` when
     the holder is pushed by hand;
   - for a holder on a motor, a `Profile` in `PROFILES` with what differs in its start-up registers and its pictures;
   - a name for each of its sequences in `STEPS`, and nothing in `PROVEN`. `step_model` tells whose step a name is: it
     looks for the keys in `BY_HAND` at the beginning and takes any other name for a 135i's. So teach it the key of
     another model with a motor.
3. Write its values and sequences.
   - Holder on a motor: values in `SHAPES` of `optiscan/plustek/chip/session.py`, variants beside the 135's, as
     `ColdStart135i`, `Load135i` and `Quit135i`.
   - Holder by hand: a profile in `PROFILES` of `optiscan/plustek/model8200i/of8200i.py`, if the order of its scan is
     the same.
4. Give it a driver class with the calls the editor knows, as `optiscan/plustek/model135i/driver135i.py` or
   `optiscan/plustek/model8200i/editor8200i.py`. `Driver._connected` in `optiscan/plustek/driver.py` turns the driver
   into it. `_command` in `optiscan/__main__.py` sends the command line to its own commands.
5. Let the editor play it: a class in `app/scanning/simulated.py`, its name in `SIMULATED` of `app/server.py`.
6. Let owners try it, one step at a time: `tools/tester/plan.py` has the steps, `tools/tester/drive.py` the commands.
   A step that is not proven is sent only when `OPTISCAN_TRIAL` names it.
7. A step that ran on an owner's scanner goes into `PROVEN`.
8. Linux has to let the person at the computer use it: `packaging/linux/60-optiscan.rules`.

- **Tests**: `tests/models/` for the sequences against the recordings, `tests/driver/test_models.py` for what may be
  sent, `tests/editor/test_station_models.py` and `tests/editor/test_other_models.py` for the editor.
- **What was learned the last times**: [the 135i](protocol/opticfilm-135i.md),
  [the 8200i and 8300i](protocol/opticfilm-8200i.md).

## Add a scanner of another maker

The Fujifilm Frontier SP-500 has gone the first half of this way: a driver in `optiscan/sp500/` and its notes
([sp500.md](sp500.md)). It has not met a scanner, and the editor does not know it. The rest is read from the code, not tried.

**What is known:**

- Its code goes into a folder of its own beside `optiscan/plustek/`. `optiscan/core/` has what it can use as it is:
  finding libusb, writing files. [optiscan/README.md](../optiscan/README.md) lists what in the package assumes Plustek
  today.
- The editor talks to a driver object and not to USB. The smallest objects it is content with are in
  `app/scanning/simulated.py`: `SimulatedDriver` for a scanner with a motor, `SimulatedDriver8200i` for one that is
  fed by hand. The second is the shorter way: besides connecting, status and cancelling it has `prepare`, `frame`,
  `stage`, `way_out`, `button` and `quit`. What else `Station` asks (`by_hand`, `offers`, `frame_problem`, the names,
  the resolutions, the profile `of`) it inherits from `ByHand` in `optiscan/plustek/model8200i/editor8200i.py`.
- Write that class first, playing a stored picture. Then the editor can be tried before a byte is sent to the scanner:
  name the class in `SIMULATED` of `app/server.py` and start with `--simulate-model <name>`.
- The Scanner Tester records two scanners of another maker: the PrimeFilm 1800 AFL, on Windows, and the Reflecta RPS 10M.
  The driver has no commands for them.

**What is not known:**

- How `Station` should choose between drivers. It makes a `Driver` of `optiscan/plustek/driver.py`, and that looks for
  Plustek's vendor id only.
- What to do about lines of another width. `session.LINE_PIXELS` (5184) and the windows of the 135's holder are used in
  `optiscan/film/`, `optiscan/picture/` and `app/`. The 8200i's frames are written with lines of that width.
- Whether the colour fits. The grey line of the film (`AUTO_LINE` in `optiscan/picture/develop.py`) was measured on
  the 135.

Begin with a recording of the vendor's program and a page of notes like those in [protocol/](protocol).

## Measure something on a scanner

A trial is a command that sends the scanner something its vendor's program does not, to answer one question. It needs
the agreement of the scanner's owner for that very run.

1. See whether it is known: the question may be answered in [exposure.md](protocol/exposure.md),
   [sensor-rows.md](protocol/sensor-rows.md), [holder.md](protocol/holder.md) or [pictures.md](protocol/pictures.md).
2. See whether a trial fits: `sweep`, `frametest`, `backtest`, `speedtest`, `steptest`, `movetest`, or `calibrate`
   with `--channel-exposure` or `--sensor-speed 1`. `optiscan <command> --help` says what each does. `sweep` and
   `calibrate` move nothing.
3. Else write one in `optiscan/plustek/trials/`, on top of the classes in `optiscan/plustek/sequences/`, and a command
   for it in `optiscan/__main__.py`. `optiscan/plustek/trials/sweep.py` is one without a move. Test what it sends on
   the made-up scanner (`tests/driver/test_experiments.py`).
4. Run it: `start`, `load`, then the trial. The lines go to `local/captures/` or `local/scans/`; `steptest` and
   `movetest` read none and only print.
5. Read them with the script for that trial in `tools/trials/` ([tools](../tools/README.md)).
6. Write into the notes what was asked, sent, seen and heard, with the date.

After the motor has lost its power do not judge by registers where the holder is: look at it.

## Add a control to the page

1. Add the element to its window in `app/static/index.html`, with an `id` of its own and a `title`: the hint. Dust is
   a page of its own, `app/static/dust.html`.
2. Give it its work in the script of the window: `scan/scanner.js`, `cut/cut.js`, `edit/main.js` or
   `export/export.js`, all in `app/static/`.
3. If it asks the server for something new, add the route in `app/server.py`: the table `PROGRAM` for what needs no
   open scan, `scan_route` and `frame_route` for the open one, `jobs` in `scanner_route` for the scanner.
4. If a key should do the same, call `action` of `app/static/shared/settings.js`: an id, a name, the key, what it
   does. The key then appears in Settings and can be changed there. `data-act` on the element with that id shows the
   key in its hint.

For a slider of Edit there is more, because its value is kept with the frame:

- a default and limits in `optiscan/picture/chain.py` (`DEFAULTS`, `LIMITS`) and the same in `app/static/edit/ring.js`;
- its name in the two lists of sliders in `app/static/edit/main.js` (`updateUi`, `buildControls`);
- its way to the screen: `draw` in the same file hands the values to the shader (in `put` when the cells round the picture
  differ in it), and `app/static/edit/gl.js` declares a uniform for it and sets it in its own `draw`. Without this the
  slider is saved and exported, but the picture on the screen does not change. A slider of detail, as sharpness, goes
  into the list `DETAIL` and `optiscan/picture/detail.py` instead;
- what it does to the picture: [the second part of the colour](#change-the-colour-of-a-negative).

Never put an `await` at the top level of a script: some versions of WebKit then leave the window dead.

- **Tests**: `tests/page/test_page.py` describes the layout, so change it with the page. It also checks that ids are
  unique and that buttons have names and hints. `tests/editor/test_server.py` is for routes.
  `test_uifit.py` looks for controls that do not fit; it is skipped unless you ask for it
  ([tests/README.md](../tests/README.md)).

## Add a setting

1. Add a row to the dialog `#settings` in `app/static/index.html`, with an input `set-<name>`. General settings are in
   `#set-general`; what is only being tried stands under "Being tried".
2. In `app/static/shared/settings.js` put the kept value into the input in `openSettings`, and keep a change:

   ```js
   $("set-joinahead").checked = pref("joinahead", false) === true;
   $("set-joinahead").onchange = () => setPref("joinahead", $("set-joinahead").checked);
   ```

3. Read it where it matters. In the page: `pref("joinahead", false)` from `app/static/shared/prefs.js`. In the server:
   `jsonfile.read(self.scans / PREFS_FILE).get("joinahead")`, as `Station._joins_ahead` in `app/scanning/scanner.py`
   does. Read it each time it is needed, so that a change counts at once.

The value is kept in `editor.json` in the scans folder (`Handler.prefs`). Nothing else has to be registered. A missing
value has to mean the default, because the file of a new user is empty.

- **Tests**: `tests/page/test_page.py` has one for the row (search it for `set-notify`), `tests/editor/test_ahead.py`
  one for the server's side.

## Change the colour of a negative

The picture is made in two parts. Find out first which one you mean.

**1. From samples to density: the numbers of the film.** `measure_auto` in `optiscan/picture/develop.py` finds the
base of the film and the brightness of each frame; `density` turns samples into balanced density, 0 to 1. The page
gets that density from the server, so a change here needs no change of the shader.

1. Change `optiscan/picture/develop.py`, or `optiscan/picture/negative.py`, which has the steps.
2. If what is measured of a strip changes, raise `CACHE_VERSION` in `app/scans/openscan.py`. Otherwise scans opened
   before keep their old numbers.
3. Run `tests/picture/test_develop.py` and `tests/picture/test_develop_speed.py`.

**2. From density to picture: exposure, contrast, saturation, filters, curves.** This is written twice and both must
agree:

| Python, for exports and small pictures | The page, for the screen |
|---|---|
| `render_wide` in `optiscan/picture/chain.py` | `pipeline` in `app/static/edit/gl.js` |
| `clean`, `curve_table`, `range_delta`, `sector_settings` in `chain.py` | `clean`, `curveTable`, `rangeDelta`, `sectorSettings` in `app/static/edit/ring.js` |
| `compress`, `to_srgb`, `to_display_p3`, `srgb_proof_in_p3` in `optiscan/picture/colour.py` | `compress` and what follows it in `gl.js` |

1. Change `render_wide`, and `render` beside it: the same steps with the values held to 0..1.
2. Make the same change in `pipeline`, at the same place in the order.
3. Open a scan in Edit and compare the two: add `?check` to the address, or type `await selfCheck()` in the browser's
   console. `app/static/edit/check.js` draws the canvas in some thirty states, reads 260 pixels back in all and asks
   the server for the same ones (`GET /api/frame/N/pixel`). The line at the end says how many points, the worst
   difference and how many are off by more than 1, in steps of 255. That number should be 0.
4. Run `tests/picture/test_app.py`, `tests/picture/test_detail.py`, `tests/picture/test_develop.py` and
   `tests/page/test_page.py`.

No test compares the two in a browser by itself. The built application does it when `OPTISCAN_SELFTEST` is set
([packaging](../packaging/README.md)).

Highlights and Shadows are in both. How light it is round each place is measured once a frame by
`optiscan/picture/lights.py`; the page fetches that map (`GET /api/frame/N/lights`) and the server hands the same one to
every picture it makes (`Scan.look(settings, n)`: pass the frame's number wherever a frame is developed).

Sharpening, grain and microcontrast are neither: `optiscan/picture/detail.py`, made by the server only.

## Add an export format

1. In `app/scans/exports.py`:
   - its name in `export_options`, its folder in `EXPORT_FOLDERS`, its ending in `EXPORT_EXT` (without one it is `jpg`);
   - how it is written, in `put` inside `export_many`. There the frame is developed, 16 bit, turned and repaired;
   - `"space"` of the job there: `srgb` or `prophoto`, or `None` for a format of raw samples, as a DNG that holds the scan (`_dng`).
2. If no library writes it, the writer goes into `optiscan/core/`, beside `tiff.py` and `dng.py`.
3. In `app/static/export/export.js`: the name in `FORMATS` and `SHORT`, the ending in `EXT`.
   `EXT` must say what `EXPORT_EXT` says. Options of its own go into `options`.
4. Export a frame in the editor and look at the preview (`GET /api/export/preview`) and the file.

- **Tests**: `tests/editor/test_exportopts.py`, `tests/editor/test_dustexport.py` (its `FORMATS`),
  `tests/page/test_page.py`; `tests/picture/test_tiff.py` for a writer.

## Make a release

1. Set `__version__` in `optiscan/__init__.py` and write a section for it in `CHANGELOG.md`.
2. Run all tests.
3. `zsh packaging/macos/release.sh` builds the Mac application, its disk image and the Homebrew cask. It publishes
   nothing: it prints the commands that do.
4. A published release with a `v` tag starts `.github/workflows/release.yml`, which builds for Linux and Windows and
   attaches the files.

What has to be installed, the self-check and the variables: [packaging/README.md](../packaging/README.md).

## Report a problem

1. In the application: **Help › Report a Problem…** makes a zip with the log, the version, what the scanner said
   last and, for a 135i, 8200i or 8300i, the logs of its steps. It shows what goes in before it writes it. No picture
   goes in, and nothing is sent by itself.
2. From a checkout: copy what the terminal shows, and the output of `.venv/bin/python -m optiscan status`.
3. Open an [issue](https://github.com/sasha-nordiclab/optiscan135/issues/new/choose). Say what you did, what happened,
   what you heard the scanner do and where the holder stands. Attach the zip.

If the problem is that something is awkward, switch the journal of actions on first (Settings › General) and leave it
ticked in the report. More: [CONTRIBUTING.md](../CONTRIBUTING.md). What is in the zip: `app/system/support.py`.
